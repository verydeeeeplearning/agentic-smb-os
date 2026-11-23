"""Use case: update the Odoo modules of every tenant of a cell, templates first, one tenant at a time.

Order. The templates come first (those of the plans, then the ones packages are copied from), because a tenant created
afterwards copies them. A template cannot be restored by this
control plane (its name is protected from drop and create), so it is updated on a copy first and only then in place. Then the
tenants go one after the other in id order, the first being the canary. Each tenant is suspended, dumped, updated, compared
with its state before the update and put back in service. If the update fails or loses rows of a data table, its database is
dropped and restored from the dump taken a moment before, and the tenant stays suspended: all tenants of a cell run the same
code, so only an operator can say when a tenant whose update failed is safe to resume.

Modules made for one customer. A tenant of a package is updated with the modules the applied revision of its package lists as
custom modules, besides the modules of the request. The templates and the other tenants are not.

Cells. A cell updates its own tenants only. The templates are copied by every cell, so only the shared cell updates them.

Isolation. Every tenant is handled inside its own try block, so nothing that happens to one tenant touches another. The
rollout stops once `max_failures` tenants failed, and the tenants after them are not started.

Rehearsal. The same steps on copies: the tenant's fresh dump is restored into a scratch database, the update runs there and
the scratch database is dropped. Nothing real is suspended, changed or restored, so it can run while the cell is serving."""

import logging
from collections.abc import Sequence
from dataclasses import replace

from saas.application.backup_tenant import BackupTenant
from saas.application.delivery_snapshots import DeliverySnapshots
from saas.application.dtos import (RestoreBackupRequest, TemplateUpgrade, TenantRequest, TenantUpgrade, UpgradeCellRequest,
                                   UpgradeReport)
from saas.application.errors import OdooCommandError, TenantNotFoundError
from saas.application.plan_upgrade import PlanUpgrade
from saas.application.ports import (ClockPort, OdooRunnerPort, PackageSpecPort, PlanCatalogPort, TenantDatabasePort,
                                    TenantRegistryPort)
from saas.application.restore_backup import RestoreBackup, error_text
from saas.application.suspend_tenant import ResumeTenant, SuspendTenant
from saas.domain.cell import DEFAULT_CELL, Cell
from saas.domain.config_summary import config_differences
from saas.domain.errors import CellDoesNotOwnTemplatesError
from saas.domain.fingerprint import loss_differences
from saas.domain.tenant import Tenant, TenantStatus
from saas.domain.upgrade import FAILURES, UpgradeOutcome, modules_to_update, must_stop, select_for_rollout
from saas.domain.upgrade_plan import UpgradePlan

_logger = logging.getLogger(__name__)
O = UpgradeOutcome


class _DataLost(Exception):
    def __init__(self, differences: tuple[str, ...]):
        super().__init__('the update lost data: ' + '; '.join(differences))
        self.differences = differences


