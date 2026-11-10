"""Leases, gateway accounts and the usage ledger in PostgreSQL, on a scratch control database. Skipped when PostgreSQL is down."""

import unittest

import psycopg

from saas.domain.secret import Secret
from saas.infrastructure.postgres_gateway import PostgresGatewayAccounts, PostgresUsageLedger
from saas.infrastructure.postgres_registry import PostgresTenantRegistry
from saas.infrastructure.postgres_tenant_leases import PostgresTenantLeases
from saas.tests.gateway_contract import AccountContract, LedgerContract
from saas.tests.integration.pg_scratch import HOST, PORT, USER, scratch_control_database
from saas.tests.lease_contract import LeaseStoreContract, register_active


class PostgresLeaseContractTest(LeaseStoreContract, unittest.TestCase):
    def make_store(self):
        database = scratch_control_database(self)
        return PostgresTenantLeases(database=database), PostgresTenantRegistry(database=database)

    def test_a_lease_row_is_locked_together_with_its_tenant_so_a_suspension_cannot_slip_in_between(self):
        active = register_active(self.registry)
        database = self.leases._database
        with psycopg.connect(dbname=database, host=HOST, port=PORT, user=USER) as other:
            # A concurrent suspension holds the tenant row; the lease transaction must wait for it and then see the new status.
            other.execute("UPDATE tenants SET status = 'suspended' WHERE tenant_id = %s", [active.tenant_id])
            seen = []
            import threading
            thread = threading.Thread(target=lambda: self.leases.transact(
                'cafe1', 'monitor:m1', lambda tenant, current: seen.append(tenant.status.value)))
            thread.start()
            thread.join(0.3)
            self.assertTrue(thread.is_alive(), 'the lease transaction should wait for the suspension to finish')
            other.commit()
            thread.join(5)
        self.assertEqual(seen, ['suspended'])


class PostgresAccountContractTest(AccountContract, unittest.TestCase):
    def make_accounts(self):
        self.database = scratch_control_database(self)
        return PostgresGatewayAccounts(database=self.database)

    def test_the_token_is_never_stored_as_it_is(self):
        self.accounts.open('cafe1', Secret('tok-PLAIN-CANARY-0123'), 100)
        with psycopg.connect(dbname=self.database, host=HOST, port=PORT, user=USER) as connection:
            rows = connection.execute('SELECT * FROM gateway_accounts').fetchall()
        self.assertEqual(len(rows), 1)
        self.assertNotIn('tok-PLAIN-CANARY-0123', repr(rows))

    def test_a_negative_limit_is_refused_by_the_database(self):
        with self.assertRaises(Exception):
            self.accounts.open('cafe1', Secret('tok-1'), -1)


class PostgresLedgerContractTest(LedgerContract, unittest.TestCase):
    def make_ledger(self):
        return PostgresUsageLedger(database=scratch_control_database(self))

    def test_the_ledger_survives_the_closing_of_an_account_because_it_records_what_was_spent(self):
        database = self.ledger._database
        accounts = PostgresGatewayAccounts(database=database)
        accounts.open('cafe1', Secret('tok-1'), 1000)
        self.record('call-1', reserve=100)
        accounts.close('cafe1')
        self.assertEqual(self.ledger.usage('cafe1', '2026-11').held_micro_usd, 100)


if __name__ == '__main__':
    unittest.main()
