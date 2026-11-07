"""Failure replanning over native purchases; every model message is an explicit unit stub."""

from odoo.exceptions import AccessError

from odoo.addons.agentic_smb.models.control_record import ControlError

from .common import ReplenishmentCommon
from .test_portfolio_run import PortfolioFixture

PURCHASE = 'purchase.order'


class ReplanFixture(PortfolioFixture):
    def ordered_line(self, *, shared='20000', price='800', max_tasks=10):
        """One monitored product ordered from its primary supplier and waiting for delivery."""
        alternative = self.add_option(self.environment, price=price)
        monitor = self.portfolio_monitor([self.policy()], shared=shared, max_tasks=max_tasks)
        monitor._enable()
        self.scan(monitor)
        ref = monitor.line_ids.public_id
        run = self.start_portfolio(monitor)
        decision = self.decide(run, self.order_line(ref))
        self.apply(run, decision)
        run._finish('verified', decision)
        task = self.line_task(monitor)
        _, _, purchase = self.order(task)
        return monitor, ref, task, purchase, alternative

    def replan_line(self, ref, supplier, *, qty='10', priority=1):
        return dict(self.order_line(ref, supplier.id, qty=qty, priority=priority), action='replan')

    def out_of_stock(self, monitor, supplier=None):
        self.add_notice(self.environment, supplier or self.supplier, 'out_of_stock')
        self.scan(monitor)

    def decided_replan(self, monitor, ref, supplier):
        run = self.start_portfolio(monitor)
        return run, self.decide(run, self.replan_line(ref, supplier))

    def replanned(self, monitor, ref, supplier):
        run, decision = self.decided_replan(monitor, ref, supplier)
        receipt = self.apply(run, decision)
        return run, decision, receipt

    def observed(self, monitor, ref=None):
        return self.line_of(monitor, ref or monitor.line_ids[:1].public_id).observed

    def purchase_count(self, task):
        return self.native[PURCHASE].search_count([('replenishment_task_id', '=', task.id)])

    def assert_untouched(self, monitor, task, purchase, *, tasks=1):
        self.assertEqual(len(self.tasks(monitor)), tasks)
        self.assertEqual((task.status, task.reason), ('waiting', 'delivery_pending'))
        self.assertEqual(purchase.state, 'purchase')
        self.assertEqual(task.budget_hold_id.state, 'committed')


