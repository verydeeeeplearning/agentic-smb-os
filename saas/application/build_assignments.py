from saas.application.dtos import BuildAssignment
from saas.application.ports import GatewayAccountPort, TenantRegistryPort
from saas.domain.tenant import TenantStatus


class ListBuildAssignments:
    def __init__(self, registry: TenantRegistryPort, accounts: GatewayAccountPort):
        self._registry, self._accounts = registry, accounts

    def execute(self) -> tuple[BuildAssignment, ...]:
        assignments = []
        for tenant in self._registry.list_all():
            if tenant.status is not TenantStatus.ACTIVE or 'build_worker' not in tenant.service_roles:
                continue
            account = self._accounts.find_by_tenant(tenant.tenant_id)
            if account and account.active and account.build_enabled:
                assignments.append(BuildAssignment(tenant.tenant_id))
        return tuple(sorted(assignments, key=lambda row: row.tenant_id))
