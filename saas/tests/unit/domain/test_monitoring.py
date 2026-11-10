"""Alert rules of the monitor. Each rule is a pure function of what the control plane already knows."""

import unittest
from datetime import datetime, timedelta, timezone

from saas.domain.backup import PG_DUMP, BackupRecord, RestoreCheck
from saas.domain.errors import InvalidMonitorThresholdError
from saas.domain.lease import MAX_TTL_SECONDS, Lease
from saas.domain.model_usage import PeriodUsage
from saas.domain.monitoring import (Alert, MonitorThresholds, Severity, backup_alerts, budget_alerts, lease_alerts, sort_alerts,
                                    tenant_alerts)
from saas.domain.tenant import Tenant

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
TH = MonitorThresholds()


def tenant(status='active', created_ago=timedelta(days=10)):
    base = Tenant.request('cafe1', 'starter', NOW - created_ago)
    if status == 'provisioning':
        return base
    if status == 'failed':
        return base.fail('odoo exited with 1')
    active = base.activate(('control_worker',), NOW + timedelta(days=30))
    if status == 'suspended':
        return active.suspend(NOW - timedelta(hours=1))
    if status == 'deleting':
        return active.suspend(NOW - timedelta(hours=2)).begin_delete()
    return active


def codes(alerts):
    return [alert.code for alert in alerts]


class ThresholdTest(unittest.TestCase):
    def test_defaults_are_the_provisional_values(self):
        self.assertEqual((TH.provisioning_minutes, TH.lease_grace_seconds, TH.budget_warn_ratio, TH.backup_max_age_hours,
                          TH.restore_check_max_age_days), (30, 60, 0.8, 36, 7))

    def test_bad_values_are_refused(self):
        for options in ({'provisioning_minutes': 0}, {'lease_grace_seconds': -1}, {'budget_warn_ratio': 0}, {'budget_warn_ratio': 1.5},
                        {'backup_max_age_hours': 0}, {'restore_check_max_age_days': 0}):
            with self.subTest(options=options):
                with self.assertRaises(InvalidMonitorThresholdError):
                    MonitorThresholds(**options)


class TenantAlertsTest(unittest.TestCase):
    def test_a_healthy_tenant_raises_nothing(self):
        for status in ('active', 'suspended'):
            self.assertEqual(tenant_alerts(tenant(status), now=NOW, database_exists=True, thresholds=TH), [])

    def test_a_failed_tenant_is_critical_and_carries_the_reason(self):
        [alert] = tenant_alerts(tenant('failed'), now=NOW, database_exists=True, thresholds=TH)
        self.assertEqual((alert.severity, alert.code, alert.subject), (Severity.CRITICAL, 'tenant_failed', 'cafe1'))
        self.assertIn('odoo exited with 1', alert.message)

    def test_provisioning_is_fine_at_first_and_a_warning_when_it_takes_too_long(self):
        self.assertEqual(tenant_alerts(tenant('provisioning', timedelta(minutes=29)), now=NOW, database_exists=False, thresholds=TH), [])
        [alert] = tenant_alerts(tenant('provisioning', timedelta(minutes=31)), now=NOW, database_exists=False, thresholds=TH)
        self.assertEqual((alert.severity, alert.code), (Severity.WARNING, 'provisioning_stuck'))

    def test_a_deletion_that_did_not_finish_is_a_warning(self):
        [alert] = tenant_alerts(tenant('deleting'), now=NOW, database_exists=True, thresholds=TH)
        self.assertEqual((alert.severity, alert.code), (Severity.WARNING, 'deletion_unfinished'))

    def test_a_missing_database_is_critical_for_a_tenant_in_service(self):
        for status in ('active', 'suspended'):
            [alert] = tenant_alerts(tenant(status), now=NOW, database_exists=False, thresholds=TH)
            self.assertEqual((alert.severity, alert.code), (Severity.CRITICAL, 'tenant_database_missing'))


class LeaseAlertsTest(unittest.TestCase):
    def lease(self, expired_for, workload='monitor:m1'):
        return Lease('cafe1', workload, 'worker-a', 1, NOW - expired_for)

    def test_a_lease_that_is_still_held_raises_nothing(self):
        self.assertEqual(lease_alerts(tenant(), [self.lease(timedelta(seconds=-30))], now=NOW, thresholds=TH), [])

    def test_a_lease_expired_within_the_grace_period_raises_nothing(self):
        self.assertEqual(lease_alerts(tenant(), [self.lease(timedelta(seconds=60))], now=NOW, thresholds=TH), [])

    def test_a_lease_expired_longer_than_the_grace_period_is_executor_lag(self):
        [alert] = lease_alerts(tenant(), [self.lease(timedelta(seconds=300))], now=NOW, thresholds=TH)
        self.assertEqual((alert.severity, alert.code, alert.subject), (Severity.WARNING, 'worker_lease_expired', 'cafe1/monitor:m1'))
        self.assertIn('300', alert.message)

    def test_an_active_tenant_with_no_lease_at_all_is_only_information(self):
        [alert] = lease_alerts(tenant(), [], now=NOW, thresholds=TH)
        self.assertEqual((alert.severity, alert.code), (Severity.INFO, 'no_worker'))

    def test_a_suspended_tenant_needs_no_worker(self):
        self.assertEqual(lease_alerts(tenant('suspended'), [], now=NOW, thresholds=TH), [])
        self.assertEqual(lease_alerts(tenant('suspended'), [self.lease(timedelta(hours=2))], now=NOW, thresholds=TH), [])

    def test_a_worker_still_holding_a_tenant_suspended_longer_than_any_lease_lasts_is_critical(self):
        suspended = tenant('active').suspend(NOW - timedelta(seconds=MAX_TTL_SECONDS + 1))
        held = Lease('cafe1', 'monitor:m1', 'worker-a', 3, NOW + timedelta(seconds=30))
        [alert] = lease_alerts(suspended, [held], now=NOW, thresholds=TH)
        self.assertEqual((alert.severity, alert.code), (Severity.CRITICAL, 'worker_serving_suspended_tenant'))

    def test_a_worker_that_has_not_yet_noticed_a_fresh_suspension_is_normal(self):
        suspended = tenant('active').suspend(NOW - timedelta(seconds=20))
        held = Lease('cafe1', 'monitor:m1', 'worker-a', 3, NOW + timedelta(seconds=30))
        self.assertEqual(lease_alerts(suspended, [held], now=NOW, thresholds=TH), [])


