"""Feature bundles and customer packages. Pure Python, no Odoo and no database."""

import unittest

from saas.domain.errors import (BundleRequirementCycleError, BundleRequirementNotIncludedError, DuplicateBundleError, EmptyCatalogError,
                                InvalidBundleError, InvalidCustomModuleError, InvalidPackageSpecError, InvalidTenantIdError,
                                RequiredBundleMissingError, RequiredBundleNotIncludedError, ToolPackModulesMissingError,
                                UndeclaredConnectorError, UndeclaredWorkflowError, UnknownBundleError)
from saas.domain.package import (ACCEPTANCE_CHECKS, CROSS_CHECKS, SETUP_STEPS, BundleCatalog, BundleSpec, CrossCheck, PackageSpec,
                                 choose_template)
from saas.domain.tool_pack import ToolPackCatalog, ToolPackSpec

CORE = BundleSpec('platform.core', 'Agent platform', modules=('agentic_smb',), required=True)
SALES = BundleSpec('sales.orders', 'Sales orders', modules=('sale_management', 'contacts'))
STOCK = BundleSpec('inventory.stock', 'Stock', modules=('stock',), setup=('warehouse',))
POS = BundleSpec('pos.toss_sales', 'Toss POS sales', modules=('agentic_smb_pos_sales',), tool_packs=('pos.sales',),
                 connectors=('toss_place',), workflows=('pos.daily_close',), requires=('sales.orders', 'inventory.stock'),
                 setup=('warehouse', 'company_currency_krw'))


def catalog(*bundles):
    return BundleCatalog(tuple(bundles or (CORE, SALES, STOCK, POS)))


def spec(*bundles, **options):
    return PackageSpec('cafe001', options.pop('revision', 1), tuple(bundles or ('platform.core',)), **options)


class BundleSpecTest(unittest.TestCase):
    def test_a_bundle_id_is_two_lower_case_words_joined_by_a_dot(self):
        for bad in ('', 'sales', 'Sales.orders', 'sales.', '.orders', 'sales.or ders', 'sales.orders.v2', 7):
            with self.subTest(bundle_id=bad), self.assertRaises(InvalidBundleError):
                BundleSpec(bad, 'Title')

    def test_a_title_is_a_text_of_1_to_100_characters(self):
        for bad in ('', '   ', 'x' * 101, None, 5):
            with self.subTest(title=bad), self.assertRaises(InvalidBundleError):
                BundleSpec('sales.orders', bad)

    def test_every_name_in_a_bundle_has_the_form_of_its_kind(self):
        for field, bad in (('modules', 'Sale'), ('modules', 'sale order'), ('modules', 'agentic_smb_lab'),
                           ('tool_packs', 'possales'), ('tool_packs', 'Pos.sales'),
                           ('connectors', 'Toss'), ('connectors', 'toss.place'), ('workflows', 'daily'), ('requires', 'sales'),
                           ('setup', 'format_disk')):
            with self.subTest(field=field, value=bad), self.assertRaises(InvalidBundleError):
                BundleSpec('sales.orders', 'Title', **{field: (bad,)})

    def test_a_name_listed_twice_is_refused(self):
        for field, value in (('modules', 'stock'), ('tool_packs', 'pos.sales'), ('connectors', 'toss_place'),
                             ('workflows', 'pos.daily_close'), ('requires', 'inventory.stock'), ('setup', 'warehouse')):
            with self.subTest(field=field), self.assertRaises(InvalidBundleError):
                BundleSpec('sales.orders', 'Title', **{field: (value, value)})

    def test_a_bundle_cannot_require_itself_and_required_is_true_or_false(self):
        with self.assertRaises(InvalidBundleError):
            BundleSpec('sales.orders', 'Title', requires=('sales.orders',))
        for bad in ('yes', 1, None):
            with self.subTest(required=bad), self.assertRaises(InvalidBundleError):
                BundleSpec('sales.orders', 'Title', required=bad)

    def test_the_known_setup_steps_have_one_fixed_order(self):
        self.assertEqual(SETUP_STEPS, ('company_currency_krw', 'chart_of_accounts_kr', 'warehouse', 'korean_language', 'owner_role',
                                       'work_calendar_seoul'))
        self.assertEqual(BundleSpec('platform.core', 'Core', setup=('korean_language',)).setup, ('korean_language',))

    def test_the_acceptance_checks_a_bundle_may_declare_have_one_fixed_order(self):
        self.assertEqual(ACCEPTANCE_CHECKS, ('store_ready', 'run_account_joined', 'collect_account_joined', 'connection_registered',
                                             'catalog_collected', 'orders_collected', 'day_reconciled', 'replenishment_account_joined',
                                             'replenishment_environment_registered', 'replenishment_monitor_enabled', 'default_taxes_kr'))

    def test_a_bundle_declares_only_acceptance_checks_the_control_plane_can_judge_and_each_once(self):
        self.assertEqual(BundleSpec('sales.orders', 'Title').checks, ())
        self.assertEqual(BundleSpec('sales.orders', 'Title', checks=('store_ready',)).checks, ('store_ready',))
        # modules_installed follows from the modules of a bundle; it is never declared
        for bad in (('store_opened',), ('store_ready', 'store_ready'), ('modules_installed',), 'store_ready', (7,)):
            with self.subTest(checks=bad), self.assertRaises(InvalidBundleError):
                BundleSpec('sales.orders', 'Title', checks=bad)


