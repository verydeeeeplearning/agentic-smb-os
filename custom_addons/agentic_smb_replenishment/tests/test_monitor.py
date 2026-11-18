"""Multi-product detection over native stock; all model messages are explicit unit stubs."""

from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

from odoo import Command
from odoo.exceptions import AccessError, ConcurrencyError
from odoo.tests import new_test_user, tagged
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

    def extra_environment(self, name, quantity, **values):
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
        if values.get('mode') == 'customer_erp':
            values.setdefault('deadline_hours', 168)
        return self.owner_env()['smb.replenishment.environment']._make(self.store, {
            'name': name, 'warehouse_id': self.warehouse.id, 'product_id': product.id,
            'supplier_id': self.supplier.id, 'owner_id': self.owner.id, 'unit_price_minor': '1000', **values})

    def negative_stock(self, environment, count):
        """Stock below zero, as a sale that was shipped before the goods were received leaves it."""
        self.make_negative_stock(SimpleNamespace(native=self.native, product=environment.product_id, warehouse=self.warehouse), count)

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

    def reserved_delivery(self, environment, count):
        """A delivery that waits and keeps `count` pieces of the shelf, as the POS projection of a deferred order leaves one."""
        product, customers = environment.product_id.sudo(), self.env.ref('stock.stock_location_customers')
        picking = self.native['stock.picking'].create({
            'picking_type_id': self.warehouse.out_type_id.id, 'company_id': self.virtual_company.id,
            'location_id': self.warehouse.lot_stock_id.id, 'location_dest_id': customers.id,
            'move_ids': [Command.create({'product_id': product.id, 'uom_id': product.uom_id.id, 'product_uom_qty': count,
                'company_id': self.virtual_company.id, 'location_id': self.warehouse.lot_stock_id.id, 'location_dest_id': customers.id})]})
        picking.action_confirm()
        picking.action_assign()
        return picking

    def line_task(self, monitor, environment=None):
        line = monitor.line_ids.filtered(lambda item: item.environment_id == (environment or self.environment))
        return line.current_task_id


