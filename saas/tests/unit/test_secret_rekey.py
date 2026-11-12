"""Changing the key of the encrypted secret store: every value moves to the new key, or nothing is changed.

The tests work on real files in a scratch folder. A value never appears in a report, in a message or in a file in plain text."""

import base64
import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from saas.application.errors import SecretStoreError
from saas.domain.secret import Secret
from saas.infrastructure import secret_rekey
from saas.infrastructure.encrypted_secret_store import (FORMAT, LOCK_NAME, SUFFIX, EncryptedFileSecretStore, exclusive, key_id_of, new_key_file,
                                                        read_key_file)
from saas.infrastructure.secret_rekey import rekey

VALUES = {
    ('cafe1', 'admin_password'): 'ADMIN-VALUE-ONE',
    ('cafe1', 'connector/toss_place/r_420000000001'): '{"access_key": "ACCESS-VALUE", "secret_key": "SECRET-VALUE"}',
    ('cafe2', 'service/control_worker'): 'KEY-VALUE-TWO',
}
START = datetime(2026, 11, 11, 12, 0, 0, tzinfo=timezone.utc)


class Clock:
    """A clock that moves one second at every look, so two runs never share a name."""

    def __init__(self):
        self.moment = START

    def __call__(self):
        self.moment += timedelta(seconds=1)
        return self.moment


class RekeyCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.root = self.folder / 'secrets'
        self.keys = {}
        for name in ('old', 'new', 'third'):
            path = self.folder / 'keys' / f'{name}.key'
            new_key_file(path)
            self.keys[name] = read_key_file(path)
        self.old = EncryptedFileSecretStore(self.root, self.keys['old'], wait_seconds=0.3)
        self.new = EncryptedFileSecretStore(self.root, self.keys['new'], wait_seconds=0.3)
        for (tenant, name), value in VALUES.items():
            self.old.put(tenant, name, Secret(value))

    def run_rekey(self, **options):
        options.setdefault('clock', Clock())
        options.setdefault('wait_seconds', 0.3)
        return rekey(self.root, self.keys['old'], self.keys['new'], **options)

    def contents(self, store, tenants=('cafe1', 'cafe2')):
        return {(tenant, name): store.get(tenant, name).reveal() for tenant in tenants for name in store.names(tenant)}

    def everything(self):
        """Every file under the folder that holds the secrets and beside it, with its bytes: the state of the whole place."""
        return {str(path.relative_to(self.folder)): path.read_bytes() for path in sorted(self.folder.rglob('*'))
                if path.is_file() and path.parent.name != 'keys' and path.name != LOCK_NAME}   # a locked file cannot be read on Windows

    def stored_bytes(self, folder):
        return b''.join(path.read_bytes() for path in sorted(Path(folder).glob(f'*{SUFFIX}')))

    def listing(self):
        return sorted(path.name for path in self.folder.iterdir())

    def tamper(self, tenant, name):
        """Change one bit of the sealed value, as a damaged disk or a hand would."""
        path = self.root / f'{tenant}{SUFFIX}'
        document = json.loads(path.read_text(encoding='utf-8'))
        data = bytearray(base64.b64decode(document['values'][name]['data']))
        data[0] ^= 1
        document['values'][name]['data'] = base64.b64encode(bytes(data)).decode()
        path.write_text(json.dumps(document), encoding='utf-8')


