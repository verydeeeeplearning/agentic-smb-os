"""Multi-product detection over native stock; all model messages are explicit unit stubs."""

from datetime import datetime, timedelta
from uuid import uuid4

from odoo import Command
from odoo.exceptions import AccessError, ConcurrencyError
from odoo.tests import tagged
from odoo.addons.agentic_smb.tests.http_case import SmbHttpCase

from odoo.addons.agentic_smb.models.control_record import ControlError, digest, now

from .common import ReplenishmentCommon, ReplenishmentFixture


class MonitorFixture:
    def policy(self, environment=None, *, reorder='3', target='12', budget='20000'):
        return {'environment_ref': (environment or self.environment).public_id,
                'reorder_point': reorder, 'target_qty': target, 'budget_minor': budget}

    def monitor(self, lines=None, *, interval=1, limit=10, key=None, name='Unit multi-product monitor'):
        return self.owner_env()['smb.replenishment.monitor']._create_monitor(
            name, lines or [self.policy()], interval, limit, self.worker, key or str(uuid4()))

    def scan(self, monitor, *, due=True):
        if due:
            monitor._set({'next_scan_at': now(self.env) - timedelta(seconds=1)})
        return self.worker_record(monitor)._scan()

    def extra_environment(self, name, quantity):
        product = self.native['product.product'].create({
            'name': name, 'type': 'consu', 'is_storable': True, 'tracking': False,
            'company_id': self.virtual_company.id, 'categ_id': self.product.categ_id.id,
            'uom_id': self.product.uom_id.id, 'standard_price': 1000,
            'taxes_id': [Command.clear()], 'supplier_taxes_id': [Command.clear()],
        })
        if quantity:
            quant = self.native['stock.quant'].with_context(inventory_mode=True).create({
                'product_id': product.id, 'location_id': self.warehouse.lot_stock_id.id,
                'inventory_quantity': quantity})
            self.assertNotIsInstance(quant.action_apply_inventory(), dict)
        return self.owner_env()['smb.replenishment.environment']._make(self.store, {
            'name': name, 'warehouse_id': self.warehouse.id, 'product_id': product.id,
            'supplier_id': self.supplier.id, 'owner_id': self.owner.id, 'unit_price_minor': '1000'})

    def external_incoming(self, environment, count):
        product = environment.product_id.sudo()
        picking = self.native['stock.picking'].create({
            'picking_type_id': self.warehouse.in_type_id.id, 'company_id': self.virtual_company.id,
            'partner_id': self.supplier.id, 'location_id': self.supplier.property_stock_supplier.id,
            'location_dest_id': self.warehouse.lot_stock_id.id,
            'move_ids': [Command.create({'product_id': product.id, 'uom_id': product.uom_id.id,
                'product_uom_qty': count, 'company_id': self.virtual_company.id,
                'location_id': self.supplier.property_stock_supplier.id,
                'location_dest_id': self.warehouse.lot_stock_id.id})]})
        picking.action_confirm()
        return picking

    def line_task(self, monitor, environment=None):
        line = monitor.line_ids.filtered(lambda item: item.environment_id == (environment or self.environment))
        return line.current_task_id


