"""The worker that brings one business day of POS orders into Odoo. No Odoo and no model is needed.

The provider is the mock store over HTTP or a stand-in with fixed envelopes; the Odoo side is a stand-in that records the
route calls and answers the way the routes do."""

from pathlib import Path
import tempfile
import threading
import unittest

from mock_toss_place import ACCESS_KEY, MERCHANT_REF, SECRET_KEY, MockTossServer
from pos_contract import ProviderError
from sync_pos_sales import day_window, sync_day, sync_window
from toss_place import CATALOG_CONTRACT_VERSION, ORDERS_CONTRACT_VERSION, TossPlaceClient, TossPlaceError

CONNECTION = 'connection-1'
DAY = '2026-11-06'              # the mock orders were created at 09:00 UTC on this day, which is 18:00 in Seoul


class FakeService:
    """Answers like the POS sales routes and keeps every call."""

    def __init__(self, *, mode='mock_contract', timezone='Asia/Seoul', project=None, is_match=False):
        self.mode, self.timezone, self.is_match = mode, timezone, is_match
        self.project_answers = list(project or [{'projected': [], 'failed': [], 'remaining_ready': 0}])
        self.calls = []

    def pos(self, reference, command, body=None, key=None):
        self.calls.append((command, body or {}, key))
        if command == 'read':
            return {'connection_ref': reference, 'source_mode': self.mode, 'timezone': self.timezone}
        if command == 'ingest_catalog':
            return {'sync_ref': 'catalog-sync', 'kind': 'catalog', 'complete': body['envelope']['complete']}
        if command == 'ingest_orders':
            return {'sync_ref': 'orders-sync', 'kind': 'orders', 'complete': body['envelope']['complete_window']}
        if command == 'project':
            return self.project_answers.pop(0)
        if command == 'reconcile':
            return {'reconcile_ref': 'job-1', 'business_date': body['business_date'], 'is_match': self.is_match,
                    'difference_codes': [] if self.is_match else ['not_projected']}
        raise AssertionError('unexpected command ' + command)

    def ops(self, kind, reference, action, body=None, key=None):
        self.calls.append((kind + '.' + action, body or {}, key))
        return {'state': 'auth_failed'}

    def commands(self):
        return [command for command, _body, _key in self.calls]

    def body(self, command):
        return next(body for name, body, _key in self.calls if name == command)


class FakeSource:
    """A provider client with fixed answers."""

    mode = 'mock_contract'

    def __init__(self, *, orders_complete=True, catalog_complete=True, error=None):
        self.orders_complete, self.catalog_complete, self.error = orders_complete, catalog_complete, error
        self.windows = []

    def collect_catalog(self, **_options):
        if self.error:
            raise self.error
        return {'catalog_ref': 'catalog-ref', 'items': [], 'complete': self.catalog_complete}

    def collect_orders(self, window_from, window_to, **_options):
        self.windows.append((window_from, window_to))
        return {'sync_ref': 'sync-ref', 'orders': [], 'complete_window': self.orders_complete,
                'window': {'from': window_from, 'to': window_to}}


class TestDayWindow(unittest.TestCase):
    def test_a_business_day_is_midnight_to_midnight_in_the_store_timezone(self):
        self.assertEqual(day_window('2026-11-09', 'Asia/Seoul'), ('2026-11-08T15:00:00Z', '2026-11-09T15:00:00Z'))
        self.assertEqual(day_window('2026-11-09', 'UTC'), ('2026-11-09T00:00:00Z', '2026-11-10T00:00:00Z'))

    def test_a_day_on_which_the_clock_changes_is_not_24_hours_long(self):
        # New York leaves summer time on 2026-11-01, so that day has 25 hours.
        self.assertEqual(day_window('2026-11-01', 'America/New_York'), ('2026-11-01T04:00:00Z', '2026-11-02T05:00:00Z'))

    def test_a_text_that_is_not_a_date_or_a_timezone_is_refused(self):
        for day, zone in (('2026-13-01', 'Asia/Seoul'), ('20261109', 'Asia/Seoul'), (None, 'Asia/Seoul'), ('2026-11-09', 'Mars/Base')):
            with self.subTest(day=day, zone=zone), self.assertRaises(ValueError):
                day_window(day, zone)


