"""One bounded deterministic I2 executor run; model-agent reasoning belongs to I3."""

import argparse
import json
import os
from pathlib import Path
from uuid import uuid4

import requests

from synthetic_provider import SyntheticProvider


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

    def crash(self, requested, stage):
        if requested == stage:
            self.log('fault.process_exit', stage=stage)
            os._exit(86)

    def run(self, goal_ref, *, crash_at=None, ttl=3, outcome='confirmed', lease=None):
        provider = SyntheticProvider(self.settings['provider_db'], self.settings['provider_secret'])
        goal = self.call('worker', goal_ref, 'read')
        operations = goal['operations']
        operation = operations[0] if operations else None
        if operation and operation['status'] in ('dispatched', 'unknown'):
            self.log('recovery.lookup_existing', operation_ref=operation['operation_ref'], dispatch_ref=operation['dispatch_ref'])
            receipt = provider.lookup(operation['operation_ref'])
            self.call('executor', operation['operation_ref'], 'unknown')
            if receipt is None:
                if goal['status'] == 'cancelled':
                    self.log('recovery.not_found_preserved_unknown')
                    return self.call('worker', goal_ref, 'read')
                ticket = self.call('executor', operation['operation_ref'], 'ticket')
                if not ticket['same_request_retry_supported']:
                    self.log('recovery.no_safe_replay')
                    return self.call('worker', goal_ref, 'read')
                self.log('recovery.same_request_replay', operation_ref=operation['operation_ref'])
                receipt = provider.execute(ticket, outcome)
            self.call('executor', operation['operation_ref'], 'evidence', receipt)
        elif goal['status'] in ('succeeded', 'failed', 'cancelled') or (operation and operation['status'] in ('confirmed', 'rejected', 'aborted')):
            self.log('goal.already_terminal', status=goal['status'])
        else:
            lease = lease or self.call('worker', goal_ref, 'claim', {'ttl': ttl})
            goal = self.call('worker', goal_ref, 'read')
            context = {'lease_epoch': lease['lease_epoch'], 'lease_token': lease['lease_token'], 'expected_revision': goal['revision']}
            operation = self.call('worker', goal_ref, 'prepare', context)
            self.log('operation.prepared', operation_ref=operation['operation_ref'], lease_epoch=lease['lease_epoch'])
            self.crash(crash_at, 'after-prepare')
            operation = self.call('worker', goal_ref, 'dispatch', dict(context, operation_ref=operation['operation_ref']))
            self.log('operation.authorized', operation_ref=operation['operation_ref'], dispatch_ref=operation['dispatch_ref'])
            self.crash(crash_at, 'after-authorize')
            ticket = self.call('executor', operation['operation_ref'], 'ticket')
            receipt = provider.lookup(operation['operation_ref'])
            if receipt is None:
                if not ticket['send_allowed']:
                    raise RuntimeError('existing_ticket_requires_recovery')
                receipt = provider.execute(ticket, outcome)
            self.log('provider.effect_persisted', operation_ref=operation['operation_ref'], outcome=receipt['payload']['outcome'])
            self.crash(crash_at, 'after-provider')
            self.call('executor', operation['operation_ref'], 'evidence', receipt)
        result = self.call('worker', goal_ref, 'read')
        self.log('run.finished', goal_ref=goal_ref, status=result['status'], snapshot_ref=result['deployment_snapshot_ref'])
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--goal', required=True)
    parser.add_argument('--ttl', type=int, default=3)
    parser.add_argument('--crash-at', choices=['after-prepare', 'after-authorize', 'after-provider'])
    parser.add_argument('--outcome', choices=['confirmed', 'rejected'], default='confirmed')
    args = parser.parse_args()
    settings = json.loads(args.config.read_text(encoding='utf-8-sig'))
    if settings['url'] != 'http://127.0.0.1:8069':
        raise SystemExit('I2 fixture worker is restricted to the local development server')
    client = ControlClient(settings)
    try:
        client.run(args.goal, crash_at=args.crash_at, ttl=args.ttl, outcome=args.outcome)
    except (RuntimeError, requests.RequestException) as exc:
        client.log('run.failed', error=type(exc).__name__, code=str(exc) if isinstance(exc, RuntimeError) else 'transport_error')
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
