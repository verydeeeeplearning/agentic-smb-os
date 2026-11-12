"""The common POS collection contract, and the tests every provider adapter has to pass.

``AdapterContract`` is the suite. A provider adapter is accepted when a test class that builds the adapter over a
controlled copy of its provider passes every test of it. The suite runs here for the Toss Place adapter and for the
sample second provider, whose raw data shares no field name with the first. No Odoo and no model is needed: what Odoo
accepts is decided by the pure rules of the sales module, which the suite calls directly.
"""

import copy
import json
from contextlib import contextmanager
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

import mock_toss_place
import pos_adapters
import pos_contract
import sample_pos
import toss_place
from pos_contract import ProviderError, rules
from toss_place import TossPlaceClient, TossPlaceError

WINDOW = (mock_toss_place.WINDOW_FROM, mock_toss_place.WINDOW_TO)


def page(index, count, total, terminal):
    return {'page_index': index, 'total_pages': total, 'raw_hash': '%064x' % index, 'raw_ref': 'raw/%d.json' % index,
            'received_at': '2026-11-06T12:00:00Z', 'item_count': count, 'terminal': terminal}


def order(index='001', **changes):
    snapshot = sample_pos.sale_snapshot(copy.deepcopy(sample_pos.fixture()['sales'][0]))
    snapshot.update(order_id='ORDER-' + index, **changes)
    return snapshot


def orders_envelope(orders=None, **changes):
    orders = [order()] if orders is None else orders
    envelope = pos_contract.orders_envelope(
        provider='sample_pos', merchant_ref='SHOP-77', mode='mock_contract', sync_ref=str(uuid4()), window_from=WINDOW[0],
        window_to=WINDOW[1], pages=[page(1, len(orders), 2, False), page(2, 0, 2, True)], orders=orders, quarantines=[], observations=[])
    envelope.update(changes)
    return envelope


def catalog_envelope(items=None, **changes):
    items = [sample_pos.product_snapshot(copy.deepcopy(row)) for row in sample_pos.fixture()['products']] if items is None else items
    envelope = pos_contract.catalog_envelope(
        provider='sample_pos', merchant_ref='SHOP-77', mode='mock_contract', catalog_ref=str(uuid4()),
        pages=[page(1, len(items), 2, False), page(2, 0, 2, True)], items=items, quarantines=[], observations=[])
    envelope.update(changes)
    return envelope


def code_of(test, call):
    with test.assertRaises(rules.RuleError) as caught:
        call()
    return caught.exception.code


class TestContractNames(unittest.TestCase):
    def test_the_contracts_are_named_after_what_they_carry_not_after_a_provider(self):
        self.assertEqual((pos_contract.ORDERS_CONTRACT, pos_contract.CATALOG_CONTRACT), ('pos-orders@1', 'pos-catalog@1'))
        self.assertEqual((rules.ORDERS_CONTRACT, rules.CATALOG_CONTRACT), ('pos-orders@1', 'pos-catalog@1'))

    def test_the_contract_document_names_the_same_contracts_and_fields(self):
        document = json.loads((Path(__file__).parent / 'contracts' / 'pos-sales-contract.json').read_text(encoding='utf-8'))
        self.assertEqual(set(document['contracts']), {'pos-orders@1', 'pos-catalog@1'})
        orders, catalog = document['contracts']['pos-orders@1'], document['contracts']['pos-catalog@1']
        self.assertEqual(set(orders['envelope_fields']), set(rules.ORDER_ENVELOPE))
        self.assertEqual(set(catalog['envelope_fields']), set(rules.CATALOG_ENVELOPE))
        self.assertEqual(set(orders['order_fields']), set(rules.ORDER_KEYS))
        self.assertEqual(set(orders['line_fields']), set(rules.LINE_KEYS))
        self.assertEqual(set(catalog['item_fields']), set(rules.ITEM_KEYS))
        self.assertEqual(orders['order_states'], list(rules.ORDER_STATES))


