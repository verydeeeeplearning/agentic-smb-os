"""GatewayAccountPort and UsageLedgerPort stored in the control-plane database.

A token is stored as a SHA-256 hash only: tokens are long random values, so a fast hash is enough to keep a copy of the
table from being usable, and a lookup by hash needs no secret comparison in this process.

The ledger takes an advisory lock per tenant and period before it reads the usage, so two calls cannot both take the last
of a budget. The usage records have no foreign key to the accounts: closing an account must not erase what was spent."""

import hashlib
from collections.abc import Callable, Mapping

import psycopg
from psycopg import errors

from saas.application.errors import CallNotFoundError, GatewayAccountExistsError, GatewayAccountNotFoundError
from saas.domain.gateway_account import BuildLimits, GatewayAccount
from saas.domain.model_usage import CallRecord, CallStatus, PeriodUsage, Purpose
from saas.domain.secret import Secret
from saas.infrastructure.postgres_errors import translate_database_errors
from saas.infrastructure.postgres_support import checked_name, connection_options

_CALL_COLUMNS = ('call_id, tenant_id, period, model, status, reserved_micro_usd, actual_micro_usd, input_tokens, '
                 'output_tokens, response_id, created_at, purpose')
_ACCOUNT_COLUMNS = ('tenant_id, active, monthly_limit_micro_usd, build_allowance_micro_usd, build_cap_micro_usd, '
                    'build_token_hash IS NOT NULL')


def _hash(token: Secret) -> str:
    return hashlib.sha256(token.reveal().encode('utf-8')).hexdigest()


def _record(row: tuple) -> CallRecord:
    (call_id, tenant_id, period, model, status, reserved, actual, input_tokens, output_tokens, response_id, created_at, purpose) = row
    return CallRecord(call_id=call_id, tenant_id=tenant_id, period=period, model=model, status=CallStatus(status),
                      reserved_micro_usd=reserved, actual_micro_usd=actual, input_tokens=input_tokens,
                      output_tokens=output_tokens, response_id=response_id, created_at=created_at, purpose=Purpose(purpose))


def _account(row, purpose=Purpose.OPERATIONS):
    tenant, active, limit, allowance, cap, enabled = row
    return GatewayAccount(tenant, active, limit, BuildLimits(allowance, cap), enabled, purpose)


class _ControlDatabase:
    def __init__(self, database: str, host: str, port: int, user: str):
        self._database = checked_name(database)
        self._connection = connection_options(host, port, user)

    def _connect(self):
        return psycopg.connect(dbname=self._database, **self._connection)


