"""One business day of provider orders is compared with the sales orders they became, order by order, from the real
documents. A reconciliation is a record of what was compared; it changes no order, sales order, stock or accounting entry."""

from datetime import datetime, time, timedelta, timezone
from uuid import uuid4

import pytz
from odoo import Command
from odoo.addons.agentic_smb.models.control_record import ControlError
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from .common import iso, order, orders_envelope
from .test_projection import ProjectionCommon, code_of

SEOUL = pytz.timezone('Asia/Seoul')
DAYS = 2            # the fixture orders were created two days ago, so their business day is over


def past(index, lines, **changes):
    return order(index, lines, days=DAYS, **changes)


def past_orders():
    return [past('001', [(0, 2), (1, 1)]), past('002', [(2, 1)], discount=700), past('003', [(1, 2)], state='CANCELLED'),
            past('004', [(3, 1)])]


def day_of(snapshot):
    return datetime.fromisoformat(snapshot['created_at'].replace('Z', '+00:00')).astimezone(SEOUL).date()


def window(day, first_hour=0, last_hour=24):
    """A collection window inside one Seoul business day, given in hours from its midnight."""
    start = SEOUL.localize(datetime.combine(day, time.min)).astimezone(timezone.utc)
    return {'from': iso(start + timedelta(hours=first_hour)), 'to': iso(start + timedelta(hours=last_hour))}


class ReconcileCommon(ProjectionCommon):
    def setUp(self):
        super().setUp()
        self.day = day_of(past_orders()[0])
        self.day_text = self.day.isoformat()

    def collect(self, orders=None, *, hours=(0, 24)):
        """Ingest orders with a window of the business day and map every product code."""
        envelope = orders_envelope(past_orders() if orders is None else orders, window=window(self.day, *hours))
        self.as_worker()._ingest_orders(envelope, str(uuid4()))
        for code, product in self.products.items():
            self.as_owner()._map_product(code, product.with_user(self.owner), str(uuid4()))

    def project_all(self):
        return self.as_worker()._project_ready(str(uuid4()))

    def reconcile(self, *, user=None, day=None, key=None):
        return self.connection.with_user(user or self.worker)._reconcile_pos_sales(self.day_text if day is None else day, key or str(uuid4()))

    def codes(self):
        return self.reconcile().result['difference_codes']

    def sale_of(self, index):
        return self.pos_order(index).receipt_id.sale_order_id

    def jobs(self):
        return self.admin['smb.pos.sales.reconcile'].search([('connection_id', '=', self.connection.id)])


