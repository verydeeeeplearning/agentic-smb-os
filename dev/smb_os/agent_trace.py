"""Synchronous synthetic-data trace sink, acknowledged by the owning Odoo DB."""

import json
import os
from pathlib import Path
from threading import RLock
from time import perf_counter
from uuid import uuid4

from langchain_core.callbacks import BaseCallbackHandler


def message_payload(message):
    content = message.content
    if isinstance(content, list):
        content = '\n'.join(block.get('text', '') for block in content if isinstance(block, dict) and block.get('type') in ('text', 'output_text'))
    return {'role': message.type, 'content': content, 'name': message.name,
            'tool_calls': getattr(message, 'tool_calls', []), 'tool_call_id': getattr(message, 'tool_call_id', None)}


class ReceivedTrace(BaseCallbackHandler):
    raise_error = True
    run_inline = True

    def __init__(self, client, run_ref, directory, namespace='sdk/runs'):
        self.client, self.run_ref, self.namespace = client, run_ref, namespace
        self.path = Path(directory) / (run_ref + '.jsonl')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = RLock()
        self.active_call = None
        self.started = {}
        self.replay_pending()

    def _write(self, item):
        with self.path.open('a', encoding='utf-8') as out:
            out.write(json.dumps(item, ensure_ascii=False, allow_nan=False) + '\n')
            out.flush()
            os.fsync(out.fileno())

    def _send(self, item):
        acknowledgement = self.client.request(self.namespace, self.run_ref, 'event',
                                              {'kind': item['kind'], 'payload': item['payload']}, item['event_key'])
        self._write({'ack': item['event_key'], 'event_ref': acknowledgement['event_ref']})

    def replay_pending(self):
        if self.path.exists():
            items = [json.loads(line) for line in self.path.read_text(encoding='utf-8').splitlines()]
            acknowledged = {item['ack'] for item in items if 'ack' in item}
            for item in items:
                if 'kind' in item and item['event_key'] not in acknowledged:
                    self._send(item)

    def emit(self, kind, payload, *, event_key=None):
        with self.lock:
            item = {'run_ref': self.run_ref, 'event_key': event_key or str(uuid4()), 'kind': kind, 'payload': payload}
            self._write(item)
            self._send(item)

    def on_chain_start(self, serialized, inputs, *, run_id, parent_run_id=None, **kwargs):
        self.emit('checkpoint', {'phase': 'start', 'name': kwargs.get('name'), 'sdk_run_id': str(run_id),
                                 'parent_run_id': str(parent_run_id) if parent_run_id else None})

    def on_chat_model_start(self, serialized, messages, *, run_id, parent_run_id=None, **kwargs):
        self.started[str(run_id)] = perf_counter()
        parameters = kwargs.get('invocation_params', {})
        self.emit('model.input', {'call_ref': self.active_call, 'sdk_run_id': str(run_id),
                                 'parent_run_id': str(parent_run_id) if parent_run_id else None,
                                 'messages': [[message_payload(m) for m in batch] for batch in messages],
                                 'tools': parameters.get('tools', []),
                                 'model': parameters.get('model', parameters.get('model_name'))})

    def on_llm_end(self, response, *, run_id, parent_run_id=None, **kwargs):
        message = response.generations[0][0].message
        usage = message.usage_metadata or {}
        self.emit('model.output', {'call_ref': self.active_call, 'sdk_run_id': str(run_id),
                                  'parent_run_id': str(parent_run_id) if parent_run_id else None,
                                  'message': message_payload(message), 'response_id': message.response_metadata.get('id') or message.id,
                                  'input_tokens': usage.get('input_tokens'), 'output_tokens': usage.get('output_tokens'),
                                  'model': message.response_metadata.get('model_name'),
                                  'elapsed_ms': round((perf_counter() - self.started.pop(str(run_id), perf_counter())) * 1000)})

    def on_llm_error(self, error, *, run_id, **kwargs):
        self.emit('model.error', {'call_ref': self.active_call, 'sdk_run_id': str(run_id), 'error_type': type(error).__name__})

    def on_tool_start(self, serialized, input_str, *, run_id, parent_run_id=None, **kwargs):
        self.emit('tool.start', {'sdk_run_id': str(run_id), 'parent_run_id': str(parent_run_id) if parent_run_id else None,
                                'name': serialized.get('name') if serialized else None, 'arguments': input_str})

    def on_tool_end(self, output, *, run_id, parent_run_id=None, **kwargs):
        self.emit('tool.end', {'sdk_run_id': str(run_id), 'parent_run_id': str(parent_run_id) if parent_run_id else None,
                              'result': message_payload(output) if hasattr(output, 'content') else output})

    def on_tool_error(self, error, *, run_id, **kwargs):
        self.emit('tool.error', {'sdk_run_id': str(run_id), 'error_type': type(error).__name__})
