"""PostgresRuntimeStore: one private schema and one login role per tenant, on a scratch runtime database.

The point of these tests is what a tenant's own credentials cannot do. Skipped when PostgreSQL is down."""

import unittest
from urllib.parse import urlsplit

import psycopg

from saas.application.errors import RuntimeStoreExistsError
from saas.domain.secret import Secret
from saas.infrastructure.postgres_runtime_store import PostgresRuntimeStore
from saas.tests.integration.pg_scratch import HOST, PORT, admin_connection, scratch_control_database, scratch_runtime_database


class PostgresRuntimeStoreTest(unittest.TestCase):
    def setUp(self):
        self.database = scratch_runtime_database(self)
        self.store = PostgresRuntimeStore(database=self.database)
        self.addCleanup(self.drop_all)

    def drop_all(self):
        for tenant_id in ('cafe1', 'shop2'):
            self.store.drop(tenant_id)

    def create(self, tenant_id='cafe1', password='pw-0123456789abcdef'):
        return self.store.create(tenant_id, Secret(password))

    def connect(self, dsn: Secret, **options):
        return psycopg.connect(dsn.reveal(), connect_timeout=5, **options)

    def test_the_connection_string_logs_in_as_a_role_of_that_tenant_and_lands_in_its_schema(self):
        dsn = self.create()
        parts = urlsplit(dsn.reveal())
        self.assertEqual((parts.username, parts.hostname, parts.port, parts.path.lstrip('/')), ('smb_os_rt_cafe1', HOST, PORT, self.database))
        with self.connect(dsn) as connection:
            self.assertEqual(connection.execute('SELECT current_schema(), current_user').fetchone(), ('rt_cafe1', 'smb_os_rt_cafe1'))

    def test_the_tenant_can_create_and_use_its_own_tables_the_way_the_checkpointer_does(self):
        with self.connect(self.create()) as connection:
            connection.execute('CREATE TABLE checkpoints (id int PRIMARY KEY, body text)')
            connection.execute("INSERT INTO checkpoints VALUES (1, 'state')")
            self.assertEqual(connection.execute('SELECT body FROM checkpoints').fetchone(), ('state',))

    def test_the_tenant_can_take_advisory_locks_in_its_own_session(self):
        with self.connect(self.create()) as connection:
            self.assertTrue(connection.execute('SELECT pg_try_advisory_lock(42)').fetchone()[0])

    def test_one_tenant_cannot_read_write_or_see_the_data_of_another(self):
        first, second = self.create('cafe1'), self.create('shop2', 'pw-other-0123456789')
        with self.connect(first) as one:
            one.execute('CREATE TABLE secrets_of_cafe1 (v text)')
            one.execute("INSERT INTO secrets_of_cafe1 VALUES ('only for cafe1')")
        with self.connect(second) as two:
            for statement in ('SELECT * FROM rt_cafe1.secrets_of_cafe1', "INSERT INTO rt_cafe1.secrets_of_cafe1 VALUES ('x')",
                              'CREATE TABLE rt_cafe1.planted (v text)', 'DROP TABLE rt_cafe1.secrets_of_cafe1'):
                with self.subTest(statement=statement):
                    with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                        two.execute(statement)
                    two.rollback()

    def test_a_tenant_cannot_create_objects_in_the_shared_schema_or_other_roles_or_databases(self):
        with self.connect(self.create(), autocommit=True) as connection:  # autocommit, so CREATE DATABASE is judged on privilege alone
            for statement in ('CREATE TABLE public.shared (v text)', 'CREATE ROLE intruder LOGIN', 'CREATE DATABASE intruder'):
                with self.subTest(statement=statement):
                    with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                        connection.execute(statement)

    def test_a_tenant_cannot_read_the_control_plane(self):
        control = scratch_control_database(self)
        dsn = self.create()
        parts = urlsplit(dsn.reveal())
        with psycopg.connect(dbname=control, host=HOST, port=PORT, user=parts.username, password=parts.password, connect_timeout=5) as connection:
            for table in ('tenants', 'gateway_accounts', 'model_calls', 'tenant_leases'):
                with self.subTest(table=table):
                    with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                        connection.execute(f'SELECT * FROM public.{table}')  # the search path hides public, so name it
                    connection.rollback()

    def test_creating_again_is_refused_and_leaves_the_first_store_working(self):
        first = self.create()
        with self.assertRaises(RuntimeStoreExistsError):
            self.create(password='pw-different-0123456789')
        with self.connect(first) as connection:
            self.assertEqual(connection.execute('SELECT 1').fetchone(), (1,))

    def test_a_schema_left_behind_blocks_creation_and_nothing_else_is_created(self):
        with admin_connection(self.database) as connection:
            connection.execute('CREATE SCHEMA rt_cafe1')
        with self.assertRaises(RuntimeStoreExistsError):
            self.create()
        with admin_connection() as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM pg_roles WHERE rolname = 'smb_os_rt_cafe1'").fetchone())

    def test_a_password_with_quotes_and_symbols_works(self):
        dsn = self.create(password="p'w\"%&=+/;--0123456789")
        with self.connect(dsn) as connection:
            self.assertEqual(connection.execute('SELECT 1').fetchone(), (1,))

    def test_dropping_removes_the_role_the_schema_and_open_sessions(self):
        dsn = self.create()
        session = self.connect(dsn)
        session.execute('CREATE TABLE t (v int)')
        session.commit()
        self.store.drop('cafe1')
        with self.assertRaises(psycopg.OperationalError):
            session.execute('SELECT 1')
        with self.assertRaises(psycopg.OperationalError):
            self.connect(dsn)
        with admin_connection(self.database) as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM pg_namespace WHERE nspname = 'rt_cafe1'").fetchone())
            self.assertIsNone(connection.execute("SELECT 1 FROM pg_roles WHERE rolname = 'smb_os_rt_cafe1'").fetchone())

    def test_dropping_one_tenant_leaves_the_other_untouched(self):
        self.create('cafe1')
        other = self.create('shop2', 'pw-other-0123456789')
        self.store.drop('cafe1')
        with self.connect(other) as connection:
            self.assertEqual(connection.execute('SELECT current_schema()').fetchone(), ('rt_shop2',))

    def test_dropping_something_that_does_not_exist_is_harmless_and_so_is_dropping_twice(self):
        self.store.drop('ghost')
        self.create()
        self.store.drop('cafe1')
        self.store.drop('cafe1')

    def test_a_store_can_be_created_again_after_it_was_dropped(self):
        self.create()
        self.store.drop('cafe1')
        with self.connect(self.create(password='pw-second-0123456789')) as connection:
            self.assertEqual(connection.execute('SELECT current_schema()').fetchone(), ('rt_cafe1',))

    def test_unsafe_tenant_ids_and_database_names_are_refused(self):
        for bad in ('x"; DROP SCHEMA public; --', 'Upper', '', 'a' * 40, 'a b'):
            with self.subTest(tenant=bad):
                with self.assertRaises(ValueError):
                    self.store.create(bad, Secret('pw-0123456789'))
                with self.assertRaises(ValueError):
                    self.store.drop(bad)
        for bad in ('x"; --', 'Upper', ''):
            with self.assertRaises(ValueError):
                PostgresRuntimeStore(database=bad)


if __name__ == '__main__':
    unittest.main()
