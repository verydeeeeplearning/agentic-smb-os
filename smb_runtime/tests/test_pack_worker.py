"""The generic pack worker against an in-memory copy of the pack routes and an explicitly simulated model.

The routes here keep the rules the Odoo models enforce (frozen reads, ordered draft, settled call first); the Odoo side
has its own tests and the end-to-end check runs the real routes. No provider is called."""

import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'custom_addons/agentic_smb'))

from smb_runtime import pack_tools
from smb_runtime import pack_worker
from tool_pack_contract import PackRegistry  # noqa: E402

REGISTRY = PackRegistry()
REGISTRY.load_directory(ROOT / 'custom_addons/agentic_smb_lab/tool_packs')
SETTLEMENT = REGISTRY.get('sales.settlement').to_dict()
POLICY, RECONCILIATION, DRAFT = 'read_settlement_policy', 'read_settlement_reconciliation', 'draft_settlement_note'
PORTS = {'start': 'next', 'read': 'success', 'agent': 'proposed', 'action': 'result', 'verify': 'checked'}

NOTES_PACK = {
    'schema_version': 1, 'pack_id': 'demo.notes', 'version': 1, 'title': 'Notes', 'requires_modules': [], 'always_on': False,
    'runtime': 'generic', 'subject_fields': ['topic_ref'],
    'tools': [{'key': 'read_topic', 'kind': 'read', 'effect': 'none', 'summary': 'Read the topic.'},
              {'key': 'draft_topic_note', 'kind': 'action', 'effect': 'draft', 'summary': 'Draft the note.'}],
    'evaluators': [{'key': 'topic_note_ok@1', 'summary': 'The note repeats the topic.'}],
    'agent': {'system_prompt': 'Write one note about the topic.', 'max_calls': 1, 'decision_schema': {
        'type': 'object', 'additionalProperties': False, 'required': ['text'], 'properties': {'text': {'type': 'string', 'maxLength': 100}}}}}


def graph_for(pack, instruction='Write the note.'):
    reads = [tool['key'] for tool in pack['tools'] if tool['kind'] == 'read']
    action = next(tool['key'] for tool in pack['tools'] if tool['kind'] == 'action')
    nodes = [{'id': 'start', 'kind': 'start', 'config': {}},
             *({'id': 'read_' + str(index), 'kind': 'read', 'config': {'tool_key': key}} for index, key in enumerate(reads)),
             {'id': 'planner', 'kind': 'agent', 'config': {'instruction': instruction}},
             {'id': 'apply', 'kind': 'action', 'config': {'tool_key': action}},
             {'id': 'check', 'kind': 'verify', 'config': {'evaluator': pack['evaluators'][0]['key']}},
             {'id': 'end', 'kind': 'end', 'config': {}}]
    return {'schema_version': 6, 'pack_id': pack['pack_id'], 'nodes': nodes,
            'edges': [{'from': a['id'], 'port': PORTS[a['kind']], 'to': b['id']} for a, b in zip(nodes, nodes[1:])]}


def settlement_outputs(is_match=False):
    return {POLICY: {'evidence_ref': 'settlement-policy@1', 'currency': 'KRW', 'draft_only': True},
            RECONCILIATION: {'evidence_ref': 'job-1', 'is_match': is_match, 'difference_codes': [] if is_match else ['amount_totals_mismatch'],
                             'source_expected': {'captured_minor': '10000', 'refunded_minor': '2000', 'net_minor': '8000'}}}


def settlement_note(evidence):
    reconciliation, totals = evidence[RECONCILIATION], evidence[RECONCILIATION]['source_expected']
    return {'verdict': 'matched' if reconciliation['is_match'] else 'needs_review', 'summary': 'Unit fixture note, no model called.',
            'difference_codes': reconciliation['difference_codes'], 'captured_minor': totals['captured_minor'],
            'refunded_minor': totals['refunded_minor'], 'net_minor': totals['net_minor'],
            'evidence_refs': [evidence[POLICY]['evidence_ref'], reconciliation['evidence_ref']]}


def settlement_summary(evidence):
    return {'summary': settlement_note(evidence)['summary']}


class Killed(BaseException):
    """The worker process dies: nothing in the worker may catch it."""


