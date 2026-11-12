import copy
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from mock_toss_place import ACCESS_KEY, MERCHANT_REF, SECRET_KEY, WINDOW_FROM, WINDOW_TO, MockTossServer, catalog_for, rows_for
from pos_contract import rules
from toss_place import (CATALOG_CONTRACT_VERSION, ORDERS_CONTRACT_VERSION, TossPlaceClient, TossPlaceError, order_snapshot)


def retail_order(index):
    return copy.deepcopy(rows_for('retail')[index])


class TestOrderSnapshot(unittest.TestCase):
    """The pure normalization of one provider order. No HTTP."""

    def test_lines_amounts_and_payments_are_normalized(self):
        snapshot = order_snapshot(retail_order(0))
        self.assertEqual(snapshot['order_id'], 'MOCK-RETAIL-001')
        self.assertEqual(snapshot['state'], 'COMPLETED')
        self.assertEqual([(line['ordinal'], line['item_code'], line['quantity'], line['unit_price_minor']) for line in snapshot['lines']],
                         [(1, 'SKU-WATER-500', '2', '1000'), (2, 'SKU-RAMEN-01', '1', '1500')])
        self.assertEqual(snapshot['lines_total_minor'], '3500')
        self.assertEqual(snapshot['charge']['list_minor'], '3500')
        self.assertEqual(snapshot['charge']['total_minor'], '3500')
        self.assertEqual(snapshot['payments'], [{'payment_id': 'MOCK-RETAIL-PAY-001', 'status': 'APPROVED', 'amount_minor': '3500'}])
        self.assertRegex(snapshot['raw_hash'], r'^[0-9a-f]{64}$')

    def test_order_discount_is_kept_apart_from_the_list_price(self):
        snapshot = order_snapshot(retail_order(1))
        self.assertEqual(snapshot['charge']['list_minor'], '7000')
        self.assertEqual(snapshot['charge']['discount_minor'], '700')
        self.assertEqual(snapshot['charge']['total_minor'], '6300')
        self.assertEqual(snapshot['lines_total_minor'], '7000')

    def test_a_discount_written_with_either_sign_is_the_same_reduction(self):
        """The provider's own order example writes the order's discount as -300 and one applied discount as 1000.
        Both mean a reduction, so the contract keeps the size of it, and a positive and a negative order read the same."""
        positive = order_snapshot(retail_order(1))
        order = retail_order(1)
        order['chargePrice']['discountAmount'] = -700
        order['lineItems'][0]['appliedDiscounts'] = [{'title': '매장 할인', 'amount': -200}, {'title': '쿠폰', 'amount': 100}]
        snapshot = order_snapshot(order)
        self.assertEqual(snapshot['charge']['discount_minor'], '700')
        self.assertEqual(snapshot['lines'][0]['line_discount_minor'], '300')
        self.assertEqual(snapshot['charge'], positive['charge'])
        codes = {line['item_code'] for line in snapshot['lines']}
        self.assertEqual(rules.readiness(snapshot, codes), 'ready')

    def test_the_smallest_discounts_are_read_with_either_sign(self):
        for written, kept in ((-1, '1'), (1, '1'), (0, '0')):
            with self.subTest(written=written):
                order = retail_order(1)
                order['chargePrice']['discountAmount'] = written
                order['lineItems'][0]['appliedDiscounts'] = [{'title': '매장 할인', 'amount': written}]
                snapshot = order_snapshot(order)
                self.assertEqual(snapshot['charge']['discount_minor'], kept)
                self.assertEqual(snapshot['lines'][0]['line_discount_minor'], kept)

    def test_only_a_discount_may_be_written_as_a_negative_amount(self):
        def changed(mutate):
            order = retail_order(1)
            mutate(order)
            return order
        cases = {
            'negative tip': lambda o: o['chargePrice'].update(tipAmount=-5),
            'negative total': lambda o: o['chargePrice'].update(totalAmount=-6300),
            'negative list price': lambda o: o['chargePrice'].update(listPrice=-7000),
            'negative payment': lambda o: o['payments'][0].update(amount=-6300),
            'discount beyond the largest amount': lambda o: o['chargePrice'].update(discountAmount=-(2 ** 63)),
            'discount as a float': lambda o: o['chargePrice'].update(discountAmount=-700.0),
            'discount as a text': lambda o: o['chargePrice'].update(discountAmount='-700'),
            'discount as a text without a sign': lambda o: o['chargePrice'].update(discountAmount='700'),
            'discount as a boolean': lambda o: o['chargePrice'].update(discountAmount=True),
            'line discount as a float': lambda o: o['lineItems'][0].update(appliedDiscounts=[{'amount': -1.5}]),
            'line discount missing': lambda o: o['lineItems'][0].update(appliedDiscounts=[{'title': 'no amount'}]),
        }
        for name, mutate in cases.items():
            with self.subTest(case=name), self.assertRaises((ValueError, TypeError, KeyError)):
                order_snapshot(changed(mutate))

    def test_option_choices_add_to_the_unit_amount_of_the_line(self):
        order = retail_order(0)
        order['lineItems'][0]['optionChoices'] = [{'title': '선물 포장', 'code': 'OPT-WRAP', 'priceValue': 300, 'quantity': 1}]
        snapshot = order_snapshot(order)
        self.assertEqual(snapshot['lines'][0]['options_minor'], '300')
        self.assertEqual(snapshot['lines_total_minor'], '4100')  # (1000 + 300) x 2 + 1500

    def test_a_missing_or_blank_item_code_is_none_not_a_guess(self):
        self.assertIsNone(order_snapshot(retail_order(3))['lines'][0]['item_code'])
        order = retail_order(0)
        order['lineItems'][0]['item']['code'] = '   '
        self.assertIsNone(order_snapshot(order)['lines'][0]['item_code'])

    def test_personal_and_free_text_fields_are_left_out(self):
        order = retail_order(0)
        order['orderer'] = {'name': 'MOCK PRIVATE CUSTOMER'}
        order['memo'] = 'MOCK PRIVATE MEMO'
        order['lineItems'][0]['memo'] = 'MOCK PRIVATE LINE MEMO'
        order['payments'][0]['cardDetails'] = {'cardNumber': 'MOCK PRIVATE CARD'}
        self.assertNotIn('MOCK PRIVATE', json.dumps(order_snapshot(order), ensure_ascii=False))

    def test_unknown_or_malformed_values_are_rejected(self):
        def changed(mutate):
            order = retail_order(0)
            mutate(order)
            return order
        cases = {
            'undefined order state': lambda o: o.update(orderState='UNDEFINED'),
            'zero quantity': lambda o: o['lineItems'][0].update(quantity=0),
            'boolean quantity': lambda o: o['lineItems'][0].update(quantity=True),
            'undefined price type': lambda o: o['lineItems'][0]['itemPrice'].update(priceType='UNDEFINED'),
            'negative price': lambda o: o['lineItems'][0]['itemPrice'].update(priceValue=-1),
            'float total': lambda o: o['chargePrice'].update(totalAmount=3500.0),
            'missing charge': lambda o: o.pop('chargePrice'),
            'lines not a list': lambda o: o.update(lineItems={}),
            'payment of another order': lambda o: o['payments'][0].update(orderId='OTHER'),
            'empty title': lambda o: o['lineItems'][0]['item'].update(title=''),
            'overlong code': lambda o: o['lineItems'][0]['item'].update(code='X' * 65),
        }
        for name, mutate in cases.items():
            with self.subTest(case=name), self.assertRaises((ValueError, TypeError, KeyError)):
                order_snapshot(changed(mutate))