class BundleCatalogTest(unittest.TestCase):
    def test_a_catalog_needs_bundles_and_one_that_every_package_carries(self):
        with self.assertRaises(EmptyCatalogError):
            BundleCatalog(())
        with self.assertRaises(RequiredBundleMissingError):
            catalog(SALES, STOCK)

    def test_the_same_bundle_twice_is_refused(self):
        with self.assertRaises(DuplicateBundleError):
            catalog(CORE, SALES, SALES)

    def test_a_requirement_must_be_a_bundle_of_the_catalog(self):
        with self.assertRaises(UnknownBundleError):
            catalog(CORE, POS)

    def test_requirements_that_form_a_circle_are_refused(self):
        first = BundleSpec('loop.first', 'First', requires=('loop.second',))
        second = BundleSpec('loop.second', 'Second', requires=('loop.third',))
        third = BundleSpec('loop.third', 'Third', requires=('loop.first',))
        with self.assertRaises(BundleRequirementCycleError):
            catalog(CORE, first, second, third)

    def test_bundles_are_found_by_id_and_the_required_ones_are_listed(self):
        self.assertIs(catalog().get('inventory.stock'), STOCK)
        self.assertEqual(catalog().ids(), ('platform.core', 'sales.orders', 'inventory.stock', 'pos.toss_sales'))
        self.assertEqual(catalog().required(), ('platform.core',))
        with self.assertRaises(UnknownBundleError):
            catalog().get('sales.unknown')


