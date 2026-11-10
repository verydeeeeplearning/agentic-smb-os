"""Use case: move an active tenant to another plan.

Going up installs the apps the tenant database is missing. Going down never removes anything: the modules that the
new plan does not include stay installed and are locked. What is locked is always read from the database itself
(installed modules minus the modules of the plan), so a repeated or interrupted call ends in the same state. The tool
packs the new plan switches on are written to the database last: a pack that the plan no longer includes stops accepting new
work, while the definitions and drafts it made stay."""

import logging

from saas.application.compute_plan_closure import ComputePlanClosure
from saas.application.dtos import ChangeTenantPlanRequest, PlanClosureRequest, TenantView
from saas.application.errors import TenantModulesMismatchError
from saas.application.ports import (ManifestReaderPort, OdooRunnerPort, PlanCatalogPort, TenantAdminPort, TenantDatabasePort,
                                    TenantRegistryPort, ToolPackCatalogPort)
from saas.application.provision_tenant import COUNTRY
from saas.application.tenant_support import load_tenant, to_view
from saas.domain.tenant import TenantStatus
from saas.domain.tool_pack import tool_packs_of_plan

_logger = logging.getLogger(__name__)


class ChangePlan:
    def __init__(self, registry: TenantRegistryPort, databases: TenantDatabasePort, runner: OdooRunnerPort,
                 admin: TenantAdminPort, manifests: ManifestReaderPort, catalog: PlanCatalogPort, tool_packs: ToolPackCatalogPort):
        self._registry, self._databases, self._runner, self._admin = registry, databases, runner, admin
        self._catalog, self._closure, self._tool_packs = catalog, ComputePlanClosure(manifests, catalog), tool_packs

    def execute(self, request: ChangeTenantPlanRequest) -> TenantView:
        tenant = load_tenant(self._registry, request.tenant_id)
        tenant.require(TenantStatus.ACTIVE, 'a plan change')
        apps = self._catalog.load().selected_apps(request.target_plan)
        wanted = frozenset(self._closure.execute(PlanClosureRequest(request.target_plan, frozenset({COUNTRY}))).modules)
        packs = tool_packs_of_plan(self._catalog.load(), self._tool_packs.load(), request.target_plan, wanted)  # a bad catalog stops before any change
        database = tenant.database_name
        installed = self._databases.installed_modules(database)
        missing_apps = [app for app in apps if app not in installed]
        if missing_apps:
            _logger.info('tenant %s: installing %s for plan %s', tenant.tenant_id, missing_apps, request.target_plan)
            self._runner.install_modules(database, missing_apps)
            installed = self._databases.installed_modules(database)
        absent = wanted - installed
        if absent:
            raise TenantModulesMismatchError(f'plan {request.target_plan} needs {sorted(absent)} but they are not installed')
        locked = installed - wanted
        self._apply_locks(database, tenant.locked_modules, locked)
        self._admin.set_tool_packs(database, packs)  # written on every call, so a repeated call also repairs a missing or stale list
        changed = tenant.with_plan(request.target_plan, locked)
        self._registry.save(changed)
        _logger.info('tenant %s is on plan %s with %d locked modules', tenant.tenant_id, request.target_plan, len(locked))
        return to_view(changed)

    def _apply_locks(self, database: str, previously_locked: frozenset[str], locked: frozenset[str]) -> None:
        if locked - previously_locked:
            self._admin.set_modules_locked(database, locked - previously_locked, True)
        if previously_locked - locked:
            self._admin.set_modules_locked(database, previously_locked - locked, False)
