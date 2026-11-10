"""Alert rules of the monitor. Each rule is a pure function of facts the control plane already holds.

The thresholds are provisional defaults (plan document, section 4.2): the owner of the product decides them."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum

from saas.domain.backup import BackupRecord, RestoreCheck
from saas.domain.errors import InvalidMonitorThresholdError
from saas.domain.lease import MAX_TTL_SECONDS, Lease
from saas.domain.model_usage import PeriodUsage
from saas.domain.tenant import Tenant, TenantStatus


class Severity(str, Enum):
    CRITICAL = 'critical'
    WARNING = 'warning'
    INFO = 'info'


_RANK = {Severity.CRITICAL: 0, Severity.WARNING: 1, Severity.INFO: 2}


@dataclass(frozen=True)
class Alert:
    severity: Severity
    code: str
    subject: str  # the tenant id, or tenant/workload, or the name of the cell service the alert is about
    message: str


@dataclass(frozen=True)
class MonitorThresholds:
    provisioning_minutes: int = 30  # a tenant that is still being provisioned after this long is stuck
    lease_grace_seconds: int = 60  # a worker lease expired for longer than this means the executor stopped
    budget_warn_ratio: float = 0.8  # share of the monthly model budget at which the first alert is raised
    backup_max_age_hours: int = 36  # a tenant in service needs a dump at least this recent
    restore_check_max_age_days: int = 7  # and a restore test at least this recent

    def __post_init__(self):
        whole = lambda value, minimum: type(value) is int and value >= minimum  # noqa: E731
        ratio_ok = isinstance(self.budget_warn_ratio, (int, float)) and not isinstance(self.budget_warn_ratio, bool) \
            and 0 < self.budget_warn_ratio <= 1
        if not (whole(self.provisioning_minutes, 1) and whole(self.lease_grace_seconds, 0) and ratio_ok
                and whole(self.backup_max_age_hours, 1) and whole(self.restore_check_max_age_days, 1)):
            raise InvalidMonitorThresholdError('thresholds must be positive whole numbers (the grace period may be 0) and the budget ratio in (0, 1]')


def sort_alerts(alerts: Sequence[Alert]) -> list[Alert]:
    """Most severe first, then by code and subject, so the same facts always print the same report."""
    return sorted(alerts, key=lambda alert: (_RANK[alert.severity], alert.code, alert.subject))


def tenant_alerts(tenant: Tenant, *, now: datetime, database_exists: bool, thresholds: MonitorThresholds) -> list[Alert]:
    status, tenant_id = tenant.status, tenant.tenant_id
    if status is TenantStatus.FAILED:
        return [Alert(Severity.CRITICAL, 'tenant_failed', tenant_id, f'provisioning failed: {tenant.failure}')]
    if status is TenantStatus.PROVISIONING and now - tenant.created_at > timedelta(minutes=thresholds.provisioning_minutes):
        minutes = int((now - tenant.created_at).total_seconds() // 60)
        return [Alert(Severity.WARNING, 'provisioning_stuck', tenant_id, f'still provisioning after {minutes} minutes')]
    if status is TenantStatus.DELETING:
        return [Alert(Severity.WARNING, 'deletion_unfinished', tenant_id, 'a deletion started and did not finish; repeat the delete command')]
    if status in (TenantStatus.ACTIVE, TenantStatus.SUSPENDED) and not database_exists:
        return [Alert(Severity.CRITICAL, 'tenant_database_missing', tenant_id, f'database {tenant.database_name} does not exist')]
    return []


def lease_alerts(tenant: Tenant, leases: Sequence[Lease], *, now: datetime, thresholds: MonitorThresholds) -> list[Alert]:
    """Executor lag: a worker that stopped renewing its lease. A tenant out of service needs no worker."""
    if tenant.status is TenantStatus.SUSPENDED:
        stale_after = timedelta(seconds=MAX_TTL_SECONDS)
        if tenant.suspended_at is None or now - tenant.suspended_at <= stale_after:
            return []  # a lease is renewed at most every ttl, so a fresh suspension is noticed within that time
        return [Alert(Severity.CRITICAL, 'worker_serving_suspended_tenant', f'{tenant.tenant_id}/{lease.workload}',
                      f'{lease.holder} still holds the lease although the tenant was suspended at {tenant.suspended_at:%Y-%m-%d %H:%M} UTC')
                for lease in leases if lease.is_active(now)]
    if tenant.status is not TenantStatus.ACTIVE:
        return []
    if not leases:
        return [Alert(Severity.INFO, 'no_worker', tenant.tenant_id, 'no worker has ever held a lease for this tenant')]
    alerts = []
    for lease in leases:
        lag = (now - lease.expires_at).total_seconds()
        if lag > thresholds.lease_grace_seconds:
            alerts.append(Alert(Severity.WARNING, 'worker_lease_expired', f'{tenant.tenant_id}/{lease.workload}',
                                f'the lease of {lease.holder} expired {int(lag)} seconds ago and nobody took over'))
    return alerts


def budget_alerts(tenant_id: str, limit: int | None, usage: PeriodUsage, *, thresholds: MonitorThresholds) -> list[Alert]:
    if limit is None:
        return []  # the gateway account is closed: there is no budget to run out of
    used = usage.used_or_held_micro_usd
    if limit == 0:
        if usage.rejected_calls:
            return [Alert(Severity.CRITICAL, 'model_budget_exhausted', tenant_id, f'{usage.rejected_calls} calls were refused by a budget of 0')]
        return []
    if used >= limit:
        return [Alert(Severity.CRITICAL, 'model_budget_exhausted', tenant_id, f'{used} of {limit} micro USD used or held this month')]
    if used >= limit * thresholds.budget_warn_ratio:
        return [Alert(Severity.WARNING, 'model_budget_near_limit', tenant_id, f'{used} of {limit} micro USD used or held this month')]
    if usage.rejected_calls:
        return [Alert(Severity.WARNING, 'model_calls_rejected', tenant_id, f'{usage.rejected_calls} calls were refused this month')]
    return []


def backup_alerts(tenant: Tenant, *, latest_dump: BackupRecord | None, latest_check: RestoreCheck | None, now: datetime,
                  thresholds: MonitorThresholds) -> list[Alert]:
    if tenant.status not in (TenantStatus.ACTIVE, TenantStatus.SUSPENDED):
        return []
    tenant_id = tenant.tenant_id
    max_age = timedelta(hours=thresholds.backup_max_age_hours)
    if latest_dump is None:
        if now - tenant.created_at > max_age:
            return [Alert(Severity.WARNING, 'backup_missing', tenant_id, 'no pg_dump backup exists')]
        return []
    alerts = []
    if now - latest_dump.taken_at > max_age:
        hours = int((now - latest_dump.taken_at).total_seconds() // 3600)
        alerts.append(Alert(Severity.WARNING, 'backup_stale', tenant_id, f'the latest pg_dump backup is {hours} hours old'))
    if latest_check is not None and not latest_check.ok:
        alerts.append(Alert(Severity.CRITICAL, 'restore_check_failed', tenant_id,
                            f'the last restore test failed: {"; ".join(latest_check.differences) or "no detail"}'))
    elif latest_check is None or now - latest_check.checked_at > timedelta(days=thresholds.restore_check_max_age_days):
        alerts.append(Alert(Severity.WARNING, 'restore_check_stale', tenant_id,
                            f'no restore test passed in the last {thresholds.restore_check_max_age_days} days'))
    return alerts
