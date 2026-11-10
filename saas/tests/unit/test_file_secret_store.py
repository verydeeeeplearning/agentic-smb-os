"""FileSecretStore and the random generator. Uses a temporary folder only."""

import json
import tempfile
import unittest
from pathlib import Path

from saas.domain.secret import Secret
from saas.infrastructure.file_secret_store import FileSecretStore
from saas.infrastructure.system_services import RandomSecretGenerator, SystemClock


class FileSecretStoreTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name) / 'secrets'
        self.store = FileSecretStore(self.root)

    def test_a_stored_secret_is_read_back_and_other_names_are_kept_on_overwrite(self):
        self.store.put('cafe1', 'admin_password', Secret('one'))
        self.store.put('cafe1', 'service/control_worker', Secret('two'))
        self.store.put('cafe1', 'admin_password', Secret('three'))
        self.assertEqual(self.store.get('cafe1', 'admin_password'), Secret('three'))
        self.assertEqual(self.store.get('cafe1', 'service/control_worker'), Secret('two'))

    def test_missing_values_are_none(self):
        self.assertIsNone(self.store.get('cafe1', 'admin_password'))
        self.store.put('cafe1', 'a', Secret('x'))
        self.assertIsNone(self.store.get('cafe1', 'b'))
        self.assertIsNone(self.store.get('cafe2', 'a'))

    def test_tenants_do_not_share_a_file(self):
        self.store.put('cafe1', 'a', Secret('one'))
        self.store.put('cafe2', 'a', Secret('two'))
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ['cafe1.json', 'cafe2.json'])

    def test_delete_all_removes_only_that_tenant_and_can_be_repeated(self):
        self.store.put('cafe1', 'a', Secret('one'))
        self.store.put('cafe2', 'a', Secret('two'))
        self.store.delete_all('cafe1')
        self.store.delete_all('cafe1')
        self.assertIsNone(self.store.get('cafe1', 'a'))
        self.assertEqual(self.store.get('cafe2', 'a'), Secret('two'))

    def test_no_temporary_file_is_left_after_writing(self):
        for index in range(5):
            self.store.put('cafe1', f'name{index}', Secret('x'))
        self.assertEqual([path.name for path in self.root.iterdir()], ['cafe1.json'])
        self.assertEqual(len(json.loads((self.root / 'cafe1.json').read_text())), 5)

    def test_unsafe_tenant_ids_and_names_are_refused(self):
        for tenant_id in ('../x', 'Cafe1', 'ab', 'cafe/1', ''):
            with self.subTest(tenant_id=tenant_id):
                with self.assertRaises(ValueError):
                    self.store.put(tenant_id, 'a', Secret('x'))
                with self.assertRaises(ValueError):
                    self.store.get(tenant_id, 'a')
        for name in ('', '../x', 'Upper', 'a b'):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    self.store.put('cafe1', name, Secret('x'))


class SystemServicesTest(unittest.TestCase):
    def test_generated_secrets_are_long_and_different(self):
        generator = RandomSecretGenerator()
        values = {generator.new_secret().reveal() for _ in range(20)}
        self.assertEqual(len(values), 20)
        self.assertTrue(all(len(value) >= 32 for value in values))

    def test_the_clock_is_timezone_aware(self):
        self.assertIsNotNone(SystemClock().now().tzinfo)


if __name__ == '__main__':
    unittest.main()
