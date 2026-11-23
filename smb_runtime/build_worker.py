"""Use a scoped build lease to produce a structured proposal and record the received model trace."""

import json
from pathlib import Path

from langchain_openai import ChatOpenAI
from langsmith import tracing_context

from .agent_trace import ReceivedTrace
from .control_client import ControlClient
from .model_errors import budget_refused
from .tenant_runtime import ROOT, is_assigned

REQUESTS, CALLS = 'build/requests', 'build/calls'
TRACE_DIRECTORY = ROOT / '.local/smb-os/build-worker/traces'
_PURPOSES = frozenset(('import_mapping', 'value_interpretation', 'workflow_chat', 'ops_chat'))


class BuildClient(ControlClient):
    def __init__(self, settings, lease):
        if not is_assigned(settings) or settings['assignment'].get('workload') != 'build':
            raise ValueError('a build worker needs a control-plane build lease')
        super().__init__(settings)
        self.lease = lease
        self.epoch = settings['assignment']['epoch']

    def request(self, namespace, reference, action, body=None, key=None):
        self.lease.execute('SELECT 1')
        if namespace in (REQUESTS, CALLS):
            body = {**(body or {}), 'epoch': self.epoch}
        return super().request(namespace, reference, action, body, key, role='build_worker')


def _model(profile, settings):
    return ChatOpenAI(model=profile['model'], api_key=settings['model_api_key'], base_url=settings['model_base_url'],
                      use_responses_api=True, reasoning={'effort': 'none'}, max_tokens=profile['max_output_tokens'],
                      max_retries=0, timeout=25, store=False)


def process_request(client, reference, *, model=None, trace_directory: Path = TRACE_DIRECTORY):
    request = client.request(REQUESTS, reference, 'claim')
    if request['status'] != 'running':
        return request['status']
    if request['purpose'] not in _PURPOSES:
        return client.request(REQUESTS, reference, 'fail', {'code': 'build_purpose_unavailable'})['status']
    packet, profile = request['packet'], request['profile']
    trace = ReceivedTrace(client, reference, trace_directory, namespace=REQUESTS)
    trace.emit('checkpoint', {'phase': 'claimed', 'thread_ref': request['thread_ref'], 'lease_epoch': client.epoch,
                              'profile': profile['version'], 'schema': packet['schema']})
    if request['purpose'] == 'ops_chat':
        from .ops_chat_worker import run_operation

        return run_operation(client, request, trace, model or _model(profile, client.settings), requests=REQUESTS, calls=CALLS)
    try:
        structured = (model or _model(profile, client.settings)).with_structured_output(
            packet['schema'], method='json_schema', strict=True, include_raw=True)
    except (TypeError, ValueError):
        return client.request(REQUESTS, reference, 'fail', {'code': 'invalid_build_schema'})['status']
    messages = [('system', packet['system']), ('human', json.dumps(packet['input'], ensure_ascii=False, allow_nan=False))]
    with tracing_context(enabled=False):
        for attempt in range(profile['max_calls']):
            if attempt:
                messages.append(('human', 'Return one valid object that matches the required JSON schema.'))
            call = client.request(REQUESTS, reference, 'reserve')['call_ref']
            trace.active_call = call
            try:
                result = structured.invoke(messages, config={'callbacks': [trace]})
                raw = result['raw']
                usage = raw.usage_metadata or {}
                response_id = raw.response_metadata.get('id') or raw.id
                if not response_id or any(type(usage.get(name)) is not int for name in ('input_tokens', 'output_tokens')):
                    raise ValueError('model_usage_missing')
            except Exception as error:
                status = 'refused' if budget_refused(error) else 'unknown'
                client.request(CALLS, call, status)
                trace.emit('result', {'status': status, 'call_ref': call, 'error_type': type(error).__name__})
                return 'refused' if status == 'refused' else 'failed'
            finally:
                trace.active_call = None
            report = client.request(CALLS, call, 'settled', {'input_tokens': usage['input_tokens'],
                                     'output_tokens': usage['output_tokens'], 'response_id': response_id})
            if report['request_status'] != 'running':
                return report['request_status']
            if isinstance(result['parsed'], dict) and result['parsing_error'] is None:
                outcome = client.request(REQUESTS, reference, 'propose', {'proposal': result['parsed']})['status']
                trace.emit('result', {'status': outcome, 'call_ref': call, 'response_id': response_id})
                return outcome
    result = client.request(REQUESTS, reference, 'fail', {'code': 'build_proposal_invalid'})
    trace.emit('result', {'status': result['status'], 'code': result['error_code']})
    return result['status']