class RekeyTest(RekeyCase):
    def test_every_value_moves_to_the_new_key_and_the_old_key_opens_nothing_any_more(self):
        report = self.run_rekey()
        self.assertEqual(self.contents(self.new), VALUES)
        with self.assertRaisesRegex(SecretStoreError, 'another key'):
            self.old.names('cafe1')
        self.assertEqual(report['tenants'], {'cafe1': {'rekeyed': 2, 'already_new': 0}, 'cafe2': {'rekeyed': 1, 'already_new': 0}})
        self.assertEqual((report['old_key_id'], report['new_key_id']), (key_id_of(self.keys['old']), key_id_of(self.keys['new'])))
        self.assertNotEqual(report['old_key_id'], report['new_key_id'])
        self.assertFalse(report['dry_run'])

    def test_a_value_stays_bound_to_its_tenant_and_name(self):
        self.run_rekey()
        path = self.root / f'cafe1{SUFFIX}'
        document = json.loads(path.read_text(encoding='utf-8'))
        first, second = sorted(document['values'])
        document['values'][second] = document['values'][first]
        path.write_text(json.dumps(document), encoding='utf-8')
        with self.assertRaises(SecretStoreError):
            self.new.get('cafe1', second)
        (self.root / f'cafe3{SUFFIX}').write_bytes((self.root / f'cafe2{SUFFIX}').read_bytes())
        with self.assertRaises(SecretStoreError):
            self.new.get('cafe3', 'service/control_worker')

    def test_no_value_is_in_a_file_in_plain_text_or_in_base64_and_none_is_in_the_report(self):
        report = self.run_rekey()
        stored = self.stored_bytes(self.root) + self.stored_bytes(Path(report['backup']))
        for value in VALUES.values():
            for needle in (value.encode(), base64.b64encode(value.encode())):
                self.assertNotIn(needle, stored)
            self.assertNotIn(value, json.dumps(report))

    def test_the_old_files_are_kept_in_a_folder_beside_the_secrets_and_open_with_the_old_key(self):
        report = self.run_rekey()
        backup = Path(report['backup'])
        self.assertEqual((backup.parent, backup.name), (self.root.parent, 'secrets.before-rekey-20261111T120001Z'))
        self.assertEqual(self.contents(EncryptedFileSecretStore(backup, self.keys['old'])), VALUES)

    def test_a_dry_run_checks_everything_and_changes_nothing(self):
        before = self.everything()
        report = self.run_rekey(dry_run=True)
        self.assertEqual(self.everything(), before)
        self.assertEqual(self.listing(), ['keys', 'secrets'])   # no staging or backup folder is left
        self.assertTrue(report['dry_run'])
        self.assertIsNone(report['backup'])
        self.assertEqual(report['tenants'], {'cafe1': {'rekeyed': 2, 'already_new': 0}, 'cafe2': {'rekeyed': 1, 'already_new': 0}})
        self.assertEqual(self.contents(self.old), VALUES)

    def test_a_dry_run_finds_the_value_that_was_changed_as_the_real_run_does(self):
        self.tamper('cafe1', 'admin_password')
        with self.assertRaises(SecretStoreError):
            self.run_rekey(dry_run=True)

    def test_a_run_never_trusts_a_folder_an_earlier_run_made_in_the_same_second(self):
        same_second = lambda: START   # noqa: E731
        first = self.run_rekey(clock=same_second)
        second = rekey(self.root, self.keys['new'], self.keys['old'], clock=same_second, wait_seconds=0.3)   # and back again
        first_backup, second_backup = Path(first['backup']), Path(second['backup'])
        self.assertEqual((first_backup.name, second_backup.name), ('secrets.before-rekey-20261111T120000Z', 'secrets.before-rekey-20261111T120000Z-2'))
        self.assertEqual(self.contents(EncryptedFileSecretStore(first_backup, self.keys['old'])), VALUES)   # the first run's files are as it left them
        self.assertEqual(self.contents(EncryptedFileSecretStore(second_backup, self.keys['new'])), VALUES)  # the second run kept what it replaced
        self.assertEqual(self.contents(self.old), VALUES)

    def test_a_backup_folder_that_is_there_already_is_left_as_it_is_and_the_old_files_go_to_another(self):
        stale = self.folder / 'secrets.before-rekey-20261111T120000Z'
        stale.mkdir()
        (stale / f'cafe1{SUFFIX}').write_text('half a file', encoding='utf-8')
        report = self.run_rekey(clock=lambda: START)
        self.assertEqual((stale / f'cafe1{SUFFIX}').read_text(encoding='utf-8'), 'half a file')
        self.assertTrue(report['backup'].endswith('-2'))
        self.assertEqual(self.contents(EncryptedFileSecretStore(Path(report['backup']), self.keys['old'])), VALUES)

    def test_a_scratch_folder_an_earlier_run_left_is_removed_by_a_real_run_and_kept_by_a_dry_run(self):
        left = self.folder / 'secrets.rekey-staging-20250101T000000Z'
        left.mkdir()
        (left / f'cafe1{SUFFIX}').write_text('values sealed under the new key', encoding='utf-8')
        self.run_rekey(dry_run=True)
        self.assertTrue(left.is_dir())     # a dry run changes nothing, beside the secrets folder as well
        self.run_rekey()
        self.assertFalse(left.exists())

    def test_the_scratch_folder_is_beside_the_secrets_and_never_inside_them(self):
        parents = []
        real_replace = secret_rekey._replace

        def noting(source, target):
            parents.append(Path(source).parent.parent)
            real_replace(source, target)

        with mock.patch.object(secret_rekey, '_replace', noting):
            self.run_rekey()
        self.assertEqual(set(parents), {self.folder})

    def test_the_name_of_the_backup_folder_is_made_from_the_time_in_utc(self):
        report = self.run_rekey(clock=lambda: datetime(2026, 11, 11, 21, 30, 15, tzinfo=timezone(timedelta(hours=9))))
        self.assertEqual(Path(report['backup']).name, 'secrets.before-rekey-20261111T123015Z')

    def test_a_file_that_is_not_a_secret_file_is_left_alone(self):
        notes = self.root / 'notes.json'
        notes.write_text('{"not": "a secret file"}', encoding='utf-8')
        self.run_rekey()
        self.assertEqual(notes.read_text(encoding='utf-8'), '{"not": "a secret file"}')
        self.assertEqual(self.contents(self.new), VALUES)


