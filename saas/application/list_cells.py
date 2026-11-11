"""Use case: the cells of the deployment and the customers each one holds.

It reads the registry of the whole deployment, not the registry of one cell, because its job is to show every cell. A customer
whose cell the catalog does not list is shown as well, in a cell of its own marked as not listed, so no customer is forgotten
when a cell is taken out of the catalog."""

from saas.application.dtos import CellView
from saas.application.ports import CellCatalogPort, TenantRegistryPort


class ListCells:
    def __init__(self, catalog: CellCatalogPort, registry: TenantRegistryPort):
        self._catalog, self._registry = catalog, registry

    def execute(self) -> tuple[CellView, ...]:
        cells = self._catalog.load().cells
        members: dict[str, list[str]] = {}
        for tenant in self._registry.list_all():
            members.setdefault(tenant.cell, []).append(tenant.tenant_id)
        views = [CellView(cell.name, cell.title, cell.code_version, cell.odoo_url_template, cell.custom_modules_allowed,
                          listed=True, tenants=tuple(sorted(members.pop(cell.name, ())))) for cell in cells]
        views.extend(CellView(name, title='', code_version='', odoo_url_template='', custom_modules_allowed=False, listed=False,
                              tenants=tuple(sorted(tenants))) for name, tenants in sorted(members.items()))
        return tuple(views)
