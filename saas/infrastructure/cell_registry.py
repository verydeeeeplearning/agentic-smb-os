"""TenantRegistryPort as one cell sees it.

Every use case of a cell receives this registry instead of the whole one. A cell lists, finds and changes its own customers
only, so a command that runs in one cell (an upgrade, a suspension, a key rotation) cannot touch the customer of another
cell, and a command given a customer of another cell is refused with the name of the cell to run it in. Everything the
registry stores beyond the tenant itself (backups, packages, acceptance results) is reached through the tenant, so it goes
straight to the whole registry."""

from saas.application.errors import TenantInOtherCellError
from saas.application.ports import TenantRegistryPort
from saas.domain.errors import CellMismatchError
from saas.domain.tenant import Tenant


class CellRegistry:
    def __init__(self, registry: TenantRegistryPort, cell: str):
        self._registry, self._cell = registry, cell

    def __getattr__(self, name: str):
        return getattr(self._registry, name)

    def _own(self, tenant: Tenant | None) -> Tenant | None:
        if tenant is not None and tenant.cell != self._cell:
            raise TenantInOtherCellError(tenant.tenant_id, tenant.cell, self._cell)
        return tenant

    def register(self, request_key: str, fingerprint: str, tenant: Tenant) -> tuple[Tenant, bool]:
        self._check_new(tenant)
        known, created = self._registry.register(request_key, fingerprint, tenant)
        return self._own(known), created

    def get(self, tenant_id: str) -> Tenant | None:
        return self._own(self._registry.get(tenant_id))

    def save(self, tenant: Tenant) -> None:
        self._check_new(tenant)
        self._registry.save(tenant)

    def list_all(self) -> tuple[Tenant, ...]:
        return tuple(tenant for tenant in self._registry.list_all() if tenant.cell == self._cell)

    def _check_new(self, tenant: Tenant) -> None:
        if tenant.cell != self._cell:
            raise CellMismatchError(f'tenant {tenant.tenant_id} is in cell {tenant.cell}; this command runs in cell {self._cell}')