class UpgradeCell:
    def __init__(self, registry: TenantRegistryPort, databases: TenantDatabasePort, runner: OdooRunnerPort, backup: BackupTenant,
                 restore: RestoreBackup, suspend: SuspendTenant, resume: ResumeTenant, catalog: PlanCatalogPort, clock: ClockPort,
                 *, cell: Cell, packages: PackageSpecPort, template_prefix: str, extra_templates: Sequence[str] = (),
                 required_modules: Sequence[str] = (), planner: PlanUpgrade | None = None,
                 snapshots: DeliverySnapshots | None = None, catalog_modules: Sequence[str] = ()):
        self._cell, self._packages = cell, packages
        self._registry, self._databases, self._runner = registry, databases, runner
        self._backup, self._restore, self._suspend, self._resume = backup, restore, suspend, resume
        self._catalog, self._clock, self._template_prefix = catalog, clock, template_prefix
        self._extra_templates = tuple(extra_templates)  # templates that belong to no plan, such as the one packages are copied from
        self._required_modules = tuple(required_modules)
        self._planner = planner
        self._snapshots = snapshots
        self._catalog_modules = tuple(catalog_modules)

    def execute(self, request: UpgradeCellRequest) -> UpgradeReport:
        if request.include_templates and self._cell.name != DEFAULT_CELL:
            raise CellDoesNotOwnTemplatesError(f'cell {self._cell.name} does not update the templates: every cell copies them, so the shared '
                                               'cell updates them. Run this with --no-templates, or in the shared cell.')
        selected, skipped = self._select(request)
        plan = self._preflight(request, selected)
        planned_tenants = {target.name: target for target in plan.tenants} if plan else {}
        templates = self._templates(request, plan) if request.include_templates else ()
        template_failed = any(O(item.outcome) in FAILURES for item in templates)
        results, failures, stopped = [], 0, template_failed
        for tenant in selected:
            target = planned_tenants.get(tenant.tenant_id)
            if target is not None and target.disposition != 'upgrade':
                results.append(self._result(tenant.tenant_id, O.SKIPPED, detail=target.disposition))
                continue
            if template_failed or (not request.rehearse and must_stop(failures, request.max_failures)):
                results.append(self._result(tenant.tenant_id, O.NOT_STARTED, detail='the rollout stopped before this tenant'))
                stopped = True
                continue
            if target is not None and target.suspend_first:
                current = self._registry.get(tenant.tenant_id)
                if current is None or current.status is not TenantStatus.SUSPENDED:
                    results.append(self._result(tenant.tenant_id, O.FAILED, detail='the tenant needs to remain suspended'))
                    failures += 1
                    continue
            try:
                requested = self._catalog_selection(tenant.database_name) if request.use_catalog else (
                    target.modules if target is not None else request.modules)
                modules = self._modules_of(tenant, requested)
            except Exception as error:
                results.append(self._result(tenant.tenant_id, O.FAILED, detail=error_text(error)))
                failures += 1
                continue
            item = self._rehearse(tenant, modules) if request.rehearse else self._upgrade(tenant, modules)
            results.append(item)
            if O(item.outcome) in FAILURES:
                failures += 1
        results.extend(self._result(tenant.tenant_id, O.SKIPPED, detail=reason) for tenant, reason in skipped)
        return UpgradeReport(rehearsal=request.rehearse, templates=tuple(templates), tenants=tuple(results), stopped=stopped)

    def _preflight(self, request: UpgradeCellRequest, selected: Sequence[Tenant]) -> UpgradePlan | None:
        if request.plan is None:
            return None
        if self._planner is None:
            raise ValueError('this control plane has no upgrade planner')
        plan = self._planner.validate(request.plan)
        if plan.templates_first and self._cell.name == DEFAULT_CELL and not request.include_templates:
            raise ValueError('this rollout must update the shared templates first')
        planned = {target.name: target for target in plan.tenants}
        for tenant in selected:
            target = planned.get(tenant.tenant_id)
            if target is None or target.database != tenant.database_name:
                raise ValueError(f'tenant {tenant.tenant_id} has changed; review a fresh plan')
            if target.suspend_first and tenant.status is TenantStatus.ACTIVE:
                raise ValueError(f'suspend tenant {tenant.tenant_id} before switching to the new code')
        return plan

    def _catalog_selection(self, database):
        installed = self._databases.installed_modules(database) | set(self._required_modules)
        return modules_to_update(self._catalog_modules, installed)

    # ------------------------------------------------------------------ which tenants
    def _select(self, request: UpgradeCellRequest):
        for tenant_id in request.tenants:  # an unknown id stops everything before the first change
            if self._registry.get(tenant_id) is None:
                raise TenantNotFoundError(tenant_id)
        return select_for_rollout(self._registry.list_all(), request.tenants)

    def _modules_of(self, tenant: Tenant, requested: Sequence[str]) -> tuple[str, ...]:
        """What Odoo is asked to update in the database of this tenant: the modules of the request, and the modules made for the
        customer that the applied package revision lists. A tenant on a plan, or whose applied revision is not stored, has none."""
        revision = tenant.package_revision
        if revision is None:
            return tuple(requested)
        specs = self._packages.list_package_specs(tenant.tenant_id)
        own = specs[revision - 1].custom_modules if len(specs) >= revision else ()
        return tuple(dict.fromkeys([*requested, *own]))

    @staticmethod
    def _result(tenant_id: str, outcome: UpgradeOutcome, backup: str | None = None, differences: Sequence[str] = (), detail: str = '',
                seconds: float = 0.0) -> TenantUpgrade:
        return TenantUpgrade(tenant_id, outcome.value, backup, tuple(differences), detail, seconds)

    def _stamp(self) -> str:
        return f'{self._clock.now():%Y%m%d%H%M%S}'

    def _drop_quietly(self, database: str) -> None:
        try:
            self._databases.drop(database)
        except Exception as error:  # a scratch database that stays is a nuisance, and must not hide the real result
            _logger.warning('could not drop scratch database %s: %s', database, error)

    # ------------------------------------------------------------------ templates
    def _templates(self, request: UpgradeCellRequest, plan: UpgradePlan | None) -> tuple[TemplateUpgrade, ...]:
        results = []
        plan_templates = [f'{self._template_prefix}{plan}' for plan in self._catalog.load().names()]
        targets = {target.database: target for target in plan.templates} if plan else {}
        databases = targets if plan else dict.fromkeys([*plan_templates, *self._extra_templates])
        for database in databases:
            target = targets.get(database)
            if target is not None and target.disposition != 'upgrade':
                results.append(TemplateUpgrade(database, O.SKIPPED.value, target.disposition))
                continue
            if not self._databases.exists(database):
                results.append(TemplateUpgrade(database, O.SKIPPED.value, 'the template database does not exist'))
                continue
            try:
                modules = self._catalog_selection(database) if request.use_catalog else (
                    target.modules if target is not None else request.modules)
            except Exception as error:
                results.append(TemplateUpgrade(database, O.FAILED.value, error_text(error)))
                break
            item = self._template(database, modules, request.rehearse)
            results.append(item)
            if O(item.outcome) in FAILURES:
                break  # no tenant is created or changed on a template that does not update
        return tuple(results)

    def _template(self, database: str, modules: Sequence[str], rehearse: bool) -> TemplateUpgrade:
        scratch = f'smb_os_bk_tpl_{database.removeprefix(self._template_prefix)}_{self._stamp()}'
        try:
            self._databases.clone(database, scratch)
            self._update_and_compare(scratch, modules)
        except Exception as error:
            return TemplateUpgrade(database, O.REHEARSAL_FAILED.value, f'the update failed on a copy: {error_text(error)}')
        finally:
            self._drop_quietly(scratch)
        if rehearse:
            return TemplateUpgrade(database, O.REHEARSAL_PASSED.value, 'the update works on a copy; the template was not changed')
        try:
            self._update_and_compare(database, modules)
        except Exception as error:
            return TemplateUpgrade(database, O.FAILED.value, f'the update worked on a copy but failed in place; rebuild the template: {error_text(error)}')
        return TemplateUpgrade(database, O.UPGRADED.value, '')

    def _update_and_compare(self, database: str, modules: Sequence[str]) -> None:
        before = self._databases.fingerprint(database)
        self._update_modules(database, modules)
        differences = loss_differences(before, self._databases.fingerprint(database))
        if differences:
            raise _DataLost(differences)

    def _update_modules(self, database: str, modules: Sequence[str]) -> None:
        if self._required_modules:
            installed = self._databases.installed_modules(database)
            missing = tuple(name for name in self._required_modules if name not in installed)
            if missing:
                self._runner.install_modules(database, missing)
                absent = set(missing) - self._databases.installed_modules(database)
                if absent:
                    raise OdooCommandError(f'required modules not installed: {", ".join(sorted(absent))}')
        if modules:
            self._runner.upgrade_modules(database, modules)

    def _update_tenant(self, tenant, database, modules, before, *, rehearsal=False) -> str:
        phase = 'rehearsal' if rehearsal else 'upgrade'
        event = phase + '_after'
        snapshots = self._snapshots
        previous = snapshots.baseline(tenant, phase + '_before', database=database) if snapshots else None
        try:
            self._update_modules(database, modules)
            differences = loss_differences(before, self._databases.fingerprint(database))
        except Exception as error:
            if snapshots:
                snapshots.failed(tenant, event, error)
            raise
        if snapshots:
            after = snapshots.capture(tenant, event, database=database)
            differences += config_differences(previous, after.summary)
            snapshots.record(replace(after, error=after.error or 'DataLost') if differences else after)
        if differences:
            raise _DataLost(differences)
        return 'configuration comparison skipped because there was no readable baseline' if snapshots and previous is None else ''

    # ------------------------------------------------------------------ tenants
    def _upgrade(self, tenant: Tenant, modules: Sequence[str]) -> TenantUpgrade:
        started, tenant_id, database = self._clock.now(), tenant.tenant_id, tenant.database_name
        was_active = tenant.status is TenantStatus.ACTIVE

        def done(outcome, backup=None, differences=(), detail=''):
            return self._result(tenant_id, outcome, backup, differences, detail, (self._clock.now() - started).total_seconds())

        try:
            if was_active:
                self._suspend.execute(TenantRequest(tenant_id))
        except Exception as error:
            return done(O.FAILED, detail=f'the tenant could not be suspended, nothing was changed: {error_text(error)}')
        try:
            record = self._backup.execute(TenantRequest(tenant_id))
            before = self._databases.fingerprint(database)
        except Exception as error:  # nothing was changed yet, so the tenant simply goes back into service
            return done(O.BACKUP_FAILED, detail=self._back_into_service(tenant_id, was_active, error_text(error)))
        try:
            detail = self._update_tenant(tenant, database, modules, before)
        except Exception as error:
            return self._roll_back(tenant, record, error, done)
        if was_active:
            try:
                self._resume.execute(TenantRequest(tenant_id))
            except Exception as error:
                return done(O.UPGRADED_NOT_RESUMED, record.location, detail=f'the update worked but the tenant could not be resumed: {error_text(error)}')
        return done(O.UPGRADED, record.location, detail=detail)

    def _back_into_service(self, tenant_id: str, was_active: bool, reason: str) -> str:
        if not was_active:
            return reason
        try:
            self._resume.execute(TenantRequest(tenant_id))
        except Exception as error:
            return f'{reason}; the tenant could not be resumed either: {error_text(error)}'
        return reason

    def _roll_back(self, tenant: Tenant, record, error: Exception, done) -> TenantUpgrade:
        differences = error.differences if isinstance(error, _DataLost) else ()
        reason = error_text(error)
        _logger.warning('tenant %s: the update failed (%s); restoring %s', tenant.tenant_id, reason, record.location)
        try:
            self._databases.drop(tenant.database_name)
            self._restore.execute(RestoreBackupRequest(tenant.tenant_id, location=record.location, kind=record.kind, keep=True))
        except Exception as restore_error:
            return done(O.ROLLBACK_FAILED, record.location, differences,
                        f'{reason}; restoring the backup failed too: {error_text(restore_error)}')
        return done(O.ROLLED_BACK, record.location, differences, reason)

    # ------------------------------------------------------------------ rehearsal
    def _rehearse(self, tenant: Tenant, modules: Sequence[str]) -> TenantUpgrade:
        started, tenant_id = self._clock.now(), tenant.tenant_id
        scratch, location = f'smb_os_bk_rh_{tenant_id}_{self._stamp()}', None

        def done(outcome, differences=(), detail=''):
            return self._result(tenant_id, outcome, location, differences, detail, (self._clock.now() - started).total_seconds())

        try:
            view = self._backup.execute(TenantRequest(tenant_id))
            location = view.location
            self._restore.execute(RestoreBackupRequest(tenant_id, location=location, kind=view.kind, target_database=scratch, keep=True))
            detail = self._update_tenant(tenant, scratch, modules, self._databases.fingerprint(scratch), rehearsal=True)
        except _DataLost as lost:
            return done(O.REHEARSAL_FAILED, lost.differences, str(lost))
        except Exception as error:
            return done(O.REHEARSAL_FAILED, detail=error_text(error))
        finally:
            self._drop_quietly(scratch)
        return done(O.REHEARSAL_PASSED, detail=detail or 'the dump restores and the update works on the copy')