class BudgetAlertsTest(unittest.TestCase):
    def usage(self, settled=0, held=0, rejected=0, calls=0):
        return PeriodUsage(settled_micro_usd=settled, held_micro_usd=held, rejected_calls=rejected, calls=calls)

    def test_a_budget_in_normal_use_raises_nothing(self):
        self.assertEqual(budget_alerts('cafe1', 1000, self.usage(settled=700), thresholds=TH), [])

    def test_reaching_the_warning_ratio_is_a_warning_and_the_limit_is_critical(self):
        [warning] = budget_alerts('cafe1', 1000, self.usage(settled=800), thresholds=TH)
        self.assertEqual((warning.severity, warning.code), (Severity.WARNING, 'model_budget_near_limit'))
        [critical] = budget_alerts('cafe1', 1000, self.usage(settled=900, held=100), thresholds=TH)
        self.assertEqual((critical.severity, critical.code), (Severity.CRITICAL, 'model_budget_exhausted'))

    def test_held_money_counts_like_spent_money(self):
        [alert] = budget_alerts('cafe1', 1000, self.usage(settled=100, held=700), thresholds=TH)
        self.assertEqual(alert.code, 'model_budget_near_limit')

    def test_a_refused_call_is_reported_even_below_the_ratio(self):
        [alert] = budget_alerts('cafe1', 1000, self.usage(settled=100, rejected=2), thresholds=TH)
        self.assertEqual((alert.severity, alert.code), (Severity.WARNING, 'model_calls_rejected'))

    def test_a_zero_budget_is_a_decision_not_an_incident_until_a_call_is_refused(self):
        self.assertEqual(budget_alerts('cafe1', 0, self.usage(), thresholds=TH), [])
        [alert] = budget_alerts('cafe1', 0, self.usage(rejected=1), thresholds=TH)
        self.assertEqual(alert.code, 'model_budget_exhausted')

    def test_no_account_means_nothing_to_report(self):
        self.assertEqual(budget_alerts('cafe1', None, self.usage(settled=5), thresholds=TH), [])


class BackupAlertsTest(unittest.TestCase):
    def dump(self, age):
        return BackupRecord(PG_DUMP, f'dump-{age}', NOW - age, 10)

    def check(self, age, ok=True):
        return RestoreCheck('dump', NOW - age, ok, () if ok else ('res_partner: 5 rows expected, 4 found',), 3.0)

    def alerts(self, *, dump, check, status='active', created_ago=timedelta(days=10)):
        return backup_alerts(tenant(status, created_ago), latest_dump=dump, latest_check=check, now=NOW, thresholds=TH)

    def test_a_recent_dump_with_a_recent_passing_check_raises_nothing(self):
        self.assertEqual(self.alerts(dump=self.dump(timedelta(hours=5)), check=self.check(timedelta(days=2))), [])

    def test_no_dump_is_a_warning_for_an_old_tenant_but_not_for_a_new_one(self):
        self.assertEqual(codes(self.alerts(dump=None, check=None)), ['backup_missing'])
        self.assertEqual(self.alerts(dump=None, check=None, created_ago=timedelta(hours=3)), [])

    def test_a_dump_older_than_the_limit_is_stale(self):
        alerts = self.alerts(dump=self.dump(timedelta(hours=37)), check=self.check(timedelta(days=1)))
        self.assertEqual(codes(alerts), ['backup_stale'])

    def test_a_missing_or_old_restore_check_is_a_warning(self):
        self.assertEqual(codes(self.alerts(dump=self.dump(timedelta(hours=1)), check=None)), ['restore_check_stale'])
        self.assertEqual(codes(self.alerts(dump=self.dump(timedelta(hours=1)), check=self.check(timedelta(days=8)))), ['restore_check_stale'])

    def test_a_failed_restore_check_is_critical(self):
        [alert] = self.alerts(dump=self.dump(timedelta(hours=1)), check=self.check(timedelta(hours=1), ok=False))
        self.assertEqual((alert.severity, alert.code), (Severity.CRITICAL, 'restore_check_failed'))
        self.assertIn('res_partner', alert.message)

    def test_tenants_that_are_not_in_service_are_not_checked(self):
        for status in ('failed', 'provisioning'):
            self.assertEqual(self.alerts(dump=None, check=None, status=status), [])


class SortAlertsTest(unittest.TestCase):
    def test_the_most_severe_come_first_then_by_code_and_subject(self):
        alerts = [Alert(Severity.INFO, 'a', 'x', ''), Alert(Severity.CRITICAL, 'z', 'b', ''), Alert(Severity.WARNING, 'm', 'x', ''),
                  Alert(Severity.CRITICAL, 'z', 'a', ''), Alert(Severity.CRITICAL, 'c', 'a', '')]
        self.assertEqual([(a.severity.value, a.code, a.subject) for a in sort_alerts(alerts)],
                         [('critical', 'c', 'a'), ('critical', 'z', 'a'), ('critical', 'z', 'b'), ('warning', 'm', 'x'), ('info', 'a', 'x')])


if __name__ == '__main__':
    unittest.main()
