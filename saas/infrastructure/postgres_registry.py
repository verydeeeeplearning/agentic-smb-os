"""TenantRegistryPort stored in a PostgreSQL database of its own (the control-plane database).

The uniqueness of request keys and tenant ids is enforced by the database, so concurrent callers cannot both win."""

from datetime import datetime

import psycopg
from psycopg import errors, sql
from psycopg.types.json import Jsonb

from saas.application.errors import (IdempotencyConflictError, PackageRevisionConflictError, PackageRevisionOrderError,
                                     TenantAlreadyExistsError, TenantNotFoundError)
from saas.domain.acceptance import AcceptanceRecord, CheckResult
from saas.domain.backup import BackupRecord, RestoreCheck
from saas.domain.config_summary import ConfigSummary, DeliverySnapshot
from saas.domain.package import PackageSpec
from saas.domain.tenant import Tenant
from saas.infrastructure.postgres_errors import translate_database_errors
from saas.infrastructure.postgres_support import (CONTROL_SCHEMA, TENANT_COLUMNS, TENANT_UPDATES, checked_name, connection_options,
                                                  tenant_from_row, tenant_values)

_ATTEMPTS = 3
_SNAPSHOT_COLUMNS = 'event, package_revision, code_version, module_versions, summary, error, recorded_at'