class PackageSpecTest(unittest.TestCase):
    def test_the_tenant_id_follows_the_rule_of_tenants(self):
        for bad in ('', 'Cafe001', 'ab', '1cafe', 'cafe_001', 'a' * 25):
            with self.subTest(tenant_id=bad), self.assertRaises(InvalidTenantIdError):
                PackageSpec(bad, 1, ('platform.core',))

    def test_a_revision_is_a_whole_number_from_1(self):
        for bad in (0, -1, 1.0, '1', True, None):
            with self.subTest(revision=bad), self.assertRaises(InvalidPackageSpecError):
                spec(revision=bad)

    def test_a_package_lists_at_least_one_bundle_and_each_only_once(self):
        with self.assertRaises(InvalidPackageSpecError):
            PackageSpec('cafe001', 1, ())
        with self.assertRaises(InvalidPackageSpecError):
            spec('platform.core', 'platform.core')
        with self.assertRaises(InvalidPackageSpecError):
            PackageSpec('cafe001', 1, ['platform.core'])  # a list could be changed after the checks

    def test_a_customer_module_carries_the_id_of_its_customer(self):
        good = spec(custom_modules=('customer_cafe001_loyalty', 'customer_cafe001_reports2'))
        self.assertEqual(good.custom_modules, ('customer_cafe001_loyalty', 'customer_cafe001_reports2'))
        for bad in ('loyalty', 'customer_cafe002_loyalty', 'customer_cafe001_', 'customer_cafe001_Loyalty', 'customer_cafe0010_x',
                    'agentic_smb', 'customer_cafe001_' + 'x' * 33):
            with self.subTest(module=bad), self.assertRaises(InvalidCustomModuleError):
                spec(custom_modules=(bad,))
        with self.assertRaises(InvalidPackageSpecError):
            spec(custom_modules=('customer_cafe001_loyalty', 'customer_cafe001_loyalty'))

    def test_a_customer_module_that_is_not_a_name_is_refused_as_a_bad_package(self):
        for bad in (['customer_cafe001_loyalty'], {'name': 'customer_cafe001_loyalty'}, 7, None):
            with self.subTest(module=bad), self.assertRaises(InvalidPackageSpecError):
                PackageSpec.from_record({'tenant_id': 'cafe001', 'revision': 1, 'bundles': ['platform.core'], 'custom_modules': [bad]})

    def test_the_model_budget_is_missing_or_a_whole_number_of_micro_dollars(self):
        self.assertIsNone(spec().model_budget_micro_usd)
        self.assertEqual(spec(model_budget_micro_usd=0).model_budget_micro_usd, 0)
        for bad in (-1, 1.5, '100', True):
            with self.subTest(budget=bad), self.assertRaises(InvalidPackageSpecError):
                spec(model_budget_micro_usd=bad)

    def test_the_model_budget_fits_the_column_that_stores_it(self):
        """The gateway keeps the limit in a bigint. A larger number would only fail after the modules were installed."""
        self.assertEqual(spec(model_budget_micro_usd=2 ** 63 - 1).model_budget_micro_usd, 2 ** 63 - 1)
        for bad in (2 ** 63, 10 ** 30):
            with self.subTest(budget=bad), self.assertRaises(InvalidPackageSpecError):
                spec(model_budget_micro_usd=bad)

    def test_the_customer_modules_are_a_tuple(self):
        with self.assertRaises(InvalidPackageSpecError):
            spec(custom_modules=['customer_cafe001_loyalty'])

    def test_a_spec_becomes_plain_data_and_comes_back_equal(self):
        full = spec('platform.core', 'sales.orders', revision=3, custom_modules=('customer_cafe001_loyalty',),
                    workflows=('pos.daily_close',), connectors=('toss_place',), model_budget_micro_usd=500_000)
        record = full.as_record()
        self.assertEqual(record, {'tenant_id': 'cafe001', 'revision': 3, 'bundles': ['platform.core', 'sales.orders'],
                                  'custom_modules': ['customer_cafe001_loyalty'], 'workflows': ['pos.daily_close'],
                                  'connectors': ['toss_place'], 'limits': {'model_budget_micro_usd': 500_000}})
        self.assertEqual(PackageSpec.from_record(record), full)
        self.assertEqual(PackageSpec.from_record({'tenant_id': 'cafe001', 'revision': 1, 'bundles': ['platform.core']}), spec())

    def test_a_spec_may_name_the_cell_of_the_customer_and_a_spec_that_names_none_is_unchanged(self):
        named = spec('platform.core', cell='cafe001cell')
        self.assertEqual(named.cell, 'cafe001cell')
        self.assertEqual(named.as_record()['cell'], 'cafe001cell')
        self.assertEqual(PackageSpec.from_record(named.as_record()), named)
        self.assertNotIn('cell', spec().as_record())                    # an item that says nothing is left out
        self.assertEqual(spec().digest(), PackageSpec.from_record({'tenant_id': 'cafe001', 'revision': 1, 'bundles': ['platform.core']}).digest())
        self.assertNotEqual(named.digest(), spec().digest())            # another cell is another content
        for bad in ('Cafe', 'ab', '', 'cell_1', 5):
            with self.subTest(cell=bad), self.assertRaises(InvalidPackageSpecError):
                spec(cell=bad)

    def test_data_with_an_unknown_or_a_missing_item_is_refused(self):
        base = {'tenant_id': 'cafe001', 'revision': 1, 'bundles': ['platform.core']}
        for bad in (dict(base, plan='starter'), dict(base, limits={'agents': 3}), dict(base, limits=5), dict(base, bundles='platform.core'),
                    {'tenant_id': 'cafe001', 'bundles': ['platform.core']}, {'tenant_id': 'cafe001', 'revision': 1}, [], 'cafe001'):
            with self.subTest(record=bad), self.assertRaises(InvalidPackageSpecError):
                PackageSpec.from_record(bad)

    def test_the_digest_names_the_content(self):
        self.assertEqual(spec().digest(), spec().digest())
        self.assertRegex(spec().digest(), r'^[0-9a-f]{64}$')
        self.assertNotEqual(spec().digest(), spec(revision=2).digest())
        self.assertNotEqual(spec().digest(), spec('platform.core', 'sales.orders').digest())
        self.assertNotEqual(spec().digest(), spec(model_budget_micro_usd=1).digest())


