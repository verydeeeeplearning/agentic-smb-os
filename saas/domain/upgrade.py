"""Which tenants an upgrade touches, in which order, and how it ends for each. No ports, no I/O."""

from collections.abc import Collection, Sequence
from enum import Enum

from saas.domain.tenant import Tenant, TenantStatus


class UpgradeOutcome(str, Enum):
    UPGRADED = 'upgraded'
    UPGRADED_NOT_RESUMED = 'upgraded_not_resumed'  # the update worked, the tenant could not be put back in service
    ROLLED_BACK = 'rolled_back'  # the update failed or lost data; the database was restored from the dump taken before it
    ROLLBACK_FAILED = 'rollback_failed'  # as above, and the restore failed too: the tenant needs an operator
    BACKUP_FAILED = 'backup_failed'  # the dump could not be taken, so nothing was changed
    FAILED = 'failed'  # a step failed that has no rollback of its own (a template, a suspension)
    NOT_STARTED = 'not_started'  # the rollout stopped before this tenant
    SKIPPED = 'skipped'  # not in service, or not part of this upgrade
    REHEARSAL_PASSED = 'rehearsal_passed'
    REHEARSAL_FAILED = 'rehearsal_failed'


FAILURES = frozenset({UpgradeOutcome.ROLLED_BACK, UpgradeOutcome.ROLLBACK_FAILED, UpgradeOutcome.BACKUP_FAILED,
                      UpgradeOutcome.UPGRADED_NOT_RESUMED, UpgradeOutcome.REHEARSAL_FAILED, UpgradeOutcome.FAILED})

IN_SERVICE = (TenantStatus.ACTIVE, TenantStatus.SUSPENDED)


def select_for_rollout(tenants: Sequence[Tenant], only: Collection[str] = ()) -> tuple[tuple[Tenant, ...], tuple[tuple[Tenant, str], ...]]:
    """The tenants an upgrade changes, ordered by id so the first one is always the same canary, and the tenants it leaves
    alone with the reason (their status). `only` narrows the choice to some ids; an empty `only` means every tenant."""
    wanted = set(only)
    selected: list[Tenant] = []
    skipped: list[tuple[Tenant, str]] = []
    for tenant in sorted(tenants, key=lambda item: item.tenant_id):
        if wanted and tenant.tenant_id not in wanted:
            continue
        if tenant.status in IN_SERVICE:
            selected.append(tenant)
        else:
            skipped.append((tenant, tenant.status.value))
    return tuple(selected), tuple(skipped)


def must_stop(failures: int, max_failures: int) -> bool:
    """A rollout does not start another tenant once this many have failed."""
    return failures >= max_failures


def modules_to_update(declared, installed) -> tuple[str, ...]:
    """Keep declaration order and choose only modules installed in this database."""
    return tuple(dict.fromkeys(module for module in declared if module in installed))
