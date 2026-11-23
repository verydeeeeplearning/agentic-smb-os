"""Portfolio worker over the installed SDK; the model and the guarded Odoo service are explicit doubles."""

import copy
import json
import tempfile
import unittest
from unittest.mock import patch

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import ValidationError

from smb_runtime import portfolio_worker
from smb_runtime.portfolio_schema import PortfolioDecision
from smb_runtime.portfolio_worker import PortfolioClient, SERIALIZER, execute_portfolio, recover_portfolio, run_agent, shortages, suppliers
from smb_runtime.agent_trace import ReceivedTrace

HASH = 'a' * 64


def candidates():
    return [{'supplier_id': 1, 'supplier_name': 'Primary', 'primary': True, 'unit_price_minor': '1000', 'lead_days': None,
             'status': 'available', 'delay_days': None, 'selectable': True},
            {'supplier_id': 2, 'supplier_name': 'Alternative', 'primary': False, 'unit_price_minor': '800', 'lead_days': 3,
             'status': 'available', 'delay_days': None, 'selectable': True}]


def facts_line(ref, name='가상 원두'):
    return {'line_ref': ref, 'environment_ref': 'env-' + ref, 'product_name': name,
            'inventory': {'onhand': 2, 'free': 2, 'incoming': 0}, 'reorder_point': 3, 'target': 12, 'needed_qty': 10,
            'line_cap_minor': '20000', 'candidates': candidates()}


def replan_facts_line(ref):
    """A product whose confirmed purchase must be replaced; the previous supplier is already removed."""
    item = dict(facts_line(ref), inventory={'onhand': 2, 'free': 2, 'incoming': 10}, candidates=candidates()[1:])
    item['replan'] = {'task_ref': 'task-' + ref, 'reason': 'supplier_out_of_stock', 'previous_supplier_id': 1,
                      'attempt': 0, 'purchase_state': 'purchase', 'ordered_qty': 10, 'release_minor': '10000'}
    return item


def run_payload(refs=('a', 'b'), build=facts_line):
    return {'run_ref': 'run', 'monitor_ref': 'monitor', 'thread_ref': 'thread', 'status': 'running', 'facts_hash': HASH,
            'facts': {'monitor_ref': 'monitor', 'order_slots': 10, 'boundary': {'mode': 'virtual_erp'},
                      'shared_budget': {'total_minor': '20000', 'remaining_minor': '20000'},
                      'lines': [build(ref) for ref in refs]},
            'profile': {'model': 'test-model', 'max_input_tokens': 16000, 'max_output_tokens': 1000}, 'effect_receipt': None,
            'result': None,
            'budget': {'unresolved_calls': 0, 'calls': 0, 'max_calls': 4}}


def good(summary='가상 매장의 부족 상품 두 개 중 하나를 예산 안에서 발주하고 나머지는 보류합니다.'):
    return {'monitor_ref': 'monitor', 'facts_hash': HASH, 'summary': summary, 'evidence_refs': ['monitor'], 'lines': [
        {'line_ref': 'a', 'action': 'order', 'quantity': '10', 'supplier_id': 2, 'priority': 1, 'hold_reason': None},
        {'line_ref': 'b', 'action': 'hold', 'quantity': '0', 'supplier_id': None, 'priority': None,
         'hold_reason': 'budget_limited'}]}


class DecisionModel(BaseChatModel):
    """Returns the queued structured decisions one per call; never touches a network."""

    queue: list = []
    seen: list = []

    @property
    def _llm_type(self):
        return 'explicit-portfolio-unit-fixture'

    def bind_tools(self, tools, **kwargs):
        from langchain_core.utils.function_calling import convert_to_openai_tool
        return self.bind(tools=[convert_to_openai_tool(selected) for selected in tools], **kwargs)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append([str(message.content) for message in messages])
        index = len(self.seen)
        value = self.queue.pop(0)
        name = 'PortfolioDecision' if 'monitor_ref' in value else 'PortfolioChoice'
        response = AIMessage(content='', tool_calls=[{'name': name, 'args': value,
            'id': 'fixture-tool-%d' % index, 'type': 'tool_call'}], id='fixture-response-%d' % index,
            response_metadata={'id': 'fixture-response-%d' % index, 'model_name': self._llm_type},
            usage_metadata={'input_tokens': 200, 'output_tokens': 60, 'total_tokens': 260})
        return ChatResult(generations=[ChatGeneration(message=response)])


