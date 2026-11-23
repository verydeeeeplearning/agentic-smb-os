import sys
import unittest
from datetime import datetime
from pathlib import Path

ADDONS = Path(__file__).resolve().parents[2] / 'custom_addons'
sys.path[:0] = [str(ADDONS / name) for name in ('agentic_smb_flow', 'agentic_smb')]
try:
    import agent_question_states
    import flow_decision_states
    from flow_contract import FlowError, catalog, next_step, validate
    from flow_trigger_rules import due_weekly, next_weekly
finally:
    del sys.path[:2]


def step(ref, kind, successor=None, **slots):
    return {'id': ref, 'kind': kind, 'config': slots, 'next': successor}


class FlowContractTest(unittest.TestCase):
    def test_effect_requires_a_matching_decision_on_each_path(self):
        self.assertEqual(len(catalog()), 11)
        rows = [step('read', 'read', 'choose', source='products'),
                dict(step('choose', 'branch', 'confirm'), branch={
                    'when': {'step': 'read', 'field': 'qty', 'op': '<', 'value': 10}, 'then': ['approve'], 'else': []}),
                step('approve', 'decision', 'confirm', role='R1', limit_minor=8000, scope='per_order'),
                step('confirm', 'purchase_confirm', source='read', amount_minor=8000, scope='per_order')]
        definition = {'schema_version': 7, 'catalog': 'flow-steps@1', 'owner_function': 'R5', 'trigger': {'kind': 'button'}, 'steps': rows}
        with self.assertRaises(FlowError) as caught:
            validate(definition)
        self.assertEqual((caught.exception.issue.code, caught.exception.issue.step), ('decision_required', 'confirm'))
        rows[1]['branch']['else'] = ['review']
        rows.append(step('review', 'decision', 'confirm', role='R1', limit_minor=9000, scope='per_order'))
        validated = validate(definition)
        self.assertEqual(next_step(validated['steps'][1], {'read': {'qty': 8}}), 'approve')
        self.assertEqual(next_step(validated['steps'][1], {'read': {'qty': 12}}), 'review')
        rows[-1]['config'].pop('scope')
        with self.assertRaises(FlowError) as caught:
            validate(definition)
        self.assertEqual((caught.exception.issue.step, caught.exception.issue.slot), ('review', 'scope'))

    def test_local_schedule_and_record_transitions(self):
        trigger = {'kind': 'time', 'mode': 'weekly', 'at': '09:00', 'weekdays': [0]}
        now, created = datetime(2026, 11, 23, 0), datetime(2026, 11, 1)
        self.assertEqual(due_weekly(trigger, now, 'Asia/Seoul', created, ()), ['2026-11-23'])
        self.assertEqual(next_weekly(trigger, now, 'Asia/Seoul', created, ['2026-11-23']), datetime(2026, 11, 30, 0))
        self.assertFalse(flow_decision_states.allowed('expired', 'executed'))
        self.assertTrue(flow_decision_states.allowed('auto_approved', 'executed'))
        self.assertTrue(agent_question_states.allowed('answered', 'consumed'))
        self.assertFalse(agent_question_states.allowed('open', 'consumed'))
