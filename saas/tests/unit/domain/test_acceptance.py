"""Acceptance checks: what a package asks to be checked, and how the facts of a customer environment are judged. Pure Python."""

import unittest
from dataclasses import replace
from datetime import datetime, timezone

from saas.domain.acceptance import (ACCEPTED, CUSTOM_OWNER, FAILED, INCOMPLETE, PASSED, REJECTED, UNKNOWN, AcceptanceFacts, AcceptanceItem,
                                    AcceptanceRecord, CheckResult, StoreFacts, WorkflowFacts, acceptance_items, judge, outcome_of)
from saas.domain.connector import ConnectorProvider
from saas.domain.errors import RequiredBundleNotIncludedError
from saas.domain.package import CROSS_CHECKS, BundleCatalog, BundleSpec, CrossCheck, PackageSpec

CORE = BundleSpec('platform.core', 'Agent platform', modules=('agentic_smb',), required=True, checks=('run_account_joined', 'store_ready'))
SALES = BundleSpec('sales.orders', 'Sales orders', modules=('sale_management', 'contacts'))
STOCK = BundleSpec('inventory.stock', 'Stock', modules=('stock',), setup=('warehouse',))
POS = BundleSpec('pos.toss_sales', 'Toss POS sales', modules=('agentic_smb_pos_sales',), tool_packs=('pos.sales',),
                 workflows=('pos.daily_close',), requires=('sales.orders', 'inventory.stock'), setup=('warehouse', 'company_currency_krw'),
                 connectors=('toss_place', 'sample_pos'),
                 checks=('day_reconciled', 'orders_collected', 'catalog_collected', 'connection_registered', 'collect_account_joined'))
REPLENISH = BundleSpec('inventory.replenishment', 'Replenishment', modules=('agentic_smb_replenishment',), tool_packs=('inventory.replenishment',),
                       requires=('inventory.stock',),
                       checks=('replenishment_monitor_enabled', 'replenishment_environment_registered', 'replenishment_account_joined'))
ALSO_TOSS = BundleSpec('pos.extra', 'Another bundle of the same provider', connectors=('toss_place',))
CATALOG = BundleCatalog((CORE, SALES, STOCK, POS))
ALL = ('platform.core', 'sales.orders', 'inventory.stock', 'pos.toss_sales')
CLOSE = 'pos.daily_close'
LOGINS = {'control_worker': 'svc_control_worker', 'operations_worker': 'svc_operations_worker'}
MEMBERS = frozenset({'owner', 'svc_control_worker', 'svc_operations_worker'})
DELIVERED = WorkflowFacts(installed=True, published=True, evidence_verified=True, enabled_schedules=1)


def spec(*bundles, **options):
    return PackageSpec('cafe001', 1, tuple(bundles or ALL), **options)


def store(name='Seongsu 1', **changes):
    counts = dict(connections=1, catalog_collections=1, order_collections=1, reconciled_days=1)
    for name_of_count in (*counts, 'replenishment_environments', 'replenishment_monitors', 'pos_warehouse_mismatches', 'pos_product_faults'):
        if name_of_count in changes:
            counts[name_of_count] = changes.pop(name_of_count)
    good = StoreFacts(store_ref='store-' + name, name=name, managers=1, members=MEMBERS, workflows={CLOSE: DELIVERED},
                      live_connections={'toss_place': 1, 'sample_pos': 1}, counts=counts)
    return replace(good, **changes)


def provider(provider_id='toss_place', **states):
    """A registered provider; unless a state is given, orders and catalog are verified against a real account."""
    states = {'orders': 'available', 'catalog': 'available', **states}
    return ConnectorProvider(provider_id, provider_id, '[0-9]+', ('token',), tuple(states.items()))


READY = {'toss_place': provider(), 'sample_pos': provider('sample_pos')}
LIVE = 'live_connection_registered'


def facts(**changes):
    """A customer environment in which every check of the POS package passes."""
    good = AcceptanceFacts(
        installed_modules=frozenset({'base', 'agentic_smb', 'sale_management', 'contacts', 'stock', 'agentic_smb_pos_sales'}),
        tool_packs=frozenset({'core.synthetic', 'pos.sales'}), setup={'company_currency_krw': True, 'warehouse': True}, stores=(store(),))
    return replace(good, **changes)


def keys(items):
    return [item.key for item in items]