@tagged('-at_install', 'post_install')
class TestReconcile(ReconcileCommon):
    def test_every_order_of_the_day_is_compared_with_its_sales_order(self):
        self.collect()
        self.project_all()
        job = self.reconcile()
        result = job.result
        self.assertEqual(result['provider'], {'completed_count': 3, 'completed_minor': '11800', 'cancelled_count': 1,
                                              'cancelled_minor': '3000', 'open_count': 0})
        self.assertEqual(result['odoo'], {'sale_order_count': 2, 'sale_minor': '9800'})
        self.assertEqual(result['unprojected_minor'], '2000')
        self.assertEqual(result['differences'], [{'order_id': 'MOCK-RETAIL-004', 'code': 'not_projected', 'readiness': 'code_missing'}])
        self.assertEqual((job.verdict, job.difference_count, job.order_count, job.source_complete), ('needs_review', 1, 4, True))
        self.assertEqual((job.business_date, job.timezone, job.requested_by_id), (self.day, 'Asia/Seoul', self.worker))
        self.assertEqual((job.completed_minor, job.sale_minor, job.unprojected_minor), ('11800', '9800', '2000'))
        self.assertIn('MOCK-RETAIL-004', job.difference_text)
        payload = job._as_payload()
        self.assertEqual((payload['reconcile_ref'], payload['business_date'], payload['is_match'], payload['difference_codes']),
                         (job.public_id, self.day_text, False, ['not_projected']))

    def test_a_day_whose_completed_orders_all_became_sales_orders_matches(self):
        self.collect(past_orders()[:3])
        self.project_all()
        job = self.reconcile()
        self.assertEqual((job.verdict, job.result['is_match'], job.result['differences']), ('matched', True, []))
        self.assertFalse(job.difference_text)

    def test_a_reconciliation_changes_no_document(self):
        self.collect()
        self.project_all()

        def state():
            return (self.sales().mapped('state'), self.sales().mapped('amount_total'), self.stock('SKU-WATER-500'),
                    self.pos_order('001').projection_state, self.admin['account.move'].search_count([('company_id', '=', self.shop.id)]),
                    self.admin['stock.move'].search_count([('company_id', '=', self.shop.id)]))
        before = state()
        self.reconcile()
        self.assertEqual(state(), before)

    def test_collections_that_together_cover_the_day_are_complete_and_a_gap_is_not(self):
        self.collect(hours=(0, 12))
        self.assertIn('source_incomplete', self.codes())
        self.collect(hours=(13, 24))
        self.assertIn('source_incomplete', self.codes())
        self.collect(hours=(12, 13))
        job = self.reconcile()
        self.assertNotIn('source_incomplete', job.result['difference_codes'])
        self.assertTrue(job.source_complete)

    def test_an_unresolved_collection_problem_makes_the_day_incomplete(self):
        self.collect()
        self.assertNotIn('source_incomplete', self.codes())
        broken = orders_envelope(past_orders(), window=window(self.day))
        broken['complete_window'] = False
        broken['quarantines'] = [{'kind': 'invalid_order_snapshot', 'raw_ref': 'x'}]
        self.as_worker()._ingest_orders(broken, str(uuid4()))
        job = self.reconcile()
        self.assertIn('source_incomplete', job.result['difference_codes'])
        self.assertEqual((job.verdict, job.source_complete), ('needs_review', False))
        self.collect()                                  # a complete collection resolves the open problem
        self.assertNotIn('source_incomplete', self.codes())

    def test_a_collection_says_nothing_about_the_time_after_it_finished(self):
        today = datetime.now(SEOUL).date()
        # The window claims the whole of today, but the collection finished now, before today is over.
        self.as_worker()._ingest_orders(orders_envelope(past_orders(), window=window(today)), str(uuid4()))
        job = self.reconcile(day=today.isoformat())
        self.assertEqual((job.order_count, job.source_complete, job.result['difference_codes']), (0, False, ['source_incomplete']))

    def test_without_a_complete_order_collection_nothing_is_reconciled(self):
        self.assertEqual(code_of(self, self.reconcile), 'order_sync_required')
        self.assertFalse(self.jobs())

    def test_the_business_day_must_be_a_date_that_has_begun(self):
        self.collect()
        tomorrow = (datetime.now(SEOUL) + timedelta(days=1)).date().isoformat()
        for bad in ('2026-13-01', '20261109', '', None, 5, tomorrow):
            with self.subTest(day=bad):
                self.assertEqual(code_of(self, lambda: self.connection.with_user(self.worker)._reconcile_pos_sales(bad, str(uuid4()))),
                                 'invalid_business_date')
        self.assertFalse(self.jobs())

    def test_orders_of_another_day_are_not_part_of_the_day(self):
        earlier = order('005', [(0, 1)], days=DAYS + 1)
        self.collect(past_orders() + [earlier])
        job = self.reconcile()
        self.assertEqual(job.order_count, 4)
        self.assertNotIn('MOCK-RETAIL-005', str(job.result))
        other = self.reconcile(day=day_of(earlier).isoformat())
        self.assertEqual((other.order_count, other.result['provider']['completed_minor']), (1, '1000'))
        self.assertEqual(other.result['difference_codes'], ['not_projected', 'source_incomplete'])

    def test_an_order_stays_in_the_business_day_it_was_first_seen_in(self):
        self.collect(past_orders()[:1])
        # A newer snapshot of the same order reports a creation time one day later.
        self.collect([order('001', [(0, 2), (1, 1)], days=DAYS - 1, minutes=30)])
        job = self.reconcile()
        self.assertEqual((job.order_count, job.result['provider']['completed_minor']), (1, '3500'))

    def test_a_sales_order_changed_in_odoo_after_projection_is_a_difference(self):
        self.collect(past_orders()[:2])
        self.project_all()
        self.assertEqual(self.reconcile().verdict, 'matched')
        self.sale_of('002').order_line[0].price_unit = 6000
        job = self.reconcile()
        self.assertEqual(job.result['differences'], [{'order_id': 'MOCK-RETAIL-002', 'code': 'amount_mismatch'}])
        self.assertEqual(job.result['odoo']['sale_minor'], '8800')
        self.sale_of('001')._action_cancel()
        job = self.reconcile()
        self.assertEqual(job.result['difference_codes'], ['amount_mismatch', 'sale_order_not_confirmed'])
        self.assertEqual(job.result['odoo'], {'sale_order_count': 1, 'sale_minor': '5300'})

    def test_goods_returned_in_odoo_after_projection_are_a_difference(self):
        self.collect(past_orders()[:1])
        self.project_all()
        self.assertEqual(self.reconcile().verdict, 'matched')
        back = self.sale_of('001').picking_ids._create_return()
        back.move_ids[0].product_uom_qty = 1
        back.move_ids[1:].unlink()
        back.action_confirm()
        back.move_ids.quantity = 1
        back.move_ids.picked = True
        back.with_context(skip_backorder=True).button_validate()
        self.assertEqual(back.state, 'done')
        job = self.reconcile()
        self.assertEqual(job.result['differences'], [{'order_id': 'MOCK-RETAIL-001', 'code': 'delivery_not_done'}])

    def test_a_provider_cancellation_after_projection_stays_a_difference_until_odoo_is_cancelled_too(self):
        self.collect(past_orders()[:2])
        self.project_all()
        self.collect([past('001', [(0, 2), (1, 1)], state='CANCELLED', minutes=30)])
        self.assertEqual(self.codes(), ['cancelled_after_projection', 'review_pending'])
        self.pos_order('001').receipt_id.with_user(self.owner)._resolve_review(str(uuid4()))
        self.assertEqual(self.codes(), ['cancelled_after_projection'])
        self.sale_of('001')._action_cancel()
        job = self.reconcile()
        self.assertEqual((job.verdict, job.result['odoo']['sale_minor'], job.result['provider']['cancelled_minor']),
                         ('matched', '6300', '3500'))

    def test_the_same_request_returns_the_same_result_and_a_result_is_never_edited(self):
        self.collect()
        key = str(uuid4())
        job = self.reconcile(key=key)
        self.assertEqual(self.reconcile(key=key), job)
        newer = self.reconcile()
        self.assertNotEqual(newer, job)
        self.assertEqual(newer.scope_manifest_hash, job.scope_manifest_hash)
        yesterday = (self.day - timedelta(days=1)).isoformat()
        self.assertEqual(code_of(self, lambda: self.reconcile(day=yesterday, key=key)), 'idempotency_conflict')
        with self.assertRaises(ControlError):
            job.sudo()._set({'verdict': 'matched'})
        with self.assertRaises(AccessError):
            job.with_user(self.owner).write({'verdict': 'matched'})
        with self.assertRaises(AccessError):
            job.with_user(self.owner).unlink()

    def test_the_scope_hash_follows_the_compared_documents(self):
        self.collect()
        first = self.reconcile().scope_manifest_hash
        self.project_all()
        second = self.reconcile().scope_manifest_hash
        self.assertNotEqual(first, second)
        self.sale_of('001').order_line[0].price_unit = 999
        self.assertNotEqual(self.reconcile().scope_manifest_hash, second)

    def test_only_the_worker_or_a_manager_of_the_store_reconciles(self):
        self.collect()
        self.assertEqual(self.reconcile(user=self.owner).requested_by_id, self.owner)
        clerk = new_test_user(self.env, login='pos_recon_clerk', groups='agentic_smb.group_smb_worker',
                              company_id=self.shop.id, company_ids=[Command.set([self.shop.id])])
        self.store.sudo().write({'member_ids': [Command.link(clerk.id)]})
        self.assertEqual(code_of(self, lambda: self.reconcile(user=clerk)), 'role_forbidden')
        with self.assertRaises((ControlError, AccessError)):
            self.reconcile(user=self.outsider)
        self.assertEqual(len(self.jobs()), 1)

    def test_a_manager_starts_a_reconciliation_from_the_screen(self):
        wizard = self.env['smb.pos.sales.reconcile.intake'].with_user(self.owner).create({
            'connection_id': self.connection.id, 'business_date': self.day})
        with self.assertRaises(UserError) as caught:
            wizard.action_apply()
        self.assertNotIsInstance(caught.exception, ControlError)
        self.assertIn('order_sync_required', str(caught.exception))
        self.collect()
        action = wizard.action_apply()
        job = self.jobs()
        self.assertEqual((action['res_model'], action['res_id']), ('smb.pos.sales.reconcile', job.id))
        self.assertEqual((job.business_date, job.requested_by_id), (self.day, self.owner))
        self.assertEqual(wizard.action_apply()['res_id'], job.id)         # the same form does not create a second result
