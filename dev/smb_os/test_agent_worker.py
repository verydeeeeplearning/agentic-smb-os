import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from langchain_core.messages import HumanMessage

from agent_trace import ReceivedTrace
from i3_worker import FixtureModel, InferenceBudget, build_graph


class TestAgentWorker(unittest.TestCase):
    def test_trace_delivery_failure_replays_only_the_same_event(self):
        with tempfile.TemporaryDirectory() as directory:
            client = Mock()
            client.request.side_effect = [RuntimeError('trace_unavailable'), {'event_ref': 'received'}]
            trace = ReceivedTrace(client, 'test-run', directory)
            with self.assertRaises(RuntimeError):
                trace.emit('model.input', {'messages': ['synthetic']})
            ReceivedTrace(client, 'test-run', directory)
            first, second = client.request.call_args_list
            self.assertEqual(first, second)
            rows = [json.loads(line) for line in (Path(directory) / 'test-run.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[1]['ack'], rows[0]['event_key'])

    def test_denied_budget_never_invokes_model(self):
        client, trace, handler = Mock(), Mock(), Mock()
        client.request.side_effect = RuntimeError('model_budget_exhausted')
        middleware = InferenceBudget(client, {'goal_ref': 'goal', 'run_ref': 'run'}, {'lease_epoch': 1, 'lease_token': 'test-token'}, trace)
        request = SimpleNamespace(messages=[HumanMessage('synthetic')], system_message=None, tools=[])
        with self.assertRaisesRegex(RuntimeError, 'model_budget_exhausted'):
            middleware.wrap_model_call(request, handler)
        handler.assert_not_called()

    def test_unknown_provider_outcome_keeps_the_server_reservation(self):
        client, trace = Mock(), Mock()
        client.request.return_value = {'call_ref': 'reserved-call'}
        middleware = InferenceBudget(client, {'goal_ref': 'goal', 'run_ref': 'run'}, {'lease_epoch': 1, 'lease_token': 'test-token'}, trace)
        request = SimpleNamespace(messages=[HumanMessage('synthetic')], system_message=None, tools=[])
        with self.assertRaises(TimeoutError):
            middleware.wrap_model_call(request, Mock(side_effect=TimeoutError()))
        self.assertEqual(client.request.call_args.args, ('sdk/calls', 'reserved-call', 'unknown'))
        self.assertIsNone(trace.active_call)

    def test_oversize_input_stops_before_any_request(self):
        client, trace, handler = Mock(), Mock(), Mock()
        middleware = InferenceBudget(client, {}, {}, trace)
        request = SimpleNamespace(messages=[HumanMessage('x' * 9000)], system_message=None, tools=[])
        with self.assertRaisesRegex(RuntimeError, 'model_input_limit'):
            middleware.wrap_model_call(request, handler)
        client.request.assert_not_called()
        client.call.assert_not_called()
        handler.assert_not_called()

    def test_a_larger_input_cap_can_be_given_and_the_default_is_unchanged(self):
        client, trace = Mock(), Mock()
        client.request.return_value = {'call_ref': 'reserved-call'}
        run = {'goal_ref': 'goal', 'run_ref': 'run'}
        request = SimpleNamespace(messages=[HumanMessage('x' * 9000)], system_message=None, tools=[])
        answer = SimpleNamespace(usage_metadata={'input_tokens': 5, 'output_tokens': 1}, response_metadata={'id': 'r'}, id='r')
        handler = Mock(return_value=SimpleNamespace(result=[answer]))
        InferenceBudget(client, run, {}, trace, max_bytes=12000).wrap_model_call(request, handler)
        handler.assert_called_once()
        with self.assertRaisesRegex(RuntimeError, 'model_input_limit'):
            InferenceBudget(client, run, {}, trace).wrap_model_call(request, Mock())

    def test_model_wait_only_marks_missing_data_when_retrieval_is_empty(self):
        class WaitModel(FixtureModel):
            def _generate(self, *args, **kwargs):
                result = super()._generate(*args, **kwargs)
                for call in result.generations[0].message.tool_calls:
                    if call['name'] == 'KnowledgeDecision':
                        call['args']['action'] = 'wait'
                return result

        for empty in (False, True):
            with self.subTest(empty=empty):
                current = {'goal_ref': 'goal', 'amount_minor': '10000', 'revision': 1, 'status': 'active',
                    'deployment_snapshot_ref': 'snapshot', 'snapshot_hash': 'hash', 'runtime_thread_id': 'thread',
                    'operations': [], 'budget': {}, 'agent': {'budget': {}}}
                client, trace = Mock(), Mock()
                client.call.return_value = current

                def request(namespace, reference, action, *args):
                    if namespace == 'sdk/knowledge' and action == 'search':
                        return {'status': 'no_results' if empty else 'ok', 'hits': [] if empty else [
                            {'hit_ref': 'hit', 'text': '합성 요청 기준 금액은 10,000원입니다.'}]}
                    if namespace == 'sdk/knowledge' and action == 'wait':
                        current['status'] = 'waiting'
                    return {'call_ref': 'call', 'evidence_ref': 'policy'}

                client.request.side_effect = request
                nodes = [{'id': key, 'kind': kind, 'config': config} for key, kind, config in (
                    ('start', 'start', {}), ('manual', 'knowledge', {}), ('plan', 'agent', {'instruction': '합성 시험'}),
                    ('apply', 'action', {}), ('check', 'verify', {}), ('end', 'end', {}))]
                goal = dict(current, asset={'artifact_hash': 'artifact', 'knowledge_snapshot_ref': 'knowledge',
                    'manifest': {'definition': {'nodes': nodes, 'edges': [
                        {'from': a['id'], 'to': b['id']} for a, b in zip(nodes, nodes[1:])]}}})
                graph = build_graph(client, goal, {'goal_ref': 'goal', 'run_ref': 'run'}, {}, trace,
                    WaitModel(amount='10000', goal_revision=1, goal_evidence='snapshot', policy_evidence='policy'), None)
                result = graph.invoke({'messages': [HumanMessage('합성 시험')]})['result']
                self.assertFalse(result['verified'])
                self.assertEqual(result['goal_status'], 'waiting' if empty else 'active')
                waits = [call for call in client.request.call_args_list if call.args[:3] == ('sdk/knowledge', 'goal', 'wait')]
                self.assertEqual(len(waits), int(empty))
                client.run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