class ItemsTest(unittest.TestCase):
    def test_every_bundle_gives_the_checks_that_follow_from_what_it_installs_and_the_checks_it_declares(self):
        items = acceptance_items(CATALOG, spec('platform.core', 'sales.orders', 'inventory.stock'))
        self.assertEqual(keys(items), [
            'platform.core:modules_installed', 'platform.core:store_ready', 'platform.core:run_account_joined',
            'sales.orders:modules_installed', 'inventory.stock:modules_installed', 'inventory.stock:setup_done'])

    def test_declared_checks_come_in_one_fixed_order_and_each_delivered_workflow_adds_three_checks(self):
        items = acceptance_items(CATALOG, spec(workflows=(CLOSE,)))
        self.assertEqual(keys(items)[6:], [
            'pos.toss_sales:modules_installed', 'pos.toss_sales:tool_packs_enabled', 'pos.toss_sales:setup_done',
            'pos.toss_sales:collect_account_joined', 'pos.toss_sales:connection_registered', 'pos.toss_sales:catalog_collected',
            'pos.toss_sales:orders_collected', 'pos.toss_sales:day_reconciled',
            f'pos.toss_sales:workflow_installed:{CLOSE}', f'pos.toss_sales:workflow_published:{CLOSE}',
            f'pos.toss_sales:schedule_enabled:{CLOSE}'])

    def test_a_workflow_the_package_leaves_out_is_not_checked(self):
        self.assertFalse([key for key in keys(acceptance_items(CATALOG, spec())) if 'workflow' in key or 'schedule' in key])

    def test_an_item_says_what_it_expects(self):
        by_key = {item.key: item for item in acceptance_items(CATALOG, spec(workflows=(CLOSE,)))}
        self.assertEqual(by_key['sales.orders:modules_installed'].expects, ('sale_management', 'contacts'))
        self.assertEqual(by_key['pos.toss_sales:tool_packs_enabled'].expects, ('pos.sales',))
        self.assertEqual(by_key['pos.toss_sales:setup_done'].expects, ('company_currency_krw', 'warehouse'))  # the order the steps run in
        self.assertEqual(by_key['platform.core:run_account_joined'].expects, ('control_worker',))
        self.assertEqual(by_key['pos.toss_sales:collect_account_joined'].expects, ('operations_worker',))
        workflow = by_key[f'pos.toss_sales:workflow_published:{CLOSE}']
        self.assertEqual((workflow.owner, workflow.check, workflow.subject), ('pos.toss_sales', 'workflow_published', CLOSE))

    def test_the_modules_of_the_customer_are_one_item_of_their_own(self):
        items = acceptance_items(CATALOG, spec('platform.core', custom_modules=('customer_cafe001_loyalty',)))
        self.assertEqual(keys(items)[-1], f'{CUSTOM_OWNER}:modules_installed')
        self.assertEqual(items[-1].expects, ('customer_cafe001_loyalty',))

    def test_a_bundle_that_installs_nothing_has_no_module_check(self):
        advice = BundleSpec('sales.advice', 'Advice only', checks=('store_ready',))
        items = acceptance_items(BundleCatalog((CORE, advice)), spec('platform.core', 'sales.advice'))
        self.assertEqual(keys(items)[3:], ['sales.advice:store_ready'])

    def test_the_order_in_which_the_package_is_written_does_not_change_the_items(self):
        self.assertEqual(acceptance_items(CATALOG, spec(*reversed(ALL))), acceptance_items(CATALOG, spec()))

    def test_a_package_the_catalog_refuses_has_no_items(self):
        with self.assertRaises(RequiredBundleNotIncludedError):
            acceptance_items(CATALOG, spec('sales.orders'))


