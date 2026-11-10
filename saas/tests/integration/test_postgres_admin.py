"""PostgresDatabaseAdmin against the isolated local cluster (port 54329). Skipped when it is not running."""

import unittest
from uuid import uuid4

import psycopg

from saas.infrastructure.postgres_admin import PostgresDatabaseAdmin


class PostgresDatabaseAdminTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.admin = PostgresDatabaseAdmin()
        try:
            cls.admin.database_exists('postgres')
        except psycopg.OperationalError as error:
            raise unittest.SkipTest(f'local PostgreSQL is not available: {error}')

    def test_create_exists_and_drop(self):
        name = 'smb_os_tpl_unittest_' + uuid4().hex[:8]
        self.addCleanup(self.admin.drop_database, name)
        self.assertFalse(self.admin.database_exists(name))
        self.admin.create_database(name)
        self.assertTrue(self.admin.database_exists(name))
        self.admin.drop_database(name)
        self.assertFalse(self.admin.database_exists(name))

    def test_dropping_a_missing_database_is_not_an_error(self):
        self.admin.drop_database('smb_os_tpl_unittest_missing_' + uuid4().hex[:8])

    def test_unsafe_names_never_reach_sql(self):
        for bad in ('x"; DROP DATABASE postgres; --', 'Upper', '', 'a' * 64, '1abc'):
            with self.subTest(name=bad):
                with self.assertRaises(ValueError):
                    self.admin.database_exists(bad)
                with self.assertRaises(ValueError):
                    self.admin.create_database(bad)

    def test_unsafe_country_codes_are_refused(self):
        with self.assertRaises(ValueError):
            self.admin.set_company_country('smb_os_tpl_unittest_x', "KR'; --")


if __name__ == '__main__':
    unittest.main()
