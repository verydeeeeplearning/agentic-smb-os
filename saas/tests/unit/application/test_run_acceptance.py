"""Use case: run the acceptance checks of the package a tenant is on, and keep the result."""

import json
import unittest
from dataclasses import asdict, replace

from saas.application.dtos import AcceptanceRequest, ChangePackageRequest, ProvisionPackageRequest, ProvisionTenantRequest, TenantRequest
from saas.application.errors import AcceptanceNotApplicableError, DatabaseOperationError, OdooCommandError, TenantNotFoundError
from saas.domain.acceptance import ACCEPTED, FAILED, INCOMPLETE, PASSED, REJECTED, UNKNOWN, StoreFacts, WorkflowFacts
from saas.domain.connector import InvalidConnectorError
from saas.domain.errors import InvalidTenantStateError
from saas.domain.package import CROSS_CHECKS, BundleCatalog, CrossCheck, PackageSpec
from saas.application.run_acceptance import RunAcceptance
from saas.tests.fakes import REPLENISHMENT_WORKER, ROLES, FakeBundles, World
from saas.tests.wiring import change_package, provision_tenant, run_acceptance, suspend_tenant

CORE, SALES, CRM, REPLENISH = 'platform.core', 'shop.sales', 'crm.pipeline', 'inventory.replenishment'
CLOSE = 'shop.daily_close'
INSTALLS = {'sale': {'sale', 'kr_sale'}, 'crm': {'crm'}}
DATABASE = 'smb_os_t_cafe1'
DELIVERED = WorkflowFacts(installed=True, published=True, evidence_verified=True, enabled_schedules=1)
LIVE = f'{SALES}:live_connection_registered:toss_place'


class BundlesWithAConnector:
    """The bundles of the fakes, with the sales bundle offering the provider toss_place."""

    def load(self):
        return BundleCatalog(tuple(replace(bundle, connectors=('toss_place',)) if bundle.bundle_id == SALES else bundle
                                   for bundle in FakeBundles().load().bundles))


def unreadable_providers():
    raise InvalidConnectorError('custom_addons/agentic_smb/providers/toss_place.json is not a provider entry: broken')


def package(revision=1, bundles=(CORE, SALES), workflows=(CLOSE,), connectors=()):
    return PackageSpec('cafe1', revision, tuple(bundles), workflows=tuple(workflows), connectors=tuple(connectors))


def store(**changes):
    counts = {'connections': 1}
    for key in ('connections', 'replenishment_environments', 'replenishment_monitors', 'pos_warehouse_mismatches', 'pos_product_faults'):
        if key in changes:
            counts[key] = changes.pop(key)
    values = dict(store_ref='store-1', name='Seongsu 1', managers=1, members=frozenset({'owner', 'svc_control_worker'}),
                  workflows={CLOSE: DELIVERED}, live_connections={'toss_place': 1}, counts=counts)
    values.update(changes)
    return StoreFacts(**values)


class AcceptanceCase(unittest.TestCase):
    """A world in which the sale and crm modules install; the checks of a tenant are run through the use case."""

    def setUp(self):
        self.world = World(effects=dict(INSTALLS))

    def accept(self):
        return run_acceptance(self.world).execute(AcceptanceRequest('cafe1'))

    @staticmethod
    def verdicts(report):
        return {f'{item.owner}:{item.check}' + (f':{item.subject}' if item.subject else ''): item.verdict for item in report.items}