class TestReplanScan(ReplanFixture, ReplenishmentCommon):
    def test_out_of_stock_supplier_marks_the_waiting_line_for_replanning(self):
        monitor, ref, task, purchase, _ = self.ordered_line()
        self.out_of_stock(monitor)
        observed = self.observed(monitor)
        self.assertEqual(observed['state'], 'awaiting_replan')
        self.assertEqual(observed['replan'], {'reason': 'supplier_out_of_stock', 'blocker': None, 'task_ref': task.public_id})
        self.assertFalse(self.line_of(monitor, ref).held_reason)
        self.assertEqual(monitor._as_payload()['portfolio']['pending_lines'], 1)
        self.assert_untouched(monitor, task, purchase)

    def test_available_supplier_leaves_the_line_waiting(self):
        monitor, ref, task, _, _ = self.ordered_line()
        self.scan(monitor)
        self.assertEqual(self.observed(monitor)['state'], 'waiting')
        self.assertNotIn('replan', self.observed(monitor))

    def test_restored_supply_clears_the_replan_need(self):
        monitor, ref, task, _, _ = self.ordered_line()
        self.out_of_stock(monitor)
        self.add_notice(self.environment, self.supplier, 'restored')
        self.scan(monitor)
        self.assertEqual(self.observed(monitor)['state'], 'waiting')

    def test_an_untolerated_delay_marks_the_line_like_a_stock_out(self):
        monitor, ref, task, _, _ = self.ordered_line()
        self.add_notice(self.environment, self.supplier, 'delayed', 5)
        self.scan(monitor)
        self.assertEqual(self.observed(monitor)['state'], 'awaiting_replan')
        self.assertEqual(self.observed(monitor)['replan']['reason'], 'supplier_delayed')

    def test_a_goal_that_has_not_ordered_yet_is_replanned_when_its_supplier_runs_out(self):
        self.add_option(self.environment)
        monitor = self.portfolio_monitor([self.policy()])
        monitor._enable()
        self.scan(monitor)
        run = self.start_portfolio(monitor)
        decision = self.decide(run, self.order_line(monitor.line_ids.public_id))
        self.apply(run, decision)
        run._finish('verified', decision)
        task = self.line_task(monitor)
        self.out_of_stock(monitor)
        self.assertEqual(self.observed(monitor)['state'], 'awaiting_replan')
        self.assertFalse(task.purchase_id)

    def test_a_cancelled_purchase_marks_the_line_without_any_supply_notice(self):
        monitor, ref, task, purchase, _ = self.ordered_line()
        purchase.button_cancel()
        self.scan(monitor)
        self.assertEqual(self.observed(monitor)['state'], 'awaiting_replan')
        self.assertEqual(self.observed(monitor)['replan']['reason'], 'purchase_cancelled')

    def test_a_failed_goal_after_a_cancelled_purchase_is_replanned(self):
        monitor, ref, task, purchase, _ = self.ordered_line()
        purchase.button_cancel()
        self.step(task, 'fail')
        self.assertEqual((task.status, task.reason), ('failed', 'replenishment_replan_required'))
        self.scan(monitor)
        self.assertEqual(self.observed(monitor)['state'], 'awaiting_replan')
        self.assertEqual(self.observed(monitor)['replan']['reason'], 'purchase_cancelled')

    def test_received_stock_leaves_the_line_to_the_owner(self):
        monitor, ref, task, purchase, _ = self.ordered_line()
        self.step(task, 'receive', '4', self.arrive(task, '4'))
        self.out_of_stock(monitor)
        self.assertEqual(self.observed(monitor)['state'], 'portfolio_held')
        self.assertEqual(self.observed(monitor)['replan']['blocker'], 'receipts_exist')
        self.assertEqual(self.line_of(monitor, ref).held_reason, 'owner_review')
        with self.assertRaises(ControlError) as caught:
            self.start_portfolio(monitor)
        self.assertEqual(caught.exception.code, 'portfolio_not_due')
        self.assertEqual((task.status, purchase.state), ('waiting', 'purchase'))

    def test_pending_delivery_evidence_also_leaves_the_line_to_the_owner(self):
        monitor, ref, task, purchase, _ = self.ordered_line()
        self.arrive(task, '4')
        self.out_of_stock(monitor)
        self.assertEqual(self.line_of(monitor, ref).held_reason, 'owner_review')
        self.assertEqual(purchase.state, 'purchase')

    def test_the_owner_hold_is_cleared_when_the_supplier_is_restored(self):
        monitor, ref, task, _, _ = self.ordered_line()
        self.step(task, 'receive', '4', self.arrive(task, '4'))
        self.out_of_stock(monitor)
        self.add_notice(self.environment, self.supplier, 'restored')
        self.scan(monitor)
        self.assertFalse(self.line_of(monitor, ref).held_reason)
        self.assertEqual(self.observed(monitor)['state'], 'waiting')

    def test_unrelated_incoming_stock_blocks_until_it_is_gone(self):
        monitor, ref, task, purchase, _ = self.ordered_line()
        self.out_of_stock(monitor)
        external = self.external_incoming(self.environment, 3)
        self.scan(monitor)
        self.assertEqual(self.observed(monitor)['replan']['blocker'], 'incoming_mismatch')
        self.assertEqual(self.line_of(monitor, ref).held_reason, 'owner_review')
        external.action_cancel()
        self.scan(monitor)
        self.assertEqual(self.observed(monitor)['state'], 'awaiting_replan')
        self.assertFalse(self.line_of(monitor, ref).held_reason)
        self.assertEqual(purchase.state, 'purchase')

    def test_without_the_portfolio_policy_nothing_changes(self):
        monitor = self.shared_monitor('20000')
        monitor._enable()
        self.scan(monitor)
        task = self.line_task(monitor)
        self.order(task)
        self.add_notice(self.environment, self.supplier, 'out_of_stock')
        self.scan(monitor)
        self.assertEqual(self.observed(monitor)['state'], 'waiting')
        self.assertEqual(task.status, 'waiting')


