"""Use cases: what a plan installs, and what changes when a tenant moves between plans."""

from saas.application.dtos import PlanChangeRequest, PlanChangeResult, PlanClosure, PlanClosureRequest
from saas.application.ports import ManifestReaderPort, PlanCatalogPort
from saas.domain.plan import compute_install_closure, plan_change


class ComputePlanClosure:
    def __init__(self, manifests: ManifestReaderPort, catalog: PlanCatalogPort):
        self._manifests = manifests
        self._catalog = catalog

    def execute(self, request: PlanClosureRequest) -> PlanClosure:
        apps = self._catalog.load().selected_apps(request.plan_name)
        modules = compute_install_closure(apps, self._manifests.read_all(), request.company_countries)
        return PlanClosure(plan_name=request.plan_name, modules=tuple(sorted(modules)), module_count=len(modules))


class ComputePlanChange:
    def __init__(self, manifests: ManifestReaderPort, catalog: PlanCatalogPort):
        self._closure = ComputePlanClosure(manifests, catalog)

    def execute(self, request: PlanChangeRequest) -> PlanChangeResult:
        current = self._closure.execute(PlanClosureRequest(request.current_plan, request.company_countries))
        target = self._closure.execute(PlanClosureRequest(request.target_plan, request.company_countries))
        change = plan_change(frozenset(current.modules), frozenset(target.modules))
        return PlanChangeResult(install=tuple(sorted(change.install)), lock=tuple(sorted(change.lock)))
