"""How long backups are kept. The rule only says which records may be destroyed; it never touches anything itself.

The values of RetentionPolicy are provisional defaults. Plan document, section 4.2: the owner of the product decides them.

A record is kept when it is among the newest `keep_last` of its kind OR younger than `keep_days`. The newest record of a
kind is therefore never destroyed, and a suspended tenant keeps every record taken since it was suspended, because deleting
the tenant needs one of them. The backups of a deleted tenant are kept for a grace period after the deletion and then all
destroyed, because that is the customer data that would otherwise stay forever."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from saas.domain.backup import BackupRecord
from saas.domain.errors import InvalidRetentionPolicyError
from saas.domain.tenant import TenantStatus


def _whole(value: object, minimum: int) -> bool:
    return type(value) is int and value >= minimum


@dataclass(frozen=True)
class RetentionPolicy:
    keep_last: int = 7
    keep_days: int = 14
    deleted_tenant_days: int = 30

    def __post_init__(self):
        if not _whole(self.keep_last, 1) or not _whole(self.keep_days, 0) or not _whole(self.deleted_tenant_days, 0):
            raise InvalidRetentionPolicyError('keep_last is a whole number of at least 1; keep_days and deleted_tenant_days are whole numbers of 0 or more')


def expired_backups(records: Sequence[BackupRecord], *, policy: RetentionPolicy, now: datetime, tenant_status: TenantStatus,
                    suspended_at: datetime | None = None, deleted_at: datetime | None = None) -> tuple[BackupRecord, ...]:
    """The records that may be destroyed now, the oldest first."""
    if tenant_status is TenantStatus.DELETED:
        if deleted_at is None or now - deleted_at < timedelta(days=policy.deleted_tenant_days):
            return ()
        return tuple(sorted(records, key=lambda record: record.taken_at))
    window = timedelta(days=policy.keep_days)
    by_kind: dict[str, list[BackupRecord]] = {}
    for record in records:
        by_kind.setdefault(record.kind, []).append(record)
    expired: list[BackupRecord] = []
    for group in by_kind.values():
        for position, record in enumerate(sorted(group, key=lambda item: item.taken_at, reverse=True)):
            if position < policy.keep_last or now - record.taken_at <= window:
                continue
            if tenant_status is TenantStatus.SUSPENDED and suspended_at is not None and record.taken_at >= suspended_at:
                continue
            expired.append(record)
    return tuple(sorted(expired, key=lambda record: record.taken_at))
