"""Which tenants an upgrade touches, in which order, and when a rollout stops. No ports, no I/O."""

import unittest
from datetime import datetime, timedelta, timezone

from saas.domain.tenant import Tenant
from saas.domain.upgrade import FAILURES, UpgradeOutcome, must_stop, select_for_rollout

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def tenants():
    def make(tenant_id):
        return Tenant.request(tenant_id, 'starter', T0)

    active_b = make('cafeb').activate(('control_worker',), T0 + timedelta(days=90))
    active_a = make('cafea').activate(('control_worker',), T0 + timedelta(days=90))
    suspended_c = make('cafec').activate(('control_worker',), T0 + timedelta(days=90)).suspend(T0)
    return [active_b, make('cafed'), make('cafee').fail('boom'), suspended_c,
            make('cafef').activate((), T0).suspend(T0).begin_delete().mark_deleted(T0), active_a]


class SelectForRolloutTest(unittest.TestCase):
    def test_active_and_suspended_tenants_are_selected_in_id_order_so_the_first_is_a_canary(self):
        selected, _ = select_for_rollout(tenants())
        self.assertEqual([tenant.tenant_id for tenant in selected], ['cafea', 'cafeb', 'cafec'])

    def test_every_other_tenant_is_skipped_with_its_status_as_the_reason(self):
        _, skipped = select_for_rollout(tenants())
        self.assertEqual([(tenant.tenant_id, reason) for tenant, reason in skipped],
                         [('cafed', 'provisioning'), ('cafee', 'failed'), ('cafef', 'deleted')])

    def test_a_list_of_ids_narrows_the_selection(self):
        selected, skipped = select_for_rollout(tenants(), only=['cafeb', 'cafee'])
        self.assertEqual([tenant.tenant_id for tenant in selected], ['cafeb'])
        self.assertEqual([tenant.tenant_id for tenant, _ in skipped], ['cafee'])

    def test_an_empty_list_means_every_tenant(self):
        self.assertEqual(len(select_for_rollout(tenants(), only=())[0]), 3)


class StopRuleTest(unittest.TestCase):
    def test_a_rollout_stops_when_the_failures_reach_the_limit(self):
        self.assertFalse(must_stop(0, 1))
        self.assertTrue(must_stop(1, 1))
        self.assertFalse(must_stop(1, 2))
        self.assertTrue(must_stop(2, 2))

    def test_the_failing_outcomes_are_exactly_those_an_operator_has_to_look_at(self):
        self.assertEqual(FAILURES, {UpgradeOutcome.ROLLED_BACK, UpgradeOutcome.ROLLBACK_FAILED, UpgradeOutcome.BACKUP_FAILED,
                                    UpgradeOutcome.UPGRADED_NOT_RESUMED, UpgradeOutcome.REHEARSAL_FAILED, UpgradeOutcome.FAILED})
        self.assertNotIn(UpgradeOutcome.UPGRADED, FAILURES)
        self.assertNotIn(UpgradeOutcome.NOT_STARTED, FAILURES)


if __name__ == '__main__':
    unittest.main()