class LiveItemsTest(unittest.TestCase):
    """The check that a real connection is registered: only for a connector the package carries and whose provider is verified."""

    def live(self, package, providers=READY, catalog=CATALOG):
        return [item for item in acceptance_items(catalog, package, providers) if item.check == LIVE]

    def test_a_provider_verified_for_orders_and_catalog_adds_one_item_after_the_declared_checks_of_its_bundle(self):
        items = acceptance_items(CATALOG, spec(workflows=(CLOSE,), connectors=('toss_place',)), READY)
        self.assertEqual(keys(items)[6:], [
            'pos.toss_sales:modules_installed', 'pos.toss_sales:tool_packs_enabled', 'pos.toss_sales:setup_done',
            'pos.toss_sales:collect_account_joined', 'pos.toss_sales:connection_registered', 'pos.toss_sales:catalog_collected',
            'pos.toss_sales:orders_collected', 'pos.toss_sales:day_reconciled', f'pos.toss_sales:{LIVE}:toss_place',
            f'pos.toss_sales:workflow_installed:{CLOSE}', f'pos.toss_sales:workflow_published:{CLOSE}',
            f'pos.toss_sales:schedule_enabled:{CLOSE}'])
        item, = self.live(spec(connectors=('toss_place',)))
        self.assertEqual((item.owner, item.check, item.subject, item.expects), ('pos.toss_sales', LIVE, 'toss_place', ()))

    def test_every_connector_of_the_package_whose_provider_is_verified_has_its_own_item(self):
        package = spec(connectors=('sample_pos', 'toss_place'))
        self.assertEqual([item.subject for item in self.live(package)], ['sample_pos', 'toss_place'])
        providers = {'toss_place': provider(), 'sample_pos': provider('sample_pos', catalog='unverified')}
        self.assertEqual([item.subject for item in self.live(package, providers)], ['toss_place'])

    def test_a_provider_that_is_not_verified_for_both_orders_and_catalog_gives_no_item(self):
        for states in (dict(orders='unverified'), dict(catalog='unverified'), dict(orders='approval_required'), dict(catalog='unsupported'),
                       dict(orders='unverified', catalog='unverified')):
            with self.subTest(states=states):
                self.assertEqual(self.live(spec(connectors=('toss_place',)), {'toss_place': provider(**states)}), [])
        self.assertEqual(self.live(spec(connectors=('toss_place',)), {'toss_place': ConnectorProvider(
            'toss_place', 'Toss', '[0-9]+', ('token',))}), [])  # an entry without capabilities

    def test_a_connector_the_package_does_not_carry_or_nobody_registered_gives_no_item(self):
        self.assertEqual(self.live(spec()), [])                                              # the bundle offers it, the package leaves it out
        self.assertEqual(self.live(spec(connectors=('toss_place',)), {}), [])               # the provider is not registered
        self.assertEqual(self.live(spec(connectors=('toss_place',)), {'sample_pos': provider('sample_pos')}), [])
        self.assertEqual([item.subject for item in self.live(spec(connectors=('toss_place',)), READY)], ['toss_place'])

    def test_without_the_registered_providers_there_is_nothing_to_judge_the_connector_by(self):
        package = spec(connectors=('toss_place',))
        self.assertEqual(acceptance_items(CATALOG, package), acceptance_items(CATALOG, package, None))
        self.assertEqual(acceptance_items(CATALOG, package), acceptance_items(CATALOG, package, {}))
        self.assertEqual([item for item in acceptance_items(CATALOG, package) if item.check == LIVE], [])

    def test_a_connector_two_bundles_offer_is_checked_once_for_the_first_bundle_in_the_catalog(self):
        catalog = BundleCatalog((CORE, SALES, STOCK, POS, ALSO_TOSS))
        item, = self.live(spec(*ALL, 'pos.extra', connectors=('toss_place',)), catalog=catalog)
        self.assertEqual(item.owner, 'pos.toss_sales')
        only_extra = BundleCatalog((CORE, SALES, STOCK, replace(POS, connectors=()), ALSO_TOSS))
        item, = self.live(spec(*ALL, 'pos.extra', connectors=('toss_place',)), catalog=only_extra)
        self.assertEqual(item.owner, 'pos.extra')

    def test_the_items_do_not_depend_on_how_the_package_or_the_providers_were_written(self):
        first = acceptance_items(CATALOG, spec(*reversed(ALL), connectors=('toss_place', 'sample_pos')), READY)
        second = acceptance_items(CATALOG, spec(connectors=('sample_pos', 'toss_place')), dict(reversed(READY.items())))
        self.assertEqual(first, second)
        self.assertEqual(len(self.live(spec(connectors=('toss_place', 'sample_pos')))), 2)


class JudgeCase(unittest.TestCase):
    def judged(self, given, package=None, logins=LOGINS):
        results = judge(acceptance_items(CATALOG, package or spec(workflows=(CLOSE,))), given, logins)
        return {f'{result.owner}:{result.check}' + (f':{result.subject}' if result.subject else ''): result for result in results}

    def verdicts(self, given, **options):
        return {key: result.verdict for key, result in self.judged(given, **options).items()}


class JudgeTest(JudgeCase):
    def test_an_environment_that_has_everything_is_accepted(self):
        results = judge(acceptance_items(CATALOG, spec(workflows=(CLOSE,))), facts(), LOGINS)
        self.assertEqual({result.verdict for result in results}, {PASSED})
        self.assertEqual(len(results), 17)
        self.assertEqual(outcome_of(results), ACCEPTED)

    def test_a_module_that_is_not_installed_fails_the_bundle_that_names_it(self):
        judged = self.judged(facts(installed_modules=frozenset({'agentic_smb', 'sale_management', 'stock', 'agentic_smb_pos_sales'})))
        self.assertEqual(judged['sales.orders:modules_installed'].verdict, FAILED)
        self.assertIn('contacts', judged['sales.orders:modules_installed'].detail)
        self.assertEqual(judged['platform.core:modules_installed'].verdict, PASSED)

    def test_modules_that_could_not_be_read_are_unknown_and_not_passed(self):
        verdicts = self.verdicts(facts(installed_modules=None))
        self.assertEqual({verdicts[key] for key in verdicts if key.endswith(':modules_installed')}, {UNKNOWN})
        self.assertEqual(verdicts['pos.toss_sales:tool_packs_enabled'], PASSED)

    def test_a_tool_pack_that_is_off_fails_and_packs_that_could_not_be_read_are_unknown(self):
        off = self.judged(facts(tool_packs=frozenset({'core.synthetic'})))['pos.toss_sales:tool_packs_enabled']
        self.assertEqual(off.verdict, FAILED)
        self.assertIn('pos.sales', off.detail)
        self.assertEqual(self.verdicts(facts(tool_packs=None))['pos.toss_sales:tool_packs_enabled'], UNKNOWN)

    def test_a_setup_step_that_does_not_hold_fails_and_one_that_could_not_be_read_is_unknown(self):
        for setup, expected in (({'company_currency_krw': False, 'warehouse': True}, FAILED), ({'warehouse': True}, UNKNOWN), (None, UNKNOWN),
                                ({'company_currency_krw': False}, FAILED)):  # a known failure outweighs a step nobody could read
            with self.subTest(setup=setup):
                judged = self.judged(facts(setup=setup))
                self.assertEqual(judged['pos.toss_sales:setup_done'].verdict, expected)
                self.assertIn('company_currency_krw', judged['pos.toss_sales:setup_done'].detail)
        self.assertEqual(self.verdicts(facts(setup={'warehouse': True}))['inventory.stock:setup_done'], PASSED)


    def test_korean_setup_is_judged_from_the_read_only_facts(self):
        catalog = BundleCatalog((replace(CORE, setup=('korean_language',)),))
        items = acceptance_items(catalog, spec('platform.core'))
        item = next(item for item in items if item.key == 'platform.core:setup_done')
        self.assertEqual(item.expects, ('korean_language',))
        for setup, verdict in (({}, UNKNOWN), ({'korean_language': False}, FAILED), ({'korean_language': True}, PASSED)):
            self.assertEqual(judge((item,), facts(setup=setup), LOGINS)[0].verdict, verdict)


