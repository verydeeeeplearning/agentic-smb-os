"""FileSecretStore (the contract every secret store keeps, plus what is its own) and the random generator. Uses a temporary folder only."""

import json
import tempfile
import unittest
from pathlib import Path

from saas.domain.secret import Secret
from saas.infrastructure.file_secret_store import FileSecretStore
from saas.infrastructure.system_services import RandomSecretGenerator, SystemClock
from saas.tests.secret_store_contract import SecretStoreContract


class FileSecretStoreTest(SecretStoreContract, unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name) / 'secrets'
        self.store = FileSecretStore(self.root)

    def test_tenants_do_not_share_a_file(self):
        self.store.put('cafe1', 'a', Secret('one'))
        self.store.put('cafe2', 'a', Secret('two'))
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ['cafe1.json', 'cafe2.json'])

    def test_no_temporary_file_is_left_after_writing(self):
        for index in range(5):
            self.store.put('cafe1', f'name{index}', Secret('x'))
        self.assertEqual([path.name for path in self.root.iterdir()], ['cafe1.json'])
        self.assertEqual(len(json.loads((self.root / 'cafe1.json').read_text())), 5)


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
