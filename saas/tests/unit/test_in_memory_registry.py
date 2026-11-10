"""The in-memory registry used by the unit tests obeys the same contract as the PostgreSQL one."""

import unittest

from saas.tests.fakes import InMemoryRegistry
from saas.tests.registry_contract import RegistryContract


class InMemoryRegistryContractTest(RegistryContract, unittest.TestCase):
    def make_registry(self):
        return InMemoryRegistry()


if __name__ == '__main__':
    unittest.main()
