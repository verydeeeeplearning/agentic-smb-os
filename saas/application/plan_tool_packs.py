"""Use case: which tool packs a plan switches on."""

from saas.application.compute_plan_closure import ComputePlanClosure
from saas.application.dtos import PlanClosureRequest, PlanToolPacks, PlanToolPacksRequest
from saas.application.ports import ManifestReaderPort, PlanCatalogPort, ToolPackCatalogPort
from saas.domain.tool_pack import tool_packs_of_plan


class ShowPlanToolPacks:
    def __init__(self, manifests: ManifestReaderPort, catalog: PlanCatalogPort, tool_packs: ToolPackCatalogPort):
        self._catalog, self._tool_packs, self._closure = catalog, tool_packs, ComputePlanClosure(manifests, catalog)

    def execute(self, request: PlanToolPacksRequest) -> PlanToolPacks:
        modules = frozenset(self._closure.execute(PlanClosureRequest(request.plan_name, request.company_countries)).modules)
        packs = self._tool_packs.load()
        return PlanToolPacks(request.plan_name, tool_packs_of_plan(self._catalog.load(), packs, request.plan_name, modules), packs.always_on(modules))
