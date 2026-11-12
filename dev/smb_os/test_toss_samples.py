"""The command a person runs once to hand over samples of a real Toss Place store.

The tests run it against the controlled local Toss server. They check what the person sees and what is written, and above all
what is not: no key, no personal value and no identifier of the real store may reach a file that is handed over or a line that
is printed. The raw responses stay in their own folder, which the tests also look at, because the claim is that they stay there.
"""

import contextlib
import copy
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import mock_toss_place
from mock_toss_place import ACCESS_KEY, MERCHANT_REF, SECRET_KEY, MockTossServer
from pos_contract import rules
import toss_samples
from toss_place import OPENAPI_VERSION, TossPlaceClient, TossPlaceError
from toss_sample_sanitizer import Sanitizer
from toss_samples import InputError

MARKER = 'PRIVATE-MARKER-9921'
NOW = datetime(2026, 11, 12, 5, 3, tzinfo=timezone.utc)   # 14:03 on 12 November in Korea
ENV = {'TOSS_MERCHANT_ID': MERCHANT_REF, 'TOSS_ACCESS_KEY': ACCESS_KEY, 'TOSS_SECRET_KEY': SECRET_KEY}


def private_rows():
    rows = copy.deepcopy(mock_toss_place.rows_for('retail'))
    for index, order in enumerate(rows):
        order.update(orderer={'name': MARKER, 'phone': '010-1234-5678'}, memo=MARKER, requestedInfo={'note': MARKER})
        order['lineItems'][0]['memo'] = MARKER
        order['payments'][0]['cardDetails'] = {'cardNumber': MARKER}
        order['payments'][0]['approvedNo'] = MARKER
    return rows


class WindowTest(unittest.TestCase):
    def window(self, *argv):
        return toss_samples.resolve_window(toss_samples.parse_args(list(argv)), NOW)

    def test_the_last_days_start_at_midnight_in_korea_and_end_now(self):
        self.assertEqual(self.window('--days', '1'), ('2026-11-11T15:00:00Z', '2026-11-12T05:03:00Z'))
        self.assertEqual(self.window('--days', '7'), ('2026-11-05T15:00:00Z', '2026-11-12T05:03:00Z'))
        self.assertEqual(self.window(), self.window('--days', '7'))

    def test_one_day_is_a_day_in_korea(self):
        self.assertEqual(self.window('--date', '2026-11-11'), ('2026-11-10T15:00:00Z', '2026-11-11T15:00:00Z'))

    def test_an_explicit_window_is_written_in_utc(self):
        self.assertEqual(self.window('--from', '2026-11-06T00:00:00+09:00', '--to', '2026-11-07T00:00:00Z'),
                         ('2026-11-05T15:00:00Z', '2026-11-07T00:00:00Z'))

    def test_a_window_the_server_would_refuse_is_refused_before_anything_is_asked(self):
        for argv in (['--days', '0'], ['--days', '32'], ['--date', '2026-13-01'], ['--date', '11/11'], ['--from', '2026-11-06T00:00:00Z'],
                     ['--to', '2026-11-06T00:00:00Z'], ['--from', '2026-11-06T00:00:00', '--to', '2026-11-07T00:00:00Z'],
                     ['--from', '2026-11-07T00:00:00Z', '--to', '2026-11-06T00:00:00Z'],
                     ['--from', '2026-10-01T00:00:00Z', '--to', '2026-11-05T00:00:00Z']):
            with self.subTest(argv=argv), self.assertRaises(InputError):
                self.window(*argv)

    def test_a_wrong_number_of_days_names_the_allowed_range(self):
        for days in ('0', '32', '-1'):
            with self.subTest(days=days), self.assertRaises(InputError) as caught:
                self.window('--days', days)
            self.assertIn('1에서 31', str(caught.exception))

    def test_the_ways_to_name_a_window_exclude_each_other(self):
        with self.assertRaises(InputError):
            toss_samples.parse_args(['--days', '3', '--date', '2026-11-11'])

    def test_an_option_that_cannot_be_read_is_reported_without_repeating_the_value(self):
        secret = 'SECRETKEY-abc123'
        for argv in (['--days', secret], [secret], ['--date', '2026-11-11', secret], ['--unknown', secret]):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()) as printed:
                with self.assertRaises(InputError) as caught:
                    toss_samples.parse_args(argv)
            self.assertNotIn(secret, str(caught.exception))
            self.assertEqual(printed.getvalue(), '')

    def test_a_page_size_the_adapter_would_refuse_is_refused_first(self):
        for size in ('0', '501', '-5'):
            with self.subTest(size=size), self.assertRaises(InputError):
                toss_samples.parse_args(['--page-size', size])


