"""The monitor: one report with the state of every tenant and the alerts the rules raise from it."""

from saas.application.cell_health import prometheus_text
from saas.application.dtos import AcquireLeaseRequest, CellHealthRequest, DeleteTenantRequest, RestoreBackupRequest, TenantRequest
from saas.application.errors import RestoreVerificationError
from saas.domain.model_usage import CallStatus
from saas.domain.monitoring import MonitorThresholds, Severity
from saas.tests.ops_case import OpsCase
from saas.tests.wiring import acquire_lease, backup_dump, backup_snapshot, cell_health, delete_tenant, restore_backup

GATEWAY = 'http://127.0.0.1:8090'


class HealthCase(OpsCase):
    def setUp(self):
        super().setUp()
        self.w.probe.reachable.add(GATEWAY)

    def make_healthy(self, *tenant_ids, suspended=()):
        """Tenants in service, each with a recent dump that passed a restore test and, unless suspended, a worker that holds its
        lease. All of them are prepared at the same moment, so none of the leases has run out before the report is made."""
        tenant_ids = tenant_ids or ('cafe1',)
        for tenant_id in tenant_ids:
            self.add_tenant(tenant_id, suspended=tenant_id in suspended)
        self.hours(2)
        for tenant_id in tenant_ids:
            backup_dump(self.w).execute(TenantRequest(tenant_id))
            restore_backup(self.w).execute(RestoreBackupRequest(tenant_id, target_database=f'smb_os_bk_chk_{tenant_id}', keep=False))
            if tenant_id not in suspended:
                acquire_lease(self.w).execute(AcquireLeaseRequest(tenant_id, 'monitor:m1', 'worker-a', 600))
        return [f'smb_os_t_{tenant_id}' for tenant_id in tenant_ids]

    def report(self, thresholds=MonitorThresholds(), gateway_url=GATEWAY):
        return cell_health(self.w, thresholds).execute(CellHealthRequest(gateway_url=gateway_url))

    def codes(self, report):
        return [(alert.code, alert.subject) for alert in report.alerts]


class HealthyCellTest(HealthCase):
    def test_a_healthy_cell_has_no_alerts_and_describes_every_tenant(self):
        self.make_healthy('cafe1', 'cafe2', suspended=('cafe2',))
        report = self.report()
        self.assertEqual(report.alerts, ())
        self.assertEqual(report.status_counts, {'active': 1, 'suspended': 1})
        by_id = {tenant.tenant_id: tenant for tenant in report.tenants}
        self.assertTrue(by_id['cafe1'].database_exists)
        self.assertEqual((by_id['cafe1'].lease_count, by_id['cafe1'].expired_lease_count), (1, 0))
        self.assertEqual(by_id['cafe1'].last_dump_age_seconds, 0.0)
        self.assertTrue(by_id['cafe1'].last_restore_check_ok)
        self.assertEqual((by_id['cafe1'].budget_used_micro_usd, by_id['cafe1'].budget_limit_micro_usd), (0, 2_000_000))
        self.assertEqual(report.generated_at, self.w.clock.now())

    def test_the_gateway_is_asked_only_when_its_address_is_given(self):
        self.make_healthy()
        self.report(gateway_url=None)
        self.assertEqual(self.w.probe.asked, [])
        self.report()
        self.assertEqual(self.w.probe.asked, [GATEWAY])

    def test_deleted_tenants_are_left_out(self):
        self.make_healthy()
        self.add_tenant('cafe8', suspended=True)
        self.hours(1)
        backup_snapshot(self.w).execute(TenantRequest('cafe8'))
        delete_tenant(self.w).execute(DeleteTenantRequest('cafe8', 'cafe8'))
        self.assertEqual({tenant.tenant_id for tenant in self.report().tenants}, {'cafe1'})


