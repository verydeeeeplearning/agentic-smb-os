"""Store OS bearer JSON-RPC client."""

import json
from uuid import uuid4

import requests


class ControlClient:
    def __init__(self, settings):
        self.settings = settings
        self.run_ref = str(uuid4())

    def log(self, event, **values):
        print(json.dumps({'run_ref': self.run_ref, 'event': event, **values}, ensure_ascii=False), flush=True)

    def call(self, role, reference, action, body=None, key=None):
        namespace = 'runtime/goals' if role == 'worker' else 'executor/operations'
        return self.request(namespace, reference, action, body, key, role)

    def request(self, namespace, reference, action, body=None, key=None, role='worker'):
        response = requests.post(
            self.settings['url'] + '/smb/v1/' + namespace + '/' + reference + '/' + action,
            json={'jsonrpc': '2.0', 'method': 'call', 'params': body or {}, 'id': str(uuid4())},
            headers={'Authorization': 'Bearer ' + self.settings[role + '_key'], 'Idempotency-Key': key or str(uuid4())},
            timeout=15,
        )
        response.raise_for_status()
        packet = response.json()
        if 'error' in packet:
            raise RuntimeError('control_transport_error')
        result = packet['result']
        if not result['ok']:
            raise RuntimeError(result['error']['code'])
        self.log('api.' + action, request_id=result['request_id'], resource_ref=reference)
        return result['data']