class FakePackServer:
    settings = {}

    def __init__(self, pack=SETTLEMENT, outputs=None, build=settlement_note, status='pending', decision_protocol=1):
        self.pack, self.outputs, self.build = pack, outputs or settlement_outputs(), build
        self.decision_protocol = decision_protocol
        self.status, self.facts, self.calls, self.events, self.requests, self.logs = status, {}, {}, [], [], []
        self.draft = self.result = None
        self.crash_on = None
        self.graph = graph_for(pack)
        self.question_capable, self.question_state = False, None

    def log(self, event, **values):
        self.logs.append((event, values))

    def payload(self):
        agent = self.pack.get('legacy_agent', self.pack['agent']) if self.decision_protocol == 1 else self.pack['agent']
        return {'run_ref': 'run-1', 'pack_id': self.pack['pack_id'], 'status': self.status, 'execution_kind': 'stub', 'subject': {'connection_ref': 'c-1'},
                'decision_protocol': self.decision_protocol, 'question_capable': self.question_capable,
                'question_state': self.question_state,
                'budget': {'max_calls': agent['max_calls'], 'calls': len(self.calls)},
                'facts': copy.deepcopy(self.facts), 'facts_hash': self.facts_hash(), 'profile': {'model': 'gpt-6-luna', 'max_output_tokens': 1000},
                'draft_ref': self.draft and self.draft['draft_ref'], 'result': self.result,
                'asset': {'version_ref': 'v-1', 'artifact_hash': 'h' * 64, 'manifest': {'definition': self.graph},
                          'agent': agent, 'pack': self.pack}}

    def facts_hash(self):
        return hashlib.sha256(json.dumps(self.facts, sort_keys=True).encode()).hexdigest()

    def request(self, namespace, reference, action, body=None, key=None, role='worker'):
        if namespace == 'packs/runs' and action == self.crash_on:
            self.crash_on = None
            raise Killed()
        self.requests.append((namespace, action, copy.deepcopy(body)))
        body = body or {}
        if namespace == 'packs/calls':
            call = self.calls[reference]
            if action == 'settle':
                call.update(status='settled', **{k: body[k] for k in ('input_tokens', 'output_tokens', 'response_id')})
            elif action == 'unknown':
                call['status'] = 'unknown'
            return {'call_ref': reference, 'status': call['status']}
        assert namespace == 'packs/runs', namespace
        if action == 'begin':
            if self.status == 'pending':
                self.status = 'running'
            if self.question_state == 'answered':
                self.status, self.question_state = 'running', 'consumed'
            return self.payload()
        assert self.status == 'running', 'the server refuses work on a run that is not running'
        if action == 'tool':
            output = self.facts.setdefault(body['tool_key'], copy.deepcopy(self.outputs[body['tool_key']]))
            return copy.deepcopy(output)
        if action == 'reserve':
            if any(call['status'] in ('held', 'unknown') for call in self.calls.values()):
                raise RuntimeError('model_usage_unresolved')  # the server never lets a second call start while one may still be owed
            ref = 'call-%d' % (len(self.calls) + 1)
            self.calls[ref] = {'status': 'held'}
            return {'call_ref': ref}
        if action == 'event':
            self.events.append((body['kind'], body['payload']))
            return {'event_ref': 'event-%d' % len(self.events)}
        if action == 'ask':
            assert body == {'question': 'Which report is canonical?'}
            self.status, self.question_state = 'waiting_answer', 'open'
            return self.payload()
        if action == 'draft':
            assert set(self.outputs) <= self.facts.keys(), 'draft before every read'
            assert any(call['status'] == 'settled' for call in self.calls.values()), 'draft before a settled call'
            payload = body['payload']
            if self.decision_protocol == 2:
                assert set(payload) == {'summary'}
                payload = dict(self.build(self.facts), **payload)
            self.draft = {'draft_ref': 'draft-1', 'status': 'draft', 'payload': payload}
            return dict(self.draft)
        if action == 'evaluate':
            matches = bool(self.draft) and self.draft['payload'] == self.build(self.facts)
            return {'passed': matches, 'checks': {'note_matches': matches}, 'evaluator': self.pack['evaluators'][0]['key']}
        if action == 'read':
            return self.payload()
        if action == 'finish':
            self.status, self.result = body['status'], body['result']
            return self.payload()
        raise AssertionError(action)


def make_model(build, seen, fail=None, *, question=None):
    class FixtureModel(BaseChatModel):
        @property
        def _llm_type(self):
            return 'explicit-pack-unit-fixture'

        def bind_tools(self, tools, **kwargs):
            from langchain_core.utils.function_calling import convert_to_openai_tool
            return self.bind(tools=[convert_to_openai_tool(t) for t in tools], **kwargs)

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            seen.append(messages)
            if fail is not None:
                raise fail
            evidence = json.loads(next(m for m in messages if m.type == 'human').content)['evidence']
            name, args = ('PackQuestion', {'question': question}) if question and len(seen) == 1 else ('PackDecision', build(evidence))
            response = AIMessage(content='', tool_calls=[{'name': name, 'args': args, 'id': 'fixture-tool', 'type': 'tool_call'}],
                                 id='fixture-response-%d' % len(seen), response_metadata={'id': 'fixture-response-%d' % len(seen), 'model_name': self._llm_type},
                                 usage_metadata={'input_tokens': 200, 'output_tokens': 80, 'total_tokens': 280})
            return ChatResult(generations=[ChatGeneration(message=response)])
    return FixtureModel()


