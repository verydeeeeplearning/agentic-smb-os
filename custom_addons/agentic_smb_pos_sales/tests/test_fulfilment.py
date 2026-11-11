"""The fulfilment policy of a connection: a POS sale is delivered at once, an order that is shipped later keeps its
delivery waiting. The policy in force at the projection is kept on the receipt and decides what a reconciliation expects."""

from uuid import uuid4

from odoo.exceptions import AccessError
from odoo.tests import tagged

from .test_projection import code_of
from .test_reconcile import ReconcileCommon, past


@tagged('-at_install', 'post_install')
class TestFulfilment(ReconcileCommon):
    def defer(self, policy='deferred', *, user=None, key=None):
        return self.connection.with_user(user or self.owner)._set_pos_fulfilment(policy, key or str(uuid4()))

    def on_hand(self, code):
        return self.products[code].sudo().with_context(warehouse_id=self.warehouse.id).qty_available

    def test_a_connection_delivers_at_once_until_a_manager_of_the_store_defers_it(self):
        self.assertEqual(self.connection.sudo().pos_fulfilment, 'immediate')
        key = str(uuid4())
        self.assertEqual(self.defer(key=key).pos_fulfilment, 'deferred')
        self.assertEqual(self.defer(key=key).pos_fulfilment, 'deferred')
        self.assertEqual(self.as_worker()._pos_sales_payload()['fulfilment'], 'deferred')
        self.assertEqual(self.defer('immediate').pos_fulfilment, 'immediate')
        events = self.admin['smb.control.event'].search([('kind', '=', 'pos_sales.fulfilment_changed')])
        self.assertEqual([event.payload['fulfilment'] for event in events.sorted('id')], ['deferred', 'immediate'])

    def test_only_a_manager_of_the_store_changes_the_policy_and_only_to_a_known_one(self):
        self.assertEqual(code_of(self, lambda: self.defer(user=self.worker)), 'role_forbidden')
        with self.assertRaises(AccessError):
            self.defer(user=self.outsider)
        for policy in ('later', '', None, True, ['deferred']):
            with self.subTest(policy=policy):
                self.assertEqual(code_of(self, lambda: self.defer(policy)), 'invalid_fulfilment')
        self.assertEqual(self.connection.sudo().pos_fulfilment, 'immediate')

    def test_a_deferred_connection_confirms_the_sales_order_and_leaves_the_delivery_waiting(self):
        self.defer()
        self.prepare()
        receipt = self.project('001')
        sale = receipt.sudo().sale_order_id
        self.assertEqual((sale.state, sale.amount_total), ('sale', 3500))
        self.assertTrue(sale.picking_ids)
        self.assertFalse(set(sale.picking_ids.mapped('state')) & {'done', 'cancel'})
        self.assertEqual(sale.order_line.mapped('qty_delivered'), [0, 0])
        self.assertEqual((self.on_hand('SKU-WATER-500'), self.on_hand('SKU-RAMEN-01')), (10, 10))   # nothing left the stock
        self.assertEqual((receipt.fulfilment, receipt.status, receipt.picking_names), ('deferred', 'projected', ', '.join(sale.picking_ids.mapped('name'))))
        self.assertEqual(self.pos_order('001').projection_state, 'projected')
        self.assertFalse(sale.invoice_ids)

    def test_an_immediate_connection_delivers_as_before_and_says_so_on_the_receipt(self):
        self.prepare()
        receipt = self.project('001')
        self.assertEqual((receipt.fulfilment, receipt.sudo().sale_order_id.picking_ids.mapped('state')), ('immediate', ['done']))
        self.assertEqual((self.on_hand('SKU-WATER-500'), self.on_hand('SKU-RAMEN-01')), (8, 9))

    def test_a_receipt_keeps_the_policy_that_was_in_force_when_it_was_made(self):
        self.prepare()
        first = self.project('001')
        self.defer()
        second = self.project('002')
        self.assertEqual((first.fulfilment, second.fulfilment), ('immediate', 'deferred'))
        self.assertEqual((first.sudo().sale_order_id.picking_ids.mapped('state'), second.sudo().sale_order_id.order_line.mapped('qty_delivered')[0]),
                         (['done'], 0))

    def test_a_waiting_delivery_is_no_difference_for_an_order_that_was_projected_as_deferred(self):
        self.defer()
        self.collect([past('001', [(0, 2), (1, 1)]), past('002', [(2, 1)], discount=700), past('003', [(1, 2)], state='CANCELLED')])
        self.assertEqual(len(self.project_all()['projected']), 2)
        job = self.reconcile()
        self.assertEqual((job.verdict, job.result['difference_codes'], job.result['odoo']), ('matched', [], {'sale_order_count': 2, 'sale_minor': '9800'}))
        self.defer('immediate')                                 # the receipts decide, not the policy of today
        self.assertEqual(self.reconcile().verdict, 'matched')

    def test_a_deferred_order_that_was_shipped_since_still_matches(self):
        self.defer()
        self.collect([past('001', [(0, 2), (1, 1)])])
        self.project_all()
        sale = self.sales()
        for picking in sale.picking_ids:
            for move in picking.move_ids:
                move.quantity = move.product_uom_qty
            picking.move_ids.picked = True
            picking.with_context(skip_backorder=True, skip_sms=True).button_validate()
        self.assertEqual(sale.picking_ids.mapped('state'), ['done'])
        self.assertEqual(self.reconcile().verdict, 'matched')