class TestSlowProvider(unittest.TestCase):
    """A provider that answers late must end the collection as a transport failure. It must never hold the worker."""

    def client(self, *, slow_seconds, timeout):
        directory = tempfile.TemporaryDirectory(prefix='smb-pos-sales-slow-')
        server = MockTossServer(('127.0.0.1', 0), scenario='slow', slow_seconds=slow_seconds)
        thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()
        client = TossPlaceClient(ACCESS_KEY, SECRET_KEY, MERCHANT_REF, mode='mock_contract', base_url='http://127.0.0.1:%d' % server.server_port,
                                 raw_directory=Path(directory.name), allowed_mock_ports=(server.server_port,), timeout=timeout)
        for cleanup in (directory.cleanup, lambda: thread.join(timeout=3), server.server_close, server.shutdown, client.close):
            self.addCleanup(cleanup)
        return client

    def test_an_answer_that_comes_after_the_time_limit_is_a_transport_failure(self):
        client = self.client(slow_seconds=1.5, timeout=(1, 0.3))
        started = time.monotonic()
        with self.assertRaises(TossPlaceError) as caught:
            client.collect_orders(WINDOW_FROM, WINDOW_TO, page_size=2)
        self.assertEqual((caught.exception.code, caught.exception.status), ('transport_unavailable', None))
        self.assertLess(time.monotonic() - started, 1.4)

    def test_an_answer_that_comes_within_the_time_limit_is_collected(self):
        result = self.client(slow_seconds=0.05, timeout=(1, 5)).collect_orders(WINDOW_FROM, WINDOW_TO, page_size=100)
        self.assertTrue(result['complete_window'])

    def test_the_time_limit_is_two_positive_numbers_of_at_most_a_minute(self):
        for timeout in ((0, 10), (3, 61), (3,), [3, 10], ('3', 10), None):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                TossPlaceClient(ACCESS_KEY, SECRET_KEY, MERCHANT_REF, mode='mock_contract', base_url='http://127.0.0.1:8877',
                                raw_directory=Path('unused'), timeout=timeout)


