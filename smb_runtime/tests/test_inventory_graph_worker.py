"""Official SDK graph integration with an explicitly simulated model and local fake transport."""

import json
from contextlib import nullcontext
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver

from smb_runtime.agent_trace import ReceivedTrace
from smb_runtime.inventory_graph_worker import build_graph, execute_graph
from smb_runtime.replenishment_worker import SERIALIZER


class StudioFixtureModel(BaseChatModel):
    current_protocol: bool = False

    @property
    def _llm_type(self):
        return 'explicit-studio-unit-fixture'

    def bind_tools(self, tools, **kwargs):
        from langchain_core.utils.function_calling import convert_to_openai_tool
        return self.bind(tools=[convert_to_openai_tool(selected) for selected in tools], **kwargs)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        value = {'task_ref': 'task', 'facts_hash': 'a' * 64, 'action': 'order', 'quantity': '10',
                 'arrival_ref': None, 'summary': 'Unit fixture only; no real model or supplier called.', 'evidence_refs': ['task', 'environment']}
        name = 'ReplenishmentDecision'
        if self.current_protocol:
            name = 'ReplenishmentChoice'
            value = {key: value[key] for key in ('action', 'quantity', 'arrival_ref', 'summary')}
        response = AIMessage(content='', tool_calls=[{'name': name, 'args': value,
            'id': 'fixture-tool', 'type': 'tool_call'}], id='fixture-response',
            response_metadata={'id': 'fixture-response', 'model_name': self._llm_type},
            usage_metadata={'input_tokens': 200, 'output_tokens': 60, 'total_tokens': 260})
        return ChatResult(generations=[ChatGeneration(message=response)])


def fixture_graph():
    # Reverse the two reads deliberately: execution must follow edges, not a hardcoded read order.
    nodes = [
        {'id': 'begin', 'kind': 'start', 'config': {'target_qty': '12', 'budget_minor': '20000'}},
        {'id': 'rules', 'kind': 'read', 'config': {'tool_key': 'read_replenishment_policy'}},
        {'id': 'stock', 'kind': 'read', 'config': {'tool_key': 'read_replenishment_inventory'}},
        {'id': 'planner', 'kind': 'agent', 'config': {'instruction': 'A GUI-configured instruction visible to the model.'}},
        {'id': 'apply', 'kind': 'action', 'config': {'tool_key': 'apply_replenishment_decision'}},
        {'id': 'check', 'kind': 'verify', 'config': {'evaluator': 'native_stock_target@1'}},
        {'id': 'finish', 'kind': 'end', 'config': {}},
    ]
    ports = {'start': 'next', 'read': 'success', 'agent': 'proposed', 'action': 'result', 'verify': 'checked'}
    return {'schema_version': 3, 'workflow_type': 'inventory_replenishment', 'nodes': nodes,
            'edges': [{'from': a['id'], 'port': ports[a['kind']], 'to': b['id']} for a, b in zip(nodes, nodes[1:])],
            'layout': {node['id']: {'x': index * 200, 'y': 50} for index, node in enumerate(nodes)}}


class FixtureClient:
    def __init__(self):
        self.events, self.calls, self.applies = [], [], []
        self.trace_requests, self.trace_keys, self.logs = [], {}, []
        self.effects, self.finishes, self.unresolved_calls = 0, 0, 0
        self.receipt = {'task_ref': 'task', 'goal_status': 'waiting', 'effect': {'purchase_id': 1}}
        facts = {'task_ref': 'task', 'environment_ref': 'environment', 'goal_thread_ref': 'goal-thread',
                 'inventory': {'onhand': 2, 'free': 2, 'incoming': 0, 'target': 12, 'new_order_qty': 10},
                 'purchase': {'id': None, 'outstanding_qty': 0}, 'arrivals': [],
                 'policy': {'authorized': True, 'unit_price_minor': '1000', 'max_purchase_minor': '20000'},
                 'boundary': {'mode': 'unit_fixture'}, 'workflow_asset': {'version_ref': 'version', 'definition': fixture_graph()}}
        self.run = {'run_ref': 'run', 'task_ref': 'task', 'thread_ref': 'thread', 'facts_hash': 'a' * 64,
                    'facts': facts, 'profile': {'model': 'explicit-unit-fixture', 'max_output_tokens': 1000},
                    'status': 'running', 'effect_receipt': None, 'result': None,
                    'budget': {'calls': 0, 'unresolved_calls': 0}}

    def api(self, kind, reference, action, body=None, key=None):
        if kind == 'runs' and action == 'read':
            self.run['budget'] = {'calls': self.calls.count('reserved'), 'unresolved_calls': self.unresolved_calls}
            return self.run
        if kind == 'runs' and action == 'apply':
            self.applies.append(body['decision'])
            if not self.run['effect_receipt']:
                self.effects += 1
                self.run.update(effect_receipt=self.receipt, result=body['decision'])
            elif self.run['result'] != body['decision']:
                raise RuntimeError('idempotency_conflict')
            return self.receipt
        if kind == 'runs' and action == 'finish':
            self.finishes += 1
            self.run.update(status=body['status'], result=body['result'])
            return self.run
        if kind == 'tasks' and action == 'read':
            return {'task_ref': 'task', 'status': 'waiting', 'inventory': dict(self.run['facts']['inventory'], incoming=10),
                    'purchase': {'id': 1, 'outstanding_qty': 10}, 'boundary': {'mode': 'unit_fixture'}}
        raise AssertionError((kind, action))

    def request(self, namespace, reference, action, body=None, key=None):
        if action == 'event':
            self.trace_requests.append((key, body))
            if key in self.trace_keys:
                original, response = self.trace_keys[key]
                if original != body:
                    raise RuntimeError('idempotency_conflict')
                return response
            self.events.append(body)
            response = {'event_ref': str(uuid4())}
            self.trace_keys[key] = (body, response)
            return response
        if action == 'reserve':
            self.calls.append('reserved')
            return {'call_ref': 'fixture-call'}
        if action == 'settle':
            self.calls.append(body)
            return {'status': 'settled'}
        raise AssertionError((namespace, action))

    def call(self, *_args, **_kwargs):
        return self.run

    def log(self, event, **values):
        self.logs.append((event, values))