class RefusalTest(RekeyCase):
    def refused(self, message, **options):
        before = self.everything()
        listing = self.listing()
        with self.assertRaisesRegex(SecretStoreError, message) as caught:
            self.run_rekey(**options)
        for value in VALUES.values():
            self.assertNotIn(value, str(caught.exception))
        self.assertEqual(self.everything(), before)
        self.assertEqual(self.listing(), listing)   # no staging or backup folder is left
        self.assertEqual(self.contents(self.old), VALUES)

    def test_the_same_key_is_refused(self):
        before = self.everything()
        with self.assertRaisesRegex(SecretStoreError, 'differ'):
            rekey(self.root, self.keys['old'], self.keys['old'], clock=Clock())
        self.assertEqual(self.everything(), before)

    def test_a_key_of_the_wrong_size_is_refused(self):
        with self.assertRaises(SecretStoreError):
            rekey(self.root, self.keys['old'], b'short', clock=Clock())
        self.assertEqual(self.contents(self.old), VALUES)

    def test_a_key_that_is_not_exactly_32_bytes_of_bytes_is_refused_even_when_there_is_no_secrets_folder(self):
        missing = self.folder / 'nowhere'
        for wrong in (b'x' * 33, b'x' * 31, 'x' * 32, bytearray(32)):
            with self.subTest(key=type(wrong).__name__, size=len(wrong)):
                with self.assertRaisesRegex(SecretStoreError, '256 bits'):
                    rekey(missing, self.keys['old'], wrong, clock=Clock())
                with self.assertRaisesRegex(SecretStoreError, '256 bits'):
                    rekey(missing, wrong, self.keys['new'], clock=Clock())

    def test_a_file_that_neither_key_opens_stops_the_change_before_anything_is_changed(self):
        EncryptedFileSecretStore(self.root, self.keys['third']).put('cafe3', 'admin_password', Secret('THIRD-VALUE'))
        self.refused('cafe3')

    def test_a_file_that_is_not_a_file_of_the_store_stops_the_change(self):
        (self.root / f'cafe9{SUFFIX}').write_text('not json', encoding='utf-8')
        self.refused('cafe9')

    def test_a_file_that_has_the_format_of_another_store_stops_the_change(self):
        path = self.root / f'cafe9{SUFFIX}'
        key_id = key_id_of(self.keys['old'])
        for document in ({'format': 'other@1', 'key_id': key_id, 'values': {}}, {'format': FORMAT, 'key_id': key_id, 'values': ['a']},
                         {'format': FORMAT, 'key_id': 7, 'values': {}}, {'format': FORMAT, 'values': {}}, ['not', 'an', 'object']):
            with self.subTest(document=str(document)[:40]):
                path.write_text(json.dumps(document), encoding='utf-8')
                self.refused('cafe9')
                path.unlink()

    def test_a_file_that_is_not_shaped_as_the_store_writes_it_stops_the_change_even_when_it_names_the_new_key(self):
        new_id = key_id_of(self.keys['new'])
        for shape in ({'format': 'other@1', 'key_id': new_id, 'values': {}}, {'format': FORMAT, 'key_id': new_id, 'values': []},
                      {'format': FORMAT, 'values': {}}, {'values': {}, 'key_id': new_id}, {}, []):
            with self.subTest(shape=shape):
                stray = self.root / f'cafe9{SUFFIX}'
                stray.write_text(json.dumps(shape), encoding='utf-8')
                self.refused('cafe9')       # and no other tenant was changed before the refusal
                stray.unlink()

    def test_a_file_that_is_not_the_file_of_a_tenant_stops_the_change_whichever_key_it_has(self):
        document = {'format': FORMAT, 'values': {}}
        for stray in ('Stray', 'ab', 'cafe-1', 'x' * 30):
            for key_id in (key_id_of(self.keys['old']), key_id_of(self.keys['new'])):
                with self.subTest(stray=stray, key=key_id[:4]):
                    path = self.root / f'{stray}{SUFFIX}'
                    path.write_text(json.dumps(dict(document, key_id=key_id)), encoding='utf-8')
                    self.refused('not the secret file of a tenant')
                    path.unlink()

    def test_a_value_that_was_changed_stops_the_change_and_leaves_nothing_behind(self):
        self.tamper('cafe2', 'service/control_worker')
        before = self.everything()
        with self.assertRaisesRegex(SecretStoreError, 'nothing was changed'):
            self.run_rekey()
        self.assertEqual(self.everything(), before)
        self.assertEqual(self.listing(), ['keys', 'secrets'])

    def test_a_damaged_value_in_a_file_that_has_the_new_key_already_stops_the_change_before_the_first_file_is_replaced(self):
        self.new.put('cafe5', 'admin_password', Secret('FIFTH-VALUE'))      # what an earlier run that stopped halfway leaves
        self.tamper('cafe5', 'admin_password')
        before = self.everything()
        with self.assertRaisesRegex(SecretStoreError, 'nothing was changed'):
            self.run_rekey()
        self.assertEqual(self.everything(), before)
        self.assertEqual(self.listing(), ['keys', 'secrets'])      # no backup folder either
        self.assertEqual(self.contents(self.old), VALUES)

    def test_a_value_that_vanishes_while_it_is_read_stops_the_change(self):
        before = self.everything()
        with mock.patch.object(EncryptedFileSecretStore, 'get', return_value=None), self.assertRaisesRegex(SecretStoreError, 'vanished.*nothing was changed'):
            self.run_rekey()
        self.assertEqual(self.everything(), before)
        self.assertEqual(self.listing(), ['keys', 'secrets'])
        self.assertEqual(self.contents(self.old), VALUES)

    def test_a_value_that_does_not_read_back_under_the_new_key_stops_the_change_before_any_file_is_touched(self):
        with mock.patch.object(secret_rekey, '_same', return_value=False):
            self.refused('did not read back under the new key; nothing was changed')

    def test_a_value_that_does_not_read_back_after_the_change_is_reported_with_the_folder_of_the_old_files(self):
        real_same, calls = secret_rekey._same, []

        def fails_after_the_change(store, tenant_id, expected):
            calls.append(tenant_id)
            return real_same(store, tenant_id, expected) and len(calls) <= 2      # the two checks of the scratch folder pass

        with mock.patch.object(secret_rekey, '_same', fails_after_the_change):
            with self.assertRaisesRegex(SecretStoreError, r'did not read back after the change; the old files are in (.*before-rekey-[0-9TZ]+)') as caught:
                self.run_rekey()
        backup = Path(caught.exception.args[0].rsplit(' are in ', 1)[1])
        self.assertEqual(self.contents(EncryptedFileSecretStore(backup, self.keys['old'])), VALUES)

    def test_a_value_that_does_not_read_back_from_the_scratch_folder_stops_the_change_before_any_file_is_replaced(self):
        real_put = EncryptedFileSecretStore.put

        def garbling_put(store, tenant_id, name, secret):
            real_put(store, tenant_id, name, Secret(secret.reveal() + '!') if 'staging' in store._root.name else secret)

        with mock.patch.object(EncryptedFileSecretStore, 'put', garbling_put):
            self.refused('did not read back under the new key')

    def test_a_file_that_does_not_open_after_the_replacement_is_an_error_and_the_old_files_are_kept(self):
        real_replace = secret_rekey._replace

        def damaging(source, target):
            real_replace(source, target)
            tenant = Path(target).name[:-len(SUFFIX)]
            self.tamper(tenant, self.new.names(tenant)[0])

        with mock.patch.object(secret_rekey, '_replace', damaging), self.assertRaises(SecretStoreError):
            self.run_rekey()
        backups = [path for path in self.folder.iterdir() if 'before-rekey' in path.name]
        self.assertEqual(len(backups), 1)
        self.assertEqual(self.contents(EncryptedFileSecretStore(backups[0], self.keys['old'])), VALUES)

    def test_a_secret_store_that_another_process_is_writing_is_not_changed(self):
        with exclusive(self.root / LOCK_NAME, 1.0):
            self.refused('another process', wait_seconds=0.2)


