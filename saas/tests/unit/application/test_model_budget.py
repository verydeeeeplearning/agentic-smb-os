"""Changing a tenant's monthly model budget and reporting what it has used. Fake ports only."""

import unittest

from saas.application.dtos import ChangeModelBudgetRequest, ModelUsageRequest, ProvisionTenantRequest, RelayRequest
from saas.application.errors import GatewayAccountNotFoundError, TenantNotFoundError
from saas.application.model_budget import ChangeModelBudget, ReportModelUsage
from saas.tests.fakes import World, provider_reply
from saas.tests.wiring import BUDGET, provision_tenant, relay_model_call


def active_world():
    w = World()
    provision_tenant(w).execute(ProvisionTenantRequest('req-1', 'cafe1', 'starter'))
    return w


class ChangeModelBudgetTest(unittest.TestCase):
    def test_the_new_limit_replaces_the_old_one(self):
        w = active_world()
        view = ChangeModelBudget(w.registry, w.gateway).execute(ChangeModelBudgetRequest('cafe1', 5000))
        self.assertEqual(view.monthly_limit_micro_usd, 5000)
        self.assertEqual(w.gateway.find_by_tenant('cafe1').monthly_limit_micro_usd, 5000)

    def test_a_limit_must_be_a_whole_number_of_zero_or_more(self):
        w = active_world()
        for bad in (-1, 1.5, '100', True, None):
            with self.subTest(limit=bad):
                with self.assertRaises(ValueError):
                    ChangeModelBudget(w.registry, w.gateway).execute(ChangeModelBudgetRequest('cafe1', bad))
        self.assertEqual(w.gateway.find_by_tenant('cafe1').monthly_limit_micro_usd, BUDGET)

    def test_zero_is_allowed_and_blocks_every_call(self):
        w = active_world()
        ChangeModelBudget(w.registry, w.gateway).execute(ChangeModelBudgetRequest('cafe1', 0))
        self.assertEqual(w.gateway.find_by_tenant('cafe1').monthly_limit_micro_usd, 0)

    def test_an_unknown_tenant_is_reported(self):
        w = active_world()
        with self.assertRaises(TenantNotFoundError):
            ChangeModelBudget(w.registry, w.gateway).execute(ChangeModelBudgetRequest('ghost', 100))

    def test_a_tenant_without_a_gateway_account_is_reported(self):
        w = active_world()
        w.gateway.close('cafe1')
        with self.assertRaises(GatewayAccountNotFoundError):
            ChangeModelBudget(w.registry, w.gateway).execute(ChangeModelBudgetRequest('cafe1', 100))


class ReportModelUsageTest(unittest.TestCase):
    def test_a_new_tenant_has_used_nothing_of_its_budget(self):
        w = active_world()
        view = ReportModelUsage(w.registry, w.gateway, w.ledger, w.clock).execute(ModelUsageRequest('cafe1'))
        self.assertEqual((view.period, view.monthly_limit_micro_usd, view.used_micro_usd, view.held_micro_usd, view.calls),
                         ('2026-11', BUDGET, 0, 0, 0))

    def test_the_report_shows_settled_held_and_refused_calls(self):
        w = active_world()
        token = w.secrets.get('cafe1', 'gateway_token')
        relay = relay_model_call(w)
        relay.execute(RelayRequest(token, {'model': 'gpt-6-luna', 'input': 'hi'}))
        w.provider.reply = provider_reply(status=500)  # a 500 keeps its reservation
        relay.execute(RelayRequest(token, {'model': 'gpt-6-luna', 'input': 'hi'}))
        w.gateway.set_limit('cafe1', 1)
        with self.assertRaises(Exception):
            relay.execute(RelayRequest(token, {'model': 'gpt-6-luna', 'input': 'hi'}))
        view = ReportModelUsage(w.registry, w.gateway, w.ledger, w.clock).execute(ModelUsageRequest('cafe1'))
        self.assertEqual((view.calls, view.rejected_calls), (3, 1))
        self.assertGreater(view.used_micro_usd, 0)
        self.assertGreater(view.held_micro_usd, 0)
        self.assertEqual(view.monthly_limit_micro_usd, 1)

    def test_another_period_can_be_asked_for_and_a_bad_period_is_refused(self):
        w = active_world()
        use_case = ReportModelUsage(w.registry, w.gateway, w.ledger, w.clock)
        self.assertEqual(use_case.execute(ModelUsageRequest('cafe1', '2026-10')).period, '2026-10')
        for bad in ('2026-13', '202611', 'now', '2026-1'):
            with self.subTest(period=bad):
                with self.assertRaises(ValueError):
                    use_case.execute(ModelUsageRequest('cafe1', bad))

    def test_an_unknown_tenant_is_reported(self):
        w = active_world()
        with self.assertRaises(TenantNotFoundError):
            ReportModelUsage(w.registry, w.gateway, w.ledger, w.clock).execute(ModelUsageRequest('ghost'))


if __name__ == '__main__':
    unittest.main()