class PackWorkerCase(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.saver = InMemorySaver()
        self.seen = []

    def execute(self, server, model=None, **options):
        return pack_worker.execute_run(server, 'run-1', saver=self.saver, model=model or make_model(server.build, self.seen),
                                       execution_kind='stub', directory=Path(self.directory.name), **options)

    def route_names(self, server):
        return [(namespace.split('/')[1], action) for namespace, action, _body in server.requests]


class VerifiedRunTest(PackWorkerCase):
    def test_question_interrupt_resumes_same_run_without_rereading_facts(self):
        server = FakePackServer(decision_protocol=2)
        server.question_capable = True
        model = make_model(settlement_summary, self.seen, question='Which report is canonical?')
        self.assertEqual(self.execute(server, model)['status'], 'waiting_answer')
        self.assertEqual(self.execute(server, model)['status'], 'waiting_answer')
        self.assertEqual((len(self.seen), server.draft), (1, None))
        server.question_state = 'answered'
        server.facts['answer:question-1'] = 'Use the daily report.'
        self.assertEqual(self.execute(server, model)['status'], 'verified')
        self.assertEqual(len(self.seen), 2)
        self.assertEqual(sum(action == 'tool' for _namespace, action, _ in server.requests), len(server.outputs))
        human = next(message for message in self.seen[-1] if message.type == 'human')
        self.assertEqual(json.loads(human.content)['evidence']['answer:question-1'], 'Use the daily report.')

    def test_current_agent_sends_only_the_summary_and_the_server_builds_the_draft(self):
        server = FakePackServer(decision_protocol=2)
        model = make_model(settlement_summary, self.seen)
        finished = self.execute(server, model)
        self.assertEqual(finished['status'], 'verified')
        (draft_request,) = [body['payload'] for _namespace, action, body in server.requests if action == 'draft']
        self.assertEqual(set(draft_request), {'summary'})
        self.assertEqual(server.draft['payload']['net_minor'], '8000')

    def test_a_run_reads_both_tools_writes_one_draft_and_is_verified(self):
        server = FakePackServer()
        finished = self.execute(server)
        self.assertEqual(finished['status'], 'verified')
        self.assertEqual(server.draft['payload']['net_minor'], '8000')
        self.assertEqual(server.result['draft_ref'], 'draft-1')
        self.assertEqual(server.result['facts_hash'], server.facts_hash())
        self.assertTrue(server.result['evaluation']['passed'])
        self.assertEqual(len(self.seen), 1)

    def test_the_server_sees_the_calls_in_the_order_of_the_compiled_graph(self):
        server = FakePackServer()
        self.execute(server)
        order = [item for item in self.route_names(server) if item[1] not in ('event',)]
        self.assertEqual(order, [('runs', 'begin'), ('runs', 'tool'), ('runs', 'tool'), ('runs', 'reserve'), ('calls', 'settle'),
                                 ('runs', 'draft'), ('runs', 'evaluate'), ('runs', 'read'), ('runs', 'finish')])
        tools = [body['tool_key'] for namespace, action, body in server.requests if action == 'tool']
        self.assertEqual(tools, [POLICY, RECONCILIATION])

    def test_the_model_gets_the_pack_prompt_the_instruction_and_the_frozen_evidence_only(self):
        server = FakePackServer()
        self.execute(server)
        messages = self.seen[0]
        self.assertEqual(messages[0].content, SETTLEMENT['legacy_agent']['system_prompt'])
        inputs = json.loads(next(m for m in messages if m.type == 'human').content)
        self.assertEqual(set(inputs), {'business_instruction', 'evidence'})
        self.assertEqual(inputs['business_instruction'], 'Write the note.')
        self.assertEqual(inputs['evidence'], server.facts)

    def test_a_pack_the_worker_has_never_heard_of_runs_without_new_worker_code(self):
        outputs = {'read_topic': {'evidence_ref': 'topic-1', 'topic': 'tea'}}
        server = FakePackServer(NOTES_PACK, outputs, build=lambda evidence: {'text': 'About ' + evidence['read_topic']['topic']})
        finished = self.execute(server)
        self.assertEqual((finished['status'], server.draft['payload']), ('verified', {'text': 'About tea'}))

    def test_model_usage_is_reserved_before_the_call_and_settled_with_the_reported_numbers(self):
        server = FakePackServer()
        self.execute(server)
        names = self.route_names(server)
        self.assertLess(names.index(('runs', 'reserve')), names.index(('calls', 'settle')))
        call = server.calls['call-1']
        self.assertEqual((call['status'], call['input_tokens'], call['output_tokens'], call['response_id']), ('settled', 200, 80, 'fixture-response-1'))

    def test_events_go_to_the_pack_route_and_the_model_events_name_the_reserved_call(self):
        server = FakePackServer()
        self.execute(server)
        kinds = [kind for kind, _payload in server.events]
        for expected in ('model.input', 'model.output', 'decision', 'result', 'checkpoint'):
            self.assertIn(expected, kinds)
        self.assertTrue(all(namespace == 'packs/runs' for namespace, action, _ in server.requests if action == 'event'))
        model_events = [payload for kind, payload in server.events if kind in ('model.input', 'model.output')]
        self.assertTrue(model_events and all(payload['call_ref'] == 'call-1' for payload in model_events))
        output = next(payload for kind, payload in server.events if kind == 'model.output')
        self.assertEqual((output['response_id'], output['input_tokens'], output['output_tokens']), ('fixture-response-1', 200, 80))


class EndedRunTest(PackWorkerCase):
    def test_a_run_that_already_ended_is_not_executed_again(self):
        for status in pack_worker.END_STATES:
            with self.subTest(status=status):
                server = FakePackServer(status=status)
                self.seen.clear()
                self.assertEqual(self.execute(server)['status'], status)
                self.assertEqual((self.seen, [a for _n, a, _b in server.requests]), ([], ['begin']))

    def test_a_note_that_fails_the_evaluation_ends_the_run_failed_not_verified(self):
        server = FakePackServer()
        model = make_model(lambda evidence: dict(settlement_note(evidence), net_minor='1'), self.seen)
        finished = self.execute(server, model)
        self.assertEqual(finished['status'], 'failed')
        self.assertEqual((server.result['code'], server.result['verified']), ('evaluation_failed', False))

    def test_a_failing_model_marks_the_call_unknown_and_the_run_failed_and_raises(self):
        server = FakePackServer()
        model = make_model(settlement_note, self.seen, fail=RuntimeError('provider_unreachable'))
        with self.assertRaises(RuntimeError):
            self.execute(server, model)
        self.assertEqual(server.calls['call-1']['status'], 'unknown')
        self.assertEqual((server.status, server.result['code']), ('failed', 'provider_unreachable'))
        self.assertIsNone(server.draft)

    def test_an_oversized_model_input_is_refused_before_anything_is_reserved(self):
        server = FakePackServer(outputs=dict(settlement_outputs(), **{POLICY: {'evidence_ref': 'p', 'text': 'x' * 9000}}))
        with self.assertRaises(Exception) as caught:
            self.execute(server)
        self.assertIn('model_input_limit', str(caught.exception))
        self.assertEqual((server.calls, self.seen), ({}, []))

    def test_a_missing_usage_report_is_a_failed_call(self):
        server = FakePackServer()

        class NoUsage(type(make_model(settlement_note, []))):
            def _generate(self, messages, stop=None, run_manager=None, **kwargs):
                result = super()._generate(messages, stop, run_manager, **kwargs)
                result.generations[0].message.usage_metadata = None
                return result
        with self.assertRaises(Exception):
            self.execute(server, NoUsage())
        self.assertEqual(server.calls['call-1']['status'], 'unknown')


class ResumeTest(PackWorkerCase):
    def reads(self, server):
        return [body['tool_key'] for _n, action, body in server.requests if action == 'tool']

    def test_a_worker_killed_after_the_reads_resumes_from_its_checkpoint_without_reading_again(self):
        server = FakePackServer()
        server.crash_on = 'reserve'
        with self.assertRaises(Killed):
            self.execute(server)
        self.assertEqual(server.status, 'running')
        reads_before = self.reads(server)
        self.assertEqual(reads_before, [POLICY, RECONCILIATION])
        finished = self.execute(server)
        self.assertEqual(finished['status'], 'verified')
        self.assertEqual(self.reads(server), reads_before)
        self.assertEqual(len(self.seen), 1)
        self.assertEqual(server.draft['draft_ref'], 'draft-1')

    def test_a_worker_killed_during_the_model_call_is_refused_a_second_call_and_the_run_ends_failed(self):
        server = FakePackServer()
        with self.assertRaises(Killed):
            self.execute(server, make_model(settlement_note, self.seen, fail=Killed()))
        self.assertEqual((server.status, server.calls['call-1']['status']), ('running', 'held'))
        with self.assertRaises(RuntimeError) as caught:
            self.execute(server)
        self.assertEqual(str(caught.exception), 'model_usage_unresolved')
        self.assertEqual((server.status, server.result['code']), ('failed', 'model_usage_unresolved'))
        self.assertIsNone(server.draft)
        self.assertEqual(len(server.calls), 1)

    def test_a_graph_that_finished_before_the_worker_died_is_only_finished_not_run_again(self):
        server = FakePackServer()
        self.execute(server)
        server.status, server.result = 'running', None
        before = len(self.seen)
        finished = self.execute(server)
        self.assertEqual(finished['status'], 'verified')
        self.assertEqual(len(self.seen), before)


class ToolsTest(unittest.TestCase):
    def test_read_and_draft_tools_are_built_from_the_declaration_and_call_the_run_routes(self):
        server = FakePackServer(status='running')
        tools = pack_tools.build(server, 'run-1', SETTLEMENT)
        self.assertEqual(sorted(tools), sorted([POLICY, RECONCILIATION, DRAFT]))
        self.assertEqual(tools[POLICY].description, next(t['summary'] for t in SETTLEMENT['tools'] if t['key'] == POLICY))
        self.assertEqual(tools[POLICY].invoke({}), settlement_outputs()[POLICY])
        self.assertEqual(server.requests[-1], ('packs/runs', 'tool', {'tool_key': POLICY}))
        server.facts = dict(server.outputs)
        server.calls['call-1'] = {'status': 'settled'}
        tools[DRAFT].invoke({'payload': {'x': 1}})
        self.assertEqual(server.requests[-1], ('packs/runs', 'draft', {'tool_key': DRAFT, 'payload': {'x': 1}}))

    def test_a_read_tool_forwards_nothing_the_model_adds_to_the_call(self):
        server = FakePackServer(status='running')
        tools = pack_tools.build(server, 'run-1', SETTLEMENT)
        tools[POLICY].invoke({'tool_key': RECONCILIATION, 'payload': {'x': 1}})
        self.assertEqual(server.requests[-1], ('packs/runs', 'tool', {'tool_key': POLICY}))
        self.assertEqual(list(pack_tools.NoArguments.model_fields), [])

    def test_a_tool_kind_the_worker_cannot_build_is_refused(self):
        pack = copy.deepcopy(SETTLEMENT)
        next(t for t in pack['tools'] if t['kind'] == 'action')['effect'] = 'virtual'
        with self.assertRaises(RuntimeError):
            pack_tools.build(FakePackServer(), 'run-1', pack)

    def test_a_send_tool_is_never_given_to_the_model(self):
        pack = copy.deepcopy(SETTLEMENT)
        pack['tools'] = [tool for tool in pack['tools'] if tool['effect'] != 'external']
        pack['tools'].append({'key': 'send_note', 'kind': 'action', 'effect': 'external', 'sends': DRAFT, 'summary': 'Send the note.'})
        tools = pack_tools.build(FakePackServer(), 'run-1', pack)
        self.assertEqual(sorted(tools), sorted([POLICY, RECONCILIATION, DRAFT]))
        self.assertNotIn('send_note', tools)

    def test_the_real_sales_pack_builds_only_its_reads_and_its_draft(self):
        self.assertEqual(sorted(pack_tools.build(FakePackServer(), 'run-1', SETTLEMENT)), sorted([POLICY, RECONCILIATION, DRAFT]))


class GenericityGuardTest(unittest.TestCase):
    def test_the_worker_names_no_pack_tool_and_no_domain(self):
        for module in (pack_worker, pack_tools):
            text = Path(module.__file__).read_text(encoding='utf-8').lower()
            for word in ('settlement', 'replenish', 'inventory', 'reconcil', 'synthetic', 'read_goal', 'sales'):
                with self.subTest(file=module.__name__, word=word):
                    self.assertNotIn(word, text)

    def test_the_worker_never_holds_a_provider_key_or_a_database_dsn_of_its_own(self):
        text = Path(pack_worker.__file__).read_text(encoding='utf-8')
        for forbidden in ('OPENAI_API_KEY', 'RUNTIME_DSN', '127.0.0.1:8069', 'psycopg.connect'):
            self.assertNotIn(forbidden, text)


if __name__ == '__main__':
    unittest.main()