class InterruptionTest(RekeyCase):
    def test_a_change_that_stopped_halfway_is_finished_by_running_it_again(self):
        real_replace = secret_rekey._replace
        calls = []

        def fails_at_the_second_file(source, target):
            calls.append(Path(target).name)
            if len(calls) == 2:
                raise OSError('the disk went away')
            real_replace(source, target)

        with mock.patch.object(secret_rekey, '_replace', fails_at_the_second_file), self.assertRaises(SecretStoreError) as caught:
            self.run_rekey()
        message = str(caught.exception)
        self.assertEqual(calls, [f'cafe1{SUFFIX}', f'cafe2{SUFFIX}'])
        self.assertIn('OSError', message)                       # the class of the error, never its text
        self.assertNotIn('the disk went away', message)
        self.assertIn('run the same command again', message)    # what to do, and where the old files are
        self.assertTrue((self.folder / 'secrets.before-rekey-20261111T120001Z').is_dir())
        self.assertIn('secrets.before-rekey-20261111T120001Z', message)
        self.assertEqual(self.contents(self.new, ('cafe1',)), {key: value for key, value in VALUES.items() if key[0] == 'cafe1'})
        self.assertEqual(self.contents(self.old, ('cafe2',)), {key: value for key, value in VALUES.items() if key[0] == 'cafe2'})
        self.assertEqual(sorted(path.name for path in self.folder.iterdir() if path.is_dir() and 'staging' in path.name), [])
        report = self.run_rekey()
        self.assertEqual(report['tenants'], {'cafe1': {'rekeyed': 0, 'already_new': 2}, 'cafe2': {'rekeyed': 1, 'already_new': 0}})
        self.assertEqual(self.contents(self.new), VALUES)
        self.assertTrue(Path(report['backup']).name.startswith('secrets.before-rekey-'))
        self.assertEqual(self.contents(EncryptedFileSecretStore(Path(report['backup']), self.keys['old']), ('cafe2',)),
                         {key: value for key, value in VALUES.items() if key[0] == 'cafe2'})   # the second run kept the file it replaced

    def test_a_disk_error_before_the_first_file_is_replaced_leaves_the_secrets_folder_as_it_was(self):
        def fails(source, target):
            raise PermissionError('the folder is read only')

        before = self.everything()
        with mock.patch.object(secret_rekey, '_copy', fails), self.assertRaisesRegex(SecretStoreError, r'PermissionError.*secrets folder was not changed') as caught:
            self.run_rekey()
        self.assertNotIn('read only', str(caught.exception))
        self.assertEqual({name: data for name, data in self.everything().items() if name.startswith('secrets')}, before)
        self.assertEqual(self.contents(self.old), VALUES)
        self.assertEqual(self.run_rekey()['tenants']['cafe1']['rekeyed'], 2)      # and the same command works once the cause is gone

    def test_a_secrets_folder_that_cannot_be_locked_for_a_disk_error_is_reported_as_an_error_of_the_store(self):
        with mock.patch.object(secret_rekey, 'exclusive', side_effect=PermissionError('no lock file')):
            with self.assertRaisesRegex(SecretStoreError, r'PermissionError.*secrets folder was not changed'):
                self.run_rekey(dry_run=True)

    def test_a_write_by_another_command_waits_for_the_whole_change(self):
        real_replace = secret_rekey._replace
        outcomes = []

        def writes_in_the_middle(source, target):
            try:
                self.old.put('cafe1', 'late_value', Secret('LATE-VALUE'))
                outcomes.append('written')
            except SecretStoreError as error:
                outcomes.append(str(error))
            real_replace(source, target)

        with mock.patch.object(secret_rekey, '_replace', writes_in_the_middle):
            self.run_rekey()
        self.assertTrue(outcomes)
        self.assertTrue(all('another process' in outcome for outcome in outcomes), outcomes)
        self.assertEqual(self.contents(self.new), VALUES)

    def test_a_writer_that_finishes_within_the_wait_time_does_not_stop_the_change(self):
        holding, release = threading.Event(), threading.Event()

        def hold():
            with exclusive(self.root / LOCK_NAME, 1.0):
                holding.set()
                release.wait(10)

        writer = threading.Thread(target=hold)
        writer.start()
        self.assertTrue(holding.wait(5))
        timer = threading.Timer(0.3, release.set)
        timer.start()
        try:
            self.run_rekey(wait_seconds=5.0)
        finally:
            release.set()
            timer.cancel()
            writer.join()
        self.assertEqual(self.contents(self.new), VALUES)

    def test_nothing_is_left_to_change_when_every_file_has_the_new_key_already(self):
        self.run_rekey()
        before = self.everything()
        report = self.run_rekey()
        self.assertEqual(report['tenants'], {'cafe1': {'rekeyed': 0, 'already_new': 2}, 'cafe2': {'rekeyed': 0, 'already_new': 1}})
        self.assertIsNone(report['backup'])
        self.assertEqual(self.everything(), before)