class StoreChecksTest(JudgeCase):
    STORE_CHECKS = ('platform.core:store_ready', 'platform.core:run_account_joined', 'pos.toss_sales:collect_account_joined',
                    'pos.toss_sales:connection_registered', 'pos.toss_sales:catalog_collected', 'pos.toss_sales:orders_collected',
                    'pos.toss_sales:day_reconciled', f'pos.toss_sales:workflow_installed:{CLOSE}',
                    f'pos.toss_sales:workflow_published:{CLOSE}', f'pos.toss_sales:schedule_enabled:{CLOSE}')

    def test_stores_that_could_not_be_read_make_every_store_check_unknown(self):
        verdicts = self.verdicts(facts(stores=None))
        self.assertEqual({verdicts[key] for key in self.STORE_CHECKS}, {UNKNOWN})
        self.assertEqual(verdicts['platform.core:modules_installed'], PASSED)

    def test_a_customer_without_a_store_fails_every_store_check(self):
        judged = self.judged(facts(stores=()))
        self.assertEqual({judged[key].verdict for key in self.STORE_CHECKS}, {FAILED})
        self.assertIn('no active store', judged['platform.core:store_ready'].detail)

    def test_a_store_needs_a_manager_among_its_members(self):
        result = self.judged(facts(stores=(store(), store('Seongsu 2', managers=0))))['platform.core:store_ready']
        self.assertEqual(result.verdict, FAILED)
        self.assertIn('Seongsu 2', result.detail)
        self.assertNotIn('Seongsu 1', result.detail)

    def test_the_service_account_of_a_role_must_be_a_member_of_every_store(self):
        left_out = store('Seongsu 2', members=frozenset({'owner', 'svc_control_worker'}))
        judged = self.judged(facts(stores=(store(), left_out)))
        self.assertEqual(judged['platform.core:run_account_joined'].verdict, PASSED)
        collect = judged['pos.toss_sales:collect_account_joined']
        self.assertEqual(collect.verdict, FAILED)
        self.assertIn('svc_operations_worker', collect.detail)
        self.assertIn('Seongsu 2', collect.detail)

    def test_a_customer_environment_without_the_role_fails_the_check_of_that_role(self):
        collect = self.judged(facts(), logins={'control_worker': 'svc_control_worker'})['pos.toss_sales:collect_account_joined']
        self.assertEqual(collect.verdict, FAILED)
        self.assertIn('operations_worker', collect.detail)

    def test_each_store_needs_a_connection_its_collections_and_a_reconciled_day(self):
        for field, key in (('connections', 'connection_registered'), ('catalog_collections', 'catalog_collected'),
                           ('order_collections', 'orders_collected'), ('reconciled_days', 'day_reconciled')):
            with self.subTest(field=field):
                verdicts = self.verdicts(facts(stores=(store(**{field: 0}),)))
                self.assertEqual(verdicts['pos.toss_sales:' + key], FAILED)
                self.assertEqual(sorted(value for name, value in verdicts.items() if name != 'pos.toss_sales:' + key), [PASSED] * 16)
                self.assertEqual(self.verdicts(facts(stores=(store(**{field: None}),)))['pos.toss_sales:' + key], UNKNOWN)

    def test_a_store_that_fails_outweighs_a_store_nobody_could_read(self):
        result = self.judged(facts(stores=(store(connections=None), store('Seongsu 2', connections=0))))['pos.toss_sales:connection_registered']
        self.assertEqual(result.verdict, FAILED)
        self.assertIn('Seongsu 2', result.detail)
        self.assertIn('registered by the operator', result.detail)  # a connection a customer made with mock keys does not count

    def test_a_delivered_workflow_is_installed_published_with_its_evidence_and_scheduled(self):
        installed, published, scheduled = (f'pos.toss_sales:{check}:{CLOSE}' for check in ('workflow_installed', 'workflow_published', 'schedule_enabled'))
        cases = (
            ({}, (FAILED, FAILED, FAILED)),  # the store has no definition of the workflow
            ({CLOSE: WorkflowFacts(installed=True, published=False, evidence_verified=False, enabled_schedules=0)}, (PASSED, FAILED, FAILED)),
            ({CLOSE: WorkflowFacts(installed=True, published=True, evidence_verified=False, enabled_schedules=1)}, (PASSED, FAILED, PASSED)),
            ({CLOSE: WorkflowFacts(installed=True, published=True, evidence_verified=True, enabled_schedules=0)}, (PASSED, PASSED, FAILED)),
            (None, (UNKNOWN, UNKNOWN, UNKNOWN)))
        for workflows, expected in cases:
            with self.subTest(workflows=workflows):
                verdicts = self.verdicts(facts(stores=(store(workflows=workflows),)))
                self.assertEqual((verdicts[installed], verdicts[published], verdicts[scheduled]), expected)

    def test_a_check_this_version_does_not_know_is_unknown_and_never_passed(self):
        result, = judge((AcceptanceItem('platform.core', 'invoices_sent'),), facts(), LOGINS)
        self.assertEqual(result.verdict, UNKNOWN)
        self.assertIn('invoices_sent', result.detail)

    def test_nothing_passes_when_nothing_could_be_read(self):
        results = judge(acceptance_items(CATALOG, spec(workflows=(CLOSE,))), AcceptanceFacts(), LOGINS)
        self.assertEqual({result.verdict for result in results}, {UNKNOWN})
        self.assertTrue(all(result.detail for result in results))


