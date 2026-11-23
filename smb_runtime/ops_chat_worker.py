import json

from langchain.agents import create_agent
from langchain.agents.middleware import ToolCallLimitMiddleware
from langchain.agents.structured_output import ToolStrategy
from langsmith import tracing_context

from . import pack_tools
from .pack_worker import PackBudget


def run_operation(client, request, trace, model, *, requests, calls):
    packet, profile, reference = request['packet'], request['profile'], request['request_ref']
    tools = pack_tools.build(client, reference, {'tools': packet['input']['reads']}, route=requests, read_action='read_tool')
    agent = create_agent(model, list(tools.values()), system_prompt=packet['system'],
        response_format=ToolStrategy(packet['schema'], handle_errors=False),
        middleware=[PackBudget(client, {'run_ref': reference}, trace, max_tokens=profile['max_input_tokens'],
                              runs=requests, calls=calls, settle='settled'),
                    ToolCallLimitMiddleware(run_limit=4)])
    inputs = {key: value for key, value in packet['input'].items() if key != 'reads'}
    try:
        with tracing_context(enabled=False):
            result = agent.invoke({'messages': [{'role': 'user', 'content': json.dumps(inputs, ensure_ascii=False)}]},
                                  config={'callbacks': [trace], 'recursion_limit': 18})
        reply = result['structured_response']
        reply = reply.model_dump() if hasattr(reply, 'model_dump') else reply
        outcome = client.request(requests, reference, 'propose', {'proposal': reply})
    except (KeyError, TypeError, ValueError, RuntimeError) as error:
        outcome = client.request(requests, reference, 'fail', {'code': 'ops_chat_failed'})
        trace.emit('failure', {'error_type': type(error).__name__, 'status': outcome['status']})
    trace.emit('result', {'status': outcome['status']})
    return outcome['status']
