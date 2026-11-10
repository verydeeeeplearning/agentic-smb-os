"""PostgreSQL adapter for DatabaseAdminPort. Database names are validated before they reach any SQL."""

import re

import psycopg
from psycopg import sql

from saas.infrastructure.postgres_errors import translate_database_errors

_NAME = re.compile(r'[a-z][a-z0-9_]{0,62}')
_COUNTRY = re.compile(r'[A-Z]{2}')


def _checked(name: str) -> str:
    if not _NAME.fullmatch(name):
        raise ValueError(f'unsafe database name: {name!r}')
    return name


@translate_database_errors
class PostgresDatabaseAdmin:
    def __init__(self, *, host: str = '127.0.0.1', port: int = 54329, user: str = 'smb_os'):
        self._connection = dict(host=host, port=port, user=user, connect_timeout=5, autocommit=True)

    def _connect(self, database: str = 'postgres'):
        return psycopg.connect(dbname=database, **self._connection)

    def database_exists(self, name: str) -> bool:
        with self._connect() as connection:
            return connection.execute('SELECT 1 FROM pg_database WHERE datname = %s', [_checked(name)]).fetchone() is not None

    def create_database(self, name: str) -> None:
        statement = sql.SQL("CREATE DATABASE {} OWNER {} ENCODING 'UTF8' TEMPLATE template0").format(
            sql.Identifier(_checked(name)), sql.Identifier(self._connection['user']))
        with self._connect() as connection:
            connection.execute(statement)

    def drop_database(self, name: str) -> None:
        with self._connect() as connection:
            connection.execute(sql.SQL('DROP DATABASE IF EXISTS {}').format(sql.Identifier(_checked(name))))

    def set_company_country(self, name: str, country_code: str) -> None:
        if not _COUNTRY.fullmatch(country_code):
            raise ValueError(f'unsafe country code: {country_code!r}')
        with self._connect(_checked(name)) as connection:
            updated = connection.execute(
                'UPDATE res_partner SET country_id = (SELECT id FROM res_country WHERE code = %s) '
                'WHERE id = (SELECT partner_id FROM res_company WHERE id = 1) '
                'AND EXISTS (SELECT 1 FROM res_country WHERE code = %s)', [country_code, country_code]).rowcount
        if updated != 1:
            raise RuntimeError(f'could not set the country {country_code} on the main company of {name}')

    def installed_modules(self, name: str) -> frozenset[str]:
        with self._connect(_checked(name)) as connection:
            rows = connection.execute("SELECT name FROM ir_module_module WHERE state = 'installed'").fetchall()
        return frozenset(row[0] for row in rows)
