"""Use case: what a customer package installs and switches on."""

from saas.application.dtos import PackageClosure, PackageClosureRequest
from saas.application.ports import BundleCatalogPort, ManifestReaderPort
from saas.domain.plan import compute_install_closure


class ComputePackageClosure:
    def __init__(self, manifests: ManifestReaderPort, bundles: BundleCatalogPort):
        self._manifests = manifests
        self._bundles = bundles

    def execute(self, request: PackageClosureRequest) -> PackageClosure:
        spec = request.spec
        contents = self._bundles.load().resolve(spec)  # the catalog rules come first; a refused package installs nothing
        modules = compute_install_closure(contents.modules, self._manifests.read_all(), request.company_countries)
        return PackageClosure(
            tenant_id=spec.tenant_id, revision=spec.revision, modules=tuple(sorted(modules)), module_count=len(modules),
            selected_modules=contents.modules, tool_packs=contents.tool_packs, workflows=contents.workflows,
            connectors=contents.connectors, setup=contents.setup, model_budget_micro_usd=contents.model_budget_micro_usd)
