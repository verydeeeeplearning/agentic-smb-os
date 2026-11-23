"""The schedule service against an in-memory copy of the schedule routes.

The copy keeps the rules the Odoo model enforces: a target has one run that has not ended, a verified target is not due
again, a start of a target that is not due is refused, and a failed run leaves the target due for another attempt.
Collecting and executing are stand-ins; they have their own tests (test_sync_pos_sales.py, test_pack_worker.py)."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from smb_runtime import schedule_service as service
from smb_runtime import tenant_runtime

CLOSE = {'schedule_ref': 'sch-close', 'store_ref': 'store-1', 'workflow': 'POS 일 매출 마감', 'pack_id': 'pos.sales', 'version_ref': 'ver-1',
         'kind': 'business_day_close', 'target': '2026-11-09', 'prepare': 'pos_sales_day',
         'subject': {'connection_ref': 'conn-1', 'business_date': '2026-11-09'}, 'timezone': 'Asia/Seoul'}
NOTE = {'schedule_ref': 'sch-note', 'store_ref': 'store-1', 'workflow': '정산 메모', 'pack_id': 'sales.settlement', 'version_ref': 'ver-2',
        'kind': 'interval', 'target': '2026-11-10T08:10Z', 'prepare': None, 'subject': {'connection_ref': 'conn-2'}, 'timezone': 'Asia/Seoul'}


class FakeScheduleServer:
    def __init__(self, *items):
        self.items = {(item['schedule_ref'], item['target']): dict(item) for item in items}
        self.runs, self.calls, self.refuse_start = {}, [], set()  # runs: run_ref -> {'slot', 'status'}

    def log(self, event, **values):
        pass

    def _runs_of(self, slot):
        return [ref for ref, run in self.runs.items() if run['slot'] == slot]

    def _state(self, slot):
        """(the run that has not ended or None, the number of the next attempt), or None when the target needs no run."""
        refs = self._runs_of(slot)
        waiting = [ref for ref in refs if self.runs[ref]['status'] in ('pending', 'running')]
        if waiting:
            return waiting[-1], len(refs)
        if any(self.runs[ref]['status'] in ('verified', 'stopped') for ref in refs) or len(refs) >= 3:
            return None
        return None, len(refs) + 1

    def request(self, namespace, reference, action, body=None, key=None, role='worker'):
        self.calls.append((namespace, reference, action))
        if (namespace, reference, action) == ('schedules', 'due', 'list'):
            due = []
            for slot, item in self.items.items():
                state = self._state(slot)
                if state is not None:
                    due.append(dict(item, run_ref=state[0], attempt=state[1]))
            return {'due': due}
        if namespace == 'schedules' and action == 'start':
            slot = (reference, (body or {}).get('target'))
            state = self._state(slot) if slot in self.items else None
            if state is None or reference in self.refuse_start:
                raise RuntimeError('schedule_target_not_due')
            run_ref = state[0] or f'run-{len(self.runs) + 1}'
            self.runs.setdefault(run_ref, {'slot': slot, 'status': 'pending'})
            return {'run_ref': run_ref, 'status': self.runs[run_ref]['status']}
        raise AssertionError((namespace, reference, action))


class ServiceCase(unittest.TestCase):
    def setUp(self):
        self.server = FakeScheduleServer(CLOSE, NOTE)
        self.prepared, self.executed = [], []
        self.collection = {}  # target -> outcomes of the next collections, oldest first
        self.endings = {}  # run_ref -> how its execution ends; verified when missing

    def prepare(self, item):
        self.prepared.append((item['prepare'], item['subject']['connection_ref'], item['target']))
        queue = self.collection.get(item['target'], [])
        outcome = queue.pop(0) if queue else 'matched'
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def execute(self, run_ref):
        self.executed.append(run_ref)
        ending = self.endings.get(run_ref, 'verified')
        if isinstance(ending, BaseException):
            raise ending
        self.server.runs[run_ref]['status'] = ending
        return {'run_ref': run_ref, 'status': ending}

    def one_pass(self, lease=None):
        return service.run_due(self.server, prepare=self.prepare, execute=self.execute, lease=lease)

    def by_schedule(self, outcomes):
        return {item['schedule_ref']: item for item in outcomes}


class RunDueTest(ServiceCase):
    def test_a_business_day_is_collected_then_started_then_executed(self):
        outcomes = self.by_schedule(self.one_pass())
        self.assertEqual(self.prepared, [('pos_sales_day', 'conn-1', '2026-11-09')])
        close = outcomes['sch-close']
        self.assertEqual((close['status'], close['prepare'], close['target'], close['workflow']), ('verified', 'matched', '2026-11-09', 'POS 일 매출 마감'))
        calls = [call for call in self.server.calls if call[1] == 'sch-close']
        self.assertEqual(calls, [('schedules', 'sch-close', 'start')])
        self.assertIn(close['run_ref'], self.executed)

    def test_a_schedule_without_a_preparation_is_started_and_executed_directly(self):
        note = self.by_schedule(self.one_pass())['sch-note']
        self.assertEqual((note['status'], note.get('prepare')), ('verified', None))
        self.assertNotIn(('pos_sales_day', 'conn-2', NOTE['target']), self.prepared)

    def test_a_day_whose_reconciliation_needs_review_is_still_closed(self):
        self.collection['2026-11-09'] = ['needs_review']
        close = self.by_schedule(self.one_pass())['sch-close']
        self.assertEqual((close['status'], close['prepare']), ('verified', 'needs_review'))

    def test_an_incomplete_collection_starts_no_run_for_that_day_and_is_tried_again_next_time(self):
        self.collection['2026-11-09'] = ['incomplete', 'matched']
        first = self.by_schedule(self.one_pass())
        self.assertEqual((first['sch-close']['status'], first['sch-close']['prepare']), ('waiting', 'incomplete'))
        self.assertNotIn(('schedules', 'sch-close', 'start'), self.server.calls)
        self.assertEqual(first['sch-note']['status'], 'verified')  # the other schedule is not held up
        second = self.by_schedule(self.one_pass())
        self.assertEqual(second['sch-close']['status'], 'verified')
        self.assertEqual(len(self.prepared), 2)

    def test_a_collection_that_fails_or_raises_starts_no_run(self):
        self.collection['2026-11-09'] = ['failed', RuntimeError('provider unreachable')]
        self.assertEqual(self.by_schedule(self.one_pass())['sch-close']['status'], 'waiting')
        errored = self.by_schedule(self.one_pass())['sch-close']
        self.assertEqual((errored['status'], errored['error']), ('error', 'provider unreachable'))
        self.assertNotIn(('schedules', 'sch-close', 'start'), self.server.calls)

    def test_a_preparation_the_service_does_not_know_starts_no_run(self):
        self.server.items[('sch-close', '2026-11-09')]['prepare'] = 'send_everything'
        outcome = service.run_due(self.server, prepare=service.Preparations({}), execute=self.execute)
        close = self.by_schedule(outcome)['sch-close']
        self.assertEqual((close['status'], close['error']), ('error', 'preparation_unsupported'))
        self.assertNotIn(('schedules', 'sch-close', 'start'), self.server.calls)

    def test_a_second_pass_after_everything_was_verified_does_nothing(self):
        self.one_pass()
        runs, prepared = dict(self.server.runs), list(self.prepared)
        self.assertEqual(self.one_pass(), [])
        self.assertEqual((self.server.runs, self.prepared), (runs, prepared))

    def test_a_run_that_has_not_ended_is_executed_again_without_a_new_start_or_a_new_collection(self):
        self.endings['run-1'] = 'running'  # the worker stopped half way
        self.server.items.pop(('sch-note', NOTE['target']))
        first = self.one_pass()
        self.assertEqual(first[0]['status'], 'running')
        self.endings.clear()
        self.server.calls.clear()
        second = self.one_pass()
        self.assertEqual((second[0]['status'], second[0]['run_ref']), ('verified', 'run-1'))
        self.assertEqual(self.server.calls, [('schedules', 'due', 'list')])
        self.assertEqual((len(self.prepared), self.executed), (1, ['run-1', 'run-1']))

    def test_a_failed_run_is_followed_by_a_new_attempt_with_a_new_collection(self):
        self.endings['run-1'] = 'failed'
        self.server.items.pop(('sch-note', NOTE['target']))
        self.assertEqual(self.one_pass()[0]['status'], 'failed')
        again = self.one_pass()
        self.assertEqual((again[0]['status'], again[0]['run_ref'], again[0]['attempt']), ('verified', 'run-2', 2))
        self.assertEqual(len(self.prepared), 2)

    def test_an_execution_that_raises_is_reported_and_the_next_schedule_still_runs(self):
        self.endings['run-1'] = RuntimeError('model gateway refused the call')
        outcomes = self.by_schedule(self.one_pass())
        self.assertEqual((outcomes['sch-close']['status'], outcomes['sch-close']['error']), ('error', 'model gateway refused the call'))
        self.assertEqual(outcomes['sch-note']['status'], 'verified')

    def test_a_start_the_server_refuses_is_reported_and_the_next_schedule_still_runs(self):
        self.server.refuse_start.add('sch-close')
        outcomes = self.by_schedule(self.one_pass())
        self.assertEqual((outcomes['sch-close']['status'], outcomes['sch-close']['error']), ('error', 'schedule_target_not_due'))
        self.assertEqual(outcomes['sch-note']['status'], 'verified')

    def test_the_start_carries_a_key_that_names_the_schedule_the_target_and_the_attempt(self):
        seen = []
        original = self.server.request

        def request(namespace, reference, action, body=None, key=None, role='worker'):
            seen.append((action, key, role))
            return original(namespace, reference, action, body, key, role)
        self.server.request = request
        self.one_pass()
        self.assertIn(('start', 'sch-close:2026-11-09:1', 'worker'), seen)
        self.assertIn(('start', 'sch-note:2026-11-10T08:10Z:1', 'worker'), seen)


class LeaseTest(ServiceCase):
    class Lease:
        def __init__(self, lost_after):
            self.checks, self.lost_after = 0, lost_after

        def execute(self, statement):
            self.checks += 1
            if self.checks > self.lost_after:
                raise RuntimeError('lease_lost')

    def test_the_lease_is_checked_before_each_target(self):
        lease = self.Lease(lost_after=10)
        self.one_pass(lease)
        self.assertEqual(lease.checks, 2)

    def test_once_the_lease_is_lost_nothing_new_is_collected_or_started(self):
        with self.assertRaisesRegex(RuntimeError, 'lease_lost'):
            self.one_pass(self.Lease(lost_after=1))
        self.assertEqual((len(self.prepared), len(self.executed)), (1, 1))
        self.assertEqual(len([call for call in self.server.calls if call[2] == 'start']), 1)

    def test_a_lease_lost_before_the_first_target_does_nothing_at_all(self):
        with self.assertRaisesRegex(RuntimeError, 'lease_lost'):
            self.one_pass(self.Lease(lost_after=0))
        self.assertEqual((self.prepared, self.executed), ([], []))


class ErrorTextTest(unittest.TestCase):
    def test_an_error_is_reported_with_at_most_200_characters_and_never_empty(self):
        self.assertEqual(service._error_text(ValueError('x' * 300)), 'x' * 200)
        self.assertEqual(service._error_text(RuntimeError()), 'RuntimeError')
        self.assertEqual(service._error_text(KeyError('missing')), "'missing'")


class PreparationsTest(unittest.TestCase):
    def test_the_pos_sales_day_collects_the_connection_and_the_business_day_of_the_target(self):
        seen = []

        def collect(connection_ref, business_date):
            seen.append((connection_ref, business_date))
            return {'outcome': 'matched'}
        preparations = service.Preparations({'pos_sales_day': collect})
        self.assertEqual(preparations(CLOSE), 'matched')
        self.assertEqual(seen, [('conn-1', '2026-11-09')])

    def test_an_unknown_name_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'preparation_unsupported'):
            service.Preparations({})(CLOSE)


class EntryPointTest(unittest.TestCase):
    """The service takes the lease of the schedule workload of its tenant and asks for the two roles it uses."""

    def served(self, settings, **options):
        from contextlib import contextmanager

        @contextmanager
        def serving(given, **keywords):
            self.keywords = keywords
            yield None if options.get('taken') else tenant_runtime.Served(dict(given, url='http://tenant.test'), options.get('lease'))
        return serving

    def test_one_pass_serves_the_tenant_under_the_schedule_workload(self):
        passes = []
        with patch.object(tenant_runtime, 'serving', self.served({})), \
                patch.object(service, 'collect_tenant', lambda settings, lease: passes.append('collect') or [{'status': 'collected'}]), \
                patch.object(service, 'run_tenant', lambda settings, lease: passes.append((settings['url'], lease)) or [{'status': 'verified'}]):
            result = service.serve({'assignment': {'tenant_id': 'cafe1'}})
        self.assertEqual((self.keywords['workload'], tuple(self.keywords['roles'])), ('pack-schedules', ('control_worker', 'operations_worker')))
        self.assertEqual((self.keywords['lock_key'], self.keywords['interrupt_on_loss'], self.keywords['plane']), ('smb-os:pack-schedules', True, None))
        # The running day is collected first, so a run that starts in the same pass sees what was just read.
        self.assertEqual(passes, ['collect', ('http://tenant.test', None)])
        self.assertEqual(result, {'status': 'served', 'collections': [{'status': 'collected'}], 'outcomes': [{'status': 'verified'}]})

    def test_a_collection_pass_that_fails_is_reported_and_the_schedules_still_run(self):
        def broken(settings, lease):
            raise RuntimeError('provider adapter could not be built')
        with patch.object(tenant_runtime, 'serving', self.served({})), patch.object(service, 'collect_tenant', broken), \
                patch.object(service, 'run_tenant', lambda settings, lease: [{'status': 'verified'}]):
            result = service.serve({'assignment': {'tenant_id': 'cafe1'}})
        self.assertEqual(result, {'status': 'served', 'collections': [{'status': 'error', 'error': 'provider adapter could not be built'}],
                                  'outcomes': [{'status': 'verified'}]})

    def test_a_tenant_another_service_already_serves_is_left_alone(self):
        with patch.object(tenant_runtime, 'serving', self.served({}, taken=True)), patch.object(service, 'run_tenant') as run_tenant, \
                patch.object(service, 'collect_tenant') as collect_tenant:
            result = service.serve({'assignment': {'tenant_id': 'cafe1'}})
        run_tenant.assert_not_called()
        collect_tenant.assert_not_called()
        self.assertEqual(result, {'status': 'already_served', 'collections': [], 'outcomes': []})

    def test_the_roles_can_be_narrowed_to_what_the_tenant_has(self):
        with patch.object(tenant_runtime, 'serving', self.served({})), patch.object(service, 'run_tenant', lambda settings, lease: []), \
                patch.object(service, 'collect_tenant', lambda settings, lease: []):
            service.serve({'assignment': {'tenant_id': 'cafe1'}}, roles=('control_worker',))
        self.assertEqual(tuple(self.keywords['roles']), ('control_worker',))

    def test_the_operator_collects_one_whole_business_day_under_the_same_workload_with_the_collecting_role_only(self):
        seen = []
        with patch.object(tenant_runtime, 'serving', self.served({})), \
                patch.object(service, 'day_of_tenant', lambda settings, connection, day: seen.append((settings['url'], connection, day)) or {'outcome': 'matched'}):
            result = service.collect_day({'assignment': {'tenant_id': 'cafe1'}}, 'conn-1', '2026-11-09')
        self.assertEqual((self.keywords['workload'], tuple(self.keywords['roles'])), ('pack-schedules', ('operations_worker',)))
        self.assertEqual((seen, result), ([('http://tenant.test', 'conn-1', '2026-11-09')], {'status': 'served', 'collection': {'outcome': 'matched'}}))
        with patch.object(tenant_runtime, 'serving', self.served({}, taken=True)), patch.object(service, 'day_of_tenant') as day_of_tenant:
            self.assertEqual(service.collect_day({'assignment': {'tenant_id': 'cafe1'}}, 'conn-1', '2026-11-09'), {'status': 'already_served'})
        day_of_tenant.assert_not_called()

    def test_the_settings_of_one_tenant_are_taken_from_a_cell_file_only_when_the_tenant_is_named(self):
        cell = {'cell': {'control_plane': {'pg_port': 54329}}, 'mock_providers': {'toss_place': {'port': 18877}}}
        self.assertEqual(service.settings_for_tenant(cell, 'cafe1'),
                         {'mock_providers': {'toss_place': {'port': 18877}}, 'assignment': {'tenant_id': 'cafe1', 'control_plane': {'pg_port': 54329}}})
        single = {'assignment': {'tenant_id': 'cafe1'}}
        self.assertEqual(service.settings_for_tenant(single, None), single)
        self.assertEqual(service.settings_for_tenant(single, 'cafe1'), single)
        for settings, tenant in ((cell, None), (single, 'shop2'), ({'url': 'http://127.0.0.1:8069'}, 'cafe1')):
            with self.subTest(tenant=tenant), self.assertRaises(SystemExit):
                service.settings_for_tenant(settings, tenant)

    def test_the_outcome_of_a_pass_is_printed_as_one_json_line(self):
        line = service.report({'status': 'served', 'outcomes': [{'status': 'verified', 'workflow': '마감'}]})
        self.assertEqual(json.loads(line), {'status': 'served', 'outcomes': [{'status': 'verified', 'workflow': '마감'}]})
        self.assertNotIn('\n', line)
        self.assertIn('마감', line)


DUE = [{'connection_ref': 'conn-1', 'store_ref': 'store-1', 'provider': 'toss_place', 'slot': '2026-11-10T08:10Z', 'every_minutes': 10,
        'timezone': 'Asia/Seoul'},
       {'connection_ref': 'conn-2', 'store_ref': 'store-2', 'provider': 'sample_pos', 'slot': '2026-11-10T08:00Z', 'every_minutes': 30,
        'timezone': 'Asia/Seoul'}]
WINDOW = {'from': '2026-11-09T15:00:00Z', 'to': '2026-11-10T08:12:00Z'}


class FakeSales:
    """Answers like the POS sales routes that serve the collection of the running business day."""

    def __init__(self, due=(), summaries=None):
        self.due, self.summaries = list(due), dict(summaries or {})
        self.calls, self.logged, self.refuse_begin, self.no_window = [], [], set(), set()

    def log(self, event, **values):
        self.logged.append((event, values))

    def pos(self, reference, command, body=None, key=None):
        self.calls.append((reference, command, body, key))
        if (reference, command) == ('due', 'list'):
            return {'due': list(self.due)}
        if command == 'collect_begin':
            if reference in self.refuse_begin:
                raise RuntimeError('collection_not_due')
            return {'connection_ref': reference, 'slot': body['slot'], 'window': None if reference in self.no_window else WINDOW,
                    'collect_catalog': reference == 'conn-1'}
        if command == 'read':
            return self.summaries[reference]
        raise AssertionError((reference, command))


class CollectionsTest(unittest.TestCase):
    """The running business day: the server says which connection is due and what to read; the service reads it once."""

    def setUp(self):
        self.sales, self.collected, self.results = FakeSales(DUE), [], {}

    def collect(self, connection_ref, window, catalog):
        self.collected.append((connection_ref, window, catalog))
        result = self.results.get(connection_ref, {'outcome': 'collected'})
        if isinstance(result, Exception):
            raise result
        return result

    def one_pass(self, lease=None):
        return service.run_collections(self.sales, self.collect, lease=lease)

    def test_every_due_connection_claims_its_slot_and_reads_what_the_server_names(self):
        outcomes = self.one_pass()
        begins = [(reference, body, key) for reference, command, body, key in self.sales.calls if command == 'collect_begin']
        self.assertEqual(begins, [('conn-1', {'slot': '2026-11-10T08:10Z'}, 'collect:conn-1:2026-11-10T08:10Z'),
                                  ('conn-2', {'slot': '2026-11-10T08:00Z'}, 'collect:conn-2:2026-11-10T08:00Z')])
        self.assertEqual(self.collected, [('conn-1', WINDOW, True), ('conn-2', WINDOW, False)])
        self.assertEqual([(item['connection_ref'], item['provider'], item['slot'], item['status'], item['window']) for item in outcomes],
                         [('conn-1', 'toss_place', '2026-11-10T08:10Z', 'collected', WINDOW),
                          ('conn-2', 'sample_pos', '2026-11-10T08:00Z', 'collected', WINDOW)])
        self.assertEqual([event for event, _values in self.sales.logged], ['collection.slot', 'collection.slot'])

    def test_a_failed_or_incomplete_collection_is_reported_as_it_ended_and_the_slot_is_not_tried_again_in_this_pass(self):
        self.results['conn-1'] = {'outcome': 'failed', 'provider_error': {'code': 'auth_error', 'http_status': 401}}
        self.results['conn-2'] = {'outcome': 'incomplete'}
        outcomes = self.one_pass()
        self.assertEqual([(item['status'], item.get('provider_error')) for item in outcomes],
                         [('failed', {'code': 'auth_error', 'http_status': 401}), ('incomplete', None)])
        self.assertEqual(len(self.collected), 2)

    def test_a_slot_the_server_does_not_give_is_not_collected_and_the_next_connection_still_runs(self):
        self.sales.refuse_begin.add('conn-1')
        outcomes = self.one_pass()
        self.assertEqual([(item['status'], item.get('error')) for item in outcomes], [('error', 'collection_not_due'), ('collected', None)])
        self.assertEqual(self.collected, [('conn-2', WINDOW, False)])

    def test_a_collection_that_raises_is_reported_without_stopping_the_pass(self):
        self.results['conn-1'] = ValueError('connector_credentials_missing')
        outcomes = self.one_pass()
        self.assertEqual([(item['status'], item.get('error')) for item in outcomes], [('error', 'connector_credentials_missing'), ('collected', None)])

    def test_nothing_due_asks_for_no_slot(self):
        self.sales.due = []
        self.assertEqual(self.one_pass(), [])
        self.assertEqual([command for _reference, command, _body, _key in self.sales.calls], ['list'])

    def test_the_lease_is_checked_before_each_connection_and_a_lost_lease_ends_the_pass(self):
        lease = LeaseTest.Lease(lost_after=10)
        self.one_pass(lease)
        self.assertEqual(lease.checks, 2)
        self.collected.clear()
        with self.assertRaisesRegex(RuntimeError, 'lease_lost'):
            self.one_pass(LeaseTest.Lease(lost_after=1))
        self.assertEqual(len(self.collected), 1)


SUMMARY = {'connection_ref': 'conn-1', 'provider': 'toss_place', 'merchant_ref': '420000000001', 'source_mode': 'mock_contract',
           'credential_ref': 'control:connector/toss_place/r_420000000001', 'timezone': 'Asia/Seoul'}
KEYS = {'access_key': 'ACCESS-VALUE', 'secret_key': 'SECRET-VALUE'}


class SourcesTest(unittest.TestCase):
    """The adapter of a connection is built from what the server says about it and from the credentials of the assignment."""

    def sources(self, settings, **summaries):
        self.built, self.closed = [], []

        def build(provider, **options):
            self.built.append((provider, options))
            return SimpleNamespace(mode=options['mode'], close=lambda: self.closed.append(provider))
        self.sales = FakeSales(summaries=summaries or {'conn-1': SUMMARY})
        return service.Sources(self.sales, settings, Path('raw'), build=build)

    def test_the_credentials_the_connection_names_are_taken_from_the_assignment(self):
        settings = {'connector_credentials': {'connector/toss_place/r_420000000001': KEYS}, 'mock_providers': {'toss_place': {'port': 18999}}}
        source = self.sources(settings).of('conn-1')
        self.assertEqual(self.built, [('toss_place', {'mode': 'mock_contract', 'merchant_ref': '420000000001', 'credentials': KEYS,
                                                      'raw_directory': Path('raw'), 'mock': {'port': 18999}})])
        self.assertEqual(source.mode, 'mock_contract')

    def test_a_connection_whose_credentials_the_worker_was_not_given_is_not_read(self):
        for settings in ({}, {'connector_credentials': {}}, {'connector_credentials': {'connector/toss_place/r_9': KEYS}}):
            with self.subTest(settings=settings), self.assertRaises(ValueError) as caught:
                self.sources(settings).of('conn-1')
            self.assertEqual(str(caught.exception), 'connector_credentials_missing')
            self.assertEqual(self.built, [])

    def test_a_connection_of_the_mock_store_uses_the_published_keys_of_that_store_and_its_default_port(self):
        mock = dict(SUMMARY, credential_ref='local:mock-contract')
        self.sources({}, **{'conn-1': mock}).of('conn-1')
        provider, options = self.built[0]
        self.assertEqual((provider, options['mode'], options['mock'], sorted(options['credentials'])),
                         ('toss_place', 'mock_contract', {'port': 18877}, ['access_key', 'secret_key']))

    def test_the_mock_reference_serves_no_real_store_and_no_provider_without_published_mock_keys(self):
        cases = (dict(SUMMARY, credential_ref='local:mock-contract', source_mode='live_readonly'),
                 dict(SUMMARY, credential_ref='local:mock-contract', provider='sample_pos', merchant_ref='SHOP-77'),
                 dict(SUMMARY, credential_ref='vault:somewhere'), dict(SUMMARY, credential_ref=None))
        for summary in cases:
            with self.subTest(summary=summary), self.assertRaises(ValueError) as caught:
                self.sources({'connector_credentials': {'connector/toss_place/r_420000000001': KEYS}}, **{'conn-1': summary}).of('conn-1')
            self.assertIn(str(caught.exception), ('connector_credentials_missing', 'credential_ref_unsupported'))
            self.assertEqual(self.built, [])

    def test_a_real_store_is_never_given_the_address_of_a_mock(self):
        settings = {'connector_credentials': {'connector/toss_place/r_420000000001': KEYS}, 'mock_providers': {'toss_place': {'port': 18999}}}
        self.sources(settings, **{'conn-1': dict(SUMMARY, source_mode='live_readonly')}).of('conn-1')
        self.assertEqual((self.built[0][1]['mode'], self.built[0][1]['mock']), ('live_readonly', None))

    def test_each_connection_gets_one_adapter_for_the_pass_and_all_are_closed_at_its_end(self):
        second = dict(SUMMARY, connection_ref='conn-2', provider='sample_pos', merchant_ref='SHOP-77',
                      credential_ref='control:connector/sample_pos/h_c42c2110e26665d0')
        settings = {'connector_credentials': {'connector/toss_place/r_420000000001': KEYS, 'connector/sample_pos/h_c42c2110e26665d0': {'token': 'TOKEN-VALUE'}},
                    'mock_providers': {'sample_pos': {'fixture': 'feed.json'}}}
        sources = self.sources(settings, **{'conn-1': SUMMARY, 'conn-2': second})
        first = sources.of('conn-1')
        self.assertIs(sources.of('conn-1'), first)
        sources.of('conn-2')
        self.assertEqual([provider for provider, _options in self.built], ['toss_place', 'sample_pos'])
        self.assertEqual(self.built[1][1]['mock'], {'fixture': 'feed.json'})
        self.assertEqual(len([call for call in self.sales.calls if call[1] == 'read']), 2)
        sources.close()
        self.assertEqual(sorted(self.closed), ['sample_pos', 'toss_place'])

    def test_no_error_of_the_sources_repeats_a_credential(self):
        try:
            self.sources({'connector_credentials': {'connector/other': KEYS}}).of('conn-1')
        except ValueError as error:
            self.assertNotIn('VALUE', str(error))


class CellTest(unittest.TestCase):
    """One service for a whole cell: every tenant the control plane lists gets one pass, under its own lease."""

    class Plane:
        def __init__(self, *assignments):
            self.schedule_assignments = SimpleNamespace(execute=lambda: assignments)

    def assignment(self, tenant_id, roles=('control_worker', 'operations_worker')):
        return SimpleNamespace(tenant_id=tenant_id, workload='pack-schedules', roles=roles, workflows=('pos.daily_close',))

    def test_every_listed_tenant_gets_one_pass_with_the_roles_it_has(self):
        plane, seen = self.Plane(self.assignment('cafe1'), self.assignment('shop2', ('control_worker',))), []

        def serve(settings, **options):
            seen.append((settings['assignment'], options['roles'], options['plane'] is plane, options['interrupt_on_loss']))
            return {'status': 'served', 'outcomes': [{'status': 'verified'}]}
        with patch.object(service, 'serve', serve):
            result = service.serve_cell({'cell': {'control_plane': {'pg_port': 54329}}}, plane=plane)
        self.assertEqual(seen, [({'tenant_id': 'cafe1', 'control_plane': {'pg_port': 54329}}, ('control_worker', 'operations_worker'), True, False),
                                ({'tenant_id': 'shop2', 'control_plane': {'pg_port': 54329}}, ('control_worker',), True, False)])
        self.assertEqual(result, {'status': 'served', 'tenants': [
            {'tenant_id': 'cafe1', 'status': 'served', 'outcomes': [{'status': 'verified'}]},
            {'tenant_id': 'shop2', 'status': 'served', 'outcomes': [{'status': 'verified'}]}]})

    def test_a_tenant_whose_pass_fails_does_not_stop_the_next_tenant(self):
        plane = self.Plane(self.assignment('cafe1'), self.assignment('shop2'))

        def serve(settings, **options):
            if settings['assignment']['tenant_id'] == 'cafe1':
                raise RuntimeError('tenant database unreachable')
            return {'status': 'served', 'outcomes': []}
        with patch.object(service, 'serve', serve):
            result = service.serve_cell({'cell': {}}, plane=plane)
        self.assertEqual(result['tenants'], [{'tenant_id': 'cafe1', 'status': 'error', 'error': 'tenant database unreachable', 'outcomes': []},
                                             {'tenant_id': 'shop2', 'status': 'served', 'outcomes': []}])

    def test_a_cell_without_delivered_workflows_has_nothing_to_serve(self):
        self.assertEqual(service.serve_cell({'cell': {}}, plane=self.Plane()), {'status': 'served', 'tenants': []})


class MainTest(unittest.TestCase):
    def test_the_service_ends_on_a_stop_signal_the_way_it_ends_on_an_interrupt(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory, 'worker-config.json')
            config.write_text(json.dumps({'assignment': {'tenant_id': 'cafe1'}}), encoding='utf-8')
            with patch('sys.argv', ['schedule_service.py', '--config', str(config), '--once']),                     patch.object(service.tenant_runtime, 'run_passes') as passes, patch.object(service.tenant_runtime, 'stop_on_terminate') as stop:
                service.main()
        stop.assert_called_once_with()
        passes.assert_called_once()


if __name__ == '__main__':
    unittest.main()