class TestOrderAndCatalogCollection(unittest.TestCase):
    """Collection over real local HTTP against the controlled contract server."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='smb-pos-sales-contract-')
        self.server = MockTossServer(('127.0.0.1', 0), scenario='retail')
        self.thread = threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True)
        self.thread.start()
        port = self.server.server_port
        self.client = TossPlaceClient(ACCESS_KEY, SECRET_KEY, MERCHANT_REF, mode='mock_contract',
            base_url='http://127.0.0.1:' + str(port), raw_directory=Path(self.directory.name), allowed_mock_ports=(port,))

    def tearDown(self):
        self.client.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=1)
        self.directory.cleanup()

    def orders(self, **kwargs):
        return self.client.collect_orders(WINDOW_FROM, WINDOW_TO, page_size=2, **kwargs)

    def test_orders_are_collected_through_the_terminal_empty_page(self):
        result = self.orders()
        self.assertEqual((result['contract_version'], ORDERS_CONTRACT_VERSION, result['provider']), ('pos-orders@1', 'pos-orders@1', 'toss_place'))
        self.assertEqual(set(result), {'provider', 'sync_ref', 'merchant_ref', 'mode', 'contract_version', 'window', 'pages', 'orders',
                                       'completed_at', 'complete_window', 'quarantines', 'observations'})
        self.assertTrue(result['complete_window'])
        self.assertEqual([page['item_count'] for page in result['pages']], [2, 2, 0])
        self.assertEqual([order['order_id'] for order in result['orders']],
                         ['MOCK-RETAIL-001', 'MOCK-RETAIL-002', 'MOCK-RETAIL-003', 'MOCK-RETAIL-004'])
        self.assertEqual([order['state'] for order in result['orders']], ['COMPLETED', 'COMPLETED', 'CANCELLED', 'COMPLETED'])
        self.assertTrue(all(row['method'] == 'GET' for row in self.server.audit))
        self.assertNotIn(SECRET_KEY, json.dumps(result))

    def test_orders_are_complete_whichever_way_the_provider_ends_the_cursor(self):
        # 'until_empty': the last page is empty. 'last_page': the page with the last orders has no next cursor.
        for style, counts in (('until_empty', [2, 2, 0]), ('last_page', [2, 2])):
            with self.subTest(style=style):
                self.server.cursor_style = style
                result = self.orders()
                self.assertEqual([page['item_count'] for page in result['pages']], counts)
                self.assertTrue(result['pages'][-1]['terminal'])
                self.assertEqual(len(result['orders']), 4)
                self.assertTrue(rules.check_orders_envelope(result, {'provider': 'toss_place', 'merchant_ref': MERCHANT_REF, 'mode': 'mock_contract'}))

    def test_the_payment_collection_contract_is_unchanged_by_the_new_one(self):
        result = self.client.collect(WINDOW_FROM, WINDOW_TO, page_size=2)
        self.assertEqual(result['contract_version'], 'toss-place-payments@1')
        self.assertEqual(set(result), {'sync_ref', 'merchant_ref', 'mode', 'contract_version', 'window', 'pages', 'payments',
                                       'completed_at', 'complete_window', 'quarantines', 'observations'})
        self.assertEqual(len(result['payments']), 4)
        self.assertEqual(set(result['payments'][0]), {'payment_id', 'order_id', 'status', 'amount_minor', 'updated_at', 'created_at',
                                                      'approved_at', 'cancelled_at', 'raw_hash'})

    def test_a_repeated_order_is_one_order_and_an_observation(self):
        rows = rows_for('retail')
        rows.append(copy.deepcopy(rows[0]))
        with patch('mock_toss_place.rows_for', return_value=rows):
            result = self.orders()
        self.assertTrue(result['complete_window'])
        self.assertEqual(len(result['orders']), 4)
        self.assertEqual(result['observations'], [{'kind': 'duplicate_snapshot_ignored', 'order_id': 'MOCK-RETAIL-001'}])

    def test_the_newer_snapshot_of_an_order_wins_whatever_the_page_order(self):
        rows = rows_for('retail')
        newer = copy.deepcopy(rows[0])
        newer.update(orderState='CANCELLED', updatedAt='2026-11-06T15:00:00Z', cancelledAt='2026-11-06T15:00:00Z')
        with patch('mock_toss_place.rows_for', return_value=[newer] + rows):
            result = self.orders()
        self.assertTrue(result['complete_window'])
        self.assertEqual(result['orders'][0]['state'], 'CANCELLED')
        self.assertIn({'kind': 'older_snapshot_ignored', 'order_id': 'MOCK-RETAIL-001'}, result['observations'])

    def test_same_version_with_other_content_leaves_the_window_incomplete(self):
        rows = rows_for('retail')
        changed = copy.deepcopy(rows[0])
        changed['lineItems'][0]['quantity'] = 3
        with patch('mock_toss_place.rows_for', return_value=rows + [changed]):
            result = self.orders()
        self.assertFalse(result['complete_window'])
        self.assertEqual(result['quarantines'][0]['kind'], 'same_version_conflict')
        self.assertEqual(result['quarantines'][0]['order_id'], 'MOCK-RETAIL-001')

    def test_a_malformed_order_is_quarantined_and_the_rest_is_kept(self):
        rows = rows_for('retail')
        rows[1]['lineItems'][0]['quantity'] = 0
        with patch('mock_toss_place.rows_for', return_value=rows):
            result = self.orders()
        self.assertFalse(result['complete_window'])
        self.assertEqual([q['kind'] for q in result['quarantines']], ['invalid_order_snapshot'])
        self.assertEqual(len(result['orders']), 3)

    def test_an_order_of_another_merchant_is_a_hard_failure(self):
        rows = rows_for('retail')
        rows[0]['merchantId'] += 1
        with patch('mock_toss_place.rows_for', return_value=rows), self.assertRaisesRegex(TossPlaceError, 'merchant_binding_mismatch'):
            self.orders()

    def test_page_limit_returns_an_incomplete_window(self):
        result = self.orders(max_pages=1)
        self.assertFalse(result['complete_window'])
        self.assertEqual(len(result['orders']), 2)

    def test_catalog_items_are_collected_with_code_price_and_state(self):
        result = self.client.collect_catalog(page_size=3)
        self.assertEqual((result['contract_version'], CATALOG_CONTRACT_VERSION, result['provider']), ('pos-catalog@1', 'pos-catalog@1', 'toss_place'))
        self.assertEqual(set(result), {'provider', 'catalog_ref', 'merchant_ref', 'mode', 'contract_version', 'pages', 'items',
                                       'completed_at', 'complete', 'quarantines', 'observations'})
        self.assertTrue(result['complete'])
        self.assertEqual([page['item_count'] for page in result['pages']], [3, 1, 0])
        by_code = {item['code']: item for item in result['items']}
        self.assertEqual(set(by_code), {'SKU-WATER-500', 'SKU-RAMEN-01', 'SKU-UMBRELLA', None})
        self.assertEqual(by_code['SKU-WATER-500']['price_minor'], '1000')
        self.assertEqual(by_code['SKU-WATER-500']['price_type'], 'FIXED')
        self.assertEqual(by_code['SKU-WATER-500']['barcode'], '8800000000017')
        self.assertTrue(all(row['method'] == 'GET' for row in self.server.audit))

    def test_catalog_with_an_unknown_state_or_a_repeated_item_is_not_complete(self):
        items = catalog_for('retail')
        items[0]['state'] = 'UNDEFINED'
        items.append(copy.deepcopy(items[1]))
        with patch('mock_toss_place.catalog_for', return_value=items):
            result = self.client.collect_catalog(page_size=10)
        self.assertFalse(result['complete'])
        self.assertEqual(sorted(q['kind'] for q in result['quarantines']), ['duplicate_item', 'invalid_item_snapshot'])

    def test_two_items_sharing_one_code_are_reported(self):
        items = catalog_for('retail')
        items[1]['code'] = items[0]['code']
        with patch('mock_toss_place.catalog_for', return_value=items):
            result = self.client.collect_catalog(page_size=10)
        self.assertTrue(result['complete'])
        self.assertEqual(result['observations'], [{'kind': 'duplicate_item_code', 'code': 'SKU-WATER-500'}])

    def test_catalog_auth_failure_is_reported_without_retry(self):
        self.server.scenario = 'auth_failure'
        with self.assertRaises(TossPlaceError) as caught:
            self.client.collect_catalog()
        self.assertEqual(caught.exception.code, 'auth_error')
        self.assertEqual(len(self.server.audit), 1)


if __name__ == '__main__':
    unittest.main()