class TestInventoryMonitor(MonitorFixture, ReplenishmentCommon):
    def test_registration_is_disabled_immutable_and_semantically_idempotent(self):
        key = str(uuid4())
        monitor = self.monitor(key=key)
        self.assertFalse(monitor.enabled)
        self.assertEqual(self.monitor(key=key), monitor)
        self.assertEqual(len(monitor.line_ids), 1)
        with self.assertRaises(AccessError):
            monitor.write({'max_tasks': 99})
        with self.assertRaises(AccessError):
            monitor.line_ids.write({'target_qty': '999'})
        with self.assertRaises(ControlError) as caught:
            self.monitor(key=key, name='Changed immutable registration')
        self.assertEqual(caught.exception.code, 'idempotency_conflict')
        with self.assertRaises((ControlError, ConcurrencyError)):
            self.monitor(key=str(uuid4()))

    def test_invalid_policy_bounds_and_duplicate_products_leave_no_binding(self):
        bad_values = [dict(interval=0), dict(interval=True), dict(limit=0), dict(limit=True),
                      dict(lines=[self.policy(reorder='13')]), dict(lines=[self.policy(target='0')]),
                      dict(lines=[self.policy(budget='-1')]), dict(lines=[self.policy(), self.policy()])]
        for values in bad_values:
            with self.assertRaises(ControlError):
                self.monitor(**values)
        self.assertFalse(self.owner_env()['smb.replenishment.monitor'].search([('store_id', '=', self.store.id)]))

    def test_scan_distinguishes_shortage_healthy_and_external_incoming_products(self):
        healthy = self.extra_environment('Unit healthy product', 8)
        incoming = self.extra_environment('Unit externally covered product', 0)
        self.external_incoming(incoming, 12)
        monitor = self.monitor([self.policy(), self.policy(healthy), self.policy(incoming)])
        monitor._enable()
        payload = self.scan(monitor)
        products = {item['environment_ref']: item for item in payload['products']}
        self.assertEqual(len(products), 3)
        shortage = products[self.environment.public_id]
        self.assertEqual(shortage['inventory'], {'onhand': 2, 'free': 2, 'incoming': 0})
        self.assertTrue(shortage['task_ref'])
        self.assertEqual(products[healthy.public_id]['state'], 'healthy')
        self.assertFalse(products[healthy.public_id]['task_ref'])
        self.assertEqual(products[incoming.public_id]['state'], 'external_incoming')
        self.assertFalse(products[incoming.public_id]['task_ref'])
        self.assertEqual(payload['created_tasks'], 1)
        self.assertEqual(payload['task_refs'], [shortage['task_ref']])
        task = self.line_task(monitor)
        self.assertEqual((task.target_qty, task.budget_minor, task.owner_id), ('12', '20000', self.owner))
        self.assertFalse(task.purchase_id)

    def test_two_short_products_create_separate_goals_and_exact_native_orders(self):
        second = self.extra_environment('Unit second shortage', 1)
        monitor = self.monitor([self.policy(), self.policy(second, target='6')])
        monitor._enable()
        self.scan(monitor)
        first_task, second_task = self.line_task(monitor), self.line_task(monitor, second)
        self.assertNotEqual(first_task, second_task)
        self.step(first_task, 'order', '10')
        self.step(second_task, 'order', '5')
        orders = (first_task | second_task).purchase_id.sudo()
        self.assertEqual(len(orders), 2)
        self.assertEqual({line.product_id.id: line.product_qty for line in orders.order_line},
                         {self.product.id: 10, second.product_id.id: 5})
        self.assertEqual(sum(orders.mapped('amount_total')), 15000)
        self.assertEqual(self.native_onhand(), 2)

    def test_due_gate_and_repeated_scan_do_not_create_more_tasks_or_events(self):
        monitor = self.monitor(interval=300)
        monitor._enable()
        first = self.scan(monitor)
        task_ref, epoch = first['task_refs'][0], monitor.epoch
        event_count = self.native['smb.control.event'].search_count([
            ('store_id', '=', self.store.id), ('kind', '=', 'replenishment.monitor_scan')])
        self.assertEqual(event_count, 1)
        not_due = self.scan(monitor, due=False)
        self.assertEqual(not_due['task_refs'], [task_ref])
        self.assertEqual(monitor.epoch, epoch)
        second = self.scan(monitor)
        self.assertEqual(second['task_refs'], [task_ref])
        self.assertEqual(second['created_tasks'], 1)
        self.assertEqual(self.native['smb.replenishment.task'].search_count([('store_id', '=', self.store.id)]), 1)
        # Repeated unchanged business observations overwrite the heartbeat, not the event history.
        stable_events = self.native['smb.control.event'].search_count([
            ('store_id', '=', self.store.id), ('kind', '=', 'replenishment.monitor_scan')])
        self.assertLessEqual(stable_events, event_count + 1)

    def test_existing_partial_order_remains_one_task_and_one_purchase(self):
        monitor = self.monitor()
        monitor._enable()
        self.scan(monitor)
        task = self.line_task(monitor)
        self.order(task)
        arrival = self.arrive(task, '6')
        self.step(task, 'receive', '6', arrival)
        payload = self.scan(monitor)
        self.assertEqual(self.line_task(monitor), task)
        self.assertEqual(payload['created_tasks'], 1)
        self.assertEqual(payload['products'][0]['inventory'], {'onhand': 8, 'free': 8, 'incoming': 4})
        self.assertEqual(payload['products'][0]['state'], 'waiting')
        self.assertEqual(self.native['purchase.order'].search_count([('replenishment_task_id', '=', task.id)]), 1)

    def test_success_then_equal_original_shortage_creates_a_new_generation(self):
        monitor = self.monitor()
        monitor._enable()
        self.scan(monitor)
        first_task = self.line_task(monitor)
        self.order(first_task)
        arrival = self.arrive(first_task, '10')
        self.step(first_task, 'receive', '10', arrival)
        self.assertEqual(first_task.status, 'succeeded')
        healthy = self.scan(monitor)
        self.assertFalse(healthy['task_refs'])
        self.set_native_quantity(2)
        new = self.scan(monitor)
        second_task = self.line_task(monitor)
        self.assertNotEqual(second_task, first_task)
        self.assertEqual(new['created_tasks'], 2)
        self.assertEqual(new['products'][0]['generation'], 2)
        self.assertEqual(second_task.initial_onhand, '2')
        self.assertFalse(second_task.purchase_id)

    def test_exhausted_native_purchase_with_new_consumption_wakes_explicit_failure(self):
        monitor = self.monitor()
        monitor._enable()
        self.scan(monitor)
        task = self.line_task(monitor)
        self.order(task)
        partial = self.arrive(task, '6')
        self.step(task, 'receive', '6', partial)
        self.set_native_quantity(1)
        final = self.arrive(task, '4')
        self.step(task, 'receive', '4', final)
        self.assertEqual(self.native_onhand(), 5)
        self.assertEqual(task.status, 'waiting')
        self.assertEqual(task._facts()['purchase']['outstanding_qty'], 0)
        self.assertTrue(task._as_payload()['ready_for_decision'])
        self.step(task, 'fail')
        self.assertEqual(task.reason, 'replenishment_replan_required')
        self.assertEqual(task.status, 'failed')
        self.assertEqual(self.native['purchase.order'].search_count([('replenishment_task_id', '=', task.id)]), 1)
        self.assertEqual(self.scan(monitor)['created_tasks'], 1)

    def test_failed_and_cancelled_goals_do_not_hot_retry_unchanged_shortage(self):
        second = self.extra_environment('Unit cancelled shortage', 1)
        monitor = self.monitor([self.policy(budget='5000'), self.policy(second)])
        monitor._enable()
        self.scan(monitor)
        failed, cancelled = self.line_task(monitor), self.line_task(monitor, second)
        self.step(failed, 'fail')
        cancelled.action_cancel()
        for _index in range(3):
            payload = self.scan(monitor)
        self.assertEqual(payload['created_tasks'], 2)
        self.assertEqual({row['state'] for row in payload['products']}, {'failed', 'cancelled'})
        self.assertFalse(payload['task_refs'])
        self.assertFalse((failed | cancelled).purchase_id)

    def test_lifetime_task_limit_keeps_existing_goal_but_blocks_other_shortage(self):
        second = self.extra_environment('Unit quota second shortage', 1)
        monitor = self.monitor([self.policy(), self.policy(second)], limit=1)
        monitor._enable()
        payload = self.scan(monitor)
        self.assertEqual(payload['created_tasks'], 1)
        self.assertEqual(len(payload['task_refs']), 1)
        self.assertIn('limit_reached', [row['state'] for row in payload['products']])
        task = self.line_task(monitor)
        self.order(task)
        again = self.scan(monitor)
        self.assertEqual(again['created_tasks'], 1)
        self.assertIn(task.public_id, again['task_refs'])
        self.assertEqual(task.status, 'waiting')

    def test_external_active_goal_is_not_adopted_or_duplicated(self):
        external = self.task()
        monitor = self.monitor()
        monitor._enable()
        payload = self.scan(monitor)
        self.assertEqual(payload['products'][0]['state'], 'external_task')
        self.assertEqual(payload['created_tasks'], 0)
        self.assertFalse(payload['task_refs'])
        self.assertFalse(self.line_task(monitor))
        self.assertFalse(external.monitor_line_id)

    def test_pause_blocks_new_reservations_and_effect_but_keeps_received_audit(self):
        monitor = self.monitor()
        monitor._enable()
        self.scan(monitor)
        task = self.line_task(monitor)
        run = self.start(task)
        decision = self.decision(run, 'order', '10')
        self.trace_decision(run, decision)
        calls = run.call_ids.ids
        monitor._disable()
        with self.assertRaises(ControlError):
            run._reserve(str(uuid4()))
        self.assertEqual(run.call_ids.ids, calls)
        run._log('failure', {'code': 'unit-monitor-paused-before-effect'}, str(uuid4()))
        with self.assertRaises(ControlError):
            run._apply(decision)
        run._finish('failed', {'code': 'unit-monitor-paused-before-effect'})
        self.assertFalse(task.purchase_id)
        self.assertEqual(task.status, 'waiting')
        self.assertFalse(task.reason)
        self.assertEqual(task.active_key, self.environment.public_id)
        self.assertTrue(run._trace_ready())
        payload = self.scan(monitor)
        self.assertFalse(payload['enabled'])

    def test_pause_after_task_read_before_run_start_creates_no_empty_run(self):
        monitor = self.monitor()
        monitor._enable()
        self.scan(monitor)
        task = self.line_task(monitor)
        before = task._as_payload()
        self.assertTrue(before['ready_for_decision'])
        monitor._disable()
        with self.assertRaises(ControlError):
            self.worker_record(task)._start_run({'fixture': 'Unit pause before model'},
                'facts-' + before['facts_hash'], execution_kind='stub')
        self.assertFalse(task.run_ids)
        self.assertFalse(task.active_run_id)
        self.assertEqual(task.status, 'active')
        self.assertEqual(task.active_key, self.environment.public_id)

    def test_paused_empty_run_parks_and_resume_uses_new_policy_facts(self):
        monitor = self.monitor()
        monitor._enable()
        self.scan(monitor)
        task = self.line_task(monitor)
        before = task._as_payload()
        run = self.worker_record(task)._start_run({'fixture': 'Unit empty pause run'},
            'facts-' + before['facts_hash'], execution_kind='stub')
        monitor._disable()
        with self.assertRaises(ControlError):
            run._reserve(str(uuid4()))
        run._finish('failed', {'code': 'unit-empty-run-parked'})
        self.assertEqual(run.status, 'failed')
        self.assertEqual(task.status, 'waiting')
        self.assertFalse(task.reason)
        self.assertEqual(task.active_key, self.environment.public_id)
        self.assertFalse(task.active_run_id)
        self.assertFalse(run.call_ids)
        run._finish('failed', {'code': 'unit-empty-run-parked'})
        parked = self.native['smb.control.event'].search([
            ('store_id', '=', self.store.id), ('kind', '=', 'replenishment.monitor_task_parked')])
        self.assertEqual(len(parked), 1)
        self.assertEqual(parked.payload['run_ref'], run.public_id)
        self.assertEqual(parked.payload['task_ref'], task.public_id)
        self.assertEqual(parked.payload['reason'], 'monitor_paused')
        self.assertEqual(parked.payload['unresolved_calls'], 0)
        monitor._enable()
        after = task._as_payload()
        self.assertTrue(after['ready_for_decision'])
        self.assertNotEqual(after['facts_hash'], before['facts_hash'])
        next_run = self.worker_record(task)._start_run({'fixture': 'Unit resumed pause run'},
            'facts-' + after['facts_hash'], execution_kind='stub')
        self.assertNotEqual(next_run, run)
        self.assertEqual(next_run.status, 'running')
        self.assertEqual(self.scan(monitor)['created_tasks'], 1)
        self.assertFalse(task.purchase_id)

    def test_resuming_unchanged_verified_purchase_does_not_create_a_wait_model_run(self):
        monitor = self.monitor()
        monitor._enable()
        self.scan(monitor)
        task = self.line_task(monitor)
        self.order(task)
        previous = task._as_payload()
        runs = task.run_ids.ids
        self.assertFalse(previous['ready_for_decision'])
        monitor._disable()
        self.assertFalse(task._as_payload()['ready_for_decision'])
        monitor._enable()
        current = task._as_payload()
        self.assertNotEqual(current['facts_hash'], previous['facts_hash'])
        self.assertFalse(current['ready_for_decision'])
        with self.assertRaises(ControlError) as caught:
            self.start(task)
        self.assertEqual(caught.exception.code, 'replenishment_decision_not_due')
        self.assertEqual(task.run_ids.ids, runs)
        self.assertEqual(self.scan(monitor)['created_tasks'], 1)
        self.assertEqual(task.status, 'waiting')
        self.assertEqual(self.native_onhand(), 2)

    def test_quick_pause_resume_before_failed_finish_keeps_initial_goal_ready(self):
        monitor = self.monitor()
        monitor._enable()
        self.scan(monitor)
        task = self.line_task(monitor)
        before = task._as_payload()
        previous_hash = task.last_facts_hash
        versions = {'fixture': 'Unit quick pause resume; no model call'}
        interrupted = self.worker_record(task)._start_run(versions,
            'facts-' + before['facts_hash'], execution_kind='stub')
        monitor._disable()
        monitor._enable()
        self.assertGreater(monitor.policy_revision, before['monitor']['policy_revision'])
        interrupted._finish('failed', {'code': 'unit-policy-resumed-before-interrupted-finish'})
        self.assertEqual(interrupted.status, 'failed')
        self.assertEqual(task.status, 'waiting')
        self.assertFalse(task.reason)
        self.assertEqual(task.active_key, self.environment.public_id)
        self.assertEqual(task.last_facts_hash, previous_hash)
        self.assertFalse(task.active_run_id)
        self.assertFalse(interrupted.call_ids)
        current = task._as_payload()
        self.assertTrue(current['ready_for_decision'])
        self.assertNotEqual(current['facts_hash'], before['facts_hash'])
        resumed = self.worker_record(task)._start_run(versions,
            'facts-' + current['facts_hash'], execution_kind='stub')
        self.assertNotEqual(resumed, interrupted)
        self.assertEqual(resumed.status, 'running')
        self.assertEqual(self.scan(monitor)['created_tasks'], 1)
        self.assertFalse(task.purchase_id)

    def test_pause_preserves_unknown_usage_and_resume_does_not_repeat_the_model(self):
        monitor = self.monitor()
        monitor._enable()
        self.scan(monitor)
        task = self.line_task(monitor)
        run = self.start(task)
        call = run._reserve(str(uuid4()))
        monitor._disable()
        call._unknown()
        run._finish('failed', {'code': 'unit-model-result-unknown-during-pause'})
        self.assertEqual(run.status, 'failed')
        self.assertEqual(task.status, 'waiting')
        self.assertEqual(task.active_key, self.environment.public_id)
        self.assertEqual(call.status, 'unknown')
        self.assertEqual(task._inference_used(), 1500)
        monitor._enable()
        self.assertFalse(task._as_payload()['ready_for_decision'])
        with self.assertRaises(ControlError) as caught:
            self.start(task)
        self.assertEqual(caught.exception.code, 'model_usage_unresolved')
        self.assertEqual(len(task.run_ids), 1)
        self.assertEqual(len(task.run_ids.call_ids), 1)
        scanned = self.scan(monitor)
        self.assertEqual(scanned['created_tasks'], 1)
        self.assertEqual(scanned['products'][0]['state'], 'usage_unresolved')
        self.assertFalse(task.purchase_id)

    def test_pause_does_not_hide_explicit_goal_revocation_or_expired_deadline(self):
        second = self.extra_environment('Unit expiring pause goal', 1)
        monitor = self.monitor([self.policy(), self.policy(second)])
        monitor._enable()
        self.scan(monitor)
        revoked, expired = self.line_task(monitor), self.line_task(monitor, second)
        revoked_run, expired_run = self.start(revoked), self.start(expired)
        revoked.action_revoke()
        expired._set({'due_at': now(self.env) - timedelta(seconds=1)})
        monitor._disable()
        revoked_run._finish('failed', {'code': 'unit-revoked-with-paused-monitor'})
        expired_run._finish('failed', {'code': 'unit-expired-with-paused-monitor'})
        self.assertEqual((revoked.status, revoked.reason), ('failed', 'authorization_revoked'))
        self.assertEqual((expired.status, expired.reason), ('failed', 'deadline_passed'))
        self.assertFalse(revoked.active_key)
        self.assertFalse(expired.active_key)
        self.assertFalse((revoked | expired).purchase_id)

    def test_pause_with_pending_arrival_resumes_same_goal_and_native_purchase(self):
        monitor = self.monitor()
        monitor._enable()
        self.scan(monitor)
        task = self.line_task(monitor)
        self.order(task)
        purchase = task.purchase_id
        partial = self.arrive(task, '6')
        before = task._as_payload()
        interrupted = self.worker_record(task)._start_run({'fixture': 'Unit pending-arrival pause'},
            'facts-' + before['facts_hash'], execution_kind='stub')
        monitor._disable()
        with self.assertRaises(ControlError):
            interrupted._reserve(str(uuid4()))
        interrupted._finish('failed', {'code': 'unit-arrival-parked'})
        self.assertEqual(task.status, 'waiting')
        self.assertEqual(task.reason, 'delivery_pending')
        self.assertEqual(partial.status, 'pending')
        self.assertEqual(self.native_onhand(), 2)
        monitor._enable()
        after = task._as_payload()
        self.assertNotEqual(after['facts_hash'], before['facts_hash'])
        resumed = self.worker_record(task)._start_run({'fixture': 'Unit resumed arrival'},
            'facts-' + after['facts_hash'], execution_kind='stub')
        decision = self.decision(resumed, 'receive', '6', partial)
        self.trace_decision(resumed, decision)
        resumed._apply(decision)
        resumed._finish('verified', decision)
        self.assertEqual(self.native_onhand(), 8)
        final = self.arrive(task, '4')
        self.step(task, 'receive', '4', final)
        self.assertEqual(self.native_onhand(), 12)
        self.assertEqual(task.status, 'succeeded')
        self.assertEqual(task.purchase_id, purchase)
        self.assertEqual(self.line_task(monitor), task)
        self.assertEqual(self.scan(monitor)['created_tasks'], 1)
        self.assertEqual(self.native['purchase.order'].search_count([('replenishment_task_id', '=', task.id)]), 1)

    def test_paused_monitor_can_reconcile_committed_purchase_without_new_usage(self):
        monitor = self.monitor()
        monitor._enable()
        self.scan(monitor)
        task = self.line_task(monitor)
        run = self.start(task)
        decision = self.decision(run, 'order', '10')
        self.trace_decision(run, decision)
        receipt = run._apply(decision)
        monitor._disable()
        calls, purchase = run.call_ids.ids, task.purchase_id
        run._recover()
        self.assertEqual(run.status, 'verified')
        self.assertEqual(run.effect_receipt, receipt)
        self.assertEqual(run.call_ids.ids, calls)
        self.assertEqual(task.purchase_id, purchase)
        self.assertEqual(self.native_onhand(), 2)

    def test_scan_heartbeat_does_not_change_model_facts_and_trace_parent_links(self):
        monitor = self.monitor()
        monitor._enable()
        self.scan(monitor)
        task = self.line_task(monitor)
        before = digest(task._facts())
        revision = monitor.policy_revision
        monitor._enable()
        self.assertEqual(monitor.policy_revision, revision)
        self.scan(monitor)
        self.assertEqual(digest(task._facts()), before)
        run = self.start(task)
        decision = self.decision(run, 'order', '10')
        self.trace_decision(run, decision)
        events = self.native['smb.control.event'].search([('replenishment_run_id', '=', run.id)])
        self.assertTrue(events)
        for event in events:
            self.assertEqual(event.payload['monitor_ref'], monitor.public_id)
            self.assertEqual(event.payload['monitor_thread_ref'], monitor.monitor_thread_ref)
        self.assertEqual(run.facts_hash, before)

    def test_owner_and_worker_authority_are_rechecked_without_new_goals(self):
        monitor = self.monitor()
        monitor._enable()
        self.owner.sudo().write({'active': False})
        blocked = self.scan(monitor)
        self.assertFalse(blocked['authorized'])
        self.assertEqual(blocked['created_tasks'], 0)
        self.owner.sudo().write({'active': True})
        with self.assertRaises((ControlError, AccessError)):
            self.worker_record(monitor).with_user(self.outsider)._scan()
        self.store.sudo().write({'member_ids': [Command.unlink(self.worker.id)]})
        with self.assertRaises((ControlError, AccessError)):
            self.worker_record(monitor)._scan()

    def test_registration_requires_current_saved_owner_and_assigned_worker(self):
        with self.assertRaises((ControlError, AccessError)):
            self.worker_record(self.environment).env['smb.replenishment.monitor']._create_monitor(
                'Unit forged manager', [self.policy()], 1, 10, self.worker, str(uuid4()))
        with self.assertRaises(ControlError):
            self.owner_env()['smb.replenishment.monitor']._create_monitor(
                'Unit unassigned worker', [self.policy()], 1, 10, self.outsider, str(uuid4()))
        self.assertFalse(self.native['smb.replenishment.task'].search([('store_id', '=', self.store.id)]))

    def test_policy_rejects_an_environment_from_another_store(self):
        other_store = self.owner_env()['smb.store'].create({
            'name': 'Unit other store', 'member_ids': [Command.link(self.worker.id)]})
        other_product = self.product.copy({'name': 'Unit other-store goods'})
        other_environment = self.owner_env()['smb.replenishment.environment']._make(other_store, {
            'name': 'Unit other-store binding', 'warehouse_id': self.warehouse.id,
            'product_id': other_product.id, 'supplier_id': self.supplier.id,
            'owner_id': self.owner.id, 'unit_price_minor': '1000'})
        with self.assertRaises(ControlError) as caught:
            self.monitor([self.policy(), self.policy(other_environment)])
        self.assertEqual(caught.exception.code, 'monitor_environment_scope')
        self.assertFalse(self.native['smb.replenishment.monitor'].search([('store_id', '=', self.store.id)]))

    def test_assigned_worker_group_and_company_are_current_authority(self):
        monitor = self.monitor()
        monitor._enable()
        group = self.env.ref('agentic_smb_replenishment.group_replenishment_worker')
        self.worker.sudo().write({'group_ids': [Command.unlink(group.id)]})
        with self.assertRaises((ControlError, AccessError)):
            self.worker_record(monitor)._scan()
        self.worker.sudo().write({'group_ids': [Command.link(group.id)]})
        with self.assertRaises((ControlError, AccessError)):
            monitor.with_user(self.worker).with_context(allowed_company_ids=[self.env.ref('base.main_company').id])._scan()
        self.assertFalse(self.native['smb.replenishment.task'].search([('store_id', '=', self.store.id)]))

    def test_another_current_store_worker_cannot_own_a_monitor_task_run(self):
        monitor = self.monitor()
        monitor._enable()
        self.scan(monitor)
        task = self.line_task(monitor)
        self.store.sudo().write({'member_ids': [Command.link(self.outsider.id)]})
        with self.assertRaises(ControlError) as caught:
            task.with_user(self.outsider)._start_run(
                {'fixture': 'Unit wrong saved worker; no model'}, str(uuid4()), execution_kind='stub')
        self.assertEqual(caught.exception.code, 'monitor_worker_required')
        self.assertFalse(task.run_ids)
        self.assertFalse(task.active_run_id)
        self.assertEqual(self.start(task).actor_id, self.worker)


