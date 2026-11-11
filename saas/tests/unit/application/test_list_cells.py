"""The cells of a deployment with the customers each one holds, including customers whose cell the catalog no longer lists."""

import types
import unittest

from saas.application.list_cells import ListCells
from saas.domain.cell import CellCatalog
from saas.domain.tenant import Tenant
from saas.tests.fakes import DEDICATED_CELL, SHARED_CELL, T0, World


class ListCellsTest(unittest.TestCase):
    def setUp(self):
        self.world = World()
        self.catalog = types.SimpleNamespace(load=lambda: CellCatalog((SHARED_CELL, DEDICATED_CELL)))
        self.use_case = ListCells(self.catalog, self.world.registry)

    def add(self, tenant_id, cell):
        self.world.registry.register(f'key-{tenant_id}', 'f' * 64, Tenant.request(tenant_id, 'starter', T0, cell))

    def test_every_cell_of_the_catalog_is_listed_with_its_customers_in_order_of_their_ids(self):
        self.add('cafe2', 'shared')
        self.add('cafe1', 'shared')
        self.add('cafe3', 'cafe1cell')
        shared, dedicated = self.use_case.execute()
        self.assertEqual((shared.name, shared.tenants, shared.listed, shared.custom_modules_allowed), ('shared', ('cafe1', 'cafe2'), True, False))
        self.assertEqual((dedicated.name, dedicated.tenants, dedicated.code_version, dedicated.custom_modules_allowed),
                         ('cafe1cell', ('cafe3',), DEDICATED_CELL.code_version, True))

    def test_a_cell_without_customers_is_still_listed(self):
        shared, dedicated = self.use_case.execute()
        self.assertEqual((shared.tenants, dedicated.tenants), ((), ()))

    def test_the_address_of_the_cell_is_shown_as_the_template_that_names_the_customer(self):
        self.assertEqual(self.use_case.execute()[1].odoo_url_template, DEDICATED_CELL.odoo_url_template)

    def test_customers_of_a_cell_the_catalog_does_not_list_are_shown_so_that_nobody_is_forgotten(self):
        self.add('cafe9', 'oldcell')
        *listed, orphan = self.use_case.execute()
        self.assertEqual(len(listed), 2)
        self.assertEqual((orphan.name, orphan.tenants, orphan.listed), ('oldcell', ('cafe9',), False))

    def test_cells_the_catalog_does_not_list_come_in_the_order_of_their_names_and_never_carry_custom_modules(self):
        self.add('cafe1', 'zzcell')  # first by customer id, last by cell name
        self.add('cafe2', 'aacell')
        *_listed, first, second = self.use_case.execute()
        self.assertEqual([(view.name, view.tenants, view.listed, view.custom_modules_allowed) for view in (first, second)],
                         [('aacell', ('cafe2',), False, False), ('zzcell', ('cafe1',), False, False)])

    def test_the_customers_of_a_cell_are_in_order_of_their_ids_even_if_the_registry_lists_them_in_another_order(self):
        """Defensive: the registry port promises id order, so this only matters when a registry breaks its promise."""
        tenants = [Tenant.request(tenant_id, 'starter', T0, cell) for tenant_id, cell in
                   (('cafe3', 'shared'), ('cafe1', 'shared'), ('cafe2', 'shared'), ('cafe9', 'oldcell'), ('cafe8', 'oldcell'))]
        shared, _dedicated, orphan = ListCells(self.catalog, types.SimpleNamespace(list_all=lambda: tuple(tenants))).execute()
        self.assertEqual((shared.tenants, orphan.tenants), (('cafe1', 'cafe2', 'cafe3'), ('cafe8', 'cafe9')))


if __name__ == '__main__':
    unittest.main()