class TestReplanFacts(ReplanFixture, ReplenishmentCommon):
    def test_facts_describe_the_purchase_to_replace_and_hide_the_previous_supplier(self):
        monitor, ref, task, _, alternative = self.ordered_line()
        self.out_of_stock(monitor)
        run = self.start_portfolio(monitor)
        item = run.facts['lines'][0]
        self.assertEqual(item['needed_qty'], 10)
        self.assertEqual(item['replan'], {'task_ref': task.public_id, 'reason': 'supplier_out_of_stock',
            'previous_supplier_id': self.supplier.id, 'attempt': 0, 'purchase_state': 'purchase',
            'ordered_qty': 10, 'release_minor': '10000'})
        self.assertEqual([c['supplier_id'] for c in item['candidates']], [alternative.id])
        self.assertEqual(run.facts['shared_budget']['remaining_minor'], '10000')

    def test_a_blocked_line_is_not_sent_to_the_model(self):
        monitor, ref, task, _, _ = self.ordered_line()
        self.arrive(task, '4')
        self.out_of_stock(monitor)
        self.assertEqual(self.worker_record(monitor)._portfolio_facts()['lines'], [])

    def test_a_hold_for_lacking_a_supplier_is_rejected_while_an_alternative_is_selectable(self):
        monitor, ref, task, purchase, _ = self.ordered_line()
        self.out_of_stock(monitor)
        run = self.start_portfolio(monitor)
        with self.assertRaises(ControlError) as caught:
            self.apply(run, self.decide(run, self.hold_line(ref, 'no_available_supplier')))
        self.assertEqual(caught.exception.code, 'allocation_hold_unjustified')
        self.assert_untouched(monitor, task, purchase)

    def test_a_hold_is_true_when_no_other_supplier_is_selectable(self):
        monitor, ref, task, purchase, alternative = self.ordered_line()
        self.add_notice(self.environment, alternative, 'out_of_stock')
        self.out_of_stock(monitor)
        run = self.start_portfolio(monitor)
        self.assertEqual(run.facts['lines'][0]['candidates'][0]['selectable'], False)
        self.apply(run, self.decide(run, self.hold_line(ref, 'no_available_supplier')))
        self.assertEqual(self.line_of(monitor, ref).held_reason, 'no_available_supplier')
        self.assert_untouched(monitor, task, purchase)


