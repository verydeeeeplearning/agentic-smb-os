"""PostgresTenantRegistry against the isolated local cluster, on a scratch control database. Skipped when PostgreSQL is down."""

import unittest
from uuid import uuid4

import psycopg

from saas.infrastructure.postgres_registry import PostgresTenantRegistry
from saas.tests.registry_contract import RegistryContract


def _drop(database: str) -> None:
    with psycopg.connect(dbname='postgres', host='127.0.0.1', port=54329, user='smb_os', autocommit=True) as connection:
        connection.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')


class PostgresRegistryContractTest(RegistryContract, unittest.TestCase):
    def make_registry(self):
        database = 'smb_os_ctl_unittest_' + uuid4().hex[:8]
        registry = PostgresTenantRegistry(database=database)
        try:
            registry.ensure_schema()
        except psycopg.OperationalError as error:
            raise unittest.SkipTest(f'local PostgreSQL is not available: {error}')
        self.addCleanup(_drop, database)
        return registry

    def test_ensure_schema_can_be_repeated(self):
        self.registry.ensure_schema()
        self.registry.ensure_schema()

    def test_unsafe_database_names_are_refused(self):
        for bad in ('x"; DROP DATABASE postgres; --', 'Upper', '', 'a' * 64):
            with self.subTest(name=bad):
                with self.assertRaises(ValueError):
                    PostgresTenantRegistry(database=bad)


if __name__ == '__main__':
    unittest.main()