class ReplenishmentAcceptanceTest(AcceptanceCase):
    """A package with the replenishment bundle is accepted only when every store has an environment, a monitor that is on and the worker."""

    ROLES = ROLES + (REPLENISHMENT_WORKER,)
    MEMBERS = frozenset({'owner', 'svc_control_worker', 'svc_replenishment_worker'})
    KEYS = tuple(f'{REPLENISH}:{check}' for check in ('replenishment_account_joined', 'replenishment_environment_registered',
                                                      'replenishment_monitor_enabled'))

    def setUp(self):
        super().setUp()
        provision_tenant(self.world, roles=self.ROLES).execute_package(
            ProvisionPackageRequest('req-cafe1', package(bundles=(CORE, REPLENISH), workflows=())))

    def accept(self):
        w = self.world
        return RunAcceptance(w.registry, w.registry, w.bundles, w.providers, w.databases, w.admin, w.registry, w.clock,
                             self.ROLES).execute(AcceptanceRequest('cafe1'))

    def facts(self, **changes):
        self.world.admin.stores[DATABASE] = (store(members=self.MEMBERS, workflows={}, live_connections={}, **changes),)

    def test_before_the_registration_the_environment_and_the_monitor_are_missing_and_nothing_else_fails(self):
        self.facts(replenishment_environments=0, replenishment_monitors=0)
        verdicts = self.verdicts(self.accept())
        self.assertEqual([verdicts[key] for key in self.KEYS], [PASSED, FAILED, FAILED])
        self.assertEqual(sorted(key for key, verdict in verdicts.items() if verdict != PASSED), sorted(self.KEYS[1:]))

    def test_after_the_registration_the_environment_is_accepted(self):
        self.facts(replenishment_environments=1, replenishment_monitors=1)
        report = self.accept()
        self.assertEqual((report.outcome, report.failed, report.unknown), (ACCEPTED, 0, 0))

    def test_a_monitor_that_is_off_or_a_worker_outside_the_store_fails_only_its_own_check(self):
        self.facts(replenishment_environments=1, replenishment_monitors=0)
        self.assertEqual([key for key, verdict in self.verdicts(self.accept()).items() if verdict == FAILED], [self.KEYS[2]])
        self.world.admin.stores[DATABASE] = (store(members=self.MEMBERS - {'svc_replenishment_worker'}, workflows={}, live_connections={},
                                                   replenishment_environments=1, replenishment_monitors=1),)
        self.assertEqual([key for key, verdict in self.verdicts(self.accept()).items() if verdict == FAILED], [self.KEYS[0]])

    def test_counts_that_could_not_be_read_leave_the_two_checks_unknown(self):
        self.facts(replenishment_environments=None, replenishment_monitors=None)
        verdicts = self.verdicts(self.accept())
        self.assertEqual([verdicts[key] for key in self.KEYS], [PASSED, UNKNOWN, UNKNOWN])

    def test_a_package_without_the_bundle_is_not_asked(self):
        w = World(effects=dict(INSTALLS))
        provision_tenant(w, roles=self.ROLES).execute_package(ProvisionPackageRequest('req-cafe1', package()))
        w.admin.stores[DATABASE] = (store(members=self.MEMBERS),)
        report = RunAcceptance(w.registry, w.registry, w.bundles, w.providers, w.databases, w.admin, w.registry, w.clock,
                               self.ROLES).execute(AcceptanceRequest('cafe1'))
        self.assertFalse([item for item in report.items if 'replenishment' in item.check])


