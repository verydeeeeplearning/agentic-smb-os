"""Use cases: an operator registers the provider credentials of one store of a customer.

The credentials become one secret of the control plane. The customer database gets a connection that holds the name of
that secret and nothing of its content. A worker receives the credentials with its assignment (tenant_lease.py).

The customer database is asked first. It is the one that can refuse (an unknown store, a provider it may not use), and
a refusal must leave no credentials behind. When the database accepted and the secret store then fails, the connection
names credentials that are not stored: no worker can collect for it, and registering again completes it."""

import logging

from saas.application.dtos import ConnectorRegistration, RegisterConnectorRequest, TenantRequest
from saas.application.errors import UnknownProviderError
from saas.application.ports import ConnectorAdminPort, ProviderCatalogPort, SecretStorePort, TenantRegistryPort
from saas.application.tenant_support import load_tenant
from saas.domain.connector import CREDENTIAL_PREFIX, check_connection, credential_name, credential_ref
from saas.domain.tenant import TenantStatus

_logger = logging.getLogger(__name__)


class RegisterConnector:
    def __init__(self, registry: TenantRegistryPort, providers: ProviderCatalogPort, secrets: SecretStorePort, admin: ConnectorAdminPort):
        self._registry, self._providers, self._secrets, self._admin = registry, providers, secrets, admin

    def execute(self, request: RegisterConnectorRequest) -> ConnectorRegistration:
        tenant = load_tenant(self._registry, request.tenant_id)
        tenant.require(TenantStatus.ACTIVE, 'a provider connection')
        provider = self._providers.load().get(request.provider)
        if provider is None:
            raise UnknownProviderError(f'no installed module registers the provider {request.provider!r}')
        merchant_ref = provider.check_merchant_ref(request.merchant_ref)
        check_connection(name=request.name, mode=request.mode, fulfilment=request.fulfilment)
        packed = provider.pack(request.credentials)
        name = credential_name(provider.provider_id, merchant_ref)
        reference = credential_ref(name)

        registered = self._admin.register_connection(
            tenant.database_name, store_ref=request.store_ref, provider=provider.provider_id, merchant_ref=merchant_ref,
            name=request.name, mode=request.mode, credential_ref=reference, fulfilment=request.fulfilment, owner_login=request.owner_login)
        self._secrets.put(tenant.tenant_id, name, packed)
        _logger.info('connection %s of tenant %s: provider %s, credentials %s, %s', registered.connection_ref, tenant.tenant_id,
                     provider.provider_id, name, 'created' if registered.created else 'credentials replaced')
        return ConnectorRegistration(
            tenant_id=tenant.tenant_id, connection_ref=registered.connection_ref, provider=provider.provider_id, merchant_ref=merchant_ref,
            store_ref=request.store_ref, credential_ref=reference, mode=request.mode, fulfilment=request.fulfilment,
            created=registered.created)


class ListConnectors:
    """The names under which the connector credentials of a tenant are stored. Never a value."""

    def __init__(self, registry: TenantRegistryPort, secrets: SecretStorePort):
        self._registry, self._secrets = registry, secrets

    def execute(self, request: TenantRequest) -> tuple[str, ...]:
        tenant = load_tenant(self._registry, request.tenant_id)
        return tuple(name for name in self._secrets.names(tenant.tenant_id) if name.startswith(CREDENTIAL_PREFIX))
