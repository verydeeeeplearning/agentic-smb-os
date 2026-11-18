"""Shared inventory budget ledger over native stock; all model messages are explicit unit stubs."""

from uuid import uuid4

from odoo.exceptions import AccessError

from odoo.addons.agentic_smb.models.control_record import ControlError

from .common import ReplenishmentCommon
from .test_monitor import MonitorFixture

HOLDS = 'smb.replenishment.budget.hold'


class SharedBudgetFixture(MonitorFixture):
    def shared_monitor(self, shared, lines=None, *, key=None, limit=10):
        return self.owner_env()['smb.replenishment.monitor']._create_monitor(
            'Unit shared budget monitor', lines or [self.policy()], 1, limit, self.worker,
            key or str(uuid4()), shared_budget_minor=shared)

    def second_environment(self, quantity=2, name='Unit second shared product'):
        return self.extra_environment(name, quantity)

    def holds(self, monitor):
        return self.native[HOLDS].search([('monitor_id', '=', monitor.id)], order='id')

    def hold_of(self, monitor, environment=None):
        return self.line_task(monitor, environment).budget_hold_id

    def budget(self, monitor):
        return monitor._as_payload()['shared_budget']

    def event_kinds(self, kind):
        return self.native['smb.control.event'].search_count([('store_id', '=', self.store.id), ('kind', '=', kind)])


class TestSharedBudgetRegistration(SharedBudgetFixture, ReplenishmentCommon):
    def test_zero_budget_keeps_the_existing_behavior_without_any_hold(self):
        second = self.second_environment()
        monitor = self.monitor([self.policy(), self.policy(second)])
        monitor._enable()
        payload = self.scan(monitor)
        self.assertEqual(payload['created_tasks'], 2)
        self.assertEqual(payload['shared_budget'], {
            'total_minor': '0', 'reserved_minor': '0', 'committed_minor': '0', 'remaining_minor': '0'})
        self.assertFalse(self.holds(monitor))
        self.assertFalse(self.line_task(monitor).budget_hold_id)
        _, _, purchase = self.order(self.line_task(monitor))
        self.assertEqual(round(purchase.amount_total), 10000)

    def test_invalid_shared_budget_values_leave_no_monitor(self):
        for value in ('-1', '1.5', 'abc', '', 10, None, True, '01', '1000000001'):
            with self.assertRaises(ControlError):
                self.shared_monitor(value)
        self.assertFalse(self.owner_env()['smb.replenishment.monitor'].search([('store_id', '=', self.store.id)]))

    def test_shared_budget_is_part_of_the_idempotent_registration(self):
        key = str(uuid4())
        monitor = self.shared_monitor('15000', key=key)
        self.assertEqual(monitor.shared_budget_minor, '15000')
        self.assertEqual(self.shared_monitor('15000', key=key), monitor)
        with self.assertRaises(ControlError) as caught:
            self.shared_monitor('16000', key=key)
        self.assertEqual(caught.exception.code, 'idempotency_conflict')

    def test_registered_shared_budget_cannot_be_edited(self):
        monitor = self.shared_monitor('15000')
        with self.assertRaises(AccessError):
            monitor.write({'shared_budget_minor': '99999999'})
        self.assertEqual(self.budget(monitor), {
            'total_minor': '15000', 'reserved_minor': '0', 'committed_minor': '0', 'remaining_minor': '15000'})