class RunAcceptanceTest(AcceptanceCase):
    def provision(self, roles=ROLES, **options):
        provision_tenant(self.world, roles=roles).execute_package(ProvisionPackageRequest('req-cafe1', package(**options)))

    def test_a_new_environment_passes_what_the_control_plane_did_and_fails_what_people_still_have_to_do(self):
        self.provision()
        report = self.accept()
        self.assertEqual(self.verdicts(report), {
            'platform.core:modules_installed': PASSED, 'platform.core:store_ready': FAILED, 'platform.core:run_account_joined': FAILED,
            'shop.sales:modules_installed': PASSED, 'shop.sales:tool_packs_enabled': PASSED, 'shop.sales:setup_done': PASSED,
            'shop.sales:connection_registered': FAILED, f'shop.sales:workflow_installed:{CLOSE}': FAILED,
            f'shop.sales:workflow_published:{CLOSE}': FAILED, f'shop.sales:schedule_enabled:{CLOSE}': FAILED})
        self.assertEqual((report.outcome, report.passed, report.failed, report.unknown, report.facts_error), (REJECTED, 4, 6, 0, None))

    def test_once_the_store_the_connection_and_the_workflow_are_ready_the_environment_is_accepted_and_the_result_is_kept(self):
        self.provision()
        self.world.admin.stores[DATABASE] = (store(),)
        report = self.accept()
        self.assertEqual((report.outcome, report.passed, report.failed, report.unknown), (ACCEPTED, 10, 0, 0))
        self.assertEqual((report.tenant_id, report.revision, report.digest, report.checked_at),
                         ('cafe1', 1, package().digest(), self.world.clock.now()))
        kept = self.world.registry.latest_acceptance_check('cafe1')
        self.assertEqual((kept.outcome, kept.revision, kept.digest, kept.checked_at, len(kept.results)),
                         (ACCEPTED, 1, package().digest(), self.world.clock.now(), 10))

    def test_every_run_is_kept_oldest_first(self):
        self.provision()
        self.accept()
        self.world.clock.advance(minutes=5)
        self.world.admin.stores[DATABASE] = (store(),)
        self.accept()
        self.assertEqual([record.outcome for record in self.world.registry.list_acceptance_checks('cafe1')], [REJECTED, ACCEPTED])

    def test_the_database_is_asked_for_the_steps_and_workflows_of_the_package_and_nothing_else_is_done(self):
        self.provision()
        before, tenant = len(self.world.journal), self.world.registry.get('cafe1')
        self.accept()
        self.assertEqual(self.world.journal[before:], [('facts', DATABASE, ('warehouse',), (CLOSE,), ())])
        self.assertEqual(self.world.registry.get('cafe1'), tenant)

    def test_the_applied_revision_is_checked_not_one_that_was_only_stored(self):
        self.provision()
        self.world.registry.add_package_spec(package(2, (CORE, SALES, CRM)), self.world.clock.now())  # stored, never applied
        report = self.accept()
        self.assertEqual((report.revision, report.digest), (1, package().digest()))
        self.assertEqual(self.world.registry.latest_acceptance_check('cafe1').digest, package().digest())
        self.assertNotIn('crm.pipeline:modules_installed', self.verdicts(report))

    def test_after_a_package_change_the_new_revision_is_checked(self):
        self.provision()
        change_package(self.world).execute(ChangePackageRequest(package(2, (CORE, SALES, CRM))))
        report = self.accept()
        self.assertEqual((report.revision, report.digest), (2, package(2, (CORE, SALES, CRM)).digest()))
        self.assertEqual(self.verdicts(report)['crm.pipeline:modules_installed'], PASSED)

    def test_an_odoo_that_does_not_answer_leaves_the_acceptance_incomplete_and_that_is_kept_too(self):
        self.provision()
        self.world.journal.fail_at['facts'] = OdooCommandError('odoo shell acceptance_facts failed (exit 1); see the log')
        report = self.accept()
        verdicts = self.verdicts(report)
        self.assertEqual({verdicts[key] for key in verdicts if key.endswith(':modules_installed')}, {PASSED})  # read from the database itself
        self.assertEqual({verdicts[key] for key in verdicts if not key.endswith(':modules_installed')}, {UNKNOWN})
        self.assertEqual((report.outcome, report.facts_error), (INCOMPLETE, 'odoo shell acceptance_facts failed (exit 1); see the log'))
        self.assertEqual(self.world.registry.latest_acceptance_check('cafe1').outcome, INCOMPLETE)

    def test_modules_that_cannot_be_read_are_unknown(self):
        self.provision()
        self.world.admin.stores[DATABASE] = (store(),)

        def unreachable(database):
            raise DatabaseOperationError('the database does not answer')
        self.world.databases.installed_modules = unreachable
        report = self.accept()
        verdicts = self.verdicts(report)
        self.assertEqual({verdicts[key] for key in verdicts if key.endswith(':modules_installed')}, {UNKNOWN})
        self.assertEqual((report.outcome, report.failed), (INCOMPLETE, 0))

    def test_a_tenant_without_the_role_that_runs_workflows_fails_the_check_of_its_account(self):
        self.provision(roles=ROLES[1:])
        self.world.admin.stores[DATABASE] = (store(),)
        report = self.accept()
        item = next(item for item in report.items if item.check == 'run_account_joined')
        self.assertEqual(item.verdict, FAILED)
        self.assertIn('control_worker', item.detail)

    def test_a_service_account_that_is_not_a_member_of_the_store_fails_only_its_own_check(self):
        self.provision()
        self.world.admin.stores[DATABASE] = (store(members=frozenset({'owner'})),)
        report = self.accept()
        self.assertEqual([item.check for item in report.items if item.verdict != PASSED], ['run_account_joined'])
        self.assertEqual(report.outcome, REJECTED)

    def test_a_tenant_that_does_not_exist_is_on_a_plan_or_is_not_in_service_is_refused_and_nothing_is_kept(self):
        with self.assertRaises(TenantNotFoundError):
            self.accept()
        provision_tenant(self.world).execute(ProvisionTenantRequest('req-plan', 'shop2', 'starter'))
        with self.assertRaises(AcceptanceNotApplicableError):
            run_acceptance(self.world).execute(AcceptanceRequest('shop2'))
        self.provision()
        suspend_tenant(self.world).execute(TenantRequest('cafe1'))
        with self.assertRaises(InvalidTenantStateError):
            self.accept()
        self.assertEqual((self.world.registry.list_acceptance_checks('cafe1'), self.world.registry.list_acceptance_checks('shop2')), ((), ()))
        self.assertNotIn('facts', self.world.journal.names())

    def test_a_tenant_whose_applied_revision_is_not_on_record_is_refused(self):
        self.provision()
        self.world.registry.list_package_specs = lambda tenant_id: ()
        with self.assertRaises(AcceptanceNotApplicableError):
            self.accept()

    def test_the_report_holds_no_secret(self):
        self.provision()
        text = json.dumps(asdict(self.accept()), default=str)
        for secret in (*self.world.generator.issued, *(value.reveal() for value in self.world.secrets.values.values())):
            self.assertNotIn(secret, text)

    def test_a_provider_file_that_cannot_be_read_does_not_stop_the_acceptance_of_a_package_without_a_connector(self):
        self.provision()
        self.world.providers.load = unreadable_providers
        self.assertEqual((self.accept().outcome, len(self.world.registry.list_acceptance_checks('cafe1'))), (REJECTED, 1))


