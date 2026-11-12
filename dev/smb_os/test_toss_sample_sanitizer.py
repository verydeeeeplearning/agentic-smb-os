"""The sanitizer that turns raw Toss Place responses into samples a person can hand over.

The sanitizer keeps an allowlist of the fields the adapter reads and replaces everything a person typed (identifiers, codes,
titles, barcodes) by a stable alias. These tests put markers into the fields a real store fills with personal data, and into
the texts the sample keeps in alias form, and prove that no marker leaves, while the adapter still reaches the same verdict
about the sample as about the original.
"""

import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import mock_toss_place
import toss_sample_sanitizer
from toss_place import item_snapshot, order_snapshot, valid_cursor
from toss_sample_sanitizer import SAMPLE_MERCHANT, Sanitizer, diagnose_item, diagnose_order, shape_of

MARKER = 'PRIVATE-MARKER-4417'
MERCHANT = mock_toss_place.MERCHANT_REF


def raw_orders():
    return copy.deepcopy(mock_toss_place.rows_for('retail'))


def raw_items():
    return copy.deepcopy(mock_toss_place.catalog_for('retail'))


def private(order):
    """The same order with the personal and free-text fields a real store fills in."""
    order.update(orderer={'name': MARKER, 'phone': '010-1234-5678'}, memo=MARKER, requestedInfo={'note': MARKER},
                 accruals=[{'phone': MARKER}], redemptions=[{'memo': MARKER}])
    order['lineItems'][0]['memo'] = MARKER
    order['payments'][0]['cardDetails'] = {'cardNumber': MARKER, 'issuer': MARKER}
    order['payments'][0]['approvedNo'] = MARKER
    return order


def same_relation(before, after):
    """True when two lists say the same about equality: equal values stay equal and different values stay different."""
    return all((a == b) == (c == d) for (a, c) in zip(before, after) for (b, d) in zip(before, after))


