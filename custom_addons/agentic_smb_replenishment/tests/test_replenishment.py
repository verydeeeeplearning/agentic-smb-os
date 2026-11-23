"""Native document tests with explicit unit-model fixtures and no external supplier."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from psycopg2.errors import UniqueViolation

from odoo import Command
from odoo.addons.base.tests.common import BaseCommon
from odoo.exceptions import AccessError, ConcurrencyError, UserError
from odoo.tests import new_test_user
from odoo.tools import mute_logger

from odoo.addons.agentic_smb.api.records import ControlError, now
from odoo.addons.agentic_smb.api.records import LIMITS

from ..models.replenishment import CUSTOMER, VIRTUAL, read_stock
from .common import ReplenishmentCommon


class TestReplenishment(ReplenishmentCommon):
    def test_target_quantity_cap_is_inclusive(self):
        cap = LIMITS['replenishment.max_quantity']
        with self.assertRaises(ControlError) as caught:
            self.task(target=str(cap + 1))
        self.assertEqual(caught.exception.code, 'quantity_limit')
        self.assertEqual(self.task(target=str(cap)).target_qty, str(cap))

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

    def test_a_refused_decision_fails_its_run_and_ends_the_goal_so_that_the_model_is_not_asked_again(self):
        task = self.task()
        run = self.start(task)
        decision = dict(self.decision(run, 'order', '10'), task_ref=str(uuid4()))  # the model copied the reference of the goal wrongly
        self.trace_decision(run, decision)
        with self.assertRaises(ControlError) as refused:
            run._apply(decision)
        self.assertEqual(refused.exception.code, 'invalid_replenishment_decision')
        run._finish('failed', {'code': 'invalid_replenishment_decision'})
        self.assertEqual((run.status, task.status, task.reason), ('failed', 'failed', 'inference_or_execution_failed'))
        self.assertFalse(task.purchase_id)
        self.assertFalse(run.effect_receipt)
        self.assertFalse(task._as_payload()['ready_for_decision'])
        with self.assertRaises(ControlError):
            self.start(task)  # nothing starts a second run; the owner of a monitor line reopens the line (_reopen)
        self.assertEqual(len(task.run_ids), 1)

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


class EnvironmentRuleHelpers:
    """Every refusal of an environment uses one error code per mode, so a test is only evidence when the environment is
    valid except for one aspect. The helpers build such environments."""

    CODE = 'dedicated_virtual_environment_required'
    CUSTOMER_CODE = 'customer_environment_scope_required'

    def check(self, parts, **kwargs):
        return parts.environment.with_env(parts.owner_env)._validate(**kwargs)

    def assert_refused(self, parts, code=None, status=403, **kwargs):
        with self.assertRaises(ControlError) as caught:
            self.check(parts, **kwargs)
        self.assertEqual((caught.exception.code, caught.exception.status), (code or self.CODE, status))

    def virtual(self, **changes):
        return self.build_environment(self.make_company('Unit rule company'), **changes)

    def default_company_parts(self, **changes):
        # The default company of a customer database is the one the module must refuse in virtual mode.
        company = self.env.ref('base.main_company').sudo()
        company.currency_id = self.env.ref('base.KRW').sudo()
        return self.build_environment(company, **changes)

    def customer(self, *, currency='KRW', **changes):
        # A customer database keeps its own default company and often leaves products and suppliers without a company.
        company = self.env.ref('base.main_company').sudo()
        company.currency_id = self.env.ref('base.' + currency).sudo()
        changes.setdefault('public_master', True)
        return self.build_environment(company, mode='customer_erp', **changes)


class TestEnvironmentRules(EnvironmentRuleHelpers, ReplenishmentCommon):
    """Characterize every refusal of the dedicated virtual environment before stage 8 changes the rules.

    `test_valid_environment_passes_every_rule` is the control that shows a valid environment is not refused.
    """

    def test_valid_environment_passes_every_rule(self):
        parts = self.virtual()
        self.assertEqual(self.check(parts), parts.environment)
        self.assertEqual(self.environment.with_env(self.owner_env())._validate(), self.environment)

    def test_default_company_is_refused(self):
        self.assert_refused(self.default_company_parts())

    def test_supplier_with_email_is_refused(self):
        self.assert_refused(self.virtual(supplier_email='unit-not-a-recipient@example.invalid'))

    def test_product_and_supplier_without_company_are_refused_in_virtual_mode(self):
        self.assert_refused(self.virtual(public_master=True))
        parts = self.virtual()
        parts.product.sudo().company_id = False
        self.assert_refused(parts)
        parts = self.virtual()
        parts.supplier.sudo().company_id = False
        self.assert_refused(parts)

    def test_master_data_of_another_company_is_refused(self):
        other = self.env.ref('base.main_company')
        parts = self.virtual()
        parts.product.sudo().company_id = other
        self.assert_refused(parts)
        parts = self.virtual()
        parts.supplier.sudo().company_id = other
        self.assert_refused(parts)

    def test_warehouse_of_another_company_is_refused(self):
        parts = self.virtual()
        # The other warehouse is valid in every other respect, so only its company can cause the refusal.
        other = self.env['stock.warehouse'].sudo().create({'name': 'Unit other warehouse', 'code': 'O' + uuid4().hex[:4],
            'company_id': self.env.ref('base.main_company').id, 'reception_steps': 'one_step'})
        other.in_type_id.create_backorder = 'always'
        # The company check of the field forbids this binding at creation, so the stored row is changed directly.
        self.env.cr.execute('UPDATE smb_replenishment_environment SET warehouse_id = %s WHERE id = %s',
            [other.id, parts.environment.id])
        parts.environment.invalidate_recordset()
        self.assert_refused(parts)

    def test_product_that_is_not_storable_is_refused(self):
        self.assert_refused(self.virtual(storable=False))

    def test_lot_or_serial_tracking_is_refused(self):
        for tracking in ('lot', 'serial'):
            self.assert_refused(self.virtual(tracking=tracking))

    def test_unit_other_than_piece_is_refused(self):
        self.assert_refused(self.virtual(uom=self.env.ref('uom.product_uom_dozen')))

    def test_two_step_receipt_is_refused(self):
        self.assert_refused(self.virtual(reception_steps='two_steps'))

    def test_backorder_setting_other_than_always_is_refused(self):
        for backorder in ('ask', 'never'):
            self.assert_refused(self.virtual(backorder=backorder))

    def test_real_time_valuation_is_refused(self):
        self.assert_refused(self.virtual(valuation='real_time'))

    def test_currency_other_than_won_is_refused(self):
        company = self.make_company('Unit rule dollar company', currency='USD')
        self.assert_refused(self.build_environment(company))

    def test_unit_price_over_the_limit_is_refused_and_the_limit_itself_passes(self):
        self.assert_refused(self.virtual(unit_price='1000001'), 'virtual_unit_price_limit', 422)
        self.assertTrue(self.check(self.virtual(unit_price='1000000')))

    def test_purchase_approval_setting_does_not_change_the_rules(self):
        # Customer databases often use two-step purchase approval; the current rules do not read it.
        company = self.make_company('Unit two step company', po_double_validation='two_step')
        parts = self.build_environment(company)
        self.assertTrue(self.check(parts))
        self.assertEqual(company.po_double_validation, 'two_step')

    def test_staff_and_negative_stock_helpers_work_on_native_documents(self):
        parts = self.virtual()
        self.set_stock(parts, 5)
        purchase = self.staff_purchase(parts, 7)
        self.assertEqual((purchase.state, purchase.order_line.product_qty), ('purchase', 7))
        self.staff_receive(parts, purchase, 3)
        self.assertEqual(purchase.order_line.qty_received, 3)
        self.make_negative_stock(parts, 20)
        product = parts.product.with_company(parts.company).with_context(warehouse_id=parts.warehouse.id)
        product.invalidate_recordset(['qty_available'])
        self.assertEqual(product.qty_available, 5 + 3 - 20)


class TestCustomerEnvironment(EnvironmentRuleHelpers, ReplenishmentCommon):
    """Customer mode: the Odoo of a real company, approved purchases and no virtual arrival evidence."""

    POLICY_KEYS = {'authorized', 'unit_price_minor', 'max_purchase_minor', 'due_at', 'deadline_passed', 'mode',
                   'supplier_ref', 'currency'}

    def test_the_default_company_is_accepted_in_customer_mode_only(self):
        parts = self.customer()
        self.assertEqual(self.check(parts), parts.environment)
        self.assertEqual((parts.environment.mode, parts.environment.approval_required), ('customer_erp', True))
        self.assert_refused(self.default_company_parts())

    def test_customer_mode_accepts_shared_master_data_and_a_supplier_email(self):
        for changes in ({'public_master': True}, {'public_master': False},
                        {'supplier_email': 'unit-supplier@example.invalid'}):
            with self.subTest(changes=list(changes)):
                parts = self.customer(**changes)
                self.assertEqual(self.check(parts), parts.environment)

    def test_customer_master_data_of_another_company_is_refused(self):
        other = self.make_company('Unit other master company')
        parts = self.customer()
        parts.product.sudo().company_id = other
        self.assert_refused(parts, self.CUSTOMER_CODE)
        parts = self.customer()
        parts.supplier.sudo().company_id = other
        self.assert_refused(parts, self.CUSTOMER_CODE)

    def test_scope_violations_are_refused_with_the_customer_code(self):
        for changes in ({'tracking': 'lot'}, {'uom': self.env.ref('uom.product_uom_dozen')},
                        {'reception_steps': 'two_steps'}, {'storable': False}, {'currency': 'USD'}):
            with self.subTest(changes=list(changes)):
                self.assert_refused(self.customer(**changes), self.CUSTOMER_CODE)

    def test_backorder_and_valuation_settings_do_not_matter_when_employees_receive(self):
        # D19: only an Agent that validates receipts needs 'always' and 'periodic'; the receiving tests show employees can use any.
        for changes in ({'backorder': 'ask'}, {'backorder': 'never'}, {'valuation': 'real_time'}):
            with self.subTest(changes=list(changes)):
                parts = self.customer(**changes)
                self.assertEqual(self.check(parts), parts.environment)
        self.assert_refused(self.virtual(backorder='ask'))
        self.assert_refused(self.virtual(valuation='real_time'))

    def test_the_approval_flag_follows_the_mode(self):
        self.assert_refused(self.customer(approval_required=False), self.CUSTOMER_CODE)
        self.assert_refused(self.virtual(approval_required=True))

    def test_unit_price_limit_has_its_own_customer_code(self):
        self.assert_refused(self.customer(unit_price='1000001'), 'customer_unit_price_limit', 422)
        self.assertTrue(self.check(self.customer(unit_price='1000000')))

    def test_the_deadline_hours_of_a_customer_environment_must_exceed_the_approval_window(self):
        for hours in (0, 1, 24, 2161, 100000):
            with self.subTest(hours=hours):
                self.assert_refused(self.customer(deadline_hours=hours), self.CUSTOMER_CODE)
        for hours in (25, 168, 2160):
            with self.subTest(hours=hours):
                parts = self.customer(deadline_hours=hours)
                self.assertEqual(self.check(parts), parts.environment)

    def test_a_virtual_environment_keeps_its_fixed_deadline(self):
        parts = self.virtual()
        self.assertEqual(parts.environment.deadline_hours, 0)
        self.assertTrue(self.check(parts))

    def test_virtual_only_callers_refuse_a_customer_environment(self):
        parts = self.customer()
        self.assertTrue(self.check(parts))
        self.assert_refused(parts, mode='virtual_erp')
        self.assertTrue(self.check(self.virtual(), mode='virtual_erp'))

    def test_customer_task_run_and_profile_name_the_customer_mode(self):
        parts = self.switch_environment(self.customer())
        self.set_stock(parts, 2)
        task = self.task()
        payload = task._as_payload()
        self.assertEqual((payload['policy']['mode'], payload['boundary']['mode']), ('customer_erp', 'customer_erp'))
        self.assertFalse(payload['boundary']['physical_receipt_verified'])
        self.assertFalse(payload['boundary']['external_supplier_contacted'])
        self.assertEqual(task._runtime_profile()['prompt_version'], 'customer-replenishment@3')
        run = self.start(task)
        self.assertEqual(run.profile['prompt_version'], 'customer-replenishment@3')
        self.assertEqual(run._as_payload()['boundary']['mode'], 'customer_erp')

    def test_a_customer_effect_receipt_names_the_customer_mode(self):
        parts = self.switch_environment(self.customer())
        self.set_stock(parts, 12)
        task = self.task(target='12')
        run, _receipt = self.step(task, 'complete')
        self.assertEqual((task.status, run.effect_receipt['boundary']['mode']), ('succeeded', 'customer_erp'))

    def test_virtual_facts_and_profile_keep_their_shape(self):
        task = self.task()
        payload = task._as_payload()
        self.assertEqual(payload['boundary'], {'mode': 'virtual_erp', 'native_purchase_and_stock': True,
            'external_supplier_contacted': False, 'real_payment': False, 'physical_receipt_verified': False})
        self.assertEqual(set(payload['policy']), self.POLICY_KEYS)
        self.assertEqual(payload['policy']['mode'], 'virtual_erp')
        self.assertEqual(task._runtime_profile()['prompt_version'], 'virtual-replenishment@1')
        self.assertEqual(self.start(task)._as_payload()['boundary']['mode'], 'virtual_erp')

    def test_only_archiving_may_change_a_stored_environment(self):
        for values in ({'unit_price_minor': '1'}, {'mode': 'customer_erp'}, {'active': True}, {'active': False, 'name': 'changed'}):
            with self.subTest(values=list(values)):
                with self.assertRaises(ControlError) as caught:
                    self.environment._set(values)
                self.assertEqual(caught.exception.code, 'replenishment_environment_is_immutable')
        self.assertEqual((self.environment.unit_price_minor, self.environment.mode, self.environment.active), ('1000', 'virtual_erp', True))

    def bind(self, parts, price='900'):
        return parts.owner_env['smb.replenishment.environment']._make(parts.store, {
            'name': 'Unit replacement binding', 'warehouse_id': parts.warehouse.id, 'product_id': parts.product.id,
            'supplier_id': parts.supplier.id, 'owner_id': parts.owner.id, 'unit_price_minor': price,
            'studio_worker_id': parts.worker.id})

    def test_an_archived_environment_is_refused_and_frees_its_product_binding(self):
        parts = self.virtual()
        parts.environment.with_env(parts.owner_env)._archive_environment()
        self.assertFalse(parts.environment.active)
        with self.assertRaises(ControlError) as caught:
            self.check(parts)
        self.assertEqual(caught.exception.code, 'environment_archived')
        replacement = self.bind(parts)
        self.assertEqual(replacement.with_env(parts.owner_env)._validate(), replacement)
        with self.assertRaises(UniqueViolation), mute_logger('odoo.sql_db'), self.env.cr.savepoint():
            self.bind(parts, '800')

    def test_archiving_needs_the_owner_manager_and_no_open_use(self):
        with self.assertRaises((ControlError, AccessError)):
            self.environment.with_user(self.worker)._archive_environment()
        self.assertTrue(self.environment.active)
        other = new_test_user(self.native, login='replenishment_second_manager_' + uuid4().hex[:8],
            groups='agentic_smb_replenishment.group_replenishment_manager', company_id=self.virtual_company.id,
            company_ids=[Command.set(self.virtual_company.ids)])
        self.store.sudo().write({'member_ids': [Command.link(other.id)]})
        with self.assertRaises(ControlError) as caught:
            self.environment.with_user(other)._archive_environment()
        self.assertEqual(caught.exception.code, 'replenishment_owner_required')
        self.assertTrue(self.environment.active)
        self.task()
        with self.assertRaises(ControlError) as caught:
            self.environment.with_env(self.owner_env())._archive_environment()
        self.assertEqual(caught.exception.code, 'environment_has_active_goal')
        parts = self.virtual()
        line = {'environment_ref': parts.environment.public_id, 'reorder_point': '3', 'target_qty': '12', 'budget_minor': '20000'}
        parts.owner_env['smb.replenishment.monitor']._create_monitor('Unit bound monitor', [line], 1, 10, parts.worker, str(uuid4()))
        with self.assertRaises(ControlError) as caught:
            parts.environment.with_env(parts.owner_env)._archive_environment()
        self.assertEqual(caught.exception.code, 'environment_bound_to_monitor')
        self.assertTrue(parts.environment.active)

    def test_supplier_options_and_studio_refuse_a_customer_environment(self):
        parts = self.customer()
        supplier = parts.native['res.partner'].create({'name': 'Unit alternative supplier', 'supplier_rank': 1,
            'company_id': False, 'email': False})
        with self.assertRaises(ControlError) as caught:
            parts.owner_env['smb.replenishment.supplier.option']._add_candidate(
                parts.environment, supplier, '1200', 3, str(uuid4()))
        self.assertEqual(caught.exception.code, self.CODE)
        with self.assertRaises(ControlError) as caught:
            parts.owner_env['smb.agent.definition']._studio_environment(parts.environment.public_id, parts.store)
        self.assertEqual(caught.exception.code, self.CODE)
        listed = parts.owner_env['smb.agent.definition'].studio_bootstrap()['environments']
        self.assertEqual(listed, [])


class TestCustomerReceiving(EnvironmentRuleHelpers, ReplenishmentCommon):
    """Customer mode: employees receive the goods in Odoo and the Agent only reads what they did."""

    def test_purchase_units_and_price_are_frozen_until_the_goal_finishes(self):
        parts = self.switch_environment(self.customer(approval_required=True))
        self.set_stock(parts, 0)
        box = self.env['uom.uom'].sudo().create({'name': '가상 24개 상자',
            'relative_uom_id': parts.product.uom_id.id, 'relative_factor': 24})
        seller = self.environment.sudo()._ensure_supplier_terms()
        seller.sudo().write({'uom_id': box.id, 'price': 1000})
        task = self.task(target='30')
        bounds = self.worker_record(task)._facts()['policy']['order_range']
        self.assertEqual((bounds['min'], bounds['max'], bounds['factor']), (2, 2, 24))
        run, receipt = self.step(task, 'order', '2')
        self.assertEqual(receipt['effect']['ordered_stock_qty'], 48)
        purchase = task.purchase_id.sudo()
        self.assertEqual((purchase.order_line.product_qty, purchase.order_line.uom_id, purchase.amount_total), (2, box, 2000))
        with self.assertRaises(AccessError):
            seller.with_user(self.owner).write({'price': 1200})
        seller.sudo().write({'price': 1200})
        self.assertTrue(run._verify_effect())
        self.env['smb.replenishment.approval'].with_env(self.owner_env()).search(
            [('task_id', '=', task.id)], limit=1)._approve()
        movement = purchase.picking_ids.move_ids
        self.staff_receive(parts, purchase, movement.product_uom_qty)
        facts = self.worker_record(task)._facts()
        self.assertEqual((facts['purchase']['ordered_qty'], facts['purchase']['received_qty'], facts['purchase']['outstanding_qty']),
                         (48, 48, 0))
        self.step(task, 'complete')
        self.assertEqual((task.status, task._unit_price()), ('succeeded', '1000'))
        self.assertEqual(self.task(target='60')._unit_price(), '1200')

    def ordered(self, *, count=10, stock=2, target='12', putaway=False, **changes):
        """A customer goal whose purchase an employee confirmed by hand and bound to the goal.

        The approval flow of task 8.4 will make this purchase; until then the binding is made here, with the same document
        the flow will confirm."""
        parts = self.switch_environment(self.customer(**changes))
        self.set_stock(parts, stock)
        if putaway:
            # Odoo chooses the shelf when the receipt is made, so the rule has to exist before the purchase is confirmed.
            parts.shelf = parts.native['stock.location'].create({'name': 'Unit shelf', 'usage': 'internal',
                'location_id': parts.warehouse.lot_stock_id.id})
            parts.native['stock.putaway.rule'].create({'product_id': parts.product.id,
                'location_in_id': parts.warehouse.lot_stock_id.id, 'location_out_id': parts.shelf.id})
        task = self.task(target=target)
        purchase = self.staff_purchase(parts, count)
        purchase.sudo().replenishment_task_id = task
        task._set({'purchase_id': purchase.id, 'status': 'waiting', 'reason': 'delivery_pending'})
        return parts, task, purchase

    def facts(self, task):
        task.invalidate_recordset()
        task.purchase_id.sudo().invalidate_recordset()
        return task._facts()

    def counts(self, task):
        facts = self.facts(task)
        return (facts['inventory']['onhand'], facts['purchase']['received_qty'], facts['purchase']['outstanding_qty'])

    def refused_decision(self, task, action, code, count='0'):
        run = self.start(task)
        decision = self.decision(run, action, count)
        self.trace_decision(run, decision)
        with self.assertRaises(ControlError) as caught:
            run._apply(decision)
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def test_a_receive_decision_is_refused_and_nothing_is_received(self):
        parts, task, purchase = self.ordered()
        error = self.refused_decision(task, 'receive', 'invalid_replenishment_decision', '6')
        self.assertEqual(error.status, 422)
        self.assertEqual((purchase.order_line.qty_received, self.native_onhand()), (0, 2))
        self.assertTrue(all(picking.state not in ('done', 'cancel') for picking in purchase.picking_ids))

    def test_a_virtual_arrival_fact_is_refused(self):
        parts, task, purchase = self.ordered()
        with self.assertRaises(ControlError) as caught:
            self.arrive(task, '6')
        self.assertEqual(caught.exception.code, 'virtual_arrival_not_supported')
        self.assertFalse(task.arrival_ids)

    def test_the_agent_waits_while_the_receipt_is_pending(self):
        parts, task, purchase = self.ordered()
        run, receipt = self.step(task, 'wait')
        self.assertEqual((task.status, task.reason), ('waiting', 'receipt_pending'))
        self.assertEqual(receipt['effect'], {'goal_succeeded': False, 'waiting_for': 'staff_receipt'})
        self.assertEqual((purchase.order_line.qty_received, self.native_onhand()), (0, 2))
        self.assertTrue(all(picking.state not in ('done', 'cancel') for picking in purchase.picking_ids))

    def test_the_goal_is_reached_when_the_employees_receipt_covers_the_target(self):
        # D19: the Agent does not validate receipts, so no warehouse or valuation setting may be needed to read one.
        for label, changes in (('always', {}), ('ask', {'backorder': 'ask'}), ('never', {'backorder': 'never'}),
                               ('real_time', {'valuation': 'real_time'})):
            with self.subTest(setting=label):
                parts, task, purchase = self.ordered(**changes)
                self.staff_receive(parts, purchase, 10)
                self.assertEqual(self.counts(task), (12, 10, 0))
                run, receipt = self.step(task, 'complete')
                self.assertEqual((task.status, task.reason), ('succeeded', 'stock_target_verified'))
                self.assertEqual(receipt['effect'], {'onhand': 12, 'goal_succeeded': True})
                self.assertEqual(task.completion_evidence['purchase']['received_qty'], 10)

    def test_a_putaway_rule_does_not_hide_the_received_stock(self):
        parts, task, purchase = self.ordered(putaway=True)
        self.staff_receive(parts, purchase, 10)
        shelf_stock = parts.native['stock.quant']._get_available_quantity(parts.product, parts.shelf)
        self.assertEqual(shelf_stock, 10, 'The putaway rule was not applied, so this test proves nothing.')
        self.assertEqual(self.counts(task), (12, 10, 0))
        self.step(task, 'complete')
        self.assertEqual(task.status, 'succeeded')

    def test_receipts_in_several_parts_keep_the_remainder_and_the_goal_state(self):
        parts, task, purchase = self.ordered()
        # received now, then received, outstanding and on hand in total
        for count, expected in ((4, (6, 4, 6)), (3, (9, 7, 3)), (3, (12, 10, 0))):
            self.staff_receive(parts, purchase, count)
            self.assertEqual(self.counts(task), expected)
            if expected[2]:
                self.step(task, 'wait')
                self.assertEqual((task.status, task.reason, task.completed_at), ('waiting', 'partial_receipt', False))
                self.assertEqual(len(purchase.picking_ids.filtered(lambda picking: picking.state not in ('done', 'cancel'))), 1)
        self.step(task, 'complete')
        self.assertEqual((task.status, task.reason), ('succeeded', 'stock_target_verified'))
        self.assertEqual(len(purchase.picking_ids.filtered(lambda picking: picking.state == 'done')), 3)

    def test_the_agent_does_not_wait_for_a_remainder_the_employees_dropped(self):
        parts, task, purchase = self.ordered(backorder='ask')
        self.staff_receive(parts, purchase, 4, backorder='cancel')
        self.assertEqual(self.counts(task), (6, 4, 0))
        self.refused_decision(task, 'wait', 'wait_condition_missing')

    def test_a_dropped_remainder_below_the_target_ends_the_goal_for_a_new_plan(self):
        parts, task, purchase = self.ordered(backorder='ask')
        self.staff_receive(parts, purchase, 4, backorder='cancel')
        self.step(task, 'fail')
        self.assertEqual((task.status, task.reason), ('failed', 'replenishment_replan_required'))

    def test_a_dropped_remainder_does_not_stop_a_goal_whose_target_is_met(self):
        parts, task, purchase = self.ordered(backorder='ask', target='6')
        self.staff_receive(parts, purchase, 4, backorder='cancel')
        self.assertEqual(self.counts(task), (6, 4, 0))
        self.step(task, 'complete')
        self.assertEqual((task.status, task.reason), ('succeeded', 'stock_target_verified'))

    def test_the_quantity_still_expected_is_what_the_open_receipt_says_and_no_more_than_was_ordered(self):
        parts, task, purchase = self.ordered()
        receipt = purchase.picking_ids
        move = receipt.move_ids
        # Goods counted on the receipt are not received before an employee validates it.
        move.write({'quantity': 4})
        self.assertEqual(self.counts(task), (2, 0, 10))
        # A receipt that expects more than was ordered does not raise what is outstanding.
        move.product_uom_qty = 15
        self.assertEqual(self.counts(task), (2, 0, 10))
        # Another product on the same receipt does not count for this one.
        other = parts.native['product.product'].create({'name': 'Unit other goods on the receipt', 'type': 'consu', 'is_storable': True,
            'company_id': False, 'uom_id': parts.product.uom_id.id})
        parts.native['stock.move'].create({'picking_id': receipt.id, 'product_id': other.id, 'uom_id': other.uom_id.id, 'product_uom_qty': 3,
            'company_id': parts.company.id, 'picking_type_id': receipt.picking_type_id.id, 'location_id': receipt.location_id.id,
            'location_dest_id': receipt.location_dest_id.id})
        move.product_uom_qty = 6
        self.assertEqual(self.counts(task), (2, 0, 6))

    def test_a_receipt_the_employees_cancelled_leaves_nothing_outstanding_in_customer_mode_only(self):
        parts, task, purchase = self.ordered()
        purchase.picking_ids.action_cancel()
        self.assertEqual(self.counts(task), (2, 0, 0))
        parts = self.switch_environment(self.virtual())
        self.set_stock(parts, 2)
        task = self.task()
        _run, _receipt, purchase = self.order(task)
        purchase.picking_ids.action_cancel()
        self.assertEqual(self.counts(task), (2, 0, 10))

    def test_negative_stock_is_read_as_zero_with_a_warning(self):
        parts = self.switch_environment(self.customer())
        self.set_stock(parts, 0)
        task = self.task()
        steady = task._as_payload()
        self.assertEqual(steady['inventory'], {'onhand': 0, 'free': 0, 'incoming': 0, 'target': 12, 'shortage': 12, 'new_order_qty': 12})
        self.make_negative_stock(parts, 5)
        task.invalidate_recordset()
        payload = task._as_payload()
        self.assertEqual(payload['inventory'], {'onhand': 0, 'free': 0, 'incoming': 0, 'target': 12, 'shortage': 12, 'new_order_qty': 12,
                                                'warnings': ['negative_onhand', 'negative_free']})
        self.assertNotEqual(payload['facts_hash'], steady['facts_hash'])
        run = self.start(task)
        self.assertEqual(run.facts['inventory']['warnings'], ['negative_onhand', 'negative_free'])
        self.assertEqual(run._as_payload()['facts']['inventory']['warnings'], ['negative_onhand', 'negative_free'])

    def test_a_goal_can_be_created_while_the_stock_is_negative(self):
        parts = self.switch_environment(self.customer())
        self.set_stock(parts, 0)
        self.make_negative_stock(parts, 5)
        task = self.task()
        self.assertEqual(task.initial_onhand, '0')

    def test_stock_that_is_not_a_whole_number_is_refused_in_both_modes(self):
        for label, parts in (('customer', self.customer()), ('virtual', self.virtual())):
            with self.subTest(mode=label):
                self.switch_environment(parts)
                self.set_stock(parts, 0)
                parts.native['stock.quant'].sudo()._update_available_quantity(parts.product, parts.warehouse.lot_stock_id, 0.5)
                with self.assertRaises(ControlError) as caught:
                    self.task()
                self.assertEqual(caught.exception.code, 'integer_stock_required')

    def test_negative_stock_stays_refused_in_virtual_mode(self):
        parts = self.switch_environment(self.virtual())
        self.set_stock(parts, 0)
        self.make_negative_stock(parts, 5)
        with self.assertRaises(ControlError) as caught:
            self.task()
        self.assertEqual(caught.exception.code, 'integer_stock_required')

    def test_a_goal_leaves_more_time_than_the_approval_window_in_customer_mode_only(self):
        self.switch_environment(self.customer())
        for hours in (1, 23, 24):
            with self.subTest(hours=hours):
                with self.assertRaises(ControlError) as caught:
                    self.task(due_at=now(self.env) + timedelta(hours=hours))
                self.assertEqual((caught.exception.code, caught.exception.status), ('customer_deadline_too_short', 422))
        self.assertEqual(self.task(due_at=now(self.env) + timedelta(hours=25)).environment_id, self.environment)
        self.switch_environment(self.virtual())
        self.assertEqual(self.task(due_at=now(self.env) + timedelta(hours=1)).environment_id, self.environment)

    def test_a_goal_that_ends_exactly_when_the_approval_window_ends_is_refused(self):
        self.switch_environment(self.customer())
        fixed = now(self.env)
        with patch('odoo.addons.agentic_smb_replenishment.models.replenishment.now', return_value=fixed):
            with self.assertRaises(ControlError) as caught:
                self.task(due_at=fixed + timedelta(hours=24))
            self.assertEqual(caught.exception.code, 'customer_deadline_too_short')
            later = fixed + timedelta(hours=24, seconds=1)
            self.assertEqual(self.task(due_at=later).due_at, later)

    def test_the_goal_form_proposes_the_deadline_of_the_chosen_environment(self):
        for parts, hours in ((self.customer(deadline_hours=200), 200), (self.virtual(), 2)):
            with self.subTest(hours=hours):
                started = now(self.env)
                form = parts.owner_env['smb.replenishment.intake'].new({'environment_id': parts.environment.id})
                form._onchange_environment_id()
                self.assertAlmostEqual(form.due_at, started + timedelta(hours=hours), delta=timedelta(minutes=1))


class TestReadStock(BaseCommon):
    """How the pieces on hand, free and incoming are read in each mode; the product here is only the three numbers."""

    def read(self, mode, onhand, free, incoming=0):
        product = SimpleNamespace(qty_available=onhand, free_qty=free, incoming_qty=incoming, invalidate_recordset=lambda names: None)
        return read_stock(product, mode)

    def refused(self, mode, *numbers):
        with self.assertRaises(ControlError) as caught:
            self.read(mode, *numbers)
        self.assertEqual(caught.exception.code, 'integer_stock_required')

    def test_whole_stock_reads_the_same_in_both_modes(self):
        for mode in (VIRTUAL, CUSTOMER):
            self.assertEqual(self.read(mode, 5.0, 3.0, 2.0), {'onhand': 5, 'free': 3, 'incoming': 2})
            self.assertEqual(self.read(mode, 0.0000004, 0, 0), {'onhand': 0, 'free': 0, 'incoming': 0})

    def test_stock_below_zero_is_refused_in_virtual_mode_and_read_as_zero_with_a_warning_in_customer_mode(self):
        for numbers in ((-1, 0), (2, -1), (-5, -5)):
            with self.subTest(numbers=numbers):
                self.refused(VIRTUAL, *numbers)
        self.assertEqual(self.read(CUSTOMER, -5, -5), {'onhand': 0, 'free': 0, 'incoming': 0, 'warnings': ['negative_onhand', 'negative_free']})
        self.assertEqual(self.read(CUSTOMER, 2, -1), {'onhand': 2, 'free': 0, 'incoming': 0, 'warnings': ['negative_free']})
        self.assertEqual(self.read(CUSTOMER, -1, 0), {'onhand': 0, 'free': 0, 'incoming': 0, 'warnings': ['negative_onhand']})

    def test_stock_that_is_not_a_whole_number_is_refused_in_both_modes_below_zero_too(self):
        for mode in (VIRTUAL, CUSTOMER):
            for numbers in ((0.5, 0), (0, 0.5), (0, 0, 0.5), (-0.5, 0), (0, -0.5), (-2.5, -2.5)):
                with self.subTest(mode=mode, numbers=numbers):
                    self.refused(mode, *numbers)

    def test_incoming_stock_below_zero_is_refused_in_both_modes(self):
        for mode in (VIRTUAL, CUSTOMER):
            self.refused(mode, 0, 0, -1)


class TestCustomerRegistration(EnvironmentRuleHelpers, ReplenishmentCommon):
    """The services an operator reaches through the control plane: one environment and one monitor for a customer store."""

    SUPPLIER = 'Unit registered supplier'

    def parts(self, **changes):
        changes.setdefault('bind', False)
        changes.setdefault('product_code', 'UNIT-' + uuid4().hex[:8].upper())
        return self.customer(**changes)

    def register(self, parts, **changes):
        values = dict(warehouse_code=parts.warehouse.code, product_code=parts.product.default_code, supplier_name=self.SUPPLIER,
                      supplier_email=None, unit_price_minor='1500', name='Unit customer environment')
        values.update(changes)
        return parts.owner_env['smb.replenishment.environment']._register_customer(parts.store, **values)

    def register_monitor(self, parts, environment, **changes):
        values = dict(name='Unit customer monitor', reorder_point='3', target_qty='12', budget_minor='20000', interval_seconds=60,
                      max_tasks=100, worker=parts.worker)
        values.update(changes)
        return parts.owner_env['smb.replenishment.monitor']._register_customer_monitor(environment, **values)

    def count(self, parts, model, domain=()):
        return parts.native[model].sudo().with_context(active_test=False).search_count(list(domain))

    def refused(self, call, code):
        with self.assertRaises(ControlError) as caught:
            call()
        self.assertEqual(caught.exception.code, code)

    def test_registration_makes_the_supplier_the_environment_and_an_enabled_monitor(self):
        parts = self.parts()
        environment, created = self.register(parts, supplier_email='sales@supplier.example.invalid')
        self.assertTrue(created)
        self.assertEqual((environment.mode, environment.approval_required, environment.owner_id, environment.unit_price_minor),
                         ('customer_erp', True, parts.owner, '1500'))
        self.assertEqual((environment.warehouse_id, environment.product_id, environment.store_id), (parts.warehouse, parts.product, parts.store))
        supplier = environment.supplier_id.sudo()
        self.assertEqual((supplier.name, supplier.email, supplier.supplier_rank > 0, supplier.company_id),
                         (self.SUPPLIER, 'sales@supplier.example.invalid', True, parts.company))
        self.assertEqual(environment.with_env(parts.owner_env)._validate(), environment)
        monitor, monitor_created = self.register_monitor(parts, environment)
        self.assertTrue(monitor_created)
        self.assertEqual((monitor.enabled, monitor.worker_id, monitor.owner_id, monitor.interval_seconds, monitor.max_tasks),
                         (True, parts.worker, parts.owner, 60, 100))
        line = monitor.line_ids
        self.assertEqual((line.environment_id, line.reorder_point, line.target_qty, line.budget_minor), (environment, '3', '12', '20000'))

    def test_the_deadline_hours_are_a_week_by_default_and_are_checked_before_anything_is_made(self):
        parts = self.parts()
        for hours in (24, 0, -1, 2161, True, '168', 168.0, None):
            with self.subTest(hours=hours):
                self.refused(lambda: self.register(parts, deadline_hours=hours), 'invalid_deadline_hours')
        self.assertEqual((self.count(parts, 'smb.replenishment.environment', [('store_id', '=', parts.store.id)]),
                          self.count(parts, 'res.partner', [('name', '=', self.SUPPLIER)])), (0, 0))
        environment, created = self.register(parts)
        self.assertEqual((created, environment.deadline_hours), (True, 168))
        self.assertEqual(self.register(parts), (environment, False))
        self.refused(lambda: self.register(parts, deadline_hours=200), 'environment_exists_with_other_terms')
        self.assertEqual(environment.deadline_hours, 168)
        other = self.parts()
        chosen, created = self.register(other, deadline_hours=2160)
        self.assertEqual((created, chosen.deadline_hours), (True, 2160))

    def test_registering_again_changes_nothing_and_switches_the_monitor_back_on(self):
        parts = self.parts()
        environment, _created = self.register(parts)
        monitor, _created = self.register_monitor(parts, environment)
        same_environment, created = self.register(parts)
        self.assertEqual((same_environment, created), (environment, False))
        monitor._disable()
        same_monitor, created = self.register_monitor(parts, environment)
        self.assertEqual((same_monitor, created, same_monitor.enabled), (monitor, False, True))
        self.assertEqual((self.count(parts, 'smb.replenishment.environment', [('product_id', '=', parts.product.id)]),
                          self.count(parts, 'smb.replenishment.monitor', [('store_id', '=', parts.store.id)]),
                          self.count(parts, 'res.partner', [('name', '=', self.SUPPLIER)])), (1, 1, 1))

    def test_other_terms_are_refused_and_change_nothing(self):
        parts = self.parts()
        environment, _created = self.register(parts)
        monitor, _created = self.register_monitor(parts, environment)
        self.refused(lambda: self.register(parts, unit_price_minor='1600'), 'environment_exists_with_other_terms')
        self.refused(lambda: self.register(parts, supplier_name='Unit another supplier'), 'environment_exists_with_other_terms')
        for changes in ({'reorder_point': '4'}, {'target_qty': '13'}, {'budget_minor': '30000'}, {'interval_seconds': 30},
                        {'max_tasks': 50}):
            with self.subTest(changes=list(changes)):
                self.refused(lambda: self.register_monitor(parts, environment, **changes), 'monitor_exists_with_other_policy')
        self.assertEqual((environment.unit_price_minor, monitor.max_tasks, monitor.line_ids.reorder_point), ('1500', 100, '3'))
        self.assertEqual(self.count(parts, 'res.partner', [('name', '=', 'Unit another supplier')]), 0)

    def test_a_refused_registration_leaves_no_supplier_and_no_environment(self):
        parts = self.parts(tracking='lot')
        self.refused(lambda: self.register(parts), 'customer_environment_scope_required')
        self.assertEqual(self.count(parts, 'res.partner', [('name', '=', self.SUPPLIER)]), 0)
        self.assertEqual(self.count(parts, 'smb.replenishment.environment', [('product_id', '=', parts.product.id)]), 0)
        parts = self.parts()
        self.refused(lambda: self.register(parts, warehouse_code='NOPE'), 'warehouse_not_found')
        self.refused(lambda: self.register(parts, product_code='NO-SUCH-CODE'), 'product_not_found')
        self.assertEqual(self.count(parts, 'res.partner', [('name', '=', self.SUPPLIER)]), 0)

    def test_an_ambiguous_product_or_supplier_is_refused(self):
        parts = self.parts()
        parts.native['product.product'].create({'name': 'Unit twin product', 'type': 'consu', 'is_storable': True,
                                                'default_code': parts.product.default_code, 'company_id': False})
        self.refused(lambda: self.register(parts), 'product_ambiguous')
        parts = self.parts()
        for _index in range(2):
            parts.native['res.partner'].create({'name': self.SUPPLIER, 'supplier_rank': 1, 'company_id': False})
        self.refused(lambda: self.register(parts), 'supplier_ambiguous')

    def test_an_existing_supplier_is_found_by_its_exact_name_and_left_as_it_is(self):
        parts = self.parts()
        existing = parts.native['res.partner'].create({'name': self.SUPPLIER, 'supplier_rank': 1, 'company_id': False,
                                                       'email': 'old@supplier.example.invalid'})
        environment, _created = self.register(parts, supplier_email='new@supplier.example.invalid')
        self.assertEqual((environment.supplier_id, existing.email), (existing, 'old@supplier.example.invalid'))
        self.assertEqual(self.count(parts, 'res.partner', [('name', '=', self.SUPPLIER)]), 1)

    def test_only_a_replenishment_manager_who_belongs_to_the_store_registers(self):
        parts = self.parts()
        worker_env = parts.native['smb.replenishment.environment'].with_user(parts.worker).env
        self.refused(lambda: worker_env['smb.replenishment.environment']._register_customer(parts.store, warehouse_code=parts.warehouse.code,
            product_code=parts.product.default_code, supplier_name=self.SUPPLIER, supplier_email=None, unit_price_minor='1500',
            name='Unit customer environment'), 'role_forbidden')
        stranger = new_test_user(parts.native, login='replenishment_stranger_' + uuid4().hex[:8],
            groups='agentic_smb_replenishment.group_replenishment_manager', company_id=parts.company.id,
            company_ids=[Command.set(parts.company.ids)])
        stranger_env = parts.native['smb.replenishment.environment'].with_user(stranger).env
        with self.assertRaises((ControlError, AccessError)):
            stranger_env['smb.replenishment.environment']._register_customer(parts.store, warehouse_code=parts.warehouse.code,
                product_code=parts.product.default_code, supplier_name=self.SUPPLIER, supplier_email=None, unit_price_minor='1500',
                name='Unit customer environment')
        self.assertEqual(self.count(parts, 'smb.replenishment.environment', [('product_id', '=', parts.product.id)]), 0)

    def other_manager(self, parts, store):
        manager = new_test_user(parts.native, login='replenishment_other_manager_' + uuid4().hex[:8],
            groups='agentic_smb_replenishment.group_replenishment_manager', company_id=parts.company.id,
            company_ids=[Command.set(parts.company.ids)])
        store.sudo().member_ids = [Command.link(manager.id)]
        return parts.native['smb.replenishment.environment'].with_user(manager).env

    def test_another_manager_gets_a_clean_refusal_for_a_binding_that_is_there_in_the_same_store_or_in_another_store(self):
        parts = self.parts()
        self.register(parts)
        values = dict(warehouse_code=parts.warehouse.code, product_code=parts.product.default_code, supplier_name=self.SUPPLIER,
                      supplier_email=None, unit_price_minor='1500', name='Unit customer environment')
        same_store = self.other_manager(parts, parts.store)
        self.refused(lambda: same_store['smb.replenishment.environment']._register_customer(parts.store, **values),
                     'environment_exists_with_other_terms')
        # The manager of another store of the company cannot see the binding, and the unique index would still refuse the second one.
        second_store = parts.native['smb.store'].sudo().create({'name': 'Unit second store', 'company_id': parts.company.id})
        elsewhere = self.other_manager(parts, second_store)
        self.refused(lambda: elsewhere['smb.replenishment.environment']._register_customer(second_store, **values),
                     'environment_exists_with_other_terms')
        self.assertEqual(self.count(parts, 'smb.replenishment.environment', [('product_id', '=', parts.product.id)]), 1)

    def values(self, parts, **changes):
        values = dict(warehouse_code=parts.warehouse.code, product_code=parts.product.default_code, supplier_name=self.SUPPLIER,
                      supplier_email=None, unit_price_minor='1500', name='Unit customer environment')
        values.update(changes)
        return values

    def line(self, environment):
        return {'environment_ref': environment.public_id, 'reorder_point': '3', 'target_qty': '12', 'budget_minor': '20000'}

    def test_a_store_that_cannot_be_used_refuses_before_anything_is_made(self):
        parts = self.parts()
        goods = self.values(parts)
        groups = 'agentic_smb_replenishment.group_replenishment_manager'
        stranger = new_test_user(parts.native, login='replenishment_stranger_' + uuid4().hex[:8], groups=groups, company_id=parts.company.id,
                                 company_ids=[Command.set(parts.company.ids)])
        stranger_env = parts.native['smb.replenishment.environment'].with_user(stranger).env
        self.refused(lambda: stranger_env['smb.replenishment.environment']._register_customer(parts.store, **goods), 'store_unavailable')
        elsewhere = self.make_company('Unit other company')
        parts.owner.sudo().company_ids = [Command.link(elsewhere.id)]
        acting_elsewhere = parts.owner_env['smb.replenishment.environment'].with_context(allowed_company_ids=[elsewhere.id])  # not acting in the company of the store
        self.refused(lambda: acting_elsewhere._register_customer(parts.store, **goods), 'store_unavailable')
        self.assertEqual(self.count(parts, 'smb.replenishment.environment', [('product_id', '=', parts.product.id)]), 0)
        self.assertEqual(self.count(parts, 'res.partner', [('name', '=', self.SUPPLIER)]), 0)

    def test_an_archived_store_refuses_a_registration(self):
        parts = self.parts()
        parts.store.sudo().active = False
        self.refused(lambda: self.register(parts), 'store_unavailable')
        self.assertEqual(self.count(parts, 'res.partner', [('name', '=', self.SUPPLIER)]), 0)

    def test_texts_the_email_and_the_price_are_checked_before_anything_is_made(self):
        parts = self.parts()
        for changes in ({'warehouse_code': ''}, {'product_code': ' '}, {'supplier_name': 'x' * 121}, {'name': ''}, {'warehouse_code': None},
                        {'supplier_email': 'no-at-sign'}, {'supplier_email': 'two words@example.com'}, {'supplier_email': 7}):
            with self.subTest(changes=changes):
                self.refused(lambda: self.register(parts, **changes), 'invalid_registration')
        for price in (1500, '0', '01500', '-5'):  # money is a canonical text, never a number
            with self.subTest(price=price):
                self.refused(lambda: self.register(parts, unit_price_minor=price), 'invalid_amount')
        self.assertEqual(self.count(parts, 'res.partner', [('name', '=', self.SUPPLIER)]), 0)
        self.assertEqual(self.count(parts, 'smb.replenishment.environment', [('product_id', '=', parts.product.id)]), 0)

    def test_only_what_belongs_to_the_company_or_is_shared_is_used(self):
        parts = self.parts()
        foreign = self.virtual(product_code='FOREIGN-' + uuid4().hex[:8].upper())
        self.assertNotEqual(foreign.warehouse.code, parts.warehouse.code)
        self.refused(lambda: self.register(parts, warehouse_code=foreign.warehouse.code), 'warehouse_not_found')
        self.refused(lambda: self.register(parts, product_code=foreign.product.default_code), 'product_not_found')
        customer = parts.native['res.partner'].create({'name': self.SUPPLIER, 'supplier_rank': 0, 'company_id': False})  # a customer, not a supplier
        stranger = parts.native['res.partner'].create({'name': self.SUPPLIER, 'supplier_rank': 1, 'company_id': foreign.company.id})
        environment, _created = self.register(parts)
        self.assertNotIn(environment.supplier_id, customer | stranger)
        self.assertEqual((environment.supplier_id.supplier_rank > 0, environment.supplier_id.company_id), (True, parts.company))
        self.assertEqual(self.count(parts, 'res.partner', [('name', '=', self.SUPPLIER)]), 3)

    def test_a_binding_of_another_store_or_of_the_virtual_mode_is_a_binding_with_other_terms(self):
        parts = self.parts()
        self.register(parts)
        second_store = parts.native['smb.store'].sudo().create({'name': 'Unit second store', 'company_id': parts.company.id,
                                                                 'member_ids': [Command.link(parts.owner.id)]})
        self.refused(lambda: parts.owner_env['smb.replenishment.environment']._register_customer(second_store, **self.values(parts)),
                     'environment_exists_with_other_terms')
        virtual = self.virtual(product_code='VIRTUAL-' + uuid4().hex[:8].upper())
        virtual.supplier.sudo().name = 'Unit virtual supplier ' + uuid4().hex[:8]  # the supplier of the customer fixture has the name of the first one
        self.refused(lambda: virtual.owner_env['smb.replenishment.environment']._register_customer(
            virtual.store, **self.values(virtual, supplier_name=virtual.supplier.name, unit_price_minor='1000')), 'environment_exists_with_other_terms')

    def test_the_counts_leave_out_the_monitors_of_another_store_and_of_a_virtual_environment(self):
        parts = self.parts()
        environment, _created = self.register(parts)
        self.register_monitor(parts, environment)
        counts = parts.owner_env['smb.replenishment.environment']._registration_counts
        empty = parts.native['smb.store'].sudo().create({'name': 'Unit empty store', 'company_id': parts.company.id})
        self.assertEqual(counts(empty), {'environments': 0, 'monitors': 0})
        virtual = self.virtual()
        watch = virtual.owner_env['smb.replenishment.monitor']._create_monitor('Unit virtual monitor', [self.line(virtual.environment)], 60, 100,
                                                                                virtual.worker, 'virtual:' + uuid4().hex)
        watch._enable()
        self.assertEqual(counts(virtual.store), {'environments': 0, 'monitors': 0})

    def test_a_monitor_of_a_virtual_environment_is_not_a_customer_registration(self):
        virtual = self.virtual()
        self.refused(lambda: virtual.owner_env['smb.replenishment.monitor']._register_customer_monitor(
            virtual.environment, name='Unit monitor', reorder_point='3', target_qty='12', budget_minor='20000', interval_seconds=60,
            max_tasks=100, worker=virtual.worker), 'customer_environment_scope_required')
        self.assertEqual(self.count(virtual, 'smb.replenishment.monitor', [('store_id', '=', virtual.store.id)]), 0)

    def test_only_the_owner_of_the_environment_registers_its_monitor(self):
        parts = self.parts()
        environment, _created = self.register(parts)
        self.register_monitor(parts, environment)
        other = self.other_manager(parts, parts.store)
        self.refused(lambda: other['smb.replenishment.monitor']._register_customer_monitor(
            environment, name='Unit monitor', reorder_point='3', target_qty='12', budget_minor='20000', interval_seconds=60, max_tasks=100,
            worker=parts.worker), 'monitor_owner_required')

    def test_a_monitor_with_another_worker_another_budget_or_more_lines_is_not_the_one_asked_for(self):
        parts = self.parts()
        environment, _created = self.register(parts)
        self.register_monitor(parts, environment)
        spare = new_test_user(parts.native, login='replenishment_spare_' + uuid4().hex[:8], groups='agentic_smb_replenishment.group_replenishment_worker',
                              company_id=parts.company.id, company_ids=[Command.set(parts.company.ids)])
        parts.store.sudo().member_ids = [Command.link(spare.id)]
        self.refused(lambda: self.register_monitor(parts, environment, worker=spare), 'monitor_exists_with_other_policy')
        shared = self.parts()
        shared_environment, _created = self.register(shared)
        watch = shared.owner_env['smb.replenishment.monitor']._create_monitor(
            'Unit shared budget', [self.line(shared_environment)], 60, 100, shared.worker, 'shared:' + uuid4().hex, shared_budget_minor='50000')
        watch._enable()
        self.refused(lambda: self.register_monitor(shared, shared_environment), 'monitor_exists_with_other_policy')
        pair = self.parts()
        first, _created = self.register(pair)
        code = 'PAIR-' + uuid4().hex[:8].upper()
        pair.product.sudo().copy({'default_code': code})
        second, _created = self.register(pair, product_code=code)
        both = pair.owner_env['smb.replenishment.monitor']._create_monitor(
            'Unit pair', [self.line(first), self.line(second)], 60, 100, pair.worker, 'pair:' + uuid4().hex)
        both._enable()
        self.refused(lambda: self.register_monitor(pair, first), 'monitor_exists_with_other_policy')

    def test_the_monitor_worker_must_belong_to_the_store(self):
        parts = self.parts()
        environment, _created = self.register(parts)
        outsider = new_test_user(parts.native, login='replenishment_unjoined_' + uuid4().hex[:8],
            groups='agentic_smb_replenishment.group_replenishment_worker', company_id=parts.company.id,
            company_ids=[Command.set(parts.company.ids)])
        self.refused(lambda: self.register_monitor(parts, environment, worker=outsider), 'monitor_worker_required')
        self.assertEqual(self.count(parts, 'smb.replenishment.monitor', [('store_id', '=', parts.store.id)]), 0)

    def test_the_counts_of_a_store_follow_its_environment_and_monitor(self):
        parts = self.parts()
        counts = lambda: parts.owner_env['smb.replenishment.environment']._registration_counts(parts.store)  # noqa: E731
        self.assertEqual(counts(), {'environments': 0, 'monitors': 0})
        environment, _created = self.register(parts)
        self.assertEqual(counts(), {'environments': 1, 'monitors': 0})
        monitor, _created = self.register_monitor(parts, environment)
        self.assertEqual(counts(), {'environments': 1, 'monitors': 1})
        monitor._disable()
        self.assertEqual(counts(), {'environments': 1, 'monitors': 0})
        virtual = self.virtual()
        self.assertEqual(virtual.owner_env['smb.replenishment.environment']._registration_counts(virtual.store),
                         {'environments': 0, 'monitors': 0})  # a virtual environment is not a customer registration
