import json
from uuid import uuid4

from odoo import Command
from odoo.tests import Form, new_test_user, tagged
from odoo.addons.agentic_smb.tests.http_case import SmbHttpCase


@tagged('-at_install', 'post_install')
class TestSyntheticPosHttp(SmbHttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = new_test_user(cls.env, login='pos_http_owner', groups='agentic_smb.group_smb_manager')
        cls.other = new_test_user(cls.env, login='pos_http_other', groups='agentic_smb.group_smb_manager')
        cls.staff = new_test_user(cls.env, login='pos_http_staff', groups='agentic_smb.group_smb_user')
        cls.store = cls.env['smb.store'].with_user(cls.owner).create({
            'name': 'Synthetic POS A', 'member_ids': [Command.link(cls.staff.id)],
        })
        cls.other_store = cls.env['smb.store'].with_user(cls.other).create({'name': 'Synthetic POS B'})
        cls.connection = cls.env['smb.connector.connection'].with_user(cls.owner).create({
            'name': 'Synthetic HTTP A', 'store_id': cls.store.id, 'external_store_id': 'pos-http-store-a',
        })
        cls.other_connection = cls.env['smb.connector.connection'].with_user(cls.other).create({
            'name': 'Synthetic HTTP B', 'store_id': cls.other_store.id, 'external_store_id': 'pos-http-store-b',
        })
        # Keep client-known opaque references independent of later server ACL revocation.
        cls.connection_ref = cls.connection.public_id
        cls.other_connection_ref = cls.other_connection.public_id
        cls.external_store_id = 'pos-http-store-a'

    def _login(self, user=None):
        user = user or self.owner
        self.authenticate(user.login, user.login)

    def _event(self, kind='payment.captured', **changes):
        event = {
            'schema_version': 1, 'event_id': 'capture-http-1', 'event_type': kind,
            'external_store_id': self.external_store_id,
            'order_id': 'order-http-1', 'payment_id': 'payment-http-1',
            'currency': 'KRW', 'amount_minor': '10000', 'occurred_at': '2026-11-06T10:00:00Z',
        }
        if kind == 'refund.confirmed':
            event.update(event_id='refund-http-1', refund_id='refund-http-1', amount_minor='2000')
        event.update(changes)
        return event

    def _post(self, path, data, *, key=None, csrf=True, origin=None):
        if csrf:
            data = dict(data, csrf_token=self.csrf_token())
        return self.url_open(path, data=data, headers={
            'Origin': origin or self.base_url(), 'Idempotency-Key': key or str(uuid4()),
        })

    def _ingest(self, event, *, key=None, delivery_id=None, **kwargs):
        return self._post('/smb/v1/synthetic_pos/events', {
            'connection_ref': self.connection_ref,
            'delivery_id': delivery_id or str(uuid4()),
            'raw_body': json.dumps(event, sort_keys=True),
        }, key=key, **kwargs)

    def _reconcile(self, key=None):
        response = self._post('/smb/v1/reconcile_jobs', {
            'connection_ref': self.connection_ref,
        }, key=key)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_refund_before_capture_readback_and_receipts(self):
        self._login()
        refund = self._ingest(self._event('refund.confirmed'))
        self.assertEqual(refund.status_code, 201, refund.text)
        self.assertEqual(refund.json()['outcome'], 'pending')
        self.assertEqual(self.env['smb.external.payment'].search_count([
            ('connection_id', '=', self.connection.id),
        ]), 0)
        captured = self._ingest(self._event())
        self.assertEqual(captured.status_code, 201, captured.text)
        job = self._reconcile()
        self.assertTrue(job['result']['is_match'])
        self.assertEqual(job['result']['projection_actual']['net_minor'], '8000')
        self.assertEqual(job['result']['unresolved_event_count'], 0)
        order = self.env['smb.external.order'].search([('connection_id', '=', self.connection.id)])
        result = self.url_open('/smb/v1/external_orders/' + order.public_id)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['net_minor'], '8000')
        for receipt in self.env['smb.projection.receipt'].search([('connection_id', '=', self.connection.id)]):
            result = self.url_open('/smb/v1/projection_receipts/' + receipt.public_id)
            self.assertEqual(result.status_code, 200, result.text)
        source = self.url_open('/smb/v1/source_events/' + refund.json()['event_ref'])
        self.assertEqual(source.status_code, 200, source.text)
        self.assertNotIn('raw_bytes', source.json())
        self.assertEqual(source.headers['Cache-Control'], 'no-store')

    def test_lost_ack_replay_does_not_add_delivery_or_effect(self):
        self._login()
        key, delivery = str(uuid4()), str(uuid4())
        first = self._ingest(self._event(), key=key, delivery_id=delivery)
        self.assertEqual(first.status_code, 201, first.text)
        # Ignore the original acknowledgement and submit the identical request again.
        replay = self._ingest(self._event(), key=key, delivery_id=delivery)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertTrue(replay.json()['http_replayed'])
        self.assertEqual(replay.json()['delivery_ref'], first.json()['delivery_ref'])
        self.assertEqual(replay.json()['receipt_refs'], first.json()['receipt_refs'])
        for model in ['smb.source.event', 'smb.source.delivery', 'smb.pos.projection', 'smb.projection.receipt', 'smb.outbox.event']:
            self.assertEqual(self.env[model].search_count([('connection_id', '=', self.connection.id)]), 1, model)

    def test_delivery_duplicates_and_request_key_conflict(self):
        self._login()
        key = str(uuid4())
        first = self._ingest(self._event(), key=key, delivery_id='delivery-1')
        self.assertEqual(first.status_code, 201, first.text)
        duplicate = self._ingest(self._event(), delivery_id='delivery-2')
        self.assertEqual(duplicate.json()['outcome'], 'duplicate')
        changed = self._ingest(self._event(amount_minor='9000'), key=key, delivery_id='delivery-1')
        self.assertEqual(changed.status_code, 409, changed.text)
        quarantined = self._ingest(self._event(amount_minor='9000'))
        self.assertEqual(quarantined.status_code, 201, quarantined.text)
        self.assertEqual(quarantined.json()['outcome'], 'quarantined')
        result = self._reconcile()['result']
        self.assertFalse(result['is_match'])
        self.assertEqual(result['projection_actual']['captured_minor'], '10000')
        self.assertGreater(result['unresolved_event_count'], 0)

    def test_csrf_origin_schema_and_session_boundary(self):
        self._login()
        self.assertEqual(self._ingest(self._event(), csrf=False).status_code, 400)
        self.assertEqual(self._ingest(self._event(), origin='https://untrusted.invalid').status_code, 403)
        self.assertEqual(self._ingest(self._event(tenant_id='other-customer')).status_code, 422)
        self.assertEqual(self._ingest(self._event(amount_minor=10000)).status_code, 422)
        rejected_json = self.url_open('/smb/v1/synthetic_pos/events', json={
            'connection_ref': self.connection_ref, 'csrf_token': self.csrf_token(),
        })
        self.assertEqual(rejected_json.status_code, 400)
        self.assertEqual(self.env['smb.source.event'].search_count([('connection_id', '=', self.connection.id)]), 0)

    def test_reader_cannot_inject_but_can_inspect(self):
        self._login(self.staff)
        read = self.url_open('/smb/v1/connector_connections/' + self.connection_ref)
        self.assertEqual(read.status_code, 200, read.text)
        forbidden = self._ingest(self._event())
        self.assertIn(forbidden.status_code, (403, 404), forbidden.text)
        self.assertEqual(self.env['smb.source.event'].search_count([('connection_id', '=', self.connection.id)]), 0)

    def test_current_access_and_cross_store_existence(self):
        self._login()
        key, delivery = str(uuid4()), str(uuid4())
        first = self._ingest(self._event(), key=key, delivery_id=delivery).json()
        forbidden = self.url_open('/smb/v1/connector_connections/' + self.other_connection_ref)
        self.assertEqual(forbidden.status_code, 404)
        self._login(self.other)
        forbidden = self.url_open('/smb/v1/projection_receipts/' + first['receipt_refs'][0])
        self.assertEqual(forbidden.status_code, 404)
        self._login()
        self.store.sudo().write({'member_ids': [Command.unlink(self.owner.id)]})
        self.env.flush_all()
        forbidden = self._ingest(self._event(), key=key, delivery_id=delivery)
        self.assertEqual(forbidden.status_code, 404)

    def test_reconcile_replay_uses_same_job_and_readback(self):
        self._login()
        self._ingest(self._event())
        key = str(uuid4())
        first, second = self._reconcile(key), self._reconcile(key)
        self.assertEqual(first, second)
        job = self.env['smb.reconcile.job'].search([('connection_id', '=', self.connection.id)])
        self.assertEqual(len(job), 1)
        readback = self.url_open('/smb/v1/reconcile_jobs/' + job.public_id)
        self.assertEqual(readback.status_code, 200, readback.text)
        self.assertEqual(readback.json(), first)

    def test_native_scenario_uses_normal_projection_path(self):
        for name, net, deliveries, receipts in [
            ('duplicate', '10000', 3, 1), ('partial_refund', '8000', 3, 2),
            ('refund_first', '8000', 3, 2), ('full_refund', '0', 2, 2),
        ]:
            with self.subTest(scenario=name):
                connection = self.env['smb.connector.connection'].with_user(self.owner).create({
                    'name': name, 'store_id': self.store.id, 'external_store_id': 'scenario-' + uuid4().hex,
                })
                scenario = self.env['smb.synthetic.pos.scenario'].with_user(self.owner).create({
                    'connection_id': connection.id, 'scenario': name,
                })
                action = scenario.action_run()
                job = self.env['smb.reconcile.job'].browse(action['res_id'])
                self.assertEqual(action['res_model'], 'smb.reconcile.job')
                self.assertTrue(job.result['is_match'])
                self.assertEqual(job.result['projection_actual']['net_minor'], net)
                self.assertEqual(self.env['smb.source.delivery'].search_count([('connection_id', '=', connection.id)]), deliveries)
                self.assertEqual(self.env['smb.projection.receipt'].search_count([('connection_id', '=', connection.id)]), receipts)

    def test_native_connection_form_assigns_server_identity_and_status(self):
        with Form(
            self.env['smb.connector.connection'].with_user(self.owner),
            view='agentic_smb_lab.smb_connector_connection_view_form',
        ) as form:
            form.name = 'Connection form regression'
            form.store_id = self.store.with_user(self.owner)
            form.external_store_id = 'native-form-' + uuid4().hex
        self.assertEqual(form.record.status, 'active')
        self.assertTrue(form.record.public_id)