class ReadingModel(DecisionModel):
    """Like the real model: reads both tools first, then answers; every later call is a decision."""

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if not any(getattr(message, 'type', '') == 'tool' for message in messages):
            self.seen.append([str(message.content) for message in messages])
            calls = [{'name': name, 'args': {}, 'id': 'fixture-read-' + name, 'type': 'tool_call'}
                     for name in ('read_portfolio_shortages', 'read_portfolio_suppliers')]
            response = AIMessage(content='', tool_calls=calls, id='fixture-read',
                response_metadata={'id': 'fixture-read', 'model_name': self._llm_type},
                usage_metadata={'input_tokens': 200, 'output_tokens': 20, 'total_tokens': 220})
            return ChatResult(generations=[ChatGeneration(message=response)])
        return super()._generate(messages, stop, run_manager, **kwargs)


def model(*decisions):
    return DecisionModel(queue=[copy.deepcopy(item) for item in decisions], seen=[])


class FakeService(PortfolioClient):
    """The guarded Odoo routes, reduced to the answers the worker depends on."""

    def __init__(self, run=None, apply_errors=()):
        super().__init__({})
        self.run = copy.deepcopy(run or run_payload())
        self.apply_errors, self.start_error = list(apply_errors), None
        self.events, self.calls, self.applies, self.finishes, self.logs, self.recovers = [], [], [], [], [], 0

    def log(self, event, **values):
        self.logs.append((event, values))

    def api(self, kind, reference, action, body=None, key=None):
        if kind == 'portfolios':
            if self.start_error:
                raise RuntimeError(self.start_error)
            return copy.deepcopy(self.run)
        assert kind == 'portfolio-runs', kind
        if action == 'read':
            return dict(copy.deepcopy(self.run), budget={'unresolved_calls': 0, 'calls': len(self.calls), 'max_calls': 4})
        if action == 'reserve':
            self.calls.append({'call_ref': 'call-%d' % (len(self.calls) + 1)})
            return {'call_ref': self.calls[-1]['call_ref']}
        if action == 'settle':
            self.calls[-1].update(body)
            return {'call_ref': body['call_ref'], 'status': 'settled'}
        if action == 'event':
            self.events.append(body)
            return {'event_ref': 'event-%d' % len(self.events)}
        if action == 'apply':
            self.applies.append(copy.deepcopy(body['decision']))
            receipt = {'orders': [{'line_ref': 'a'}], 'holds': [{'line_ref': 'b'}]}
            if self.apply_errors:
                code = self.apply_errors.pop(0)
                if code == 'lost_response':
                    self.run['effect_receipt'] = receipt
                raise RuntimeError('portfolio_response_lost' if code == 'lost_response' else code)
            self.run['effect_receipt'] = receipt
            return receipt
        if action == 'finish':
            self.finishes.append(body)
            self.run['status'] = body['status']
            return copy.deepcopy(self.run)
        if action == 'recover':
            self.recovers += 1
            self.run['status'] = 'verified'
            return copy.deepcopy(self.run)
        raise AssertionError(action)


def execute(service, *decisions, **kwargs):
    with tempfile.TemporaryDirectory() as directory:
        double = model(*decisions)
        try:
            return execute_portfolio(service, 'monitor', model=double, checkpointer=InMemorySaver(serde=SERIALIZER),
                                     trace_directory=directory, **kwargs), double
        except BaseException as error:
            error.model = double
            raise


