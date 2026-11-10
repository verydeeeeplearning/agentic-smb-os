"""Use case: copy the data of a tenant and keep a record of the copy.

A cluster snapshot has to disconnect everyone from the source database, so it is only taken while the tenant is suspended.
A pg_dump reads a consistent view of the database without disconnecting anyone, so the control plane also takes it from an
active tenant. Deletion later asks for a record that is newer than the suspension."""

import logging
from collections.abc import Collection

from saas.application.dtos import BackupView, TenantRequest
from saas.application.ports import BackupPort, ClockPort, TenantRegistryPort
from saas.application.tenant_support import backup_view, load_tenant
from saas.domain.errors import InvalidTenantStateError
from saas.domain.tenant import TenantStatus

_logger = logging.getLogger(__name__)


class BackupTenant:
    def __init__(self, registry: TenantRegistryPort, backups: BackupPort, clock: ClockPort, *,
                 allowed_statuses: Collection[TenantStatus] = (TenantStatus.SUSPENDED,)):
        self._registry, self._backups, self._clock = registry, backups, clock
        self._allowed = tuple(allowed_statuses)

    def execute(self, request: TenantRequest) -> BackupView:
        tenant = load_tenant(self._registry, request.tenant_id)
        if tenant.status not in self._allowed:
            wanted = ' or '.join(status.value for status in self._allowed)
            raise InvalidTenantStateError(f'tenant {tenant.tenant_id} is {tenant.status.value}; a backup needs {wanted}')
        record = self._backups.create(tenant.tenant_id, tenant.database_name, self._clock.now())
        self._registry.add_backup(tenant.tenant_id, record)
        _logger.info('backup of tenant %s: %s %s', tenant.tenant_id, record.kind, record.location)
        return backup_view(record)