class LiveConnectionRunTest(AcceptanceCase):
    """A package that carries a connector is checked for a real connection once its provider is verified for orders and catalog."""

    def setUp(self):
        super().setUp()
        self.world.bundles = BundlesWithAConnector()

    def provision(self, verified=True):
        if verified:
            self.world.providers.verified.add('toss_place')
        provision_tenant(self.world).execute_package(ProvisionPackageRequest('req-cafe1', package(connectors=('toss_place',))))

    def test_a_provider_that_is_not_verified_adds_no_check_and_the_database_is_not_asked_about_it(self):
        self.provision(verified=False)
        before = len(self.world.journal)
        report = self.accept()
        self.assertNotIn(LIVE, self.verdicts(report))
        self.assertEqual(self.world.journal[before:], [('facts', DATABASE, ('warehouse',), (CLOSE,), ())])

    def test_a_verified_provider_adds_the_check_and_the_database_is_asked_for_that_provider(self):
        self.provision()
        before = len(self.world.journal)
        report = self.accept()
        self.assertEqual(self.verdicts(report)[LIVE], FAILED)               # nobody has registered a real connection yet
        self.assertEqual(self.world.journal[before:], [('facts', DATABASE, ('warehouse',), (CLOSE,), ('toss_place',))])

    def test_a_store_with_mock_keys_only_rejects_and_a_store_with_a_real_connection_is_accepted(self):
        self.provision()
        self.world.admin.stores[DATABASE] = (store(live_connections={'toss_place': 0}),)
        rejected = self.accept()
        self.assertEqual((self.verdicts(rejected)[LIVE], self.verdicts(rejected)[f'{SALES}:connection_registered'], rejected.outcome),
                         (FAILED, PASSED, REJECTED))
        self.world.clock.advance(minutes=5)
        self.world.admin.stores[DATABASE] = (store(live_connections={'toss_place': 1}),)
        accepted = self.accept()
        self.assertEqual((self.verdicts(accepted)[LIVE], accepted.outcome, accepted.passed, accepted.failed), (PASSED, ACCEPTED, 11, 0))
        self.assertEqual([record.outcome for record in self.world.registry.list_acceptance_checks('cafe1')], [REJECTED, ACCEPTED])

    def test_a_provider_file_that_cannot_be_read_stops_the_acceptance_of_a_package_with_a_connector_and_keeps_nothing(self):
        self.provision()
        self.world.providers.load = unreadable_providers
        with self.assertRaises(InvalidConnectorError):
            self.accept()
        self.assertEqual(self.world.registry.list_acceptance_checks('cafe1'), ())

    def test_an_odoo_that_does_not_answer_leaves_the_check_unknown(self):
        self.provision()
        self.world.journal.fail_at['facts'] = OdooCommandError('odoo shell acceptance_facts failed (exit 1); see the log')
        report = self.accept()
        self.assertEqual((self.verdicts(report)[LIVE], report.outcome), (UNKNOWN, INCOMPLETE))

    def test_a_provider_that_is_verified_later_adds_the_check_to_the_next_run_and_the_kept_runs_stay_as_they_were(self):
        self.provision(verified=False)
        self.world.admin.stores[DATABASE] = (store(),)
        first = self.accept()
        self.world.providers.verified.add('toss_place')
        self.world.clock.advance(minutes=5)
        second = self.accept()
        self.assertEqual(len(second.items), len(first.items) + 1)
        kept = self.world.registry.list_acceptance_checks('cafe1')
        self.assertEqual([len(record.results) for record in kept], [len(first.items), len(second.items)])


