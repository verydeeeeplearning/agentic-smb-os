"""Use cases for the first step of a delivery: see what can be sold, and draft the package of a customer.

A draft starts from the bundles the customer asked for. The bundles every package carries and the bundles the asked ones
require are added, and the draft says which ones it added, so the person who writes the package sees what the request
brings with it. Nothing is stored: the draft becomes a package only when it is used to create or change a tenant.
"""

from saas.application.dtos import BundleView, DraftPackageRequest, PackageDraft
from saas.application.ports import BundleCatalogPort


class DraftPackage:
    def __init__(self, bundles: BundleCatalogPort):
        self._bundles = bundles

    def execute(self, request: DraftPackageRequest) -> PackageDraft:
        spec = self._bundles.load().draft(request.tenant_id, request.bundles, revision=request.revision,
                                          model_budget_micro_usd=request.model_budget_micro_usd)
        asked = set(request.bundles)
        return PackageDraft(spec, tuple(bundle_id for bundle_id in spec.bundles if bundle_id not in asked))


class ListBundles:
    def __init__(self, bundles: BundleCatalogPort):
        self._bundles = bundles

    def execute(self) -> tuple[BundleView, ...]:
        return tuple(BundleView(bundle_id=bundle.bundle_id, title=bundle.title, required=bundle.required, modules=bundle.modules,
                                tool_packs=bundle.tool_packs, connectors=bundle.connectors, workflows=bundle.workflows,
                                requires=bundle.requires, setup=bundle.setup, checks=bundle.checks)
                     for bundle in self._bundles.load().bundles)
