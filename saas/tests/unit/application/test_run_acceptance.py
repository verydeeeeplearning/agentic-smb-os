"""Use case: run the acceptance checks of the package a tenant is on, and keep the result."""

import json
import unittest
from dataclasses import asdict

from saas.application.dtos import AcceptanceRequest, ChangePackageRequest, ProvisionPackageRequest, ProvisionTenantRequest, TenantRequest
from saas.application.errors import AcceptanceNotApplicableError, DatabaseOperationError, OdooCommandError, TenantNotFoundError
from saas.domain.acceptance import ACCEPTED, FAILED, INCOMPLETE, PASSED, REJECTED, UNKNOWN, StoreFacts, WorkflowFacts
from saas.domain.errors import InvalidTenantStateError
from saas.domain.package import PackageSpec
from saas.tests.fakes import ROLES, World
from saas.tests.wiring import change_package, provision_tenant, run_acceptance, suspend_tenant

CORE, SALES, CRM = 'platform.core', 'shop.sales', 'crm.pipeline'
CLOSE = 'shop.daily_close'
INSTALLS = {'sale': {'sale', 'kr_sale'}, 'crm': {'crm'}}
DATABASE = 'smb_os_t_cafe1'
DELIVERED = WorkflowFacts(installed=True, published=True, evidence_verified=True, enabled_schedules=1)


def package(revision=1, bundles=(CORE, SALES), workflows=(CLOSE,)):
    return PackageSpec('cafe1', revision, tuple(bundles), workflows=tuple(workflows))


def store(**changes):
    values = dict(store_ref='store-1', name='Seongsu 1', managers=1, members=frozenset({'owner', 'svc_control_worker'}), connections=1,
                  workflows={CLOSE: DELIVERED})
    values.update(changes)
    return StoreFacts(**values)


class RunAcceptanceTest(unittest.TestCase):
    def setUp(self):
        self.world = World(effects=dict(INSTALLS))

    def provision(self, roles=ROLES, **options):
        provision_tenant(self.world, roles=roles).execute_package(ProvisionPackageRequest('req-cafe1', package(**options)))

    def accept(self):
        return run_acceptance(self.world).execute(AcceptanceRequest('cafe1'))

    @staticmethod
    def verdicts(report):
        return {f'{item.owner}:{item.check}' + (f':{item.subject}' if item.subject else ''): item.verdict for item in report.items}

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
        self.assertEqual(self.world.journal[before:], [('facts', DATABASE, ('warehouse',), (CLOSE,))])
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


if __name__ == '__main__':
    unittest.main()