@translate_database_errors
class PostgresTenantRegistry:
    def __init__(self, *, database: str = 'smb_os_control', host: str = '127.0.0.1', port: int = 54329, user: str = 'smb_os'):
        self._database = checked_name(database)
        self._connection = connection_options(host, port, user)

    def _connect(self, database: str | None = None):
        return psycopg.connect(dbname=database or self._database, **self._connection)

    def ensure_schema(self) -> None:
        """Create the control-plane database and its tables if they are missing. Safe to repeat."""
        with psycopg.connect(dbname='postgres', autocommit=True, **self._connection) as admin:
            if admin.execute('SELECT 1 FROM pg_database WHERE datname = %s', [self._database]).fetchone() is None:
                admin.execute(sql.SQL("CREATE DATABASE {} OWNER {} ENCODING 'UTF8' TEMPLATE template0").format(
                    sql.Identifier(self._database), sql.Identifier(self._connection['user'])))
        with self._connect() as connection:
            connection.execute(CONTROL_SCHEMA)

    def register(self, request_key: str, fingerprint: str, tenant: Tenant) -> tuple[Tenant, bool]:
        for _ in range(_ATTEMPTS):
            try:
                with self._connect() as connection, connection.transaction():
                    return self._register(connection, request_key, fingerprint, tenant)
            except errors.UniqueViolation:
                continue  # a concurrent caller registered this key first; the next pass finds it
        raise RuntimeError(f'could not register request key {request_key!r} after {_ATTEMPTS} attempts')

    def _register(self, connection, request_key: str, fingerprint: str, tenant: Tenant) -> tuple[Tenant, bool]:
        known = self._known_tenant(connection, request_key, fingerprint)
        if known is not None:
            return known, False
        placeholders = ', '.join(['%s'] * len(TENANT_COLUMNS.split(',')))
        inserted = connection.execute(
            f'INSERT INTO tenants ({TENANT_COLUMNS}) VALUES ({placeholders}) ON CONFLICT (tenant_id) DO NOTHING RETURNING tenant_id',
            tenant_values(tenant)).fetchone()
        if inserted is None:
            known = self._known_tenant(connection, request_key, fingerprint)  # the other caller may have just committed this key
            if known is not None:
                return known, False
            if self._replace_failed(connection, tenant) is None:
                raise TenantAlreadyExistsError(tenant.tenant_id)
        connection.execute('INSERT INTO request_keys (request_key, fingerprint, tenant_id) VALUES (%s, %s, %s)',
                           [request_key, fingerprint, tenant.tenant_id])
        return tenant, True

    @staticmethod
    def _known_tenant(connection, request_key: str, fingerprint: str) -> Tenant | None:
        known = connection.execute('SELECT fingerprint, tenant_id FROM request_keys WHERE request_key = %s', [request_key]).fetchone()
        if known is None:
            return None
        if known[0] != fingerprint:
            raise IdempotencyConflictError(request_key)
        return tenant_from_row(connection.execute(f'SELECT {TENANT_COLUMNS} FROM tenants WHERE tenant_id = %s', [known[1]]).fetchone())

    @staticmethod
    def _replace_failed(connection, tenant: Tenant):
        row = tenant_values(tenant)
        return connection.execute(f"UPDATE tenants SET {TENANT_UPDATES} WHERE tenant_id = %s AND status = 'failed' RETURNING tenant_id",
                                  [*row[1:], row[0]]).fetchone()

    def get(self, tenant_id: str) -> Tenant | None:
        with self._connect() as connection:
            row = connection.execute(f'SELECT {TENANT_COLUMNS} FROM tenants WHERE tenant_id = %s', [tenant_id]).fetchone()
        return tenant_from_row(row) if row else None

    def save(self, tenant: Tenant) -> None:
        row = tenant_values(tenant)
        with self._connect() as connection:
            updated = connection.execute(f'UPDATE tenants SET {TENANT_UPDATES} WHERE tenant_id = %s', [*row[1:], row[0]]).rowcount
        if updated != 1:
            raise TenantNotFoundError(tenant.tenant_id)

    def list_all(self) -> tuple[Tenant, ...]:
        with self._connect() as connection:
            rows = connection.execute(f'SELECT {TENANT_COLUMNS} FROM tenants ORDER BY tenant_id').fetchall()
        return tuple(tenant_from_row(row) for row in rows)

    def add_backup(self, tenant_id: str, record: BackupRecord) -> None:
        try:
            with self._connect() as connection:
                connection.execute('INSERT INTO backups (tenant_id, kind, location, taken_at, size_bytes) VALUES (%s, %s, %s, %s, %s)',
                                   [tenant_id, record.kind, record.location, record.taken_at, record.size_bytes])
        except errors.ForeignKeyViolation:
            raise TenantNotFoundError(tenant_id) from None

    def latest_backup(self, tenant_id: str) -> BackupRecord | None:
        with self._connect() as connection:
            row = connection.execute('SELECT kind, location, taken_at, size_bytes FROM backups WHERE tenant_id = %s '
                                     'ORDER BY taken_at DESC, id DESC LIMIT 1', [tenant_id]).fetchone()
        return BackupRecord(kind=row[0], location=row[1], taken_at=row[2], size_bytes=row[3]) if row else None

    def list_backups(self, tenant_id: str) -> tuple[BackupRecord, ...]:
        with self._connect() as connection:
            rows = connection.execute('SELECT kind, location, taken_at, size_bytes FROM backups WHERE tenant_id = %s '
                                      'ORDER BY taken_at, id', [tenant_id]).fetchall()
        return tuple(BackupRecord(kind=row[0], location=row[1], taken_at=row[2], size_bytes=row[3]) for row in rows)

    def remove_backup(self, tenant_id: str, location: str) -> None:
        with self._connect() as connection:
            connection.execute('DELETE FROM backups WHERE tenant_id = %s AND location = %s', [tenant_id, location])

    def add_restore_check(self, tenant_id: str, check: RestoreCheck) -> None:
        try:
            with self._connect() as connection:
                connection.execute('INSERT INTO restore_checks (tenant_id, location, checked_at, ok, differences, seconds) '
                                   'VALUES (%s, %s, %s, %s, %s, %s)',
                                   [tenant_id, check.location, check.checked_at, check.ok, Jsonb(list(check.differences)), check.seconds])
        except errors.ForeignKeyViolation:
            raise TenantNotFoundError(tenant_id) from None

    def latest_restore_check(self, tenant_id: str) -> RestoreCheck | None:
        with self._connect() as connection:
            row = connection.execute('SELECT location, checked_at, ok, differences, seconds FROM restore_checks WHERE tenant_id = %s '
                                     'ORDER BY checked_at DESC, id DESC LIMIT 1', [tenant_id]).fetchone()
        return RestoreCheck(location=row[0], checked_at=row[1], ok=row[2], differences=tuple(row[3]), seconds=row[4]) if row else None

    def add_package_spec(self, spec: PackageSpec, recorded_at: datetime) -> bool:
        with self._connect() as connection, connection.transaction():
            # The lock on the tenant row makes writers of one tenant take turns, so two of them cannot both be "the next revision".
            if connection.execute('SELECT 1 FROM tenants WHERE tenant_id = %s FOR UPDATE', [spec.tenant_id]).fetchone() is None:
                raise TenantNotFoundError(spec.tenant_id)
            stored = connection.execute('SELECT digest FROM package_specs WHERE tenant_id = %s AND revision = %s',
                                        [spec.tenant_id, spec.revision]).fetchone()
            if stored is not None:
                if stored[0] != spec.digest():
                    raise PackageRevisionConflictError(f'revision {spec.revision} of the package of {spec.tenant_id} is stored with other content')
                return False
            latest = connection.execute('SELECT coalesce(max(revision), 0) FROM package_specs WHERE tenant_id = %s',
                                        [spec.tenant_id]).fetchone()[0]
            if spec.revision != latest + 1:
                raise PackageRevisionOrderError(f'the next package revision of {spec.tenant_id} is {latest + 1}, not {spec.revision}')
            connection.execute('INSERT INTO package_specs (tenant_id, revision, digest, spec, recorded_at) VALUES (%s, %s, %s, %s, %s)',
                               [spec.tenant_id, spec.revision, spec.digest(), Jsonb(spec.as_record()), recorded_at])
            return True

    def add_acceptance_check(self, record: AcceptanceRecord) -> None:
        try:
            with self._connect() as connection:
                connection.execute('INSERT INTO acceptance_checks (tenant_id, revision, digest, checked_at, outcome, results) '
                                   'VALUES (%s, %s, %s, %s, %s, %s)',
                                   [record.tenant_id, record.revision, record.digest, record.checked_at, record.outcome,
                                    Jsonb([result.as_record() for result in record.results])])
        except errors.ForeignKeyViolation:
            raise TenantNotFoundError(record.tenant_id) from None

    def list_acceptance_checks(self, tenant_id: str) -> tuple[AcceptanceRecord, ...]:
        with self._connect() as connection:
            rows = connection.execute('SELECT revision, digest, checked_at, outcome, results FROM acceptance_checks WHERE tenant_id = %s '
                                      'ORDER BY checked_at, id', [tenant_id]).fetchall()
        return tuple(AcceptanceRecord(tenant_id, revision, digest, checked_at, outcome, tuple(CheckResult.from_record(item) for item in results))
                     for revision, digest, checked_at, outcome, results in rows)

    def latest_acceptance_check(self, tenant_id: str) -> AcceptanceRecord | None:
        records = self.list_acceptance_checks(tenant_id)
        return records[-1] if records else None

    def add_delivery_snapshot(self, record: DeliverySnapshot) -> None:
        summary = record.summary.as_payload() if record.summary else None
        modules = summary.pop('module_versions') if summary is not None else {}
        with self._connect() as connection:
            connection.execute(f'INSERT INTO delivery_snapshots (tenant_id, {_SNAPSHOT_COLUMNS}) '
                               'VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING',
                               [record.tenant_id, record.event, record.package_revision, record.code_version, Jsonb(modules),
                                Jsonb(summary) if summary is not None else None, record.error, record.recorded_at])

    @staticmethod
    def _delivery_snapshot(tenant_id, row):
        event, revision, code_version, modules, summary, error, recorded_at = row
        view = ConfigSummary.from_payload({**summary, 'module_versions': modules}) if summary is not None else None
        return DeliverySnapshot(tenant_id, event, revision, code_version, view, error, recorded_at)

    def list_delivery_snapshots(self, tenant_id: str) -> tuple[DeliverySnapshot, ...]:
        with self._connect() as connection:
            rows = connection.execute(f'SELECT {_SNAPSHOT_COLUMNS} FROM delivery_snapshots WHERE tenant_id = %s ORDER BY id',
                                      [tenant_id]).fetchall()
        return tuple(self._delivery_snapshot(tenant_id, row) for row in rows)

    def latest_delivery_snapshot(self, tenant_id: str, *, baseline: bool = False) -> DeliverySnapshot | None:
        trusted = (" AND event NOT LIKE 'rehearsal_%' AND error IS NULL AND summary IS NOT NULL "
                   "AND NOT (summary->'unread' ? 'configuration')") if baseline else ''
        try:
            with self._connect() as connection:
                row = connection.execute(f'SELECT {_SNAPSHOT_COLUMNS} FROM delivery_snapshots WHERE tenant_id = %s{trusted} '
                                         'ORDER BY id DESC LIMIT 1', [tenant_id]).fetchone()
        except errors.UndefinedTable:
            return None
        return self._delivery_snapshot(tenant_id, row) if row else None

    def latest_package_spec(self, tenant_id: str) -> PackageSpec | None:
        with self._connect() as connection:
            row = connection.execute('SELECT spec FROM package_specs WHERE tenant_id = %s ORDER BY revision DESC LIMIT 1',
                                     [tenant_id]).fetchone()
        return PackageSpec.from_record(row[0]) if row else None

    def list_package_specs(self, tenant_id: str) -> tuple[PackageSpec, ...]:
        with self._connect() as connection:
            rows = connection.execute('SELECT spec FROM package_specs WHERE tenant_id = %s ORDER BY revision', [tenant_id]).fetchall()
        return tuple(PackageSpec.from_record(row[0]) for row in rows)