class TestSyncWithTheMockStore(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='smb-pos-sales-sync-')
        self.addCleanup(self.directory.cleanup)

    def source(self, scenario='retail'):
        server = MockTossServer(('127.0.0.1', 0), scenario=scenario)
        threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True).start()
        client = TossPlaceClient(ACCESS_KEY, SECRET_KEY, MERCHANT_REF, mode='mock_contract', base_url='http://127.0.0.1:%d' % server.server_port,
                                 raw_directory=Path(self.directory.name), allowed_mock_ports=(server.server_port,))
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(client.close)
        return client

    def test_one_day_is_collected_posted_projected_and_reconciled_in_that_order(self):
        service = FakeService(project=[{'projected': ['MOCK-RETAIL-001', 'MOCK-RETAIL-002'], 'failed': [], 'remaining_ready': 0}])
        result = sync_day(service, self.source(), CONNECTION, DAY, page_size=3)
        self.assertEqual(service.commands(), ['read', 'ingest_catalog', 'ingest_orders', 'project', 'reconcile'])
        catalog, orders = service.body('ingest_catalog')['envelope'], service.body('ingest_orders')['envelope']
        self.assertEqual((catalog['contract_version'], len(catalog['items']), catalog['complete']), (CATALOG_CONTRACT_VERSION, 4, True))
        self.assertEqual((orders['contract_version'], len(orders['orders']), orders['complete_window']), (ORDERS_CONTRACT_VERSION, 4, True))
        self.assertEqual(result['window'], {'from': '2026-11-05T15:00:00Z', 'to': '2026-11-06T15:00:00Z'})
        # The provider client writes the same two moments with microseconds.
        self.assertEqual(orders['window'], {'from': '2026-11-05T15:00:00.000000Z', 'to': '2026-11-06T15:00:00.000000Z'})
        # The idempotency key of an ingest is the reference of its envelope, so a repeated post is the same request.
        keys = {command: key for command, _body, key in service.calls}
        self.assertEqual((keys['ingest_catalog'], keys['ingest_orders']), (catalog['catalog_ref'], orders['sync_ref']))
        self.assertEqual(service.body('reconcile'), {'business_date': DAY})
        self.assertEqual((result['outcome'], result['projection']['projected']), ('needs_review', ['MOCK-RETAIL-001', 'MOCK-RETAIL-002']))
        self.assertEqual(result['reconciliation']['reconcile_ref'], 'job-1')

    def test_a_provider_that_refuses_the_keys_is_reported_and_nothing_is_posted(self):
        service = FakeService()
        result = sync_day(service, self.source('auth_failure'), CONNECTION, DAY)
        self.assertEqual(service.commands(), ['read', 'connections.failure'])
        self.assertEqual(service.body('connections.failure'), {'code': 'authentication_failed'})
        self.assertEqual((result['outcome'], result['provider_error']['http_status']), ('failed', 401))


class TestSyncDecisions(unittest.TestCase):
    def test_a_day_that_matches_is_reported_as_matched(self):
        result = sync_day(FakeService(is_match=True), FakeSource(), CONNECTION, DAY)
        self.assertEqual(result['outcome'], 'matched')

    def test_projection_is_asked_again_while_it_makes_progress(self):
        failed = [{'order_id': 'D', 'code': 'projection_amount_mismatch'}]
        service = FakeService(project=[{'projected': ['A', 'B'], 'failed': [], 'remaining_ready': 3},
                                       {'projected': ['C'], 'failed': failed, 'remaining_ready': 2},
                                       {'projected': [], 'failed': failed, 'remaining_ready': 2}])
        result = sync_day(service, FakeSource(), CONNECTION, DAY, project_limit=2)
        self.assertEqual(service.commands().count('project'), 3)
        self.assertEqual(service.body('project'), {'limit': 2})
        self.assertEqual(result['projection'], {'projected': ['A', 'B', 'C'], 'failed': failed, 'remaining_ready': 2})

    def test_projection_stops_after_the_given_number_of_rounds(self):
        endless = [{'projected': ['X%d' % index], 'failed': [], 'remaining_ready': 9} for index in range(10)]
        service = FakeService(project=endless)
        sync_day(service, FakeSource(), CONNECTION, DAY, max_rounds=4)
        self.assertEqual(service.commands().count('project'), 4)

    def test_an_incomplete_order_collection_is_posted_but_not_projected_or_reconciled(self):
        service = FakeService()
        result = sync_day(service, FakeSource(orders_complete=False), CONNECTION, DAY)
        self.assertEqual(service.commands(), ['read', 'ingest_catalog', 'ingest_orders'])
        self.assertEqual(result['outcome'], 'incomplete')
        self.assertNotIn('reconciliation', result)

    def test_an_incomplete_catalog_does_not_stop_the_orders(self):
        service = FakeService()
        result = sync_day(service, FakeSource(catalog_complete=False), CONNECTION, DAY)
        self.assertEqual(service.commands(), ['read', 'ingest_catalog', 'ingest_orders', 'project', 'reconcile'])
        self.assertEqual((result['catalog']['complete'], result['outcome']), (False, 'needs_review'))

    def test_a_transport_failure_is_reported_as_such(self):
        service = FakeService()
        result = sync_day(service, FakeSource(error=TossPlaceError('provider_unavailable', status=503)), CONNECTION, DAY)
        self.assertEqual(service.body('connections.failure'), {'code': 'transport_failed'})
        self.assertEqual(result['outcome'], 'failed')

    def test_a_connection_of_another_source_mode_is_not_served(self):
        service, source = FakeService(mode='live_readonly'), FakeSource()
        with self.assertRaises(ValueError) as caught:
            sync_day(service, source, CONNECTION, DAY)
        self.assertEqual(str(caught.exception), 'source_mode_mismatch')
        self.assertEqual((service.commands(), source.windows), (['read'], []))

    def test_an_error_of_any_provider_adapter_is_reported_like_the_one_of_the_first(self):
        for error, code in ((ProviderError('auth_error', status=403), 'authentication_failed'), (ProviderError('transport_unavailable'), 'transport_failed')):
            with self.subTest(code=code):
                service = FakeService()
                result = sync_day(service, FakeSource(error=error), CONNECTION, DAY)
                self.assertEqual((service.body('connections.failure'), result['outcome']), ({'code': code}, 'failed'))