class PatienceTest(unittest.TestCase):
    """Windows refuses to open or replace a file for the moment another process has it open. The change repeats what it was refused."""

    def test_a_replacement_that_windows_refuses_for_a_moment_is_repeated(self):
        with mock.patch('os.replace', side_effect=[PermissionError('in use'), PermissionError('in use'), None]) as replace:
            secret_rekey._replace(Path('a'), Path('b'))
        self.assertEqual(replace.call_args_list, [mock.call(Path('a'), Path('b'))] * 3)

    def test_the_replacement_moves_the_file(self):
        with tempfile.TemporaryDirectory() as name:
            source, target = Path(name, 'source'), Path(name, 'target')
            source.write_text('new', encoding='utf-8')
            target.write_text('old', encoding='utf-8')
            secret_rekey._replace(source, target)
            self.assertFalse(source.exists())
            self.assertEqual(target.read_text(encoding='utf-8'), 'new')

    def test_a_file_that_windows_has_open_for_a_moment_is_read_again(self):
        real_read, calls = Path.read_text, []

        def flaky(path, *args, **kwargs):
            calls.append(path)
            if len(calls) == 1:
                raise PermissionError('in use')
            return real_read(path, *args, **kwargs)

        with tempfile.TemporaryDirectory() as name:
            path = Path(name, f'cafe1{SUFFIX}')
            path.write_text(json.dumps({'format': FORMAT, 'key_id': 'abc', 'values': {}}), encoding='utf-8')
            with mock.patch.object(Path, 'read_text', flaky):
                self.assertEqual(secret_rekey._key_id_of_file(path, 'cafe1'), 'abc')
        self.assertEqual(len(calls), 2)


