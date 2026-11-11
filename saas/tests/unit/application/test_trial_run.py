"""An operator asks for one trial run of a workflow the package of a customer delivers.

The request is made in the name of a manager of the store, as the screen does, so the rules of the customer database
decide. The control plane only checks what it knows: the tenant is in service and follows a package, the package delivers
the workflow, the day is a day, and the monthly model budget is not used up. The run itself is executed by a worker."""

import unittest

from saas.application.dtos import (ProvisionPackageRequest, ProvisionTenantRequest, RegisterConnectorRequest, RequestTrialRunRequest,
                                   TenantRequest)
from saas.application.errors import (AcceptanceNotApplicableError, GatewayAccountNotFoundError, OdooCommandError, TenantNotFoundError,
                                     TrialRunRefusedError)
from saas.application.register_connector import RegisterConnector
from saas.domain.errors import InvalidTenantStateError
from saas.domain.package import PackageSpec
from saas.domain.secret import Secret
from saas.domain.service_role import ServiceRole
from saas.domain.trial_run import InvalidTrialRunError
from saas.tests.fakes import ROLES, World
from saas.tests.wiring import provision_tenant, request_trial_run, suspend_tenant
from saas.domain.model_usage import CallRecord, CallStatus, usage_period

CORE, SALES, CLOSE = 'platform.core', 'shop.sales', 'shop.daily_close'
INSTALLS = {'sale': {'sale', 'kr_sale'}}
DATABASE, STORE = 'smb_os_t_cafe1', 'store-0001'
COLLECT = ServiceRole('operations_worker', ('agentic_smb.group_smb_operations_worker',), 'smb_operations')


def package(workflows=(CLOSE,)):
    return PackageSpec('cafe1', 1, (CORE, SALES), workflows=tuple(workflows))


def request(**changes):
    values = dict(tenant_id='cafe1', store_ref=STORE, workflow=CLOSE, connection_ref='connection-0001', business_date='2026-11-10')
    values.update(changes)
    return RequestTrialRunRequest(**values)