class LiveConnectionTest(unittest.TestCase):
    """Every active store needs a connection to the real provider, made by the operator. A connection with mock keys is not one."""
    PACKAGE = spec(connectors=('toss_place', 'sample_pos'))
    TOSS, SAMPLE = f'pos.toss_sales:{LIVE}:toss_place', f'pos.toss_sales:{LIVE}:sample_pos'

    def judged(self, given):
        results = judge(acceptance_items(CATALOG, self.PACKAGE, READY), given, LOGINS)
        return {f'{result.owner}:{result.check}' + (f':{result.subject}' if result.subject else ''): result for result in results}

    def live(self, given):
        judged = self.judged(given)
        return judged[self.TOSS], judged[self.SAMPLE]

    def test_an_environment_with_a_real_connection_in_every_store_passes_and_is_accepted(self):
        results = judge(acceptance_items(CATALOG, self.PACKAGE, READY), facts(), LOGINS)
        self.assertEqual({result.verdict for result in results}, {PASSED})
        self.assertEqual(outcome_of(results), ACCEPTED)
        self.assertEqual(sum(result.check == LIVE for result in results), 2)

    def test_a_store_with_only_mock_keys_fails_the_provider_and_the_old_check_still_passes(self):
        mock_only = store(connections=1, live_connections={'toss_place': 0, 'sample_pos': 1})
        judged = self.judged(facts(stores=(mock_only,)))
        toss, sample = judged[self.TOSS], judged[self.SAMPLE]
        self.assertEqual((toss.verdict, sample.verdict), (FAILED, PASSED))      # the live connection of another provider is not counted
        self.assertIn('Seongsu 1', toss.detail)
        self.assertIn('toss_place', toss.detail)
        self.assertEqual(judged['pos.toss_sales:connection_registered'].verdict, PASSED)
        self.assertEqual(outcome_of(tuple(judged.values())), REJECTED)

    def test_every_active_store_needs_one_and_the_failing_store_is_named(self):
        second = store('Seongsu 2', live_connections={'toss_place': 0, 'sample_pos': 2})
        toss, sample = self.live(facts(stores=(store(live_connections={'toss_place': 3, 'sample_pos': 1}), second)))
        self.assertEqual((toss.verdict, sample.verdict), (FAILED, PASSED))
        self.assertIn('Seongsu 2', toss.detail)
        self.assertNotIn('Seongsu 1', toss.detail)

    def test_a_count_nobody_could_read_is_unknown_and_a_known_failure_outweighs_it(self):
        for unread in (None, {}, {'sample_pos': 1}):                      # the whole fact, or the provider is missing from it
            with self.subTest(unread=unread):
                toss, _sample = self.live(facts(stores=(store(live_connections=unread),)))
                self.assertEqual(toss.verdict, UNKNOWN)
        failing = store('Seongsu 2', live_connections={'toss_place': 0, 'sample_pos': 1})
        toss, _sample = self.live(facts(stores=(store(live_connections=None), failing)))
        self.assertEqual(toss.verdict, FAILED)
        self.assertIn('Seongsu 2', toss.detail)

    def test_stores_that_could_not_be_read_are_unknown_and_a_customer_without_a_store_fails(self):
        self.assertEqual({result.verdict for result in self.live(facts(stores=None))}, {UNKNOWN})
        failed = self.live(facts(stores=()))
        self.assertEqual({result.verdict for result in failed}, {FAILED})
        self.assertIn('no active store', failed[0].detail)

    def test_nothing_passes_when_nothing_could_be_read_and_a_count_of_a_provider_nobody_asked_about_changes_nothing(self):
        self.assertEqual({result.verdict for result in self.judged(AcceptanceFacts()).values()}, {UNKNOWN})
        extra = store(live_connections={'toss_place': 1, 'sample_pos': 1, 'other_pos': 0})
        self.assertEqual({result.verdict for result in self.live(facts(stores=(extra,)))}, {PASSED})

    def test_the_new_field_does_not_change_the_judgement_of_a_package_without_a_live_item(self):
        results = judge(acceptance_items(CATALOG, spec(workflows=(CLOSE,))), facts(stores=(store(live_connections=None),)), LOGINS)
        self.assertEqual(({result.verdict for result in results}, outcome_of(results)), ({PASSED}, ACCEPTED))


