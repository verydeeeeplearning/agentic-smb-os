"""Run one tool pack workflow of the generic runtime: read the pack's tools, let the Agent write one draft, verify it.

The workflow comes from the compiled asset the server sends with the run, not from this file. The worker never
decides what a tool does or which tools exist: it builds them from the pack declaration (pack_tools.py), and the server
freezes every read, validates the draft against the frozen facts and evaluates it. The only effect is a draft record.
"""

import argparse
import importlib.metadata
import json
import os
from pathlib import Path
from typing_extensions import TypedDict
from uuid import uuid4

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, ToolCallLimitMiddleware
from langchain.agents.structured_output import ToolStrategy
from langchain_core.messages import SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from langsmith import tracing_context

from . import pack_tools
from . import tenant_runtime
from .agent_trace import ReceivedTrace, message_payload
from .control_client import ControlClient
from .model_errors import budget_refused
from .token_estimate import estimate_tokens

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / '.local/smb-os/pack'
RUNS, CALLS = 'packs/runs', 'packs/calls'
END_STATES = ('verified', 'stopped', 'failed')
MAX_INPUT_BYTES = 8000
QUESTION_SCHEMA = {
    'title': 'PackQuestion', 'description': 'Ask the owner one question only when the evidence prevents a safe decision.',
    'type': 'object', 'additionalProperties': False, 'required': ['question'],
    'properties': {'question': {'type': 'string', 'minLength': 1, 'maxLength': 600}},
}


class PackState(TypedDict, total=False):
    evidence: dict
    structured_response: dict
    draft: dict
    evaluation: dict
    question: str


class PackBudget(AgentMiddleware):
    """Reserve the worst case before each model call and report the usage after it; an unreported call is marked unknown."""

    def __init__(self, client, run, trace, max_bytes=MAX_INPUT_BYTES, *, max_tokens=None, runs=RUNS, calls=CALLS, settle='settle',
                 final_response=None):
        self.client, self.run, self.trace, self.max_bytes = client, run, trace, max_bytes
        self.max_tokens = max_tokens
        self.runs, self.calls, self.settle = runs, calls, settle
        self.final_response = final_response
        self.calls_left = run['budget']['max_calls'] - run['budget']['calls'] if final_response else None

    def wrap_model_call(self, request, handler):
        from langchain_core.utils.function_calling import convert_to_openai_tool
        if self.calls_left == 1:
            request = request.override(tools=[], response_format=self.final_response, system_message=SystemMessage(
                content=request.system_message.content + ' This is the last call. Return PackDecision using the available evidence. '
                        'Describe uncertainty as a finding.'))
        payload = {'messages': [message_payload(m) for m in request.messages],
                   'system': message_payload(request.system_message) if request.system_message else None,
                   'tools': [convert_to_openai_tool(t) if not isinstance(t, dict) else t for t in request.tools]}
        encoded = json.dumps(payload, ensure_ascii=False)
        if self.max_tokens is None:
            exceeds = len(encoded.encode()) > self.max_bytes
        else:
            exceeds = estimate_tokens(encoded, len(request.messages) + bool(request.system_message)) > self.max_tokens
        if exceeds:
            raise RuntimeError('model_input_limit')
        call_ref = self.client.request(self.runs, self.run['run_ref'], 'reserve')['call_ref']
        if self.calls_left is not None:
            self.calls_left -= 1
        self.trace.active_call = call_ref
        try:
            response = handler(request)
            usage = response.result[0].usage_metadata
            if not usage or not all(type(usage.get(key)) is int for key in ('input_tokens', 'output_tokens')):
                raise RuntimeError('model_usage_missing')
            message = response.result[0]
            self.client.request(self.calls, call_ref, self.settle, {
                'input_tokens': usage['input_tokens'], 'output_tokens': usage['output_tokens'],
                'response_id': message.response_metadata.get('id') or message.id})
            return response
        except Exception as error:
            self.client.request(self.calls, call_ref, 'refused' if budget_refused(error) else 'unknown')
            raise
        finally:
            self.trace.active_call = None


def source_versions():
    from .platform_contract import protocol
    versions = {name: importlib.metadata.version(name) for name in ('langchain', 'langchain-core', 'langgraph', 'langchain-openai', 'openai')}
    return dict(versions, **{protocol.SDK_KEY: protocol.CURRENT})