class TestReplanApply(ReplanFixture, ReplenishmentCommon):
    def test_replan_cancels_the_unreceived_purchase_and_creates_the_alternative_goal(self):
        monitor, ref, old, purchase, alternative = self.ordered_line()
        onhand = self.native_onhand()
        self.out_of_stock(monitor)
        run, decision, receipt = self.replanned(monitor, ref, alternative)
        new = self.line_task(monitor)
        self.assertNotEqual(new, old)
        self.assertEqual((old.status, old.reason, old.active_key), ('cancelled', 'superseded_by_replan', False))
        self.assertEqual(purchase.state, 'cancel')
        self.assertEqual(self.native_onhand(), onhand)
        self.assertEqual(self.worker_record(new)._inventory()['incoming'], 0)
        self.assertEqual((old.budget_hold_id.state, old.budget_hold_id.released_reason), ('released', 'superseded_by_replan'))
        self.assertEqual((new.replan_of_id, new.replan_attempt, new.monitor_generation), (old, 1, 2))
        self.assertEqual((new.selected_supplier_id, new.selected_unit_price_minor), (alternative, '800'))
        self.assertEqual((new.status, new.portfolio_run_id, new.portfolio_priority), ('active', run, 1))
        self.assertEqual((new.budget_hold_id.state, new.budget_hold_id.amount_minor), ('reserved', '8000'))
        self.assertEqual(self.budget(monitor)['remaining_minor'], '12000')
        line = self.line_of(monitor, ref)
        self.assertEqual((line.current_task_id, line.generation, line.observed['state']), (new, 2, 'active'))
        # The screen reads this row, so the cancelled purchase must no longer count as incoming stock.
        self.assertEqual(line.observed['inventory'], {'onhand': onhand, 'free': onhand, 'incoming': 0})
        self.assertEqual(self.worker_record(new)._facts()['policy']['supplier_ref'], alternative.id)

    def test_receipt_and_event_record_what_was_replaced(self):
        monitor, ref, old, purchase, alternative = self.ordered_line()
        self.out_of_stock(monitor)
        run, _, receipt = self.replanned(monitor, ref, alternative)
        order = receipt['orders'][0]
        self.assertEqual((order['kind'], order['replaces_task_ref'], order['released_minor']),
                         ('replan', old.public_id, '10000'))
        self.assertEqual(order['cancelled_purchase'], {'purchase_id': purchase.id, 'state': 'cancel'})
        events = self.native['smb.control.event'].search([('kind', '=', 'portfolio.replan_superseded')])
        self.assertEqual(len(events), 1)
        self.assertEqual(events.portfolio_run_id, run)
        self.assertEqual((events.payload['task_ref'], events.payload['reason']), (old.public_id, 'supplier_out_of_stock'))

    def test_the_old_goal_keeps_its_runs_checkpoint_receipt_and_native_purchase(self):
        monitor, ref, old, purchase, alternative = self.ordered_line()
        self.out_of_stock(monitor)
        self.replanned(monitor, ref, alternative)
        self.assertEqual(len(old.run_ids), 1)
        self.assertEqual(old.run_ids.effect_receipt['action'], 'order')
        self.assertEqual(old.purchase_id, purchase)
        self.assertEqual(self.purchase_count(old), 1)

    def test_the_alternative_goal_orders_from_the_chosen_supplier_and_reaches_the_target(self):
        monitor, ref, old, purchase, alternative = self.ordered_line()
        self.out_of_stock(monitor)
        self.replanned(monitor, ref, alternative)
        new = self.line_task(monitor)
        _, _, second = self.order(new)
        self.assertEqual((second.partner_id, second.order_line.price_unit), (alternative, 800))
        self.assertEqual((new.budget_hold_id.state, new.budget_hold_id.amount_minor), ('committed', '8000'))
        self.step(new, 'receive', '10', self.arrive(new, '10'))
        self.assertEqual((new.status, new.reason), ('succeeded', 'stock_target_verified'))
        self.assertEqual(self.native_onhand(), 12)
        self.assertEqual(purchase.state, 'cancel')
        self.assertEqual(self.budget(monitor)['remaining_minor'], '12000')

    def test_replayed_apply_and_recovery_neither_cancel_nor_create_twice(self):
        monitor, ref, old, purchase, alternative = self.ordered_line()
        self.out_of_stock(monitor)
        run, decision, receipt = self.replanned(monitor, ref, alternative)
        self.assertEqual(run._apply(decision), receipt)
        run._recover()
        run._finish('verified', decision)
        self.assertEqual(run.status, 'verified')
        self.assertEqual(len(self.tasks(monitor)), 2)
        self.assertEqual(self.purchase_count(old), 1)
        self.assertEqual(len(self.holds(monitor)), 2)
        self.assertEqual(self.event_kinds('portfolio.replan_superseded'), 1)

    def test_finishing_checks_that_the_old_purchase_is_still_cancelled(self):
        monitor, ref, old, purchase, alternative = self.ordered_line()
        self.out_of_stock(monitor)
        run, decision, _ = self.replanned(monitor, ref, alternative)
        purchase.button_draft()
        with self.assertRaises(ControlError) as caught:
            run._finish('verified', decision)
        self.assertEqual(caught.exception.code, 'portfolio_effect_changed')
        self.assertEqual(run.status, 'running')

    def test_released_value_funds_another_held_line_in_the_same_decision(self):
        second = self.second_environment(2, 'Unit replan second')
        alternative = self.add_option(self.environment, price='200')
        monitor = self.portfolio_monitor([self.policy(), self.policy(second)], shared='12000')
        monitor._enable()
        self.scan(monitor)
        refs = [line.public_id for line in monitor.line_ids.sorted('id')]
        run = self.start_portfolio(monitor)
        first = self.decide(run, self.order_line(refs[0]), self.hold_line(refs[1], 'budget_limited'))
        self.apply(run, first)
        run._finish('verified', first)
        self.order(self.line_task(monitor))
        self.out_of_stock(monitor)
        run = self.start_portfolio(monitor)
        self.assertEqual(['replan' in item for item in run.facts['lines']], [True, False])
        decision = self.decide(run, self.replan_line(refs[0], alternative),
                               self.order_line(refs[1], priority=2))
        self.apply(run, decision)
        self.assertEqual(self.budget(monitor)['remaining_minor'], '0')
        self.assertEqual([hold.state for hold in self.holds(monitor)], ['released', 'reserved', 'reserved'])
        self.assertFalse(self.line_of(monitor, refs[1]).held_reason)
        self.assertEqual(len(self.tasks(monitor)), 3)

    def test_the_previous_supplier_cannot_be_chosen_again(self):
        monitor, ref, task, purchase, _ = self.ordered_line()
        self.out_of_stock(monitor)
        run = self.start_portfolio(monitor)
        decision = self.decide(run, self.replan_line(ref, self.supplier))
        with self.assertRaises(ControlError) as caught:
            self.apply(run, decision)
        self.assertEqual(caught.exception.code, 'allocation_supplier_unavailable')
        self.assert_untouched(monitor, task, purchase)
        self.assertFalse(run.effect_receipt)

    def test_order_on_a_replan_line_and_replan_on_a_plain_line_are_rejected(self):
        monitor, ref, task, purchase, alternative = self.ordered_line()
        self.out_of_stock(monitor)
        run = self.start_portfolio(monitor)
        decision = self.decide(run, self.order_line(ref, alternative.id))
        with self.assertRaises(ControlError) as caught:
            self.apply(run, decision)
        self.assertEqual(caught.exception.code, 'allocation_action_invalid')
        self.assert_untouched(monitor, task, purchase)

    def test_cost_above_the_available_budget_is_rejected_without_cancelling(self):
        monitor, ref, task, purchase, alternative = self.ordered_line(shared='15000', price='1600')
        self.out_of_stock(monitor)
        run = self.start_portfolio(monitor)
        with self.assertRaises(ControlError) as caught:
            self.apply(run, self.decide(run, self.replan_line(ref, alternative)))
        self.assertEqual(caught.exception.code, 'allocation_budget_exceeded')
        self.assert_untouched(monitor, task, purchase)

    def test_a_receipt_after_the_decision_stops_the_cancellation(self):
        monitor, ref, task, purchase, alternative = self.ordered_line()
        self.out_of_stock(monitor)
        run, decision = self.decided_replan(monitor, ref, alternative)
        self.arrive(task, '3')
        with self.assertRaises(ControlError) as caught:
            self.apply(run, decision)
        self.assertEqual(caught.exception.code, 'portfolio_facts_changed')
        self.assert_untouched(monitor, task, purchase)

    def test_the_cancellation_guard_holds_even_without_the_facts_check(self):
        monitor, ref, task, purchase, alternative = self.ordered_line()
        self.out_of_stock(monitor)
        run = self.start_portfolio(monitor)
        self.arrive(task, '3')
        plan = {'orders': [{'line_ref': ref, 'kind': 'replan', 'quantity': 10, 'supplier_id': alternative.id,
            'unit_price_minor': 800, 'cost_minor': 8000, 'priority': 1, 'release_minor': 10000}], 'holds': []}
        with self.assertRaises(ControlError) as caught:
            self.worker_record(run)._create_goals(self.worker_record(monitor), plan)
        self.assertEqual(caught.exception.code, 'replan_not_allowed')
        self.assert_untouched(monitor, task, purchase)

    def test_a_paused_monitor_cannot_cancel_a_purchase(self):
        monitor, ref, task, purchase, alternative = self.ordered_line()
        self.out_of_stock(monitor)
        run, decision = self.decided_replan(monitor, ref, alternative)
        monitor._disable()
        with self.assertRaises(ControlError) as caught:
            self.apply(run, decision)
        self.assertEqual(caught.exception.code, 'monitor_authorization_revoked')
        self.assert_untouched(monitor, task, purchase)

    def test_replan_links_cannot_be_edited_directly(self):
        monitor, ref, old, _, alternative = self.ordered_line()
        self.out_of_stock(monitor)
        self.replanned(monitor, ref, alternative)
        with self.assertRaises(AccessError):
            self.line_task(monitor).write({'replan_attempt': 0})


