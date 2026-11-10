"""Use case: the model usage of every tenant for one month, as rows that equal the ledger.

The rows come from the usage ledger, not from a second count. A tenant the registry no longer lists as in service
(deleted) or does not know at all still appears if the ledger holds calls for it, because the ledger is the record of what
was spent."""

import csv
import io

from saas.application.dtos import ExportUsageRequest, UsageExport, UsageRow
from saas.application.ports import ClockPort, GatewayAccountPort, TenantRegistryPort, UsageLedgerPort
from saas.domain.model_usage import PeriodUsage, usage_period, valid_period

COLUMNS = ('tenant_id', 'status', 'period', 'calls', 'settled_micro_usd', 'held_micro_usd', 'rejected_calls', 'monthly_limit_micro_usd')
_NO_USAGE = PeriodUsage(settled_micro_usd=0, held_micro_usd=0, rejected_calls=0, calls=0)


class ExportUsage:
    def __init__(self, registry: TenantRegistryPort, accounts: GatewayAccountPort, ledger: UsageLedgerPort, clock: ClockPort):
        self._registry, self._accounts, self._ledger, self._clock = registry, accounts, ledger, clock

    def execute(self, request: ExportUsageRequest) -> UsageExport:
        period = valid_period(request.period) if request.period is not None else usage_period(self._clock.now())
        used = self._ledger.usage_by_tenant(period)
        statuses = {tenant.tenant_id: tenant.status.value for tenant in self._registry.list_all()}
        rows = []
        for tenant_id in sorted(set(statuses) | set(used)):
            usage, account = used.get(tenant_id, _NO_USAGE), self._accounts.find_by_tenant(tenant_id)
            rows.append(UsageRow(tenant_id=tenant_id, status=statuses.get(tenant_id, 'unknown'), period=period, calls=usage.calls,
                                 settled_micro_usd=usage.settled_micro_usd, held_micro_usd=usage.held_micro_usd,
                                 rejected_calls=usage.rejected_calls,
                                 monthly_limit_micro_usd=account.monthly_limit_micro_usd if account else None))
        totals = UsageRow(tenant_id='total', status='', period=period, calls=sum(row.calls for row in rows),
                          settled_micro_usd=sum(row.settled_micro_usd for row in rows), held_micro_usd=sum(row.held_micro_usd for row in rows),
                          rejected_calls=sum(row.rejected_calls for row in rows), monthly_limit_micro_usd=None)
        return UsageExport(period=period, rows=tuple(rows), totals=totals)


def usage_csv(export: UsageExport) -> str:
    """A header line and one line per tenant. The total is not a line: it can be computed from the rows."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator='\n')
    writer.writerow(COLUMNS)
    for row in export.rows:
        writer.writerow([row.tenant_id, row.status, row.period, row.calls, row.settled_micro_usd, row.held_micro_usd, row.rejected_calls,
                         '' if row.monthly_limit_micro_usd is None else row.monthly_limit_micro_usd])
    return out.getvalue()
