"""Actual installed graph routing/checkpoint tests with explicit model and ERP doubles."""

import copy
from contextlib import nullcontext
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from langgraph.checkpoint.memory import InMemorySaver
from pydantic import ValidationError

from smb_runtime.agent_trace import ReceivedTrace
from smb_runtime.inventory_graph_worker import build_graph, execute_graph
from inventory_control_contract import evaluate_predicate, template, wait_port
from smb_runtime.inventory_authoring import InventoryGraphProposal, InventoryGraphProposalV1
from smb_runtime.replenishment_worker import SERIALIZER, execute
from .test_inventory_graph_worker import FixtureClient, StudioFixtureModel, FaultTrace, ProcessExit
from .test_inventory_authoring import AuthoringFixtureClient
from smb_runtime.authoring_worker import AuthoringFixture, execute_request


class ControlModel(StudioFixtureModel):
    action: str = 'order'

    def _generate(self, *args, **kwargs):
        result = super()._generate(*args, **kwargs)
        decision = result.generations[0].message.tool_calls[0]['args']
        decision.update(action=self.action, quantity='10' if self.action == 'order' else '0')
        return result


class ControlClient(FixtureClient):
    def __init__(self, action='order'):
        super().__init__()
        self.parks = 0
        self.park_receipt = None
        self.receipt['goal_status'] = {'complete': 'succeeded', 'fail': 'failed'}.get(action, 'waiting')
        self.run['facts']['workflow_asset']['definition'] = template()
        self.run['facts']['policy'].update(deadline_passed=False)
        self.run['facts']['purchase']['state'] = None
        self.run['workflow_control'] = {'cursor': 'start', 'epoch': 0, 'timer_count': 0}
        if action == 'complete':
            self.run['facts']['inventory'].update(free=12, onhand=12, new_order_qty=0)
        elif action == 'fail':
            self.run['facts']['policy']['unit_price_minor'] = '3000'

    def api(self, kind, reference, action, body=None, key=None):
        if kind == 'runs' and action == 'park':
            if self.park_receipt is None:
                self.parks += 1
                self.park_receipt = {'port': wait_port(self.receipt['goal_status'], 0, 3), 'epoch': 1,
                    'timer_count': 0, 'next_check_at': '2026-11-07T00:00:30Z', 'state': 'scheduled',
                    'resume_node_ref': 'inventory'}
            return copy.deepcopy(self.park_receipt)
        result = super().api(kind, reference, action, body, key)
        if kind == 'tasks' and action == 'read':
            result['status'] = self.receipt['goal_status']
        return result