class TestOrdersEnvelope(unittest.TestCase):
    def test_a_built_envelope_is_accepted_and_reported_complete(self):
        envelope = orders_envelope()
        self.assertEqual(set(envelope), set(rules.ORDER_ENVELOPE))
        self.assertTrue(rules.check_orders_envelope(envelope))
        self.assertEqual((envelope['provider'], envelope['contract_version']), ('sample_pos', 'pos-orders@1'))

    def test_the_envelope_is_checked_against_the_connection_it_is_posted_to(self):
        binding = {'provider': 'sample_pos', 'merchant_ref': 'SHOP-77', 'mode': 'mock_contract'}
        self.assertTrue(rules.check_orders_envelope(orders_envelope(), binding))
        for name, value in (('provider', 'toss_place'), ('merchant_ref', 'SHOP-78'), ('mode', 'live_readonly')):
            with self.subTest(field=name):
                self.assertEqual(code_of(self, lambda: rules.check_orders_envelope(orders_envelope(), dict(binding, **{name: value}))),
                                 'provider_envelope_mismatch')

    def test_an_envelope_outside_the_contract_is_refused(self):
        cases = {
            'no provider': (lambda e: e.pop('provider'), 'provider_envelope_mismatch'),
            'provider that is not an id': (lambda e: e.update(provider='Sample POS'), 'provider_envelope_mismatch'),
            'old provider-named contract': (lambda e: e.update(contract_version='toss-place-orders@1'), 'provider_envelope_mismatch'),
            'catalog contract': (lambda e: e.update(contract_version='pos-catalog@1'), 'provider_envelope_mismatch'),
            'unknown mode': (lambda e: e.update(mode='production'), 'provider_envelope_mismatch'),
            'extra field': (lambda e: e.update(note='x'), 'provider_envelope_mismatch'),
            'reference': (lambda e: e.update(sync_ref='not a reference'), 'invalid_identifier'),
            'completed time': (lambda e: e.update(completed_at='2026-11-06 12:00:00'), 'invalid_provider_time'),
            'no page': (lambda e: e.update(pages=[]), 'provider_window_bound'),
            'page numbering': (lambda e: e['pages'][1].update(page_index=3), 'invalid_provider_page'),
            'page path escape': (lambda e: e['pages'][0].update(raw_ref='../secret.json'), 'invalid_provider_page'),
            'flag that is not a boolean': (lambda e: e.update(complete_window=1), 'invalid_provider_completeness'),
            'window backwards': (lambda e: e['window'].update({'from': e['window']['to']}), 'invalid_provider_window'),
            'window longer than 31 days': (lambda e: e['window'].update({'from': '2026-10-01T00:00:00Z'}), 'invalid_provider_window'),
            'orders not a list': (lambda e: e.update(orders={}), 'provider_window_bound'),
            'personal field': (lambda e: e['orders'][0].update(orderer={'name': 'MOCK PRIVATE'}), 'invalid_provider_order'),
            'order time without offset': (lambda e: e['orders'][0].update(updated_at='2026-11-06T10:00:00'), 'invalid_provider_time'),
            'order time after the end of the calendar in UTC': (lambda e: e['orders'][0].update(updated_at='9999-12-31T23:59:59-01:00'),
                                                                 'invalid_provider_time'),
            'order time before the start of the calendar in UTC': (lambda e: e['orders'][0].update(updated_at='0001-01-01T00:00:00+01:00'),
                                                                   'invalid_provider_time'),
            'updated before created': (lambda e: e['orders'][0].update(updated_at='2020-01-01T00:00:00Z'), 'provider_order_scope'),
            'repeated order': (lambda e: e['orders'].append(copy.deepcopy(e['orders'][0])), 'provider_order_scope'),
        }
        for name, (mutate, expected) in cases.items():
            with self.subTest(case=name):
                envelope = orders_envelope()
                mutate(envelope)
                self.assertEqual(code_of(self, lambda: rules.check_orders_envelope(envelope)), expected)

    def test_an_envelope_is_incomplete_without_a_terminal_empty_page_or_with_a_quarantine(self):
        self.assertFalse(rules.check_orders_envelope(orders_envelope(pages=[page(1, 1, 1, False)])))
        self.assertFalse(rules.check_orders_envelope(orders_envelope(pages=[page(1, 1, 2, True), page(2, 0, 2, True)])))
        self.assertFalse(rules.check_orders_envelope(orders_envelope(quarantines=[{'kind': 'invalid_order_snapshot'}])))
        self.assertFalse(rules.check_orders_envelope(orders_envelope(complete_window=False)))

    def test_an_orders_envelope_is_complete_when_its_last_page_holds_orders_and_says_it_is_the_last(self):
        # A provider that pages by cursor ends with the page that has no next cursor, not with an empty page.
        self.assertTrue(rules.check_orders_envelope(orders_envelope(pages=[page(1, 1, 1, True)])))
        self.assertTrue(rules.check_orders_envelope(orders_envelope(pages=[page(1, 1, 2, False), page(2, 1, 2, True)])))
        self.assertFalse(rules.check_orders_envelope(orders_envelope(pages=[page(1, 1, 2, False), page(2, 1, 2, False)])))
        self.assertFalse(rules.check_orders_envelope(orders_envelope(pages=[page(1, 1, 2, True), page(2, 1, 2, True)])))


