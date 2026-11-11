"""What the PostgreSQL adapters of the control plane share: connection options, the control-database schema and the tenant row mapping."""

import re

from psycopg.types.json import Jsonb

from saas.domain.tenant import Tenant, TenantStatus

NAME = re.compile(r'[a-z][a-z0-9_]{0,62}')

_TENANT_FIELDS = ('tenant_id', 'plan_name', 'status', 'database_name', 'created_at', 'locked_modules', 'service_roles',
                  'keys_expire_at', 'suspended_at', 'failure', 'deleted_at', 'package_revision', 'cell')
TENANT_COLUMNS = ', '.join(_TENANT_FIELDS)
TENANT_UPDATES = ', '.join(f'{name} = %s' for name in _TENANT_FIELDS[1:])  # every column but the key, in the order of tenant_values

CONTROL_SCHEMA = """
CREATE TABLE IF NOT EXISTS tenants (
    tenant_id text PRIMARY KEY,
    plan_name text NOT NULL,
    status text NOT NULL,
    database_name text NOT NULL UNIQUE,
    created_at timestamptz NOT NULL,
    locked_modules jsonb NOT NULL DEFAULT '[]',
    service_roles jsonb NOT NULL DEFAULT '[]',
    keys_expire_at timestamptz,
    suspended_at timestamptz,
    failure text
);
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS deleted_at timestamptz;
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS package_revision integer CHECK (package_revision >= 1);
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS cell text NOT NULL DEFAULT 'shared';
CREATE TABLE IF NOT EXISTS request_keys (
    request_key text PRIMARY KEY,
    fingerprint text NOT NULL,
    tenant_id text NOT NULL REFERENCES tenants (tenant_id)
);
CREATE TABLE IF NOT EXISTS backups (
    id bigserial PRIMARY KEY,
    tenant_id text NOT NULL REFERENCES tenants (tenant_id),
    kind text NOT NULL,
    location text NOT NULL,
    taken_at timestamptz NOT NULL,
    size_bytes bigint NOT NULL
);
CREATE TABLE IF NOT EXISTS restore_checks (
    id bigserial PRIMARY KEY,
    tenant_id text NOT NULL REFERENCES tenants (tenant_id),
    location text NOT NULL,
    checked_at timestamptz NOT NULL,
    ok boolean NOT NULL,
    differences jsonb NOT NULL DEFAULT '[]',
    seconds double precision NOT NULL
);
CREATE TABLE IF NOT EXISTS tenant_leases (
    tenant_id text NOT NULL,
    workload text NOT NULL,
    holder text NOT NULL,
    epoch integer NOT NULL CHECK (epoch >= 1),
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, workload)
);
CREATE TABLE IF NOT EXISTS gateway_accounts (
    tenant_id text PRIMARY KEY,
    token_hash text NOT NULL UNIQUE,
    active boolean NOT NULL,
    monthly_limit_micro_usd bigint NOT NULL CHECK (monthly_limit_micro_usd >= 0)
);
CREATE TABLE IF NOT EXISTS model_calls (
    call_id text PRIMARY KEY,
    tenant_id text NOT NULL,
    period text NOT NULL,
    model text NOT NULL,
    status text NOT NULL CHECK (status IN ('held', 'settled', 'unknown', 'rejected')),
    reserved_micro_usd bigint NOT NULL CHECK (reserved_micro_usd >= 0),
    actual_micro_usd bigint CHECK (actual_micro_usd >= 0),
    input_tokens bigint,
    output_tokens bigint,
    response_id text,
    created_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS model_calls_usage ON model_calls (tenant_id, period);
CREATE TABLE IF NOT EXISTS package_specs (
    tenant_id text NOT NULL REFERENCES tenants (tenant_id),
    revision integer NOT NULL CHECK (revision >= 1),
    digest text NOT NULL,
    spec jsonb NOT NULL,
    recorded_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, revision)
);
CREATE TABLE IF NOT EXISTS acceptance_checks (
    id bigserial PRIMARY KEY,
    tenant_id text NOT NULL REFERENCES tenants (tenant_id),
    revision integer NOT NULL CHECK (revision >= 1),
    digest text NOT NULL,
    checked_at timestamptz NOT NULL,
    outcome text NOT NULL CHECK (outcome IN ('accepted', 'rejected', 'incomplete')),
    results jsonb NOT NULL
);
"""


def connection_options(host: str, port: int, user: str) -> dict:
    # UTC for every session: a stored time then prints exactly like the one the use case returned when it was created.
    return dict(host=host, port=port, user=user, connect_timeout=5, options='-c timezone=UTC')


def checked_name(name: str) -> str:
    if not NAME.fullmatch(name):
        raise ValueError(f'unsafe database name: {name!r}')
    return name


def tenant_values(tenant: Tenant) -> tuple:
    return (tenant.tenant_id, tenant.plan_name, tenant.status.value, tenant.database_name, tenant.created_at,
            Jsonb(sorted(tenant.locked_modules)), Jsonb(list(tenant.service_roles)), tenant.keys_expire_at,
            tenant.suspended_at, tenant.failure, tenant.deleted_at, tenant.package_revision, tenant.cell)


def tenant_from_row(row: tuple) -> Tenant:
    (tenant_id, plan_name, status, database_name, created_at, locked, roles, keys_expire_at, suspended_at, failure, deleted_at,
     package_revision, cell) = row
    return Tenant(tenant_id=tenant_id, plan_name=plan_name, status=TenantStatus(status), database_name=database_name,
                  created_at=created_at, locked_modules=frozenset(locked), service_roles=tuple(roles),
                  keys_expire_at=keys_expire_at, suspended_at=suspended_at, failure=failure, deleted_at=deleted_at,
                  package_revision=package_revision, cell=cell)
