"""The encrypted secret store: the same contract as the development store, and no value readable in its files."""

import base64
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from saas.application.errors import SecretStoreError
from saas.domain.secret import Secret
from saas.infrastructure.encrypted_secret_store import (FORMAT, LOCK_NAME, SUFFIX, EncryptedFileSecretStore, exclusive, key_id_of, new_key_file,
                                                        patiently, read_key_file)
from saas.infrastructure.file_secret_store import FileSecretStore
from saas.tests.secret_store_contract import SecretStoreContract

VALUE = 'TOSS-SECRET-KEY-VALUE-0123456789'


class EncryptedCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.root, self.key_file = self.folder / 'secrets', self.folder / 'keys' / 'secret.key'
        new_key_file(self.key_file)
        self.store = EncryptedFileSecretStore(self.root, read_key_file(self.key_file))

    def stored_bytes(self):
        return b''.join(path.read_bytes() for path in sorted(self.root.rglob('*')) if path.is_file())


class EncryptedSecretStoreContractTest(SecretStoreContract, EncryptedCase):
    pass


class EncryptedSecretStoreTest(EncryptedCase):
    def test_the_files_hold_no_value_in_plain_text_or_in_base64(self):
        self.store.put('cafe1', 'connector/toss_place_42', Secret(VALUE))
        self.store.put('cafe1', 'admin_password', Secret('한글 비밀값'))
        stored = self.stored_bytes()
        for needle in (VALUE.encode(), base64.b64encode(VALUE.encode()), '한글 비밀값'.encode(), base64.b64encode('한글 비밀값'.encode())):
            self.assertNotIn(needle, stored)
        self.assertIn(b'connector/toss_place_42', stored)        # the name says what is kept, not what it is
        self.assertEqual(self.store.get('cafe1', 'connector/toss_place_42'), Secret(VALUE))

    def test_the_same_value_is_stored_differently_each_time(self):
        self.store.put('cafe1', 'a', Secret(VALUE))
        first = self.stored_bytes()
        self.store.put('cafe1', 'a', Secret(VALUE))
        self.assertNotEqual(self.stored_bytes(), first)

    def test_another_key_cannot_read_and_does_not_overwrite(self):
        self.store.put('cafe1', 'a', Secret(VALUE))
        other_file = self.folder / 'keys' / 'other.key'
        new_key_file(other_file)
        other = EncryptedFileSecretStore(self.root, read_key_file(other_file))
        before = self.stored_bytes()
        for call in (lambda: other.get('cafe1', 'a'), lambda: other.names('cafe1'), lambda: other.put('cafe1', 'b', Secret('x'))):
            with self.assertRaises(SecretStoreError) as caught:
                call()
            self.assertNotIn(VALUE, str(caught.exception))
        self.assertEqual(self.stored_bytes(), before)
        self.assertEqual(self.store.get('cafe1', 'a'), Secret(VALUE))

    def test_a_value_moved_to_another_name_or_tenant_is_not_accepted(self):
        self.store.put('cafe1', 'a', Secret(VALUE))
        self.store.put('cafe1', 'b', Secret('other value'))
        path = next(path for path in self.root.iterdir() if path.name.startswith('cafe1'))
        document = json.loads(path.read_text(encoding='utf-8'))
        document['values']['b'] = document['values']['a']
        path.write_text(json.dumps(document), encoding='utf-8')
        with self.assertRaises(SecretStoreError):
            self.store.get('cafe1', 'b')
        (self.root / path.name.replace('cafe1', 'cafe2')).write_text(path.read_text(encoding='utf-8'), encoding='utf-8')
        with self.assertRaises(SecretStoreError):
            self.store.get('cafe2', 'a')

    def test_a_changed_or_broken_file_is_an_error_not_a_missing_value(self):
        self.store.put('cafe1', 'a', Secret(VALUE))
        path = self.root / 'cafe1.secrets.json'
        document = json.loads(path.read_text(encoding='utf-8'))
        data = bytearray(base64.b64decode(document['values']['a']['data']))
        data[0] ^= 1
        document['values']['a']['data'] = base64.b64encode(bytes(data)).decode()
        path.write_text(json.dumps(document), encoding='utf-8')
        with self.assertRaises(SecretStoreError):
            self.store.get('cafe1', 'a')
        path.write_text('not json', encoding='utf-8')
        with self.assertRaises(SecretStoreError):
            self.store.get('cafe1', 'a')

    def test_the_file_of_the_development_store_is_not_read_as_a_secret(self):
        FileSecretStore(self.root).put('cafe1', 'a', Secret(VALUE))
        self.assertIsNone(self.store.get('cafe1', 'a'))            # another file name: the two stores never mix
        self.store.put('cafe1', 'a', Secret('encrypted value'))
        self.assertEqual(FileSecretStore(self.root).get('cafe1', 'a'), Secret(VALUE))

    def test_no_temporary_file_is_left_after_writing(self):
        for index in range(5):
            self.store.put('cafe1', f'name{index}', Secret('x'))
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), [LOCK_NAME, 'cafe1.secrets.json'])

    def test_stores_of_several_processes_do_not_lose_each_others_values(self):
        # Each store stands for one process of the control plane: it shares no lock in memory with the others.
        key, failures = read_key_file(self.key_file), []

        def write(worker):
            store = EncryptedFileSecretStore(self.root, key)
            try:
                for index in range(12):
                    store.put('cafe1', f'connector/w{worker}_{index}', Secret(f'{VALUE}-{worker}-{index}'))
            except Exception as error:  # reported by the assertion below, in the thread of the test
                failures.append(error)

        threads = [threading.Thread(target=write, args=(worker,)) for worker in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(failures, [])
        self.assertEqual(len(self.store.names('cafe1')), 72)
        self.assertEqual(self.store.get('cafe1', 'connector/w5_11'), Secret(f'{VALUE}-5-11'))

    def test_a_writer_that_does_not_get_its_turn_in_time_fails_and_writes_nothing(self):
        waiting = EncryptedFileSecretStore(self.root, read_key_file(self.key_file), wait_seconds=0.2)
        self.root.mkdir(parents=True)
        outcome = []

        def write():
            try:
                waiting.put('cafe1', 'a', Secret(VALUE))
            except Exception as error:  # looked at below, in the thread of the test
                outcome.append(error)

        with exclusive(self.root / LOCK_NAME, 5):                      # another process is writing
            writer = threading.Thread(target=write, daemon=True)
            writer.start()
            writer.join(timeout=3)                                     # a writer that never gives up must fail the test, not stop it
            self.assertFalse(writer.is_alive(), 'the writer is still waiting after its time')
            self.assertEqual([type(error) for error in outcome], [SecretStoreError])
            self.assertNotIn(VALUE, str(outcome[0]))
            self.assertEqual(waiting.names('cafe1'), ())               # reading does not wait for a writer
        waiting.put('cafe1', 'a', Secret(VALUE))
        self.assertEqual(waiting.get('cafe1', 'a'), Secret(VALUE))
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), [LOCK_NAME, 'cafe1.secrets.json'])


class KeyFileTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'keys' / 'secret.key'

    def test_a_new_key_is_256_bits_and_a_key_file_is_never_replaced(self):
        new_key_file(self.path)
        key = read_key_file(self.path)
        self.assertEqual(len(key), 32)
        with self.assertRaises(SecretStoreError):
            new_key_file(self.path)
        self.assertEqual(read_key_file(self.path), key)
        other = self.path.with_name('other.key')
        new_key_file(other)
        self.assertNotEqual(read_key_file(other), key)

    def test_a_missing_or_malformed_key_file_is_refused_without_showing_its_content(self):
        with self.assertRaises(SecretStoreError):
            read_key_file(self.path)
        self.path.parent.mkdir(parents=True)
        for content in ('', 'not base64 !!', base64.b64encode(b'short').decode(), base64.b64encode(b'x' * 33).decode()):
            self.path.write_text(content, encoding='utf-8')
            with self.subTest(content=content[:12]), self.assertRaises(SecretStoreError) as caught:
                read_key_file(self.path)
            if content:
                self.assertNotIn(content, str(caught.exception))

    def test_a_store_needs_a_key_of_the_right_length(self):
        for key in (b'', b'x' * 16, 'x' * 32, None):
            with self.subTest(key=key), self.assertRaises(SecretStoreError):
                EncryptedFileSecretStore(self.path.parent, key)


class KeyIdTest(unittest.TestCase):
    def test_the_key_id_of_a_key_is_fixed_because_every_file_ever_written_names_it(self):
        # A change of the prefix, the hash or the length makes every existing secret file look "written with another key".
        self.assertEqual(key_id_of(bytes(range(32))), 'a3b3442953423136')
        self.assertEqual(key_id_of(bytes(32)), 'a4f641aeaef60df2')

    def test_a_file_names_the_key_id_of_the_key_it_was_written_with(self):
        with tempfile.TemporaryDirectory() as name:
            EncryptedFileSecretStore(Path(name), bytes(range(32))).put('cafe1', 'admin_password', Secret('value'))
            document = json.loads(Path(name, f'cafe1{SUFFIX}').read_text(encoding='utf-8'))
            self.assertEqual((document['format'], document['key_id']), (FORMAT, 'a3b3442953423136'))


class PatientlyTest(unittest.TestCase):
    """Windows refuses to open or replace a file for the moment another process has it open. That moment passes."""

    def test_an_action_that_windows_refuses_for_a_moment_is_repeated_until_it_works(self):
        action = mock.Mock(side_effect=[PermissionError('in use'), PermissionError('in use'), 'done'])
        self.assertEqual(patiently(action), 'done')
        self.assertEqual(action.call_count, 3)

    def test_an_action_that_is_refused_for_good_fails_with_the_refusal_after_the_wait_time(self):
        action = mock.Mock(side_effect=PermissionError('locked for good'))
        with self.assertRaisesRegex(PermissionError, 'locked for good'):
            patiently(action, seconds=0.1)
        self.assertGreater(action.call_count, 1)

    def test_any_other_error_is_not_repeated(self):
        action = mock.Mock(side_effect=FileNotFoundError('gone'))
        with self.assertRaises(FileNotFoundError):
            patiently(action)
        self.assertEqual(action.call_count, 1)


if __name__ == '__main__':
    unittest.main()