class TestSharedBudgetReservation(SharedBudgetFixture, ReplenishmentCommon):
    def test_scan_reserves_the_needed_value_for_the_task(self):
        monitor = self.shared_monitor('20000')
        monitor._enable()
        payload = self.scan(monitor)
        task = self.line_task(monitor)
        hold = task.budget_hold_id
        self.assertEqual((hold.state, hold.amount_minor, hold.reserved_minor), ('reserved', '10000', '10000'))
        self.assertEqual((hold.monitor_id, hold.task_id), (monitor, task))
        self.assertEqual(payload['shared_budget'], {
            'total_minor': '20000', 'reserved_minor': '10000', 'committed_minor': '0', 'remaining_minor': '10000'})
        self.assertEqual(self.event_kinds('replenishment.monitor_budget_reserved'), 1)

    def test_goods_kept_for_a_waiting_delivery_do_not_lower_the_value_that_is_reserved(self):
        environment = self.second_environment(8, 'Unit shared product with a waiting delivery')
        self.reserved_delivery(environment, 6)  # 8 on hand, 2 free
        monitor = self.shared_monitor('20000', [self.policy(environment, reorder='3', target='12')])
        monitor._enable()
        self.scan(monitor)
        self.assertEqual(self.hold_of(monitor, environment).amount_minor, '10000')  # 10 short of 12 by the free quantity; 4 by the 8 on hand

    def test_reservation_is_limited_by_the_product_task_cap(self):
        monitor = self.shared_monitor('20000', [self.policy(budget='6000')])
        monitor._enable()
        self.scan(monitor)
        self.assertEqual(self.hold_of(monitor).amount_minor, '6000')

    def test_budget_shortage_blocks_the_later_product_without_a_task_or_generation(self):
        second = self.second_environment()
        monitor = self.shared_monitor('15000', [self.policy(), self.policy(second)])
        monitor._enable()
        payload = self.scan(monitor)
        products = {item['environment_ref']: item for item in payload['products']}
        self.assertTrue(products[self.environment.public_id]['task_ref'])
        blocked = products[second.public_id]
        self.assertEqual(blocked['state'], 'shared_budget_blocked')
        self.assertFalse(blocked['task_ref'])
        self.assertEqual(payload['created_tasks'], 1)
        line = monitor.line_ids.filtered(lambda item: item.environment_id == second)
        self.assertEqual((line.generation, line.state), (0, 'shared_budget_blocked'))
        self.assertFalse(line.current_task_id)
        self.assertEqual(len(self.holds(monitor)), 1)
        self.assertEqual(self.budget(monitor)['remaining_minor'], '5000')

    def test_repeated_scan_keeps_one_hold_and_one_blocked_state(self):
        second = self.second_environment()
        monitor = self.shared_monitor('15000', [self.policy(), self.policy(second)])
        monitor._enable()
        self.scan(monitor)
        self.scan(monitor)
        self.assertEqual(len(self.holds(monitor)), 1)
        self.assertEqual(self.event_kinds('replenishment.monitor_budget_reserved'), 1)

    def test_released_budget_lets_the_blocked_product_start_on_the_next_scan(self):
        second = self.second_environment()
        monitor = self.shared_monitor('15000', [self.policy(), self.policy(second)])
        monitor._enable()
        self.scan(monitor)
        first_task = self.line_task(monitor)
        first_task.with_user(self.owner).action_cancel()
        self.assertEqual(first_task.budget_hold_id.state, 'released')
        self.assertEqual(self.budget(monitor)['remaining_minor'], '15000')
        payload = self.scan(monitor)
        second_task = self.line_task(monitor, second)
        self.assertTrue(second_task)
        self.assertEqual(second_task.budget_hold_id.state, 'reserved')
        self.assertEqual(payload['created_tasks'], 2)
        self.assertEqual(self.budget(monitor)['remaining_minor'], '5000')
        self.assertEqual(self.event_kinds('replenishment.monitor_budget_released'), 1)

    def test_product_limit_is_checked_before_the_shared_budget(self):
        second = self.second_environment()
        monitor = self.shared_monitor('15000', [self.policy(), self.policy(second)], limit=1)
        monitor._enable()
        payload = self.scan(monitor)
        products = {item['environment_ref']: item for item in payload['products']}
        self.assertEqual(products[second.public_id]['state'], 'limit_reached')
        self.assertEqual(len(self.holds(monitor)), 1)


