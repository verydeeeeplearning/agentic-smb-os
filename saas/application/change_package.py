"""Use case: move an active package tenant to another revision of its package.

What the new revision adds is installed. What it no longer lists is locked and its tool packs are switched off. Nothing is
ever uninstalled, because removing a module deletes its data.

Installing is the one step that a repeated call cannot undo, so it runs behind a backup: the tenant is taken out of service,
dumped, changed and put back. If the install or a setup step fails, the database is dropped and restored from that dump and
the tenant stays out of service on the revision it had, as after a failed upgrade: an operator looks at the cause, resumes the
tenant and sends the revision again.

Everything after the install (keys of roles whose module arrived, locks, tool packs, delivered workflows, the model budget,
the stored revision) is written on every call, so a call that was interrupted is finished by sending the same revision again. The model budget
always follows the package: a package without a limit puts the tenant back on the default budget."""

import logging
from collections.abc import Sequence
from typing import NoReturn

from saas.application.backup_tenant import BackupTenant
from saas.application.compute_package_closure import ComputePackageClosure
from saas.application.delivery_snapshots import DeliverySnapshots
from saas.application.dtos import (BackupView, ChangePackageRequest, ChangePackageResult, PackageClosureRequest, RestoreBackupRequest,
                                   TenantRequest)
from saas.application.errors import (PackageChangeFailedError, PackageRevisionConflictError, PackageRevisionOrderError,
                                     TenantModulesMismatchError)
from saas.application.ports import (BundleCatalogPort, ClockPort, GatewayAccountPort, ManifestReaderPort, OdooRunnerPort,
                                    PackageSpecPort, SecretStorePort, TenantAdminPort, TenantDatabasePort, TenantRegistryPort,
                                    ToolPackCatalogPort)
from saas.application.provision_tenant import COUNTRY
from saas.application.restore_backup import RestoreBackup, error_text
from saas.application.suspend_tenant import ResumeTenant, SuspendTenant
from saas.application.tenant_support import apply_module_locks, load_tenant, roles_for_modules, store_service_keys, to_view
from saas.domain.cell import Cell, check_placement
from saas.domain.package import BACKUP_STEPS, PackageSpec
from saas.domain.service_role import ServiceRole
from saas.domain.tenant import Tenant, TenantStatus

_logger = logging.getLogger(__name__)


