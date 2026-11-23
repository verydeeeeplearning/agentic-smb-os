"""Inference reservations and shared model configuration."""

import json
from pathlib import Path
from typing import Annotated, TypedDict

from langchain.agents.middleware import AgentMiddleware
from langgraph.graph.message import add_messages

from .agent_trace import message_payload

ROOT = Path(__file__).resolve().parents[1]


class AgentState(TypedDict, total=False):
    messages: Annotated[list, add_messages]
    structured_response: dict
    result: dict


class InferenceBudget(AgentMiddleware):
    def __init__(self, client, run, lease, trace, max_bytes=8000):
        # A caller with a larger profile limit passes its own cap; bytes never fall below tokens, so the cap bounds both.
        self.client, self.run, self.lease, self.trace, self.max_bytes = client, run, lease, trace, max_bytes

    def wrap_model_call(self, request, handler):
        # UTF-8 bytes conservatively bound tokenized text; leave room for protocol framing.
        from langchain_core.utils.function_calling import convert_to_openai_tool
        payload = {'messages': [message_payload(m) for m in request.messages],
                   'system': message_payload(request.system_message) if request.system_message else None,
                   'tools': [convert_to_openai_tool(t) if not isinstance(t, dict) else t for t in request.tools]}
        if len(json.dumps(payload, ensure_ascii=False).encode()) > self.max_bytes:
            raise RuntimeError('model_input_limit')
        self.client.call('worker', self.run['goal_ref'], 'renew', dict(self.lease, ttl=120))
        reserved = self.client.request('sdk/runs', self.run['run_ref'], 'reserve', self.lease)
        call_ref = reserved['call_ref']
        self.trace.active_call = call_ref
        try:
            response = handler(request)
            message = response.result[0]
            usage = message.usage_metadata
            if not usage or not all(type(usage.get(k)) is int for k in ('input_tokens', 'output_tokens')):
                raise RuntimeError('model_usage_missing')
            self.client.request('sdk/calls', call_ref, 'settle', {
                'input_tokens': usage['input_tokens'], 'output_tokens': usage['output_tokens'],
                'response_id': message.response_metadata.get('id') or message.id,
            })
            return response
        except Exception:
            self.client.request('sdk/calls', call_ref, 'unknown')
            raise
        finally:
            self.trace.active_call = None


def load_model_key():
    path = ROOT / '.local/smb-os/i3/model.env'
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        name, separator, value = line.partition('=')
        if separator and name.strip() == 'OPENAI_API_KEY' and value.strip():
            return value.strip().strip('"').strip("'")
    raise RuntimeError('model_key_unavailable')