@translate_database_errors
class PostgresGatewayAccounts(_ControlDatabase):
    def __init__(self, *, database: str = 'smb_os_control', host: str = '127.0.0.1', port: int = 54329, user: str = 'smb_os'):
        super().__init__(database, host, port, user)

    @staticmethod
    def _lock_tokens(connection):
        connection.execute("SELECT pg_advisory_xact_lock(hashtextextended('gateway:token-allocation', 0))")

    @staticmethod
    def _assert_token_available(connection, digest):
        if connection.execute('SELECT 1 FROM gateway_accounts WHERE token_hash = %s OR build_token_hash = %s',
                              [digest, digest]).fetchone():
            raise GatewayAccountExistsError('gateway token is already assigned')

    def open(self, tenant_id: str, token: Secret, monthly_limit_micro_usd: int, *, build_token: Secret | None = None,
             build_limits: BuildLimits = BuildLimits()) -> None:
        digest, build_digest = _hash(token), _hash(build_token) if build_token is not None else None
        if digest == build_digest:
            raise GatewayAccountExistsError('operations and build tokens must be distinct')
        try:
            with self._connect() as connection:
                self._lock_tokens(connection)
                self._assert_token_available(connection, digest)
                if build_digest is not None:
                    self._assert_token_available(connection, build_digest)
                connection.execute('INSERT INTO gateway_accounts (tenant_id, token_hash, active, monthly_limit_micro_usd, '
                                   'build_token_hash, build_allowance_micro_usd, build_cap_micro_usd) VALUES (%s, %s, true, %s, %s, %s, %s)',
                                   [tenant_id, digest, monthly_limit_micro_usd, build_digest,
                                    build_limits.allowance_micro_usd, build_limits.cap_micro_usd])
        except errors.UniqueViolation:
            raise GatewayAccountExistsError(tenant_id) from None

    def find_by_token(self, token: Secret) -> GatewayAccount | None:
        digest = _hash(token)
        with self._connect() as connection:
            row = connection.execute(f'SELECT {_ACCOUNT_COLUMNS}, token_hash = %s FROM gateway_accounts '
                                     'WHERE token_hash = %s OR build_token_hash = %s', [digest, digest, digest]).fetchone()
        return _account(row[:-1], Purpose.OPERATIONS if row[-1] else Purpose.BUILD) if row else None

    def find_by_tenant(self, tenant_id: str) -> GatewayAccount | None:
        with self._connect() as connection:
            row = connection.execute(f'SELECT {_ACCOUNT_COLUMNS} FROM gateway_accounts WHERE tenant_id = %s',
                                     [tenant_id]).fetchone()
        return _account(row) if row else None

    def issue_build_token(self, tenant_id: str, token_of) -> bool:
        with self._connect() as connection:
            self._lock_tokens(connection)
            row = connection.execute('SELECT active, build_token_hash FROM gateway_accounts WHERE tenant_id = %s FOR UPDATE',
                                     [tenant_id]).fetchone()
            if row is None:
                raise GatewayAccountNotFoundError(tenant_id)
            if not row[0] or row[1] is not None:
                return False
            digest = _hash(token_of())
            self._assert_token_available(connection, digest)
            connection.execute('UPDATE gateway_accounts SET build_token_hash = %s WHERE tenant_id = %s', [digest, tenant_id])
            return True

    def set_build_limits(self, tenant_id: str, limits: BuildLimits) -> None:
        with self._connect() as connection:
            changed = connection.execute('UPDATE gateway_accounts SET build_allowance_micro_usd = %s, build_cap_micro_usd = %s '
                                         'WHERE tenant_id = %s', [limits.allowance_micro_usd, limits.cap_micro_usd, tenant_id]).rowcount
        if changed != 1:
            raise GatewayAccountNotFoundError(tenant_id)

    def set_active(self, tenant_id: str, active: bool) -> None:
        with self._connect() as connection:
            changed = connection.execute('UPDATE gateway_accounts SET active = %s WHERE tenant_id = %s', [active, tenant_id]).rowcount
        if changed != 1:
            raise GatewayAccountNotFoundError(tenant_id)

    def set_limit(self, tenant_id: str, monthly_limit_micro_usd: int, *, build_limits: BuildLimits | None = None) -> None:
        with self._connect() as connection:
            changed = connection.execute(
                'UPDATE gateway_accounts SET monthly_limit_micro_usd = %s, '
                'build_allowance_micro_usd = COALESCE(%s, build_allowance_micro_usd), '
                'build_cap_micro_usd = COALESCE(%s, build_cap_micro_usd) WHERE tenant_id = %s',
                [monthly_limit_micro_usd, getattr(build_limits, 'allowance_micro_usd', None),
                 getattr(build_limits, 'cap_micro_usd', None), tenant_id]).rowcount
            if changed != 1:
                raise GatewayAccountNotFoundError(tenant_id)

    def close(self, tenant_id: str) -> None:
        with self._connect() as connection:
            connection.execute('DELETE FROM gateway_accounts WHERE tenant_id = %s', [tenant_id])