class ResolveTest(unittest.TestCase):
    def test_a_package_without_the_agent_platform_is_refused(self):
        with self.assertRaises(RequiredBundleNotIncludedError):
            catalog().resolve(spec('sales.orders'))

    def test_a_bundle_the_catalog_does_not_have_is_refused(self):
        with self.assertRaises(UnknownBundleError):
            catalog().resolve(spec('platform.core', 'sales.unknown'))

    def test_a_bundle_needs_the_bundles_it_requires_in_the_same_package(self):
        with self.assertRaises(BundleRequirementNotIncludedError) as raised:
            catalog().resolve(spec('platform.core', 'pos.toss_sales', 'sales.orders'))
        self.assertIn('inventory.stock', str(raised.exception))

    def test_a_workflow_or_a_connector_must_come_from_an_included_bundle(self):
        with self.assertRaises(UndeclaredWorkflowError):
            catalog().resolve(spec('platform.core', 'sales.orders', workflows=('pos.daily_close',)))
        with self.assertRaises(UndeclaredConnectorError):
            catalog().resolve(spec('platform.core', 'sales.orders', connectors=('toss_place',)))

    def test_the_contents_are_the_union_of_the_bundles(self):
        contents = catalog().resolve(spec('platform.core', 'sales.orders', 'inventory.stock', 'pos.toss_sales',
                                          custom_modules=('customer_cafe001_loyalty',), workflows=('pos.daily_close',),
                                          connectors=('toss_place',), model_budget_micro_usd=750_000))
        self.assertEqual(contents.modules, ('agentic_smb', 'sale_management', 'contacts', 'stock', 'agentic_smb_pos_sales',
                                            'customer_cafe001_loyalty'))
        self.assertEqual(contents.tool_packs, ('pos.sales',))
        self.assertEqual(contents.setup, ('company_currency_krw', 'warehouse'))  # each step once, in the fixed order
        self.assertEqual(contents.workflows, ('pos.daily_close',))
        self.assertEqual(contents.connectors, ('toss_place',))
        self.assertEqual(contents.model_budget_micro_usd, 750_000)

    def test_a_package_may_leave_out_the_workflows_and_connectors_its_bundles_offer(self):
        contents = catalog().resolve(spec('platform.core', 'sales.orders', 'inventory.stock', 'pos.toss_sales'))
        self.assertEqual((contents.workflows, contents.connectors), ((), ()))
        self.assertEqual(contents.tool_packs, ('pos.sales',))

    def test_the_order_in_which_the_bundles_are_written_does_not_change_the_contents(self):
        one = catalog().resolve(spec('platform.core', 'sales.orders', 'inventory.stock', 'pos.toss_sales'))
        other = catalog().resolve(spec('pos.toss_sales', 'inventory.stock', 'platform.core', 'sales.orders'))
        self.assertEqual(one, other)

    def test_a_module_two_bundles_share_is_listed_once(self):
        twin = BundleSpec('sales.quotes', 'Quotes', modules=('sale_management', 'sale_pdf_quote_builder'))
        contents = catalog(CORE, SALES, twin).resolve(spec('platform.core', 'sales.orders', 'sales.quotes'))
        self.assertEqual(contents.modules, ('agentic_smb', 'sale_management', 'contacts', 'sale_pdf_quote_builder'))


