"""Use case: replace the API keys of a tenant's service accounts before they expire.

The old keys are revoked first and the new ones are stored right after. If storing fails the call can simply be
repeated: it issues fresh keys again."""

import logging
from collections.abc import Sequence
from datetime import timedelta

from saas.application.dtos import TenantRequest, TenantView
from saas.application.ports import ClockPort, SecretStorePort, TenantAdminPort, TenantRegistryPort
from saas.application.tenant_support import load_tenant, roles_of, to_view
from saas.domain.service_role import ServiceRole
from saas.domain.tenant import TenantStatus

_logger = logging.getLogger(__name__)


class RotateServiceKeys:
    def __init__(self, registry: TenantRegistryPort, admin: TenantAdminPort, secrets: SecretStorePort, clock: ClockPort,
                 roles: Sequence[ServiceRole], *, key_lifetime: timedelta):
        self._registry, self._admin, self._secrets, self._clock = registry, admin, secrets, clock
        self._roles, self._key_lifetime = tuple(roles), key_lifetime

    def execute(self, request: TenantRequest) -> TenantView:
        tenant = load_tenant(self._registry, request.tenant_id)
        tenant.require(TenantStatus.ACTIVE, 'a key rotation')
        roles = roles_of(tenant, self._roles)
        expires = self._clock.now() + self._key_lifetime
        keys = self._admin.issue_service_keys(tenant.database_name, roles, expires)
        for role in roles:
            self._secrets.put(tenant.tenant_id, f'service/{role.name}', keys[role.name])
        rotated = tenant.with_keys(expires)
        self._registry.save(rotated)
        _logger.info('rotated %d service keys of tenant %s', len(roles), tenant.tenant_id)
        return to_view(rotated)