WINDOW = {'from': '2026-11-06T00:00:00Z', 'to': '2026-11-06T09:10:00Z'}


class TestSyncWindow(unittest.TestCase):
    """One collection of the running business day: what the server said to read is read, posted and turned into sales.
    The day is not reconciled here; that belongs to its close."""

    def test_the_window_the_server_named_is_collected_posted_and_projected(self):
        service, source = FakeService(project=[{'projected': ['A'], 'failed': [], 'remaining_ready': 0}]), FakeSource()
        result = sync_window(service, source, CONNECTION, WINDOW, catalog=True)
        self.assertEqual(service.commands(), ['ingest_catalog', 'ingest_orders', 'project'])
        self.assertEqual(source.windows, [(WINDOW['from'], WINDOW['to'])])
        self.assertEqual((result['outcome'], result['window'], result['projection']['projected']), ('collected', WINDOW, ['A']))
        keys = {command: key for command, _body, key in service.calls}
        self.assertEqual((keys['ingest_catalog'], keys['ingest_orders']), ('catalog-ref', 'sync-ref'))

    def test_the_catalog_is_read_only_when_the_server_asks_for_it(self):
        service = FakeService()
        sync_window(service, FakeSource(), CONNECTION, WINDOW, catalog=False)
        self.assertEqual(service.commands(), ['ingest_orders', 'project'])

    def test_an_incomplete_collection_is_posted_and_not_turned_into_sales(self):
        service = FakeService()
        result = sync_window(service, FakeSource(orders_complete=False), CONNECTION, WINDOW, catalog=False)
        self.assertEqual((service.commands(), result['outcome']), (['ingest_orders'], 'incomplete'))

    def test_a_provider_failure_is_reported_to_the_server_and_nothing_is_posted(self):
        for error, code in ((ProviderError('auth_error', status=401), 'authentication_failed'),
                            (ProviderError('provider_unavailable', status=503), 'transport_failed'),
                            (ProviderError('transport_unavailable'), 'transport_failed')):
            with self.subTest(code=code):
                service = FakeService()
                result = sync_window(service, FakeSource(error=error), CONNECTION, WINDOW, catalog=True)
                self.assertEqual(service.commands(), ['connections.failure'])
                self.assertEqual((service.body('connections.failure'), result['outcome'], result['provider_error']['code']),
                                 ({'code': code}, 'failed', error.code))

    def test_with_nothing_new_to_read_only_a_missing_catalog_is_collected(self):
        service, source = FakeService(), FakeSource()
        result = sync_window(service, source, CONNECTION, None, catalog=True)
        self.assertEqual((service.commands(), source.windows, result['outcome']), (['ingest_catalog'], [], 'collected'))
        service = FakeService()
        result = sync_window(service, source, CONNECTION, None, catalog=False)
        self.assertEqual((service.commands(), result['outcome']), ([], 'nothing_to_read'))

    def test_the_day_is_never_reconciled_by_a_collection_of_a_part_of_it(self):
        service = FakeService(project=[{'projected': ['A'], 'failed': [], 'remaining_ready': 4}, {'projected': [], 'failed': [], 'remaining_ready': 4}])
        sync_window(service, FakeSource(), CONNECTION, WINDOW, catalog=True)
        self.assertNotIn('reconcile', service.commands())
        self.assertEqual(service.commands().count('project'), 2)


if __name__ == '__main__':
    unittest.main()