class BundlesWithAPosLink:
    """The bundles of the fakes, with the three checks that join the sales bundle and the replenishment bundle."""

    def load(self):
        return BundleCatalog(FakeBundles().load().bundles, tuple(CrossCheck(check, (SALES, REPLENISH)) for check in CROSS_CHECKS))


class PosReplenishmentAcceptanceTest(AcceptanceCase):
    """A package with both bundles is accepted only when the two are joined in one store, one warehouse and products that hold stock."""

    ROLES = ROLES + (REPLENISHMENT_WORKER,)
    MEMBERS = frozenset({'owner', 'svc_control_worker', 'svc_replenishment_worker'})
    OWNER = f'{SALES}+{REPLENISH}'
    KEYS = tuple(map(f'{OWNER}:{{}}'.format, CROSS_CHECKS))  # a generator in a class body cannot see OWNER

    def setUp(self):
        super().setUp()
        self.world.bundles = BundlesWithAPosLink()
        provision_tenant(self.world, roles=self.ROLES).execute_package(
            ProvisionPackageRequest('req-cafe1', package(bundles=(CORE, SALES, REPLENISH))))

    def accept(self):
        w = self.world
        return RunAcceptance(w.registry, w.registry, w.bundles, w.providers, w.databases, w.admin, w.registry, w.clock,
                             self.ROLES).execute(AcceptanceRequest('cafe1'))

    def facts(self, **changes):
        values = dict(members=self.MEMBERS, replenishment_environments=1, replenishment_monitors=1, pos_warehouse_mismatches=0, pos_product_faults=0)
        self.world.admin.stores[DATABASE] = (store(**dict(values, **changes)),)

    def test_a_store_in_which_they_are_joined_is_accepted(self):
        self.facts()
        report = self.accept()
        self.assertEqual([self.verdicts(report)[key] for key in self.KEYS], [PASSED, PASSED, PASSED])
        self.assertEqual((report.outcome, report.failed, report.unknown), (ACCEPTED, 0, 0))

    def test_each_break_of_the_link_fails_its_own_check_and_rejects_the_delivery(self):
        for changes, failing in ((dict(connections=0), self.KEYS[0]), (dict(replenishment_environments=0, replenishment_monitors=0), self.KEYS[0]),
                                 (dict(pos_warehouse_mismatches=1), self.KEYS[1]), (dict(pos_product_faults=1), self.KEYS[2])):
            with self.subTest(changes=changes):
                self.facts(**changes)
                report = self.accept()
                self.assertEqual([key for key in self.KEYS if self.verdicts(report)[key] == FAILED], [failing])
                self.assertEqual(report.outcome, REJECTED)

    def test_a_link_that_could_not_be_read_leaves_the_delivery_incomplete_and_never_accepted(self):
        self.facts(pos_warehouse_mismatches=None, pos_product_faults=None)
        report = self.accept()
        self.assertEqual([self.verdicts(report)[key] for key in self.KEYS], [PASSED, UNKNOWN, UNKNOWN])
        self.assertEqual(report.outcome, INCOMPLETE)

    def test_a_package_without_the_replenishment_bundle_is_not_asked(self):
        w = World(effects=dict(INSTALLS))
        w.bundles = BundlesWithAPosLink()
        provision_tenant(w, roles=self.ROLES).execute_package(ProvisionPackageRequest('req-cafe1', package()))
        w.admin.stores[DATABASE] = (store(members=self.MEMBERS),)
        report = RunAcceptance(w.registry, w.registry, w.bundles, w.providers, w.databases, w.admin, w.registry, w.clock,
                               self.ROLES).execute(AcceptanceRequest('cafe1'))
        self.assertFalse([item for item in report.items if item.owner == self.OWNER])


if __name__ == '__main__':
    unittest.main()