class TestSharedBudgetCommitment(SharedBudgetFixture, ReplenishmentCommon):
    def started(self, shared='20000', lines=None):
        monitor = self.shared_monitor(shared, lines)
        monitor._enable()
        self.scan(monitor)
        return monitor

    def test_native_order_converts_the_reservation_to_a_commitment(self):
        monitor = self.started()
        task = self.line_task(monitor)
        _, _, purchase = self.order(task)
        hold = task.budget_hold_id
        self.assertEqual((hold.state, hold.amount_minor), ('committed', '10000'))
        self.assertEqual(round(purchase.amount_total), 10000)
        self.assertEqual(self.budget(monitor), {
            'total_minor': '20000', 'reserved_minor': '0', 'committed_minor': '10000', 'remaining_minor': '10000'})
        self.assertEqual(self.event_kinds('replenishment.monitor_budget_committed'), 1)

    def test_smaller_order_releases_the_difference(self):
        monitor = self.started()
        task = self.line_task(monitor)
        self.set_native_quantity(5)
        _, receipt = self.step(task, 'order', '7')
        self.assertEqual(receipt['effect']['amount_minor'], '7000')
        self.assertEqual((task.budget_hold_id.state, task.budget_hold_id.amount_minor), ('committed', '7000'))
        self.assertEqual(self.budget(monitor)['remaining_minor'], '13000')

    def test_larger_order_takes_the_extra_value_from_the_remaining_budget(self):
        monitor = self.started()
        task = self.line_task(monitor)
        self.set_native_quantity(1)
        self.step(task, 'order', '11')
        self.assertEqual((task.budget_hold_id.state, task.budget_hold_id.amount_minor), ('committed', '11000'))
        self.assertEqual(self.budget(monitor)['remaining_minor'], '9000')

    def test_order_above_the_remaining_budget_is_rejected_without_any_effect(self):
        monitor = self.started('10500')
        task = self.line_task(monitor)
        self.set_native_quantity(1)
        run = self.start(task)
        decision = self.decision(run, 'order', '11')
        self.trace_decision(run, decision)
        with self.assertRaises(ControlError) as caught:
            run._apply(decision)
        self.assertEqual(caught.exception.code, 'shared_budget_exhausted')
        self.assertFalse(run.effect_receipt)
        self.assertFalse(task.purchase_id)
        self.assertEqual(self.native['purchase.order'].search_count([('replenishment_task_id', '=', task.id)]), 0)
        self.assertEqual(self.native_onhand(), 1)
        self.assertEqual((task.budget_hold_id.state, task.budget_hold_id.amount_minor), ('reserved', '10000'))
        self.assertEqual(self.budget(monitor)['remaining_minor'], '500')

    def test_two_products_cannot_commit_more_than_the_shared_budget(self):
        second = self.second_environment()
        monitor = self.started('20000', [self.policy(), self.policy(second)])
        first_task, second_task = self.line_task(monitor), self.line_task(monitor, second)
        self.order(first_task)
        self.order(second_task)
        total = sum(self.native['purchase.order'].search([
            ('replenishment_task_id', 'in', (first_task | second_task).ids)]).mapped('amount_total'))
        self.assertEqual(round(total), 20000)
        self.assertEqual(self.budget(monitor)['remaining_minor'], '0')

    def test_cancelled_purchase_failure_releases_the_commitment(self):
        monitor = self.started()
        task = self.line_task(monitor)
        _, _, purchase = self.order(task)
        purchase.button_cancel()
        self.step(task, 'fail')
        self.assertEqual((task.status, task.reason), ('failed', 'replenishment_replan_required'))
        self.assertEqual(task.budget_hold_id.state, 'released')
        self.assertEqual(self.budget(monitor)['remaining_minor'], '20000')
        self.assertEqual(self.native['purchase.order'].search_count([('replenishment_task_id', '=', task.id)]), 1)

    def test_fully_received_shortfall_keeps_the_spent_commitment(self):
        monitor = self.started()
        task = self.line_task(monitor)
        self.order(task)
        partial = self.arrive(task, '6')
        self.step(task, 'receive', '6', partial)
        self.set_native_quantity(1)
        final = self.arrive(task, '4')
        self.step(task, 'receive', '4', final)
        self.step(task, 'fail')
        self.assertEqual(task.reason, 'replenishment_replan_required')
        self.assertEqual((task.budget_hold_id.state, task.budget_hold_id.amount_minor), ('committed', '10000'))
        self.assertEqual(self.budget(monitor)['remaining_minor'], '10000')

    def test_successful_goal_keeps_the_commitment(self):
        monitor = self.started()
        task = self.line_task(monitor)
        self.order(task)
        arrival = self.arrive(task, '10')
        self.step(task, 'receive', '10', arrival)
        self.assertEqual(task.status, 'succeeded')
        self.assertEqual((task.budget_hold_id.state, task.budget_hold_id.amount_minor), ('committed', '10000'))
        self.assertEqual(self.budget(monitor)['remaining_minor'], '10000')
        self.assertEqual(self.event_kinds('replenishment.monitor_budget_released'), 0)


class TestSharedBudgetProtection(SharedBudgetFixture, ReplenishmentCommon):
    def hold(self):
        monitor = self.shared_monitor('20000')
        monitor._enable()
        self.scan(monitor)
        return monitor, self.hold_of(monitor)

    def test_hold_cannot_be_written_or_deleted_directly(self):
        _, hold = self.hold()
        with self.assertRaises(AccessError):
            hold.write({'amount_minor': '1'})
        with self.assertRaises(AccessError):
            hold.unlink()
        with self.assertRaises(AccessError):
            hold.with_user(self.owner).write({'state': 'released'})

    def test_service_write_is_limited_to_state_amount_and_reason(self):
        _, hold = self.hold()
        with self.assertRaises(ControlError) as caught:
            hold._set({'task_id': False})
        self.assertEqual(caught.exception.code, 'budget_hold_field_immutable')
        with self.assertRaises(ControlError):
            hold._set({'reserved_minor': '1'})

    def test_state_transitions_follow_the_ledger_rules(self):
        _, hold = self.hold()
        with self.assertRaises(ControlError) as caught:
            hold._set({'state': 'reserved'})
        self.assertEqual(caught.exception.code, 'invalid_budget_transition')
        hold._set({'state': 'released'})
        with self.assertRaises(ControlError) as caught:
            hold._set({'state': 'committed'})
        self.assertEqual(caught.exception.code, 'invalid_budget_transition')

    def test_a_hold_cannot_exceed_the_shared_budget_by_direct_service_calls(self):
        monitor, hold = self.hold()
        with self.assertRaises(ControlError) as caught:
            hold._set({'amount_minor': '20001'})
        self.assertEqual(caught.exception.code, 'shared_budget_exhausted')
        self.assertEqual(self.budget(monitor)['remaining_minor'], '10000')

    def test_one_task_has_at_most_one_hold(self):
        monitor, hold = self.hold()
        with self.assertRaises(Exception):
            with self.env.cr.savepoint():
                self.native[HOLDS]._make(self.store, {'monitor_id': monitor.id, 'task_id': hold.task_id.id,
                    'state': 'reserved', 'amount_minor': '1', 'reserved_minor': '1'})

    def test_unrelated_store_users_cannot_read_a_hold(self):
        _, hold = self.hold()
        with self.assertRaises((ControlError, AccessError)):
            hold.with_user(self.outsider)._scope()