class RequestTrialRunTest(unittest.TestCase):
    def setUp(self):
        self.w = World(effects=dict(INSTALLS))
        provision_tenant(self.w, roles=ROLES + (COLLECT,)).execute_package(ProvisionPackageRequest('req-cafe1', package()))
        self.w.admin.connector_stores[DATABASE] = {STORE: 'owner@cafe1'}
        self.w.admin.trial_workflows[DATABASE] = {STORE: {CLOSE}}
        keys = {'access_key': Secret('ACCESS-KEY-VALUE-123'), 'secret_key': Secret('SECRET-KEY-VALUE-456')}
        registered = RegisterConnector(self.w.registry, self.w.providers, self.w.secrets, self.w.admin).execute(RegisterConnectorRequest(
            'cafe1', STORE, 'toss_place', '420000000001', '성수 본점 토스', keys, 'mock_contract'))
        self.connection = registered.connection_ref
        self.journal_before = len(self.w.journal)

    def ask(self, **changes):
        return request_trial_run(self.w).execute(request(**{'connection_ref': self.connection, **changes}))

    def calls(self):
        return [step for step in self.w.journal[self.journal_before:] if step[0] == 'request_trial_run']

    def test_the_run_is_requested_in_the_name_of_a_manager_and_the_view_says_which_run_it_is_and_what_budget_is_left(self):
        view = self.ask()
        self.assertEqual((view.tenant_id, view.store_ref, view.workflow, view.connection_ref, view.business_date),
                         ('cafe1', STORE, CLOSE, self.connection, '2026-11-10'))
        self.assertEqual((view.run_ref, view.owner_login), ('run-0001', 'owner@cafe1'))
        self.assertTrue(view.version_ref)
        self.assertEqual(view.monthly_limit_micro_usd, 2_000_000)
        self.assertEqual(self.calls(), [('request_trial_run', DATABASE, STORE, CLOSE, self.connection, '2026-11-10')])

    def test_a_second_request_is_a_second_run_and_a_named_manager_must_be_a_manager_of_the_store(self):
        self.assertEqual(self.ask().run_ref, 'run-0001')
        self.assertEqual(self.ask(business_date='2026-11-11').run_ref, 'run-0002')
        with self.assertRaises(TrialRunRefusedError) as caught:
            self.ask(owner_login='someone@else')
        self.assertEqual(caught.exception.code, 'owner_not_manager')

    def test_a_tenant_that_is_not_in_service_or_does_not_follow_a_package_gets_no_run(self):
        suspend_tenant(self.w).execute(TenantRequest('cafe1'))
        with self.assertRaises(InvalidTenantStateError):
            self.ask()
        self.assertEqual(self.calls(), [])
        w = World()
        provision_tenant(w).execute(ProvisionTenantRequest('req-plan', 'planco', 'starter'))
        with self.assertRaises(InvalidTenantStateError):
            request_trial_run(w).execute(request(tenant_id='planco'))
        self.assertEqual([step for step in w.journal if step[0] == 'request_trial_run'], [])

    def test_an_unknown_tenant_is_refused(self):
        with self.assertRaises(TenantNotFoundError):
            request_trial_run(self.w).execute(request(tenant_id='nobody'))

    def test_a_workflow_the_package_does_not_deliver_is_refused_before_the_database_is_asked(self):
        for workflow in ('shop.other', 'Shop.Daily_Close', ''):
            with self.subTest(workflow=workflow), self.assertRaises(TrialRunRefusedError) as caught:
                self.ask(workflow=workflow)
            self.assertEqual(caught.exception.code, 'workflow_not_in_package')
        self.assertEqual(self.calls(), [])

    def test_a_package_revision_that_is_not_on_record_gives_no_run_because_nothing_says_what_was_delivered(self):
        self.w.registry.list_package_specs = lambda tenant_id: ()
        with self.assertRaises(AcceptanceNotApplicableError):
            self.ask()
        self.assertEqual(self.calls(), [])

    def test_a_day_that_is_not_a_calendar_day_is_refused_before_the_database_is_asked(self):
        for text in ('2026-13-01', '2026-02-30', 'yesterday', '', '2026-11-1', '2026-11-10T00:00:00', ' 2026-11-10', None, 20261110):
            with self.subTest(text=text), self.assertRaises(InvalidTrialRunError):
                self.ask(business_date=text)
        self.assertEqual(self.calls(), [])

    def test_a_used_up_monthly_model_budget_is_refused_because_the_run_could_not_make_its_first_call(self):
        self.w.gateway.set_limit('cafe1', 0)
        with self.assertRaises(TrialRunRefusedError) as caught:
            self.ask()
        self.assertEqual(caught.exception.code, 'model_budget_used_up')
        self.assertEqual(self.calls(), [])

    def test_a_tenant_without_a_model_account_is_refused(self):
        self.w.gateway.close('cafe1')
        with self.assertRaises(GatewayAccountNotFoundError):
            self.ask()
        self.assertEqual(self.calls(), [])

    def test_the_reasons_of_the_customer_database_come_through_and_leave_no_run(self):
        self.w.admin.trial_workflows[DATABASE] = {STORE: set()}          # the workflow is delivered but not installed in the store
        for code, changes in {'workflow_not_installed': {}, 'store_not_found': dict(store_ref='store-9999')}.items():
            with self.subTest(code=code), self.assertRaises(TrialRunRefusedError) as caught:
                self.ask(**changes)
            self.assertEqual(caught.exception.code, code)
        self.w.admin.trial_workflows[DATABASE] = {STORE: {CLOSE}}
        with self.assertRaises(TrialRunRefusedError) as caught:
            self.ask(connection_ref='nope')
        self.assertEqual(caught.exception.code, 'connection_not_found')
        self.assertEqual(self.w.admin.trial_runs.get(DATABASE, []), [])

    def test_a_database_that_cannot_be_asked_is_an_operator_problem_not_a_refusal(self):
        self.w.admin.fail_trial_run = OdooCommandError('odoo shell trial_run failed')
        with self.assertRaises(OdooCommandError):
            self.ask()

    def spend(self, micro_usd, status):
        """One call of the given cost in the usage ledger, as the gateway writes it (see OpsCase.spend)."""
        now = self.w.clock.now()
        period = usage_period(now)
        self.w.ledger.record_call('cafe1', period, lambda usage: CallRecord(
            call_id=f'call-{status.value}-{micro_usd}', tenant_id='cafe1', period=period, model='m', status=status,
            reserved_micro_usd=micro_usd, actual_micro_usd=micro_usd if status is CallStatus.SETTLED else None, input_tokens=1,
            output_tokens=1, response_id=None, created_at=now))

    def test_money_held_for_calls_that_are_still_open_counts_against_the_monthly_budget(self):
        self.spend(2_000_000, CallStatus.HELD)
        with self.assertRaises(TrialRunRefusedError) as caught:
            self.ask()
        self.assertEqual(caught.exception.code, 'model_budget_used_up')
        self.assertEqual(self.calls(), [])

    def test_the_view_says_how_much_of_the_monthly_budget_is_left_after_used_and_held_money(self):
        self.spend(300_000, CallStatus.SETTLED)
        self.spend(200_000, CallStatus.HELD)
        view = self.ask()
        self.assertEqual((view.monthly_limit_micro_usd, view.remaining_micro_usd), (2_000_000, 1_500_000))

    def test_the_workflows_of_the_revision_the_database_holds_count_and_not_those_of_a_later_stored_one(self):
        self.w.registry.add_package_spec(PackageSpec('cafe1', 2, (CORE, SALES), workflows=()), self.w.clock.now())
        self.assertEqual(self.w.registry.get('cafe1').package_revision, 1)
        self.assertEqual(self.ask().workflow, CLOSE)

    def test_a_request_that_is_wrong_in_more_than_one_way_is_refused_for_the_day_first_then_the_workflow_then_the_budget(self):
        self.w.gateway.set_limit('cafe1', 0)
        with self.assertRaises(InvalidTrialRunError):
            self.ask(workflow='shop.other', business_date='yesterday')
        with self.assertRaises(TrialRunRefusedError) as caught:
            self.ask(workflow='shop.other')
        self.assertEqual(caught.exception.code, 'workflow_not_in_package')
        with self.assertRaises(TrialRunRefusedError) as caught:
            self.ask()
        self.assertEqual(caught.exception.code, 'model_budget_used_up')


if __name__ == '__main__':
    unittest.main()