def configured_model(profile, settings):
    from langchain_openai import ChatOpenAI
    from .inference_budget import load_model_key
    return ChatOpenAI(model=profile['model'], **tenant_runtime.model_connection(settings or {}, load_model_key), use_responses_api=True,
                      reasoning={'effort': 'none'}, max_tokens=profile['max_output_tokens'], max_retries=0,
                      timeout=30, store=False, model_kwargs={'parallel_tool_calls': False})


def build_graph(client, run, trace, saver, *, model=None):
    asset = run['asset']
    definition = asset['manifest']['definition']
    agent = asset['agent']
    tools = pack_tools.build(client, run['run_ref'], asset['pack'])
    optional = pack_tools.build(client, run['run_ref'], {'tools': asset['manifest'].get('optional_reads', ())})
    version_two = asset['manifest'].get('compiler_version') == 'smb-pack-2'
    schema = dict(agent['decision_schema'], title='PackDecision')
    question_capable = run.get('question_capable', False)

    def invoke_tool(selected, arguments, config):
        message = selected.invoke({'name': selected.name, 'args': arguments, 'id': str(uuid4()), 'type': 'tool_call'}, config=config)
        return json.loads(message.content)

    def handler(node):
        def run_node(state: PackState, config: RunnableConfig):
            kind, settings = node['kind'], node['config']
            trace.emit('checkpoint', {'phase': 'pack.node.start', 'node_ref': node['id'], 'node_kind': kind})
            updates, output = {}, {}
            if kind == 'start':
                output = {'run_ref': run['run_ref'], 'pack_id': run['pack_id'], 'subject': run['subject']}
            elif kind == 'read':
                output = invoke_tool(tools[settings['tool_key']], {}, config)
                updates = {'evidence': dict(state.get('evidence', {}), **{settings['tool_key']: output})}
            elif kind == 'agent':
                can_ask = question_capable and run.get('question_state') != 'consumed' and not state.get('question')
                response_schema = {'oneOf': [schema, QUESTION_SCHEMA]} if can_ask else schema
                available = [optional[key] for key in settings.get('tools', ())]
                middleware = [PackBudget(client, run, trace,
                                         max_tokens=run['profile']['max_input_tokens'] if version_two else None,
                                         final_response=ToolStrategy(schema, handle_errors=False) if can_ask else None)]
                if available:
                    middleware.append(ToolCallLimitMiddleware(run_limit=run['profile']['max_tool_calls']))
                prompt = agent['system_prompt']
                if can_ask:
                    prompt += (' If essential information is missing or the business instruction requires the owner to confirm a '
                               'detail, return PackQuestion instead of PackDecision. Ask once before drafting.')
                planner = create_agent(model or configured_model(run['profile'], tenant_runtime.settings_of(client)), available,
                                       response_format=ToolStrategy(response_schema, handle_errors=False),
                                       middleware=middleware, system_prompt=prompt)
                content = json.dumps({'business_instruction': settings['instruction'], 'evidence': state['evidence']}, ensure_ascii=False)
                result = planner.invoke({'messages': [{'role': 'user', 'content': content}]}, config)
                decision = result['structured_response']
                output = decision.model_dump() if hasattr(decision, 'model_dump') else dict(decision)
                trace.emit('decision', output)
                updates = {'structured_response': output}
                if can_ask and any(call['name'] == QUESTION_SCHEMA['title'] for message in result['messages']
                                   for call in getattr(message, 'tool_calls', ())):
                    updates = {'question': output['question']}
            elif kind == 'action':
                output = invoke_tool(tools[settings['tool_key']], {'payload': state['structured_response']}, config)
                updates = {'draft': output}
            elif kind == 'verify':
                output = client.request(RUNS, run['run_ref'], 'evaluate', {})
                updates = {'evaluation': output}
            elif kind == 'end':
                output = state.get('evaluation', {})
            trace.emit('checkpoint', {'phase': 'pack.node.end', 'node_ref': node['id'], 'node_kind': kind, 'output': output})
            return updates
        return run_node

    builder = StateGraph(PackState)
    for node in definition['nodes']:
        builder.add_node(node['id'], handler(node), input_schema=PackState)
    agents = set(node['id'] for node in definition['nodes'] if node['kind'] == 'agent') if question_capable else set()

    def answer(state: PackState):
        responses = interrupt({'question': state['question']})
        return {'question': '', 'evidence': dict(state['evidence'], **responses)}

    for edge in definition['edges']:
        source, destination = edge['from'], edge['to']
        if source not in agents:
            builder.add_edge(source, destination)
            continue
        answer_node = source + '__answer'
        builder.add_node(answer_node, answer)
        builder.add_conditional_edges(source, lambda state: bool(state.get('question')), {True: answer_node, False: destination})
        builder.add_edge(answer_node, source)
    builder.add_edge(START, definition['nodes'][0]['id'])
    builder.add_edge(definition['nodes'][-1]['id'], END)
    return builder.compile(checkpointer=saver)