class KeptFieldsTest(unittest.TestCase):
    def setUp(self):
        self.sanitizer = Sanitizer(MERCHANT)

    def test_only_the_fields_the_adapter_reads_are_kept_and_no_personal_value_leaves(self):
        order = private(raw_orders()[0])
        kept = self.sanitizer.order(order)
        self.assertNotIn(MARKER, json.dumps(kept, ensure_ascii=False))
        self.assertNotIn('010-1234-5678', json.dumps(kept))
        self.assertEqual(set(kept), {'id', 'merchantId', 'orderState', 'source', 'createdAt', 'updatedAt', 'completedAt',
                                     'cancelledAt', 'lineItems', 'chargePrice', 'payments'})
        self.assertEqual(set(kept['lineItems'][0]), {'quantity', 'diningOption', 'item', 'itemPrice', 'optionChoices', 'appliedDiscounts'})
        self.assertEqual(set(kept['payments'][0]), {'id', 'merchantId', 'orderId', 'state', 'sourceType', 'amount',
                                                    'createdAt', 'updatedAt', 'approvedAt', 'cancelledAt'})

    def test_the_input_is_not_changed(self):
        order = private(raw_orders()[0])
        before = copy.deepcopy(order)
        self.sanitizer.order(order)
        self.assertEqual(order, before)

    def test_the_adapter_reaches_the_same_snapshot_before_and_after_except_for_the_names(self):
        raw = raw_orders()
        kept = [self.sanitizer.order(private(copy.deepcopy(order))) for order in raw]
        before, after = [order_snapshot(order) for order in raw], [order_snapshot(order) for order in kept]
        for one, two in zip(before, after):
            for name in ('state', 'source', 'created_at', 'updated_at', 'completed_at', 'cancelled_at', 'lines_total_minor', 'charge'):
                self.assertEqual(one[name], two[name], name)
            self.assertEqual([(p['status'], p['amount_minor']) for p in one['payments']],
                             [(p['status'], p['amount_minor']) for p in two['payments']])
            for line, other in zip(one['lines'], two['lines']):
                for name in ('quantity', 'price_type', 'unit_price_minor', 'options_minor', 'line_discount_minor', 'tax_free', 'dining_option'):
                    self.assertEqual(line[name], other[name], name)
                self.assertEqual(line['item_code'] is None, other['item_code'] is None)

    def test_codes_titles_and_categories_keep_their_equalities_across_orders(self):
        kept = [self.sanitizer.order(order) for order in raw_orders()]
        for name in ('code', 'title'):
            raw = [line['item'][name] for order in raw_orders() for line in order['lineItems']]
            after = [line['item'][name] for order in kept for line in order['lineItems']]
            self.assertTrue(same_relation(raw, after), name)
        categories = [line['item']['category']['title'] for order in kept for line in order['lineItems']]
        self.assertEqual(len(set(categories)), 1)

    def test_a_catalog_item_keeps_its_price_state_and_time_but_its_text_is_named(self):
        item = raw_items()[0]
        item.update(description=MARKER, imageUrl='https://example.test/' + MARKER, labels=[MARKER])
        kept = self.sanitizer.item(item)
        self.assertNotIn(MARKER, json.dumps(kept, ensure_ascii=False))
        before, after = item_snapshot(item), item_snapshot(kept)
        for name in ('state', 'enabled', 'price_type', 'price_minor', 'updated_at'):
            self.assertEqual(before[name], after[name], name)
        for name in ('code', 'title', 'category_title', 'barcode'):
            self.assertNotEqual(before[name], after[name], name)
        self.assertEqual(before['barcode'] is None, after['barcode'] is None)

    def test_the_same_code_in_an_order_and_in_the_catalog_is_the_same_name(self):
        order, item = self.sanitizer.order(raw_orders()[0]), self.sanitizer.item(raw_items()[0])
        self.assertEqual(order['lineItems'][0]['item']['code'], item['code'])
        self.assertEqual(order['lineItems'][0]['item']['title'], item['title'])

    def test_the_merchant_response_keeps_only_the_store_number(self):
        kept = self.sanitizer.merchant({'id': int(MERCHANT), 'name': MARKER, 'displayName': MARKER, 'businessNumber': '123-45-67890'})
        self.assertEqual(kept, {'id': SAMPLE_MERCHANT})


