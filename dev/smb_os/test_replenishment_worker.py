import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from pydantic import ValidationError

from i2_worker import ControlClient
from replenishment_schema import ReplenishmentDecision
from replenishment_worker import ReplenishmentClient
import replenishment_worker


class ReplenishmentWorkerTests(unittest.TestCase):
    def test_failed_correction_is_not_reported_as_an_unknown_effect(self):
        client = unittest.mock.Mock()
        run = {'run_ref': 'r', 'thread_ref': 'thread', 'status': 'running', 'effect_receipt': None,
               'profile': {'model': 'test-model', 'max_output_tokens': 1000}}
        client.api.return_value = run
        with patch.object(replenishment_worker, 'ReceivedTrace'), patch.object(replenishment_worker.psycopg, 'connect'), patch.object(replenishment_worker, 'PostgresSaver'), patch.object(replenishment_worker, 'ChatOpenAI'), patch.object(replenishment_worker, 'load_model_key', return_value='test-key'), patch.object(replenishment_worker, 'create_agent') as agent, patch.object(replenishment_worker, 'repair_budget_decision', side_effect=RuntimeError('replenishment_step_failed')):
            agent.return_value.stream.side_effect = RuntimeError('purchase_budget_exhausted')
            with self.assertRaisesRegex(RuntimeError, '^replenishment_step_failed$'):
                replenishment_worker.execute(client, {'task_ref': 't', 'goal_thread_ref': 'g'}, run=run)
        self.assertNotIn('replenishment.reconciliation_unavailable', [call.args[0] for call in client.log.call_args_list])

    def test_budget_rejection_allows_one_settled_correction_and_preserves_unknown_usage(self):
        client = unittest.mock.Mock()
        run = {'run_ref': 'r', 'facts': {'task_ref': 't'}, 'facts_hash': 'a' * 64,
               'effect_receipt': None, 'budget': {'unresolved_calls': 0, 'calls': 3, 'max_calls': 4}}
        client.api.return_value = run
        with patch.object(replenishment_worker, 'execute') as execute, patch.object(replenishment_worker, 'ReceivedTrace'), patch.object(replenishment_worker, 'source_versions', return_value={}):
            self.assertFalse(replenishment_worker.repair_budget_decision(client, run, RuntimeError('replenishment_facts_changed')))
            self.assertTrue(replenishment_worker.repair_budget_decision(client, run, RuntimeError('purchase_budget_exhausted')))
            self.assertEqual(execute.call_count, 1)
            self.assertIs(execute.call_args.kwargs['run'], run)
            self.assertIn('action MUST be "fail"', execute.call_args.kwargs['correction'])
            run['budget']['calls'] = 4
            self.assertFalse(replenishment_worker.repair_budget_decision(client, run, RuntimeError('purchase_budget_exhausted')))
            run['budget'].update(calls=3, unresolved_calls=1)
            self.assertFalse(replenishment_worker.repair_budget_decision(client, run, RuntimeError('purchase_budget_exhausted')))
            self.assertEqual(execute.call_count, 1)

    def test_safe_checkpoint_recovery_applies_once_without_a_model(self):
        decision = {'task_ref': 't'}
        run = {'run_ref': 'r', 'task_ref': 't', 'thread_ref': 'thread', 'effect_receipt': None,
               'budget': {'unresolved_calls': 0}, 'result': None}
        checkpoint = SimpleNamespace(checkpoint={'channel_values': {'structured_response': decision}}, config={'configurable': {'checkpoint_id': 'c'}})
        client = unittest.mock.Mock()
        client.api.return_value = {'effect_receipt': {'action': 'fail'}, 'status': 'verified'}
        def invoke_tool(function):
            return SimpleNamespace(invoke=lambda *_args, **_kwargs: SimpleNamespace(content=json.dumps(function())))

        with patch.object(replenishment_worker.psycopg, 'connect'), patch.object(replenishment_worker, 'PostgresSaver') as saver, patch.object(replenishment_worker, 'ChatOpenAI') as model:
            saver.return_value.get_tuple.return_value = checkpoint
            # Trace callbacks are omitted here; the real-model run checks received callback content.
            trace = unittest.mock.Mock(spec=['emit'])
            with patch.object(replenishment_worker, 'ReceivedTrace', return_value=trace):
                with patch.object(replenishment_worker, 'tool', side_effect=invoke_tool):
                    self.assertTrue(replenishment_worker.recover(client, run))
            self.assertEqual([call.args[2] for call in client.api.call_args_list], ['apply', 'recover'])
            model.assert_not_called()
            run['budget']['unresolved_calls'] = 1
            client.reset_mock()
            self.assertFalse(replenishment_worker.recover(client, run))
            client.api.assert_not_called()

    def test_terminal_goal_recovers_its_committed_active_run_before_exiting(self):
        task = {'task_ref': 't', 'status': 'succeeded', 'active_run': {'effect_receipt': {'action': 'receive'}}, 'reason': 'target_reached'}
        with patch('sys.argv', ['worker', '--task', 't']), patch.object(replenishment_worker.Path, 'read_text', return_value='{"url":"http://127.0.0.1:8069"}'), patch.object(replenishment_worker, 'ReplenishmentClient') as client_type, patch.object(replenishment_worker, 'recover') as recover:
            client_type.return_value.api.return_value = task
            replenishment_worker.main()
            recover.assert_called_once_with(client_type.return_value, task['active_run'])

    def test_shared_inference_routes_cannot_dispatch_legacy_synthetic_effects(self):
        client = ReplenishmentClient({})
        client.current_run = 'run'
        with patch.object(ControlClient, 'request', return_value={}) as request:
            client.request('sdk/runs', 'run', 'event', {'kind': 'checkpoint'}, 'key')
            self.assertEqual(request.call_args.args[:3], ('replenishment/runs', 'run', 'event'))
            client.request('sdk/calls', 'call', 'settle', {'input_tokens': 12})
            self.assertEqual(request.call_args.args[3], {'input_tokens': 12, 'call_ref': 'call'})
            client.call('worker', 'task', 'renew')
            self.assertEqual(request.call_args.args[:3], ('replenishment/runs', 'run', 'read'))
        with self.assertRaises(RuntimeError):
            client.request('executor/operations', 'operation', 'dispatch')

    def test_quantity_and_action_schema_and_stable_checkpoint_type(self):
        value = {'task_ref': 't', 'facts_hash': 'a' * 64, 'action': 'order', 'quantity': '10', 'arrival_ref': None,
                 'summary': '가상 매장 재고 2개와 목표 12개를 확인해 10개 발주를 제안합니다.', 'evidence_refs': ['t', 'e']}
        self.assertEqual(ReplenishmentDecision(**value).quantity, '10')
        self.assertEqual(ReplenishmentDecision.__module__, 'replenishment_schema')
        for change in ({'quantity': 10}, {'quantity': '-1'}, {'quantity': '1.5'}, {'action': 'pay_supplier'}, {'target_url': 'https://example.com'}):
            with self.assertRaises(ValidationError):
                ReplenishmentDecision(**dict(value, **change))


if __name__ == '__main__':
    unittest.main()