def execute_run(client, run_ref, *, saver, model=None, execution_kind='real', directory=DIRECTORY / 'traces'):
    """Begin (or resume) the run, execute its graph from the last checkpoint, and report how it ended."""
    run = client.request(RUNS, run_ref, 'begin', {'execution_kind': execution_kind, 'sdk_versions': source_versions()})
    if run['status'] in END_STATES or run['status'] == 'waiting_answer':
        client.log('pack.run_not_runnable', run_ref=run_ref, status=run['status'])
        return run
    trace = ReceivedTrace(client, run_ref, directory, namespace=RUNS)
    config = {'configurable': {'thread_id': run_ref}, 'callbacks': [trace], 'recursion_limit': 24,
              'metadata': {'run_ref': run_ref, 'pack_id': run['pack_id'], 'artifact_hash': run['asset']['artifact_hash']}}
    graph = build_graph(client, run, trace, saver, model=model)
    try:
        saved = saver.get_tuple(config)
        interruptions = graph.get_state(config).interrupts if saved and run.get('question_capable') else ()
        if interruptions and run.get('question_state') != 'consumed':
            return client.request(RUNS, run_ref, 'ask', interruptions[0].value)
        if interruptions:
            answers = {key: value for key, value in run['facts'].items() if key.startswith('answer:')}
            trace.emit('checkpoint', {'phase': 'pack.resumed_after_answer', 'answer_refs': sorted(answers)})
            state = graph.invoke(Command(resume=answers), config, durability='sync')
        else:
            state = graph.invoke(None if saved else {'evidence': {}}, config, durability='sync')
        if state.get('__interrupt__'):
            return client.request(RUNS, run_ref, 'ask', state['__interrupt__'][0].value)
        evaluation, draft = state['evaluation'], state['draft']
        if not evaluation['passed']:
            return client.request(RUNS, run_ref, 'finish', {'status': 'failed', 'result': {
                'verified': False, 'code': 'evaluation_failed', 'evaluation': evaluation}})
        facts_hash = client.request(RUNS, run_ref, 'read', {})['facts_hash']
        result = {'verified': True, 'run_ref': run_ref, 'draft_ref': draft['draft_ref'], 'facts_hash': facts_hash, 'evaluation': evaluation}
        trace.emit('result', result)
        return client.request(RUNS, run_ref, 'finish', {'status': 'verified', 'result': result})
    except Exception as error:
        try:
            client.request(RUNS, run_ref, 'finish', {'status': 'failed', 'result': {'verified': False, 'code': str(error)[:80] or type(error).__name__}})
        except Exception:  # the run stays running and the next worker resumes it from the checkpoint
            pass
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', required=True)
    args = parser.parse_args()
    settings = json.loads((DIRECTORY / 'worker-config.json').read_text(encoding='utf-8-sig'))
    with tenant_runtime.serving(settings, address_message='Only the isolated local server is supported',
                                workload='pack:' + args.run.lower(), roles=('control_worker',), interrupt_on_loss=True) as served:
        if served is None:
            print(json.dumps({'status': 'already_running', 'run_ref': args.run}), flush=True)
            return
        run_pack(args, served.settings)


def run_pack(args, settings):
    os.environ['LANGSMITH_TRACING'] = 'false'
    os.environ['LANGCHAIN_TRACING_V2'] = 'false'
    client = ControlClient(settings)
    with PostgresSaver.from_conn_string(tenant_runtime.runtime_dsn(settings)) as saver, tracing_context(enabled=False):
        saver.setup()
        execute_run(client, args.run, saver=saver)


if __name__ == '__main__':
    main()
