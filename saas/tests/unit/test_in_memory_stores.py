"""The in-memory leases, gateway accounts and ledger pass the same contract tests as the PostgreSQL stores."""

import unittest

from saas.tests.fakes import InMemoryGatewayAccounts, InMemoryLeases, InMemoryLedger, InMemoryRegistry, Journal
from saas.tests.gateway_contract import AccountContract, LedgerContract
from saas.tests.lease_contract import LeaseStoreContract


class InMemoryLeaseContractTest(LeaseStoreContract, unittest.TestCase):
    def make_store(self):
        registry = InMemoryRegistry()
        return InMemoryLeases(registry), registry


class InMemoryAccountContractTest(AccountContract, unittest.TestCase):
    def make_accounts(self):
        return InMemoryGatewayAccounts(Journal())


class InMemoryLedgerContractTest(LedgerContract, unittest.TestCase):
    def make_ledger(self):
        return InMemoryLedger()


if __name__ == '__main__':
    unittest.main()
