"""Public-contract fixtures test local operations; no real merchant or model is called."""

import copy
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from odoo import Command
from odoo.addons.base.tests.common import BaseCommon
from odoo.exceptions import AccessError
from odoo.modules.module import get_module_path
from odoo.tests import new_test_user

from ..models.control_record import ControlError, digest, now
from ..models.provider_connection import timestamp
from ..models.tool_pack import installed_modules
from ..provider_registry import REGISTRY, load_provider_file


@contextmanager
def toss_fixture(env):
    if REGISTRY.get('toss_place', installed_modules(env)):
        yield
        return
    path = Path(get_module_path('agentic_smb_pos_sales')) / 'providers' / 'toss_place.json'
    with patch.dict(REGISTRY._providers, {'toss_place': load_provider_file(path)}), patch.dict(REGISTRY._modules, {'toss_place': None}):
        yield


def envelope(*, sync_ref=None):
    stamp = datetime.now(timezone.utc).replace(microsecond=0)
    anchor = stamp - timedelta(hours=2)

    def iso(value):
        return value.isoformat().replace('+00:00', 'Z')

    payments = [
        {'payment_id': 'MOCK-PAYMENT-001', 'order_id': 'MOCK-ORDER-001', 'status': 'APPROVED', 'amount_minor': '10000',
         'updated_at': iso(anchor), 'created_at': iso(anchor - timedelta(minutes=20)), 'approved_at': iso(anchor),
         'cancelled_at': None, 'raw_hash': digest(['I7 unit-approved'])},
        {'payment_id': 'MOCK-PAYMENT-002', 'order_id': 'MOCK-ORDER-002', 'status': 'CANCELLED', 'amount_minor': '2500',
         'updated_at': iso(anchor), 'created_at': iso(anchor - timedelta(minutes=20)), 'approved_at': iso(anchor - timedelta(minutes=10)),
         'cancelled_at': iso(anchor), 'raw_hash': digest(['I7 unit-cancelled'])},
    ]
    pages = []
    for index, count in enumerate((1, 1, 0), 1):
        raw_hash = digest(['I7 unit-page', index])
        pages.append({'page_index': index, 'total_pages': 3, 'raw_hash': raw_hash,
                      'raw_ref': '.local/smb-os/i7/provider-raw/' + raw_hash + '.json',
                      'received_at': iso(stamp), 'item_count': count, 'terminal': index == 3})
    return {'sync_ref': sync_ref or str(uuid4()), 'merchant_ref': '420000000001', 'mode': 'mock_contract',
            'contract_version': 'toss-place-payments@1',
            'window': {'from': iso(anchor - timedelta(minutes=30)), 'to': iso(anchor + timedelta(minutes=30))},
            'pages': pages, 'payments': payments, 'completed_at': iso(stamp), 'complete_window': True,
            'quarantines': [], 'observations': []}


class OperationsCommon(BaseCommon):
    _test_user_groups = ('agentic_smb.group_smb_manager',)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.enterClassContext(toss_fixture(cls.env))
        cls.owner = new_test_user(cls.env, login='i7_ops_owner', groups='agentic_smb.group_smb_manager', company_id=cls.company.id)
        cls.worker = new_test_user(cls.env, login='i7_ops_worker', groups='agentic_smb.group_smb_operations_worker', company_id=cls.company.id)
        cls.other = new_test_user(cls.env, login='i7_ops_other', groups='agentic_smb.group_smb_manager', company_id=cls.company.id)
        cls.unassigned = new_test_user(cls.env, login='i7_ops_unassigned', groups='agentic_smb.group_smb_operations_worker', company_id=cls.company.id)
        cls.store = cls.env['smb.store'].with_user(cls.owner).create({
            'name': 'I7 public-contract unit store', 'member_ids': [Command.link(cls.worker.id), Command.link(cls.other.id)]})

    def ops_env(self, user=None):
        return self.env['smb.provider.connection'].with_user(user or self.owner).env

    def connection(self):
        return self.ops_env()['smb.provider.connection']._new(self.store, 'I7 public-contract fixture', '420000000001',
            'mock_contract', 'local:mock-contract', str(uuid4()))

    def ingest(self, connection, data=None, *, key=None):
        return connection.with_user(self.worker)._ingest(data or envelope(), key or str(uuid4()))


