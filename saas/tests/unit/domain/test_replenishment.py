"""The terms of one customer's replenishment registration. The limits are the ones the Odoo module enforces, so a value that
no database could accept is refused before any database is asked."""

import unittest
from dataclasses import replace

from saas.domain.replenishment import BUNDLE, InvalidReplenishmentError, ReplenishmentTerms, check_terms
from saas.tests.wiring import REPLENISHMENT_LIMITS


def terms(**changes):
    values = dict(limits=REPLENISHMENT_LIMITS, warehouse_code='WH', product_code='COFFEE-1KG', supplier_name='성수 원두 납품', supplier_email=None, unit_price_minor=15000,
                  reorder_point=3, target_qty=12, budget_minor=200000, interval_seconds=60, max_tasks=100, name=None)
    values.update(changes)
    return check_terms(**values)


class CheckTermsTest(unittest.TestCase):
    def test_the_supplied_limits_control_validation_and_the_default_deadline(self):
        limits = replace(REPLENISHMENT_LIMITS, max_quantity=15, deadline_hours=(5, 20, 30))
        self.assertEqual(terms(limits=limits, target_qty=15).deadline_hours, 20)
        with self.assertRaises(InvalidReplenishmentError):
            terms(limits=limits, target_qty=16)

    def test_a_registration_gets_its_values_trimmed_and_a_name_made_from_the_product(self):
        self.assertEqual(terms(warehouse_code=' WH ', product_code=' COFFEE-1KG ', supplier_name=' 성수 원두 납품 ', supplier_email='order@bean.example.com'),
                         ReplenishmentTerms('WH', 'COFFEE-1KG', '성수 원두 납품', 'order@bean.example.com', 15000, 3, 12, 200000, 60, 100,
                                            'COFFEE-1KG 재고 보충', 168))
        self.assertEqual(terms(name=' 성수점 원두 ').name, '성수점 원두')

    def test_the_bundle_a_registration_needs_is_the_replenishment_bundle(self):
        self.assertEqual(BUNDLE, 'inventory.replenishment')

    def test_a_text_is_one_to_120_characters_and_the_name_at_most_100(self):
        for field in ('warehouse_code', 'product_code', 'supplier_name'):
            for bad in ('', '   ', 'x' * 121, None, 7):
                with self.subTest(field=field, bad=bad), self.assertRaises(InvalidReplenishmentError):
                    terms(**{field: bad})
            named = {'name': 'a name'} if field == 'product_code' else {}  # a code of 120 characters leaves no room for the name made from it
            self.assertEqual(getattr(terms(**{field: 'x' * 120}, **named), field), 'x' * 120)
        with self.assertRaises(InvalidReplenishmentError):
            terms(name='x' * 101)
        self.assertEqual(terms(name='x' * 100).name, 'x' * 100)
        with self.assertRaises(InvalidReplenishmentError):
            terms(name='   ')

    def test_a_name_made_from_the_product_is_held_to_the_same_limit_as_a_name_that_is_given(self):
        made = ' 재고 보충'
        fits = 'x' * (100 - len(made))
        self.assertEqual(terms(product_code=fits).name, fits + made)
        for product in (fits + 'x', 'x' * 120):
            with self.subTest(product_length=len(product)), self.assertRaises(InvalidReplenishmentError):
                terms(product_code=product)
            self.assertEqual(terms(product_code=product, name='a name').product_code, product)  # a name that is given makes it acceptable

    def test_the_monitor_is_named_after_the_environment_and_still_fits_the_text_limit_of_the_module(self):
        self.assertEqual(terms().monitor_name, 'COFFEE-1KG 재고 보충 감시')
        self.assertLessEqual(len(terms(name='x' * 100).monitor_name), 120)

    def test_the_email_of_a_new_supplier_is_one_word_with_an_at_sign_and_at_most_200_characters(self):
        for bad in ('', 'no-at-sign', 'two words@example.com', 'a@b' + 'c' * 200, 7, '@', 'a@'):
            with self.subTest(bad=bad), self.assertRaises(InvalidReplenishmentError):
                terms(supplier_email=bad)
        self.assertIsNone(terms(supplier_email=None).supplier_email)

    def test_the_numbers_are_whole_numbers_inside_the_limits_of_the_odoo_module(self):
        accepted = {'unit_price_minor': (1, 1_000_000), 'reorder_point': (1, 12), 'target_qty': (3, 100_000), 'budget_minor': (1, 100_000_000),
                    'interval_seconds': (1, 300), 'max_tasks': (1, 100)}
        for field, (low, high) in accepted.items():
            for good in (low, high):
                with self.subTest(field=field, good=good):
                    self.assertEqual(getattr(terms(**{field: good}), field), good)
            for bad in (low - 1, high + 1, True, 1.5, '3', None):
                if field == 'reorder_point' and bad == high + 1:
                    continue  # 13 is above the target of 12, which is the next test
                with self.subTest(field=field, bad=bad), self.assertRaises(InvalidReplenishmentError):
                    terms(**{field: bad})

    def test_the_deadline_is_a_week_by_default_and_must_exceed_the_approval_window_of_a_day(self):
        self.assertEqual(terms().deadline_hours, 168)
        for good in (25, 168, 2160):
            with self.subTest(good=good):
                self.assertEqual(terms(deadline_hours=good).deadline_hours, good)
        for bad in (24, 0, -1, 2161, True, 1.5, '168', None):
            with self.subTest(bad=bad), self.assertRaises(InvalidReplenishmentError):
                terms(deadline_hours=bad)

    def test_the_reorder_point_does_not_pass_the_target(self):
        self.assertEqual(terms(reorder_point=12, target_qty=12).reorder_point, 12)
        with self.assertRaises(InvalidReplenishmentError):
            terms(reorder_point=13, target_qty=12)


if __name__ == '__main__':
    unittest.main()