class IdentifierTest(unittest.TestCase):
    def setUp(self):
        self.sanitizer = Sanitizer(MERCHANT)

    def test_ids_become_stable_aliases_and_keep_their_links(self):
        first, second = raw_orders()[:2]
        kept_first, kept_again, kept_second = self.sanitizer.order(first), self.sanitizer.order(first), self.sanitizer.order(second)
        self.assertEqual(kept_first['id'], kept_again['id'])
        self.assertNotEqual(kept_first['id'], kept_second['id'])
        self.assertNotIn(first['id'], json.dumps(kept_first))
        self.assertEqual({payment['orderId'] for payment in kept_first['payments']}, {kept_first['id']})
        self.assertNotIn(first['payments'][0]['id'], json.dumps(kept_first))

    def test_a_cursor_becomes_a_stable_name_and_the_end_of_the_list_stays_the_end(self):
        self.assertEqual(self.sanitizer.cursor('opaque-token-1'), 'CURSOR-0001')
        self.assertEqual(self.sanitizer.cursor('opaque-token-1'), 'CURSOR-0001')
        self.assertEqual(self.sanitizer.cursor('opaque-token-2'), 'CURSOR-0002')
        self.assertIsNone(self.sanitizer.cursor(None))

    def test_a_cursor_the_adapter_refuses_is_replaced_by_something_it_refuses_too(self):
        for odd in (5, True, ['a'], {'a': MARKER}, '', 'a b', 'x' * 2000, MARKER + ' ' + MARKER):
            replaced = self.sanitizer.cursor(odd)
            self.assertEqual(replaced, '(not a cursor)', repr(odd)[:30])
            self.assertFalse(valid_cursor(replaced))
        self.assertTrue(valid_cursor(self.sanitizer.cursor('opaque-token-1')))

    def test_the_real_store_number_becomes_the_sample_number_and_another_store_stays_another(self):
        order = raw_orders()[0]
        self.assertEqual(self.sanitizer.order(order)['merchantId'], SAMPLE_MERCHANT)
        order['merchantId'] += 1
        self.assertEqual(self.sanitizer.order(order)['merchantId'], SAMPLE_MERCHANT + 1)
        self.assertNotIn(MERCHANT, json.dumps(self.sanitizer.order(raw_orders()[0])))

    def test_an_id_the_adapter_refuses_is_still_refused_after_aliasing(self):
        order = raw_orders()[0]
        order['id'] = 'has a blank'
        for payment in order['payments']:
            payment['orderId'] = 'has a blank'
        kept = self.sanitizer.order(order)
        self.assertNotEqual(kept['id'], 'has a blank')
        with self.assertRaises(ValueError):
            order_snapshot(kept)

    def test_an_id_that_is_a_number_is_not_copied_and_is_still_refused_the_same_way(self):
        order = raw_orders()[0]
        order['id'] = 5550000000
        for payment in order['payments']:
            payment['orderId'], payment['id'] = 5550000000, 7770000000
        kept = self.sanitizer.order(order)
        text = json.dumps(kept)
        for number in ('5550000000', '7770000000'):
            self.assertNotIn(number, text)
        self.assertEqual({payment['orderId'] for payment in kept['payments']}, {kept['id']})
        self.assertEqual(diagnose_order(order), 'invalid_identifier')
        self.assertEqual(diagnose_order(kept), 'invalid_identifier')
        item = raw_items()[0]
        item['id'] = 3330000000
        self.assertNotIn('3330000000', json.dumps(self.sanitizer.item(item)))
        self.assertEqual(diagnose_item(self.sanitizer.item(item)), diagnose_item(item))

    def test_the_text_one_and_the_number_one_are_two_different_identifiers(self):
        order, other = raw_orders()[0], raw_orders()[1]
        order['id'], other['id'] = '1', 1
        self.assertNotEqual(self.sanitizer.order(order)['id'], self.sanitizer.order(other)['id'])