class PortfolioWorkerTests(unittest.TestCase):
    def test_current_worker_submits_only_model_values_and_never_requests_a_copy_on_correction(self):
        service = FakeService(dict(run_payload(), decision_protocol=2), apply_errors=['allocation_hold_unjustified'])
        first, second = ({key: item[key] for key in ('lines', 'summary')} for item in (good(), good('예산을 다시 계산했습니다.')))
        _receipt, double = execute(service, first, second)
        self.assertEqual(service.applies, [first, second])
        self.assertEqual(service.finishes[-1]['result'], second)
        for messages in double.seen:
            prompt = messages[0]
            for key in ('facts_hash', 'evidence_refs'):
                self.assertNotIn(key, prompt)
        self.assertNotIn('keeping the same monitor_ref', ' '.join(double.seen[1]))

    def test_portfolio_quantity_has_the_same_inclusive_cap_as_the_server(self):
        decision = good()
        decision['lines'][0]['quantity'] = '100000'
        self.assertEqual(PortfolioDecision(**decision).lines[0].quantity, '100000')
        decision['lines'][0]['quantity'] = '100001'
        with self.assertRaises(ValidationError):
            PortfolioDecision(**decision)

    def test_decision_is_applied_once_and_the_run_is_finished(self):
        service = FakeService()
        receipt, double = execute(service, good())
        self.assertEqual(receipt['orders'], [{'line_ref': 'a'}])
        self.assertEqual(service.applies, [good()])
        self.assertEqual([item['status'] for item in service.finishes], ['verified'])
        self.assertEqual(len(double.seen), 1)
        kinds = [item['kind'] for item in service.events]
        for expected in ('model.input', 'model.output', 'decision', 'result'):
            self.assertIn(expected, kinds)
        self.assertEqual((service.calls[0]['input_tokens'], service.calls[0]['output_tokens']), (200, 60))

    def test_a_server_code_gets_one_correction_in_the_same_thread(self):
        service = FakeService(apply_errors=['allocation_hold_unjustified'])
        corrected = good('예산이 남아 있으므로 두 상품을 모두 발주합니다.')
        receipt, double = execute(service, good(), corrected)
        self.assertEqual(len(service.applies), 2)
        self.assertEqual(service.applies[1]['summary'], corrected['summary'])
        self.assertEqual(len(double.seen), 2)
        self.assertIn('allocation_hold_unjustified', ' '.join(double.seen[1]))
        self.assertEqual(service.finishes[-1]['status'], 'verified')
        self.assertTrue(receipt)

    def test_a_second_rejection_fails_the_run_without_more_model_calls(self):
        service = FakeService(apply_errors=['allocation_budget_exceeded', 'allocation_priority_invalid'])
        with self.assertRaisesRegex(RuntimeError, '^portfolio_step_failed$') as caught:
            execute(service, good(), good())
        self.assertEqual(len(caught.exception.model.seen), 2)
        self.assertEqual(len(service.applies), 2)
        self.assertEqual(service.finishes[-1]['status'], 'failed')
        self.assertEqual(service.finishes[-1]['result']['code'], 'allocation_priority_invalid')

    def test_a_non_allocation_error_is_not_corrected(self):
        service = FakeService(apply_errors=['portfolio_facts_changed'])
        with self.assertRaisesRegex(RuntimeError, '^portfolio_step_failed$') as caught:
            execute(service, good(), good())
        self.assertEqual(len(caught.exception.model.seen), 1)
        self.assertEqual(len(service.applies), 1)
        self.assertEqual(service.finishes[-1]['status'], 'failed')

    def test_correction_is_not_requested_when_the_call_budget_is_used_up(self):
        service = FakeService(apply_errors=['allocation_hold_unjustified'])
        service.calls = [{'call_ref': 'call-%d' % index} for index in range(3)]
        with self.assertRaisesRegex(RuntimeError, '^portfolio_step_failed$') as caught:
            execute(service, good(), good())
        self.assertEqual(len(caught.exception.model.seen), 1)

    def test_a_lost_apply_response_is_recovered_from_the_committed_receipt(self):
        service = FakeService(apply_errors=['lost_response'])
        _, double = execute(service, good())
        self.assertEqual(len(service.applies), 1)
        self.assertEqual(service.recovers, 1)
        self.assertEqual(len(double.seen), 1)
        self.assertEqual(service.finishes, [])

    def test_a_run_that_is_not_due_returns_without_building_a_model(self):
        for code in portfolio_worker.NOT_DUE:
            service = FakeService()
            service.start_error = code
            with patch.object(portfolio_worker, 'configured_model') as configured:
                self.assertIsNone(execute_portfolio(service, 'monitor', trace_directory=tempfile.gettempdir()))
                configured.assert_not_called()

    def test_other_start_errors_are_not_hidden(self):
        service = FakeService()
        service.start_error = 'monitor_authorization_revoked'
        with self.assertRaisesRegex(RuntimeError, 'monitor_authorization_revoked'):
            execute_portfolio(service, 'monitor', trace_directory=tempfile.gettempdir())

    def test_a_finished_run_is_returned_without_a_model(self):
        run = run_payload()
        run['status'] = 'verified'
        service = FakeService(run)
        with patch.object(portfolio_worker, 'configured_model') as configured:
            self.assertEqual(execute_portfolio(service, 'monitor', run=run, trace_directory=tempfile.gettempdir())['status'], 'verified')
            configured.assert_not_called()

    def test_fault_injection_stops_before_or_after_the_guarded_effect(self):
        for flag, code, applied in (('crash_before_apply', 85, 0), ('crash_after_apply', 86, 1)):
            service = FakeService()
            with self.assertRaises(SystemExit) as caught:
                execute(service, good(), **{flag: True})
            self.assertEqual((caught.exception.code, len(service.applies)), (code, applied))
            self.assertEqual(service.finishes, [])

    def test_a_persisted_decision_is_applied_without_a_new_model_call(self):
        saver, first = InMemorySaver(serde=SERIALIZER), FakeService()
        double = model(good())
        with tempfile.TemporaryDirectory() as directory:
            first.current_run = 'run'
            decision = run_agent(first, run_payload(), ReceivedTrace(first, 'run', directory), double, saver)
            self.assertEqual(decision, good())
            second = FakeService()
            receipt = recover_portfolio(second, second.run, trace_directory=directory, checkpointer=saver)
        self.assertEqual(second.applies, [good()])
        self.assertEqual((second.recovers, len(double.seen)), (1, 1))
        self.assertEqual(receipt['status'], 'verified')

    def test_recovery_does_nothing_unsafe(self):
        with tempfile.TemporaryDirectory() as directory:
            blocked = FakeService()
            blocked.run['budget'] = {'unresolved_calls': 1, 'calls': 1, 'max_calls': 4}
            self.assertIsNone(recover_portfolio(blocked, blocked.run, trace_directory=directory, checkpointer=InMemorySaver(serde=SERIALIZER)))
            empty = FakeService()
            self.assertIsNone(recover_portfolio(empty, empty.run, trace_directory=directory, checkpointer=InMemorySaver(serde=SERIALIZER)))
            self.assertEqual((blocked.applies, empty.applies), ([], []))
            committed = FakeService()
            committed.run['effect_receipt'] = {'orders': []}
            recover_portfolio(committed, committed.run, trace_directory=directory)
            self.assertEqual((committed.recovers, committed.applies), (1, []))

    def test_shared_inference_routes_reach_only_the_portfolio_run(self):
        client = PortfolioClient({})
        client.current_run = 'run'
        with patch.object(PortfolioClient, 'api', return_value={}) as api:
            client.request('sdk/runs', 'run', 'event', {'kind': 'checkpoint'}, 'key')
            self.assertEqual(api.call_args.args[:3], ('portfolio-runs', 'run', 'event'))
            client.request('sdk/calls', 'call', 'settle', {'input_tokens': 12})
            self.assertEqual(api.call_args.args[3], {'input_tokens': 12, 'call_ref': 'call'})
            client.call('worker', 'monitor', 'renew')
            self.assertEqual(api.call_args.args[:3], ('portfolio-runs', 'run', 'read'))
        for namespace in ('executor/operations', 'runtime/goals'):
            with self.assertRaises(RuntimeError):
                client.request(namespace, 'x', 'dispatch')
        with self.assertRaises(RuntimeError):
            client.call('executor', 'x', 'dispatch')

    def test_read_tools_expose_only_compact_frozen_facts(self):
        run = run_payload(('a', 'b'))
        first, second = shortages(run), suppliers(run)
        self.assertEqual((first['facts_hash'], second['facts_hash']), (HASH, HASH))
        self.assertEqual(first['lines'][0], {'line_ref': 'a', 'product_name': '가상 원두', 'free': 2, 'target': 12,
                                              'needed_qty': 10, 'line_cap_minor': '20000'})
        self.assertEqual(set(second['lines'][0]['candidates'][1]),
                         {'supplier_id', 'unit_price_minor', 'lead_days', 'status', 'delay_days', 'selectable', 'cost_minor'})
        self.assertNotIn('supplier_name', json.dumps(second))

    def test_each_candidate_states_the_cost_of_buying_the_whole_need(self):
        lines = suppliers(run_payload(('a',)))['lines'][0]['candidates']
        self.assertEqual([(c['supplier_id'], c['cost_minor']) for c in lines], [(1, '10000'), (2, '8000')])

    def test_the_instruction_points_the_model_to_cost_minor_for_adding_up_orders(self):
        self.assertIn('cost_minor', portfolio_worker.SYSTEM_PROMPT)

    def test_the_instruction_gives_a_running_total_procedure_for_a_tight_budget(self):
        prompt = portfolio_worker.SYSTEM_PROMPT
        for text in ('running total', 'most urgent', 'lowest cost_minor', 'otherwise hold it as budget_limited'):
            self.assertIn(text, prompt)

    def test_the_correction_for_a_budget_overrun_states_the_actual_numbers(self):
        facts = run_payload(('a', 'b', 'c'))['facts']
        decision = dict(good(), lines=[
            {'line_ref': ref, 'action': 'order', 'quantity': '10', 'supplier_id': 1, 'priority': index + 1, 'hold_reason': None}
            for index, ref in enumerate(('a', 'b', 'c'))])
        text = portfolio_worker.correction_text('allocation_budget_exceeded', facts, decision)
        self.assertIn('allocation_budget_exceeded', text)
        self.assertIn('30000', text)
        self.assertIn('20000', text)
        self.assertIn('running total', text)

    def test_a_replanned_line_adds_its_release_to_the_budget_named_in_the_correction(self):
        facts = run_payload(('a', 'b'), build=replan_facts_line)['facts']
        decision = dict(good(), lines=[
            {'line_ref': 'a', 'action': 'replan', 'quantity': '10', 'supplier_id': 2, 'priority': 1, 'hold_reason': None},
            {'line_ref': 'b', 'action': 'replan', 'quantity': '10', 'supplier_id': 2, 'priority': 2, 'hold_reason': None}])
        text = portfolio_worker.correction_text('allocation_budget_exceeded', facts, decision)
        self.assertIn('16000', text)
        self.assertIn('40000', text)

    def test_other_codes_and_missing_facts_keep_the_plain_correction(self):
        plain = portfolio_worker.correction_text('allocation_hold_unjustified')
        self.assertIn('allocation_hold_unjustified', plain)
        self.assertEqual(portfolio_worker.correction_text('allocation_budget_exceeded'),
                         portfolio_worker.correction_text('allocation_budget_exceeded', None, None))
        facts = run_payload(('a',))['facts']
        self.assertEqual(portfolio_worker.correction_text('allocation_hold_unjustified', facts, good()), plain)

    def test_the_correction_round_fits_the_input_cap_with_the_real_instruction(self):
        # The earlier unit doubles never read the tools, so the real thread size was never measured.
        for refs, build in ((('a', 'b', 'c'), facts_line), (tuple('line-%d-' % i + 'x' * 30 for i in range(6)), facts_line),
                            (tuple('line-%d-' % i + 'x' * 30 for i in range(6)), replan_facts_line)):
            run = run_payload(refs, build=build)
            wide = dict(good(), lines=[{'line_ref': ref, 'action': 'order', 'quantity': '10', 'supplier_id': 2,
                                        'priority': index + 1, 'hold_reason': None} for index, ref in enumerate(refs)])
            service = FakeService(run=run, apply_errors=['allocation_budget_exceeded'])
            with tempfile.TemporaryDirectory() as directory:
                double = ReadingModel(queue=[copy.deepcopy(wide), copy.deepcopy(wide)], seen=[])
                receipt = execute_portfolio(service, 'monitor', model=double, checkpointer=InMemorySaver(serde=SERIALIZER),
                                            trace_directory=directory)
            self.assertTrue(receipt, refs)
            self.assertEqual(len(double.seen), 3, refs)
            self.assertEqual(service.finishes[-1]['status'], 'verified', refs)

    def test_six_lines_stay_far_below_the_model_input_limit(self):
        run = run_payload(tuple('line-%d-' % index + 'x' * 30 for index in range(6)))
        size = len(json.dumps([shortages(run), suppliers(run)], ensure_ascii=False).encode())
        self.assertLess(size, 4500)

    def test_a_replan_line_tells_the_model_what_is_replaced_and_what_is_released(self):
        run = run_payload(('a',), build=replan_facts_line)
        item = shortages(run)['lines'][0]
        self.assertEqual(item['replan'], {'reason': 'supplier_out_of_stock', 'previous_supplier_id': 1,
                                          'attempt': 0, 'release_minor': '10000'})
        self.assertEqual([c['supplier_id'] for c in suppliers(run)['lines'][0]['candidates']], [2])
        self.assertNotIn('task-a', json.dumps([shortages(run), suppliers(run)]))
        self.assertNotIn('replan', shortages(run_payload(('a',)))['lines'][0])

    def test_six_replan_lines_also_stay_below_the_model_input_limit(self):
        run = run_payload(tuple('line-%d-' % index + 'x' * 30 for index in range(6)), build=replan_facts_line)
        size = len(json.dumps([shortages(run), suppliers(run)], ensure_ascii=False).encode())
        self.assertLess(size, 5500)

    def test_the_instruction_explains_replanning_and_the_released_budget(self):
        prompt = portfolio_worker.SYSTEM_PROMPT
        for text in ('replan', 'release_minor', 'previous_supplier_id', 'owner_review', 'replan_limit'):
            self.assertIn(text, prompt)

    def test_replan_decisions_fit_the_checkpoint_schema(self):
        value = good()
        replan = dict(value['lines'][0], action='replan')
        self.assertEqual(PortfolioDecision(**dict(value, lines=[replan])).model_dump()['lines'][0]['action'], 'replan')
        for reason in ('owner_review', 'replan_limit'):
            hold = dict(value['lines'][1], hold_reason=reason)
            self.assertEqual(PortfolioDecision(**dict(value, lines=[hold])).model_dump()['lines'][0]['hold_reason'], reason)

    def test_decision_schema_is_strict_and_checkpoint_stable(self):
        value = good()
        self.assertEqual(PortfolioDecision(**value).model_dump(), value)
        self.assertEqual(PortfolioDecision.__module__, 'portfolio_schema')
        first = value['lines'][0]
        for change in ({'extra': 'x'}, {'monitor_ref': 1}, {'facts_hash': 'abc'}, {'lines': []}, {'summary': ''},
                       {'evidence_refs': []}, {'lines': [dict(first, quantity='-1')]}, {'lines': [dict(first, quantity=10)]},
                       {'lines': [dict(first, priority=0)]}, {'lines': [dict(first, action='pay')]},
                       {'lines': [dict(first, hold_reason='because')]}, {'lines': [dict(first, note='x')]},
                       {'lines': [first] * 7}):
            with self.assertRaises(ValidationError):
                PortfolioDecision(**dict(value, **change))


if __name__ == '__main__':
    unittest.main()
