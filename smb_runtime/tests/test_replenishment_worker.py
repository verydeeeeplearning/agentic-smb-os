import hashlib
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from pydantic import ValidationError

from smb_runtime.control_client import ControlClient
from smb_runtime.replenishment_schema import ReplenishmentDecision
from smb_runtime import replenishment_schema
from smb_runtime.replenishment_worker import ReplenishmentClient
from smb_runtime import replenishment_worker


class ReplenishmentWorkerTests(unittest.TestCase):
    VIRTUAL_PROMPT_SHA256 = '134e89cd773943f91c1a20f88a42f03c2d906116dec2841888fc08622bd86807'

    def test_current_prompt_schema_and_checkpoint_omit_server_owned_identifiers(self):
        prompt, _instruction, schema = replenishment_worker.mode_texts({'decision_protocol': 2, 'facts': {'policy': {'mode': 'customer_erp'}}})
        self.assertEqual(schema.__name__, 'ReplenishmentChoice')
        self.assertEqual(set(schema.model_fields), {'action', 'quantity', 'arrival_ref', 'summary'})
        for key in ('task_ref', 'facts_hash', 'evidence_refs'):
            self.assertNotIn(key, prompt)
        choice = schema(action='order', quantity='4', arrival_ref=None, summary='실제 재고가 부족합니다.')
        legacy = ReplenishmentDecision(**choice.model_dump(), task_ref='task', facts_hash='a' * 64, evidence_refs=['task', 'env'])
        for value in (choice, legacy):
            serializer = replenishment_worker.SERIALIZER
            restored = serializer.loads_typed(serializer.dumps_typed(value))
            self.assertEqual(restored.model_dump(), value.model_dump())

    def execute_with_mode(self, mode):
        client = unittest.mock.Mock()
        run = {'run_ref': 'r', 'thread_ref': 'thread', 'status': 'running', 'effect_receipt': None,
               'facts': {'policy': {'mode': mode}}, 'profile': {'model': 'test-model', 'max_output_tokens': 1000}}
        client.api.return_value = run
        with patch.object(replenishment_worker, 'ReceivedTrace'), patch.object(replenishment_worker.psycopg, 'connect'), patch.object(replenishment_worker, 'PostgresSaver'), patch.object(replenishment_worker, 'ChatOpenAI'), patch.object(replenishment_worker, 'load_model_key', return_value='test-key'), patch.object(replenishment_worker, 'create_agent') as agent, patch.object(replenishment_worker, 'repair_budget_decision', side_effect=RuntimeError('replenishment_step_failed')):
            agent.return_value.stream.side_effect = RuntimeError('purchase_budget_exhausted')
            with self.assertRaisesRegex(RuntimeError, '^replenishment_step_failed$'):
                replenishment_worker.execute(client, {'task_ref': 't', 'goal_thread_ref': 'g'}, run=run)
        return agent

    def test_the_model_is_told_the_mode_of_the_frozen_facts(self):
        for mode, prompt, instruction, label in (
                ('virtual_erp', replenishment_worker.PLAN_PROMPT.format(kind='virtual', label='가상 매장'),
                 replenishment_worker.INSTRUCTION.format(label='가상 매장'), '가상 매장'),
                ('customer_erp', replenishment_worker.CUSTOMER_PLAN_PROMPT.format(label='고객 매장'),
                 replenishment_worker.CUSTOMER_INSTRUCTION.format(label='고객 매장'), '고객 매장')):
            with self.subTest(mode=mode):
                agent = self.execute_with_mode(mode)
                self.assertEqual(agent.call_args.kwargs['system_prompt'], prompt)
                self.assertEqual(agent.return_value.stream.call_args.args[0]['messages'][0]['content'], instruction)
                self.assertIn(label, instruction)

    def test_each_mode_gets_the_decision_type_that_lists_its_actions(self):
        for mode, schema in (('virtual_erp', ReplenishmentDecision), ('customer_erp', replenishment_schema.CustomerReplenishmentDecision)):
            with self.subTest(mode=mode):
                agent = self.execute_with_mode(mode)
                self.assertIs(agent.call_args.kwargs['response_format'].schema, schema)

    def test_the_virtual_prompt_is_unchanged_and_the_customer_prompt_never_says_virtual(self):
        virtual = replenishment_worker.PLAN_PROMPT.format(kind='virtual', label='가상 매장')
        self.assertEqual(hashlib.sha256(virtual.encode('utf-8')).hexdigest(), self.VIRTUAL_PROMPT_SHA256)
        self.assertEqual(replenishment_worker.run_mode({'facts': {'policy': {'mode': 'customer_erp'}}}), 'customer_erp')
        self.assertEqual(replenishment_worker.run_mode({'facts': {'task_ref': 't'}}), 'virtual_erp')
        customer = replenishment_worker.CUSTOMER_PLAN_PROMPT.format(label='고객 매장')
        instruction = replenishment_worker.CUSTOMER_INSTRUCTION.format(label='고객 매장')
        self.assertNotEqual(customer, virtual.replace('virtual', 'customer').replace('가상 매장', '고객 매장'))
        for text in (customer, instruction):
            self.assertNotIn('virtual', text)
            self.assertNotIn('가상', text)
            self.assertNotIn('receive', text)
            self.assertNotIn('도착 증거', text)

    def test_the_customer_prompt_says_who_receives_the_goods_and_what_a_warning_means(self):
        customer = replenishment_worker.CUSTOMER_PLAN_PROMPT.format(label='고객 매장')
        for phrase in ('Employees of the store process the goods receipts in Odoo', 'only the actions order, wait, complete and fail',
                       'inventory.warnings', 'negative stock', 'Never order remaining shortage already covered by incoming'):
            self.assertIn(phrase, customer)
        self.assertIn('Choose wait with quantity "0" and null arrival_ref', customer)
        self.assertIn('고객 매장', customer)

    def test_the_customer_prompt_explains_that_the_owner_approves_the_purchase(self):
        customer = replenishment_worker.CUSTOMER_PLAN_PROMPT.format(label='고객 매장')
        for phrase in ('only drafts the purchase and asks the owner to approve it', 'you never confirm a purchase',
                       'purchase state "draft" and approval.status is "pending"', 'the draft purchase waits for the owner'):
            self.assertIn(phrase, customer)
        self.assertNotIn('virtual', customer)
        self.assertNotIn('가상', customer)

    def test_the_customer_decision_has_no_receive_action_and_keeps_the_tool_name(self):
        decision = {'task_ref': 't', 'facts_hash': 'a' * 64, 'quantity': '0', 'arrival_ref': None, 'summary': 's', 'evidence_refs': ['a', 'b']}
        customer, virtual = replenishment_schema.CustomerReplenishmentDecision, ReplenishmentDecision
        for action in ('order', 'wait', 'complete', 'fail'):
            self.assertEqual(customer.model_validate(dict(decision, action=action)).action, action)
        with self.assertRaises(ValidationError):
            customer.model_validate(dict(decision, action='receive'))
        self.assertEqual(virtual.model_validate(dict(decision, action='receive')).action, 'receive')
        self.assertEqual((customer.__name__, virtual.__name__), ('ReplenishmentDecision', 'ReplenishmentDecision'))
        self.assertEqual(customer.model_json_schema()['properties']['action']['enum'], ['order', 'wait', 'complete', 'fail'])
        self.assertEqual(replenishment_schema.decision_type('customer_erp'), customer)
        self.assertEqual(replenishment_schema.decision_type('virtual_erp'), virtual)
        self.assertEqual(replenishment_schema.decision_type(None), virtual)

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

    def test_the_runtime_store_of_the_tenant_is_prepared_before_the_task_is_run(self):
        steps = []
        with patch('sys.argv', ['worker', '--task', 't']), patch.object(replenishment_worker.Path, 'read_text', return_value='{"url":"http://127.0.0.1:8069"}'),                 patch.object(replenishment_worker, 'prepare_runtime', side_effect=lambda settings: steps.append(('prepare', settings))),                 patch.object(replenishment_worker, 'run_task', side_effect=lambda args, settings: steps.append(('run', settings))):
            replenishment_worker.main()
        self.assertEqual([name for name, _ in steps], ['prepare', 'run'])
        self.assertIs(steps[0][1], steps[1][1])

    def test_a_task_is_not_run_when_the_runtime_store_cannot_be_prepared(self):
        with patch('sys.argv', ['worker', '--task', 't']), patch.object(replenishment_worker.Path, 'read_text', return_value='{"url":"http://127.0.0.1:8069"}'),                 patch.object(replenishment_worker, 'prepare_runtime', side_effect=replenishment_worker.psycopg.OperationalError('down')),                 patch.object(replenishment_worker, 'run_task') as run:
            with self.assertRaises(replenishment_worker.psycopg.OperationalError):
                replenishment_worker.main()
        run.assert_not_called()

    def test_terminal_goal_recovers_its_committed_active_run_before_exiting(self):
        task = {'task_ref': 't', 'status': 'succeeded', 'active_run': {'effect_receipt': {'action': 'receive'}}, 'reason': 'target_reached'}
        with patch('sys.argv', ['worker', '--task', 't']), patch.object(replenishment_worker.Path, 'read_text', return_value='{"url":"http://127.0.0.1:8069"}'), patch.object(replenishment_worker, 'ReplenishmentClient') as client_type, patch.object(replenishment_worker, 'recover') as recover, patch.object(replenishment_worker, 'prepare_runtime'):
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
        self.assertEqual(ReplenishmentDecision(**dict(value, quantity='100000')).quantity, '100000')
        self.assertEqual(ReplenishmentDecision.__module__, 'replenishment_schema')
        for change in ({'quantity': 10}, {'quantity': '-1'}, {'quantity': '1.5'}, {'quantity': '100001'},
                       {'action': 'pay_supplier'}, {'target_url': 'https://example.com'}):
            with self.assertRaises(ValidationError):
                ReplenishmentDecision(**dict(value, **change))


if __name__ == '__main__':
    unittest.main()
