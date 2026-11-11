"""A tenant and the one table that says how its status may change.

Every method returns a new Tenant; a method that is not allowed in the current status raises
InvalidTenantStateError. Nothing here talks to a database, Odoo or the clock."""

import re
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum

from saas.domain.backup import BackupRecord
from saas.domain.cell import DEFAULT_CELL, check_cell_name
from saas.domain.errors import InvalidTenantIdError, InvalidTenantStateError
from saas.domain.plan import PACKAGE_PLAN

_TENANT_ID = re.compile(r'[a-z][a-z0-9]{2,23}')  # also a valid sub-domain label and database name part
DATABASE_PREFIX = 'smb_os_t_'
_MAX_FAILURE = 300


def check_tenant_id(tenant_id: object) -> None:
    if not isinstance(tenant_id, str) or not _TENANT_ID.fullmatch(tenant_id):
        raise InvalidTenantIdError(f'{tenant_id!r} must be 3 to 24 lowercase letters or digits and start with a letter')


class TenantStatus(str, Enum):
    PROVISIONING = 'provisioning'
    ACTIVE = 'active'
    SUSPENDED = 'suspended'
    FAILED = 'failed'
    DELETING = 'deleting'
    DELETED = 'deleted'


S = TenantStatus
TRANSITIONS: dict[TenantStatus, frozenset[TenantStatus]] = {
    S.PROVISIONING: frozenset({S.ACTIVE, S.FAILED}),
    S.ACTIVE: frozenset({S.SUSPENDED}),
    S.SUSPENDED: frozenset({S.ACTIVE, S.DELETING}),
    S.FAILED: frozenset({S.PROVISIONING}),
    S.DELETING: frozenset({S.DELETED}),  # begin_delete on DELETING is a repeat, see Tenant.begin_delete
    S.DELETED: frozenset(),
}


@dataclass(frozen=True)
class Tenant:
    tenant_id: str
    plan_name: str
    status: TenantStatus
    database_name: str
    created_at: datetime
    locked_modules: frozenset[str] = frozenset()
    service_roles: tuple[str, ...] = ()
    keys_expire_at: datetime | None = None
    suspended_at: datetime | None = None
    failure: str | None = None
    deleted_at: datetime | None = None
    package_revision: int | None = None  # the package revision the database holds; None for a tenant on a plan
    cell: str = DEFAULT_CELL  # the cell the customer belongs to, for as long as it exists

    @classmethod
    def request(cls, tenant_id: str, plan_name: str, now: datetime, cell: str = DEFAULT_CELL) -> 'Tenant':
        check_tenant_id(tenant_id)
        return cls(tenant_id=tenant_id, plan_name=plan_name, status=S.PROVISIONING,
                   database_name=DATABASE_PREFIX + tenant_id, created_at=now, cell=check_cell_name(cell))

    @classmethod
    def request_package(cls, tenant_id: str, revision: int, now: datetime, cell: str = DEFAULT_CELL) -> 'Tenant':
        """A tenant whose contents come from a package instead of a plan."""
        return replace(cls.request(tenant_id, PACKAGE_PLAN, now, cell), package_revision=revision)

    def _move(self, target: TenantStatus, **changes) -> 'Tenant':
        if target not in TRANSITIONS[self.status]:
            raise InvalidTenantStateError(f'tenant {self.tenant_id} cannot go from {self.status.value} to {target.value}')
        return replace(self, status=target, **changes)

    def require(self, status: TenantStatus, action: str) -> None:
        """Fail early, before any work is done, when the tenant is not in the status an action needs."""
        if self.status is not status:
            raise InvalidTenantStateError(f'tenant {self.tenant_id} is {self.status.value}; {action} needs {status.value}')

    def require_plan(self, action: str) -> None:
        """Fail early, before any work is done, when the tenant follows a package: a plan has no say over it."""
        if self.package_revision is not None:
            raise InvalidTenantStateError(f'tenant {self.tenant_id} follows a package; {action} is for a tenant on a plan')

    def require_package(self, action: str) -> None:
        if self.package_revision is None:
            raise InvalidTenantStateError(f'tenant {self.tenant_id} is on plan {self.plan_name}; {action} is for a tenant that follows a package')

    def activate(self, service_roles: tuple[str, ...], keys_expire_at: datetime) -> 'Tenant':
        self.require(S.PROVISIONING, 'activation')  # two statuses lead to ACTIVE, so the table alone is not enough
        return self._move(S.ACTIVE, service_roles=tuple(service_roles), keys_expire_at=keys_expire_at, failure=None)

    def fail(self, reason: str) -> 'Tenant':
        return self._move(S.FAILED, failure=reason[:_MAX_FAILURE])

    def restart(self) -> 'Tenant':
        return self._move(S.PROVISIONING, failure=None)

    def suspend(self, now: datetime) -> 'Tenant':
        return self._move(S.SUSPENDED, suspended_at=now)

    def resume(self) -> 'Tenant':
        self.require(S.SUSPENDED, 'resuming')
        return self._move(S.ACTIVE, suspended_at=None)

    def begin_delete(self) -> 'Tenant':
        return self if self.status is S.DELETING else self._move(S.DELETING)

    def mark_deleted(self, now: datetime) -> 'Tenant':
        return self._move(S.DELETED, deleted_at=now)

    def with_plan(self, plan_name: str, locked_modules: frozenset[str]) -> 'Tenant':
        self.require(S.ACTIVE, 'a plan change')
        self.require_plan('a plan change')
        return replace(self, plan_name=plan_name, locked_modules=frozenset(locked_modules))

    def with_package(self, revision: int, locked_modules: frozenset[str]) -> 'Tenant':
        """The database now holds this package revision. The same revision again is a repeat; an earlier one is refused."""
        self.require(S.ACTIVE, 'a package change')
        self.require_package('a package change')
        if revision < self.package_revision:
            raise InvalidTenantStateError(f'tenant {self.tenant_id} holds package revision {self.package_revision}; {revision} is older')
        return replace(self, package_revision=revision, locked_modules=frozenset(locked_modules))

    def with_service_roles(self, service_roles: tuple[str, ...]) -> 'Tenant':
        """The roles that have an account and a stored key, after a role was added for a module that arrived."""
        self.require(S.ACTIVE, 'a change of service roles')
        return replace(self, service_roles=tuple(service_roles))

    def with_keys(self, keys_expire_at: datetime) -> 'Tenant':
        self.require(S.ACTIVE, 'a key rotation')
        return replace(self, keys_expire_at=keys_expire_at)

    def allows_deletion_with(self, backup: BackupRecord | None) -> bool:
        """Only a suspended tenant with a backup taken at or after the suspension may be deleted."""
        return (self.status is S.SUSPENDED and backup is not None and self.suspended_at is not None
                and backup.taken_at >= self.suspended_at)
