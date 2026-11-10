"""What a customer package installs: the modules of its bundles, their dependencies and what Odoo adds by itself."""

import unittest

from saas.application.compute_package_closure import ComputePackageClosure
from saas.application.dtos import PackageClosureRequest
from saas.domain.errors import RequiredBundleNotIncludedError, UnknownModuleError
from saas.domain.package import PackageSpec
from saas.tests.fakes import FakeBundles, FakeManifests, manifest

KOREA = frozenset({'KR'})


class ManifestsWithCustomerModule(FakeManifests):
    def read_all(self):
        return dict(super().read_all(), customer_cafe001_loyalty=manifest('customer_cafe001_loyalty', ['sale']))


def closure(spec, countries=KOREA, manifests=None):
    return ComputePackageClosure(manifests or FakeManifests(), FakeBundles()).execute(PackageClosureRequest(spec, countries))


class ComputePackageClosureTest(unittest.TestCase):
    def test_the_install_set_holds_the_bundle_modules_their_dependencies_and_the_auto_installed_ones(self):
        result = closure(PackageSpec('cafe001', 1, ('platform.core', 'shop.sales')))
        self.assertEqual(result.modules, ('base', 'kr_sale', 'mail', 'sale'))
        self.assertEqual(result.module_count, 4)
        self.assertEqual(result.selected_modules, ('mail', 'sale'))
        self.assertEqual((result.tenant_id, result.revision), ('cafe001', 1))

    def test_the_company_country_decides_the_country_modules(self):
        self.assertEqual(closure(PackageSpec('cafe001', 1, ('platform.core', 'shop.sales')), frozenset()).modules, ('base', 'mail', 'sale'))

    def test_the_smallest_package_is_the_agent_platform_alone(self):
        result = closure(PackageSpec('cafe001', 1, ('platform.core',)))
        self.assertEqual((result.modules, result.tool_packs, result.setup), (('base', 'mail'), (), ()))

    def test_tool_packs_setup_steps_and_the_budget_come_from_the_package(self):
        result = closure(PackageSpec('cafe001', 2, ('platform.core', 'shop.sales', 'crm.pipeline'), model_budget_micro_usd=42))
        self.assertEqual(result.modules, ('base', 'crm', 'kr_sale', 'mail', 'sale'))
        self.assertEqual(result.tool_packs, ('crm.followup', 'shop.stock'))
        self.assertEqual(result.setup, ('warehouse',))
        self.assertEqual(result.model_budget_micro_usd, 42)

    def test_a_customer_module_is_installed_with_its_dependencies(self):
        spec = PackageSpec('cafe001', 1, ('platform.core',), custom_modules=('customer_cafe001_loyalty',))
        result = closure(spec, manifests=ManifestsWithCustomerModule())
        self.assertEqual(result.modules, ('base', 'customer_cafe001_loyalty', 'kr_sale', 'mail', 'sale'))
        self.assertEqual(result.selected_modules, ('mail', 'customer_cafe001_loyalty'))

    def test_a_customer_module_that_is_not_in_the_addon_folders_is_refused(self):
        with self.assertRaises(UnknownModuleError):
            closure(PackageSpec('cafe001', 1, ('platform.core',), custom_modules=('customer_cafe001_loyalty',)))

    def test_the_catalog_rules_are_checked_first(self):
        with self.assertRaises(RequiredBundleNotIncludedError):
            closure(PackageSpec('cafe001', 1, ('shop.sales',)))


if __name__ == '__main__':
    unittest.main()
