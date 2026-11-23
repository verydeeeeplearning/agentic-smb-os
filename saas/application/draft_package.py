"""Use cases for the first step of a delivery: see what can be sold, and draft the package of a customer.

A draft starts from the bundles the customer asked for. The bundles every package carries and the bundles the asked ones
require are added, and the draft says which ones it added, so the person who writes the package sees what the request
brings with it. Nothing is stored: the draft becomes a package only when it is used to create or change a tenant.
"""

from saas.application.dtos import BundleView, DraftPackageRequest, PackageDraft
from saas.application.ports import BundleCatalogPort
from saas.domain.intake import suggest_bundles


class DraftPackage:
    def __init__(self, bundles: BundleCatalogPort):
        self._bundles = bundles

    def execute(self, request: DraftPackageRequest) -> PackageDraft:
        catalog = self._bundles.load()
        suggestion = suggest_bundles(request.intake, catalog) if request.intake else None
        chosen = (*request.bundles, *(suggestion.matched_bundles if suggestion else ()))
        spec = catalog.draft(request.tenant_id, chosen, revision=request.revision, model_budget_micro_usd=request.model_budget_micro_usd)
        return PackageDraft(spec, tuple(bundle_id for bundle_id in spec.bundles if bundle_id not in chosen), suggestion)


class ListBundles:
    def __init__(self, bundles: BundleCatalogPort):
        self._bundles = bundles

    def execute(self) -> tuple[BundleView, ...]:
        return tuple(BundleView(bundle_id=bundle.bundle_id, title=bundle.title, required=bundle.required, modules=bundle.modules,
                                tool_packs=bundle.tool_packs, connectors=bundle.connectors, workflows=bundle.workflows,
                                requires=bundle.requires, setup=bundle.setup, checks=bundle.checks, covers=bundle.covers,
                                declared_by=bundle.declared_by, version=bundle.version)
                     for bundle in self._bundles.load().bundles)