class DraftTest(unittest.TestCase):
    def test_a_draft_holds_the_asked_bundles_the_required_ones_and_everything_they_require_in_the_order_of_the_catalog(self):
        draft = catalog().draft('cafe001', ('pos.toss_sales',))
        self.assertEqual(draft.bundles, ('platform.core', 'sales.orders', 'inventory.stock', 'pos.toss_sales'))
        self.assertEqual((draft.tenant_id, draft.revision, draft.custom_modules, draft.model_budget_micro_usd), ('cafe001', 1, (), None))

    def test_a_draft_takes_every_workflow_and_connector_its_bundles_offer(self):
        draft = catalog().draft('cafe001', ('pos.toss_sales',))
        self.assertEqual((draft.workflows, draft.connectors), (('pos.daily_close',), ('toss_place',)))
        self.assertEqual(catalog().draft('cafe001', ('sales.orders',)).workflows, ())

    def test_requirements_are_followed_through_more_than_one_bundle(self):
        loyalty = BundleSpec('pos.loyalty', 'Loyalty', modules=('loyalty',), requires=('pos.toss_sales',))
        draft = catalog(CORE, SALES, STOCK, POS, loyalty).draft('cafe001', ('pos.loyalty', 'pos.loyalty'))
        self.assertEqual(draft.bundles, ('platform.core', 'sales.orders', 'inventory.stock', 'pos.toss_sales', 'pos.loyalty'))

    def test_a_draft_is_a_package_the_catalog_accepts_and_no_bundle_asked_for_gives_the_platform_alone(self):
        for asked in ((), ('sales.orders',), ('pos.toss_sales', 'sales.orders')):
            with self.subTest(asked=asked):
                catalog().resolve(catalog().draft('cafe001', asked, revision=4, model_budget_micro_usd=7))
        self.assertEqual(catalog().draft('cafe001', ()).bundles, ('platform.core',))
        self.assertEqual((catalog().draft('cafe001', (), revision=4).revision, catalog().draft('cafe001', (), model_budget_micro_usd=7).model_budget_micro_usd), (4, 7))

    def test_a_bundle_the_catalog_does_not_have_and_a_bad_customer_id_are_refused(self):
        with self.assertRaises(UnknownBundleError):
            catalog().draft('cafe001', ('pos.naver_sales',))
        with self.assertRaises(InvalidTenantIdError):
            catalog().draft('Cafe 001', ('sales.orders',))


class BundleModulesTest(unittest.TestCase):
    def test_the_modules_of_a_set_of_bundles_follow_the_rules_of_a_package(self):
        self.assertEqual(catalog().modules_of(('platform.core',)), ('agentic_smb',))
        self.assertEqual(catalog().modules_of(('sales.orders', 'platform.core')), ('agentic_smb', 'sale_management', 'contacts'))
        with self.assertRaises(RequiredBundleNotIncludedError):
            catalog().modules_of(('sales.orders',))
        with self.assertRaises(BundleRequirementNotIncludedError):
            catalog().modules_of(('platform.core', 'pos.toss_sales'))


class ChooseTemplateTest(unittest.TestCase):
    WANTED = frozenset({'base', 'mail', 'sale', 'stock', 'agentic_smb'})

    def test_the_largest_template_that_has_nothing_the_package_lacks_is_chosen(self):
        templates = {'tpl_core': frozenset({'base', 'mail', 'agentic_smb'}), 'tpl_sales': frozenset({'base', 'mail', 'agentic_smb', 'sale'}),
                     'tpl_base': frozenset({'base'})}
        self.assertEqual(choose_template(templates, self.WANTED), 'tpl_sales')

    def test_a_template_with_one_module_the_package_lacks_is_never_chosen(self):
        templates = {'tpl_big': self.WANTED | {'crm'}, 'tpl_core': frozenset({'base', 'agentic_smb'})}
        self.assertEqual(choose_template(templates, self.WANTED), 'tpl_core')

    def test_a_template_that_equals_the_package_is_chosen(self):
        self.assertEqual(choose_template({'tpl_exact': self.WANTED, 'tpl_core': frozenset({'base'})}, self.WANTED), 'tpl_exact')

    def test_of_two_templates_of_the_same_size_the_first_by_name_is_chosen(self):
        templates = {'tpl_b': frozenset({'base', 'mail'}), 'tpl_a': frozenset({'base', 'sale'})}
        self.assertEqual(choose_template(templates, self.WANTED), 'tpl_a')

    def test_no_template_fits_when_each_has_something_extra_or_there_is_none(self):
        self.assertIsNone(choose_template({'tpl_big': self.WANTED | {'crm'}}, self.WANTED))
        self.assertIsNone(choose_template({}, self.WANTED))


