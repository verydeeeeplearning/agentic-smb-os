"""Adapter failures reach the application as ExternalSystemError, with the driver error kept as the cause."""

import unittest

import psycopg

from saas.application.errors import DatabaseOperationError, ExternalSystemError, OdooCommandError, TenantNotFoundError
from saas.infrastructure.postgres_errors import translate_database_errors
from saas.infrastructure.postgres_registry import PostgresTenantRegistry
from saas.infrastructure.postgres_tenant_database import PostgresTenantDatabase


@translate_database_errors
class Sample:
    def fails(self):
        raise psycopg.errors.UniqueViolation('duplicate key value\nDETAIL: Key (secret)=(hunter2) already exists')

    def domain_error(self):
        raise TenantNotFoundError('cafe1')

    def works(self):
        return 'ok'

    def _private(self):
        raise psycopg.errors.UniqueViolation('left alone')

    @staticmethod
    def helper():
        return 'static'


class TranslateDatabaseErrorsTest(unittest.TestCase):
    def test_a_driver_error_becomes_a_database_operation_error_that_keeps_its_cause(self):
        with self.assertRaises(DatabaseOperationError) as raised:
            Sample().fails()
        self.assertIsInstance(raised.exception, ExternalSystemError)
        self.assertIsInstance(raised.exception.__cause__, psycopg.errors.UniqueViolation)

    def test_only_the_first_line_of_the_driver_message_is_kept(self):
        with self.assertRaises(DatabaseOperationError) as raised:
            Sample().fails()
        self.assertNotIn('hunter2', str(raised.exception))
        self.assertIn('duplicate key value', str(raised.exception))

    def test_other_errors_return_values_private_methods_and_static_methods_are_untouched(self):
        sample = Sample()
        with self.assertRaises(TenantNotFoundError):
            sample.domain_error()
        self.assertEqual((sample.works(), sample.helper(), Sample.helper()), ('ok', 'static', 'static'))
        with self.assertRaises(psycopg.errors.UniqueViolation):
            sample._private()

    def test_an_unreachable_database_is_reported_as_an_external_system_error(self):
        unreachable = dict(host='127.0.0.1', port=1)  # nothing listens on port 1
        with self.assertRaises(DatabaseOperationError):
            PostgresTenantRegistry(**unreachable).get('cafe1')
        with self.assertRaises(DatabaseOperationError):
            PostgresTenantDatabase(filestore_root='.', **unreachable).exists('smb_os_t_cafe1')

    def test_a_failed_odoo_command_is_an_external_system_error(self):
        self.assertTrue(issubclass(OdooCommandError, ExternalSystemError))


if __name__ == '__main__':
    unittest.main()
