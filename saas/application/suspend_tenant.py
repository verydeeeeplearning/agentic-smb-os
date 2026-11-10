"""Use cases: take a tenant out of service and bring it back.

Suspending disables the service accounts, because an inactive user cannot authenticate with its API key.
It does not touch the people who sign in to the web client; blocking them is a routing decision of the cell (3단계).

Model spending stops first when suspending and starts last when resuming, so no step leaves a tenant that is out of
service able to spend. Repeating a call that failed halfway finishes it."""

import logging
from collections.abc import Sequence

from saas.application.dtos import TenantRequest, TenantView
from saas.application.ports import ClockPort, GatewayAccountPort, TenantAdminPort, TenantRegistryPort
from saas.application.tenant_support import load_tenant, roles_of, to_view
from saas.domain.service_role import ServiceRole
from saas.domain.tenant import TenantStatus

_logger = logging.getLogger(__name__)


class SuspendTenant:
    def __init__(self, registry: TenantRegistryPort, admin: TenantAdminPort, clock: ClockPort, roles: Sequence[ServiceRole],
                 gateway: GatewayAccountPort):
        self._registry, self._admin, self._clock, self._roles, self._gateway = registry, admin, clock, tuple(roles), gateway

    def execute(self, request: TenantRequest) -> TenantView:
        tenant = load_tenant(self._registry, request.tenant_id)
        if tenant.status is TenantStatus.SUSPENDED:
            return to_view(tenant)
        tenant.require(TenantStatus.ACTIVE, 'suspension')
        self._gateway.set_active(tenant.tenant_id, False)
        self._admin.set_service_accounts_active(tenant.database_name, roles_of(tenant, self._roles), False)
        suspended = tenant.suspend(self._clock.now())
        self._registry.save(suspended)
        _logger.info('tenant %s suspended', tenant.tenant_id)
        return to_view(suspended)


class ResumeTenant:
    def __init__(self, registry: TenantRegistryPort, admin: TenantAdminPort, roles: Sequence[ServiceRole], gateway: GatewayAccountPort):
        self._registry, self._admin, self._roles, self._gateway = registry, admin, tuple(roles), gateway

    def execute(self, request: TenantRequest) -> TenantView:
        tenant = load_tenant(self._registry, request.tenant_id)
        if tenant.status is TenantStatus.ACTIVE:
            return to_view(tenant)
        tenant.require(TenantStatus.SUSPENDED, 'resuming')
        self._admin.set_service_accounts_active(tenant.database_name, roles_of(tenant, self._roles), True)
        self._gateway.set_active(tenant.tenant_id, True)
        resumed = tenant.resume()
        self._registry.save(resumed)
        _logger.info('tenant %s resumed', tenant.tenant_id)
        return to_view(resumed)