class TestCatalogEnvelope(unittest.TestCase):
    def test_a_catalog_envelope_still_needs_an_empty_last_page(self):
        self.assertFalse(rules.check_catalog_envelope(catalog_envelope(pages=[page(1, 3, 1, True)])))
        self.assertTrue(rules.check_catalog_envelope(catalog_envelope(pages=[page(1, 3, 2, False), page(2, 0, 2, True)])))

    def test_a_built_envelope_is_accepted_and_reported_complete(self):
        envelope = catalog_envelope()
        self.assertEqual(set(envelope), set(rules.CATALOG_ENVELOPE))
        self.assertTrue(rules.check_catalog_envelope(envelope, {'provider': 'sample_pos', 'merchant_ref': 'SHOP-77', 'mode': 'mock_contract'}))

    def test_an_envelope_outside_the_contract_is_refused(self):
        cases = {
            'no provider': (lambda e: e.pop('provider'), 'provider_envelope_mismatch'),
            'orders contract': (lambda e: e.update(contract_version='pos-orders@1'), 'provider_envelope_mismatch'),
            'old provider-named contract': (lambda e: e.update(contract_version='toss-place-catalog@1'), 'provider_envelope_mismatch'),
            'unknown item state': (lambda e: e['items'][0].update(state='UNDEFINED'), 'invalid_provider_item'),
            'repeated item': (lambda e: e['items'].append(copy.deepcopy(e['items'][0])), 'provider_item_scope'),
            'item time': (lambda e: e['items'][0].update(updated_at='yesterday'), 'invalid_provider_time'),
            'items not a list': (lambda e: e.update(items=None), 'provider_window_bound'),
        }
        for name, (mutate, expected) in cases.items():
            with self.subTest(case=name):
                envelope = catalog_envelope()
                mutate(envelope)
                self.assertEqual(code_of(self, lambda: rules.check_catalog_envelope(envelope)), expected)

    def test_another_connection_is_refused(self):
        binding = {'provider': 'toss_place', 'merchant_ref': 'SHOP-77', 'mode': 'mock_contract'}
        self.assertEqual(code_of(self, lambda: rules.check_catalog_envelope(catalog_envelope(), binding)), 'provider_envelope_mismatch')


class TestTimestamps(unittest.TestCase):
    def test_a_time_that_cannot_be_read_is_always_the_same_code(self):
        for value in ('yesterday', '2026-13-01T00:00:00Z', '2026-11-10T24:00:00Z', '2026-02-30T00:00:00Z', ' 2026-11-10T00:00:00Z',
                      '2026-11-10T00:00:00Z\n', '0000-01-01T00:00:00Z', '2026-11-10T00:00:00z', '2026-11-10T00:00:00+9:00', '', 5, None):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, r'^invalid_timestamp$'):
                pos_contract.stamp(value)

    def test_a_time_with_no_utc_time_is_refused_and_not_an_overflow(self):
        # The text is a time, but the instant is outside the calendar once it is written in UTC.
        for value in ('9999-12-31T23:59:59-01:00', '0001-01-01T00:00:00+01:00'):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, r'^invalid_timestamp$'):
                pos_contract.stamp(value)
            with self.subTest(window=value), self.assertRaisesRegex(ValueError, r'^invalid_timestamp$'):
                pos_contract.window(value, '9999-12-31T23:59:59Z')

    def test_a_reference_that_is_not_a_uuid_is_always_the_same_code(self):
        for value in ('not-a-uuid', 123, '{12345678-1234-5678-1234-567812345678}', '12345678123456781234567812345678', str(uuid4()).upper()):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, r'^invalid_sync_ref$'):
                pos_contract.reference(value)
        reference = str(uuid4())
        self.assertEqual(pos_contract.reference(reference), reference)


