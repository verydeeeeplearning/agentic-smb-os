from dataclasses import astuple

import psycopg

from saas.application.errors import FeatureRequestNotFoundError, IdempotencyConflictError
from saas.domain.feature_request import FeatureEvent, FeatureRequest, FeatureSource, FeatureStatus
from saas.infrastructure.postgres_errors import translate_database_errors
from saas.infrastructure.postgres_support import checked_name, connection_options

_SOURCE = 'source_id, public_ref, source_kind, source_ref, store_ref, request_text, reason, observed_at'
_REQUEST = f'id, tenant_id, {_SOURCE}, status'
_EVENT = 'feature_id, previous, status, note, resolved_by, changed_at'


def _request(row):
    return FeatureRequest(row[0], row[1], FeatureSource(*row[2:-1]), FeatureStatus(row[-1]))


def _event(row):
    return FeatureEvent(row[0], FeatureStatus(row[1]), FeatureStatus(row[2]), *row[3:])


@translate_database_errors
class PostgresFeatureRequests:
    def __init__(self, *, database: str, host: str, port: int, user: str):
        self._database = checked_name(database)
        self._options = connection_options(host, port, user)

    def _connect(self):
        return psycopg.connect(dbname=self._database, **self._options)

    def cursor(self, tenant_id):
        with self._connect() as connection:
            row = connection.execute('SELECT last_source_id FROM feature_request_cursors WHERE tenant_id = %s', [tenant_id]).fetchone()
        return row[0] if row else 0

    def collect(self, tenant_id, rows):
        if not rows:
            return 0
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.executemany(f'INSERT INTO feature_requests (tenant_id, {_SOURCE}) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) '
                               'ON CONFLICT (tenant_id, public_ref) DO NOTHING', [(tenant_id, *astuple(row)) for row in rows])
            added = cursor.rowcount
            cursor.execute('INSERT INTO feature_request_cursors (tenant_id, last_source_id) VALUES (%s, %s) '
                           'ON CONFLICT (tenant_id) DO UPDATE SET last_source_id = '
                           'GREATEST(feature_request_cursors.last_source_id, EXCLUDED.last_source_id)',
                           [tenant_id, max(row.source_id for row in rows)])
        return added

    def list(self, tenant_ids, status):
        with self._connect() as connection:
            rows = connection.execute(f'SELECT {_REQUEST} FROM feature_requests WHERE tenant_id = ANY(%s) '
                                      'AND status = COALESCE(%s, status) ORDER BY observed_at DESC, id DESC',
                                      [list(tenant_ids), status.value if status else None]).fetchall()
        return tuple(_request(row) for row in rows)

    def get(self, feature_id):
        with self._connect() as connection:
            row = connection.execute(f'SELECT {_REQUEST} FROM feature_requests WHERE id = %s', [feature_id]).fetchone()
        return _request(row) if row else None

    def history(self, feature_id):
        with self._connect() as connection:
            rows = connection.execute(f'SELECT {_EVENT} FROM feature_request_events WHERE feature_id = %s ORDER BY id', [feature_id]).fetchall()
        return tuple(_event(row) for row in rows)

    def change(self, feature_id, key, fingerprint, decide):
        with self._connect() as connection:
            connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))', ['feature-request:' + key])
            previous = connection.execute(f'SELECT fingerprint, {_EVENT} FROM feature_request_events WHERE request_key = %s', [key]).fetchone()
            if previous:
                if previous[0] != fingerprint or previous[1] != feature_id:
                    raise IdempotencyConflictError('같은 요청 키가 다른 변경에 사용됐습니다.')
                return _event(previous[1:])
            row = connection.execute(f'SELECT {_REQUEST} FROM feature_requests WHERE id = %s FOR UPDATE', [feature_id]).fetchone()
            if row is None:
                raise FeatureRequestNotFoundError('기능 요청을 찾을 수 없습니다.')
            event = decide(_request(row))
            connection.execute('UPDATE feature_requests SET status = %s WHERE id = %s', [event.status.value, feature_id])
            connection.execute(f'INSERT INTO feature_request_events (request_key, fingerprint, {_EVENT}) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)',
                               [key, fingerprint, event.feature_id, event.previous.value, event.status.value,
                                event.note, event.resolved_by, event.changed_at])
            return event
