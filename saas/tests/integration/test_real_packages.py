"""The shipped bundle catalog against the real Odoo manifests in this repository (no database, no Odoo process)."""

import unittest
from pathlib import Path

from saas.application.compute_package_closure import ComputePackageClosure
from saas.application.dtos import PackageClosureRequest
from saas.domain.acceptance import acceptance_items
from saas.domain.package import PackageSpec
from saas.infrastructure.addon_bundle_declarations import AddonBundleDeclarationReader
from saas.infrastructure.bundle_catalog_json import JsonBundleCatalogReader
from saas.infrastructure.manifest_reader import OdooManifestReader
from saas.infrastructure.tool_pack_catalog_json import JsonToolPackCatalogReader

ROOT = Path(__file__).resolve().parents[3]
ADDON_PATHS = [ROOT / 'odoo' / 'addons', ROOT / 'addons', ROOT / 'custom_addons']
KOREA = frozenset({'KR'})


class RealPackagesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundles = JsonBundleCatalogReader(ROOT / 'saas' / 'config' / 'bundles.json',
                                               AddonBundleDeclarationReader([ROOT / 'custom_addons']).load)
        cls.catalog = cls.bundles.load()
        cls.packs = JsonToolPackCatalogReader(ROOT / 'saas' / 'config' / 'tool_packs.json').load()
        cls.closure = ComputePackageClosure(OdooManifestReader(ADDON_PATHS), cls.bundles)

    def with_requirements(self, bundle_id):
        """The smallest package that carries one bundle: the required bundles, the bundle, and everything it requires."""
        chosen, queue = list(self.catalog.required()), [bundle_id]
        while queue:
            current = queue.pop()
            if current not in chosen:
                chosen.append(current)
                queue.extend(self.catalog.get(current).requires)
        return PackageSpec('cafe001', 1, tuple(chosen))

    def modules(self, spec):
        return frozenset(self.closure.execute(PackageClosureRequest(spec, KOREA)).modules)

    def test_the_smallest_package_holds_the_agent_platform_and_no_business_app(self):
        modules = self.modules(PackageSpec('cafe001', 1, ('platform.core',)))
        self.assertLessEqual({'agentic_smb', 'agentic_smb_rules', 'product'}, modules)
        self.assertFalse(modules & {'sale', 'stock', 'purchase', 'account', 'point_of_sale'})

    def test_a_module_without_dependencies_that_installs_itself_is_part_of_every_package(self):
        """Odoo gives such a module the dependency `base` and installs it with the first module, so a real database has it.

        Found by building the smallest template with real Odoo: the database held base_report_wkhtmltox and the computed set did not."""
        self.assertIn('base_report_wkhtmltox', self.modules(PackageSpec('cafe001', 1, ('platform.core',))))

    def test_every_bundle_installs_and_its_tool_packs_can_run(self):
        for bundle in self.catalog.bundles:
            with self.subTest(bundle=bundle.bundle_id):
                spec = self.with_requirements(bundle.bundle_id)
                modules = self.modules(spec)
                self.assertLessEqual(set(bundle.modules), modules)
                self.assertLessEqual(set(bundle.tool_packs), set(self.packs.enabled(self.catalog.resolve(spec).tool_packs, modules)))

    def test_the_pos_sales_package_brings_sales_stock_and_their_link(self):
        modules = self.modules(self.with_requirements('pos.toss_sales'))
        self.assertLessEqual({'agentic_smb', 'agentic_smb_pos_sales', 'sale_management', 'stock', 'sale_stock'}, modules)
        self.assertNotIn('purchase', modules)

    def test_every_package_includes_korean_and_owner_setup_in_the_fixed_order(self):
        self.assertEqual(self.catalog.resolve(PackageSpec('cafe001', 1, ('platform.core',))).setup, ('korean_language', 'owner_role'))
        self.assertEqual(self.catalog.resolve(self.with_requirements('pos.toss_sales')).setup,
                         ('company_currency_krw', 'warehouse', 'korean_language', 'owner_role'))
        for bundle in self.catalog.bundles:
            items = acceptance_items(self.catalog, self.with_requirements(bundle.bundle_id))
            self.assertIn('platform.core:setup_done', [item.key for item in items])

    def test_adding_a_bundle_never_removes_a_module(self):
        """A template of the smallest package can therefore be the starting point of every package."""
        core = self.modules(PackageSpec('cafe001', 1, ('platform.core',)))
        everything = self.modules(PackageSpec('cafe001', 1, self.catalog.ids()))
        self.assertLessEqual(core, everything)
        for bundle in self.catalog.bundles:
            with self.subTest(bundle=bundle.bundle_id):
                self.assertLessEqual(core, self.modules(self.with_requirements(bundle.bundle_id)))
                self.assertLessEqual(self.modules(self.with_requirements(bundle.bundle_id)), everything)


if __name__ == '__main__':
    unittest.main()