class ReplenishmentChecksTest(JudgeCase):
    """A package with the replenishment bundle asks that every store has an environment, a monitor that is on, and the worker as a member."""

    PACKAGE = ('platform.core', 'inventory.stock', 'inventory.replenishment')
    REPLENISH_KEYS = ('inventory.replenishment:replenishment_account_joined', 'inventory.replenishment:replenishment_environment_registered',
                      'inventory.replenishment:replenishment_monitor_enabled')
    LOGINS = dict(LOGINS, replenishment_worker='svc_replenishment_worker')

    def setUp(self):
        self.catalog = BundleCatalog((CORE, SALES, STOCK, POS, REPLENISH))
        self.members = MEMBERS | {'svc_replenishment_worker'}

    def good_store(self, name='Seongsu 1', **changes):
        return store(name, **dict(dict(members=self.members, replenishment_environments=1, replenishment_monitors=1), **changes))

    def judged_here(self, given, logins=None):
        results = judge(acceptance_items(self.catalog, spec(*self.PACKAGE)), given, logins or self.LOGINS)
        return {f'{result.owner}:{result.check}': result for result in results}

    def test_the_three_checks_come_in_one_fixed_order_after_the_modules_and_the_tool_packs(self):
        items = acceptance_items(self.catalog, spec(*self.PACKAGE))
        self.assertEqual(keys(items)[-5:], ['inventory.replenishment:modules_installed', 'inventory.replenishment:tool_packs_enabled',
                                            *self.REPLENISH_KEYS])
        by_key = {item.key: item for item in items}
        self.assertEqual(by_key['inventory.replenishment:replenishment_account_joined'].expects, ('replenishment_worker',))

    def test_a_package_without_the_bundle_gets_none_of_them(self):
        self.assertFalse([key for key in keys(acceptance_items(self.catalog, spec())) if 'replenishment' in key])

    def test_a_store_with_an_environment_a_monitor_that_is_on_and_the_worker_passes(self):
        judged = self.judged_here(facts(stores=(self.good_store(),)))
        self.assertEqual({judged[key].verdict for key in self.REPLENISH_KEYS}, {PASSED})

    def test_every_store_needs_an_environment_and_a_monitor_that_is_on(self):
        for field, key in (('replenishment_environments', 'replenishment_environment_registered'),
                           ('replenishment_monitors', 'replenishment_monitor_enabled')):
            with self.subTest(field=field):
                failed = self.judged_here(facts(stores=(self.good_store(), self.good_store('Seongsu 2', **{field: 0}))))['inventory.replenishment:' + key]
                self.assertEqual(failed.verdict, FAILED)
                self.assertIn('Seongsu 2', failed.detail)
                self.assertNotIn('Seongsu 1', failed.detail)
                unread = self.judged_here(facts(stores=(self.good_store(**{field: None}),)))['inventory.replenishment:' + key]
                self.assertEqual(unread.verdict, UNKNOWN)

    def test_the_worker_account_must_belong_to_every_store_and_the_environment_must_have_the_role(self):
        left_out = self.good_store('Seongsu 2', members=MEMBERS)
        joined = self.judged_here(facts(stores=(self.good_store(), left_out)))['inventory.replenishment:replenishment_account_joined']
        self.assertEqual(joined.verdict, FAILED)
        self.assertIn('svc_replenishment_worker', joined.detail)
        self.assertIn('Seongsu 2', joined.detail)
        without = self.judged_here(facts(stores=(self.good_store(),)), logins=LOGINS)['inventory.replenishment:replenishment_account_joined']
        self.assertEqual(without.verdict, FAILED)
        self.assertIn('replenishment_worker', without.detail)

    def test_stores_that_were_not_read_leave_every_one_of_them_unknown(self):
        judged = self.judged_here(facts(stores=None))
        self.assertEqual({judged[key].verdict for key in self.REPLENISH_KEYS}, {UNKNOWN})