@translate_database_errors
class PostgresUsageLedger(_ControlDatabase):
    def __init__(self, *, database: str = 'smb_os_control', host: str = '127.0.0.1', port: int = 54329, user: str = 'smb_os'):
        super().__init__(database, host, port, user)

    @staticmethod
    def _usage(connection, tenant_id: str, period: str, purpose: Purpose) -> PeriodUsage:
        row = connection.execute(
            "SELECT COALESCE(SUM(actual_micro_usd) FILTER (WHERE status = 'settled'), 0)::bigint, "
            "COALESCE(SUM(reserved_micro_usd) FILTER (WHERE status IN ('held', 'unknown')), 0)::bigint, "
            "COUNT(*) FILTER (WHERE status = 'rejected'), COUNT(*) "
            'FROM model_calls WHERE tenant_id = %s AND period = %s AND purpose = %s', [tenant_id, period, purpose.value]).fetchone()
        return PeriodUsage(settled_micro_usd=row[0], held_micro_usd=row[1], rejected_calls=row[2], calls=row[3])

    def record_call(self, tenant_id: str, period: str, decide: Callable[[PeriodUsage], CallRecord], *,
                    purpose: Purpose = Purpose.OPERATIONS) -> CallRecord:
        with self._connect() as connection, connection.transaction():
            connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))', [f'ledger:{tenant_id}:{period}'])
            record = decide(self._usage(connection, tenant_id, period, purpose))
            if (record.tenant_id, record.period, record.purpose) != (tenant_id, period, purpose):
                raise ValueError('the recorded call must match the reserved ledger account and purpose')
            connection.execute(
                f'INSERT INTO model_calls ({_CALL_COLUMNS}) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)',
                [record.call_id, record.tenant_id, record.period, record.model, record.status.value, record.reserved_micro_usd,
                 record.actual_micro_usd, record.input_tokens, record.output_tokens, record.response_id, record.created_at, purpose.value])
            return record

    def change_call(self, call_id: str, decide: Callable[[CallRecord], CallRecord]) -> CallRecord:
        with self._connect() as connection, connection.transaction():
            row = connection.execute(f'SELECT {_CALL_COLUMNS} FROM model_calls WHERE call_id = %s FOR UPDATE', [call_id]).fetchone()
            if row is None:
                raise CallNotFoundError(call_id)
            record = decide(_record(row))
            connection.execute(
                'UPDATE model_calls SET status = %s, actual_micro_usd = %s, input_tokens = %s, output_tokens = %s, response_id = %s '
                'WHERE call_id = %s',
                [record.status.value, record.actual_micro_usd, record.input_tokens, record.output_tokens, record.response_id, call_id])
            return record

    def usage(self, tenant_id: str, period: str, *, purpose: Purpose = Purpose.OPERATIONS) -> PeriodUsage:
        with self._connect() as connection:
            return self._usage(connection, tenant_id, period, purpose)

    def usage_by_tenant(self, period: str, *, purpose: Purpose = Purpose.OPERATIONS) -> Mapping[str, PeriodUsage]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT tenant_id, COALESCE(SUM(actual_micro_usd) FILTER (WHERE status = 'settled'), 0)::bigint, "
                "COALESCE(SUM(reserved_micro_usd) FILTER (WHERE status IN ('held', 'unknown')), 0)::bigint, "
                "COUNT(*) FILTER (WHERE status = 'rejected'), COUNT(*) FROM model_calls WHERE period = %s AND purpose = %s "
                'GROUP BY tenant_id ORDER BY tenant_id', [period, purpose.value]).fetchall()
        return {row[0]: PeriodUsage(settled_micro_usd=row[1], held_micro_usd=row[2], rejected_calls=row[3], calls=row[4]) for row in rows}

    def get(self, call_id: str) -> CallRecord | None:
        with self._connect() as connection:
            row = connection.execute(f'SELECT {_CALL_COLUMNS} FROM model_calls WHERE call_id = %s', [call_id]).fetchone()
        return _record(row) if row else None

    def settled_responses(self, tenant_id: str, response_ids: tuple[str, ...], *, purpose: Purpose) -> frozenset[str]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT DISTINCT response_id FROM model_calls WHERE tenant_id = %s AND purpose = %s "
                "AND status = 'settled' AND response_id = ANY(%s)",
                [tenant_id, purpose.value, list(response_ids)]).fetchall()
        return frozenset(row[0] for row in rows)

