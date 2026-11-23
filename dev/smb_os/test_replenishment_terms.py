from pathlib import Path
import sys
import unittest

ADDONS = Path(__file__).resolve().parents[2] / 'custom_addons'
sys.path[:0] = [str(ADDONS / name) for name in ('agentic_smb_replenishment', 'agentic_smb')]

from replenishment_terms import check_order, order_range, terms_hash


class ReplenishmentTermsTest(unittest.TestCase):
    def test_box_range_is_bounded_by_stock_supplier_and_budget(self):
        self.assertEqual(order_range(0, 24, 4, 50, 100, 100), (0, 0))
        self.assertEqual(order_range(30, 24, 1, 0, 300, 100), (2, 2))
        self.assertEqual(order_range(30, 24, 1, 50, 300, 100), (2, 3))
        self.assertEqual(check_order(2, order_range(30, 24, 1, 50, 250, 100)), 2)
        with self.assertRaisesRegex(ValueError, 'supplier_minimum_over_range'):
            order_range(30, 24, 3, 50, 250, 100)
        with self.assertRaisesRegex(ValueError, 'invalid_replenishment_terms'):
            order_range(30, 24.0, 1, 50, 250, 100)
        with self.assertRaisesRegex(ValueError, 'purchase_quantity_out_of_range'):
            check_order(2.0, (2, 2))
        self.assertEqual(terms_hash({'price': 100, 'factor': 24}), terms_hash({'factor': 24, 'price': 100}))
        self.assertNotEqual(terms_hash({'price': 100}), terms_hash({'price': 120}))
