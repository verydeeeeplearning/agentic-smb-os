"""TenantLeasePort stored in the control-plane database.

One transaction per call: it takes an advisory lock on the lease key (so decisions about one lease never overlap, even
when no row exists yet), then locks the tenant row in shared mode. A status change of the tenant needs the same row, so a
suspension either commits before the lease decision, which then sees it, or waits until the lease decision is done."""

from collections.abc import Callable, Sequence

import psycopg

from saas.domain.lease import Lease
from saas.domain.tenant import Tenant
from saas.infrastructure.postgres_errors import translate_database_errors
from saas.infrastructure.postgres_support import TENANT_COLUMNS, checked_name, connection_options, tenant_from_row

_LEASE_COLUMNS = 'tenant_id, workload, holder, epoch, expires_at'


@translate_database_errors
class PostgresTenantLeases:
    def __init__(self, *, database: str = 'smb_os_control', host: str = '127.0.0.1', port: int = 54329, user: str = 'smb_os'):
        self._database = checked_name(database)
        self._connection = connection_options(host, port, user)

    def _connect(self):
        return psycopg.connect(dbname=self._database, **self._connection)

    def transact(self, tenant_id: str, workload: str, decide: Callable[[Tenant | None, Lease | None], Lease | None]) -> Lease | None:
        with self._connect() as connection, connection.transaction():
            connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))', [f'lease:{tenant_id}:{workload}'])
            row = connection.execute(f'SELECT {TENANT_COLUMNS} FROM tenants WHERE tenant_id = %s FOR SHARE', [tenant_id]).fetchone()
            current = connection.execute(f'SELECT {_LEASE_COLUMNS} FROM tenant_leases WHERE tenant_id = %s AND workload = %s',
                                         [tenant_id, workload]).fetchone()
            new = decide(tenant_from_row(row) if row else None, Lease(*current) if current else None)
            if new is not None:
                connection.execute(
                    'INSERT INTO tenant_leases (tenant_id, workload, holder, epoch, expires_at) VALUES (%s, %s, %s, %s, %s) '
                    'ON CONFLICT (tenant_id, workload) DO UPDATE SET holder = excluded.holder, epoch = excluded.epoch, '
                    'expires_at = excluded.expires_at',
                    [new.tenant_id, new.workload, new.holder, new.epoch, new.expires_at])
            return new

    def list_all(self) -> Sequence[Lease]:
        with self._connect() as connection:
            rows = connection.execute(f'SELECT {_LEASE_COLUMNS} FROM tenant_leases '
                                      'ORDER BY tenant_id COLLATE "C", workload COLLATE "C"').fetchall()
        return tuple(Lease(*row) for row in rows)