class TestOperations(OperationsCommon):
    def test_a_provider_time_with_no_utc_time_is_an_invalid_time_and_not_a_server_error(self):
        for value in ('9999-12-31T23:59:59-01:00', '0001-01-01T00:00:00+01:00'):
            with self.subTest(value=value), self.assertRaises(ControlError) as caught:
                timestamp(value)
            self.assertEqual((caught.exception.code, caught.exception.status), ('invalid_provider_time', 422))

    def test_connection_creation_is_scoped_idempotent_and_explicitly_not_live(self):
        model = self.ops_env()['smb.provider.connection']
        key = str(uuid4())
        args = (self.store, 'I7 fixed binding', '420000000001', 'mock_contract', 'local:mock-contract', key)
        first = model._new(*args)
        self.assertEqual(model._new(*args), first)
        self.assertEqual(first.mode, 'mock_contract')
        for merchant_ref in ('001', '-1', 'merchant-name', '9223372036854775808', True):
            with self.assertRaises(ControlError):
                model._new(self.store, 'invalid merchant binding', merchant_ref, 'mock_contract', 'local:mock-contract', str(uuid4()))
        with self.assertRaises(ControlError):
            model._new(self.store, 'unverified real merchant', '420000000001', 'live_readonly', 'local:mock-contract', str(uuid4()))
        with self.assertRaises((ControlError, AccessError)):
            model.with_user(self.worker)._new(*args)

    def test_current_membership_and_binding_history_cannot_be_bypassed(self):
        connection = self.connection()
        with self.assertRaises(AccessError):
            connection.write({'merchant_ref': '420000000999'})
        with self.assertRaises(AccessError):
            connection.sudo().unlink()
        with self.assertRaises((ControlError, AccessError)):
            connection.with_user(self.unassigned)._ingest(envelope(), str(uuid4()))
        self.store.sudo().write({'member_ids': [Command.unlink(self.worker.id)]})
        with self.assertRaises((ControlError, AccessError)):
            self.ingest(connection)

    def test_completed_window_replay_stores_one_receipt_and_current_payment_each(self):
        connection = self.connection()
        data, key = envelope(), str(uuid4())
        receipt = self.ingest(connection, data, key=key)
        self.assertEqual(self.ingest(connection, data, key=key), receipt)
        self.assertEqual(connection.latest_sync_id, receipt)
        self.assertEqual(self.ops_env()['smb.provider.sync'].search_count([('connection_id', '=', connection.id)]), 1)
        self.assertEqual(self.ops_env()['smb.provider.payment'].search_count([('connection_id', '=', connection.id)]), 2)
        with self.assertRaises(AccessError):
            receipt.write({'envelope': {}})

    def test_invalid_money_and_merchant_never_advance_current_window(self):
        connection = self.connection()
        for invalid in (True, 10000, '-1', '01', '9223372036854775808'):
            data = envelope()
            data['payments'][0]['amount_minor'] = invalid
            with self.assertRaises(ControlError):
                self.ingest(connection, data)
        data = envelope()
        data['merchant_ref'] = '420000000999'
        with self.assertRaises(ControlError):
            self.ingest(connection, data)
        for offset in ('+00:99', '+01:60', '+24:00'):
            data = envelope()
            data['payments'][0]['updated_at'] = '2026-11-06T22:00:00' + offset
            with self.assertRaises(ControlError):
                self.ingest(connection, data)
        self.assertFalse(connection.latest_sync_id)
        self.assertFalse(self.ops_env()['smb.provider.payment'].search_count([('connection_id', '=', connection.id)]))

    def test_incomplete_or_quarantined_page_set_does_not_advance_cursor(self):
        connection = self.connection()
        first = self.ingest(connection)
        cursor = connection.cursor_at
        for change in ('incomplete', 'quarantined', 'no-terminal'):
            data = envelope()
            if change == 'incomplete':
                data['complete_window'] = False
            elif change == 'quarantined':
                data['quarantines'] = [{'reason': 'unit-undefined-state'}]
            else:
                data['pages'][-1]['terminal'] = False
            try:
                self.ingest(connection, data)
            except ControlError:
                pass
            self.assertEqual(connection.cursor_at, cursor)
            self.assertEqual(connection.latest_sync_id, first)

    def test_auth_failure_deduplicates_local_inbox_and_recovery_preserves_history(self):
        connection = self.connection()
        first = self.ingest(connection)
        cursor = connection.cursor_at
        worker = connection.with_user(self.worker)
        worker._failure('authentication_failed', str(uuid4()))
        worker._failure('authentication_failed', str(uuid4()))
        incidents = self.ops_env()['smb.operations.incident'].search([('connection_id', '=', connection.id)])
        self.assertEqual(len(incidents), 1)
        self.assertEqual(connection.cursor_at, cursor)
        self.assertEqual(connection.latest_sync_id, first)
        with self.assertRaises((ControlError, AccessError)):
            incidents.with_user(self.other).action_acknowledge()
        incidents.with_user(self.owner).action_acknowledge()
        self.assertTrue(incidents.delivered_at)
        self.assertTrue(incidents.acknowledged_at)
        self.assertEqual(incidents.acknowledged_by_id, self.owner)
        recovered = self.ingest(connection, envelope())
        self.assertEqual(self.ops_env()['smb.operations.incident'].search_count([('connection_id', '=', connection.id)]), 1)
        self.assertEqual(incidents.status, 'resolved')
        self.assertTrue(incidents.resolved_at)
        self.assertEqual(incidents.recovery_sync_id, recovered)
        self.assertTrue(incidents.acknowledged_at)

    def test_payment_change_window_accepts_older_creation_and_cancellation_resists_old_snapshot(self):
        connection = self.connection()
        data = envelope()
        item = data['payments'][0]
        item['created_at'] = (datetime.fromisoformat(item['created_at'].replace('Z', '+00:00')) - timedelta(days=8)).isoformat()
        original = self.ingest(connection, data)
        cancelled = copy.deepcopy(data)
        cancelled['sync_ref'] = str(uuid4())
        changed = cancelled['payments'][0]
        changed['updated_at'] = (datetime.fromisoformat(changed['updated_at'].replace('Z', '+00:00')) + timedelta(minutes=1)).isoformat()
        changed.update(status='CANCELLED', cancelled_at=changed['updated_at'], raw_hash=digest(['I7 newer-cancellation']))
        current = self.ingest(connection, cancelled)
        older = copy.deepcopy(data)
        older['sync_ref'] = str(uuid4())
        observed = self.ingest(connection, older)
        payment = self.ops_env()['smb.provider.payment'].search([('connection_id', '=', connection.id), ('payment_ref', '=', item['payment_id'])])
        self.assertEqual(payment.snapshot, changed)
        self.assertEqual(original.payments[0]['status'], 'APPROVED')
        self.assertEqual(current.aggregate['approved_amount_minor'], '0')
        self.assertEqual(observed.aggregate['cancelled_amount_minor'], '12500')
        self.assertEqual(observed.observations_count, 1)

    def test_same_version_changed_normalized_amount_is_quarantined_even_with_same_raw_hash(self):
        connection = self.connection()
        data = envelope()
        original = self.ingest(connection, data)
        conflicting = copy.deepcopy(data)
        conflicting['sync_ref'] = str(uuid4())
        conflicting['payments'][0]['amount_minor'] = '9999'
        rejected = self.ingest(connection, conflicting)
        self.assertEqual(rejected.status, 'quarantined')
        self.assertIn('same_version_conflict', rejected.problem_codes)
        self.assertEqual(connection.latest_sync_id, original)
        payment = self.ops_env()['smb.provider.payment'].search([('connection_id', '=', connection.id), ('payment_ref', '=', data['payments'][0]['payment_id'])])
        self.assertEqual(payment.snapshot['amount_minor'], '10000')

    def test_stale_check_deduplicates_and_successful_window_resolves_original_alert(self):
        connection = self.connection()
        self.ingest(connection)
        connection._set({'last_success_at': now(self.env) - timedelta(seconds=connection.stale_after_seconds + 1)})
        connection.action_check()
        connection.action_check()
        incidents = connection.incident_ids.filtered(lambda incident: incident.kind == 'data_stale')
        self.assertEqual(len(incidents), 1)
        self.assertEqual((connection.status, incidents.status), ('data_stale', 'open'))
        recovered = self.ingest(connection)
        self.assertEqual((connection.status, incidents.status), ('ready', 'resolved'))
        self.assertEqual(incidents.recovery_sync_id, recovered)