class OutcomeTest(unittest.TestCase):
    @staticmethod
    def results(*verdicts):
        return tuple(CheckResult('platform.core', 'store_ready', '', verdict, 'detail') for verdict in verdicts)

    def test_only_checks_that_all_passed_are_accepted(self):
        self.assertEqual(outcome_of(self.results(PASSED, PASSED)), ACCEPTED)

    def test_one_failed_check_rejects_whatever_else_is_unknown(self):
        self.assertEqual(outcome_of(self.results(PASSED, UNKNOWN, FAILED)), REJECTED)

    def test_a_check_nobody_could_read_leaves_the_acceptance_incomplete(self):
        self.assertEqual(outcome_of(self.results(PASSED, UNKNOWN)), INCOMPLETE)

    def test_no_check_at_all_is_not_an_acceptance(self):
        self.assertEqual(outcome_of(()), INCOMPLETE)


class RecordTest(unittest.TestCase):
    def test_a_record_becomes_plain_data_and_comes_back_equal(self):
        results = judge(acceptance_items(CATALOG, spec(workflows=(CLOSE,))), facts(stores=(store(connections=0),)), LOGINS)
        record = AcceptanceRecord('cafe001', 1, 'a' * 64, datetime(2026, 11, 10, 9, 0, tzinfo=timezone.utc), outcome_of(results), results)
        self.assertEqual((record.outcome, record.count(PASSED), record.count(FAILED), record.count(UNKNOWN)), (REJECTED, 16, 1, 0))
        data = record.to_dict()
        self.assertEqual(data['results'][0], {'owner': 'platform.core', 'check': 'modules_installed', 'subject': '', 'verdict': PASSED,
                                              'detail': results[0].detail})
        self.assertEqual(AcceptanceRecord.from_dict(data), record)