class FreeTextTest(unittest.TestCase):
    """Nothing a person typed is copied: not by looking for personal data in it, but by not copying it."""

    def setUp(self):
        self.sanitizer = Sanitizer(MERCHANT)

    def line_item(self, **changes):
        order = raw_orders()[0]
        order['lineItems'][0]['item'].update(changes)
        return self.sanitizer.order(order)['lineItems'][0]['item']

    def test_a_title_a_code_and_a_category_are_never_copied_whatever_they_contain(self):
        for text in ('수제 쿠키 010-1234-5678', 'a.b+c@example.com', '010 - 1234 - 5678', '01012345678', '+82-10-1234-5678', '9001011234567',
                     '4111-1111-1111-1111', '홍길동 케이크 예약', MARKER, '１２３'):
            kept = self.line_item(title=text, code=text)
            order = raw_orders()[0]
            order['lineItems'][0]['item']['category']['title'] = text
            category = self.sanitizer.order(order)['lineItems'][0]['item']['category']['title']
            for value in (kept['title'], kept['code'], category):
                self.assertNotIn(text, value)
                self.assertRegex(value, r'^(TITLE|CODE|CATEGORY)-[0-9]{4}$')

    def test_the_same_text_gets_the_same_name_and_blanks_around_it_do_not_matter(self):
        names = {self.line_item(code=value)['code'] for value in ('SKU-1', ' SKU-1', 'SKU-1  ')}
        self.assertEqual(len(names), 1)
        self.assertNotEqual(self.line_item(code='SKU-2')['code'], self.line_item(code='SKU-1')['code'])

    def test_a_title_that_equals_its_code_is_named_as_a_title_and_as_a_code(self):
        kept = self.line_item(title='SAME', code='SAME')
        self.assertRegex(kept['code'], r'^CODE-[0-9]{4}$')
        self.assertRegex(kept['title'], r'^TITLE-[0-9]{4}$')

    def test_no_code_stays_no_code_and_a_blank_stays_blank(self):
        self.assertIsNone(self.line_item(code=None)['code'])
        self.assertEqual(self.line_item(code='   ')['code'], '   ')
        self.assertEqual(self.line_item(code='')['code'], '')

    def test_a_text_that_is_too_long_stays_too_long_without_its_content(self):
        for field, limit in (('code', 64), ('title', 200)):
            kept = self.line_item(**{field: 'X' * (limit + 1) + MARKER})[field]
            self.assertGreater(len(kept), limit)
            self.assertNotIn(MARKER, kept)
        order = raw_orders()[0]
        order['lineItems'][0]['item']['code'] = 'C' * 65
        self.assertEqual(diagnose_order(order), 'invalid_code')
        self.assertEqual(diagnose_order(self.sanitizer.order(order)), 'invalid_code')

    def test_a_text_that_is_not_text_is_not_copied_either(self):
        self.assertEqual(self.line_item(code=5)['code'], 5)
        self.assertEqual(self.line_item(code=True)['code'], True)

    def test_the_barcode_of_a_catalog_item_is_named_and_a_text_that_is_no_barcode_stays_refused(self):
        item = raw_items()[0]
        item['price']['barcode'] = '4111111111111111'
        kept = self.sanitizer.item(item)['price']['barcode']
        self.assertRegex(kept, r'^BARCODE-[0-9]{4}$')
        item['price']['barcode'] = 'call ' + MARKER + ' now'
        kept = self.sanitizer.item(item)
        self.assertNotIn(MARKER, json.dumps(kept))
        self.assertEqual(diagnose_item(item), 'unsupported_item')
        self.assertEqual(diagnose_item(kept), 'unsupported_item')
        item['price']['barcode'] = None
        self.assertIsNone(self.sanitizer.item(item)['price']['barcode'])

    def test_a_channel_text_is_kept_only_when_it_looks_like_a_status(self):
        for source, expected in (('POS', 'POS'), ('TABLE_ORDER', 'TABLE_ORDER'), ('P01012345678', '(other)'), ('홍길동', '(other)'),
                                 ('hong', '(other)'), ('KIM CHEOLSU', '(other)')):
            order = raw_orders()[0]
            order['source'] = source
            self.assertEqual(self.sanitizer.order(order)['source'], expected, source)

    def test_a_channel_text_that_is_too_long_stays_too_long_without_its_content(self):
        order = raw_orders()[0]
        order['source'] = MARKER * 8
        kept = self.sanitizer.order(order)
        self.assertNotIn(MARKER, json.dumps(kept))
        self.assertEqual(diagnose_order(order), 'invalid_text')
        self.assertEqual(diagnose_order(kept), 'invalid_text')