class TestValidBarcode(unittest.TestCase):
    def test_no_barcode_or_a_text_of_the_shape_the_catalog_contract_allows(self):
        for value in (None, '8801234567890', 'AB-12', 'a' * 64):
            self.assertTrue(pos_contract.valid_barcode(value), value)
        for value in ('', ' 123', '12 3', '가나다', 'a' * 65, 8801234567890, ['1'], True):
            self.assertFalse(pos_contract.valid_barcode(value), value)

    def test_both_adapters_refuse_an_item_with_a_barcode_that_does_not_fit(self):
        toss = {'state': 'ACTIVE', 'enabled': True, 'price': {'priceType': 'FIXED', 'barcode': 'not a barcode'}}
        with self.assertRaisesRegex(ValueError, 'unsupported_item'):
            toss_place.item_snapshot(toss)
        product = {'visible': True, 'ean': 'not a barcode'}
        with self.assertRaisesRegex(ValueError, 'invalid_product'):
            sample_pos.product_snapshot(product)


class AdapterContract:
    """What every provider adapter must do. A subclass says how to build the adapter and how to disturb its provider."""

    provider = None        # the id the adapter is registered under
    merchant_ref = None    # the store of the controlled provider
    codes = frozenset()    # every product code the controlled provider sells
    counts = (0, 0)        # how many orders and catalog items the controlled provider holds in WINDOW

    def adapter(self):
        """A new adapter over the controlled provider, closed when the test ends."""
        raise NotImplementedError

    def spoiled_order(self):
        """A context in which one order of the provider has a value the contract does not allow."""
        raise NotImplementedError

    def private_order(self, marker):
        """A context in which one order of the provider carries ``marker`` in its personal and free-text fields."""
        raise NotImplementedError

    def refused_credentials(self):
        """A context in which the provider refuses the credentials of the adapter."""
        raise NotImplementedError

    def secrets(self):
        """The credential values the adapter was built with."""
        raise NotImplementedError

    # --- the tests ---------------------------------------------------------------------------------------------------------

    def binding(self):
        return {'provider': self.provider, 'merchant_ref': self.merchant_ref, 'mode': 'mock_contract'}

    def collect_orders(self, **options):
        return self.adapter().collect_orders(*WINDOW, **options)

    def test_the_adapter_names_its_provider_store_and_mode(self):
        adapter = self.adapter()
        self.assertEqual((adapter.provider, adapter.merchant_ref, adapter.mode), (self.provider, self.merchant_ref, 'mock_contract'))

    def test_the_adapter_is_built_from_the_registered_builder_of_its_provider(self):
        self.assertIn(self.provider, pos_adapters.BUILDERS)
        self.assertIsInstance(self.adapter(), pos_adapters.ADAPTER_TYPES[self.provider])

    def test_orders_come_in_the_common_contract_and_pass_the_server_rules(self):
        envelope = self.collect_orders(page_size=2)
        self.assertEqual((envelope['provider'], envelope['contract_version']), (self.provider, 'pos-orders@1'))
        self.assertTrue(rules.check_orders_envelope(envelope, self.binding()))
        self.assertEqual(len(envelope['orders']), self.counts[0])
        self.assertEqual(envelope['orders'], sorted(envelope['orders'], key=lambda row: row['order_id']))
        self.assertTrue(envelope['pages'][-1]['terminal'])
        self.assertEqual(envelope['pages'][-1]['item_count'], 0)

    def test_the_catalog_comes_in_the_common_contract_and_passes_the_server_rules(self):
        envelope = self.adapter().collect_catalog(page_size=2)
        self.assertEqual((envelope['provider'], envelope['contract_version']), (self.provider, 'pos-catalog@1'))
        self.assertTrue(rules.check_catalog_envelope(envelope, self.binding()))
        self.assertEqual(len(envelope['items']), self.counts[1])
        self.assertTrue(self.codes <= {item['code'] for item in envelope['items']})

    def test_a_completed_order_with_mapped_codes_is_ready_and_its_sale_adds_up_to_the_provider_total(self):
        orders = self.collect_orders()['orders']
        ready = [row for row in orders if rules.readiness(row, self.codes) == 'ready']
        self.assertTrue(ready)
        for row in ready:
            plan = rules.sale_plan(row, {code: index for index, code in enumerate(sorted(self.codes), 1)})
            self.assertEqual(str(plan['total_minor']), row['charge']['total_minor'])
        self.assertIn('cancelled', {rules.readiness(row, self.codes) for row in orders})

    def test_the_window_is_the_one_that_was_asked_for(self):
        envelope = self.collect_orders()
        self.assertEqual([rules.moment(envelope['window'][name]) for name in ('from', 'to')], [rules.moment(value) for value in WINDOW])
        with self.assertRaises(ValueError):
            self.adapter().collect_orders(WINDOW[1], WINDOW[0])

    def test_the_reference_of_a_collection_is_the_given_one_or_a_new_one(self):
        given = str(uuid4())
        self.assertEqual(self.collect_orders(sync_ref=given)['sync_ref'], given)
        self.assertNotEqual(self.collect_orders()['sync_ref'], self.collect_orders()['sync_ref'])
        with self.assertRaises(ValueError):
            self.collect_orders(sync_ref='not a reference')

    def test_the_same_provider_data_gives_the_same_snapshots(self):
        first, second = self.collect_orders(), self.collect_orders()
        self.assertEqual(first['orders'], second['orders'])
        self.assertEqual(self.adapter().collect_catalog()['items'], self.adapter().collect_catalog()['items'])

    def test_a_page_limit_gives_an_incomplete_window_not_an_error(self):
        envelope = self.collect_orders(page_size=1, max_pages=1)
        self.assertFalse(envelope['complete_window'])
        self.assertFalse(rules.check_orders_envelope(envelope, self.binding()))
        self.assertEqual(len(envelope['orders']), 1)

    def test_an_order_outside_the_contract_is_set_aside_and_the_window_stays_incomplete(self):
        with self.spoiled_order():
            envelope = self.collect_orders()
        self.assertFalse(envelope['complete_window'])
        self.assertEqual([row['kind'] for row in envelope['quarantines']], ['invalid_order_snapshot'])
        self.assertEqual(len(envelope['orders']), self.counts[0] - 1)
        self.assertFalse(rules.check_orders_envelope(envelope, self.binding()))  # still a well-formed envelope

    def test_personal_and_free_text_fields_do_not_leave_the_adapter(self):
        marker = 'MOCK PRIVATE ' + uuid4().hex
        with self.private_order(marker):
            envelope = self.collect_orders()
        self.assertEqual(len(envelope['orders']), self.counts[0])
        self.assertNotIn(marker, json.dumps(envelope, ensure_ascii=False))

    def test_credentials_are_not_part_of_what_is_collected(self):
        text = json.dumps([self.collect_orders(), self.adapter().collect_catalog()], ensure_ascii=False)
        for secret in self.secrets():
            self.assertNotIn(secret, text)

    def test_refused_credentials_are_reported_as_a_provider_error_that_names_the_cause(self):
        with self.refused_credentials():
            for collect in (lambda: self.collect_orders(), lambda: self.adapter().collect_catalog()):
                with self.assertRaises(ProviderError) as caught:
                    collect()
                self.assertEqual(caught.exception.code, 'auth_error')
                self.assertIn(caught.exception.status, (401, 403))
                self.assertEqual(caught.exception.payload()['code'], 'auth_error')


