"""Scratch databases on the isolated local cluster for integration tests. Each helper skips the test when PostgreSQL is down."""

import unittest
from uuid import uuid4

import psycopg

from saas.infrastructure.postgres_registry import PostgresTenantRegistry

HOST, PORT, USER = '127.0.0.1', 54329, 'smb_os'


def admin_connection(database='postgres'):
    return psycopg.connect(dbname=database, host=HOST, port=PORT, user=USER, autocommit=True)


def drop_database(database: str) -> None:
    with admin_connection() as connection:
        connection.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')


def scratch_control_database(test: unittest.TestCase) -> str:
    """A fresh control-plane database with every table; removed when the test ends."""
    database = 'smb_os_ctl_unittest_' + uuid4().hex[:8]
    registry = PostgresTenantRegistry(database=database)
    try:
        registry.ensure_schema()
    except psycopg.OperationalError as error:
        raise unittest.SkipTest(f'local PostgreSQL is not available: {error}')
    test.addCleanup(drop_database, database)
    return database


def scratch_runtime_database(test: unittest.TestCase) -> str:
    database = 'smb_os_rt_unittest_' + uuid4().hex[:8]
    try:
        with admin_connection() as connection:
            connection.execute(f'CREATE DATABASE "{database}" ENCODING \'UTF8\' TEMPLATE template0')
    except psycopg.OperationalError as error:
        raise unittest.SkipTest(f'local PostgreSQL is not available: {error}')
    test.addCleanup(drop_database, database)
    return database