class UnexpectedShapeTest(unittest.TestCase):
    def setUp(self):
        self.sanitizer = Sanitizer(MERCHANT)

    def test_a_value_of_an_unexpected_type_is_dropped_and_recorded_by_path(self):
        order = raw_orders()[0]
        order['chargePrice'] = MARKER
        order['lineItems'][0]['item'] = [MARKER]
        kept = self.sanitizer.order(order)
        self.assertNotIn(MARKER, json.dumps(kept))
        self.assertNotIn('chargePrice', kept)
        self.assertNotIn('item', kept['lineItems'][0])
        self.assertEqual(self.sanitizer.dropped['chargePrice'], 1)
        self.assertEqual(self.sanitizer.dropped['lineItems[].item'], 1)

    def test_values_that_are_not_what_the_field_is_should_hold_become_placeholders_that_stay_invalid(self):
        changes = {'orderState': lambda o: o.update(orderState=MARKER),
                   'createdAt': lambda o: o.update(createdAt=MARKER),
                   'totalAmount': lambda o: o['chargePrice'].update(totalAmount=MARKER),
                   'priceValue': lambda o: o['lineItems'][0]['itemPrice'].update(priceValue=MARKER),
                   'quantity': lambda o: o['lineItems'][0].update(quantity=MARKER),
                   'diningOption': lambda o: o['lineItems'][0].update(diningOption=MARKER),
                   'payment state': lambda o: o['payments'][0].update(state=MARKER)}
        for name, change in changes.items():
            order = raw_orders()[0]
            change(order)
            kept = self.sanitizer.order(order)
            self.assertNotIn(MARKER, json.dumps(kept), name)
            self.assertIsNotNone(diagnose_order(order), name)
            self.assertEqual(diagnose_order(order), diagnose_order(kept), name)

    def test_a_text_in_a_field_that_should_hold_a_flag_is_not_copied_and_stays_refused(self):
        order = raw_orders()[0]
        order['lineItems'][0]['itemPrice']['isTaxFree'] = MARKER
        kept = self.sanitizer.order(order)
        self.assertNotIn(MARKER, json.dumps(kept))
        self.assertEqual(diagnose_order(order), 'unsupported_line')
        self.assertEqual(diagnose_order(kept), 'unsupported_line')

    def test_an_object_or_a_list_where_one_value_belongs_is_dropped_and_recorded(self):
        order = raw_orders()[0]
        order['createdAt'] = {'x': MARKER}
        order['lineItems'][0]['quantity'] = [MARKER]
        order['lineItems'][0]['item']['title'] = {'name': MARKER}
        kept = self.sanitizer.order(order)
        self.assertNotIn(MARKER, json.dumps(kept))
        for path in ('createdAt', 'lineItems[].quantity', 'lineItems[].item.title'):
            self.assertEqual(self.sanitizer.dropped[path], 1, path)

    def test_odd_types_in_odd_places_are_dropped_or_replaced_and_never_copied(self):
        order = raw_orders()[0]
        order['lineItems'] = {'x': MARKER}
        order['payments'] = MARKER
        order['merchantId'] = '420000000001' + MARKER
        order['orderState'], order['source'], order['createdAt'] = 5, '   ', 7
        kept = self.sanitizer.order(order)
        self.assertNotIn(MARKER, json.dumps(kept))
        self.assertEqual((self.sanitizer.dropped['lineItems'], self.sanitizer.dropped['payments']), (1, 1))
        self.assertEqual(kept['merchantId'], '(not an integer)')
        self.assertEqual((kept['orderState'], kept['source'], kept['createdAt']), (5, '   ', 7))
        item = raw_items()[0]
        item['price']['barcode'] = 5
        self.assertEqual(self.sanitizer.item(item)['price']['barcode'], 5)

    def test_a_value_that_is_no_json_type_is_replaced_in_every_kind_of_field(self):
        order = raw_orders()[0]
        line = order['lineItems'][0]
        paths = (order, 'orderState'), (order, 'createdAt'), (line, 'quantity'), (line['item'], 'title'), (line['item'], 'code'), \
                (line['itemPrice'], 'isTaxFree')
        for odd in (MARKER.encode(), (MARKER,), {MARKER}):
            for holder, key in paths:
                holder[key] = odd
            line['item']['category']['title'] = odd
            kept = self.sanitizer.order(order)
            self.assertNotIn(MARKER, repr(kept))
            self.assertEqual(kept['orderState'], '(other)')
            self.assertEqual(kept['lineItems'][0]['itemPrice']['isTaxFree'], '(other)')
        item = raw_items()[0]
        item['price']['barcode'] = MARKER.encode()
        self.assertEqual(self.sanitizer.item(item)['price']['barcode'], '(other)')

    def test_the_number_of_lines_is_bounded_but_stays_above_what_the_adapter_accepts(self):
        order = raw_orders()[0]
        order['lineItems'] = [copy.deepcopy(order['lineItems'][0]) for _ in range(2000)]
        kept = self.sanitizer.order(order)
        self.assertGreater(len(kept['lineItems']), 500)
        self.assertLess(len(kept['lineItems']), 2000)
        self.assertEqual(diagnose_order(kept), 'unsupported_order')

    def test_a_row_that_is_no_object_is_not_copied_and_stays_unreadable(self):
        for row in (None, MARKER, 5, ['a', MARKER], True):
            order, item = self.sanitizer.order(row), self.sanitizer.item(row)
            self.assertNotIn(MARKER, json.dumps([order, item]))
            self.assertEqual(diagnose_order(row) is None, diagnose_order(order) is None)
        self.assertIsNone(self.sanitizer.order(None))
        self.assertEqual(self.sanitizer.order([MARKER]), [])
        self.assertEqual(diagnose_order(None), 'AttributeError')
        self.assertEqual(diagnose_order(self.sanitizer.order(MARKER)), 'AttributeError')