class TossPlaceAdapterContract(AdapterContract, unittest.TestCase):
    provider, merchant_ref = 'toss_place', mock_toss_place.MERCHANT_REF
    codes = frozenset({'SKU-WATER-500', 'SKU-RAMEN-01', 'SKU-UMBRELLA'})
    counts = (4, 4)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='smb-pos-contract-toss-')
        self.addCleanup(self.directory.cleanup)
        self.server = mock_toss_place.MockTossServer(('127.0.0.1', 0), scenario='retail')
        threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def adapter(self):
        adapter = pos_adapters.build('toss_place', mode='mock_contract', merchant_ref=self.merchant_ref,
                                     credentials={'access_key': mock_toss_place.ACCESS_KEY, 'secret_key': mock_toss_place.SECRET_KEY},
                                     raw_directory=Path(self.directory.name), mock={'port': self.server.server_port})
        self.addCleanup(adapter.close)
        return adapter

    def secrets(self):
        return (mock_toss_place.ACCESS_KEY, mock_toss_place.SECRET_KEY)

    @contextmanager
    def _rows(self, change):
        rows = mock_toss_place.rows_for('retail')
        change(rows)
        with patch('mock_toss_place.rows_for', return_value=rows):
            yield

    def spoiled_order(self):
        return self._rows(lambda rows: rows[1]['lineItems'][0].update(quantity=0))

    def private_order(self, marker):
        def change(rows):
            rows[0].update(orderer={'name': marker}, memo=marker)
            rows[0]['lineItems'][0]['memo'] = marker
            rows[0]['payments'][0]['cardDetails'] = {'cardNumber': marker}
        return self._rows(change)

    @contextmanager
    def refused_credentials(self):
        self.server.scenario = 'auth_failure'
        try:
            yield
        finally:
            self.server.scenario = 'retail'

    def test_the_adapter_is_the_toss_place_client_and_its_error_is_a_provider_error(self):
        self.assertIsInstance(self.adapter(), TossPlaceClient)
        self.assertTrue(issubclass(TossPlaceError, ProviderError))

    def test_the_payment_collection_keeps_its_own_contract_and_shape(self):
        result = self.adapter().collect(*WINDOW, page_size=2)
        self.assertEqual(result['contract_version'], 'toss-place-payments@1')
        self.assertEqual(set(result), {'sync_ref', 'merchant_ref', 'mode', 'contract_version', 'window', 'pages', 'payments',
                                       'completed_at', 'complete_window', 'quarantines', 'observations'})


