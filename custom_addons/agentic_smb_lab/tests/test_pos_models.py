import hashlib
import json
from itertools import permutations
from unittest.mock import patch
from uuid import UUID, uuid4

from odoo import Command
from odoo.addons.base.tests.common import BaseCommon
from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import new_test_user

from odoo.addons.agentic_smb.models.control_record import IdempotencyConflict


class TestSyntheticPos(BaseCommon):
    _test_user_groups = ('agentic_smb.group_smb_manager',)
    _ingest_models = (
        'smb.source.event', 'smb.source.delivery', 'smb.external.order',
        'smb.external.payment', 'smb.external.refund', 'smb.pos.projection',
        'smb.projection.receipt', 'smb.consumer.inbox', 'smb.outbox.event',
        'smb.idempotency.record',
    )

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = new_test_user(
            cls.env, login='smb_pos_manager', groups='agentic_smb.group_smb_manager',
            company_id=cls.company.id,
        )
        cls.staff = new_test_user(
            cls.env, login='smb_pos_staff', groups='agentic_smb.group_smb_user',
            company_id=cls.company.id,
        )
        cls.other_manager = new_test_user(
            cls.env, login='smb_pos_other_manager', groups='agentic_smb.group_smb_manager',
            company_id=cls.company.id,
        )
        cls.other_company = cls.env['res.company'].sudo().create({'name': 'POS other company'})
        cls.other_company_user = new_test_user(
            cls.env, login='smb_pos_other_company', groups='agentic_smb.group_smb_manager',
            company_id=cls.other_company.id,
        )
        cls.store = cls.env['smb.store'].with_user(cls.manager).with_context(
            allowed_company_ids=[cls.company.id],
        ).create({'name': 'Synthetic POS A', 'member_ids': [Command.link(cls.staff.id)]})
        cls.other_store = cls.env['smb.store'].with_user(cls.other_manager).with_context(
            allowed_company_ids=[cls.company.id],
        ).create({'name': 'Synthetic POS B'})
        cls.connection = cls.env['smb.connector.connection'].with_user(cls.manager).with_context(
            allowed_company_ids=[cls.company.id],
        ).create({'name': 'Synthetic A', 'store_id': cls.store.id, 'external_store_id': 'synthetic-a'})
        cls.other_connection = cls.env['smb.connector.connection'].with_user(cls.other_manager).with_context(
            allowed_company_ids=[cls.company.id],
        ).create({'name': 'Synthetic B', 'store_id': cls.other_store.id, 'external_store_id': 'synthetic-b'})

    def _new_connection(self):
        return self.env['smb.connector.connection'].with_user(self.manager).with_context(
            allowed_company_ids=[self.company.id],
        ).create({'name': 'Permutation fixture', 'store_id': self.store.id, 'external_store_id': uuid4().hex})

    def _event(self, *, connection=None, refund=False, **values):
        connection = connection or self.connection
        body = {
            'schema_version': 1,
            'event_id': 'event-refund-1' if refund else 'event-payment-1',
            'event_type': 'refund.confirmed' if refund else 'payment.captured',
            # This known fixture scalar is input data, not the service caller's authority.
            'external_store_id': connection.sudo().external_store_id,
            'order_id': 'order-1',
            'payment_id': 'payment-1',
            'currency': 'KRW',
            'amount_minor': '2000' if refund else '10000',
            'occurred_at': '2026-11-06T10:05:00Z' if refund else '2026-11-06T10:00:00Z',
        }
        if refund:
            body['refund_id'] = 'refund-1'
        return body | values

    def _ingest(self, body, *, connection=None, key=None, delivery_id=None, user=None):
        connection = (connection or self.connection).with_user(user or self.manager).with_context(
            allowed_company_ids=(user or self.manager).company_ids.ids,
        )
        raw = body if isinstance(body, str) else json.dumps(body, separators=(',', ':'), ensure_ascii=False)
        return connection._ingest(raw, delivery_id or str(uuid4()), str(uuid4()), key or str(uuid4()))

    def _records(self, model, connection=None):
        return self.env[model].sudo().search([('connection_id', '=', (connection or self.connection).id)])

    def _counts(self, connection=None):
        return {model: len(self._records(model, connection)) for model in self._ingest_models}

    def _reconcile(self, *, connection=None, user=None):
        connection = (connection or self.connection).with_user(user or self.manager).with_context(
            allowed_company_ids=(user or self.manager).company_ids.ids,
        )
        return connection._reconcile(str(uuid4()), str(uuid4()))

    def _assert_totals(self, captured, refunded, *, connection=None, matched=True):
        job = self._reconcile(connection=connection)
        self.assertEqual(job.status, 'succeeded')
        result = job.result
        expected = {
            'captured_minor': str(captured), 'refunded_minor': str(refunded),
            'net_minor': str(captured - refunded),
        }
        self.assertEqual(result['source_expected'], expected)
        self.assertEqual(result['projection_actual'], expected)
        self.assertEqual(result['coverage'], 'received_events_only')
        self.assertEqual(result['is_match'], matched)
        return result

    def test_payment_projection_has_real_receipt_and_explicit_boundary(self):
        body = self._event()
        expected_raw = json.dumps(body, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
        result = self._ingest(body)
        self.assertEqual(result['outcome'], 'projected')
        self.assertEqual(result['boundary'], {
            'provider': 'synthetic', 'target_kind': 'synthetic_projection',
            'accounting_posted': False, 'stock_moved': False, 'external_api_called': False,
        })
        self.assertEqual(str(UUID(result['event_ref'])), result['event_ref'])
        self.assertEqual(len(result['receipt_refs']), 1)
        projection = self._records('smb.pos.projection')
        receipt = self._records('smb.projection.receipt')
        self.assertEqual((len(projection), len(receipt)), (1, 1))
        self.assertEqual(receipt.target_model, 'smb.pos.projection')
        self.assertEqual(receipt.target_record_id, projection.id)
        self.assertEqual(receipt.projection_id, projection)
        event = self._records('smb.source.event')
        delivery = self._records('smb.source.delivery')
        self.assertEqual(event.raw_bytes.content, expected_raw)
        self.assertEqual(delivery.raw_bytes.content, expected_raw)
        self.assertEqual(event.raw_hash, hashlib.sha256(expected_raw).hexdigest())
        self.assertEqual(delivery.raw_hash, event.raw_hash)
        self.assertEqual(len(self._records('smb.consumer.inbox')), 1)
        self.assertEqual(len(self._records('smb.outbox.event')), 1)
        self._assert_totals(10000, 0)

    def test_three_deliveries_share_one_event_fact_and_effect(self):
        event = self._event()
        responses = [self._ingest(event, delivery_id=f'delivery-{number}') for number in range(3)]
        self.assertEqual([response['outcome'] for response in responses], ['projected', 'duplicate', 'duplicate'])
        self.assertEqual(len({response['event_ref'] for response in responses}), 1)
        self.assertEqual(len({response['delivery_ref'] for response in responses}), 3)
        for model in ('smb.source.event', 'smb.external.payment', 'smb.pos.projection',
                      'smb.projection.receipt', 'smb.consumer.inbox', 'smb.outbox.event'):
            self.assertEqual(len(self._records(model)), 1, model)
        self.assertEqual(len(self._records('smb.source.delivery')), 3)
        self._assert_totals(10000, 0)

    def test_new_event_id_for_same_payment_or_refund_is_not_a_new_effect(self):
        original = self._ingest(self._event())
        duplicate = self._ingest(self._event(event_id='another-payment-event'))
        refund = self._ingest(self._event(refund=True))
        refund_duplicate = self._ingest(self._event(refund=True, event_id='another-refund-event'))
        self.assertNotEqual(original['event_ref'], duplicate['event_ref'])
        self.assertEqual(original['receipt_refs'], duplicate['receipt_refs'])
        self.assertEqual(refund['receipt_refs'], refund_duplicate['receipt_refs'])
        self.assertEqual(duplicate['outcome'], 'duplicate')
        self.assertEqual(refund_duplicate['outcome'], 'duplicate')
        self.assertEqual(len(self._records('smb.source.event')), 4)
        self.assertEqual(len(self._records('smb.pos.projection')), 2)
        self.assertEqual(len(self._records('smb.projection.receipt')), 2)
        self.assertEqual(len(self._records('smb.outbox.event')), 2)
        self._assert_totals(10000, 2000)

    def test_event_conflict_is_preserved_without_rewriting_original(self):
        self._ingest(self._event())
        original = self._records('smb.source.event')
        original_hash = original.raw_hash
        conflict = self._ingest(self._event(amount_minor='9999'))
        self.assertEqual(conflict['outcome'], 'quarantined')
        self.assertEqual(original.raw_hash, original_hash)
        self.assertEqual(self._records('smb.external.payment').amount_minor, '10000')
        self.assertEqual(self._records('smb.pos.projection').amount_minor, '10000')
        self.assertEqual(len(self._records('smb.source.delivery')), 2)
        self.assertEqual(len(self._records('smb.projection.receipt')), 1)
        result = self._assert_totals(10000, 0, matched=False)
        self.assertGreater(result['conflict_delivery_count'], 0)

    def test_fact_amount_or_parent_conflict_cannot_add_an_effect(self):
        self._ingest(self._event())
        conflict = self._ingest(self._event(event_id='payment-conflict', order_id='other-order'))
        self.assertEqual(conflict['outcome'], 'quarantined')
        self._ingest(self._event(refund=True))
        conflict = self._ingest(self._event(refund=True, event_id='refund-conflict', payment_id='other-payment'))
        self.assertEqual(conflict['outcome'], 'quarantined')
        self.assertEqual(len(self._records('smb.external.order')), 1)
        self.assertEqual(len(self._records('smb.external.payment')), 1)
        self.assertEqual(len(self._records('smb.external.refund')), 1)
        self.assertEqual(len(self._records('smb.pos.projection')), 2)
        self._assert_totals(10000, 2000, matched=False)

    def test_partial_refunds_and_full_refund_never_double_count(self):
        self._ingest(self._event())
        self._ingest(self._event(refund=True))
        self._ingest(self._event(refund=True))
        self._assert_totals(10000, 2000)
        self._ingest(self._event(refund=True, event_id='refund-event-2', refund_id='refund-2', amount_minor='3000'))
        self._assert_totals(10000, 5000)
        self._ingest(self._event(refund=True, event_id='refund-event-3', refund_id='refund-3', amount_minor='5000'))
        self._assert_totals(10000, 10000)
        self.assertEqual(len(self._records('smb.external.refund')), 3)
        self.assertEqual(len(self._records('smb.projection.receipt')), 4)
        self.assertEqual(len(self._records('smb.outbox.event')), 4)

    def test_refund_before_payment_waits_then_resolves_same_fact(self):
        pending = self._ingest(self._event(refund=True))
        self.assertEqual(pending['outcome'], 'pending')
        refund = self._records('smb.external.refund')
        self.assertFalse(refund.payment_id)
        self.assertEqual(refund.projection_status, 'pending')
        self.assertFalse(self._records('smb.external.payment'))
        self.assertFalse(self._records('smb.external.order'))
        self.assertFalse(self._records('smb.pos.projection'))
        self._ingest(self._event(refund=True))
        result = self._reconcile().result
        self.assertFalse(result['is_match'])
        self.assertGreater(result['pending_event_count'], 0)
        self._ingest(self._event())
        self.assertEqual(self._records('smb.external.refund'), refund)
        self.assertTrue(refund.payment_id)
        self.assertEqual(refund.projection_status, 'applied')
        self.assertEqual(len(self._records('smb.source.event')), 2)
        self.assertEqual(len(self._records('smb.pos.projection')), 2)
        self.assertEqual(len(self._records('smb.outbox.event')), 2)
        self._assert_totals(10000, 2000)

    def test_all_valid_delivery_orders_converge_to_the_same_facts(self):
        expected_facts = {('payment', 'payment-1'), ('refund', 'refund-1'), ('refund', 'refund-2')}
        for order in permutations(range(3)):
            with self.subTest(delivery_order=order):
                connection = self._new_connection()
                events = [
                    self._event(connection=connection),
                    self._event(connection=connection, refund=True),
                    self._event(connection=connection, refund=True, event_id='refund-event-2',
                                refund_id='refund-2', amount_minor='3000'),
                ]
                for index in order:
                    self._ingest(events[index], connection=connection)
                result = self._assert_totals(10000, 5000, connection=connection)
                self.assertEqual(result['pending_event_count'], 0)
                self.assertEqual(result['quarantined_event_count'], 0)
                projections = self._records('smb.pos.projection', connection)
                self.assertEqual({(record.kind, record.external_fact_id) for record in projections}, expected_facts)
                self.assertEqual(len(self._records('smb.projection.receipt', connection)), 3)
                self.assertEqual(len(self._records('smb.consumer.inbox', connection)), 3)
                self.assertEqual(len(self._records('smb.outbox.event', connection)), 3)

    def test_excess_refund_is_quarantined_without_clamping(self):
        self._ingest(self._event())
        self._ingest(self._event(refund=True, amount_minor='8000'))
        excess = self._ingest(self._event(refund=True, event_id='excess', refund_id='refund-2', amount_minor='4000'))
        self.assertEqual(excess['outcome'], 'quarantined')
        self.assertEqual(len(self._records('smb.projection.receipt')), 2)
        self.assertEqual(len(self._records('smb.pos.projection')), 2)
        refund = self._records('smb.external.refund').filtered(lambda record: record.external_id == 'refund-2')
        self.assertEqual(refund.amount_minor, '4000')
        self.assertEqual(refund.projection_status, 'quarantined')
        result = self._reconcile().result
        self.assertFalse(result['is_match'])
        self.assertEqual(result['projection_actual'], {
            'captured_minor': '10000', 'refunded_minor': '8000', 'net_minor': '2000',
        })

    def test_mapping_mismatch_does_not_project_into_bound_store(self):
        result = self._ingest(self._event(external_store_id=self.other_connection.sudo().external_store_id))
        self.assertEqual(result['outcome'], 'quarantined')
        self.assertFalse(self._records('smb.external.payment'))
        self.assertFalse(self._records('smb.pos.projection'))
        self.assertFalse(self._records('smb.pos.projection', self.other_connection))

    def test_invalid_money_and_schema_are_rejected_without_rows(self):
        before = self._counts()
        invalid_amounts = [None, True, False, 10000, 1.5, '-1', '0', '00', '01', '+1', '1e3', ' 1', '1.0', str(2**63)]
        for amount in invalid_amounts:
            with self.subTest(amount=amount), self.assertRaises(ValidationError), self.cr.savepoint():
                self._ingest(self._event(amount_minor=amount))
        invalid_changes = [
            {'schema_version': True}, {'schema_version': 2}, {'currency': 'USD'},
            {'event_type': 'payment.unknown'}, {'tenant_id': 'untrusted'},
            {'occurred_at': '2026-11-06T10:00:00'}, {'occurred_at': 'not-a-date'},
            {'occurred_at': '2026-11-06T10:00:00+00:99'},
            {'occurred_at': '2026-11-06T10:00:00+01:60'},
        ]
        for changes in invalid_changes:
            with self.subTest(changes=changes), self.assertRaises(ValidationError), self.cr.savepoint():
                self._ingest(self._event(**changes))
        duplicate_key = json.dumps(self._event())[:-1] + ', "amount_minor":"9000"}'
        for raw in (duplicate_key, '[]', '{invalid'):
            with self.subTest(raw=raw), self.assertRaises(ValidationError), self.cr.savepoint():
                self._ingest(raw)
        self.assertEqual(self._counts(), before)

    def test_money_above_32bit_and_next_day_refund_remain_exact(self):
        self._ingest(self._event(amount_minor='5000000000', occurred_at='2026-11-06T23:59:59+09:00'))
        self._ingest(self._event(refund=True, amount_minor='2000000001', occurred_at='2026-11-07T00:00:01+09:00'))
        self._assert_totals(5000000000, 2000000001)
        self.assertEqual(str(self._records('smb.external.payment').business_day), '2026-11-06')
        self.assertEqual(str(self._records('smb.external.refund').business_day), '2026-11-07')
        self.assertEqual(str(self._records('smb.external.payment').occurred_at), '2026-11-06 14:59:59')

    def test_two_payments_for_same_order_are_distinct_facts(self):
        self._ingest(self._event(amount_minor='6000'))
        self._ingest(self._event(event_id='capture-2', payment_id='payment-2', amount_minor='4000'))
        self._ingest(self._event(refund=True, payment_id='payment-2', amount_minor='1000'))
        self._assert_totals(10000, 1000)
        self.assertEqual(len(self._records('smb.external.order')), 1)
        self.assertEqual(len(self._records('smb.external.payment')), 2)
        self.assertEqual(len(self._records('smb.projection.receipt')), 3)

    def test_http_request_key_is_separate_from_event_and_fact_identity(self):
        key = str(uuid4())
        first = self._ingest(self._event(), key=key, delivery_id='same-http-delivery')
        after = self._counts()
        replayed = self._ingest(self._event(), key=key, delivery_id='same-http-delivery')
        self.assertTrue(replayed['http_replayed'])
        self.assertEqual(replayed['delivery_ref'], first['delivery_ref'])
        self.assertEqual(replayed['receipt_refs'], first['receipt_refs'])
        self.assertEqual(self._counts(), after)
        with self.assertRaises(IdempotencyConflict), self.cr.savepoint():
            self._ingest(self._event(amount_minor='9000'), key=key, delivery_id='same-http-delivery')
        self.assertEqual(self._counts(), after)

    def test_projection_receipt_failure_rolls_back_the_whole_ingest(self):
        before = self._counts()
        Receipt = type(self.env['smb.projection.receipt'])

        def fail_after_projection(*args, **kwargs):
            self.assertEqual(len(self._records('smb.pos.projection')), before['smb.pos.projection'] + 1)
            raise RuntimeError('Injected receipt persistence failure')

        with self.assertRaisesRegex(RuntimeError, 'Injected receipt'), self.cr.savepoint(), patch.object(
            Receipt, '_create_internal', autospec=True, side_effect=fail_after_projection,
        ):
            self._ingest(self._event())
        self.assertEqual(self._counts(), before)
        self._ingest(self._event())
        self._assert_totals(10000, 0)

    def test_reconciliation_detects_actual_projection_corruption(self):
        self._ingest(self._event())
        projection = self._records('smb.pos.projection')
        # Corruption is injected below the immutable product API to test the independent oracle.
        self.cr.execute('UPDATE smb_pos_projection SET amount_minor=%s WHERE id=%s', ['9999', projection.id])
        projection.invalidate_recordset(['amount_minor'])
        result = self._reconcile().result
        self.assertFalse(result['is_match'])
        self.assertGreater(result['difference_count'], 0)
        self.assertEqual(result['source_expected']['captured_minor'], '10000')
        self.assertEqual(result['projection_actual']['captured_minor'], '9999')

    def test_reconciliation_detects_projection_date_corruption_with_equal_totals(self):
        self._ingest(self._event())
        projection = self._records('smb.pos.projection')
        original_day, original_stamp = projection.business_day, projection.occurred_at
        for day, stamp in (
            ('2026-11-07', original_stamp), (original_day, '2026-11-06 09:59:59'),
        ):
            with self.subTest(business_day=day, occurred_at=stamp):
                # Reset both fields so each variant changes only one fact attribute.
                self.cr.execute(
                    'UPDATE smb_pos_projection SET business_day=%s, occurred_at=%s WHERE id=%s',
                    [day, stamp, projection.id],
                )
                projection.invalidate_recordset(['business_day', 'occurred_at'])
                result = self._reconcile().result
                self.assertEqual(result['source_expected'], result['projection_actual'])
                self.assertFalse(result['is_match'])
                self.assertIn('projection_content_mismatch', result['difference_codes'])

    def test_current_access_is_required_for_replay_and_historical_records(self):
        key = str(uuid4())
        self._ingest(self._event(), key=key, delivery_id='revoked-delivery')
        receipt = self._records('smb.projection.receipt').with_user(self.manager)
        self.store.sudo().write({'member_ids': [Command.unlink(self.manager.id)]})
        with self.assertRaises(AccessError):
            self._ingest(self._event(), key=key, delivery_id='revoked-delivery')
        with self.assertRaises(AccessError):
            receipt._as_payload()
        with self.assertRaises(AccessError):
            self._reconcile()

    def test_cross_store_and_company_do_not_grant_access(self):
        self._ingest(self._event())
        receipt = self._records('smb.projection.receipt')
        for user in (self.other_manager, self.other_company_user):
            with self.subTest(user=user.login):
                connection = self.connection.with_user(user).with_context(allowed_company_ids=user.company_ids.ids)
                with self.assertRaises(AccessError):
                    connection._as_payload()
                with self.assertRaises(AccessError):
                    self._ingest(self._event(), user=user)
                with self.assertRaises(AccessError):
                    receipt.with_user(user).read(['public_id'])

    def test_connection_identity_and_real_provider_cannot_be_forged(self):
        for values in (
            {'public_id': str(uuid4())}, {'provider': 'toss_place'},
            {'store_id': self.other_store.id}, {'company_id': self.other_company.id}, {'revision': 999},
        ):
            with self.subTest(values=values), self.assertRaises(AccessError):
                self.connection.with_user(self.manager).write(values)
        with self.assertRaises(AccessError):
            self.env['smb.connector.connection'].with_user(self.staff).create({
                'name': 'Unauthorized', 'store_id': self.store.id, 'external_store_id': 'untrusted',
            })

    def test_staff_cannot_read_raw_source_or_delivery_bytes(self):
        self._ingest(self._event())
        event = self._records('smb.source.event').with_user(self.staff)
        delivery = self._records('smb.source.delivery').with_user(self.staff)
        self.assertTrue(event.read(['public_id']))
        with self.assertRaises(AccessError):
            event.read(['raw_bytes'])
        with self.assertRaises(AccessError):
            event.read(['canonical_payload'])
        with self.assertRaises(AccessError):
            delivery.read(['raw_bytes'])

    def test_staff_can_read_and_reconcile_but_cannot_inject_or_mutate_facts(self):
        self._ingest(self._event())
        self._ingest(self._event(refund=True))
        result = self._reconcile(user=self.staff).result
        self.assertTrue(result['is_match'])
        with self.assertRaises(AccessError):
            self._ingest(self._event(event_id='unauthorized-injection'), user=self.staff)
        for model in self._ingest_models:
            records = self._records(model)
            self.assertTrue(records, model)
            for record in (records[:1].with_user(self.manager), records[:1].sudo()):
                with self.subTest(model=model, su=record.env.su):
                    with self.assertRaises(AccessError):
                        record.write({})
                    with self.assertRaises(AccessError):
                        record.unlink()
                    with self.assertRaises(AccessError):
                        record.create({})

    def test_disabled_connection_and_inactive_store_block_new_ingest(self):
        self.connection.with_user(self.manager).write({'status': 'disabled'})
        with self.assertRaises(AccessError):
            self._ingest(self._event())
        self.connection.with_user(self.manager).write({'status': 'active'})
        self.store.with_user(self.manager).write({'active': False})
        with self.assertRaises(AccessError):
            self._ingest(self._event())