class ToolPacksOfContentsTest(unittest.TestCase):
    PACKS = ToolPackCatalog((ToolPackSpec('core.synthetic', frozenset(), always_on=True),
                             ToolPackSpec('pos.sales', frozenset({'agentic_smb_pos_sales'}))))

    def test_the_packs_of_the_bundles_are_on_when_their_modules_are_installed(self):
        contents = catalog().resolve(spec('platform.core', 'sales.orders', 'inventory.stock', 'pos.toss_sales'))
        self.assertEqual(self.PACKS.enabled(contents.tool_packs, frozenset({'agentic_smb', 'agentic_smb_pos_sales'})), ('pos.sales',))

    def test_a_pack_whose_modules_the_package_does_not_install_is_an_error(self):
        contents = catalog().resolve(spec('platform.core', 'sales.orders', 'inventory.stock', 'pos.toss_sales'))
        with self.assertRaises(ToolPackModulesMissingError):
            self.PACKS.enabled(contents.tool_packs, frozenset({'agentic_smb'}))


class CrossCheckTest(unittest.TestCase):
    """A check that belongs to two bundles together: it is declared by the catalog, not by one bundle."""

    PAIR = ('pos.toss_sales', 'inventory.stock')

    def test_the_checks_of_two_bundles_have_one_fixed_order_and_no_bundle_may_declare_them(self):
        self.assertEqual(CROSS_CHECKS, ('pos_replenishment_same_store', 'pos_warehouse_matches_environment', 'pos_mapped_products_storable'))
        self.assertFalse(set(CROSS_CHECKS) & set(ACCEPTANCE_CHECKS))
        with self.assertRaises(InvalidBundleError):
            BundleSpec('sales.orders', 'Title', checks=('pos_replenishment_same_store',))

    def test_a_catalog_declares_none_unless_it_is_given_some(self):
        self.assertEqual(catalog().cross_checks, ())
        declared = CrossCheck('pos_replenishment_same_store', self.PAIR)
        self.assertEqual(BundleCatalog((CORE, SALES, STOCK, POS), (declared,)).cross_checks, (declared,))

    def test_a_declaration_names_a_check_of_two_bundles_and_two_different_bundles_at_least(self):
        for check, bundles in (('store_ready', self.PAIR), ('unknown_check', self.PAIR), ('pos_replenishment_same_store', ('pos.toss_sales',)),
                               ('pos_replenishment_same_store', ()), ('pos_replenishment_same_store', ('pos.toss_sales', 'pos.toss_sales')),
                               ('pos_replenishment_same_store', ['pos.toss_sales', 'inventory.stock']),
                               ('pos_replenishment_same_store', ('pos.toss_sales', 'Bad Id')), (7, self.PAIR)):
            with self.subTest(check=check, bundles=bundles), self.assertRaises(InvalidBundleError):
                CrossCheck(check, bundles)

    def test_a_bundle_the_catalog_does_not_have_is_refused(self):
        with self.assertRaises(UnknownBundleError):
            BundleCatalog((CORE, SALES, STOCK, POS), (CrossCheck('pos_replenishment_same_store', ('pos.toss_sales', 'inventory.replenishment')),))

    def test_the_same_check_for_the_same_bundles_twice_is_refused_and_the_order_of_the_bundles_does_not_make_it_another(self):
        first = CrossCheck('pos_replenishment_same_store', self.PAIR)
        again = CrossCheck('pos_replenishment_same_store', tuple(reversed(self.PAIR)))
        for declared in ((first, first), (first, again)):
            with self.subTest(declared=declared), self.assertRaises(InvalidBundleError):
                BundleCatalog((CORE, SALES, STOCK, POS), declared)
        other = CrossCheck('pos_warehouse_matches_environment', self.PAIR)
        self.assertEqual(len(BundleCatalog((CORE, SALES, STOCK, POS), (first, other)).cross_checks), 2)

    def test_declarations_that_are_not_a_tuple_of_declarations_are_refused(self):
        declared = CrossCheck('pos_replenishment_same_store', self.PAIR)
        for bad in (declared, [declared], ('pos_replenishment_same_store',), (declared, None), {declared}):
            with self.subTest(bad=bad), self.assertRaises(InvalidBundleError):
                BundleCatalog((CORE, SALES, STOCK, POS), bad)

    def test_a_declaration_is_not_a_bundle_and_does_not_change_the_contents_of_a_package(self):
        declared = (CrossCheck('pos_replenishment_same_store', self.PAIR),)
        plain, linked = catalog(), BundleCatalog((CORE, SALES, STOCK, POS), declared)
        self.assertEqual(linked.resolve(spec(*linked.ids())), plain.resolve(spec(*plain.ids())))


if __name__ == '__main__':
    unittest.main()