class PosReplenishmentChecksTest(JudgeCase):
    """A package with the POS bundle and the replenishment bundle together asks that the two are joined in one store, one warehouse and
    products that can hold stock. A package with only one of them is asked none of this."""

    PACKAGE = ('platform.core', 'sales.orders', 'inventory.stock', 'pos.toss_sales', 'inventory.replenishment')
    OWNER = 'pos.toss_sales+inventory.replenishment'
    KEYS = tuple(map(f'{OWNER}:{{}}'.format, CROSS_CHECKS))  # a generator in a class body cannot see OWNER
    LOGINS = dict(LOGINS, replenishment_worker='svc_replenishment_worker')
    LINKS = tuple(CrossCheck(check, ('pos.toss_sales', 'inventory.replenishment')) for check in CROSS_CHECKS)

    def setUp(self):
        self.catalog = BundleCatalog((CORE, SALES, STOCK, POS, REPLENISH), self.LINKS)
        self.members = MEMBERS | {'svc_replenishment_worker'}

    def good_store(self, name='Seongsu 1', **changes):
        values = dict(members=self.members, replenishment_environments=1, replenishment_monitors=1, pos_warehouse_mismatches=0, pos_product_faults=0)
        return store(name, **dict(values, **changes))

    def judged_here(self, given, package=PACKAGE, catalog=None):
        results = judge(acceptance_items(catalog or self.catalog, spec(*package)), given, self.LOGINS)
        return {f'{result.owner}:{result.check}': result for result in results}

    def test_the_three_checks_follow_the_checks_of_the_bundles_and_come_before_the_modules_of_the_customer(self):
        items = acceptance_items(self.catalog, spec(*self.PACKAGE, custom_modules=('customer_cafe001_loyalty',)))
        self.assertEqual(keys(items)[-5:-1], ['inventory.replenishment:replenishment_monitor_enabled', *self.KEYS])
        self.assertEqual(keys(items)[-1], f'{CUSTOM_OWNER}:modules_installed')
        by_key = {item.key: item for item in items}
        self.assertEqual({by_key[key].expects for key in self.KEYS}, {('pos.toss_sales', 'inventory.replenishment')})
        self.assertEqual({(by_key[key].owner, by_key[key].subject) for key in self.KEYS}, {(self.OWNER, '')})

    def test_a_package_with_only_one_of_the_bundles_is_asked_none_of_them_and_its_other_items_do_not_change(self):
        for package in (('platform.core', 'sales.orders', 'inventory.stock', 'pos.toss_sales'), ('platform.core', 'inventory.stock', 'inventory.replenishment')):
            with self.subTest(package=package):
                self.assertEqual(acceptance_items(self.catalog, spec(*package)),
                                 acceptance_items(BundleCatalog((CORE, SALES, STOCK, POS, REPLENISH)), spec(*package)))
                self.assertFalse([key for key in keys(acceptance_items(self.catalog, spec(*package))) if self.OWNER in key])

    def test_the_order_of_the_declarations_and_of_their_bundles_does_not_change_the_items(self):
        pair = ('pos.toss_sales', 'inventory.replenishment')
        backwards = BundleCatalog((CORE, SALES, STOCK, POS, REPLENISH), tuple(CrossCheck(check, tuple(reversed(pair))) for check in reversed(CROSS_CHECKS)))
        self.assertEqual(acceptance_items(backwards, spec(*self.PACKAGE)), acceptance_items(self.catalog, spec(*self.PACKAGE)))

    def test_a_catalog_that_declares_none_changes_nothing_for_a_package_with_both_bundles(self):
        plain = BundleCatalog((CORE, SALES, STOCK, POS, REPLENISH))
        self.assertFalse([key for key in keys(acceptance_items(plain, spec(*self.PACKAGE))) if self.OWNER in key])
        given = facts(stores=(self.good_store(),))
        linked = self.judged_here(given)
        without = self.judged_here(given, catalog=plain)
        self.assertEqual({key: result for key, result in linked.items() if key not in self.KEYS}, without)

    def test_a_store_in_which_the_two_are_joined_passes_all_three(self):
        judged = self.judged_here(facts(stores=(self.good_store(),)))
        self.assertEqual({judged[key].verdict for key in self.KEYS}, {PASSED})
        self.assertEqual({judged[key].detail for key in self.KEYS}, {'1 of 1 stores'})

    def test_the_pos_connection_and_the_environment_have_to_be_in_the_same_store(self):
        key = self.KEYS[0]
        for label, changes in (('a connection and no environment', dict(replenishment_environments=0, replenishment_monitors=0)),
                               ('an environment and no connection', dict(connections=0))):
            with self.subTest(label):
                failed = self.judged_here(facts(stores=(self.good_store(), self.good_store('Seongsu 2', **changes))))[key]
                self.assertEqual(failed.verdict, FAILED)
                self.assertIn('Seongsu 2', failed.detail)
                self.assertNotIn('Seongsu 1', failed.detail)
        neither = self.good_store(connections=0, replenishment_environments=0, replenishment_monitors=0)
        self.assertEqual(self.judged_here(facts(stores=(neither,)))[key].verdict, PASSED)  # the checks of each bundle fail it, not this one
        for field in ('connections', 'replenishment_environments'):
            with self.subTest(unread=field):
                self.assertEqual(self.judged_here(facts(stores=(self.good_store(**{field: None}),)))[key].verdict, UNKNOWN)

    def test_the_warehouse_of_every_environment_has_to_be_the_one_the_pos_orders_leave(self):
        key = self.KEYS[1]
        failed = self.judged_here(facts(stores=(self.good_store(), self.good_store('Seongsu 2', pos_warehouse_mismatches=1))))[key]
        self.assertEqual(failed.verdict, FAILED)
        self.assertIn('Seongsu 2', failed.detail)
        self.assertNotIn('Seongsu 1', failed.detail)
        self.assertEqual(self.judged_here(facts(stores=(self.good_store(pos_warehouse_mismatches=None),)))[key].verdict, UNKNOWN)

    def test_a_product_the_pos_maps_and_an_environment_keeps_has_to_hold_stock_in_the_company_of_the_environment(self):
        key = self.KEYS[2]
        failed = self.judged_here(facts(stores=(self.good_store(), self.good_store('Seongsu 2', pos_product_faults=2))))[key]
        self.assertEqual(failed.verdict, FAILED)
        self.assertIn('Seongsu 2', failed.detail)
        self.assertNotIn('Seongsu 1', failed.detail)
        self.assertEqual(self.judged_here(facts(stores=(self.good_store(pos_product_faults=None),)))[key].verdict, UNKNOWN)

    def test_one_failed_check_leaves_the_other_two_as_they_are(self):
        judged = self.judged_here(facts(stores=(self.good_store(pos_warehouse_mismatches=1),)))
        self.assertEqual([judged[key].verdict for key in self.KEYS], [PASSED, FAILED, PASSED])

    def test_stores_that_were_not_read_are_unknown_and_a_customer_without_a_store_fails(self):
        self.assertEqual({self.judged_here(facts(stores=None))[key].verdict for key in self.KEYS}, {UNKNOWN})
        failed = self.judged_here(facts(stores=()))
        self.assertEqual({failed[key].verdict for key in self.KEYS}, {FAILED})
        self.assertIn('no active store', failed[self.KEYS[0]].detail)

    def test_nothing_is_accepted_when_nothing_was_read(self):
        results = judge(acceptance_items(self.catalog, spec(*self.PACKAGE)), AcceptanceFacts(), self.LOGINS)
        self.assertEqual({result.verdict for result in results if result.owner == self.OWNER}, {UNKNOWN})


if __name__ == '__main__':
    unittest.main()
