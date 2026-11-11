"""Order snapshots of the orders contract are stored once, checked again by the server and never guessed at."""

import copy
from uuid import uuid4

from odoo.addons.agentic_smb.models.control_record import ControlError, digest
from odoo.tests import tagged

from .common import PosSalesCommon, order, orders_envelope, pages, retail_orders


def code_of(test, callback):
    with test.assertRaises(ControlError) as caught:
        callback()
    return caught.exception.code


@tagged('-at_install', 'post_install')
class TestOrderIngest(PosSalesCommon):
    def orders(self):
        return self.env['smb.pos.sales.order'].sudo().search([('connection_id', '=', self.connection.id)], order='order_ref')

    def test_orders_are_stored_with_the_reason_they_wait(self):
        sync = self.ingest_orders()
        self.assertEqual(sync.status, 'complete')
        self.assertEqual((sync.kind, sync.received_count, sync.applied_count), ('orders', 4, 4))
        self.assertEqual(self.readiness(), {'MOCK-RETAIL-001': 'mapping_required', 'MOCK-RETAIL-002': 'mapping_required',
                                            'MOCK-RETAIL-003': 'cancelled', 'MOCK-RETAIL-004': 'code_missing'})
        first = self.orders()[0]
        self.assertEqual((first.state, first.total_minor, first.line_count), ('COMPLETED', '3500', 2))
        self.assertEqual(first.snapshot['lines'][0]['item_code'], 'SKU-WATER-500')
        self.assertEqual(first.store_id, self.store)
        self.assertEqual(first.waiting_note, 'SKU-WATER-500 (생수 500ml), SKU-RAMEN-01 (컵라면)')
        self.assertEqual(self.orders()[3].waiting_note, '코드 없는 상품')
        self.assertFalse(self.orders()[2].waiting_note)
        self.assertEqual(first.lines_text.splitlines()[0], '생수 500ml [SKU-WATER-500] 1,000원 x 2 = 2,000원')
        self.assertEqual(self.orders()[1].lines_text.splitlines()[-1], '주문 할인 -700원')
        self.map_code('SKU-WATER-500')
        self.assertEqual(first.waiting_note, 'SKU-RAMEN-01 (컵라면)')
        self.map_code('SKU-RAMEN-01')
        self.assertFalse(first.waiting_note)
        self.assertTrue(sync.display_name.startswith('주문 수집 '))

    def test_ingest_needs_the_operations_worker_of_this_store(self):
        self.assertEqual(code_of(self, lambda: self.as_owner()._ingest_orders(orders_envelope(), str(uuid4()))), 'role_forbidden')
        stranger = self.connection.with_user(self.outsider)
        with self.assertRaises(Exception):
            stranger._ingest_orders(orders_envelope(), str(uuid4()))
        self.assertFalse(self.orders())

    def test_the_same_request_and_the_same_sync_are_applied_once(self):
        data, key = orders_envelope(), str(uuid4())
        first = self.ingest_orders(data, key=key)
        self.assertEqual(self.ingest_orders(data, key=key), first)
        self.assertEqual(self.ingest_orders(data), first)            # a new request key with the same sync reference
        self.assertEqual(len(self.orders()), 4)
        self.assertEqual(self.env['smb.pos.sales.sync'].sudo().search_count([('connection_id', '=', self.connection.id)]), 1)
        changed = copy.deepcopy(data)
        changed['orders'].pop()
        changed['pages'] = pages((3, 0))
        self.assertEqual(code_of(self, lambda: self.ingest_orders(changed)), 'provider_sync_conflict')
        self.assertEqual(code_of(self, lambda: self.ingest_orders(changed, key=key)), 'idempotency_conflict')

    def test_a_newer_snapshot_replaces_and_an_older_one_is_ignored(self):
        self.ingest_orders()
        cancelled = order('001', [(0, 2), (1, 1)], state='CANCELLED', minutes=30)
        sync = self.ingest_orders(orders_envelope([cancelled]))
        self.assertEqual((sync.status, sync.applied_count, sync.ignored_count), ('complete', 1, 0))
        self.assertEqual(self.readiness()['MOCK-RETAIL-001'], 'cancelled')
        stale = self.ingest_orders(orders_envelope([order('001', [(0, 2), (1, 1)])]))
        self.assertEqual((stale.status, stale.applied_count, stale.ignored_count), ('complete', 0, 1))
        self.assertEqual(self.orders()[0].state, 'CANCELLED')
        self.assertEqual(len(self.orders()), 4)

    def test_same_version_with_other_content_is_quarantined_and_alerts_the_owner(self):
        self.ingest_orders()
        changed = order('001', [(0, 3), (1, 1)])
        sync = self.ingest_orders(orders_envelope([changed, order('005', [(0, 1)])]))
        self.assertEqual(sync.status, 'quarantined')
        self.assertEqual(sync.problem_codes, ['same_version_conflict'])
        self.assertEqual(sync.applied_count, 0)
        self.assertEqual(len(self.orders()), 4)                       # nothing of a quarantined sync is applied
        self.assertEqual(self.orders()[0].snapshot['lines'][0]['quantity'], '2')
        incident = self.env['smb.operations.incident'].sudo().search([('connection_id', '=', self.connection.id), ('status', '=', 'open')])
        self.assertEqual(incident.mapped('kind'), ['order_gap'])
        self.assertEqual(incident.owner_id, self.owner)
        self.ingest_orders(orders_envelope([order('005', [(0, 1)])]))
        self.assertEqual(incident.status, 'resolved')

    def alerts(self):
        return self.env['smb.operations.incident'].sudo().search([('connection_id', '=', self.connection.id)], order='id')

    def test_a_complete_collection_ends_the_failure_a_worker_reported_for_the_provider(self):
        connection = self.connection.sudo()
        for code, kind, state in (('authentication_failed', 'auth_failure', 'auth_failed'), ('transport_failed', 'data_gap', 'recovering')):
            with self.subTest(code=code):
                self.as_worker()._failure(code, str(uuid4()))
                alert = self.alerts()[-1]
                self.assertEqual((alert.kind, alert.status, connection.status), (kind, 'open', state))
                partial = orders_envelope()
                partial['pages'] = pages((4,))                             # no terminal empty page: the collection is not complete
                self.ingest_orders(partial)
                self.assertEqual((alert.status, connection.status), ('open', state))   # an incomplete collection proves nothing
                self.ingest_orders()
                self.assertEqual((alert.status, connection.status), ('resolved', 'pending'))
                self.assertTrue(alert.resolved_at)
                self.assertFalse(self.alerts().filtered(lambda item: item.status == 'open'))

    def test_an_alert_the_payment_collection_raised_for_its_own_data_is_not_closed_by_an_order_collection(self):
        connection = self.connection.sudo()
        gap = connection._incident('data_gap', 'incomplete_or_quarantined_source')
        connection._set({'status': 'recovering'})
        self.as_worker()._failure('transport_failed', str(uuid4()))        # the alert of that kind is already open: no second one
        self.ingest_orders()
        self.assertEqual((self.alerts().mapped('status'), gap.status, connection.status), (['open'], 'open', 'recovering'))

    def test_an_incomplete_window_is_recorded_but_not_applied(self):
        data = orders_envelope()
        data['complete_window'] = False
        data['quarantines'] = [{'kind': 'invalid_order_snapshot', 'raw_ref': 'x'}]
        sync = self.ingest_orders(data)
        self.assertEqual((sync.status, sync.problem_codes), ('quarantined', ['incomplete_or_quarantined_source']))
        self.assertFalse(self.orders())
        data = orders_envelope()
        data['pages'] = pages((4,))                                    # no terminal empty page
        self.assertEqual(self.ingest_orders(data).status, 'quarantined')

    def test_envelopes_outside_the_contract_are_refused(self):
        def changed(mutate):
            data = orders_envelope()
            mutate(data)
            return data
        cases = {
            'other merchant': (lambda d: d.update(merchant_ref='420000000002'), 'provider_envelope_mismatch'),
            'other mode': (lambda d: d.update(mode='live_readonly'), 'provider_envelope_mismatch'),
            'payments contract': (lambda d: d.update(contract_version='toss-place-payments@1'), 'provider_envelope_mismatch'),
            'old provider-named contract': (lambda d: d.update(contract_version='toss-place-orders@1'), 'provider_envelope_mismatch'),
            'no provider': (lambda d: d.pop('provider'), 'provider_envelope_mismatch'),
            'another provider': (lambda d: d.update(provider='sample_pos'), 'provider_envelope_mismatch'),
            'provider that is not an id': (lambda d: d.update(provider=['toss_place']), 'provider_envelope_mismatch'),
            'extra field': (lambda d: d.update(note='x'), 'provider_envelope_mismatch'),
            'personal field in an order': (lambda d: d['orders'][0].update(orderer={'name': 'MOCK PRIVATE CUSTOMER'}), 'invalid_provider_order'),
            'tampered lines total': (lambda d: d['orders'][0].update(lines_total_minor='1'), 'provider_lines_total_mismatch'),
            'repeated order': (lambda d: d['orders'].append(copy.deepcopy(d['orders'][0])), 'provider_order_scope'),
            'window backwards': (lambda d: d['window'].update({'from': d['window']['to']}), 'invalid_provider_window'),
            'time without offset': (lambda d: d['orders'][0].update(updated_at='2026-11-06T10:00:00'), 'invalid_provider_time'),
            'page path escape': (lambda d: d['pages'][0].update(raw_ref='../secret.json'), 'invalid_provider_page'),
        }
        for name, (mutate, expected) in cases.items():
            with self.subTest(case=name):
                self.assertEqual(code_of(self, lambda: self.ingest_orders(changed(mutate))), expected)
        self.assertFalse(self.orders())

    def test_order_payload_has_no_internal_ids_and_names_its_source(self):
        self.ingest_orders()
        payload = self.orders()[0].with_user(self.worker)._as_payload()
        self.assertEqual(payload['order_id'], 'MOCK-RETAIL-001')
        self.assertEqual(payload['readiness'], 'mapping_required')
        self.assertEqual(payload['connection_ref'], self.connection.public_id)
        self.assertEqual(payload['source_mode'], 'mock_contract')
        self.assertNotIn('id', payload)

    def test_summary_lists_the_codes_that_block_orders(self):
        self.ingest_orders()
        self.map_code('SKU-WATER-500')
        summary = self.as_worker()._pos_sales_payload()
        self.assertEqual(summary['orders'], {'mapping_required': 2, 'cancelled': 1, 'code_missing': 1})
        self.assertEqual(summary['unmapped_codes'], ['SKU-RAMEN-01', 'SKU-UMBRELLA'])
        self.assertEqual(summary['active_mappings'], 1)
        self.assertEqual(summary['timezone'], 'Asia/Seoul')          # a worker needs it to ask for one business day

    def test_raw_hash_is_kept_as_received(self):
        data = retail_orders()
        self.ingest_orders(orders_envelope(data))
        self.assertEqual(self.orders()[0].source_hash, data[0]['raw_hash'])
        self.assertEqual(self.orders()[0].source_hash, digest({k: v for k, v in data[0].items() if k != 'raw_hash'}))