class InventoryControlTests(unittest.TestCase):
    def test_three_actual_selected_paths_and_typed_model_context(self):
        for action, agent, ports in [('order', 'execute_agent', ['shortage', 'within', 'ready']),
                                      ('complete', 'complete_agent', ['sufficient']),
                                      ('fail', 'budget_fail_agent', ['shortage', 'exceeded'])]:
            with self.subTest(action=action), tempfile.TemporaryDirectory() as directory:
                client = ControlClient(action)
                trace = ReceivedTrace(client, 'run', Path(directory))
                graph = build_graph(client, client.run, trace, InMemorySaver(serde=SERIALIZER), model=ControlModel(action=action))
                state = graph.invoke({'evidence': {}}, {'configurable': {'thread_id': action}, 'callbacks': [trace]}, durability='sync')
                ends = [e['payload'] for e in client.events if e['payload'].get('phase') == 'workflow.node.end']
                self.assertEqual([e['node_ref'] for e in ends if e['node_kind'] == 'agent'], [agent])
                self.assertEqual([e['output']['port'] for e in ends if e['node_kind'] == 'condition'], ports)
                self.assertEqual(len([e for e in client.events if e['kind'] == 'model.output']), 1)
                self.assertEqual(state['structured_response']['action'], action)
                self.assertEqual(client.effects, 1)
                self.assertEqual(client.parks, 1)
                self.assertEqual(any(e['node_ref'] == 'end' for e in ends), action != 'order')
                actual_input = next(e['payload'] for e in client.events if e['kind'] == 'model.input')
                user, = [json.loads(message['content']) for batch in actual_input['messages'] for message in batch
                         if message['role'] in ('human', 'user')]
                self.assertEqual(list(branch['port'] for branch in user['selected_branches'].values()), ports)
                self.assertEqual(user['workflow_control'], client.run['workflow_control'])

    def test_checkpoint_after_park_replays_same_receipt_without_model_or_effect(self):
        client, saver = ControlClient(), InMemorySaver(serde=SERIALIZER)
        with tempfile.TemporaryDirectory() as directory:
            trace = FaultTrace(client, 'run', Path(directory), node='wait')
            config = {'configurable': {'thread_id': 'park-recovery'}, 'callbacks': [trace]}
            graph = build_graph(client, client.run, trace, saver, model=ControlModel())
            with self.assertRaises(ProcessExit):
                graph.invoke({'evidence': {}}, config, durability='sync')
            recovered = build_graph(client, client.run, trace, saver, model=ControlModel())
            state = recovered.invoke(None, config, durability='sync')
            self.assertEqual(state['control'], client.park_receipt)
            self.assertEqual(client.parks, 1)
            self.assertEqual(client.effects, 1)
            self.assertEqual(client.calls.count('reserved'), 1)

    def test_next_segment_starts_from_fresh_reads_and_skips_start(self):
        client = ControlClient('complete')
        client.run['workflow_control'].update(cursor='inventory', epoch=2, timer_count=1)
        with tempfile.TemporaryDirectory() as directory:
            trace = ReceivedTrace(client, 'run', Path(directory))
            graph = build_graph(client, client.run, trace, InMemorySaver(), model=ControlModel(action='complete'))
            graph.invoke({'evidence': {}}, {'configurable': {'thread_id': 'new-facts'}, 'callbacks': [trace]})
            first = next(e['payload'] for e in client.events if e['payload'].get('phase') == 'workflow.node.start')
            self.assertEqual(first['node_ref'], 'inventory')
            self.assertEqual(first['workflow_control']['epoch'], 2)

    def test_observation_admission_never_constructs_a_model(self):
        client = Mock()
        client.api.return_value = {'kind': 'observation', 'observation': {'state': 'event_wait'}, 'task': {}}
        with patch('smb_runtime.replenishment_worker.source_versions', return_value={}), patch('smb_runtime.inventory_graph_worker.execute_graph') as graph:
            self.assertFalse(execute(client, {'task_ref': 'task', 'facts_hash': 'a' * 64}))
        graph.assert_not_called()

    def test_same_timer_replays_key_and_next_timer_has_a_new_key_with_same_facts(self):
        client = Mock()
        client.api.return_value = {'kind': 'observation', 'observation': {'state': 'scheduled'}, 'task': {}}
        task = {'task_ref': 'task', 'facts_hash': 'a' * 64, 'workflow_control':
                {'cursor': 'inventory', 'timer_count': 1, 'next_check_at': '2026-11-07T00:00:30Z'}}
        with patch('smb_runtime.replenishment_worker.source_versions', return_value={}):
            execute(client, task)
            execute(client, task)
            task['workflow_control'].update(timer_count=2, next_check_at='2026-11-07T00:01:00Z')
            execute(client, task)
        keys = [call.args[4] for call in client.api.call_args_list]
        self.assertEqual(keys[0], keys[1])
        self.assertNotEqual(keys[1], keys[2])

    def test_restart_after_admission_without_checkpoint_only_if_no_model_started(self):
        client, saver = ControlClient(), InMemorySaver(serde=SERIALIZER)
        with tempfile.TemporaryDirectory() as directory, \
                patch('smb_runtime.inventory_graph_worker.psycopg.connect', return_value=nullcontext()), \
                patch('smb_runtime.inventory_graph_worker.PostgresSaver', return_value=saver), \
                patch('smb_runtime.replenishment_worker.trace_directory', return_value=Path(directory)), \
                patch('smb_runtime.replenishment_worker.configured_model', return_value=ControlModel()):
            self.assertTrue(execute_graph(client, client.run, resume=True))
        self.assertEqual(client.calls.count('reserved'), 1)
        self.assertEqual(client.effects, 1)
        self.assertTrue(any(e['payload'].get('phase') == 'workflow.empty_admission_recovered' for e in client.events))

    def test_conditions_and_repeat_boundary_keep_incoming_separate(self):
        facts = ControlClient().run['facts']
        facts['inventory']['free'] = 12
        facts['purchase'].update(state='purchase', outstanding_qty=10)
        self.assertEqual(evaluate_predicate('stock_shortage', facts)['port'], 'shortage')
        self.assertEqual(evaluate_predicate('delivery_waiting', facts)['port'], 'waiting')
        facts['arrivals'] = [{'arrival_ref': 'independent', 'status': 'pending'}]
        self.assertEqual(evaluate_predicate('delivery_waiting', facts)['port'], 'ready')
        self.assertEqual(wait_port('waiting', 3, 3), 'exhausted')
        self.assertEqual(wait_port('succeeded', 3, 3), 'done')

    def test_authoring_profile_union_preserves_legacy_schema(self):
        proposal = {'kind': 'inventory_graph', 'outcome': 'ready', 'definition': template(), 'explanation': 'Explicit fixture.'}
        self.assertEqual(InventoryGraphProposal.model_validate(proposal).model_dump(by_alias=True), proposal)
        with self.assertRaises(ValidationError):
            InventoryGraphProposalV1.model_validate(proposal)
        proposal['definition']['nodes'][-2]['config']['max_rechecks'] = True
        with self.assertRaises(ValidationError):
            InventoryGraphProposal.model_validate(proposal)

    def test_profile_two_authoring_uses_same_tool_and_applies_control_graph(self):
        client = AuthoringFixtureClient()
        client.record['profile'].update(version='inventory-authoring-luna-2', max_input_bytes=40000)
        original = client.request

        def request(namespace, reference, action, *args, **kwargs):
            result = original(namespace, reference, action, *args, **kwargs)
            if action == 'rules':
                result['template'] = template()
            return result

        client.request = request
        with tempfile.TemporaryDirectory() as directory:
            execute_request(client, client.record['request_ref'], mode='stub', model=AuthoringFixture(),
                            checkpointer=InMemorySaver(), trace_directory=Path(directory))
        self.assertEqual(client.record['status'], 'succeeded')
        self.assertEqual(client.patch['candidate']['schema_version'], 4)
        self.assertEqual(len(client.patch['candidate']['nodes']), 13)
        self.assertEqual(client.revisions, 2)


if __name__ == '__main__':
    unittest.main()
