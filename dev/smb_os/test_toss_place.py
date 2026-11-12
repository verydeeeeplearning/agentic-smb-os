import contextlib
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from mock_toss_place import ACCESS_KEY, MERCHANT_REF, SECRET_KEY, WINDOW_FROM, WINDOW_TO, MockTossServer, rows_for
from toss_place import BASE_URL, OPENAPI_VERSION, TossPlaceClient, TossPlaceError, amount, stamp, unique_pairs, valid_cursor


class TestTossPlace(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='smb-i7-contract-')
        self.server = MockTossServer(('127.0.0.1', 0))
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

    def collect(self, **kwargs):
        return self.client.collect(WINDOW_FROM, WINDOW_TO, page_size=2, **kwargs)

    def test_actual_http_pages_duplicates_and_safe_envelope(self):
        result = self.collect()
        self.assertTrue(result['complete_window'])
        self.assertEqual(len(result['pages']), 3)
        self.assertEqual([p['item_count'] for p in result['pages']], [2, 1, 0])
        self.assertTrue(result['pages'][-1]['terminal'])
        self.assertTrue(all(p['total_pages'] == 3 for p in result['pages']))
        self.assertEqual([p['amount_minor'] for p in result['payments']], ['10000', '2500'])
        self.assertEqual([p['status'] for p in result['payments']], ['APPROVED', 'CANCELLED'])
        self.assertEqual(result['observations'][0]['kind'], 'duplicate_snapshot_ignored')
        self.assertTrue(all(row['method'] == 'GET' for row in self.server.audit))
        self.assertNotIn(ACCESS_KEY, json.dumps(self.server.audit))
        self.assertNotIn(SECRET_KEY, json.dumps(result))

    def test_cancelled_snapshot_wins_over_older_reordered_snapshot(self):
        self.server.scenario = 'cancelled'
        result = self.collect()
        self.assertTrue(result['complete_window'])
        self.assertEqual(result['payments'][0]['status'], 'CANCELLED')
        self.assertIn('12:00:00', result['payments'][0]['updated_at'])
        self.assertIn('older_snapshot_ignored', [o['kind'] for o in result['observations']])
        self.assertEqual(len(result['payments']), 2)

    def test_auth_failure_does_not_retry_and_same_window_can_recover(self):
        self.server.scenario = 'auth_failure'
        with self.assertRaises(TossPlaceError) as caught:
            self.collect()
        self.assertEqual(caught.exception.code, 'auth_error')
        self.assertEqual(len(self.server.audit), 1)
        self.server.scenario = 'normal'
        result = self.collect()
        self.assertTrue(result['complete_window'])
        self.assertEqual(len(result['payments']), 2)
        self.assertEqual(result['window'], {'from': stamp(WINDOW_FROM), 'to': stamp(WINDOW_TO)})

    def test_rate_limit_has_bounded_hint_without_hidden_retry(self):
        self.server.scenario = 'rate_limited'
        with self.assertRaises(TossPlaceError) as caught:
            self.collect()
        self.assertEqual(caught.exception.code, 'rate_limited')
        self.assertEqual(caught.exception.retry_after_seconds, 1)
        self.assertEqual(len(self.server.audit), 1)

    def test_partial_page_failure_preserves_receipts_without_completion(self):
        self.server.scenario = 'partial_page_failure'
        with self.assertRaises(TossPlaceError) as caught:
            self.collect()
        self.assertEqual(caught.exception.code, 'provider_unavailable')
        self.assertEqual(len(caught.exception.pages), 1)
        self.assertEqual(len(self.server.audit), 3)

    def test_unknown_enum_and_invalid_amount_are_quarantined(self):
        for scenario in ('unknown_enum', 'invalid_amount'):
            with self.subTest(scenario=scenario):
                self.server.scenario = scenario
                result = self.collect()
                self.assertFalse(result['complete_window'])
                self.assertTrue(result['quarantines'])

    def test_same_timestamp_changed_snapshot_is_not_complete(self):
        self.server.scenario = 'conflicting_snapshot'
        result = self.collect()
        self.assertFalse(result['complete_window'])
        self.assertEqual(result['quarantines'][0]['kind'], 'same_version_conflict')

    def test_cross_merchant_is_a_hard_failure(self):
        self.server.scenario = 'merchant_mismatch'
        with self.assertRaisesRegex(TossPlaceError, 'merchant_binding_mismatch'):
            self.collect()

    def test_repeated_or_malformed_page_cannot_advance(self):
        for scenario, code in [('repeat_page', 'repeated_order_page'), ('malformed', 'invalid_order_page')]:
            self.server.scenario = scenario
            with self.subTest(scenario=scenario), self.assertRaisesRegex(TossPlaceError, code):
                self.collect()

    @contextlib.contextmanager
    def provider_answers(self, *pages):
        """While active, `_get` gives the store check and then exactly these pages, so a test can say what the provider answers."""
        def receipt(index):
            digest = hashlib.sha256(('page %d' % index).encode()).hexdigest()
            return {'raw_ref': 'raw/' + digest + '.json', 'raw_hash': digest, 'received_at': '2026-11-06T12:00:00Z'}
        answers = [({'id': int(MERCHANT_REF)}, receipt(0))] + [(page, receipt(index)) for index, page in enumerate(pages, 1)]
        with patch.object(TossPlaceClient, '_get', side_effect=answers) as get:
            yield get

    def test_orders_are_read_by_cursor_and_never_by_page_number(self):
        self.collect()
        paths = [row['path'] for row in self.server.audit if '/order/' in row['path']]
        self.assertEqual(len(paths), 3)   # the mock ends with an empty page: 2 orders, 1 order, none
        self.assertTrue(all(path.split('?')[0].endswith('/order/orders/by-cursor') for path in paths))
        self.assertTrue(all('page=' not in path and 'size=2' in path for path in paths))
        self.assertNotIn('cursor=', paths[0])
        self.assertTrue(all('cursor=' in path for path in paths[1:]))

    def test_a_provider_that_ends_on_the_page_without_a_next_cursor_gives_a_complete_window(self):
        self.server.cursor_style = 'last_page'
        result = self.collect()
        self.assertTrue(result['complete_window'])
        self.assertEqual([page['item_count'] for page in result['pages']], [2, 1])
        self.assertEqual([page['terminal'] for page in result['pages']], [False, True])
        self.assertEqual(len(result['payments']), 2)

    def test_the_cursor_is_passed_back_unchanged_with_every_other_parameter(self):
        pages = [{'items': [], 'cursor': 'abc'}, {'items': [], 'cursor': None}]
        with self.provider_answers(*pages) as get:
            result = self.collect()
        first, second = get.call_args_list[1][0][1], get.call_args_list[2][0][1]
        self.assertNotIn('cursor', first)
        self.assertEqual(second, dict(first, cursor='abc'))
        self.assertTrue(result['complete_window'])

    def test_a_page_without_orders_but_with_a_cursor_does_not_end_the_collection(self):
        pages = [{'items': [], 'cursor': 'a'}, {'items': [], 'cursor': 'b'}, {'items': [], 'cursor': None}]
        with self.provider_answers(*pages):
            result = self.collect()
        self.assertEqual((len(result['pages']), result['complete_window']), (3, True))
        with self.provider_answers(*pages):
            result = self.collect(max_pages=2)
        self.assertEqual((len(result['pages']), result['complete_window']), (2, False))

    def test_an_answer_that_is_no_cursor_page_is_refused(self):
        too_many = {'items': [{}, {}, {}], 'cursor': None}
        for bad in ({'items': 'x', 'cursor': None}, {'cursor': None}, [], 'text', too_many, {'items': [], 'cursor': 5},
                    {'items': [], 'cursor': ''}, {'items': [], 'cursor': 'x' * 2000}, {'items': [], 'cursor': 'a b'},
                    {'items': [], 'cursor': 'a\n'}, {'items': [], 'cursor': '커서'}):
            with self.subTest(bad=repr(bad)[:40]), self.provider_answers(bad), self.assertRaisesRegex(TossPlaceError, 'invalid_order_page'):
                self.collect()

    def test_a_cursor_may_be_as_long_as_1024_visible_characters_and_no_longer(self):
        self.assertTrue(valid_cursor('A' * 1024))
        self.assertFalse(valid_cursor('A' * 1025))
        with self.provider_answers({'items': [], 'cursor': 'A' * 1024}, {'items': [], 'cursor': None}) as get:
            self.assertTrue(self.collect()['complete_window'])
        self.assertEqual(get.call_args_list[2][0][1]['cursor'], 'A' * 1024)
        with self.provider_answers({'items': [], 'cursor': 'A' * 1025}), self.assertRaisesRegex(TossPlaceError, 'invalid_order_page'):
            self.collect()

    def test_the_same_cursor_twice_cannot_advance(self):
        pages = [{'items': [], 'cursor': 'a'}, {'items': [], 'cursor': 'a'}, {'items': [], 'cursor': None}]
        with self.provider_answers(*pages), self.assertRaisesRegex(TossPlaceError, 'repeated_order_page'):
            self.collect()

    def test_page_limit_returns_incomplete_result(self):
        result = self.collect(max_pages=1)
        self.assertFalse(result['complete_window'])
        self.assertEqual(len(result['pages']), 1)

    def test_no_redirects_and_official_host_only(self):
        self.server.scenario = 'redirect'
        with self.assertRaisesRegex(TossPlaceError, 'redirect_disallowed'):
            self.collect()
        self.assertEqual(len(self.server.audit), 1)
        for url in ('http://open-api.tossplace.com', BASE_URL + '/', 'https://open-api.tossplace.com.evil.test'):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, 'official_host_required'):
                TossPlaceClient(ACCESS_KEY, SECRET_KEY, MERCHANT_REF, base_url=url)
        with self.assertRaisesRegex(ValueError, 'explicit_mock_loopback_required'):
            TossPlaceClient(ACCESS_KEY, SECRET_KEY, MERCHANT_REF, mode='mock_contract', base_url='http://127.0.0.1:1')

    def test_amount_datetime_and_json_boundaries(self):
        for value in [True, False, -1, 0.1, '10000', 9223372036854775808]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                amount(value)
        self.assertEqual(amount(9223372036854775807), '9223372036854775807')
        self.assertLess(stamp('2026-11-06T10:00:00Z'), stamp('2026-11-06T10:00:00.1Z'))
        with self.assertRaisesRegex(ValueError, 'timestamp_offset_required'):
            stamp('2026-11-06T10:00:00')
        for offset in ('+00:99', '+01:60', '+24:00'):
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                stamp('2026-11-06T22:00:00' + offset)
        with self.assertRaisesRegex(ValueError, 'duplicate_json_key'):
            json.loads('{"id":1,"id":2}', object_pairs_hook=unique_pairs)

    def test_personal_details_stay_in_private_raw_response(self):
        rows = copy.deepcopy(rows_for('normal'))
        for order in rows:
            order['orderer'] = {'name': 'MOCK PRIVATE CUSTOMER'}
            order['payments'][0]['cardDetails'] = {'cardNumber': 'MOCK PRIVATE CARD'}
        with patch('mock_toss_place.rows_for', return_value=rows):
            result = self.collect()
        encoded = json.dumps(result)
        self.assertNotIn('MOCK PRIVATE CUSTOMER', encoded)
        self.assertNotIn('MOCK PRIVATE CARD', encoded)
        self.assertTrue(any('MOCK PRIVATE CARD' in p.read_text(encoding='utf-8') for p in Path(self.directory.name).glob('*.json')))

    def test_old_sibling_payment_in_changed_order_remains_visible(self):
        rows = rows_for('normal')[:1]
        sibling = copy.deepcopy(rows[0]['payments'][0])
        sibling.update(id='OLD-SIBLING-001', createdAt='2026-11-01T09:00:00Z', updatedAt='2026-11-02T10:00:00Z')
        rows[0]['payments'].append(sibling)
        with patch('mock_toss_place.rows_for', return_value=rows):
            result = self.collect()
        self.assertTrue(result['complete_window'])
        self.assertEqual(len(result['payments']), 2)
        self.assertEqual(result['payments'][1]['payment_id'], 'OLD-SIBLING-001')

    def test_the_connection_check_reads_only_the_store_and_the_api_version(self):
        self.client.merchant()
        self.assertEqual(self.client.api_version(), {'version': OPENAPI_VERSION, 'fields': ['version']})
        self.assertEqual([(row['method'], row['path']) for row in self.server.audit],
                         [('GET', '/api-public/openapi/v1/merchants/' + MERCHANT_REF), ('GET', '/api-public/openapi/v1/version')])

    def test_the_connection_check_names_a_wrong_store_and_refused_keys(self):
        with patch.object(TossPlaceClient, '_get', return_value=({'id': int(MERCHANT_REF) + 1}, {'raw_ref': 'raw/x.json'})):
            with self.assertRaisesRegex(TossPlaceError, 'merchant_binding_mismatch'):
                self.client.merchant()
        self.client.merchant_ref = str(int(MERCHANT_REF) + 1)   # a number the provider does not know
        with self.assertRaises(TossPlaceError) as unknown:
            self.client.merchant()
        self.assertEqual((unknown.exception.code, unknown.exception.status), ('provider_request_rejected', 404))
        self.client.merchant_ref = MERCHANT_REF
        self.server.scenario = 'auth_failure'
        with self.assertRaisesRegex(TossPlaceError, 'auth_error'):
            self.client.merchant()
        with self.assertRaisesRegex(TossPlaceError, 'auth_error'):
            self.client.api_version()

    def test_an_api_version_in_a_shape_nobody_planned_for_gives_no_version_and_no_value(self):
        for body in ({'unexpected': 'x' * 10, 'nested': {'a': 1}}, ['a'], 'a text with blanks!', {'version': {'no': 'text'}}, {'version': 'x' * 80}):
            with patch.object(TossPlaceClient, '_get', return_value=(body, {})):
                answer = self.client.api_version()
            self.assertIsNone(answer['version'])
            self.assertTrue(set(answer['fields']) <= {'unexpected', 'nested', 'version'})
        with patch.object(TossPlaceClient, '_get', return_value=({'김철수': 1, 'ok': 2, 'a-b': 3, 'x' * 41: 4}, {})):
            self.assertEqual(self.client.api_version(), {'version': None, 'fields': ['ok']})
        with patch.object(TossPlaceClient, '_get', return_value=('2026-11-01', {})):
            self.assertEqual(self.client.api_version(), {'version': '2026-11-01', 'fields': []})


if __name__ == '__main__':
    unittest.main()