class TestReplanLimits(ReplanFixture, ReplenishmentCommon):
    def replan_once(self, monitor, ref, old_supplier, new_supplier):
        self.out_of_stock(monitor, old_supplier)
        run, decision, _ = self.replanned(monitor, ref, new_supplier)
        run._finish('verified', decision)
        task = self.line_task(monitor)
        self.order(task)
        return task

    def test_two_replans_are_allowed_and_the_third_is_left_to_the_owner(self):
        monitor, ref, first, _, second_supplier = self.ordered_line(shared='40000')
        third_supplier = self.add_option(self.environment, price='900')
        second = self.replan_once(monitor, ref, self.supplier, second_supplier)
        third = self.replan_once(monitor, ref, second_supplier, third_supplier)
        self.assertEqual((second.replan_attempt, third.replan_attempt), (1, 2))
        self.assertEqual((third.replan_of_id, second.replan_of_id), (second, first))
        self.add_notice(self.environment, third_supplier, 'out_of_stock')
        self.scan(monitor)
        self.assertEqual(self.observed(monitor)['state'], 'portfolio_held')
        self.assertEqual(self.observed(monitor)['replan']['blocker'], 'replan_limit')
        self.assertEqual(self.line_of(monitor, ref).held_reason, 'replan_limit')
        with self.assertRaises(ControlError) as caught:
            self.start_portfolio(monitor)
        self.assertEqual(caught.exception.code, 'portfolio_not_due')
        self.assertEqual(len(self.tasks(monitor)), 3)
        self.assertEqual((third.status, third.purchase_id.sudo().state), ('waiting', 'purchase'))
        self.assertEqual(self.event_kinds('portfolio.replan_superseded'), 2)

    def test_replan_needs_a_free_task_slot(self):
        monitor, ref, task, purchase, alternative = self.ordered_line(max_tasks=1)
        self.out_of_stock(monitor)
        run = self.start_portfolio(monitor)
        self.assertEqual(run.facts['order_slots'], 0)
        with self.assertRaises(ControlError) as caught:
            self.apply(run, self.decide(run, self.replan_line(ref, alternative)))
        self.assertEqual(caught.exception.code, 'allocation_task_limit')
        self.assert_untouched(monitor, task, purchase)
        decision = self.decide(run, self.hold_line(ref, 'task_limit'))
        self.apply(run, decision)
        self.assertEqual(self.line_of(monitor, ref).held_reason, 'task_limit')
        self.assert_untouched(monitor, task, purchase)

    def test_a_model_hold_on_a_replan_line_survives_the_next_scan(self):
        monitor, ref, task, purchase, _ = self.ordered_line(max_tasks=1)
        self.out_of_stock(monitor)
        run = self.start_portfolio(monitor)
        decision = self.decide(run, self.hold_line(ref, 'task_limit'))
        self.apply(run, decision)
        run._finish('verified', decision)
        self.scan(monitor)
        self.assertEqual(self.observed(monitor)['state'], 'portfolio_held')
        self.assertEqual(self.line_of(monitor, ref).held_reason, 'task_limit')
        with self.assertRaises(ControlError) as caught:
            self.start_portfolio(monitor)
        self.assertEqual(caught.exception.code, 'portfolio_decision_not_due')
        self.assert_untouched(monitor, task, purchase)