@tagged('-at_install', 'post_install')
class TestInventoryMonitorHttp(MonitorFixture, ReplenishmentFixture, SmbHttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.make_virtual_fixture()
        expires = datetime.now() + timedelta(days=1)
        cls.worker_key = cls.native['res.users.apikeys'].with_user(cls.worker)._generate(
            'smb_replenishment', 'Unit monitor HTTP fixture', expires)
        cls.wrong_scope_key = cls.native['res.users.apikeys'].with_user(cls.worker)._generate(
            'smb_control', 'Unit monitor wrong scope fixture', expires)
        cls.outsider_key = cls.native['res.users.apikeys'].with_user(cls.outsider)._generate(
            'smb_replenishment', 'Unit monitor outsider fixture', expires)

    def setUp(self):
        super().setUp()
        self.policy_monitor = self.monitor()
        self.policy_monitor._enable()

    def monitor_call(self, command, body=None, credential=None):
        return self.url_open('/smb/v1/replenishment/monitors/' + self.policy_monitor.public_id + '/' + command,
            json={'jsonrpc': '2.0', 'method': 'call', 'params': body or {}, 'id': 1},
            headers={'Authorization': 'Bearer ' + (credential or self.worker_key), 'Idempotency-Key': str(uuid4())})

    def test_monitor_http_detects_shortage_and_preserves_native_boundary(self):
        packet = self.monitor_call('scan').json()['result']
        self.assertTrue(packet['ok'], packet.get('error'))
        self.assertTrue(packet['boundary']['native_purchase_and_stock'])
        self.assertFalse(packet['boundary']['external_supplier_contacted'])
        self.assertEqual(packet['data']['created_tasks'], 1)
        again = self.monitor_call('scan').json()['result']
        self.assertEqual(again['data']['task_refs'], packet['data']['task_refs'])
        self.assertEqual(again['data']['created_tasks'], 1)

    def test_monitor_http_rejects_wrong_scope_worker_and_identity_injection(self):
        self.assertIn('error', self.monitor_call('read', credential=self.wrong_scope_key).json())
        outsider = self.monitor_call('read', credential=self.outsider_key).json()['result']
        self.assertFalse(outsider['ok'])
        injected = self.monitor_call('scan', {'owner_id': self.owner.id}).json()['result']
        self.assertFalse(injected['ok'])
        self.assertEqual(injected['error']['code'], 'invalid_fields')
        self.assertEqual(self.policy_monitor.created_tasks, 0)

    def test_monitor_http_does_not_expose_policy_toggle_to_worker(self):
        result = self.monitor_call('disable').json()['result']
        self.assertFalse(result['ok'])
        self.assertEqual(result['error']['code'], 'unsupported_action')
        self.assertTrue(self.policy_monitor.enabled)

    def test_monitor_browser_cookie_does_not_replace_service_bearer(self):
        self.authenticate(self.worker.login, self.worker.login)
        response = self.url_open('/smb/v1/replenishment/monitors/' + self.policy_monitor.public_id + '/scan',
            json={'jsonrpc': '2.0', 'method': 'call', 'params': {}, 'id': 1},
            headers={'Idempotency-Key': str(uuid4()), 'Sec-Fetch-Dest': 'document',
                'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-User': '?1'})
        packet = response.json()['result']
        self.assertFalse(packet['ok'])
        self.assertEqual(packet['error']['code'], 'bearer_required')
