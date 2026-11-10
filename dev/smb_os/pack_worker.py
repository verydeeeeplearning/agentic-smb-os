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
from langchain.agents.middleware import AgentMiddleware
from langchain.agents.structured_output import ToolStrategy
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

import pack_tools
import tenant_runtime
from agent_trace import ReceivedTrace, message_payload
from i2_worker import ControlClient

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / '.local/smb-os/pack'
RUNS, CALLS = 'packs/runs', 'packs/calls'
END_STATES = ('verified', 'stopped', 'failed')
MAX_INPUT_BYTES = 8000


class PackState(TypedDict, total=False):
    evidence: dict
    structured_response: dict
    draft: dict
    evaluation: dict


class PackBudget(AgentMiddleware):
    """Reserve the worst case before each model call and report the usage after it; an unreported call is marked unknown."""

    def __init__(self, client, run, trace, max_bytes=MAX_INPUT_BYTES):
        self.client, self.run, self.trace, self.max_bytes = client, run, trace, max_bytes

    def wrap_model_call(self, request, handler):
        from langchain_core.utils.function_calling import convert_to_openai_tool
        payload = {'messages': [message_payload(m) for m in request.messages],
                   'system': message_payload(request.system_message) if request.system_message else None,
                   'tools': [convert_to_openai_tool(t) if not isinstance(t, dict) else t for t in request.tools]}
        if len(json.dumps(payload, ensure_ascii=False).encode()) > self.max_bytes:
            raise RuntimeError('model_input_limit')
        call_ref = self.client.request(RUNS, self.run['run_ref'], 'reserve')['call_ref']
        self.trace.active_call = call_ref
        try:
            response = handler(request)
            usage = response.result[0].usage_metadata
            if not usage or not all(type(usage.get(key)) is int for key in ('input_tokens', 'output_tokens')):
                raise RuntimeError('model_usage_missing')
            message = response.result[0]
            self.client.request(CALLS, call_ref, 'settle', {
                'input_tokens': usage['input_tokens'], 'output_tokens': usage['output_tokens'],
                'response_id': message.response_metadata.get('id') or message.id})
            return response
        except Exception:
            self.client.request(CALLS, call_ref, 'unknown')
            raise
        finally:
            self.trace.active_call = None


def source_versions():
    return {name: importlib.metadata.version(name) for name in ('langchain', 'langchain-core', 'langgraph', 'langchain-openai', 'openai')}


def configured_model(profile, settings):
    from langchain_openai import ChatOpenAI
    from i3_worker import load_model_key
    return ChatOpenAI(model=profile['model'], **tenant_runtime.model_connection(settings or {}, load_model_key), use_responses_api=True,
                      reasoning={'effort': 'none'}, max_tokens=profile['max_output_tokens'], max_retries=0,
                      timeout=30, store=False, model_kwargs={'parallel_tool_calls': False})


def build_graph(client, run, trace, saver, *, model=None):
    asset = run['asset']
    definition = asset['manifest']['definition']
    agent = asset['agent']
    tools = pack_tools.build(client, run['run_ref'], asset['pack'])
    schema = dict(agent['decision_schema'], title='PackDecision')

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
                planner = create_agent(model or configured_model(run['profile'], tenant_runtime.settings_of(client)), [],
                                       response_format=ToolStrategy(schema, handle_errors=False),
                                       middleware=[PackBudget(client, run, trace)], system_prompt=agent['system_prompt'])
                content = json.dumps({'business_instruction': settings['instruction'], 'evidence': state['evidence']}, ensure_ascii=False)
                result = planner.invoke({'messages': [{'role': 'user', 'content': content}]}, config)
                decision = result['structured_response']
                output = decision.model_dump() if hasattr(decision, 'model_dump') else dict(decision)
                trace.emit('decision', output)
                updates = {'structured_response': output}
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
    for edge in definition['edges']:
        builder.add_edge(edge['from'], edge['to'])
    builder.add_edge(START, definition['nodes'][0]['id'])
    builder.add_edge(definition['nodes'][-1]['id'], END)
    return builder.compile(checkpointer=saver)


def execute_run(client, run_ref, *, saver, model=None, execution_kind='real', directory=DIRECTORY / 'traces'):
    """Begin (or resume) the run, execute its graph from the last checkpoint, and report how it ended."""
    run = client.request(RUNS, run_ref, 'begin', {'execution_kind': execution_kind, 'sdk_versions': source_versions()})
    if run['status'] in END_STATES:
        client.log('pack.run_already_finished', run_ref=run_ref, status=run['status'])
        return run
    trace = ReceivedTrace(client, run_ref, directory, namespace=RUNS)
    config = {'configurable': {'thread_id': run_ref}, 'callbacks': [trace], 'recursion_limit': 24,
              'metadata': {'run_ref': run_ref, 'pack_id': run['pack_id'], 'artifact_hash': run['asset']['artifact_hash']}}
    graph = build_graph(client, run, trace, saver, model=model)
    try:
        state = graph.invoke(None if saver.get_tuple(config) else {'evidence': {}}, config)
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