class EdgeTest(RekeyCase):
    def test_a_folder_that_does_not_exist_has_nothing_to_change_and_is_not_made(self):
        missing = self.folder / 'nowhere'
        report = rekey(missing, self.keys['old'], self.keys['new'], clock=Clock())
        self.assertEqual(report['tenants'], {})
        self.assertFalse(missing.exists())

    def test_a_file_without_values_gets_the_new_key_too_so_that_the_folder_has_one_key(self):
        empty = self.root / f'cafe3{SUFFIX}'
        empty.write_text(json.dumps({'format': FORMAT, 'key_id': key_id_of(self.keys['old']), 'values': {}}), encoding='utf-8')
        report = self.run_rekey()
        self.assertEqual(report['tenants']['cafe3'], {'rekeyed': 0, 'already_new': 0})
        self.assertEqual(self.new.names('cafe3'), ())

    def test_the_key_id_in_a_file_is_the_one_the_report_names(self):
        document = json.loads((self.root / f'cafe1{SUFFIX}').read_text(encoding='utf-8'))
        self.assertEqual(document['key_id'], key_id_of(self.keys['old']))
        report = self.run_rekey()
        document = json.loads((self.root / f'cafe1{SUFFIX}').read_text(encoding='utf-8'))
        self.assertEqual(document['key_id'], report['new_key_id'])


if __name__ == '__main__':
    unittest.main()
