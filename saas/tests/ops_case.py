"""A test case with a world of fakes and helpers that put tenants into the states the operations tests need."""

import unittest
from datetime import timedelta

from saas.application.dtos import ProvisionTenantRequest, TenantRequest
from saas.domain.model_usage import CallRecord, CallStatus, usage_period
from saas.domain.tenant import Tenant
from saas.tests.fakes import World
from saas.tests.wiring import provision_tenant, suspend_tenant

ROWS = {'res_partner': 5, 'smb_pack_run': 2, 'ir_ui_view': 900}


class OpsCase(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.calls = 0

    def add_tenant(self, tenant_id='cafe1', *, rows=None, suspended=False):
        """A provisioned (active) tenant whose database holds some rows; suspended on request."""
        provision_tenant(self.w).execute(ProvisionTenantRequest(f'key-{tenant_id}', tenant_id, 'starter'))
        database = f'smb_os_t_{tenant_id}'
        self.w.databases.rows[database] = dict(ROWS if rows is None else rows)
        self.w.databases.checks[database] = {'res_partner': f'sum-{tenant_id}'}
        if suspended:
            suspend_tenant(self.w).execute(TenantRequest(tenant_id))
        return database

    def add_raw_tenant(self, tenant_id, status):
        """A tenant that is not in service: 'provisioning' or 'failed'."""
        tenant = Tenant.request(tenant_id, 'starter', self.w.clock.now())
        self.w.registry.register(f'raw-{tenant_id}', 'f' * 64, tenant)
        if status == 'failed':
            self.w.registry.save(tenant.fail('boom'))

    def status(self, tenant_id):
        return self.w.registry.get(tenant_id).status.value

    def spend(self, tenant_id, micro_usd, status=CallStatus.SETTLED):
        """Write one call of the given cost into the usage ledger, as the gateway would."""
        now = self.w.clock.now()
        self.calls += 1
        period = usage_period(now)
        actual = micro_usd if status is CallStatus.SETTLED else None
        return self.w.ledger.record_call(tenant_id, period, lambda usage: CallRecord(
            call_id=f'call-{tenant_id}-{self.calls}', tenant_id=tenant_id, period=period, model='m', status=status,
            reserved_micro_usd=micro_usd, actual_micro_usd=actual, input_tokens=1, output_tokens=1, response_id=None, created_at=now))

    def trail(self, database, since, names=None):
        """The names of the port calls that mention a database, from journal position `since` on."""
        entries = [entry for entry in list(self.w.journal)[since:] if database in entry[1:]]
        return [entry[0] for entry in entries if names is None or entry[0] in names]

    def hours(self, count):
        self.w.clock.advance(hours=count)
        return self.w.clock.now()

    def days(self, count):
        self.w.clock.advance(days=count)
        return self.w.clock.now()

    DAY = timedelta(days=1)
