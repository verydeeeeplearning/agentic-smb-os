"""RuntimeStorePort: a private schema and a login role for each tenant inside one shared runtime database.

The role owns its schema and nothing else. It cannot see the data of other tenants, create objects in the shared schema,
create roles or databases, or read the control plane (the tables there have no privilege for it). Its search path is its
own schema, so a checkpointer that creates its tables without a schema name creates them in the right place.

Every identifier is built from a validated tenant id and quoted by the driver, and every statement runs in one transaction,
so a failed creation leaves nothing behind."""

import re
from urllib.parse import quote

import psycopg
from psycopg import errors, sql

from saas.application.errors import RuntimeStoreExistsError
from saas.domain.secret import Secret
from saas.infrastructure.postgres_errors import translate_database_errors
from saas.infrastructure.postgres_support import checked_name, connection_options

_TENANT_ID = re.compile(r'[a-z][a-z0-9]{2,23}')
_ROLE_PREFIX, _SCHEMA_PREFIX = 'smb_os_rt_', 'rt_'


def _names(tenant_id: str) -> tuple[str, str]:
    if not isinstance(tenant_id, str) or not _TENANT_ID.fullmatch(tenant_id):
        raise ValueError(f'unsafe tenant id: {tenant_id!r}')
    return _ROLE_PREFIX + tenant_id, _SCHEMA_PREFIX + tenant_id


@translate_database_errors
class PostgresRuntimeStore:
    def __init__(self, *, database: str = 'smb_os_runtime_dev', host: str = '127.0.0.1', port: int = 54329, user: str = 'smb_os'):
        self._database, self._host, self._port = checked_name(database), host, port
        self._connection = connection_options(host, port, user)

    def _connect(self, **options):
        return psycopg.connect(dbname=self._database, **self._connection, **options)

    def ensure_database(self) -> None:
        """Create the shared runtime database if it is missing, closed to everybody except the roles that are granted access."""
        with psycopg.connect(dbname='postgres', autocommit=True, **self._connection) as admin:
            if admin.execute('SELECT 1 FROM pg_database WHERE datname = %s', [self._database]).fetchone() is None:
                admin.execute(sql.SQL("CREATE DATABASE {} OWNER {} ENCODING 'UTF8' TEMPLATE template0").format(
                    sql.Identifier(self._database), sql.Identifier(self._connection['user'])))

    def create(self, tenant_id: str, password: Secret) -> Secret:
        role, schema = _names(tenant_id)
        database = sql.Identifier(self._database)
        try:
            with self._connect() as connection, connection.transaction():
                taken = connection.execute('SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s) '
                                           'OR EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = %s)', [role, schema]).fetchone()[0]
                if taken:
                    raise RuntimeStoreExistsError(tenant_id)
                connection.execute(sql.SQL('CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION '
                                           'CONNECTION LIMIT 20').format(sql.Identifier(role), sql.Literal(password.reveal())))
                connection.execute(sql.SQL('CREATE SCHEMA {} AUTHORIZATION {}').format(sql.Identifier(schema), sql.Identifier(role)))
                connection.execute(sql.SQL('ALTER ROLE {} SET search_path = {}').format(sql.Identifier(role), sql.Identifier(schema)))
                connection.execute(sql.SQL('REVOKE CONNECT ON DATABASE {} FROM PUBLIC').format(database))
                connection.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO {}').format(database, sql.Identifier(role)))
        except (errors.DuplicateObject, errors.DuplicateSchema):
            raise RuntimeStoreExistsError(tenant_id) from None  # a concurrent call created it between the check and the statement
        return Secret(f'postgresql://{role}:{quote(password.reveal(), safe="")}@{self._host}:{self._port}/{self._database}')

    def drop(self, tenant_id: str) -> None:
        role, schema = _names(tenant_id)
        with self._connect(autocommit=True) as connection:
            if connection.execute('SELECT 1 FROM pg_roles WHERE rolname = %s', [role]).fetchone() is not None:
                connection.execute(sql.SQL('ALTER ROLE {} NOLOGIN').format(sql.Identifier(role)))  # no new session while it is removed
                connection.execute('SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = %s', [role])
            connection.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(schema)))
            if connection.execute('SELECT 1 FROM pg_roles WHERE rolname = %s', [role]).fetchone() is not None:
                connection.execute(sql.SQL('DROP OWNED BY {}').format(sql.Identifier(role)))
                connection.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(role)))
