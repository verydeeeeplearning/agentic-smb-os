"""Native document tests with explicit unit-model fixtures and no external supplier."""

from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from odoo import Command
from odoo.exceptions import AccessError, ConcurrencyError, UserError

from odoo.addons.agentic_smb.models.control_record import ControlError, now

from .common import ReplenishmentCommon


class TestReplenishment(ReplenishmentCommon):
    def test_goal_binding_is_immutable_scoped_and_idempotent(self):
        key, due = str(uuid4()), now(self.env) + timedelta(hours=2)
        task = self.task(key=key, due_at=due)
        self.assertEqual(self.task(key=key, due_at=due), task)
        self.assertEqual(task.initial_onhand, '2')
        self.assertEqual(self.native_onhand(), 2)
        self.assertFalse(task.purchase_id)
        with self.assertRaises(AccessError):
            task.write({'target_qty': '999'})
        with self.assertRaises((ControlError, ConcurrencyError)):
            self.task()
        self.order(task)
        self.assertEqual(self.task(key=key, due_at=due), task)

    def test_unrelated_native_incoming_stock_is_rejected_before_goal_creation(self):
        picking = self.native['stock.picking'].create({'picking_type_id': self.warehouse.in_type_id.id,
            'company_id': self.virtual_company.id, 'partner_id': self.supplier.id,
            'location_id': self.supplier.property_stock_supplier.id,
            'location_dest_id': self.warehouse.lot_stock_id.id,
            'move_ids': [Command.create({'product_id': self.product.id, 'uom_id': self.product.uom_id.id,
                'product_uom_qty': 3, 'company_id': self.virtual_company.id,
                'location_id': self.supplier.property_stock_supplier.id,
                'location_dest_id': self.warehouse.lot_stock_id.id})]})
        picking.action_confirm()
        product = self.product.with_company(self.virtual_company).with_context(warehouse_id=self.warehouse.id)
        product.invalidate_recordset(['incoming_qty'])
        self.assertEqual(product.incoming_qty, 3)
        with self.assertRaises(ControlError) as caught:
            self.task()
        self.assertEqual(caught.exception.code, 'existing_incoming_not_supported')
        self.assertFalse(self.native['smb.replenishment.task'].search([('company_id', '=', self.virtual_company.id)]))
        self.assertFalse(self.native['purchase.order'].search([('company_id', '=', self.virtual_company.id)]))
        self.assertEqual(self.native_onhand(), 2)
        self.assertNotEqual(picking.state, 'done')

    def test_invalid_target_budget_and_deadline_do_not_create_a_native_purchase(self):
        for target, budget in [('0', '20000'), ('01', '20000'), ('-1', '20000'), ('12', '-1'), ('12', '100000001')]:
            with self.assertRaises(ControlError):
                self.task(target=target, budget=budget)
        with self.assertRaises(ControlError):
            self.task(due_at=now(self.env) - timedelta(seconds=1))
        self.assertFalse(self.native['purchase.order'].search([('company_id', '=', self.virtual_company.id)]))

    def test_environment_rejects_cross_company_and_real_supplier_email(self):
        self.supplier.email = 'unit-not-a-recipient@example.invalid'
        with self.assertRaises(ControlError):
            self.task()
        self.supplier.email = False
        other_product = self.native['product.product'].create({'name': 'Wrong company product', 'type': 'consu',
            'is_storable': True, 'company_id': self.env.ref('base.main_company').id})
        with self.assertRaises((ControlError, AccessError, UserError)):
            wrong = self.owner_env()['smb.replenishment.environment']._make(self.store, {
                'name': 'Invalid unit binding', 'warehouse_id': self.warehouse.id, 'product_id': other_product.id,
                'supplier_id': self.supplier.id, 'owner_id': self.owner.id, 'unit_price_minor': '1000'})
            self.owner_env()['smb.replenishment.task']._new(wrong, '12', '20000', now(self.env) + timedelta(hours=2), str(uuid4()))

    def test_shortage_order_uses_native_purchase_and_does_not_treat_incoming_as_stock(self):
        task = self.task()
        before = task._as_payload()
        self.assertEqual(before['inventory'], {'onhand': 2, 'free': 2, 'incoming': 0, 'target': 12, 'shortage': 10, 'new_order_qty': 10})
        _, receipt, purchase = self.order(task)
        self.assertEqual(purchase.state, 'purchase')
        self.assertEqual(purchase.order_line.product_qty, 10)
        self.assertEqual(purchase.amount_total, 10000)
        self.assertEqual(purchase.picking_type_id, self.warehouse.in_type_id)
        self.assertFalse(purchase.invoice_ids)
        self.assertEqual(receipt['effect']['purchase_id'], purchase.id)
        self.assertEqual(self.native_onhand(), 2)
        after = task._as_payload()
        self.assertEqual(after['inventory']['incoming'], 10)
        self.assertEqual(after['inventory']['new_order_qty'], 0)
        self.assertEqual(task.status, 'waiting')
        self.assertFalse(task.completed_at)

    def test_unchanged_waiting_facts_do_not_launch_another_model_or_purchase(self):
        task = self.task()
        self.order(task)
        self.assertFalse(task._as_payload()['ready_for_decision'])
        with self.assertRaises(ControlError) as caught:
            self.start(task)
        self.assertEqual(caught.exception.code, 'replenishment_decision_not_due')
        self.assertEqual(len(task.run_ids), 1)
        self.assertEqual(self.native['purchase.order'].search_count([('replenishment_task_id', '=', task.id)]), 1)

    def test_arrival_requires_independent_manager_fact_and_replays_without_stock_posting(self):
        task = self.task()
        self.order(task)
        with self.assertRaises(ControlError):
            self.worker_record(task)._arrival('unit-forged-arrival', '6', str(uuid4()))
        reference, key = 'unit-independent-delivery', str(uuid4())
        arrival = self.arrive(task, '6', reference=reference, key=key)
        self.assertEqual(self.arrive(task, '6', reference=reference, key=key), arrival)
        with self.assertRaises(ControlError):
            self.arrive(task, '7', reference=reference)
        self.assertEqual(self.native_onhand(), 2)
        self.assertEqual(arrival.status, 'pending')

    def test_prefilled_planned_move_quantity_never_proves_physical_receipt(self):
        task = self.task()
        _, _, purchase = self.order(task)
        purchase.picking_ids.move_ids.quantity = 10
        self.assertEqual(task._as_payload()['inventory']['onhand'], 2)
        self.assertNotEqual(task.status, 'succeeded')
        run = self.start_after_stock_change(task)
        decision = self.decision(run, 'receive', '10')
        self.trace_decision(run, decision)
        with self.assertRaises(ControlError):
            run._apply(decision)
        self.assertTrue(all(picking.state != 'done' for picking in purchase.picking_ids))
        self.assertEqual(self.native_onhand(), 2)

    def start_after_stock_change(self, task):
        # The negative test supplies an explicit independent observation to wake this goal.
        self.arrive(task, '1')
        return self.start(task)

    def test_partial_then_final_native_receipts_reach_target_once(self):
        task = self.task()
        _, _, purchase = self.order(task)
        partial = self.arrive(task, '6')
        partial_run, partial_receipt = self.step(task, 'receive', '6', partial)
        self.assertEqual(self.native_onhand(), 8)
        self.assertEqual(purchase.order_line.qty_received, 6)
        self.assertEqual(task.status, 'waiting')
        self.assertFalse(task.completed_at)
        self.assertEqual(partial_receipt['effect']['incoming_after'], 4)
        open_backorder = purchase.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))
        self.assertEqual(len(open_backorder), 1)
        self.assertTrue(open_backorder.backorder_id)
        self.assertEqual(partial_run._apply(partial_run.result), partial_receipt)
        final = self.arrive(task, '4')
        final_run, final_receipt = self.step(task, 'receive', '4', final)
        done = purchase.picking_ids.filtered(lambda p: p.state == 'done')
        before = done.move_ids.read(['quantity', 'state', 'picked'])
        self.assertEqual(final_run._apply(final_run.result), final_receipt)
        self.assertEqual(done.move_ids.read(['quantity', 'state', 'picked']), before)
        self.assertEqual(self.native_onhand(), 12)
        self.assertEqual(purchase.order_line.qty_received, 10)
        self.assertEqual(task.status, 'succeeded')
        self.assertTrue(task.completed_at)
        self.assertEqual(len(done), 2)
        self.assertEqual(self.arrive(task, '4', reference=final.external_ref), final)

    def test_recorded_purchase_recovery_uses_same_document_and_inference(self):
        task = self.task()
        run = self.start(task)
        decision = self.decision(run, 'order', '10')
        self.trace_decision(run, decision)
        receipt = run._apply(decision)
        self.assertEqual(run.status, 'running')
        calls = run.call_ids.ids
        purchase_id = task.purchase_id.id
        recovered = run._recover()
        self.assertEqual(recovered.status, 'verified')
        self.assertEqual(recovered.effect_receipt, receipt)
        self.assertEqual(recovered.call_ids.ids, calls)
        self.assertEqual(task.purchase_id.id, purchase_id)
        self.assertEqual(self.native['purchase.order'].search_count([('replenishment_task_id', '=', task.id)]), 1)
        self.assertEqual(self.native_onhand(), 2)
        arrival = self.arrive(task, '6')
        run = self.start(task)
        decision = self.decision(run, 'receive', '6', arrival)
        self.trace_decision(run, decision)
        receipt = run._apply(decision)
        picking_id, calls = arrival.picking_id.id, run.call_ids.ids
        self.assertEqual(self.native_onhand(), 8)
        run._recover()
        run._recover()
        self.assertEqual(run.effect_receipt, receipt)
        self.assertEqual(run.call_ids.ids, calls)
        self.assertEqual(arrival.picking_id.id, picking_id)
        self.assertEqual(len(task.purchase_id.sudo().picking_ids.filtered(lambda p: p.state == 'done')), 1)
        self.assertEqual(self.native_onhand(), 8)

    def test_missing_or_changed_model_decision_cannot_create_purchase(self):
        task = self.task()
        run = self.start(task)
        decision = self.decision(run, 'order', '10')
        with self.assertRaises(ControlError):
            run._apply(decision)
        self.trace_decision(run, decision)
        with self.assertRaises(ControlError):
            run._apply(dict(decision, quantity='9'))
        self.assertFalse(task.purchase_id)
        self.assertEqual(self.native_onhand(), 2)

    def test_stock_change_during_model_call_rejects_stale_purchase_decision(self):
        task = self.task()
        run = self.start(task)
        decision = self.decision(run, 'order', '10')
        self.trace_decision(run, decision)
        self.set_native_quantity(3)
        with self.assertRaises(ControlError) as caught:
            run._apply(decision)
        self.assertEqual(caught.exception.code, 'replenishment_facts_changed')
        self.assertFalse(task.purchase_id)
        self.assertEqual(self.native_onhand(), 3)

    def test_arrival_fact_change_during_model_call_rejects_stale_receipt_decision(self):
        task = self.task()
        self.order(task)
        first = self.arrive(task, '6')
        run = self.start(task)
        decision = self.decision(run, 'receive', '6', first)
        self.trace_decision(run, decision)
        self.arrive(task, '4')
        with self.assertRaises(ControlError) as caught:
            run._apply(decision)
        self.assertEqual(caught.exception.code, 'replenishment_facts_changed')
        self.assertEqual(self.native_onhand(), 2)
        self.assertFalse(first.picking_id)
        self.assertEqual(len(task.arrival_ids), 2)

    def test_changed_native_purchase_terms_cannot_be_recovered_or_received(self):
        task = self.task()
        order_run, _, purchase = self.order(task)
        purchase.order_line.price_unit = 999
        self.assertFalse(task._as_payload()['purchase']['terms_match'])
        with self.assertRaises(ControlError):
            order_run._recover()
        arrival = self.arrive(task, '6')
        run = self.start(task)
        decision = self.decision(run, 'receive', '6', arrival)
        self.trace_decision(run, decision)
        with self.assertRaises(ControlError) as caught:
            run._apply(decision)
        self.assertEqual(caught.exception.code, 'native_purchase_terms_changed')
        self.assertEqual(self.native_onhand(), 2)
        self.assertFalse(arrival.picking_id)

    def test_retargeted_native_receipt_is_rejected_before_stock_validation(self):
        task = self.task()
        _, _, purchase = self.order(task)
        picking = purchase.picking_ids
        wrong_location = self.native['stock.location'].create({'name': 'Outside the delegated warehouse',
            'usage': 'internal', 'company_id': self.virtual_company.id})
        picking.location_dest_id = wrong_location
        self.assertEqual(picking.move_ids.location_dest_id, wrong_location)
        arrival = self.arrive(task, '6')
        run = self.start(task)
        decision = self.decision(run, 'receive', '6', arrival)
        self.trace_decision(run, decision)
        before = picking.move_ids.read(['quantity', 'picked', 'state'])
        with patch.object(type(picking), 'button_validate', side_effect=AssertionError('Scope must be checked before native validation')):
            with self.assertRaises(ControlError) as caught:
                run._apply(decision)
        self.assertEqual(caught.exception.code, 'native_receipt_scope_changed')
        self.assertEqual(picking.move_ids.read(['quantity', 'picked', 'state']), before)
        self.assertNotEqual(picking.state, 'done')
        self.assertEqual(arrival.status, 'pending')
        self.assertFalse(arrival.picking_id)
        self.assertEqual(self.native_onhand(), 2)
        self.assertFalse(self.native['stock.quant'].search([
            ('product_id', '=', self.product.id), ('location_id', '=', wrong_location.id), ('quantity', '!=', 0)]))

    def test_extra_native_receipt_product_is_rejected_before_stock_validation(self):
        task = self.task()
        _, _, purchase = self.order(task)
        picking = purchase.picking_ids
        extra_product = self.product.sudo().copy({'name': 'Unrelated unit goods'})
        extra = self.native['stock.move'].create({'product_id': extra_product.id,
            'uom_id': extra_product.uom_id.id, 'product_uom_qty': 1, 'company_id': self.virtual_company.id,
            'picking_id': picking.id, 'picking_type_id': picking.picking_type_id.id,
            'location_id': picking.location_id.id, 'location_dest_id': picking.location_dest_id.id})
        extra._action_confirm()
        extra.write({'quantity': 1, 'picked': True})
        arrival = self.arrive(task, '6')
        run = self.start(task)
        decision = self.decision(run, 'receive', '6', arrival)
        self.trace_decision(run, decision)
        before = picking.move_ids.read(['quantity', 'picked', 'state'])
        with patch.object(type(picking), 'button_validate', side_effect=AssertionError('Extra products must be rejected before native validation')):
            with self.assertRaises(ControlError) as caught:
                run._apply(decision)
        self.assertEqual(caught.exception.code, 'native_receipt_scope_changed')
        self.assertEqual(picking.move_ids.read(['quantity', 'picked', 'state']), before)
        self.assertNotEqual(picking.state, 'done')
        self.assertEqual(arrival.status, 'pending')
        self.assertFalse(arrival.picking_id)
        self.assertEqual(self.native_onhand(), 2)
        self.assertFalse(self.native['stock.quant'].search([
            ('product_id', '=', extra_product.id), ('quantity', '!=', 0)]))

    def test_budget_failure_and_expired_goal_preserve_inventory_without_purchase(self):
        task = self.task(budget='5000')
        run, receipt = self.step(task, 'fail')
        self.assertEqual(task.status, 'failed')
        self.assertEqual(receipt['effect']['failure_reason'], 'budget_exhausted')
        self.assertFalse(task.purchase_id)
        task = self.task()
        pending = self.start(task)
        task._set({'due_at': now(self.env) - timedelta(seconds=1)})
        decision = self.decision(pending, 'order', '10')
        self.trace_decision(pending, decision)
        with self.assertRaises(ControlError):
            pending._apply(decision)
        pending._finish('failed', {'code': 'unit-deadline-expired-before-effect'})
        self.assertEqual(task.status, 'failed')
        self.assertEqual(task.reason, 'deadline_passed')
        self.assertFalse(task.purchase_id)
        self.assertEqual(self.native_onhand(), 2)

    def test_revocation_blocks_new_effect_but_keeps_collected_audit(self):
        task = self.task()
        run = self.start(task)
        decision = self.decision(run, 'order', '10')
        self.trace_decision(run, decision)
        task.action_revoke()
        run._log('failure', {'code': 'unit-authority-revoked'}, str(uuid4()))
        with self.assertRaises(ControlError):
            run._apply(decision)
        run._finish('failed', {'code': 'unit-authority-revoked-before-effect'})
        self.assertEqual(task.status, 'failed')
        self.assertEqual(task.reason, 'authorization_revoked')
        self.assertFalse(task.purchase_id)
        self.assertTrue(run._trace_ready())
        self.assertEqual(self.native_onhand(), 2)

    def test_stopped_goal_keeps_completed_receipt_and_does_not_cancel_native_history(self):
        task = self.task()
        _, _, purchase = self.order(task)
        arrival = self.arrive(task, '6')
        self.step(task, 'receive', '6', arrival)
        done_ids = purchase.picking_ids.filtered(lambda p: p.state == 'done').ids
        task.action_cancel()
        self.assertEqual(task.status, 'cancelled')
        self.assertEqual(purchase.picking_ids.filtered(lambda p: p.state == 'done').ids, done_ids)
        self.assertEqual(self.native_onhand(), 8)
        with self.assertRaises(ControlError):
            self.arrive(task, '4')

    def test_cancelled_native_purchase_cannot_be_hidden_as_delivery_wait(self):
        task = self.task()
        _, _, purchase = self.order(task)
        purchase.button_cancel()
        self.assertEqual(purchase.state, 'cancel')
        run = self.start(task)
        decision = self.decision(run, 'wait')
        self.trace_decision(run, decision)
        with self.assertRaises(ControlError) as caught:
            run._apply(decision)
        self.assertEqual(caught.exception.code, 'wait_condition_missing')
        self.assertFalse(run.effect_receipt)
        self.assertEqual(self.native_onhand(), 2)
        self.assertEqual(self.native['purchase.order'].search_count([('replenishment_task_id', '=', task.id)]), 1)

    def test_cancelled_native_purchase_fails_explicitly_without_second_order(self):
        task = self.task()
        _, _, purchase = self.order(task)
        purchase.button_cancel()
        _, receipt = self.step(task, 'fail')
        self.assertEqual(receipt['effect']['failure_reason'], 'replenishment_replan_required')
        self.assertEqual(task.status, 'failed')
        self.assertEqual(task.reason, 'replenishment_replan_required')
        self.assertFalse(task.completed_at)
        self.assertEqual(self.native_onhand(), 2)
        self.assertEqual(self.native['purchase.order'].search_count([('replenishment_task_id', '=', task.id)]), 1)

    def test_unknown_inference_failure_is_terminal_and_keeps_usage_hold(self):
        task = self.task()
        run = self.start(task)
        call = run._reserve(str(uuid4()))
        call._unknown()
        run._finish('failed', {'code': 'unit-provider-response-unknown'})
        self.assertEqual(task.status, 'failed')
        self.assertEqual(task.reason, 'inference_or_execution_failed')
        self.assertEqual(call.status, 'unknown')
        self.assertEqual(task._inference_used(), 1500)
        self.assertFalse(task.purchase_id)
        self.assertFalse(task._as_payload()['ready_for_decision'])
        with self.assertRaises(ControlError):
            self.start(task)
        self.assertEqual(len(task.run_ids), 1)
        self.assertEqual(self.native_onhand(), 2)

    def test_single_active_run_and_cross_run_model_budget_are_bounded(self):
        task = self.task()
        run = self.start(task)
        with self.assertRaises(ControlError):
            self.start(task)
        decision = self.decision(run, 'order', '10')
        self.trace_decision(run, decision, calls=3, input_tokens=10000, output_tokens=1000)
        run._apply(decision)
        run._finish('verified', decision)
        for _index in range(4):
            arrival = self.arrive(task, '2')
            self.step(task, 'receive', '2', arrival, calls=3, input_tokens=10000, output_tokens=1000)
        self.assertEqual(task._inference_used(), 22500)
        self.assertEqual(self.native_onhand(), 10)
        self.arrive(task, '2')
        final = self.start(task)
        final._reserve(str(uuid4()))._settle(10000, 1000, 'unit-final-cap')
        with self.assertRaises(ControlError) as caught:
            final._reserve(str(uuid4()))
        self.assertEqual(caught.exception.code, 'model_budget_exhausted')
        self.assertEqual(task._inference_used(), 24000)
        self.assertEqual(self.native_onhand(), 10)
        self.assertNotEqual(task.status, 'succeeded')

    def test_unassigned_service_and_worker_supplied_arrival_are_denied(self):
        task = self.task()
        with self.assertRaises((ControlError, AccessError)):
            task.with_user(self.outsider)._as_payload()
        self.store.sudo().write({'member_ids': [Command.unlink(self.worker.id)]})
        with self.assertRaises((ControlError, AccessError)):
            self.start(task)