class AlertTest(HealthCase):
    def test_a_failed_tenant_and_a_missing_database(self):
        database, = self.make_healthy('cafe1')
        self.add_raw_tenant('cafe2', 'failed')
        del self.w.databases.databases[database]
        self.assertEqual(sorted(self.codes(self.report())), [('tenant_database_missing', 'cafe1'), ('tenant_failed', 'cafe2')])

    def test_a_worker_that_stopped_renewing_is_executor_lag(self):
        self.make_healthy()
        self.hours(1)  # the lease lasted 10 minutes
        report = self.report()
        self.assertIn(('worker_lease_expired', 'cafe1/monitor:m1'), self.codes(report))
        tenant, = report.tenants
        self.assertEqual(tenant.expired_lease_count, 1)
        self.assertEqual(tenant.max_lease_lag_seconds, 3000.0)  # one hour later, ten minutes after the lease was granted

    def test_the_model_budget_is_watched_from_the_warning_ratio_to_exhaustion(self):
        self.make_healthy()
        self.spend('cafe1', 1_700_000)
        self.assertEqual(self.codes(self.report()), [('model_budget_near_limit', 'cafe1')])
        self.spend('cafe1', 400_000)
        report = self.report()
        self.assertEqual(self.codes(report), [('model_budget_exhausted', 'cafe1')])
        self.assertEqual(report.tenants[0].budget_used_micro_usd, 2_100_000)

    def test_a_held_reservation_counts_against_the_budget(self):
        self.make_healthy()
        self.spend('cafe1', 1_900_000, status=CallStatus.UNKNOWN)
        self.assertEqual(self.codes(self.report()), [('model_budget_near_limit', 'cafe1')])

    def test_a_stale_dump_and_an_old_restore_test_are_warnings(self):
        self.make_healthy()
        self.hours(40)
        self.assertEqual(sorted(code for code, _ in self.codes(self.report())), ['backup_stale', 'worker_lease_expired'])
        self.days(8)
        self.assertIn(('restore_check_stale', 'cafe1'), self.codes(self.report()))

    def test_a_failed_restore_test_is_critical(self):
        self.make_healthy()
        self.w.dumps.damage_restore = lambda database: self.w.databases.rows[database].update(res_partner=0)
        with self.assertRaises(RestoreVerificationError):
            restore_backup(self.w).execute(RestoreBackupRequest('cafe1', target_database='smb_os_bk_chk_again', keep=False))
        report = self.report()
        alert, = [alert for alert in report.alerts if alert.code == 'restore_check_failed']
        self.assertEqual(alert.severity, Severity.CRITICAL)

    def test_a_gateway_that_does_not_answer_is_critical(self):
        self.make_healthy()
        self.w.probe.reachable.clear()
        alert, = self.report().alerts
        self.assertEqual((alert.severity, alert.code, alert.subject), (Severity.CRITICAL, 'gateway_unreachable', 'gateway'))

    def test_the_alerts_are_ordered_with_the_most_severe_first(self):
        self.make_healthy('cafe1', 'cafe3')
        self.add_raw_tenant('cafe2', 'failed')
        self.spend('cafe3', 1_700_000)
        self.w.probe.reachable.clear()
        severities = [alert.severity for alert in self.report().alerts]
        self.assertEqual(severities, sorted(severities, key=[Severity.CRITICAL, Severity.WARNING, Severity.INFO].index))
        self.assertEqual(severities[0], Severity.CRITICAL)

    def test_a_new_tenant_is_given_time_before_its_first_backup_is_missed(self):
        self.add_tenant('cafe1')
        self.assertEqual([code for code, _ in self.codes(self.report())], ['no_worker'])
        self.hours(37)
        self.assertIn(('backup_missing', 'cafe1'), self.codes(self.report()))

    def test_the_thresholds_can_be_changed(self):
        self.make_healthy()
        self.spend('cafe1', 1_700_000)
        self.assertEqual(self.report(MonitorThresholds(budget_warn_ratio=0.9)).alerts, ())

    def test_a_tenant_that_has_been_provisioning_too_long_is_stuck(self):
        self.add_raw_tenant('cafe2', 'provisioning')
        self.w.clock.advance(minutes=45)
        self.assertEqual(self.codes(self.report(gateway_url=None)), [('provisioning_stuck', 'cafe2')])


class PrometheusTextTest(HealthCase):
    def lines(self, report):
        return prometheus_text(report).splitlines()

    def test_the_counts_the_alerts_and_the_per_tenant_numbers_are_printed_as_gauges(self):
        self.make_healthy('cafe1', 'cafe2', suspended=('cafe2',))
        self.spend('cafe1', 500_000)
        lines = self.lines(self.report())
        for expected in ('smb_os_tenants{status="active"} 1', 'smb_os_tenants{status="suspended"} 1',
                         'smb_os_alerts{severity="critical"} 0', 'smb_os_alerts{severity="warning"} 0', 'smb_os_alerts{severity="info"} 0',
                         'smb_os_tenant_database_up{tenant="cafe1"} 1', 'smb_os_model_budget_used_micro_usd{tenant="cafe1"} 500000',
                         'smb_os_model_budget_used_ratio{tenant="cafe1"} 0.25', 'smb_os_worker_lease_lag_seconds{tenant="cafe1"} 0',
                         'smb_os_backup_age_seconds{tenant="cafe1"} 0', 'smb_os_restore_check_ok{tenant="cafe1"} 1'):
            self.assertIn(expected, lines)

    def test_a_number_that_does_not_exist_is_left_out_instead_of_printed_as_zero(self):
        self.add_tenant('cafe1')
        lines = self.lines(self.report(gateway_url=None))
        self.assertFalse([line for line in lines if line.startswith(('smb_os_backup_age_seconds', 'smb_os_restore_check_ok'))])

    def test_every_metric_has_a_help_and_a_type_line(self):
        self.make_healthy()
        text = prometheus_text(self.report())
        for name in ('smb_os_tenants', 'smb_os_alerts', 'smb_os_tenant_database_up', 'smb_os_model_budget_used_micro_usd'):
            self.assertIn(f'# HELP {name} ', text)
            self.assertIn(f'# TYPE {name} gauge', text)
        self.assertTrue(text.endswith('\n'))
