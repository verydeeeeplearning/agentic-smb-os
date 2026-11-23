"""The usage export: one row per tenant for a month, equal to what the ledger recorded."""

import csv
import io

from saas.application.dtos import DeleteTenantRequest, ExportUsageRequest, TenantRequest
from saas.application.usage_export import usage_csv
from saas.domain.errors import InvalidUsagePeriodError
from saas.domain.model_usage import CallStatus
from saas.tests.ops_case import OpsCase
from saas.tests.wiring import backup_snapshot, delete_tenant, export_usage, suspend_tenant


class UsageExportTest(OpsCase):
    def export(self, period=None):
        return export_usage(self.w).execute(ExportUsageRequest(period))

    def rows(self, export):
        return {row.tenant_id: row for row in export.rows}

    def test_a_tenant_without_calls_is_listed_with_zeros_and_its_budget(self):
        self.add_tenant('cafe1')
        row = self.rows(self.export())['cafe1']
        self.assertEqual((row.status, row.calls, row.settled_micro_usd, row.held_micro_usd, row.rejected_calls, row.monthly_limit_micro_usd),
                         ('active', 0, 0, 0, 0, 2_000_000))

    def test_the_numbers_are_the_ones_the_ledger_recorded(self):
        self.add_tenant('cafe1')
        self.add_tenant('cafe2')
        self.spend('cafe1', 1000)
        self.spend('cafe1', 2500)
        self.spend('cafe1', 700, status=CallStatus.UNKNOWN)
        self.spend('cafe2', 40)
        rows = self.rows(self.export())
        self.assertEqual((rows['cafe1'].calls, rows['cafe1'].settled_micro_usd, rows['cafe1'].held_micro_usd), (3, 3500, 700))
        self.assertEqual((rows['cafe2'].calls, rows['cafe2'].settled_micro_usd, rows['cafe2'].held_micro_usd), (1, 40, 0))

    def test_the_totals_equal_the_sum_of_the_rows_and_of_the_ledger(self):
        self.add_tenant('cafe1')
        self.add_tenant('cafe2')
        for tenant_id, cost in (('cafe1', 10), ('cafe1', 20), ('cafe2', 30)):
            self.spend(tenant_id, cost)
        export = self.export()
        self.assertEqual(export.totals.settled_micro_usd, sum(row.settled_micro_usd for row in export.rows))
        self.assertEqual((export.totals.settled_micro_usd, export.totals.calls), (60, 3))
        ledger = self.w.ledger.usage_by_tenant(export.period)
        self.assertEqual(export.totals.calls, sum(usage.calls for usage in ledger.values()))

    def test_a_deleted_tenant_and_a_tenant_the_registry_does_not_know_keep_their_rows(self):
        self.add_tenant('cafe1', suspended=True)
        self.hours(1)
        backup_snapshot(self.w).execute(TenantRequest('cafe1'))
        self.spend('cafe1', 500)
        delete_tenant(self.w).execute(DeleteTenantRequest('cafe1', 'cafe1'))
        self.spend('ghost', 77)
        rows = self.rows(self.export())
        self.assertEqual((rows['cafe1'].status, rows['cafe1'].settled_micro_usd, rows['cafe1'].monthly_limit_micro_usd), ('deleted', 500, None))
        self.assertEqual((rows['ghost'].status, rows['ghost'].settled_micro_usd), ('unknown', 77))

    def test_a_month_is_exported_on_its_own(self):
        self.add_tenant('cafe1')
        self.spend('cafe1', 100)
        self.days(40)
        self.spend('cafe1', 5)
        this_month, earlier = self.export(), self.export('2026-11')
        self.assertEqual((this_month.period, self.rows(this_month)['cafe1'].settled_micro_usd), ('2026-12', 5))
        self.assertEqual((earlier.period, self.rows(earlier)['cafe1'].settled_micro_usd), ('2026-11', 100))

    def test_a_bad_period_is_refused(self):
        with self.assertRaises(InvalidUsagePeriodError):
            self.export('last month')

    def test_the_rows_are_ordered_by_tenant_id(self):
        for tenant_id in ('cafec', 'cafea', 'cafeb'):
            self.add_tenant(tenant_id)
        self.assertEqual([row.tenant_id for row in self.export().rows], ['cafea', 'cafeb', 'cafec'])

    def test_the_csv_has_a_header_and_one_line_per_row(self):
        self.add_tenant('cafe1')
        self.spend('cafe1', 1234)
        suspend_tenant(self.w).execute(TenantRequest('cafe1'))
        lines = list(csv.reader(io.StringIO(usage_csv(self.export()))))
        self.assertEqual(lines[0], ['tenant_id', 'status', 'period', 'calls', 'settled_micro_usd', 'held_micro_usd', 'rejected_calls',
                                    'monthly_limit_micro_usd', 'build_allowance_micro_usd', 'build_cap_micro_usd',
                                    'build_settled_micro_usd', 'build_held_micro_usd', 'build_rejected_calls', 'build_calls', 'build_overage_micro_usd'])
        self.assertEqual(lines[1], ['cafe1', 'suspended', '2026-11', '1', '1234', '0', '0', '2000000',
                                    '1000000', '2000000', '0', '0', '0', '0', '0'])
        self.assertEqual(len(lines), 2)

    def test_a_closed_account_has_an_empty_limit_in_the_csv(self):
        self.spend('ghost', 1)
        lines = list(csv.reader(io.StringIO(usage_csv(self.export()))))
        self.assertEqual(lines[1][lines[0].index('monthly_limit_micro_usd')], '')
