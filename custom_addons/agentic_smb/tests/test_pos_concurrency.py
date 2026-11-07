import json
from uuid import uuid4

from odoo import SUPERUSER_ID, api
from odoo.http.retrying import retrying
from odoo.modules.registry import Registry
from odoo.tests.common import BaseCase, get_db_name, new_test_user, tagged
from odoo.tools import SQL, mute_logger


@tagged('-at_install', 'post_install')
class TestSyntheticPosConcurrency(BaseCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.registry = Registry(get_db_name())
        with cls.registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            user = new_test_user(
                env, login='smb_pos_race_' + uuid4().hex,
                groups='agentic_smb.group_smb_manager',
            )
            cls.user_id = user.id
            cls.partner_id = user.partner_id.id
            cls.company_id = user.company_id.id
            Store = env['smb.store'].with_user(user).with_context(allowed_company_ids=[cls.company_id])
            store = Store.create({'name': 'Isolated POS concurrency fixture'})
            cls.store_id = store.id
            connection = env['smb.connector.connection'].with_user(user).with_context(
                allowed_company_ids=[cls.company_id],
            ).create({'name': 'Concurrent synthetic POS', 'store_id': store.id, 'external_store_id': uuid4().hex})
            cls.connection_id = connection.id
            cls.external_store_id = connection.external_store_id
        cls.addClassCleanup(cls._clean_committed_fixture)

    @classmethod
    def _clean_committed_fixture(cls):
        with cls.registry.cursor() as cr:
            # Only this independently committed fixture bypasses immutable product deletion.
            for table in (
                'smb_idempotency_record', 'smb_reconcile_job', 'smb_outbox_event',
                'smb_consumer_inbox', 'smb_projection_receipt', 'smb_pos_projection',
                'smb_external_refund', 'smb_external_payment', 'smb_external_order',
                'smb_source_delivery', 'smb_source_event',
            ):
                cr.execute(SQL('DELETE FROM %s WHERE connection_id = %s', SQL.identifier(table), cls.connection_id))
            cr.execute('DELETE FROM smb_connector_connection WHERE id=%s', [cls.connection_id])
            cr.execute('DELETE FROM smb_store_user_rel WHERE store_id=%s', [cls.store_id])
            cr.execute('DELETE FROM smb_store WHERE id=%s', [cls.store_id])
            env = api.Environment(cr, SUPERUSER_ID, {})
            env['res.users'].browse(cls.user_id).unlink()
            env['res.partner'].browse(cls.partner_id).unlink()

    @mute_logger('odoo.sql_db')
    def test_overlapping_transactions_retry_to_one_complete_projection(self):
        raw = json.dumps({
            'schema_version': 1, 'event_id': 'event-race', 'event_type': 'payment.captured',
            'external_store_id': self.external_store_id, 'order_id': 'order-race',
            'payment_id': 'payment-race', 'currency': 'KRW', 'amount_minor': '10000',
            'occurred_at': '2026-11-06T10:00:00Z',
        }, separators=(',', ':'))
        key = str(uuid4())
        context = {'allowed_company_ids': [self.company_id]}
        with self.registry.cursor() as first_cr, self.registry.cursor() as second_cr:
            first_env = api.Environment(first_cr, self.user_id, context)
            second_env = api.Environment(second_cr, self.user_id, context)
            first_connection = first_env['smb.connector.connection'].browse(self.connection_id)
            second_connection = second_env['smb.connector.connection'].browse(self.connection_id)
            # Both real RR snapshots predate the committed connection stream revision.
            first_connection._as_payload()
            second_connection._as_payload()
            first = first_connection._ingest(raw, 'race-delivery', str(uuid4()), key)
            self.assertEqual(first['outcome'], 'projected')
            first_cr.commit()
            attempts = []

            def second_attempt():
                attempts.append(True)
                return second_connection._ingest(raw, 'race-delivery', str(uuid4()), key)

            second = retrying(second_attempt, second_env, close_on_commit=False)
            self.assertEqual(len(attempts), 2)
            self.assertTrue(second['http_replayed'])
            self.assertEqual(second['event_ref'], first['event_ref'])
            self.assertEqual(second['delivery_ref'], first['delivery_ref'])
            self.assertEqual(second['receipt_refs'], first['receipt_refs'])

        with self.registry.cursor() as cr:
            env = api.Environment(cr, self.user_id, context)
            for model in (
                'smb.source.event', 'smb.source.delivery', 'smb.external.order',
                'smb.external.payment', 'smb.pos.projection', 'smb.projection.receipt',
                'smb.consumer.inbox', 'smb.outbox.event', 'smb.idempotency.record',
            ):
                self.assertEqual(env[model].search_count([('connection_id', '=', self.connection_id)]), 1, model)
            connection = env['smb.connector.connection'].browse(self.connection_id)
            result = connection._reconcile(str(uuid4()), str(uuid4())).result
            self.assertTrue(result['is_match'])
            self.assertEqual(result['projection_actual'], {
                'captured_minor': '10000', 'refunded_minor': '0', 'net_minor': '10000',
            })
