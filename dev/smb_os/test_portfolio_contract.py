"""Pure shared-budget rules: no Odoo, model, database or network access."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'custom_addons/agentic_smb_replenishment'))

import portfolio_contract as contract
from platform_contract import LIMITS

MAX_UNIT_PRICE = LIMITS['replenishment.max_unit_price_minor']


class RemainingBudgetTests(unittest.TestCase):
    def test_only_reserved_and_committed_holds_use_the_shared_budget(self):
        holds = [('reserved', 4000), ('committed', 3000), ('released', 9999)]
        self.assertEqual(contract.outstanding(holds), 7000)
        self.assertEqual(contract.remaining(10000, holds), 3000)

    def test_empty_ledger_leaves_the_whole_budget(self):
        self.assertEqual(contract.remaining(10000, []), 10000)

    def test_unknown_state_or_negative_amount_is_rejected(self):
        for holds in ([('pending', 1)], [('reserved', -1)], [('reserved', True)], [('reserved', '5')]):
            with self.assertRaises(ValueError):
                contract.outstanding(holds)

    def test_can_reserve_accepts_exact_remainder_and_rejects_one_more(self):
        holds = [('reserved', 4000)]
        self.assertTrue(contract.can_reserve(10000, holds, 6000))
        self.assertFalse(contract.can_reserve(10000, holds, 6001))

    def test_can_reserve_rejects_zero_negative_and_disabled_budget(self):
        self.assertFalse(contract.can_reserve(10000, [], 0))
        self.assertFalse(contract.can_reserve(10000, [], -5))
        self.assertFalse(contract.can_reserve(0, [], 1))

    def test_overcommitted_ledger_never_allows_another_reservation(self):
        self.assertFalse(contract.can_reserve(5000, [('committed', 6000)], 1))


class ReservationAmountTests(unittest.TestCase):
    def test_amount_is_the_needed_value_limited_by_the_task_cap(self):
        self.assertEqual(contract.reservation_amount(10, 1000, 20000), 10000)
        self.assertEqual(contract.reservation_amount(10, 1000, 6000), 6000)

    def test_nonpositive_inputs_are_rejected(self):
        for values in ((0, 1000, 5000), (5, 0, 5000), (5, 1000, 0), (-1, 1000, 5000)):
            with self.assertRaises(ValueError):
                contract.reservation_amount(*values)

    def test_non_integer_inputs_are_rejected(self):
        for values in ((True, 1000, 5000), (5.5, 1000, 5000), ('5', 1000, 5000)):
            with self.assertRaises(ValueError):
                contract.reservation_amount(*values)


class CommitAmountTests(unittest.TestCase):
    def test_total_equal_to_the_reservation_keeps_the_amount(self):
        self.assertEqual(contract.commit_amount(10000, 10000, 0), 10000)

    def test_smaller_total_shrinks_the_hold_without_needing_remainder(self):
        self.assertEqual(contract.commit_amount(10000, 7000, 0), 7000)

    def test_larger_total_uses_only_the_remaining_budget(self):
        self.assertEqual(contract.commit_amount(10000, 11000, 1000), 11000)

    def test_larger_total_above_the_remainder_is_rejected(self):
        with self.assertRaises(ValueError) as caught:
            contract.commit_amount(10000, 11001, 1000)
        self.assertEqual(str(caught.exception), 'shared_budget_exhausted')

    def test_nonpositive_total_is_rejected(self):
        for total in (0, -1):
            with self.assertRaises(ValueError):
                contract.commit_amount(10000, total, 10000)


class TransitionTests(unittest.TestCase):
    def test_allowed_transitions(self):
        for old, new in (('reserved', 'committed'), ('reserved', 'released'), ('committed', 'released')):
            contract.check_transition(old, new)

    def test_every_other_transition_is_rejected(self):
        allowed = {('reserved', 'committed'), ('reserved', 'released'), ('committed', 'released')}
        for old in contract.HOLD_STATES:
            for new in contract.HOLD_STATES:
                if (old, new) in allowed:
                    continue
                with self.assertRaises(ValueError) as caught:
                    contract.check_transition(old, new)
                self.assertEqual(str(caught.exception), 'invalid_budget_transition')

    def test_unknown_state_is_rejected(self):
        with self.assertRaises(ValueError):
            contract.check_transition('reserved', 'spent')


class TerminalSettlementTests(unittest.TestCase):
    def test_unused_reservation_is_released(self):
        self.assertEqual(contract.settle_on_terminal('reserved', None, 0), 'released')

    def test_cancelled_purchase_without_receipt_releases_the_commitment(self):
        self.assertEqual(contract.settle_on_terminal('committed', 'cancel', 0), 'released')

    def test_cancelled_purchase_with_a_receipt_keeps_the_commitment(self):
        self.assertIsNone(contract.settle_on_terminal('committed', 'cancel', 4))

    def test_live_or_finished_purchase_keeps_the_commitment(self):
        for state in ('purchase', 'done'):
            self.assertIsNone(contract.settle_on_terminal('committed', state, 10))
            self.assertIsNone(contract.settle_on_terminal('committed', state, 0))

    def test_released_hold_is_never_changed_again(self):
        self.assertIsNone(contract.settle_on_terminal('released', 'cancel', 0))


class SupplierOptionTests(unittest.TestCase):
    def test_valid_option_is_accepted(self):
        contract.check_option(1000, 3, MAX_UNIT_PRICE)
        contract.check_option(MAX_UNIT_PRICE, 60, MAX_UNIT_PRICE)

    def test_price_and_lead_time_limits_are_enforced(self):
        for price, days in ((0, 3), (-1, 3), (1000001, 3), (True, 3), ('1000', 3), (1000.5, 3),
                            (1000, 0), (1000, 61), (1000, -1), (1000, True), (1000, '3'), (1000, None)):
            with self.assertRaises(ValueError) as caught:
                contract.check_option(price, days, MAX_UNIT_PRICE)
            self.assertEqual(str(caught.exception), 'invalid_supplier_option')


class SupplyNoticeTests(unittest.TestCase):
    def test_each_kind_has_its_own_delay_rule(self):
        contract.validate_notice('out_of_stock', None)
        contract.validate_notice('restored', None)
        contract.validate_notice('delayed', 1)
        contract.validate_notice('delayed', 90)

    def test_invalid_notice_shapes_are_rejected(self):
        for kind, days in (('delayed', None), ('delayed', 0), ('delayed', 91), ('delayed', True), ('delayed', '3'),
                           ('out_of_stock', 3), ('restored', 1), ('arrived', None), (None, None), ('delayed', 2.5)):
            with self.assertRaises(ValueError) as caught:
                contract.validate_notice(kind, days)
            self.assertEqual(str(caught.exception), 'invalid_supply_notice')

    def test_supplier_without_notices_is_available(self):
        self.assertEqual(contract.supplier_status([]), ('available', None))

    def test_latest_notice_decides_the_status(self):
        self.assertEqual(contract.supplier_status([('out_of_stock', None)]), ('out_of_stock', None))
        self.assertEqual(contract.supplier_status([('out_of_stock', None), ('restored', None)]), ('available', None))
        self.assertEqual(contract.supplier_status([('delayed', 3), ('restored', None)]), ('available', None))
        self.assertEqual(contract.supplier_status([('out_of_stock', None), ('delayed', 5)]), ('delayed', 5))
        self.assertEqual(contract.supplier_status([('delayed', 5), ('out_of_stock', None)]), ('out_of_stock', None))

    def test_status_rejects_an_unknown_notice_kind(self):
        with self.assertRaises(ValueError):
            contract.supplier_status([('arrived', None)])


class SelectableTests(unittest.TestCase):
    def test_available_supplier_is_selectable_and_out_of_stock_is_not(self):
        self.assertTrue(contract.selectable('available'))
        self.assertFalse(contract.selectable('out_of_stock'))

    def test_delay_is_selectable_only_within_the_tolerance(self):
        self.assertFalse(contract.selectable('delayed', 1))
        self.assertTrue(contract.selectable('delayed', 3, 3))
        self.assertFalse(contract.selectable('delayed', 4, 3))

    def test_unknown_status_is_rejected(self):
        with self.assertRaises(ValueError):
            contract.selectable('closed')


def pick(ref, supplier=1, *, qty='10', priority=1):
    return {'line_ref': ref, 'action': 'order', 'quantity': qty, 'supplier_id': supplier,
            'priority': priority, 'hold_reason': None}


def hold(ref, reason='budget_limited'):
    return {'line_ref': ref, 'action': 'hold', 'quantity': '0', 'supplier_id': None,
            'priority': None, 'hold_reason': reason}


def line(ref, *, needed=10, cap=20000, candidates=None):
    return {'line_ref': ref, 'needed_qty': needed, 'line_cap': cap,
            'candidates': candidates if candidates is not None else [
                {'supplier_id': 1, 'unit_price_minor': 1000, 'selectable': True}]}


class AllocationTests(unittest.TestCase):
    def check(self, lines, decisions, *, budget=30000, slots=10):
        return contract.validate_allocation(lines, decisions, budget, slots)

    def reject(self, code, lines, decisions, **kwargs):
        with self.assertRaises(ValueError) as caught:
            self.check(lines, decisions, **kwargs)
        self.assertEqual(str(caught.exception), code)

    def test_valid_orders_are_returned_by_priority_with_their_cost(self):
        lines = [line('a'), line('b', candidates=[{'supplier_id': 2, 'unit_price_minor': 800, 'selectable': True}])]
        result = self.check(lines, [pick('a', 1, priority=2), pick('b', 2, priority=1)])
        self.assertEqual([item['line_ref'] for item in result['orders']], ['b', 'a'])
        self.assertEqual(result['orders'][0], {'line_ref': 'b', 'quantity': 10, 'supplier_id': 2,
                                               'unit_price_minor': 800, 'cost_minor': 8000, 'priority': 1,
                                               'kind': 'order', 'release_minor': 0})
        self.assertEqual(result['holds'], [])

    def test_every_pending_line_must_appear_exactly_once(self):
        lines = [line('a'), line('b')]
        self.reject('allocation_lines_mismatch', lines, [pick('a')])
        self.reject('allocation_lines_mismatch', lines, [pick('a'), pick('a', priority=2), pick('b', priority=3)])
        self.reject('allocation_lines_mismatch', lines, [pick('a'), pick('c', priority=2)])

    def test_decision_lines_need_the_exact_shape(self):
        extra = dict(pick('a'), note='x')
        missing = {k: v for k, v in pick('a').items() if k != 'priority'}
        for bad in (extra, missing, 'a', None, dict(pick('a'), action='pay')):
            self.reject('allocation_invalid_line', [line('a')], [bad])

    def test_order_quantity_must_equal_the_whole_need(self):
        self.reject('allocation_quantity_mismatch', [line('a')], [pick('a', qty='9')])
        self.reject('allocation_quantity_mismatch', [line('a')], [pick('a', qty='11')])
        for bad in ('0', '-1', '1.5', 10, 'x', '010'):
            self.reject('allocation_invalid_line', [line('a')], [pick('a', qty=bad)])

    def test_supplier_must_be_a_selectable_candidate(self):
        lines = [line('a', candidates=[{'supplier_id': 1, 'unit_price_minor': 1000, 'selectable': True},
                                       {'supplier_id': 2, 'unit_price_minor': 900, 'selectable': False}])]
        self.reject('allocation_supplier_unavailable', lines, [pick('a', 2)])
        self.reject('allocation_supplier_unavailable', lines, [pick('a', 99)])
        self.reject('allocation_supplier_unavailable', lines, [pick('a', None)])
        self.check(lines, [pick('a', 1)])

    def test_cost_is_limited_by_the_line_cap_and_the_remaining_budget(self):
        self.reject('allocation_line_budget_exceeded', [line('a', cap=9999)], [pick('a')])
        self.check([line('a', cap=10000)], [pick('a')])
        lines = [line('a'), line('b')]
        self.reject('allocation_budget_exceeded', lines, [pick('a'), pick('b', priority=2)], budget=19999)
        self.check(lines, [pick('a'), pick('b', priority=2)], budget=20000)

    def test_priorities_must_be_one_to_n_without_gaps_or_repeats(self):
        lines = [line('a'), line('b')]
        for first, second in ((1, 1), (2, 3), (0, 1), (1, None), (True, 2), ('1', 2)):
            self.reject('allocation_priority_invalid', lines,
                        [pick('a', priority=first), pick('b', priority=second)])

    def test_order_count_is_limited_by_the_free_task_slots(self):
        lines = [line('a'), line('b')]
        self.reject('allocation_task_limit', lines, [pick('a'), pick('b', priority=2)], slots=1)
        self.check(lines, [pick('a'), hold('b', 'task_limit')], slots=1)

    def test_hold_needs_a_known_reason_and_no_order_fields(self):
        for bad in (hold('a', 'because'), hold('a', None), dict(hold('a'), quantity='3'),
                    dict(hold('a'), supplier_id=1), dict(hold('a'), priority=1)):
            self.reject('allocation_invalid_line', [line('a')], [bad])
        self.reject('allocation_invalid_line', [line('a')], [dict(pick('a'), hold_reason='budget_limited')])

    def test_budget_limited_hold_is_true_only_when_the_rest_cannot_pay(self):
        lines = [line('a'), line('b')]
        self.check(lines, [pick('a'), hold('b')], budget=15000)
        self.reject('allocation_hold_unjustified', lines, [pick('a'), hold('b')], budget=20000)

    def test_hold_for_no_supplier_is_true_only_without_a_selectable_candidate(self):
        none = [{'supplier_id': 1, 'unit_price_minor': 1000, 'selectable': False}]
        self.check([line('a', candidates=none)], [hold('a', 'no_available_supplier')])
        self.check([line('a', candidates=[])], [hold('a', 'no_available_supplier')])
        self.reject('allocation_hold_unjustified', [line('a')], [hold('a', 'no_available_supplier')])

    def test_hold_for_line_cap_is_true_only_when_every_selectable_candidate_exceeds_it(self):
        self.check([line('a', cap=9999)], [hold('a', 'line_cap_exceeded')])
        self.reject('allocation_hold_unjustified', [line('a', cap=10000)], [hold('a', 'line_cap_exceeded')])
        none = [{'supplier_id': 1, 'unit_price_minor': 1000, 'selectable': False}]
        self.reject('allocation_hold_unjustified', [line('a', cap=1, candidates=none)], [hold('a', 'line_cap_exceeded')])

    def test_hold_for_task_limit_is_true_only_when_all_slots_are_used(self):
        lines = [line('a'), line('b')]
        self.check(lines, [pick('a'), hold('b', 'task_limit')], slots=1)
        self.reject('allocation_hold_unjustified', lines, [pick('a'), hold('b', 'task_limit')], slots=2)

    def test_cheapest_selectable_candidate_decides_a_budget_hold(self):
        cheap = [{'supplier_id': 1, 'unit_price_minor': 1000, 'selectable': True},
                 {'supplier_id': 2, 'unit_price_minor': 500, 'selectable': True}]
        lines = [line('a'), line('b', candidates=cheap)]
        # 15000 remains after a; b costs 5000 at the cheaper supplier, so holding it is unjustified.
        self.reject('allocation_hold_unjustified', lines, [pick('a'), hold('b')], budget=20000)

    def test_empty_inputs_and_bad_budget_arguments_are_rejected(self):
        self.reject('allocation_lines_mismatch', [], [])
        for budget, slots in ((-1, 1), (True, 1), ('5', 1), (5, -1), (5, True)):
            with self.assertRaises(ValueError):
                contract.validate_allocation([line('a')], [pick('a')], budget, slots)


class ReplanTriggerTests(unittest.TestCase):
    def test_a_cancelled_purchase_always_needs_another_plan(self):
        for status, usable in (('available', True), ('out_of_stock', False), ('delayed', False)):
            self.assertEqual(contract.replan_trigger(status, usable, 'cancel'), 'purchase_cancelled')
        self.assertEqual(contract.replan_trigger('available', True, 'cancel', goal_failed=True), 'purchase_cancelled')

    def test_a_failed_goal_needs_another_plan_even_when_the_supplier_is_available(self):
        self.assertEqual(contract.replan_trigger('available', True, 'purchase', goal_failed=True), 'goal_failed')
        self.assertEqual(contract.replan_trigger('out_of_stock', False, None, goal_failed=True), 'goal_failed')

    def test_out_of_stock_supplier_triggers_with_or_without_a_purchase(self):
        self.assertEqual(contract.replan_trigger('out_of_stock', False, 'purchase'), 'supplier_out_of_stock')
        self.assertEqual(contract.replan_trigger('out_of_stock', False, None), 'supplier_out_of_stock')

    def test_delay_triggers_only_when_it_is_not_tolerated(self):
        self.assertEqual(contract.replan_trigger('delayed', False, 'purchase'), 'supplier_delayed')
        self.assertIsNone(contract.replan_trigger('delayed', True, 'purchase'))

    def test_available_supplier_with_an_open_purchase_needs_no_new_plan(self):
        for state in (None, 'purchase', 'done'):
            self.assertIsNone(contract.replan_trigger('available', True, state))

    def test_invalid_inputs_are_rejected(self):
        with self.assertRaises(ValueError) as caught:
            contract.replan_trigger('closed', False, 'purchase')
        self.assertEqual(str(caught.exception), 'invalid_supplier_status')
        for usable, state in (('yes', 'purchase'), (1, 'purchase'), (True, 'paid'), (True, 5)):
            with self.assertRaises(ValueError) as caught:
                contract.replan_trigger('available', usable, state)
            self.assertEqual(str(caught.exception), 'invalid_replan_input')


class ReplanBlockerTests(unittest.TestCase):
    def blocker(self, **changes):
        values = dict(purchase_state='purchase', ordered_qty=10, received_qty=0, arrivals=0, incoming_qty=10, replans_done=0)
        values.update(changes)
        return contract.replan_blocker(**values)

    def test_open_purchase_without_any_receipt_may_be_cancelled(self):
        self.assertIsNone(self.blocker())

    def test_goal_without_a_purchase_or_with_a_cancelled_one_may_be_replanned(self):
        self.assertIsNone(self.blocker(purchase_state=None, ordered_qty=0, incoming_qty=0))
        self.assertIsNone(self.blocker(purchase_state='cancel', incoming_qty=0))

    def test_any_received_quantity_or_delivery_evidence_blocks_cancellation(self):
        self.assertEqual(self.blocker(received_qty=1), 'receipts_exist')
        self.assertEqual(self.blocker(arrivals=1), 'receipts_exist')
        self.assertEqual(self.blocker(purchase_state='cancel', received_qty=3, incoming_qty=0), 'receipts_exist')

    def test_only_open_or_cancelled_purchases_are_handled(self):
        for state in ('draft', 'sent', 'to approve', 'done'):
            self.assertEqual(self.blocker(purchase_state=state), 'purchase_not_open')

    def test_incoming_stock_must_be_exactly_this_purchase(self):
        self.assertEqual(self.blocker(incoming_qty=12), 'incoming_mismatch')
        self.assertEqual(self.blocker(incoming_qty=8), 'incoming_mismatch')
        self.assertEqual(self.blocker(purchase_state='cancel', incoming_qty=3), 'incoming_mismatch')
        self.assertEqual(self.blocker(purchase_state=None, ordered_qty=0, incoming_qty=5), 'incoming_mismatch')

    def test_the_third_replan_is_refused(self):
        self.assertEqual(contract.MAX_REPLANS, 2)
        self.assertIsNone(self.blocker(replans_done=1))
        self.assertEqual(self.blocker(replans_done=2), 'replan_limit')
        self.assertEqual(self.blocker(replans_done=3), 'replan_limit')

    def test_safety_blockers_win_over_the_replan_limit(self):
        self.assertEqual(self.blocker(received_qty=2, replans_done=2), 'receipts_exist')

    def test_every_blocker_maps_to_an_allowed_hold_reason(self):
        self.assertEqual(set(contract.BLOCKER_HOLD), {'receipts_exist', 'purchase_not_open', 'incoming_mismatch', 'replan_limit'})
        self.assertLessEqual(set(contract.BLOCKER_HOLD.values()), set(contract.HOLD_REASONS))
        self.assertEqual(contract.BLOCKER_HOLD['replan_limit'], 'replan_limit')
        self.assertEqual(contract.BLOCKER_HOLD['receipts_exist'], 'owner_review')

    def test_invalid_numbers_are_rejected(self):
        for changes in ({'ordered_qty': -1}, {'received_qty': True}, {'arrivals': '0'}, {'incoming_qty': 1.5},
                        {'replans_done': -1}, {'received_qty': 11}, {'purchase_state': 'paid'}):
            with self.assertRaises(ValueError) as caught:
                self.blocker(**changes)
            self.assertEqual(str(caught.exception), 'invalid_replan_input')


def replan(ref, supplier=2, *, qty='10', priority=1):
    return dict(pick(ref, supplier, qty=qty, priority=priority), action='replan')


def replan_line(ref, *, needed=10, cap=20000, release=10000, blocker=None, candidates=None):
    options = candidates if candidates is not None else [{'supplier_id': 2, 'unit_price_minor': 800, 'selectable': True}]
    return dict(line(ref, needed=needed, cap=cap, candidates=options),
                replan={'blocker': blocker, 'release_minor': release})


class ReplanAllocationTests(unittest.TestCase):
    def check(self, lines, decisions, *, budget=30000, slots=10):
        return contract.validate_allocation(lines, decisions, budget, slots)

    def reject(self, code, lines, decisions, **kwargs):
        with self.assertRaises(ValueError) as caught:
            self.check(lines, decisions, **kwargs)
        self.assertEqual(str(caught.exception), code)

    def test_replan_is_returned_as_an_order_that_carries_the_value_it_releases(self):
        result = self.check([replan_line('a')], [replan('a', 2)], budget=0)
        self.assertEqual(result['orders'], [{'line_ref': 'a', 'quantity': 10, 'supplier_id': 2, 'unit_price_minor': 800,
            'cost_minor': 8000, 'priority': 1, 'kind': 'replan', 'release_minor': 10000}])

    def test_released_value_joins_the_budget_only_for_lines_that_are_replanned(self):
        lines = [replan_line('a', release=10000), line('b')]
        self.check(lines, [replan('a', 2), pick('b', priority=2)], budget=8000)
        self.reject('allocation_budget_exceeded', lines, [replan('a', 2), pick('b', priority=2)], budget=7999)
        # Holding the replan line keeps its old purchase, so nothing is released for the others.
        self.check(lines, [hold('a', 'budget_limited'), pick('b')], budget=15000)
        self.reject('allocation_hold_unjustified', lines, [hold('a', 'budget_limited'), pick('b')], budget=18000)

    def test_replan_and_order_actions_are_not_interchangeable(self):
        self.reject('allocation_action_invalid', [replan_line('a')], [pick('a', 2)])
        self.reject('allocation_action_invalid', [line('a')], [replan('a', 1)])

    def test_replan_has_the_same_shape_as_an_order(self):
        for bad in (dict(replan('a'), quantity='0'), dict(replan('a'), hold_reason='budget_limited'),
                    dict(replan('a'), note='x')):
            self.reject('allocation_invalid_line', [replan_line('a')], [bad])

    def test_replan_needs_the_whole_need_and_a_selectable_other_supplier(self):
        self.reject('allocation_quantity_mismatch', [replan_line('a')], [replan('a', 2, qty='9')])
        self.reject('allocation_supplier_unavailable', [replan_line('a')], [replan('a', 1)])
        unusable = [{'supplier_id': 2, 'unit_price_minor': 800, 'selectable': False}]
        self.reject('allocation_supplier_unavailable', [replan_line('a', candidates=unusable)], [replan('a', 2)])
        self.reject('allocation_line_budget_exceeded', [replan_line('a', cap=7999)], [replan('a', 2)])

    def test_replan_uses_a_free_task_slot_like_any_order(self):
        lines = [replan_line('a'), line('b')]
        self.reject('allocation_task_limit', lines, [replan('a', 2), pick('b', priority=2)], slots=1)
        self.check(lines, [replan('a', 2), hold('b', 'task_limit')], slots=1)

    def test_a_blocked_replan_line_cannot_be_replanned(self):
        self.reject('allocation_replan_blocked', [replan_line('a', blocker='receipts_exist')], [replan('a', 2)])

    def test_a_blocked_replan_line_can_only_be_held_for_its_own_reason(self):
        receipts = [replan_line('a', blocker='receipts_exist')]
        self.check(receipts, [hold('a', 'owner_review')])
        self.reject('allocation_hold_unjustified', receipts, [hold('a', 'budget_limited')])
        self.reject('allocation_hold_unjustified', receipts, [hold('a', 'replan_limit')])
        limit = [replan_line('a', blocker='replan_limit')]
        self.check(limit, [hold('a', 'replan_limit')])
        self.reject('allocation_hold_unjustified', limit, [hold('a', 'owner_review')])

    def test_blocker_holds_are_unjustified_without_a_blocker(self):
        self.reject('allocation_hold_unjustified', [line('a')], [hold('a', 'owner_review')])
        self.reject('allocation_hold_unjustified', [replan_line('a')], [hold('a', 'replan_limit')])
        self.reject('allocation_hold_unjustified', [replan_line('a')], [hold('a', 'owner_review')])

    def test_replan_line_without_a_selectable_alternative_is_held_truthfully(self):
        unusable = [{'supplier_id': 2, 'unit_price_minor': 800, 'selectable': False}]
        self.check([replan_line('a', candidates=unusable)], [hold('a', 'no_available_supplier')])
        self.check([replan_line('a', candidates=[])], [hold('a', 'no_available_supplier')])
        self.reject('allocation_hold_unjustified', [replan_line('a')], [hold('a', 'no_available_supplier')])

    def test_malformed_replan_facts_are_rejected(self):
        for bad in ({'blocker': 'unknown', 'release_minor': 1}, {'blocker': None, 'release_minor': -1},
                    {'blocker': None, 'release_minor': True}, {'blocker': None}, 'x'):
            with self.assertRaises(ValueError) as caught:
                self.check([dict(line('a'), replan=bad)], [hold('a', 'no_available_supplier')])
            self.assertEqual(str(caught.exception), 'invalid_replan_input')


class ContractIsolationTests(unittest.TestCase):
    def test_module_imports_only_the_standard_library(self):
        import ast
        source = Path(contract.__file__).read_text(encoding='utf-8')
        modules = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                modules.update(item.name.split('.')[0] for item in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules.add(node.module.split('.')[0])
        self.assertLessEqual(modules, set(sys.stdlib_module_names))


if __name__ == '__main__':
    unittest.main()