class ProcessExit(BaseException):
    """Represent a stopped worker without executing the product Exception handler."""


class FaultTrace(ReceivedTrace):
    def __init__(self, *args, node, **kwargs):
        super().__init__(*args, **kwargs)
        self.node = node

    def emit(self, kind, payload, **kwargs):
        super().emit(kind, payload, **kwargs)
        if payload.get('phase') == 'workflow.node.end' and payload.get('node_ref') == self.node:
            self.node = None
            raise ProcessExit()


class InventoryGraphTests(unittest.TestCase):
    def test_current_graph_checkpoints_and_applies_only_the_model_fields(self):
        client = FixtureClient()
        client.run['decision_protocol'] = 2
        with tempfile.TemporaryDirectory() as directory:
            trace = ReceivedTrace(client, 'run', Path(directory))
            graph = build_graph(client, client.run, trace, InMemorySaver(serde=SERIALIZER), model=StudioFixtureModel(current_protocol=True))
            config = {'configurable': {'thread_id': 'thread'}, 'callbacks': [trace]}
            state = graph.invoke({'evidence': {}}, config, durability='sync')
            choice = state['structured_response']
            self.assertEqual(set(choice), {'action', 'quantity', 'arrival_ref', 'summary'})
            self.assertEqual(client.applies, [choice])
            self.assertEqual(graph.get_state(config).values['structured_response'], choice)
            (model_input,) = [event['payload'] for event in client.events if event['kind'] == 'model.input']
            self.assertNotIn('Copy task_ref', model_input['messages'][0][0]['content'])

    def test_edges_instruction_tools_and_checkpoint_are_connected(self):
        client = FixtureClient()
        with tempfile.TemporaryDirectory() as directory:
            trace = ReceivedTrace(client, 'run', Path(directory))
            graph = build_graph(client, client.run, trace, InMemorySaver(serde=SERIALIZER), model=StudioFixtureModel())
            config = {'configurable': {'thread_id': 'thread'}, 'callbacks': [trace]}
            result = graph.invoke({'evidence': {}}, config, durability='sync')
            ends = [e['payload']['node_ref'] for e in client.events if e['kind'] == 'checkpoint'
                    and e['payload'].get('phase') == 'workflow.node.end']
            self.assertEqual(ends, ['begin', 'rules', 'stock', 'planner', 'apply', 'check', 'finish'])
            starts = [e['payload']['name'] for e in client.events if e['kind'] == 'tool.start']
            self.assertEqual(starts, ['read_replenishment_policy', 'read_replenishment_inventory', 'apply_replenishment_decision'])
            inputs = [e['payload'] for e in client.events if e['kind'] == 'model.input']
            self.assertEqual(len(inputs), 1)
            self.assertIn('GUI-configured instruction', json.dumps(inputs[0]))
            self.assertIn('max_purchase_minor', json.dumps(inputs[0]))
            self.assertEqual(len(client.applies), 1)
            self.assertEqual(result['structured_response']['quantity'], '10')
            self.assertFalse(result['verification']['stock_target_met'])
            self.assertEqual(graph.get_state(config).values['receipt'], client.receipt)

    def test_trace_random_keys_and_explicit_stable_acknowledgement(self):
        client = FixtureClient()
        with tempfile.TemporaryDirectory() as directory:
            trace = ReceivedTrace(client, 'run', Path(directory))
            payload = {'phase': 'same normal callback'}
            trace.emit('checkpoint', payload)
            trace.emit('checkpoint', payload)
            self.assertNotEqual(client.trace_requests[0][0], client.trace_requests[1][0])
            stable_key = str(uuid4())
            trace.emit('checkpoint', payload, event_key=stable_key)
            trace.emit('checkpoint', payload, event_key=stable_key)
            self.assertEqual(len(client.events), 3)
            records = [json.loads(line) for line in trace.path.read_text(encoding='utf-8').splitlines()]
            acknowledgements = [record['event_ref'] for record in records if record.get('ack') == stable_key]
            self.assertEqual(len(acknowledgements), 2)
            self.assertEqual(acknowledgements[0], acknowledgements[1])
            with self.assertRaisesRegex(RuntimeError, 'idempotency_conflict'):
                trace.emit('checkpoint', {'phase': 'changed'}, event_key=stable_key)

    def test_restart_before_parent_decision_and_after_action_preserves_publish_order(self):
        for fault_node, prior_model_calls in [('stock', 0), ('planner', 1), ('apply', 1)]:
            with self.subTest(fault_node=fault_node), tempfile.TemporaryDirectory() as directory:
                client, saver = FixtureClient(), InMemorySaver(serde=SERIALIZER)
                trace = FaultTrace(client, 'run', Path(directory), node=fault_node)
                graph = build_graph(client, client.run, trace, saver, model=StudioFixtureModel())
                config = {'configurable': {'thread_id': 'thread'}, 'callbacks': [trace]}
                with self.assertRaises(ProcessExit):
                    graph.invoke({'evidence': {}}, config, durability='sync')
                self.assertEqual(sum(event['kind'] == 'model.output' for event in client.events), prior_model_calls)
                if fault_node != 'apply':
                    self.assertNotIn('structured_response', graph.get_state(config).values)
                current = client.api('runs', 'run', 'read')
                with patch('smb_runtime.inventory_graph_worker.psycopg.connect', return_value=nullcontext()), \
                        patch('smb_runtime.inventory_graph_worker.PostgresSaver', return_value=saver), \
                        patch('smb_runtime.replenishment_worker.trace_directory', return_value=Path(directory)), \
                        patch('smb_runtime.replenishment_worker.configured_model', return_value=StudioFixtureModel()):
                    self.assertTrue(execute_graph(client, current, resume=True))
                ends = [event['payload']['node_ref'] for event in client.events if event['kind'] == 'checkpoint'
                        and event['payload'].get('phase') == 'workflow.node.end']
                self.assertEqual(ends, ['begin', 'rules', 'stock', 'planner', 'apply', 'check', 'finish'])
                self.assertEqual(sum(event['kind'] == 'model.output' for event in client.events), 1)
                self.assertEqual(client.effects, 1)
                self.assertEqual(client.finishes, 1)
                self.assertEqual(client.run['status'], 'verified')
                completion = next(event['payload'] for event in client.events
                                  if event['payload'].get('phase') == 'workflow.completed')
                self.assertTrue(completion['checkpoint_resumed'])
                self.assertEqual(completion['model_calls_during_execution'], 1 - prior_model_calls)
                records = [json.loads(line) for line in trace.path.read_text(encoding='utf-8').splitlines()]
                repeated_ends = [record for record in records if record.get('payload', {}).get('phase') == 'workflow.node.end'
                                 and record['payload']['node_ref'] == fault_node]
                self.assertEqual(len(repeated_ends), 2)
                self.assertEqual(repeated_ends[0]['event_key'], repeated_ends[1]['event_key'])

    def test_restart_with_unresolved_usage_never_replays_model_or_action(self):
        client, saver = FixtureClient(), InMemorySaver(serde=SERIALIZER)
        with tempfile.TemporaryDirectory() as directory:
            trace = FaultTrace(client, 'run', Path(directory), node='stock')
            graph = build_graph(client, client.run, trace, saver, model=StudioFixtureModel())
            with self.assertRaises(ProcessExit):
                graph.invoke({'evidence': {}}, {'configurable': {'thread_id': 'thread'}, 'callbacks': [trace]}, durability='sync')
            client.unresolved_calls = 1
            current = client.api('runs', 'run', 'read')
            with patch('smb_runtime.inventory_graph_worker.psycopg.connect', return_value=nullcontext()), \
                    patch('smb_runtime.inventory_graph_worker.PostgresSaver', return_value=saver), \
                    patch('smb_runtime.replenishment_worker.trace_directory', return_value=Path(directory)), \
                    patch('smb_runtime.replenishment_worker.configured_model') as model:
                self.assertFalse(execute_graph(client, current, resume=True))
            model.assert_not_called()
            self.assertEqual(client.calls, [])
            self.assertEqual(client.applies, [])
            self.assertEqual(client.finishes, 0)


if __name__ == '__main__':
    unittest.main()
