"""The states of an effect request and the only table that says which change may follow which. No Odoo is needed."""

import itertools
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'custom_addons/agentic_smb'))

import pack_effect_states as states  # noqa: E402


class TableTest(unittest.TestCase):
    def test_every_state_has_a_row_and_every_target_is_a_state(self):
        self.assertEqual(set(states.TRANSITIONS), set(states.STATES))
        for state, row in states.TRANSITIONS.items():
            for event, target in row.items():
                with self.subTest(state=state, event=event):
                    self.assertIn(target, states.STATES)
                    self.assertIn(event, states.EVENTS)

    def test_a_finished_state_allows_no_event(self):
        self.assertEqual(states.TERMINAL, {'declined', 'withdrawn', 'expired', 'confirmed', 'rejected'})
        for state in states.TERMINAL:
            self.assertEqual(states.TRANSITIONS[state], {}, state)

    def test_every_other_state_can_still_move(self):
        for state in set(states.STATES) - states.TERMINAL:
            self.assertTrue(states.TRANSITIONS[state], state)

    def test_everything_starts_pending_and_every_state_can_be_reached_from_there(self):
        self.assertEqual(states.INITIAL, 'pending')
        reached, frontier = {states.INITIAL}, [states.INITIAL]
        while frontier:
            for target in states.TRANSITIONS[frontier.pop()].values():
                if target not in reached:
                    reached.add(target)
                    frontier.append(target)
        self.assertEqual(reached, set(states.STATES))

    def test_a_send_can_only_follow_an_approval(self):
        sources = {state for state, row in states.TRANSITIONS.items() if row.get('authorize')}
        self.assertEqual(sources, {'approved'})
        self.assertEqual(states.TRANSITIONS['approved']['authorize'], 'dispatched')
        into_dispatched = {(state, event) for state, row in states.TRANSITIONS.items() for event, target in row.items() if target == 'dispatched'}
        self.assertEqual(into_dispatched, {('approved', 'authorize')})

    def test_an_approval_can_only_follow_a_request(self):
        into_approved = {(state, event) for state, row in states.TRANSITIONS.items() for event, target in row.items() if target == 'approved'}
        self.assertEqual(into_approved, {('pending', 'approve')})

    def test_a_result_can_only_follow_a_send(self):
        for result in ('confirmed', 'rejected'):
            sources = {state for state, row in states.TRANSITIONS.items() for target in row.values() if target == result}
            self.assertEqual(sources, {'dispatched', 'unknown'}, result)

    def test_once_a_send_was_authorized_it_can_no_longer_be_withdrawn_or_expire(self):
        for state in ('dispatched', 'unknown'):
            for event in ('withdraw', 'expire', 'decline', 'approve'):
                self.assertFalse(states.can(state, event), (state, event))


class MoveTest(unittest.TestCase):
    def test_a_listed_move_gives_the_next_state(self):
        self.assertEqual(states.next_state('pending', 'approve'), 'approved')
        self.assertEqual(states.next_state('dispatched', 'lose'), 'unknown')
        self.assertEqual(states.next_state('unknown', 'confirm'), 'confirmed')

    def test_every_pair_not_in_the_table_is_refused_with_one_code(self):
        for state, event in itertools.product(states.STATES, states.EVENTS):
            with self.subTest(state=state, event=event):
                if event in states.TRANSITIONS[state]:
                    self.assertTrue(states.can(state, event))
                    self.assertEqual(states.next_state(state, event), states.TRANSITIONS[state][event])
                else:
                    self.assertFalse(states.can(state, event))
                    with self.assertRaises(states.EffectStateError) as caught:
                        states.next_state(state, event)
                    self.assertEqual(caught.exception.code, 'effect_transition_invalid')

    def test_an_unknown_state_or_event_is_refused_the_same_way(self):
        for state, event in (('sent', 'approve'), ('pending', 'send')):
            self.assertFalse(states.can(state, event))
            with self.assertRaises(states.EffectStateError):
                states.next_state(state, event)

    def test_the_selection_list_for_the_database_follows_the_table(self):
        self.assertEqual([key for key, _label in states.SELECTION], list(states.STATES))
        self.assertTrue(all(label for _key, label in states.SELECTION))


if __name__ == '__main__':
    unittest.main()
