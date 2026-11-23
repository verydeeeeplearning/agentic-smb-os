from saas.application.dtos import SetBuildLimitsRequest, TenantRequest
from saas.application.ports import GatewayAccountPort, SecretGeneratorPort, SecretStorePort, TenantAdminPort, TenantRegistryPort
from saas.application.tenant_support import load_tenant, store_service_keys
from saas.domain.gateway_account import BUILD_TOKEN_NAME, BuildLimits
from saas.domain.service_role import ServiceRole
from saas.domain.tenant import TenantStatus


class IssueBuildToken:
    def __init__(self, registry: TenantRegistryPort, gateway: GatewayAccountPort,
                 secrets: SecretStorePort, generator: SecretGeneratorPort, admin: TenantAdminPort | None = None,
                 role: ServiceRole | None = None):
        self._registry, self._gateway, self._secrets, self._generator = registry, gateway, secrets, generator
        self._admin, self._role = admin, role

    def execute(self, request: TenantRequest) -> bool:
        tenant = load_tenant(self._registry, request.tenant_id)
        tenant.require(TenantStatus.ACTIVE, 'issue a build token')
        if self._admin and self._role and self._role.name not in tenant.service_roles:
            roles = (self._role,)
            keys = self._admin.issue_service_keys(tenant.database_name, roles, tenant.keys_expire_at)
            store_service_keys(self._secrets, tenant.tenant_id, roles, keys)
            self._registry.save(tenant.with_service_roles((*tenant.service_roles, self._role.name)))

        def token_of():
            token = self._secrets.get(tenant.tenant_id, BUILD_TOKEN_NAME)
            if token is None:
                token = self._generator.new_secret()
                self._secrets.put(tenant.tenant_id, BUILD_TOKEN_NAME, token)
            return token

        return self._gateway.issue_build_token(tenant.tenant_id, token_of)


class SetBuildLimits:
    def __init__(self, registry: TenantRegistryPort, gateway: GatewayAccountPort):
        self._registry, self._gateway = registry, gateway

    def execute(self, request: SetBuildLimitsRequest) -> SetBuildLimitsRequest:
        tenant = load_tenant(self._registry, request.tenant_id)
        self._gateway.set_build_limits(tenant.tenant_id, BuildLimits(request.allowance_micro_usd, request.cap_micro_usd))
        return request