class ChangePackage:
    def __init__(self, registry: TenantRegistryPort, databases: TenantDatabasePort, runner: OdooRunnerPort, admin: TenantAdminPort,
                 secrets: SecretStorePort, manifests: ManifestReaderPort, bundles: BundleCatalogPort, tool_packs: ToolPackCatalogPort,
                 packages: PackageSpecPort, gateway: GatewayAccountPort, clock: ClockPort, roles: Sequence[ServiceRole],
                 backup: BackupTenant, restore: RestoreBackup, suspend: SuspendTenant, resume: ResumeTenant, *,
                 cell: Cell, model_budget_micro_usd: int, snapshots: DeliverySnapshots | None = None):
        self._cell = cell
        self._registry, self._databases, self._runner, self._admin, self._secrets = registry, databases, runner, admin, secrets
        self._closure, self._tool_packs, self._packages = ComputePackageClosure(manifests, bundles), tool_packs, packages
        self._gateway, self._clock, self._roles = gateway, clock, tuple(roles)
        self._backup, self._restore, self._suspend, self._resume = backup, restore, suspend, resume
        self._model_budget = model_budget_micro_usd
        self._snapshots = snapshots

    def execute(self, request: ChangePackageRequest) -> ChangePackageResult:
        spec = request.spec
        tenant = load_tenant(self._registry, spec.tenant_id)
        tenant.require(TenantStatus.ACTIVE, 'a package change')
        tenant.require_package('a package change')
        check_placement(self._cell, spec.cell, spec.custom_modules)
        self._check_revision(spec)
        closure = self._closure.execute(PackageClosureRequest(spec, frozenset({COUNTRY})))
        wanted = frozenset(closure.modules)
        packs = self._tool_packs.load().enabled(closure.tool_packs, wanted)  # a package that cannot work stops before any change
        database = tenant.database_name
        installed = self._databases.installed_modules(database)
        missing = tuple(module for module in closure.selected_modules if module not in installed)  # what Odoo is asked to install
        backup = None
        if missing or BACKUP_STEPS.intersection(closure.setup):
            installed, backup = self._install_behind_a_backup(tenant, missing, wanted, closure.setup)
        else:
            self._prepare(database, wanted, installed, closure.setup)
        roles = self._issue_keys_of_new_roles(tenant, installed)
        locked = installed - wanted
        newly_locked, unlocked = apply_module_locks(self._admin, database, tenant.locked_modules, locked)
        self._admin.set_tool_packs(database, packs)  # written on every call, so a repeated call also repairs a missing or stale list
        self._admin.install_workflows(database, closure.workflows)  # after the packs: a workflow installs only when its pack is on
        budget = self._model_budget if closure.model_budget_micro_usd is None else closure.model_budget_micro_usd
        self._gateway.set_limit(tenant.tenant_id, budget, build_limits=spec.build_limits())
        self._packages.add_package_spec(spec, self._clock.now())
        changed = tenant.with_package(spec.revision, locked).with_service_roles(roles)
        self._registry.save(changed)
        if self._snapshots:
            self._snapshots.record(self._snapshots.capture(changed, 'package_apply'))
        _logger.info('tenant %s holds package revision %d: %d modules installed now, %d locked', tenant.tenant_id, spec.revision,
                     len(missing), len(locked))
        return ChangePackageResult(tenant=to_view(changed), installed=missing, locked=tuple(sorted(newly_locked)),
                                   unlocked=tuple(sorted(unlocked)), tool_packs=packs, backup=backup)

    def _check_revision(self, spec: PackageSpec) -> None:
        """The revision is the one after the latest, or the latest again with the same content. Nothing is read from Odoo yet."""
        stored = self._packages.list_package_specs(spec.tenant_id)
        latest = len(stored)  # revisions are stored in order from 1, so the count is the latest number
        if spec.revision > latest + 1:
            raise PackageRevisionOrderError(f'the next package revision of {spec.tenant_id} is {latest + 1}, not {spec.revision}')
        if spec.revision == latest + 1:
            return  # the next revision: nothing is stored to compare it with
        if stored[spec.revision - 1].digest() != spec.digest():
            raise PackageRevisionConflictError(f'revision {spec.revision} of the package of {spec.tenant_id} is stored with other content')
        if spec.revision < latest:
            raise PackageRevisionOrderError(f'revision {spec.revision} of the package of {spec.tenant_id} is older than the latest, {latest}')

    def _prepare(self, database: str, wanted: frozenset[str], installed: frozenset[str], setup: Sequence[str]) -> None:
        """Insist that every module of the package is there, then run the setup steps of its bundles (each can run again)."""
        absent = wanted - installed
        if absent:
            raise TenantModulesMismatchError(f'the package needs {sorted(absent)} but they are not installed')
        if setup:
            self._admin.run_setup(database, setup)

    def _install_behind_a_backup(self, tenant: Tenant, missing: Sequence[str], wanted: frozenset[str],
                                 setup: Sequence[str]) -> tuple[frozenset[str], str]:
        request, database = TenantRequest(tenant.tenant_id), tenant.database_name
        self._suspend.execute(request)
        try:
            record = self._backup.execute(request)
        except Exception as error:  # nothing was changed yet, so the tenant simply goes back into service
            self._resume_or_note(request, error)
            raise
        try:
            _logger.info('tenant %s: installing %s behind %s', tenant.tenant_id, list(missing), record.location)
            if missing:
                self._runner.install_modules(database, missing)
            installed = self._databases.installed_modules(database)
            self._prepare(database, wanted, installed, setup)
        except Exception as error:
            self._roll_back(tenant, record, error)
        self._resume.execute(request)
        return installed, record.location

    def _resume_or_note(self, request: TenantRequest, error: Exception) -> None:
        try:
            self._resume.execute(request)
        except Exception as resume_error:  # the first error matters more; keep this one as a note
            error.add_note(f'tenant {request.tenant_id} could not be resumed either: {error_text(resume_error)}')

    def _roll_back(self, tenant: Tenant, record: BackupView, error: Exception) -> NoReturn:
        """Put the database back as it was before the install and raise. Never returns."""
        reason = error_text(error)
        _logger.warning('tenant %s: the package change failed (%s); restoring %s', tenant.tenant_id, reason, record.location)
        try:
            self._databases.drop(tenant.database_name)
            self._restore.execute(RestoreBackupRequest(tenant.tenant_id, location=record.location, kind=record.kind, keep=True))
        except Exception as restore_error:
            raise PackageChangeFailedError(f'{reason}; restoring {record.location} failed too: {error_text(restore_error)}; '
                                           f'tenant {tenant.tenant_id} stays out of service') from error
        raise PackageChangeFailedError(f'{reason}; the database was restored from {record.location} and holds package revision '
                                       f'{tenant.package_revision}; tenant {tenant.tenant_id} stays out of service until it is resumed') from error

    def _issue_keys_of_new_roles(self, tenant: Tenant, installed: frozenset[str]) -> tuple[str, ...]:
        """A role whose module arrived gets its account and key. A role whose module was taken out keeps its account: its
        tool packs are off, and removing the account would lose the record of what it did."""
        new = tuple(role for role in roles_for_modules(self._roles, installed) if role.name not in tenant.service_roles)
        if new:
            keys = self._admin.issue_service_keys(tenant.database_name, new, tenant.keys_expire_at)
            store_service_keys(self._secrets, tenant.tenant_id, new, keys)
        return (*tenant.service_roles, *(role.name for role in new))
