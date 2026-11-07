"""Authority and lifecycle limits of portfolio decisions and replans; every model message is a unit stub."""

from odoo.addons.agentic_smb.models.control_record import ControlError

from .common import ReplenishmentCommon
from .test_portfolio_replan import ReplanFixture

RUN = 'smb.replenishment.portfolio.run'


class TestPortfolioDisplay(ReplanFixture, ReplenishmentCommon):
    """What the monitor screen shows is computed from the stored records, never from a second copy."""

    def test_run_counts_and_summary_come_from_the_stored_decision_and_receipt(self):
        monitor, refs, _ = self.three()
        run = self.start_portfolio(monitor)
        decision = self.decide(run, self.order_line(refs[0]), self.order_line(refs[1], priority=2), self.hold_line(refs[2]),
                               summary='가상 매장의 세 상품 중 두 개만 예산 안에서 발주합니다.')
        self.apply(run, decision)
        self.assertEqual((run.order_count, run.replan_count, run.hold_count), (2, 0, 1))
        self.assertEqual(run.decision_summary, '가상 매장의 세 상품 중 두 개만 예산 안에서 발주합니다.')
        self.assertEqual(monitor.portfolio_run_ids, run)

    def test_a_running_decision_shows_no_counts_yet(self):
        monitor, refs, _ = self.three()
        run = self.start_portfolio(monitor)
        self.assertEqual((run.order_count, run.replan_count, run.hold_count, run.decision_summary), (0, 0, 0, ''))

    def test_line_columns_show_the_priority_supplier_and_hold_reason_of_the_stored_goal(self):
        monitor, refs, _ = self.three()
        run = self.start_portfolio(monitor)
        self.apply(run, self.decide(run, self.order_line(refs[1]), self.order_line(refs[0], priority=2),
                                    self.hold_line(refs[2], 'budget_limited')))
        first, second, third = (self.line_of(monitor, ref) for ref in refs)
        self.assertEqual((second.current_priority, first.current_priority), (1, 2))
        self.assertEqual((first.current_supplier_id, second.current_supplier_id), (self.supplier, self.supplier))
        self.assertEqual((first.current_replan_attempt, second.current_replan_attempt), (0, 0))
        self.assertEqual((third.held_reason, third.state, third.current_priority), ('budget_limited', 'portfolio_held', 0))

    def test_task_history_keeps_the_replaced_goal_beside_its_replacement(self):
        monitor, ref, old, purchase, alternative = self.ordered_line()
        self.out_of_stock(monitor)
        run, _, _ = self.replanned(monitor, ref, alternative)
        new = self.line_task(monitor)
        self.assertEqual(monitor.task_ids.sorted('id'), old | new)
        self.assertEqual((old.status, old.reason, new.replan_of_id, new.replan_attempt), ('cancelled', 'superseded_by_replan', old, 1))
        self.assertEqual((old.budget_hold_id.released_reason, old.budget_hold_id.released_reason_label),
                         ('superseded_by_replan', '대안 계획으로 교체'))
        self.assertEqual(new.budget_hold_id.released_reason_label, '')
        line = self.line_of(monitor, ref)
        self.assertEqual((line.current_replan_attempt, line.current_supplier_id, line.current_priority), (1, alternative, 1))
        self.assertEqual((run.order_count, run.replan_count, run.hold_count), (0, 1, 0))
        payload = new._as_payload()
        self.assertEqual((payload['replan_of_task_ref'], payload['replan_attempt']), (old.public_id, 1))
        self.assertEqual((old._as_payload()['replan_of_task_ref'], old._as_payload()['replan_attempt']), (None, 0))


class TestPortfolioAuthority(ReplanFixture, ReplenishmentCommon):
    def runs(self, monitor):
        return self.native[RUN].search_count([('monitor_id', '=', monitor.id)])

    def test_a_paused_monitor_neither_classifies_nor_starts_a_replan(self):
        monitor, ref, task, purchase, _ = self.ordered_line()
        self.scan(monitor)
        self.assertEqual(self.observed(monitor)['state'], 'waiting')
        self.add_notice(self.environment, self.supplier, 'out_of_stock')
        monitor._disable()
        self.scan(monitor)
        self.assertEqual(self.observed(monitor)['state'], 'waiting')
        before = self.runs(monitor)
        with self.assertRaises(ControlError) as caught:
            self.start_portfolio(monitor)
        self.assertEqual(caught.exception.code, 'monitor_authorization_revoked')
        self.assertEqual(self.runs(monitor), before)
        self.assert_untouched(monitor, task, purchase)

    def test_resuming_lets_the_same_decision_replan_exactly_once(self):
        monitor, ref, old, purchase, alternative = self.ordered_line()
        self.out_of_stock(monitor)
        run, decision = self.decided_replan(monitor, ref, alternative)
        # The trace is recorded once, outside the block that rolls back, so the same decision can be applied later.
        self.trace_portfolio(run, decision)
        monitor._disable()
        with self.assertRaises(ControlError) as caught:
            run._apply(decision)
        self.assertEqual(caught.exception.code, 'monitor_authorization_revoked')
        self.assert_untouched(monitor, old, purchase)
        monitor._enable()
        receipt = run._apply(decision)
        self.assertEqual((purchase.state, old.reason), ('cancel', 'superseded_by_replan'))
        self.assertEqual(run._apply(decision), receipt)
        self.assertEqual(len(self.tasks(monitor)), 2)
        self.assertEqual(self.event_kinds('portfolio.replan_superseded'), 1)

    def test_a_deactivated_owner_cannot_have_a_purchase_cancelled(self):
        monitor, ref, task, purchase, alternative = self.ordered_line()
        self.out_of_stock(monitor)
        run, decision = self.decided_replan(monitor, ref, alternative)
        self.owner.sudo().write({'active': False})
        with self.assertRaises(ControlError) as caught:
            self.apply(run, decision)
        self.assertEqual(caught.exception.code, 'monitor_authorization_revoked')
        self.assert_untouched(monitor, task, purchase)

    def test_a_goal_the_owner_stopped_is_not_replanned(self):
        monitor, ref, task, purchase, _ = self.ordered_line()
        task.with_user(self.owner).action_cancel()
        self.add_notice(self.environment, self.supplier, 'out_of_stock')
        self.scan(monitor)
        self.assertEqual(self.observed(monitor)['state'], 'cancelled')
        self.assertNotIn('replan', self.observed(monitor))

    def test_a_goal_that_failed_for_another_reason_is_not_replanned(self):
        monitor, ref, task, purchase, _ = self.ordered_line()
        task._set({'status': 'failed', 'reason': 'deadline_passed', 'active_key': False})
        self.add_notice(self.environment, self.supplier, 'out_of_stock')
        self.scan(monitor)
        self.assertEqual(self.observed(monitor)['state'], 'failed')
        self.assertNotIn('replan', self.observed(monitor))
        with self.assertRaises(ControlError) as caught:
            self.start_portfolio(monitor)
        self.assertEqual(caught.exception.code, 'portfolio_not_due')

    def test_a_decision_in_progress_blocks_a_second_one_for_the_same_monitor(self):
        monitor, ref, task, purchase, alternative = self.ordered_line()
        self.out_of_stock(monitor)
        self.start_portfolio(monitor)
        with self.assertRaises(ControlError) as caught:
            self.start_portfolio(monitor)
        self.assertEqual(caught.exception.code, 'portfolio_run_in_progress')
        self.assert_untouched(monitor, task, purchase)
