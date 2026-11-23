"""Use case: the state of the cell in one report: every tenant, and the alerts the rules of saas.domain.monitoring raise from it.

The report only reads. It is meant to be called by a scheduler or an exporter and its output compared run after run."""

from collections import Counter, defaultdict

from saas.application.dtos import AlertView, CellHealthReport, CellHealthRequest, TenantHealth
from saas.application.model_budget import build_usage_view
from saas.application.ports import (ClockPort, GatewayAccountPort, ServiceProbePort, TenantDatabasePort, TenantLeasePort,
                                    TenantRegistryPort, UsageLedgerPort)
from saas.domain.backup import PG_DUMP
from saas.domain.model_usage import Purpose, usage_period, valid_period
from saas.domain.monitoring import (Alert, MonitorThresholds, Severity, backup_alerts, budget_alerts, lease_alerts, sort_alerts,
                                    tenant_alerts)
from saas.domain.tenant import TenantStatus


class ReportCellHealth:
    def __init__(self, registry: TenantRegistryPort, databases: TenantDatabasePort, leases: TenantLeasePort, accounts: GatewayAccountPort,
                 ledger: UsageLedgerPort, probe: ServiceProbePort, clock: ClockPort, thresholds: MonitorThresholds = MonitorThresholds()):
        self._registry, self._databases, self._leases, self._accounts = registry, databases, leases, accounts
        self._ledger, self._probe, self._clock, self._thresholds = ledger, probe, clock, thresholds

    def execute(self, request: CellHealthRequest) -> CellHealthReport:
        now = self._clock.now()
        period = valid_period(request.period) if request.period is not None else usage_period(now)
        leases_of = defaultdict(list)
        for lease in self._leases.list_all():
            leases_of[lease.tenant_id].append(lease)
        alerts: list[Alert] = []
        tenants, counts = [], Counter()
        for tenant in self._registry.list_all():
            if tenant.status is TenantStatus.DELETED:
                continue
            counts[tenant.status.value] += 1
            tenant_id, leases = tenant.tenant_id, leases_of[tenant.tenant_id]
            exists = self._databases.exists(tenant.database_name)
            account = self._accounts.find_by_tenant(tenant_id)
            limit = account.monthly_limit_micro_usd if account else None
            usage = self._ledger.usage(tenant_id, period)
            build = self._ledger.usage(tenant_id, period, purpose=Purpose.BUILD)
            dumps = [record for record in self._registry.list_backups(tenant_id) if record.kind == PG_DUMP]
            dump, check = (dumps[-1] if dumps else None), self._registry.latest_restore_check(tenant_id)
            alerts += tenant_alerts(tenant, now=now, database_exists=exists, thresholds=self._thresholds)
            alerts += lease_alerts(tenant, leases, now=now, thresholds=self._thresholds)
            alerts += budget_alerts(tenant_id, limit, usage, thresholds=self._thresholds)
            alerts += backup_alerts(tenant, latest_dump=dump, latest_check=check, now=now, thresholds=self._thresholds)
            expired = [lease for lease in leases if not lease.is_active(now)]
            tenants.append(TenantHealth(
                tenant_id=tenant_id, status=tenant.status.value, database_exists=exists, lease_count=len(leases),
                expired_lease_count=len(expired), max_lease_lag_seconds=max((now - lease.expires_at).total_seconds() for lease in expired) if expired else 0.0,
                budget_used_micro_usd=usage.used_or_held_micro_usd, budget_limit_micro_usd=limit,
                last_dump_age_seconds=(now - dump.taken_at).total_seconds() if dump else None,
                last_restore_check_ok=check.ok if check else None,
                last_restore_check_age_seconds=(now - check.checked_at).total_seconds() if check else None,
                build_usage=build_usage_view(build, account)))
        if request.gateway_url is not None and not self._probe.is_reachable(request.gateway_url):
            alerts.append(Alert(Severity.CRITICAL, 'gateway_unreachable', 'gateway', f'nothing answers at {request.gateway_url}'))
        return CellHealthReport(generated_at=now, period=period, status_counts=dict(counts), tenants=tuple(tenants),
                                alerts=tuple(AlertView(alert.severity.value, alert.code, alert.subject, alert.message)
                                             for alert in sort_alerts(alerts)))


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(round(value, 6))


def _label(value: str) -> str:
    return value.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n')


def prometheus_text(report: CellHealthReport) -> str:
    """The report as Prometheus text exposition (gauges), for a scraper that reads a file or a command output.
    A number that does not exist for a tenant (no dump yet, no budget) is left out instead of being printed as 0."""
    lines: list[str] = []

    def metric(name: str, help_text: str, samples: list[tuple[str, float]]) -> None:
        lines.extend([f'# HELP {name} {help_text}', f'# TYPE {name} gauge'])
        lines.extend(f'{name}{{{labels}}} {_number(value)}' for labels, value in samples)

    def per_tenant(name: str, help_text: str, pick) -> None:
        samples = [(f'tenant="{_label(tenant.tenant_id)}"', pick(tenant)) for tenant in report.tenants]
        metric(name, help_text, [(labels, value) for labels, value in samples if value is not None])

    alerts = Counter(alert.severity for alert in report.alerts)
    metric('smb_os_tenants', 'Tenants that are not deleted, by status.',
           [(f'status="{_label(status)}"', count) for status, count in sorted(report.status_counts.items())])
    metric('smb_os_alerts', 'Open alerts by severity.', [(f'severity="{severity}"', alerts[severity]) for severity in ('critical', 'warning', 'info')])
    per_tenant('smb_os_tenant_database_up', 'Whether the database of the tenant exists (1) or not (0).', lambda tenant: int(tenant.database_exists))
    per_tenant('smb_os_worker_lease_lag_seconds', 'How long the most overdue worker lease of the tenant has been expired.',
               lambda tenant: tenant.max_lease_lag_seconds)
    per_tenant('smb_os_model_budget_used_micro_usd', 'Model money settled or held this month, in micro USD.',
               lambda tenant: tenant.budget_used_micro_usd)
    per_tenant('smb_os_model_budget_used_ratio', 'Share of the monthly model budget that is settled or held.',
               lambda tenant: tenant.budget_used_micro_usd / tenant.budget_limit_micro_usd if tenant.budget_limit_micro_usd else None)
    per_tenant('smb_os_build_model_budget_used_micro_usd', 'Build model money settled or held this month, in micro USD.',
               lambda tenant: tenant.build_usage.settled_micro_usd + tenant.build_usage.held_micro_usd if tenant.build_usage else None)
    per_tenant('smb_os_backup_age_seconds', 'Age of the newest pg_dump backup of the tenant.', lambda tenant: tenant.last_dump_age_seconds)
    per_tenant('smb_os_restore_check_ok', 'Whether the newest restore test of the tenant passed (1) or failed (0).',
               lambda tenant: None if tenant.last_restore_check_ok is None else int(tenant.last_restore_check_ok))
    return '\n'.join(lines) + '\n'