class TestInventoryMonitor(MonitorFixture, ReplenishmentCommon):
    def test_a_monitor_keeps_one_mode_and_customer_lines_stay_out_of_the_portfolio(self):
        customer = self.extra_environment('Unit customer-mode product', 2, mode='customer_erp', approval_required=True)
        with self.assertRaises(ControlError) as caught:
            self.monitor([self.policy(), self.policy(customer)])
        self.assertEqual(caught.exception.code, 'monitor_environment_scope')
        with self.assertRaises(ControlError) as caught:
            self.owner_env()['smb.replenishment.monitor']._create_monitor('Unit customer portfolio',
                [self.policy(customer)], 1, 10, self.worker, str(uuid4()), '100000', 50000)
        self.assertEqual(caught.exception.code, 'invalid_monitor_policy')
        self.assertEqual(self.monitor()._as_payload()['boundary']['mode'], 'virtual_erp')

    def test_a_customer_line_is_scanned_into_a_customer_task(self):
        customer = self.extra_environment('Unit customer-mode product', 2, mode='customer_erp', approval_required=True)
        monitor = self.monitor([self.policy(customer)])
        self.assertEqual(monitor._as_payload()['boundary']['mode'], 'customer_erp')
        monitor._enable()
        self.scan(monitor)
        task = self.line_task(monitor, customer)
        self.assertEqual(task.status, 'active')
        self.assertEqual(task._as_payload()['policy']['mode'], 'customer_erp')

    def test_a_task_is_due_after_the_hours_of_its_environment(self):
        week = self.extra_environment('Unit week customer product', 2, mode='customer_erp', approval_required=True, deadline_hours=200)
        for environment, hours in ((self.environment, 2), (week, 200)):
            with self.subTest(hours=hours):
                monitor = self.monitor([self.policy(environment)], name='Unit deadline monitor %s' % hours)
                monitor._enable()
                started = now(self.env)
                self.scan(monitor)
                due = self.line_task(monitor, environment).due_at - started
                self.assertLessEqual(timedelta(hours=hours), due)
                self.assertLess(due, timedelta(hours=hours, minutes=1))

    def test_a_customer_line_with_negative_stock_is_scanned_with_a_warning(self):
        customer = self.extra_environment('Unit negative customer product', 0, mode='customer_erp', approval_required=True)
        self.negative_stock(customer, 4)
        monitor = self.monitor([self.policy(customer)])
        monitor._enable()
        row = self.scan(monitor)['products'][0]
        self.assertEqual(row['inventory'], {'onhand': 0, 'free': 0, 'incoming': 0, 'warnings': ['negative_onhand', 'negative_free']})
        self.assertEqual(row['state'], 'active')
        self.assertEqual(self.line_task(monitor, customer)._as_payload()['inventory']['warnings'], ['negative_onhand', 'negative_free'])

    def test_an_unreadable_line_is_recorded_and_the_other_lines_are_still_decided(self):
        broken = self.extra_environment('Unit unreadable product', 0)
        healthy = self.extra_environment('Unit readable healthy product', 8)
        self.negative_stock(broken, 3)
        monitor = self.monitor([self.policy(broken), self.policy(), self.policy(healthy)])
        monitor._enable()
        payload = self.scan(monitor)
        rows = {item['environment_ref']: item for item in payload['products']}
        self.assertEqual((rows[broken.public_id]['state'], rows[broken.public_id]['error']), ('read_failed', 'integer_stock_required'))
        self.assertEqual(rows[healthy.public_id]['state'], 'healthy')
        self.assertTrue(rows[self.environment.public_id]['task_ref'])
        self.assertEqual(payload['created_tasks'], 1)
        failures = self.native['smb.control.event'].search([('store_id', '=', self.store.id), ('kind', '=', 'replenishment.monitor_line_failed')])
        self.assertEqual(len(failures), 1)
        self.assertEqual((failures.payload['line_ref'], failures.payload['error']),
                         (monitor.line_ids.filtered(lambda line: line.environment_id == broken).public_id, 'integer_stock_required'))
        # The same failure is not recorded again, and the screen shows it.
        self.scan(monitor)
        self.assertEqual(self.native['smb.control.event'].search_count([('store_id', '=', self.store.id),
            ('kind', '=', 'replenishment.monitor_line_failed')]), 1)
        self.assertEqual(monitor.line_ids.filtered(lambda line: line.environment_id == broken).state, 'read_failed')
        # Once the stock can be read, the line is decided like any other.
        self.negative_stock(broken, -3)
        repaired = {item['environment_ref']: item for item in self.scan(monitor)['products']}
        self.assertEqual(repaired[broken.public_id]['state'], 'active')
        self.assertEqual(self.native['smb.replenishment.task'].search_count([('store_id', '=', self.store.id)]), 2)

    def test_a_line_that_cannot_be_read_is_shown_before_the_first_scan_too(self):
        broken = self.extra_environment('Unit unreadable unscanned product', 0)
        self.negative_stock(broken, 3)
        monitor = self.monitor([self.policy(broken)])
        row = monitor._as_payload()['products'][0]
        self.assertEqual((row['state'], row['error']), ('read_failed', 'integer_stock_required'))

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

    def test_goods_kept_for_a_delivery_that_waits_make_the_product_short_by_its_free_quantity_and_the_stock_on_hand_stays(self):
        environment = self.extra_environment('Unit product with a waiting delivery', 8)
        delivery = self.reserved_delivery(environment, 6)
        self.assertEqual(delivery.state, 'assigned')
        monitor = self.monitor([self.policy(environment, reorder='3', target='12')])
        monitor._enable()
        row = self.scan(monitor)['products'][0]
        self.assertEqual(row['inventory'], {'onhand': 8, 'free': 2, 'incoming': 0})  # 8 on hand would not be short of 3; 2 free is
        self.assertTrue(row['task_ref'])
        facts = self.line_task(monitor, environment)._facts()
        self.assertEqual((facts['inventory']['onhand'], facts['inventory']['free'], facts['inventory']['new_order_qty']), (8, 2, 10))
        self.assertEqual(environment.product_id.sudo().with_context(warehouse_id=self.warehouse.id).qty_available, 8)  # nothing left the shelf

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

    def waiting_customer_goal(self, *, approved):
        """A monitor goal of a customer environment whose Agent ordered 10 pieces: the draft waits for the owner, or the owner confirmed it."""
        environment = self.extra_environment('Unit waiting customer product', 2, mode='customer_erp', approval_required=True)
        monitor = self.monitor([self.policy(environment)], name='Unit waiting customer monitor')
        monitor._enable()
        self.scan(monitor)
        task = self.line_task(monitor, environment)
        self.step(task, 'order', '10')
        if approved:
            task.approval_ids.with_env(self.owner_env())._approve()
        self.assertEqual((task.status, task.approval_ids.status), ('waiting', 'confirmed' if approved else 'pending'))
        return task, environment

    def sell(self, environment, left):
        self.set_stock(SimpleNamespace(native=self.native, product=environment.product_id, warehouse=self.warehouse), left)

    def test_a_sale_does_not_open_a_decision_while_a_customer_purchase_waits_for_the_owner_or_the_supplier(self):
        for approved in (False, True):
            with self.subTest(approved=approved):
                task, environment = self.waiting_customer_goal(approved=approved)
                self.assertFalse(task._as_payload()['ready_for_decision'])
                runs = task.run_ids.ids
                for left in (1, 0):
                    self.sell(environment, left)
                    self.assertFalse(task._as_payload()['ready_for_decision'], left)
                with self.assertRaises(ControlError) as caught:
                    self.start(task)
                self.assertEqual(caught.exception.code, 'replenishment_decision_not_due')
                self.assertEqual(task.run_ids.ids, runs)  # no model run and none of the 8 runs of the goal is used

    def test_a_receipt_or_the_deadline_still_opens_a_decision_while_a_customer_purchase_waits(self):
        task, environment = self.waiting_customer_goal(approved=True)
        self.sell(environment, 1)
        self.assertFalse(task._as_payload()['ready_for_decision'])
        self.staff_receive(self, task.purchase_id.sudo(), 4)  # the employees received a part of the purchase
        self.assertTrue(task._as_payload()['ready_for_decision'])
        other, other_environment = self.waiting_customer_goal(approved=False)
        self.assertFalse(other._as_payload()['ready_for_decision'])
        other._set({'due_at': now(self.env) - timedelta(minutes=1)})
        self.assertTrue(other._as_payload()['ready_for_decision'])

    def test_the_limit_holds_only_while_the_purchase_can_still_bring_goods(self):
        task, environment = self.waiting_customer_goal(approved=False)
        self.sell(environment, 1)
        facts = task._facts()
        self.assertFalse(task._decision_due(facts))  # the owner has not decided: a sale alone opens nothing
        closed = dict(facts, approval={'status': 'declined'})  # a draft that nobody can confirm any more
        nothing_left = dict(facts, purchase=dict(facts['purchase'], outstanding_qty=0), inventory=dict(facts['inventory'], free=int(task.target_qty)))
        for case, changed in (('the request is closed', closed), ('no goods are outstanding', nothing_left)):
            with self.subTest(case):
                task._set({'last_basis_hash': task._basis_digest(changed)})  # the Agent saw the same order and terms
                self.assertTrue(task._decision_due(changed))  # so the old rule decides: the stock differs from what it saw

    def test_a_change_of_the_monitor_alone_opens_no_decision_while_a_customer_purchase_waits(self):
        task, environment = self.waiting_customer_goal(approved=False)
        monitor = task.monitor_line_id.monitor_id.with_env(self.owner_env())
        revision = task._facts()['monitor']['policy_revision']
        monitor._disable()
        monitor._enable()
        self.assertEqual(task._facts()['monitor']['policy_revision'], revision + 1)
        self.assertFalse(task._as_payload()['ready_for_decision'])

    def test_a_goal_without_the_recorded_basis_keeps_the_old_rule(self):
        task, environment = self.waiting_customer_goal(approved=False)
        task._set({'last_basis_hash': False})
        self.assertFalse(task._as_payload()['ready_for_decision'])  # nothing changed, so the old rule opens no decision
        self.sell(environment, 1)
        self.assertTrue(task._as_payload()['ready_for_decision'])  # and the old rule opens one for a sale

    def test_a_sale_still_opens_a_decision_for_a_virtual_goal_that_waits(self):
        monitor = self.monitor()
        monitor._enable()
        self.scan(monitor)
        task = self.line_task(monitor)
        self.order(task)
        self.assertFalse(task._as_payload()['ready_for_decision'])
        self.set_native_quantity(1)
        self.assertTrue(task._as_payload()['ready_for_decision'])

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

    def other_worker_monitor(self, name):
        self.store.sudo().write({'member_ids': [Command.link(self.outsider.id)]})
        return self.owner_env()['smb.replenishment.monitor']._create_monitor(
            name, [self.policy(self.extra_environment('Unit product of ' + name, 2))], 7, 10, self.outsider, str(uuid4()))

    def test_a_worker_lists_the_enabled_monitors_assigned_to_it_and_no_others(self):
        mine = self.monitor(name='Unit listed monitor', interval=3)
        mine._enable()
        switched_off = self.monitor([self.policy(self.extra_environment('Unit switched off product', 2))], name='Unit switched off monitor')
        other = self.other_worker_monitor('Unit monitor of another worker')
        other._enable()
        self.assertTrue(switched_off and not switched_off.enabled)
        listed = self.worker_record(self.native['smb.replenishment.monitor'])._enabled_list()
        self.assertEqual(listed, {'monitors': [{'monitor_ref': mine.public_id, 'interval_seconds': 3}]})

    def test_the_list_follows_the_switch_of_a_monitor_and_comes_in_the_order_they_were_made(self):
        first = self.monitor(name='Unit first listed monitor')
        second = self.monitor([self.policy(self.extra_environment('Unit second listed product', 2))], name='Unit second listed monitor')
        records = self.worker_record(self.native['smb.replenishment.monitor'])
        self.assertEqual(records._enabled_list(), {'monitors': []})
        second._enable()
        first._enable()
        self.assertEqual([item['monitor_ref'] for item in records._enabled_list()['monitors']], [first.public_id, second.public_id])
        first._disable()
        self.assertEqual([item['monitor_ref'] for item in records._enabled_list()['monitors']], [second.public_id])

    def test_listing_the_monitors_scans_nothing_and_changes_nothing(self):
        monitor = self.monitor()
        monitor._enable()
        before = (monitor.epoch, monitor.last_scan_at, monitor.next_scan_at, monitor.created_tasks)
        self.worker_record(self.native['smb.replenishment.monitor'])._enabled_list()
        monitor.invalidate_recordset()
        self.assertEqual((monitor.epoch, monitor.last_scan_at, monitor.next_scan_at, monitor.created_tasks), before)
        self.assertFalse(self.line_task(monitor))

    def test_only_a_replenishment_worker_may_list_the_monitors(self):
        monitor = self.monitor()
        monitor._enable()
        with self.assertRaises(ControlError) as caught:
            self.owner_env()['smb.replenishment.monitor']._enabled_list()
        self.assertEqual((caught.exception.code, caught.exception.status), ('role_forbidden', 403))

    def ended_line(self, how):
        """A monitor whose only line has a goal that ended as `how` ('failed' or 'cancelled') and was scanned once more."""
        environment = self.extra_environment('Unit reopen product ' + how, 2)
        monitor = self.monitor([self.policy(environment)], name='Unit reopen monitor ' + how)
        monitor._enable()
        self.scan(monitor)
        task, line = self.line_task(monitor, environment), monitor.line_ids
        if how == 'failed':
            task._set({'status': 'failed', 'reason': 'deadline_passed', 'active_key': False})
        else:
            task.with_user(self.owner).action_cancel()
        self.scan(monitor)
        self.assertEqual((line.state, line.current_task_id), (how, task))
        return monitor, line, task, environment

    def owner_line(self, line):
        return self.owner_env()['smb.replenishment.monitor.line'].browse(line.id)

    def test_the_owner_reopens_a_line_whose_goal_ended_and_the_next_scan_starts_the_next_goal(self):
        for how in ('failed', 'cancelled'):
            with self.subTest(how=how):
                monitor, line, task, environment = self.ended_line(how)
                self.scan(monitor)
                self.assertEqual(self.line_task(monitor, environment), task)  # nothing starts a goal again by itself
                epoch = monitor.epoch
                self.owner_line(line)._reopen()
                self.assertEqual((line.current_task_id, monitor.epoch), (self.native['smb.replenishment.task'], epoch + 1))
                self.scan(monitor, due=False)  # reopening makes the monitor due at once
                new = self.line_task(monitor, environment)
                self.assertEqual((new != task, new.status, new.monitor_generation, line.generation, line.state), (True, 'active', 2, 2, 'active'))
                self.assertEqual((line.task_ids, task.status), (task | new, how))  # the ended goal stays in the history

    def test_a_reopened_line_starts_no_goal_while_the_stock_is_healthy_and_the_reopening_is_recorded(self):
        monitor, line, task, environment = self.ended_line('failed')
        self.set_stock(SimpleNamespace(native=self.native, product=environment.product_id, warehouse=self.warehouse), 10)
        self.owner_line(line).action_reopen()
        self.scan(monitor, due=False)
        self.assertEqual((line.state, line.current_task_id, line.task_ids), ('healthy', self.native['smb.replenishment.task'], task))
        events = self.native['smb.control.event'].search([('store_id', '=', self.store.id), ('kind', '=', 'replenishment.monitor_line_reopened')])
        self.assertEqual(len(events), 1)
        self.assertEqual((events.payload['monitor_ref'], events.payload['line_ref'], events.payload['task_ref'], events.payload['generation']),
                         (monitor.public_id, line.public_id, task.public_id, 1))

    def test_only_the_owner_of_the_monitor_may_reopen_a_line_and_a_refusal_changes_nothing(self):
        monitor, line, task, _ = self.ended_line('failed')
        epoch = monitor.epoch
        other = new_test_user(self.native, login='monitor_second_manager_' + uuid4().hex[:8],
            groups='agentic_smb_replenishment.group_replenishment_manager', company_id=self.virtual_company.id,
            company_ids=[Command.set(self.virtual_company.ids)])
        self.store.sudo().write({'member_ids': [Command.link(other.id)]})  # a manager of the same store who did not make the monitor
        for user, code in ((self.worker, 'role_forbidden'), (self.outsider, 'role_forbidden'), (other, 'monitor_owner_required')):
            with self.subTest(user=user.login), self.assertRaises(ControlError) as caught:
                line.with_user(user)._reopen()
            self.assertEqual((caught.exception.code, caught.exception.status), (code, 403))
        self.assertEqual((line.current_task_id, monitor.epoch), (task, epoch))

    def test_a_line_without_an_ended_goal_cannot_be_reopened(self):
        environment = self.extra_environment('Unit not reopenable product', 2)
        monitor = self.monitor([self.policy(environment)], name='Unit not reopenable monitor')
        monitor._enable()
        line, epoch = monitor.line_ids, monitor.epoch
        steps = (('no goal yet', lambda: None), ('active goal', lambda: self.scan(monitor)),
                 ('waiting goal', lambda: self.line_task(monitor, environment)._set({'status': 'waiting'})),
                 ('succeeded goal', lambda: self.line_task(monitor, environment)._set({'status': 'succeeded', 'active_key': False})))
        for step, arrange in steps:
            with self.subTest(step=step):
                arrange()
                before, epoch = line.current_task_id, monitor.epoch
                with self.assertRaises(ControlError) as caught:
                    self.owner_line(line)._reopen()
                self.assertEqual((caught.exception.code, caught.exception.status), ('monitor_line_not_reopenable', 409))
                self.assertEqual((line.current_task_id, monitor.epoch), (before, epoch))
        self.assertFalse(self.native['smb.control.event'].search_count([
            ('store_id', '=', self.store.id), ('kind', '=', 'replenishment.monitor_line_reopened')]))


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

    def test_monitor_http_names_the_customer_mode_of_a_customer_line(self):
        customer = self.extra_environment('Unit customer-mode product', 2, mode='customer_erp', approval_required=True)
        monitor = self.monitor([self.policy(customer)])
        monitor._enable()
        packet = self.url_open('/smb/v1/replenishment/monitors/' + monitor.public_id + '/scan',
            json={'jsonrpc': '2.0', 'method': 'call', 'params': {}, 'id': 1},
            headers={'Authorization': 'Bearer ' + self.worker_key, 'Idempotency-Key': str(uuid4())}).json()['result']
        self.assertTrue(packet['ok'], packet.get('error'))
        self.assertEqual((packet['boundary']['mode'], packet['data']['boundary']['mode']), ('customer_erp', 'customer_erp'))
        self.assertEqual(self.monitor_call('read').json()['result']['boundary']['mode'], 'virtual_erp')

    def test_monitor_http_rejects_wrong_scope_worker_and_identity_injection(self):
        self.assertIn('error', self.monitor_call('read', credential=self.wrong_scope_key).json())
        outsider = self.monitor_call('read', credential=self.outsider_key).json()['result']
        self.assertFalse(outsider['ok'])
        injected = self.monitor_call('scan', {'owner_id': self.owner.id}).json()['result']
        self.assertFalse(injected['ok'])
        self.assertEqual(injected['error']['code'], 'invalid_fields')
        self.assertEqual(self.policy_monitor.created_tasks, 0)

    def test_monitor_http_lists_the_enabled_monitors_of_the_worker(self):
        packet = self.url_open('/smb/v1/replenishment/monitors/enabled/list',
            json={'jsonrpc': '2.0', 'method': 'call', 'params': {}, 'id': 1},
            headers={'Authorization': 'Bearer ' + self.worker_key, 'Idempotency-Key': str(uuid4())}).json()['result']
        self.assertTrue(packet['ok'], packet.get('error'))
        self.assertEqual(packet['data'], {'monitors': [{'monitor_ref': self.policy_monitor.public_id, 'interval_seconds': 1}]})
        self.assertFalse(packet['boundary']['external_supplier_contacted'])

    def test_monitor_http_list_rejects_wrong_scope_and_extra_fields_and_hides_monitors_of_other_workers(self):
        def listed(credential, body=None):
            return self.url_open('/smb/v1/replenishment/monitors/enabled/list',
                json={'jsonrpc': '2.0', 'method': 'call', 'params': body or {}, 'id': 1},
                headers={'Authorization': 'Bearer ' + credential, 'Idempotency-Key': str(uuid4())}).json()
        self.assertIn('error', listed(self.wrong_scope_key))
        self.assertEqual(listed(self.outsider_key)['result']['data'], {'monitors': []})  # another worker account sees none of these monitors
        injected = listed(self.worker_key, {'worker_id': self.outsider.id})['result']
        self.assertEqual((injected['ok'], injected['error']['code']), (False, 'invalid_fields'))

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
