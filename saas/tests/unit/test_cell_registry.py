"""The registry as one cell sees it: its own customers, and a clear refusal for the customers of another cell."""

import unittest

from saas.application.errors import TenantInOtherCellError
from saas.domain.errors import CellMismatchError
from saas.domain.tenant import Tenant
from saas.infrastructure.cell_registry import CellRegistry
from saas.tests.fakes import T0, InMemoryRegistry


def tenant(tenant_id, cell):
    return Tenant.request(tenant_id, 'starter', T0, cell=cell)


class CellRegistryTest(unittest.TestCase):
    def setUp(self):
        self.all = InMemoryRegistry()
        self.all.register('k1', 'a' * 64, tenant('cafe1', 'shared'))
        self.all.register('k2', 'b' * 64, tenant('cafe2', 'cafe2cell'))
        self.shared, self.dedicated = CellRegistry(self.all, 'shared'), CellRegistry(self.all, 'cafe2cell')

    def test_a_cell_lists_and_finds_its_own_customers_only(self):
        self.assertEqual([item.tenant_id for item in self.shared.list_all()], ['cafe1'])
        self.assertEqual([item.tenant_id for item in self.dedicated.list_all()], ['cafe2'])
        self.assertEqual(self.shared.get('cafe1').tenant_id, 'cafe1')
        self.assertIsNone(self.shared.get('nobody'))

    def test_a_customer_of_another_cell_is_refused_with_the_cell_it_is_in(self):
        with self.assertRaises(TenantInOtherCellError) as caught:
            self.shared.get('cafe2')
        self.assertIn('cafe2cell', str(caught.exception))
        self.assertIn('--cell', str(caught.exception))

    def test_a_customer_of_another_cell_cannot_be_made_or_saved_through_a_cell(self):
        with self.assertRaises(CellMismatchError):
            self.shared.register('k3', 'c' * 64, tenant('cafe3', 'cafe2cell'))
        with self.assertRaises(CellMismatchError):
            self.shared.save(self.all.get('cafe2'))
        self.assertIsNone(self.all.get('cafe3'))

    def test_a_request_key_that_was_used_for_another_cell_does_not_hand_out_its_customer(self):
        with self.assertRaises(TenantInOtherCellError):
            self.shared.register('k2', 'b' * 64, tenant('cafe2', 'shared'))

    def test_a_customer_of_the_cell_is_made_and_saved_and_everything_else_goes_through(self):
        created, was_new = self.dedicated.register('k4', 'd' * 64, tenant('cafe4', 'cafe2cell'))
        self.assertTrue(was_new)
        self.dedicated.save(created.activate(('control_worker',), T0))
        self.assertEqual(self.all.get('cafe4').status.value, 'active')
        self.assertEqual(self.dedicated.list_backups('cafe4'), ())              # a method the cell does not change

    def test_the_refusal_says_which_cell_the_customer_is_in_and_which_cell_ran_the_command(self):
        with self.assertRaises(TenantInOtherCellError) as caught:
            self.shared.get('cafe2')
        error = caught.exception
        self.assertEqual((error.tenant_id, error.cell, error.this_cell), ('cafe2', 'cafe2cell', 'shared'))
        self.assertIn('--cell cafe2cell', str(error))


if __name__ == '__main__':
    unittest.main()