class SamplePosAdapterContract(AdapterContract, unittest.TestCase):
    provider, merchant_ref = 'sample_pos', 'SHOP-77'
    codes = frozenset({'SKU-WATER-500', 'SKU-RAMEN-01', 'SKU-UMBRELLA'})
    counts = (4, 4)

    def setUp(self):
        self.feed = sample_pos.SampleFeed(sample_pos.fixture(), token='MOCK-SAMPLE-TOKEN')

    def adapter(self):
        return pos_adapters.build('sample_pos', mode='mock_contract', merchant_ref=self.merchant_ref,
                                  credentials={'token': 'MOCK-SAMPLE-TOKEN'}, raw_directory=None, mock={'feed': self.feed})

    def secrets(self):
        return ('MOCK-SAMPLE-TOKEN',)

    @contextmanager
    def _sales(self, change):
        kept = copy.deepcopy(self.feed.data)
        change(self.feed.data['sales'])
        try:
            yield
        finally:
            self.feed.data = kept

    def spoiled_order(self):
        return self._sales(lambda sales: sales[1]['rows'][0].update(qty=0))

    def private_order(self, marker):
        def change(sales):
            sales[0].update(buyer={'name': marker, 'phone': marker}, remark=marker)
            sales[0]['rows'][0]['remark'] = marker
        return self._sales(change)

    @contextmanager
    def refused_credentials(self):
        self.feed.token = 'ANOTHER-TOKEN'
        try:
            yield
        finally:
            self.feed.token = 'MOCK-SAMPLE-TOKEN'

    def test_the_raw_data_of_the_provider_shares_no_field_with_toss_place(self):
        sale, toss = sample_pos.fixture()['sales'][0], mock_toss_place.rows_for('retail')[0]
        self.assertFalse(set(sale) & set(toss))
        self.assertFalse(set(sale['rows'][0]) & set(toss['lineItems'][0]))

    def test_the_states_and_amounts_of_the_provider_are_translated(self):
        orders = {row['order_id']: row for row in self.collect_orders()['orders']}
        self.assertEqual([orders[key]['state'] for key in sorted(orders)], ['COMPLETED', 'COMPLETED', 'CANCELLED', 'OPENED'])
        first = orders[sorted(orders)[0]]
        self.assertEqual((first['charge']['list_minor'], first['charge']['total_minor'], first['lines'][0]['quantity']), ('3500', '3500', '2'))
        self.assertEqual(first['payments'], [{'payment_id': 'T-1001', 'status': 'APPROVED', 'amount_minor': '3500'}])

    def test_the_sample_provider_only_exists_as_a_controlled_copy(self):
        with self.assertRaises(ValueError):
            pos_adapters.build('sample_pos', mode='live_readonly', merchant_ref=self.merchant_ref, credentials={'token': 'x'},
                               raw_directory=None, mock={'feed': self.feed})


class TestBuilders(unittest.TestCase):
    def test_a_provider_without_an_adapter_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'provider_adapter_missing'):
            pos_adapters.build('unknown_pos', mode='mock_contract', merchant_ref='1', credentials={}, raw_directory=None)

    def test_the_credentials_must_be_exactly_the_fields_of_the_provider(self):
        for credentials in ({}, {'access_key': 'a'}, {'access_key': 'a', 'secret_key': 'b', 'token': 'c'}):
            with self.subTest(credentials=sorted(credentials)), self.assertRaisesRegex(ValueError, 'provider_credentials_required'):
                pos_adapters.build('toss_place', mode='mock_contract', merchant_ref=mock_toss_place.MERCHANT_REF,
                                   credentials=credentials, raw_directory=None, mock={'port': 8877})

    def test_every_builder_names_the_credential_fields_it_needs(self):
        self.assertEqual(pos_adapters.CREDENTIAL_FIELDS, {'toss_place': ('access_key', 'secret_key'), 'sample_pos': ('token',)})


if __name__ == '__main__':
    unittest.main()