class DiagnoseTest(unittest.TestCase):
    def test_a_good_order_and_a_good_item_have_no_reason(self):
        self.assertTrue(all(diagnose_order(order) is None for order in raw_orders()))
        self.assertTrue(all(diagnose_item(item) is None for item in raw_items()))

    def test_a_discount_with_a_minus_sign_is_accepted_before_and_after_sanitizing(self):
        order = raw_orders()[1]
        order['chargePrice']['discountAmount'] = -order['chargePrice']['discountAmount']
        kept = Sanitizer(MERCHANT).order(order)
        self.assertEqual(kept['chargePrice']['discountAmount'], -700)
        self.assertIsNone(diagnose_order(order))
        self.assertIsNone(diagnose_order(kept))

    def test_the_reason_is_the_name_of_the_rule_that_refused_the_order(self):
        order = raw_orders()[0]
        order['lineItems'][0]['quantity'] = 0
        self.assertEqual(diagnose_order(order), 'invalid_count')
        order = raw_orders()[0]
        order['orderState'] = 'UNDEFINED'
        self.assertEqual(diagnose_order(order), 'unsupported_order')

    def test_a_missing_field_is_named_but_its_value_is_not(self):
        order = raw_orders()[0]
        del order['lineItems'][0]['item']
        self.assertEqual(diagnose_order(order), 'missing_field:item')

    def test_a_reason_that_could_carry_a_value_is_reduced_to_the_kind_of_error(self):
        with patch('toss_sample_sanitizer.order_snapshot', side_effect=ValueError('bad value ' + MARKER)):
            self.assertEqual(diagnose_order(raw_orders()[0]), 'ValueError')
        with patch('toss_sample_sanitizer.order_snapshot', side_effect=TypeError('bad ' + MARKER)):
            self.assertEqual(diagnose_order(raw_orders()[0]), 'TypeError')
        with patch('toss_sample_sanitizer.order_snapshot', side_effect=KeyError('bad key ' + MARKER)):
            self.assertEqual(diagnose_order(raw_orders()[0]), 'KeyError')
        order = raw_orders()[0]
        order['lineItems'][0]['item'] = 'a text'
        self.assertEqual(diagnose_order(order), 'AttributeError')

    def test_a_refused_item_is_named(self):
        item = raw_items()[0]
        item['state'] = 'HIDDEN'
        self.assertEqual(diagnose_item(item), 'unsupported_item')


