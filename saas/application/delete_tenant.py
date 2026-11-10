"""Use case: delete a tenant's database and secrets.

Every guard runs before the first destructive step. After the status has moved to deleting, a failed call can be
repeated and finishes the job; backups are never touched here."""

import logging

from saas.application.dtos import DeleteTenantRequest, TenantView
from saas.application.errors import BackupRequiredError, ConfirmationMismatchError, DeletionNotAllowedError
from saas.application.ports import (ClockPort, GatewayAccountPort, RuntimeStorePort, SecretStorePort, TenantDatabasePort,
                                    TenantRegistryPort)
from saas.application.tenant_support import load_tenant, to_view
from saas.domain.tenant import TenantStatus

_logger = logging.getLogger(__name__)


class DeleteTenant:
    def __init__(self, registry: TenantRegistryPort, databases: TenantDatabasePort, secrets: SecretStorePort,
                 runtime: RuntimeStorePort, gateway: GatewayAccountPort, clock: ClockPort):
        self._registry, self._databases, self._secrets = registry, databases, secrets
        self._runtime, self._gateway, self._clock = runtime, gateway, clock

    def execute(self, request: DeleteTenantRequest) -> TenantView:
        tenant = load_tenant(self._registry, request.tenant_id)
        if tenant.status is TenantStatus.DELETED:
            return to_view(tenant)
        if tenant.status not in (TenantStatus.SUSPENDED, TenantStatus.DELETING):
            raise DeletionNotAllowedError(f'tenant {tenant.tenant_id} is {tenant.status.value}; suspend it first')
        if request.confirm != tenant.tenant_id:
            raise ConfirmationMismatchError('the confirmation must be the tenant id')
        if tenant.status is TenantStatus.SUSPENDED:
            if not tenant.allows_deletion_with(self._registry.latest_backup(tenant.tenant_id)):
                raise BackupRequiredError(f'tenant {tenant.tenant_id} needs a backup taken after its suspension')
            tenant = tenant.begin_delete()
            self._registry.save(tenant)
        _logger.warning('deleting database %s of tenant %s', tenant.database_name, tenant.tenant_id)
        self._databases.drop(tenant.database_name)
        self._runtime.drop(tenant.tenant_id)
        self._gateway.close(tenant.tenant_id)  # the usage records stay: they say what the tenant spent
        self._secrets.delete_all(tenant.tenant_id)
        deleted = tenant.mark_deleted(self._clock.now())  # the retention rule counts the grace period of the backups from here
        self._registry.save(deleted)
        return to_view(deleted)