class CredentialsTest(unittest.TestCase):
    def read(self, environ, answers=(), secrets=()):
        asked, secret_asked = list(answers), list(secrets)
        return toss_samples.read_credentials(environ, lambda _prompt: asked.pop(0), lambda _prompt: secret_asked.pop(0))

    def test_the_environment_gives_everything_without_a_question(self):
        self.assertEqual(self.read(ENV), (MERCHANT_REF, ACCESS_KEY, SECRET_KEY))

    def test_missing_values_are_asked_for_and_the_keys_are_asked_without_an_echo(self):
        calls = []
        merchant, access, secret = toss_samples.read_credentials(
            {}, lambda prompt: calls.append(('visible', prompt)) or ' ' + MERCHANT_REF + ' ',
            lambda prompt: calls.append(('hidden', prompt)) or ' KEY-' + str(len(calls)) + ' ')
        self.assertEqual((merchant, access, secret), (MERCHANT_REF, 'KEY-2', 'KEY-3'))
        self.assertEqual([kind for kind, _ in calls], ['visible', 'hidden', 'hidden'])

    def test_a_key_with_a_hidden_character_is_refused_without_repeating_it(self):
        for key in (ACCESS_KEY + '\u200b', ACCESS_KEY[:4] + ' ' + ACCESS_KEY[4:], ACCESS_KEY + '\x7f', ACCESS_KEY[:4] + '\u00a0' + ACCESS_KEY[4:],
                    '키' + ACCESS_KEY):
            with self.subTest(key=key), self.assertRaises(InputError) as caught:
                self.read(dict(ENV, TOSS_ACCESS_KEY=key))
            self.assertIn('보이지 않는 문자', str(caught.exception))
            self.assertNotIn(ACCESS_KEY, str(caught.exception))

    def test_a_closed_input_is_an_input_error_that_names_the_environment_variables(self):
        def closed(_prompt):
            raise EOFError
        for environ, ask, ask_secret in (({}, closed, closed), ({'TOSS_MERCHANT_ID': MERCHANT_REF}, closed, closed),
                                         ({'TOSS_MERCHANT_ID': MERCHANT_REF, 'TOSS_ACCESS_KEY': ACCESS_KEY}, closed, closed)):
            with self.subTest(environ=sorted(environ)), self.assertRaises(InputError) as caught:
                toss_samples.read_credentials(environ, ask, ask_secret)
            for name in ('TOSS_MERCHANT_ID', 'TOSS_ACCESS_KEY', 'TOSS_SECRET_KEY', 'toss.env'):
                self.assertIn(name, str(caught.exception))

    def test_an_empty_key_says_it_is_empty(self):
        for name in ('TOSS_ACCESS_KEY', 'TOSS_SECRET_KEY'):
            with self.subTest(name=name), self.assertRaises(InputError) as caught:
                self.read(dict(ENV, **{name: '  '}))
            self.assertIn('비어 있습니다', str(caught.exception))

    def test_an_empty_key_or_a_bad_store_number_is_refused(self):
        for changes in ({'TOSS_ACCESS_KEY': ''}, {'TOSS_SECRET_KEY': '   '}, {'TOSS_MERCHANT_ID': 'abc'}, {'TOSS_MERCHANT_ID': '0'},
                        {'TOSS_MERCHANT_ID': '12 34'}, {'TOSS_MERCHANT_ID': '9' * 20}):
            with self.subTest(changes=changes), self.assertRaises(InputError):
                self.read(dict(ENV, **changes))


class KeyFileTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='smb-toss-samples-')
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'toss.env'

    def write(self, text, encoding='utf-8'):
        self.path.write_bytes(text.encode(encoding))
        return self.path

    def test_the_three_names_are_read_and_everything_else_is_left_alone(self):
        text = ('﻿# my keys\r\n\r\nTOSS_MERCHANT_ID = %s \r\nexport TOSS_ACCESS_KEY="%s"\r\nTOSS_SECRET_KEY=\'%s\'\r\n'
                'OTHER_NAME=%s\r\n' % (MERCHANT_REF, ACCESS_KEY, SECRET_KEY, MARKER))
        self.assertEqual(toss_samples.load_key_file(self.write(text)), ENV)

    def test_an_empty_value_counts_as_not_given_and_the_last_line_for_a_name_wins(self):
        values = toss_samples.load_key_file(self.write('TOSS_MERCHANT_ID=\nTOSS_ACCESS_KEY=old-key\nTOSS_ACCESS_KEY=new-key\nTOSS_SECRET_KEY=   \n'))
        self.assertEqual(values, {'TOSS_ACCESS_KEY': 'new-key'})

    def test_a_line_that_is_no_assignment_is_refused_by_its_number_without_repeating_it(self):
        with self.assertRaises(InputError) as caught:
            toss_samples.load_key_file(self.write('# keys\nTOSS_MERCHANT_ID=%s\n%s\n' % (MERCHANT_REF, MARKER)))
        self.assertIn('3번째 줄', str(caught.exception))
        self.assertNotIn(MARKER, str(caught.exception))
        self.assertNotIn(MERCHANT_REF, str(caught.exception))

    def test_the_error_for_a_file_that_cannot_be_read_does_not_repeat_what_was_typed_as_its_path(self):
        for typed in (ACCESS_KEY, MARKER):
            with self.subTest(typed=typed), self.assertRaises(InputError) as caught:
                toss_samples.load_key_file(Path(typed))
            self.assertNotIn(typed, str(caught.exception))

    def test_a_file_that_cannot_be_read_is_an_input_error_that_names_no_content(self):
        for path in (Path(self.directory.name) / 'missing.env', Path(self.directory.name), self.write('TOSS_ACCESS_KEY=\xff\xfe', 'latin-1')):
            with self.subTest(path=path.name), self.assertRaises(InputError):
                toss_samples.load_key_file(path)


class ExplainTest(unittest.TestCase):
    def test_each_cause_gets_a_sentence_that_says_what_to_check(self):
        cases = [(TossPlaceError('auth_error', status=401), ('Access Key', 'Secret', '앱 사용')),
                 (TossPlaceError('merchant_binding_mismatch'), ('매장 번호',)),
                 (TossPlaceError('provider_request_rejected', status=404), ('매장 번호',)),
                 (TossPlaceError('provider_request_rejected', status=400), ('provider_request_rejected', '400')),
                 (TossPlaceError('rate_limited', status=429, retry_after_seconds=7), ('7초',)),
                 (TossPlaceError('transport_unavailable'), ('인터넷',)),
                 (TossPlaceError('provider_unavailable', status=503), ('잠시 후',)),
                 (TossPlaceError('something_new', status=418), ('something_new', '418'))]
        for error, words in cases:
            text = toss_samples.explain(error)
            for word in words:
                self.assertIn(word, text, error.code)


class RunTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='smb-toss-samples-')
        self.addCleanup(self.directory.cleanup)
        self.output = Path(self.directory.name)
        self.server = MockTossServer(('127.0.0.1', 0), scenario='retail')
        threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.said = []

    def run_tool(self, *argv, answers=(), secrets=(), environ=ENV, now=NOW):
        asked, secret_asked = list(answers), list(secrets)
        return toss_samples.run(['--output', str(self.output), '--date', '2026-11-06', *argv],
                                ask=lambda _prompt: asked.pop(0), ask_secret=lambda _prompt: secret_asked.pop(0),
                                say=self.said.append, environ=environ, now=now, mock={'port': self.server.server_port})

    def run_directory(self):
        (directory,) = [path for path in self.output.iterdir() if path.is_dir()]
        return directory

    def report(self):
        return json.loads((self.run_directory() / 'report.json').read_text(encoding='utf-8'))

    def written(self, *, with_raw=False):
        return {path: path.read_text(encoding='utf-8') for path in self.run_directory().rglob('*')
                if path.is_file() and (with_raw or 'raw' not in path.relative_to(self.run_directory()).parts)}

    def output_text(self):
        return '\n'.join(self.said)

    # --- the good run ------------------------------------------------------------------------------------------------------

    def test_a_run_writes_the_samples_and_a_report_and_reads_only_with_get(self):
        self.assertEqual(self.run_tool('--yes'), 0)
        directory = self.run_directory()
        names = sorted(path.name for path in (directory / 'samples').iterdir())
        self.assertEqual(names, ['catalog-0001.json', 'catalog-0002.json', 'manifest.json', 'merchant.json', 'orders-0001.json', 'orders-0002.json'])
        self.assertTrue((directory / 'report.md').is_file())
        self.assertTrue(all(row['method'] == 'GET' for row in self.server.audit))
        report = self.report()
        self.assertEqual((report['mode'], report['window']), ('mock_contract', {'from': '2026-11-05T15:00:00Z', 'to': '2026-11-06T15:00:00Z'}))
        self.assertEqual(report['orders'], {'rows': 4, 'pages': 2, 'accepted': 4, 'quarantined': 0, 'reasons': {},
                                            'readiness': {'ready': 2, 'cancelled': 1, 'code_missing': 1}, 'complete_window': True,
                                            'reached_end': True, 'server_rules': 'ok'})
        self.assertEqual(report['catalog']['rows'], 4)
        self.assertEqual((report['catalog']['with_code'], report['catalog']['without_code'], report['catalog']['with_barcode']), (3, 1, 2))
        self.assertEqual(report['sample']['verdict_differences'], 0)
        self.assertEqual(report['api_version'], {'version': OPENAPI_VERSION, 'fields': ['version'], 'adapter_expects': OPENAPI_VERSION,
                                                 'matches': True, 'error': None})

    def test_a_key_file_in_the_output_folder_gives_the_keys_without_a_question(self):
        text = 'TOSS_MERCHANT_ID=%s\nTOSS_ACCESS_KEY=%s\nTOSS_SECRET_KEY=%s\n' % (MERCHANT_REF, ACCESS_KEY, SECRET_KEY)
        (self.output / 'toss.env').write_text(text, encoding='utf-8')
        self.assertEqual(self.run_tool('--yes', environ={}), 0)
        self.assertIn('키 파일', self.output_text())
        for secret in (ACCESS_KEY, SECRET_KEY):
            self.assertNotIn(secret, self.output_text())
            self.assertFalse(any(secret in content for content in self.written().values()), 'a key reached a handed-over file')
        self.assertEqual((self.output / 'toss.env').read_text(encoding='utf-8'), text)

    def test_the_environment_wins_over_the_key_file_and_a_missing_value_is_asked_for(self):
        (self.output / 'toss.env').write_text('TOSS_MERCHANT_ID=%s\nTOSS_ACCESS_KEY=wrong-key-from-file\n' % MERCHANT_REF, encoding='utf-8')
        self.assertEqual(self.run_tool('--yes', environ={'TOSS_ACCESS_KEY': ACCESS_KEY}, secrets=(SECRET_KEY,)), 0)

    def test_a_key_file_given_by_name_that_is_missing_is_refused(self):
        self.assertEqual(self.run_tool('--yes', '--env-file', str(self.output / 'nowhere.env'), environ={}), 2)
        self.assertIn('키 파일', self.output_text())
        self.assertEqual(list(self.output.iterdir()), [])

    def test_a_key_pasted_as_the_name_of_the_key_file_is_not_printed_back(self):
        self.assertEqual(self.run_tool('--yes', '--env-file', ACCESS_KEY, environ={}), 2)
        self.assertNotIn(ACCESS_KEY, self.output_text())

    def test_a_key_file_that_gives_nothing_new_does_not_claim_to_have_read_values(self):
        (self.output / 'toss.env').write_text('# nothing here\nTOSS_ACCESS_KEY=\n', encoding='utf-8')
        self.assertEqual(self.run_tool('--yes'), 0)
        self.assertNotIn('키 파일에서', self.output_text())

    def test_a_key_file_given_by_name_is_used_wherever_it_is(self):
        with tempfile.TemporaryDirectory(prefix='smb-toss-keys-') as other:
            path = Path(other) / 'mine.env'
            path.write_text('TOSS_MERCHANT_ID=%s\nTOSS_ACCESS_KEY=%s\nTOSS_SECRET_KEY=%s\n' % (MERCHANT_REF, ACCESS_KEY, SECRET_KEY), encoding='utf-8')
            self.assertEqual(self.run_tool('--yes', '--env-file', str(path), environ={}), 0)

    def test_a_sample_that_stopped_at_the_page_limit_says_so_on_the_screen_and_in_both_reports(self):
        original = TossPlaceClient.collect_orders

        def capped(client, *args, **kwargs):
            return original(client, *args, **dict(kwargs, max_pages=2))
        with patch.object(TossPlaceClient, 'collect_orders', capped):
            self.assertEqual(self.run_tool('--yes', '--page-size', '1'), 0)
        report = self.report()
        self.assertEqual((report['orders']['rows'], report['orders']['reached_end'], report['catalog']['reached_end']), (2, False, True))
        warning = '끝까지 읽지 못했습니다'
        self.assertIn(warning, self.output_text())
        self.assertIn(warning, (self.run_directory() / 'report.md').read_text(encoding='utf-8'))
        self.assertEqual(self.output_text().count(warning), 1)

    def test_a_catalog_that_stopped_at_the_page_limit_says_so_too(self):
        original = TossPlaceClient.collect_catalog

        def capped(client, *args, **kwargs):
            return original(client, *args, **dict(kwargs, max_pages=2))
        with patch.object(TossPlaceClient, 'collect_catalog', capped):
            self.assertEqual(self.run_tool('--yes', '--page-size', '1'), 0)
        self.assertFalse(self.report()['catalog']['reached_end'])
        self.assertIn('상품을 끝까지 읽지 못했습니다', self.output_text())
        self.assertIn('이후 상품은 표본에 없습니다', (self.run_directory() / 'report.md').read_text(encoding='utf-8'))

    def test_a_complete_run_does_not_warn_about_the_page_limit(self):
        self.run_tool('--yes')
        self.assertNotIn('끝까지 읽지 못했습니다', self.output_text())
        self.assertNotIn('끝까지 읽지 못했습니다', (self.run_directory() / 'report.md').read_text(encoding='utf-8'))

    def test_the_samples_are_pages_the_adapter_can_read_again_in_the_shape_of_the_provider(self):
        self.run_tool('--yes')
        samples = self.run_directory() / 'samples'
        manifest = json.loads((samples / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['sample_merchant_ref'], '900000000001')
        self.assertEqual(manifest['files']['orders'], ['orders-0001.json', 'orders-0002.json'])
        first = json.loads((samples / 'orders-0001.json').read_text(encoding='utf-8'))
        last = json.loads((samples / 'orders-0002.json').read_text(encoding='utf-8'))
        # An order page is a cursor page: the orders in `items`, and the cursor that leads to the next page, or null on the last one.
        self.assertEqual((first['resultType'], first['error']), ('SUCCESS', None))
        self.assertEqual((len(first['success']['items']), first['success']['cursor']), (4, 'CURSOR-0001'))
        self.assertEqual(last['success'], {'items': [], 'cursor': None})
        self.assertEqual(json.loads((samples / 'merchant.json').read_text(encoding='utf-8')),
                         {'resultType': 'SUCCESS', 'error': None, 'success': {'id': 900000000001}})
        self.assertEqual(json.loads((samples / 'catalog-0001.json').read_text(encoding='utf-8'))['error'], None)

    def test_the_real_cursor_of_the_provider_is_not_in_anything_that_is_handed_over(self):
        self.run_tool('--yes')
        text = '\n'.join(self.written().values())
        self.assertNotIn('MOCK-CURSOR', text)
        raw = '\n'.join(content for path, content in self.written(with_raw=True).items() if 'raw' in path.relative_to(self.run_directory()).parts)
        self.assertIn('MOCK-CURSOR', raw)   # the claim is that it stays in the raw folder, so it must be there

    def test_nothing_that_is_handed_over_or_printed_holds_a_key_a_personal_value_or_a_real_identifier(self):
        with patch('mock_toss_place.rows_for', return_value=private_rows()):
            self.assertEqual(self.run_tool('--yes'), 0)
        files = self.written()
        self.assertTrue(files)
        identifiers = [MERCHANT_REF, 'MOCK-RETAIL-001', 'MOCK-RETAIL-PAY-001', 'MOCK-ITEM-001', ACCESS_KEY, SECRET_KEY, MARKER, '010-1234-5678']
        for path, text in list(files.items()) + [('output', self.output_text())]:
            for secret in identifiers:
                self.assertNotIn(secret, text, '%s holds %s' % (path, secret))
        for path, text in files.items():   # what a person typed into the products is named, not copied
            for typed in ('생수 500ml', '컵라면', 'SKU-WATER-500', 'SKU-RAMEN-01', '매장 상품', '8800000000017'):
                self.assertNotIn(typed, text, '%s holds %s' % (path, typed))
        self.assertNotIn(MERCHANT_REF[:4], self.output_text())   # not even a part of the store number is printed
        everything = self.written(with_raw=True)
        raw = ''.join(text for path, text in everything.items() if 'raw' in path.relative_to(self.run_directory()).parts)
        self.assertIn(MARKER, raw)   # the original responses are kept apart, in the folder the person is told to remove

    def test_the_raw_responses_are_kept_where_the_person_is_told_and_removed_on_request(self):
        self.run_tool('--yes')
        directory = self.run_directory()
        self.assertTrue(any((directory / 'raw').iterdir()))
        self.assertIn(str(directory / 'raw'), self.output_text())
        self.assertFalse(self.report()['raw']['purged'])
        self.empty_output()
        self.said.clear()
        self.run_tool('--yes', '--purge-raw')
        self.assertFalse((self.run_directory() / 'raw').exists())
        self.assertTrue(self.report()['raw']['purged'])

    def empty_output(self):
        for path in sorted(self.output.rglob('*'), reverse=True):
            path.unlink() if path.is_file() else path.rmdir()

    def test_a_person_confirms_the_window_and_may_stop_before_any_order_is_read(self):
        self.assertEqual(self.run_tool(answers=['n']), 3)
        paths = [row['path'] for row in self.server.audit]
        self.assertFalse([path for path in paths if '/order/' in path or '/catalog/' in path], paths)
        self.assertIn('2026-11-06 00:00', self.output_text())
        self.assertIn('GET', self.output_text())
        self.assertFalse(list(self.output.iterdir()), 'a stopped run leaves nothing behind')

    def test_the_questions_are_asked_in_order_when_nothing_is_in_the_environment(self):
        code = self.run_tool(answers=[MERCHANT_REF, 'y'], secrets=[ACCESS_KEY, SECRET_KEY], environ={})
        self.assertEqual(code, 0)
        self.assertNotIn(SECRET_KEY, self.output_text())

    # --- the run that cannot go on --------------------------------------------------------------------------------------

    def test_refused_keys_are_explained_and_nothing_is_left_behind(self):
        self.server.scenario = 'auth_failure'
        self.assertEqual(self.run_tool('--yes'), 1)
        self.assertIn('Access Key', self.output_text())
        for secret in (ACCESS_KEY, SECRET_KEY):
            self.assertNotIn(secret, self.output_text())
        self.assertFalse(list(self.output.iterdir()))

    def test_a_key_that_cannot_be_typed_is_refused_before_the_server_is_asked(self):
        self.assertEqual(self.run_tool('--yes', environ=dict(ENV, TOSS_SECRET_KEY=SECRET_KEY + '\u200b')), 2)
        self.assertEqual(self.server.audit, [])
        self.assertIn('보이지 않는 문자', self.output_text())

    def test_a_window_that_is_refused_is_reported_as_a_wrong_input(self):
        self.assertEqual(toss_samples.run(['--output', str(self.output), '--days', '99'], say=self.said.append, environ=ENV, now=NOW,
                                          mock={'port': self.server.server_port}), 2)
        self.assertEqual(self.server.audit, [])

    def test_a_failure_halfway_leaves_nothing_and_says_what_to_do(self):
        self.server.scenario = 'partial_page_failure'
        self.assertEqual(self.run_tool('--yes'), 1)
        self.assertIn('잠시 후', self.output_text())
        self.assertFalse(list(self.output.iterdir()))

    # --- what the samples tell -----------------------------------------------------------------------------------------

    def test_an_order_the_adapter_refuses_is_counted_with_its_reason_and_the_sample_is_refused_for_the_same_reason(self):
        rows = copy.deepcopy(mock_toss_place.rows_for('retail'))
        rows[1]['lineItems'][0]['quantity'] = 0
        rows[3]['orderState'] = 'UNDEFINED'
        with patch('mock_toss_place.rows_for', return_value=rows):
            self.assertEqual(self.run_tool('--yes'), 0)
        report = self.report()
        self.assertEqual(report['orders']['accepted'], 2)
        self.assertEqual(report['orders']['quarantined'], 2)
        self.assertEqual(report['orders']['reasons'], {'invalid_count': 1, 'unsupported_order': 1})
        self.assertFalse(report['orders']['complete_window'])
        self.assertEqual(report['sample']['verdict_differences'], 0)
        self.assertEqual(report['differences']['status_values']['orderState']['unexpected'], ['UNDEFINED'])
        self.assertIn('invalid_count', self.output_text())

    def option_rows(self, *, listed):
        rows = copy.deepcopy(mock_toss_place.rows_for('retail'))
        line = rows[0]['lineItems'][0]
        line['optionChoices'] = [{'code': 'OPT-SHOT', 'title': '샷 추가', 'priceValue': 500, 'quantity': 1}]
        if listed:   # the provider counts the options in the list price, as the adapter assumes
            extra = 500 * line['quantity']
            rows[0]['chargePrice'].update(listPrice=rows[0]['chargePrice']['listPrice'] + extra, totalAmount=rows[0]['chargePrice']['totalAmount'] + extra)
            rows[0]['payments'][0]['amount'] += extra
        return rows

    def test_the_way_options_are_priced_is_reported_as_holding_or_not(self):
        for listed, expected in ((True, {'orders_with_options': 1, 'list_price_matches_lines_total': 1, 'differs': 0}),
                                 (False, {'orders_with_options': 1, 'list_price_matches_lines_total': 0, 'differs': 1})):
            with self.subTest(listed=listed):
                self.empty_output()
                with patch('mock_toss_place.rows_for', return_value=self.option_rows(listed=listed)):
                    self.assertEqual(self.run_tool('--yes'), 0)
                self.assertEqual(self.report()['differences']['option_amount'], expected)

    def test_missing_item_codes_are_counted_in_orders_and_in_the_catalog(self):
        self.run_tool('--yes')
        self.assertEqual(self.report()['differences']['item_code'], {'order_lines': 5, 'order_lines_without_code': 1,
                                                                     'catalog_items': 4, 'catalog_items_without_code': 1})

    def test_the_report_lists_the_fields_the_adapter_does_not_read_without_their_values(self):
        with patch('mock_toss_place.rows_for', return_value=private_rows()):
            self.run_tool('--yes')
        fields = self.report()['shape']['orders']['fields']
        self.assertFalse(fields['orderer']['read'])
        self.assertTrue(fields['orderState']['read'])
        self.assertIn('orderer', (self.run_directory() / 'report.md').read_text(encoding='utf-8'))

    def test_a_version_other_than_the_one_the_adapter_was_written_for_is_said_aloud(self):
        with patch.object(TossPlaceClient, 'api_version', return_value={'version': '2027-02-01', 'fields': ['version']}):
            self.run_tool('--yes')
        self.assertFalse(self.report()['api_version']['matches'])
        self.assertIn('2027-02-01', self.output_text())

    def test_a_version_the_provider_does_not_answer_does_not_stop_the_run(self):
        with patch.object(TossPlaceClient, 'api_version', side_effect=TossPlaceError('provider_request_rejected', status=404)):
            self.assertEqual(self.run_tool('--yes'), 0)
        self.assertEqual(self.report()['api_version'], {'version': None, 'fields': [], 'adapter_expects': OPENAPI_VERSION, 'matches': None,
                                                        'error': 'provider_request_rejected'})

    # --- the guard -----------------------------------------------------------------------------------------------------

    def test_a_sanitizer_that_lets_an_identifier_through_is_caught_and_nothing_is_kept(self):
        with patch('toss_samples.Sanitizer.order', lambda self, row: row):
            self.assertEqual(self.run_tool('--yes'), 4)
        self.assertFalse(list(self.output.iterdir()))
        self.assertNotIn('MOCK-RETAIL-001', self.output_text())

    def test_a_sanitizer_that_lets_the_keys_through_is_caught(self):
        with patch('toss_samples.Sanitizer.merchant', lambda self, row: {'id': 1, 'leak': SECRET_KEY}):
            self.assertEqual(self.run_tool('--yes'), 4)
        self.assertFalse(list(self.output.iterdir()))

    def test_a_sanitizer_that_lets_the_real_store_number_through_is_caught(self):
        with patch('toss_samples.Sanitizer.merchant', lambda self, row: {'id': row['id']}):
            self.assertEqual(self.run_tool('--yes'), 4)
        self.assertFalse(list(self.output.iterdir()))

    def test_a_sanitizer_that_lets_a_payment_id_or_an_item_id_through_is_caught(self):
        original_order, original_item = Sanitizer.order, Sanitizer.item

        def leaky_order(self, row):
            kept = original_order(self, row)
            kept['payments'][0]['id'] = row['payments'][0]['id']
            return kept

        def leaky_order_id(self, row):
            kept = original_order(self, row)
            kept['id'] = row['id']
            return kept

        def leaky_item(self, row):
            kept = original_item(self, row)
            kept['id'] = row['id']
            return kept
        for name, leaky in (('order', leaky_order), ('order', leaky_order_id), ('item', leaky_item)):
            with self.subTest(leak=leaky.__name__), patch('toss_samples.Sanitizer.' + name, leaky):
                self.assertEqual(self.run_tool('--yes'), 4)
            self.assertFalse(list(self.output.iterdir()))

    def test_a_sanitizer_that_lets_the_store_name_through_is_caught_whatever_the_case(self):
        original = Sanitizer.order

        def leaky(self, row):
            kept = original(self, row)
            kept['source'] = 'Mock Contract Store'
            return kept
        with patch('toss_samples.Sanitizer.order', leaky):
            self.assertEqual(self.run_tool('--yes'), 4)
        self.assertFalse(list(self.output.iterdir()))

    def test_numeric_identifiers_are_not_copied_and_the_report_says_the_adapter_refuses_them(self):
        rows = copy.deepcopy(mock_toss_place.rows_for('retail'))
        for index, order in enumerate(rows):
            order['id'] = 5550000000 + index
            for payment in order['payments']:
                payment['orderId'], payment['id'] = 5550000000 + index, 7770000000 + index
        items = copy.deepcopy(mock_toss_place.catalog_for('retail'))
        for index, item in enumerate(items):
            item['id'] = 3330000000 + index
        with patch('mock_toss_place.rows_for', return_value=rows), patch('mock_toss_place.catalog_for', return_value=items):
            self.assertEqual(self.run_tool('--yes'), 0)
        for text in self.written().values():
            for number in ('555000000', '777000000', '333000000'):
                self.assertNotIn(number, text)
        report = self.report()
        self.assertEqual((report['orders']['reasons'], report['catalog']['reasons']), ({'invalid_identifier': 4}, {'invalid_identifier': 4}))
        self.assertEqual(report['sample']['verdict_differences'], 0)

    def test_rows_that_are_no_objects_do_not_stop_the_run_and_are_reported(self):
        rows = [None, 'a text ' + MARKER, 5] + copy.deepcopy(mock_toss_place.rows_for('retail'))
        with patch('mock_toss_place.rows_for', return_value=rows):
            self.assertEqual(self.run_tool('--yes'), 0)
        report = self.report()
        self.assertEqual(report['orders']['reasons'], {'AttributeError': 3})
        self.assertEqual((report['orders']['accepted'], report['sample']['verdict_differences']), (4, 0))
        for text in self.written().values():
            self.assertNotIn(MARKER, text)

    def test_a_version_text_that_holds_a_key_is_neither_printed_nor_written(self):
        answer = {'version': SECRET_KEY, 'fields': [ACCESS_KEY, 'okName']}
        with patch.object(TossPlaceClient, 'api_version', return_value=answer):
            self.assertEqual(self.run_tool('--yes'), 0)
        self.assertEqual((self.report()['api_version']['version'], self.report()['api_version']['fields']), (None, ['okName']))
        for text in [self.output_text()] + list(self.written().values()):
            for secret in (SECRET_KEY, ACCESS_KEY):
                self.assertNotIn(secret, text)

    def test_nothing_reaches_its_final_place_before_the_safety_check_has_passed(self):
        seen = {}
        original = toss_samples._leaks

        def inspect(directory, forbidden):
            seen['run'] = sorted(path.name for path in directory.parent.iterdir())
            seen['pending'] = sorted(path.name for path in directory.iterdir())
            return original(directory, forbidden)
        with patch('toss_samples._leaks', inspect):
            self.assertEqual(self.run_tool('--yes'), 0)
        self.assertEqual(seen, {'run': ['pending', 'raw'], 'pending': ['report.json', 'report.md', 'samples']})
        self.assertEqual(sorted(path.name for path in self.run_directory().iterdir()), ['raw', 'report.json', 'report.md', 'samples'])

    def test_the_unchecked_files_of_a_killed_run_are_removed_by_the_next_run(self):
        old = self.output / 'run-20250101-000000'
        (old / 'pending').mkdir(parents=True)
        (old / 'pending' / 'x.json').write_text('{}', encoding='utf-8')
        (old / 'raw').mkdir()
        (old / 'raw' / 'y.json').write_text('{}', encoding='utf-8')
        self.assertEqual(self.run_tool('--yes'), 0)
        self.assertFalse((old / 'pending').exists())
        self.assertTrue((old / 'raw' / 'y.json').exists())
        self.assertIn('임시 폴더', self.output_text())

    def test_a_folder_that_cannot_be_removed_is_not_reported_as_removed(self):
        original = Sanitizer.order

        def leaky(self, row):
            kept = original(self, row)
            kept['id'] = row['id']
            return kept
        with patch('toss_samples.Sanitizer.order', leaky), patch('toss_samples.shutil.rmtree'), patch('toss_samples.time.sleep'):
            self.assertEqual(self.run_tool('--yes'), 4)
        text = self.output_text()
        self.assertNotIn('지웠습니다', text)
        self.assertIn('완전히 지우지 못했습니다', text)
        self.assertIn(str(self.run_directory()), text)

    def test_a_file_that_another_program_holds_for_a_moment_does_not_end_the_run(self):
        original, refusals = Path.replace, []

        def busy(source, target):
            if len(refusals) < 2:
                refusals.append(source.name)
                raise PermissionError('held by another program')
            return original(source, target)
        with patch.object(Path, 'replace', busy), patch('toss_samples.time.sleep'):
            self.assertEqual(self.run_tool('--yes'), 0)
        self.assertEqual(len(refusals), 2)
        self.assertTrue((self.run_directory() / 'samples').is_dir())

    def test_a_file_that_stays_held_ends_the_run_with_nothing_left(self):
        with patch.object(Path, 'replace', side_effect=PermissionError('held')), patch('toss_samples.time.sleep'):
            self.assertEqual(self.run_tool('--yes'), 5)
        self.assertIn('PermissionError', self.output_text())
        self.assertFalse(list(self.output.iterdir()))

    def test_an_option_that_cannot_be_read_stops_the_run_without_printing_the_value(self):
        secret = 'SECRETKEY-abc123'
        self.assertEqual(toss_samples.run([secret], say=self.said.append, environ=ENV, now=NOW, mock={'port': self.server.server_port}), 2)
        self.assertNotIn(secret, self.output_text())
        self.assertEqual(self.server.audit, [])

    def test_an_order_id_is_forbidden_even_when_the_order_has_no_payment(self):
        rows = copy.deepcopy(mock_toss_place.rows_for('retail'))
        for row in rows:
            row['payments'] = []
        original = Sanitizer.order

        def leaky(self, row):
            kept = original(self, row)
            kept['id'] = row['id']
            return kept
        with patch('mock_toss_place.rows_for', return_value=rows), patch('toss_samples.Sanitizer.order', leaky):
            self.assertEqual(self.run_tool('--yes'), 4)
        self.assertFalse(list(self.output.iterdir()))

    def test_an_error_nobody_planned_for_is_named_but_never_quoted(self):
        with patch('toss_samples._build', side_effect=RuntimeError('boom ' + SECRET_KEY + ' ' + MARKER)):
            self.assertEqual(self.run_tool('--yes'), 5)
        self.assertIn('RuntimeError', self.output_text())
        for secret in (SECRET_KEY, MARKER, ACCESS_KEY):
            self.assertNotIn(secret, self.output_text())
        self.assertFalse(list(self.output.iterdir()))

    def test_two_runs_in_the_same_second_get_two_folders(self):
        self.assertEqual(self.run_tool('--yes'), 0)
        self.assertEqual(self.run_tool('--yes'), 0)
        names = sorted(path.name for path in self.output.iterdir())
        self.assertEqual(len(names), 2)
        self.assertTrue(names[1].endswith('-2'), names)

    def test_a_sanitizer_that_changes_what_the_adapter_decides_is_reported_as_a_difference(self):
        original = Sanitizer.order

        def lossy(self, row):
            kept = original(self, row)
            kept.pop('chargePrice', None)
            return kept
        with patch('toss_samples.Sanitizer.order', lossy):
            self.assertEqual(self.run_tool('--yes'), 0)
        self.assertEqual(self.report()['sample']['verdict_differences'], 4)
        self.assertIn('4개', (self.run_directory() / 'report.md').read_text(encoding='utf-8'))

    def test_a_rule_of_the_server_that_refuses_the_collection_is_named_in_the_report(self):
        with patch.object(rules, 'check_orders_envelope', side_effect=rules.RuleError('provider_window_bound')):
            self.assertEqual(self.run_tool('--yes'), 0)
        self.assertEqual(self.report()['orders']['server_rules'], 'provider_window_bound')
        self.assertEqual(self.report()['catalog']['server_rules'], 'ok')


class SafetyNetTest(unittest.TestCase):
    """What the last check looks for in the files that are about to be handed over."""

    def forbidden(self, **changes):
        raw = {'merchant': {'id': int(MERCHANT_REF), 'name': '카페 보라', 'businessNumber': '123-45-67890', 'status': 'ACTIVE'},
               'orders': [[{'id': 'ORDER-REAL-0001', 'payments': [{'id': 'PAY-REAL-0001', 'orderId': 'ORDER-REAL-0001'}]}]],
               'catalog': [[{'id': 'ITEM-REAL-0001'}]], 'cursors': []}
        raw.update(changes)
        return toss_samples._forbidden(MERCHANT_REF, ACCESS_KEY, SECRET_KEY, raw)

    def test_the_keys_the_store_data_and_the_real_identifiers_are_forbidden_in_lower_case(self):
        forbidden = self.forbidden()
        for value in (ACCESS_KEY, SECRET_KEY, MERCHANT_REF, '카페 보라', '123-45-67890', '1234567890', 'ORDER-REAL-0001', 'PAY-REAL-0001',
                      'ITEM-REAL-0001'):
            self.assertIn(value.lower(), forbidden, value)
        self.assertNotIn('active', forbidden)   # a status of the store is no secret

    def test_a_number_is_compared_as_its_digits_and_a_short_one_is_ignored(self):
        forbidden = self.forbidden(orders=[[{'id': 5550000000, 'payments': []}, {'id': 12345, 'payments': []}]])
        self.assertIn('5550000000', forbidden)
        self.assertNotIn('12345', forbidden)

    def test_a_cursor_of_the_provider_is_forbidden_when_it_is_long_enough_to_be_its_own(self):
        forbidden = self.forbidden(cursors=['CURSOR-REAL-ABCDEF', None, 'short', 5])
        self.assertIn('cursor-real-abcdef', forbidden)
        self.assertNotIn('short', forbidden)

    def test_a_placeholder_made_of_one_character_is_ignored(self):
        self.assertNotIn('0000000000', self.forbidden(merchant={'businessNumber': '0000000000'}))

    def test_rows_that_are_no_objects_are_skipped(self):
        self.assertTrue(self.forbidden(orders=[[None, 'x', 5, {'id': 'ORDER-REAL-0002', 'payments': 'no'}]], catalog=[[None]]))
        self.assertTrue(self.forbidden(merchant=None))

    def test_the_forms_a_json_file_writes_are_found_too(self):
        key = 'AB' + chr(92) + 'CD' + chr(34) + 'EF-ghijkl'
        forbidden = toss_samples._forbidden(MERCHANT_REF, key, SECRET_KEY, {'merchant': {'name': '카페 보라'}, 'orders': [], 'catalog': [], 'cursors': []})
        with tempfile.TemporaryDirectory(prefix='smb-toss-leaks-') as directory:
            path = Path(directory) / 'x.json'
            for text in (json.dumps({'k': key}), json.dumps({'k': key.lower()}), json.dumps({'k': key.upper()}),
                         json.dumps({'k': '카페 보라'}), json.dumps({'k': '카페 보라'}, ensure_ascii=False)):
                path.write_text(text, encoding='utf-8')
                self.assertEqual(toss_samples._leaks(Path(directory), forbidden), ['x.json'], text)
            path.write_text(json.dumps({'k': 'nothing here'}), encoding='utf-8')
            self.assertEqual(toss_samples._leaks(Path(directory), forbidden), [])


class RehearsalTest(unittest.TestCase):
    def test_a_rehearsal_does_not_read_a_key_file(self):
        with tempfile.TemporaryDirectory(prefix='smb-toss-samples-') as directory:
            (Path(directory) / 'toss.env').write_text('this line is no assignment\n', encoding='utf-8')
            code = toss_samples.run(['--rehearse', '--output', directory], ask=lambda _p: self.fail('asked'), ask_secret=lambda _p: self.fail('asked'),
                                    say=lambda _text: None, environ={}, now=NOW)
            self.assertEqual(code, 0)

    def test_a_rehearsal_needs_no_keys_and_never_leaves_the_computer(self):
        with tempfile.TemporaryDirectory(prefix='smb-toss-samples-') as directory:
            said = []
            code = toss_samples.run(['--rehearse', '--output', directory], ask=lambda _p: self.fail('asked'), ask_secret=lambda _p: self.fail('asked'),
                                    say=said.append, environ={}, now=NOW)
            self.assertEqual(code, 0)
            (run_directory,) = [path for path in Path(directory).iterdir()]
            self.assertIn('rehearsal', run_directory.name)
            report = json.loads((run_directory / 'report.json').read_text(encoding='utf-8'))
            self.assertEqual((report['mode'], report['orders']['accepted']), ('mock_contract', 4))
            self.assertIn('연습', '\n'.join(said))


if __name__ == '__main__':
    unittest.main()
