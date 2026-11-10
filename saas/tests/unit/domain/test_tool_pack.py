"""Tool pack rules of a plan. Pure Python, no Odoo and no database."""

import unittest

from saas.domain.errors import (DuplicatePlanToolPackError, DuplicateToolPackError, InvalidToolPackError, ToolPackModulesMissingError,
                                UnknownPlanError, UnknownToolPackError)
from saas.domain.plan import PlanCatalog, PlanTier
from saas.domain.tool_pack import ToolPackCatalog, ToolPackSpec, tool_packs_of_plan

STOCK = ToolPackSpec('inventory.replenishment', frozenset({'agentic_smb_replenishment', 'purchase_stock'}))
SALES = ToolPackSpec('sales.settlement', frozenset({'agentic_smb'}))
CORE = ToolPackSpec('core.synthetic', frozenset(), always_on=True)
MODULES = frozenset({'base', 'agentic_smb', 'agentic_smb_replenishment', 'purchase_stock'})


def catalog(*specs):
    return ToolPackCatalog(tuple(specs or (CORE, STOCK, SALES)))


class ToolPackSpecTest(unittest.TestCase):
    def test_a_pack_id_is_two_lower_case_words_joined_by_a_dot(self):
        for bad in ('', 'sales', 'Sales.settlement', 'sales.', '.settlement', 'sales.settle ment', 'sales.settlement.v2', 'sales-x.settlement'):
            with self.subTest(pack_id=bad), self.assertRaises(InvalidToolPackError):
                ToolPackSpec(bad, frozenset())

    def test_a_module_name_must_be_a_technical_name(self):
        for bad in ('', 'Sale', 'sale order', '1sale', 'sale/x'):
            with self.subTest(module=bad), self.assertRaises(InvalidToolPackError):
                ToolPackSpec('sales.settlement', frozenset({bad}))

    def test_always_on_must_be_true_or_false_not_text(self):
        for bad in ('no', 1, None):
            with self.subTest(always_on=bad), self.assertRaises(InvalidToolPackError):
                ToolPackSpec('sales.settlement', frozenset(), always_on=bad)

    def test_the_modules_are_kept_as_a_set(self):
        self.assertEqual(STOCK.requires_modules, frozenset({'agentic_smb_replenishment', 'purchase_stock'}))
        self.assertFalse(STOCK.always_on)
        self.assertTrue(CORE.always_on)


class ToolPackCatalogTest(unittest.TestCase):
    def test_a_pack_is_found_by_its_id(self):
        self.assertIs(catalog().get('sales.settlement'), SALES)
        self.assertEqual(catalog().ids(), ('core.synthetic', 'inventory.replenishment', 'sales.settlement'))

    def test_two_packs_with_the_same_id_are_refused(self):
        with self.assertRaises(DuplicateToolPackError):
            catalog(SALES, ToolPackSpec('sales.settlement', frozenset()))

    def test_an_unknown_pack_is_refused(self):
        with self.assertRaises(UnknownToolPackError):
            catalog().get('hr.payroll')

    def test_always_on_packs_are_listed_apart(self):
        self.assertEqual(catalog().always_on(), ('core.synthetic',))


class EnabledPacksTest(unittest.TestCase):
    def test_a_listed_pack_whose_modules_are_in_the_plan_is_enabled(self):
        self.assertEqual(catalog().enabled(['sales.settlement', 'inventory.replenishment'], MODULES),
                         ('inventory.replenishment', 'sales.settlement'))

    def test_a_pack_that_is_not_listed_stays_off_even_when_its_modules_are_there(self):
        self.assertEqual(catalog().enabled(['sales.settlement'], MODULES), ('sales.settlement',))
        self.assertEqual(catalog().enabled([], MODULES), ())

    def test_listing_a_pack_whose_module_is_missing_is_an_error_that_names_the_module(self):
        with self.assertRaises(ToolPackModulesMissingError) as raised:
            catalog().enabled(['inventory.replenishment'], MODULES - {'purchase_stock'})
        self.assertIn('purchase_stock', str(raised.exception))
        self.assertIn('inventory.replenishment', str(raised.exception))

    def test_listing_a_pack_the_catalog_does_not_know_is_an_error(self):
        with self.assertRaises(UnknownToolPackError):
            catalog().enabled(['hr.payroll'], MODULES)

    def test_a_pack_listed_twice_is_enabled_once(self):
        self.assertEqual(catalog().enabled(['sales.settlement', 'sales.settlement'], MODULES), ('sales.settlement',))

    def test_an_always_on_pack_needs_no_listing_and_is_not_added_to_the_list(self):
        self.assertEqual(catalog().enabled([], MODULES), ())
        self.assertEqual(catalog().enabled(['core.synthetic'], MODULES), ('core.synthetic',))


class PlanToolPacksTest(unittest.TestCase):
    def plans(self):
        return PlanCatalog((PlanTier('starter', ('sale',), ('sales.settlement',)), PlanTier('growth', ('crm',), ('inventory.replenishment',)),
                            PlanTier('full', ('mrp',))))

    def test_a_tier_without_packs_is_allowed_and_plans_are_cumulative(self):
        plans = self.plans()
        self.assertEqual(plans.selected_tool_packs('starter'), ('sales.settlement',))
        self.assertEqual(plans.selected_tool_packs('growth'), ('sales.settlement', 'inventory.replenishment'))
        self.assertEqual(plans.selected_tool_packs('full'), ('sales.settlement', 'inventory.replenishment'))

    def test_the_tool_packs_default_to_none_so_a_tier_can_be_written_without_them(self):
        self.assertEqual(PlanCatalog((PlanTier('starter', ('sale',)),)).selected_tool_packs('starter'), ())

    def test_a_pack_cannot_belong_to_two_tiers(self):
        with self.assertRaises(DuplicatePlanToolPackError):
            PlanCatalog((PlanTier('starter', ('sale',), ('sales.settlement',)), PlanTier('growth', ('crm',), ('sales.settlement',))))

    def test_an_unknown_plan_is_refused(self):
        with self.assertRaises(UnknownPlanError):
            self.plans().selected_tool_packs('enterprise')

    def test_the_packs_of_a_plan_are_checked_against_the_modules_of_that_plan(self):
        self.assertEqual(tool_packs_of_plan(self.plans(), catalog(), 'growth', MODULES), ('inventory.replenishment', 'sales.settlement'))

    def test_a_plan_that_lists_a_pack_its_modules_cannot_run_is_an_error(self):
        with self.assertRaises(ToolPackModulesMissingError):
            tool_packs_of_plan(self.plans(), catalog(), 'growth', frozenset({'base', 'agentic_smb'}))


if __name__ == '__main__':
    unittest.main()