class ShapeTest(unittest.TestCase):
    def test_fields_the_adapter_does_not_read_are_listed_with_their_type_and_how_often_they_occur(self):
        rows = [private(order) for order in raw_orders()]
        report = shape_of(rows, 'order')
        self.assertEqual(report['rows'], 4)
        self.assertEqual(report['fields']['orderer']['types'], ['dict'])
        self.assertEqual(report['fields']['orderer']['count'], 4)
        self.assertFalse(report['fields']['orderer']['read'])
        self.assertTrue(report['fields']['orderState']['read'])
        self.assertEqual(report['fields']['payments[].cardDetails.cardNumber']['types'], ['str'])
        self.assertNotIn(MARKER, json.dumps(report, ensure_ascii=False))

    def test_a_field_the_adapter_reads_but_a_row_lacks_is_counted_as_missing(self):
        rows = raw_orders()
        del rows[0]['lineItems'][0]['item']['category']
        report = shape_of(rows, 'order')
        self.assertEqual(report['missing']['lineItems[].item.category'], 1)

    def test_the_values_of_status_fields_are_counted_and_nothing_else_is_valued(self):
        rows = raw_orders()
        rows[0]['source'] = '김철수 단골'
        rows[1]['orderState'] = 'UNDEFINED'
        rows[2]['memo'] = MARKER
        report = shape_of(rows, 'order')
        self.assertEqual(report['enums']['orderState'], {'COMPLETED': 2, 'CANCELLED': 1, 'UNDEFINED': 1})
        self.assertEqual(report['enums']['source'], {'POS': 3, '(other)': 1})
        self.assertEqual(report['enums']['payments[].state'], {'APPROVED': 3, 'CANCELLED': 1})
        self.assertNotIn(MARKER, json.dumps(report, ensure_ascii=False))
        self.assertNotIn('김철수', json.dumps(report, ensure_ascii=False))

    def test_a_status_that_is_no_text_is_counted_as_such(self):
        rows = raw_orders()
        rows[0]['orderState'] = 5
        self.assertEqual(shape_of(rows, 'order')['enums']['orderState']['(not text)'], 1)

    def test_a_status_with_a_digit_or_a_blank_is_not_listed_as_a_value(self):
        rows = raw_orders()
        rows[0]['source'], rows[1]['source'], rows[2]['source'] = 'P01012345678', 'KIM CHEOLSU', 'HONGGILDONG'
        report = shape_of(rows, 'order')
        self.assertEqual(report['enums']['source'], {'(other)': 2, 'POS': 1, 'HONGGILDONG': 1})

    def test_keys_that_are_data_are_collapsed_so_a_key_cannot_carry_a_value(self):
        rows = raw_orders()
        rows[0]['labels'] = {MARKER: 1, '김철수': 2, 'okKey': 3, 'Kim_Cheolsu_p01012345678': 4, 'p01012345678': 5, 'KimCheolsu': 6}
        report = shape_of(rows, 'order')
        text = json.dumps(report, ensure_ascii=False)
        for secret in (MARKER, '김철수', 'Kim_Cheolsu', '01012345678', 'KimCheolsu'):
            self.assertNotIn(secret, text)
        self.assertIn('labels.{*}', report['fields'])
        self.assertIn('labels.okKey', report['fields'])

    def test_a_node_with_many_keys_is_collapsed_even_when_every_key_looks_harmless(self):
        rows = raw_orders()
        rows[0]['labels'] = {chr(97 + number // 26) + chr(97 + number % 26): number for number in range(25)}
        report = shape_of(rows, 'order')
        self.assertEqual(report['fields']['labels.{*}']['count'], 25)
        self.assertEqual([path for path in report['fields'] if path.startswith('labels.') and path != 'labels.{*}'], [])

    def test_a_catalog_has_its_own_expected_fields(self):
        report = shape_of(raw_items(), 'item')
        self.assertTrue(report['fields']['price.barcode']['read'])
        self.assertFalse(report['fields']['description']['read'])
        self.assertEqual(report['enums']['state'], {'ON_SALE': 4})

    def test_an_unknown_kind_is_refused(self):
        with self.assertRaises(ValueError):
            shape_of([], 'payment')


class ModuleBoundaryTest(unittest.TestCase):
    def test_the_sanitizer_does_no_input_or_output(self):
        source = Path(toss_sample_sanitizer.__file__).read_text(encoding='utf-8')
        for forbidden in ('import requests', 'import socket', 'open(', 'print(', 'urllib', 'subprocess'):
            self.assertNotIn(forbidden, source)


if __name__ == '__main__':
    unittest.main()
