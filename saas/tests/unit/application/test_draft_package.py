"""Use cases: list what can be sold, and draft the package of a customer from the bundles the customer asked for."""

import unittest

from saas.application.draft_package import DraftPackage, ListBundles
from saas.application.dtos import DraftPackageRequest
from saas.domain.errors import InvalidTenantIdError, UnknownBundleError
from saas.domain.package import PackageSpec
from saas.tests.fakes import FakeBundles

CORE, SALES, CRM = 'platform.core', 'shop.sales', 'crm.pipeline'


class DraftPackageTest(unittest.TestCase):
    def draft(self, *bundles, **options):
        return DraftPackage(FakeBundles()).execute(DraftPackageRequest('cafe1', tuple(bundles), **options))

    def test_the_draft_adds_the_agent_platform_and_what_the_asked_bundles_require_and_says_what_it_added(self):
        draft = self.draft(CRM)
        self.assertEqual(draft.spec, PackageSpec('cafe1', 1, (CORE, SALES, CRM), workflows=('shop.daily_close',)))
        self.assertEqual(draft.added_bundles, (CORE, SALES))

    def test_nothing_is_added_to_a_request_that_is_already_complete(self):
        self.assertEqual(self.draft(SALES, CORE).added_bundles, ())
        self.assertEqual(self.draft(SALES, CORE).spec.bundles, (CORE, SALES))  # the order of the catalog

    def test_the_revision_and_the_model_budget_are_taken_from_the_request(self):
        spec = self.draft(SALES, revision=3, model_budget_micro_usd=500_000).spec
        self.assertEqual((spec.revision, spec.model_budget_micro_usd), (3, 500_000))

    def test_a_bundle_the_catalog_does_not_have_or_a_bad_customer_id_is_refused(self):
        with self.assertRaises(UnknownBundleError):
            self.draft('shop.unknown')
        with self.assertRaises(InvalidTenantIdError):
            DraftPackage(FakeBundles()).execute(DraftPackageRequest('Cafe 1', (SALES,)))


class ListBundlesTest(unittest.TestCase):
    def test_every_bundle_is_listed_in_the_order_of_the_catalog_with_what_it_brings_and_what_it_asks_to_be_checked(self):
        bundles = ListBundles(FakeBundles()).execute()
        self.assertEqual([bundle.bundle_id for bundle in bundles], [CORE, SALES, CRM, 'inventory.replenishment'])
        sales = bundles[1]
        self.assertEqual((sales.title, sales.required, sales.modules, sales.tool_packs, sales.workflows, sales.requires, sales.setup, sales.checks),
                         ('Shop sales', False, ('sale',), ('shop.stock',), ('shop.daily_close',), (), ('warehouse',), ('connection_registered',)))
        self.assertEqual((bundles[0].required, bundles[2].requires), (True, (SALES,)))
        self.assertEqual(bundles[3].checks, ('replenishment_account_joined', 'replenishment_environment_registered', 'replenishment_monitor_enabled'))


if __name__ == '__main__':
    unittest.main()
