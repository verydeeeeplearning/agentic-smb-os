"""Explicit SDK model/transport fixtures; no provider or ERP effect is called."""

import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver
from pydantic import ValidationError

from smb_runtime.authoring_worker import AuthoringFixture, execute_request
from smb_runtime.inventory_authoring import InventoryGraphProposal
from .test_inventory_graph_worker import fixture_graph


class AuthoringFixtureClient:
    def __init__(self, mode='apply_within_scope'):
        self.settings = {'url': 'http://127.0.0.1:8069'}
        self.record = {'request_ref': str(uuid4()), 'thread_ref': str(uuid4()), 'base_ref': str(uuid4()),
            'status': 'queued', 'mode': mode, 'request_text': 'Explicit SDK authoring fixture.',
            'proposal_kind': 'inventory_graph', 'profile': {'model': 'fixture', 'max_input_bytes': 32000},
            'cancelled_at': None}
        self.calls, self.events, self.logs = [], [], []
        self.patch = None
        self.revisions = 1
        self.base = {'schema_version': 3, 'workflow_type': 'inventory_replenishment', 'nodes': [], 'edges': [], 'layout': {}}

    def log(self, event, **values):
        self.logs.append((event, values))

    def request(self, namespace, reference, action, body=None, key=None):
        body = body or {}
        if action == 'read':
            return copy.deepcopy(dict(self.record, budget={'calls': len(self.calls),
                'unresolved_calls': sum(call['status'] != 'settled' for call in self.calls)}))
        if action == 'start':
            self.record['status'] = 'running'
            return {'lease_epoch': 1, 'lease_token': 'fixture-only'}
        if action == 'event':
            self.events.append(body)
            return {'event_ref': str(uuid4())}
        if action == 'draft':
            return {'base_ref': self.record['base_ref'], 'base_hash': 'fixture', 'definition': self.base}
        if action == 'rules':
            return {'proposal_kind': 'inventory_graph', 'template': fixture_graph(), 'effect_scope': 'draft_only',
                    'publication_allowed': False, 'mode': self.record['mode']}
        if action == 'reserve':
            if self.record['cancelled_at']:
                raise RuntimeError('authoring_cancelled_or_finished')
            reference = str(uuid4())
            self.calls.append({'ref': reference, 'status': 'held'})
            return {'call_ref': reference}
        if action in ('settle', 'unknown'):
            call = next(call for call in self.calls if call['ref'] == reference)
            call['status'] = 'settled' if action == 'settle' else 'unknown'
            return {'call_ref': reference, 'status': call['status']}
        if action == 'propose':
            if self.record['cancelled_at']:
                return {'patch_ref': None, 'cancelled': True}
            proposal = InventoryGraphProposal.model_validate(body['proposal']).model_dump(by_alias=True)
            if self.patch is None:
                self.patch = {'patch_ref': str(uuid4()), 'status': 'proposed',
                    'candidate_hash': hashlib.sha256(json.dumps(proposal['definition'], sort_keys=True).encode()).hexdigest(),
                    'proposal_outcome': proposal['outcome'], 'candidate': proposal['definition'],
                    'validation': {'passed': True}, 'applied_revision_ref': None}
            return {'patch_ref': self.patch['patch_ref']}
        if action == 'validate':
            if self.patch['status'] == 'proposed':
                self.patch['status'] = 'validated'
            return self.patch
        if action == 'apply':
            if self.patch['applied_revision_ref'] is None:
                self.revisions += 1
                self.patch.update(status='applied', applied_revision_ref='revision-2')
            return self.patch
        if action == 'finish':
            if body['status'] != 'paused':
                self.record.update(status='cancelled' if self.record['cancelled_at'] else body['status'], result=body['result'])
            return self.record
        raise AssertionError((namespace, action))


class TestInventoryAuthoring(unittest.TestCase):
    def test_full_graph_schema_preserves_edges_and_rejects_authority(self):
        value = {'kind': 'inventory_graph', 'outcome': 'ready', 'definition': fixture_graph(), 'explanation': 'Explicit fixture.'}
        result = InventoryGraphProposal.model_validate(value).model_dump(by_alias=True)
        self.assertEqual(result, value)
        for bad in (dict(value, definition=None), dict(value, outcome='unsupported'), dict(value, publish=True)):
            with self.assertRaises(ValidationError):
                InventoryGraphProposal.model_validate(bad)
        bad = copy.deepcopy(value)
        bad['definition']['nodes'][4]['config']['tool_key'] = 'shell'
        with self.assertRaises(ValidationError):
            InventoryGraphProposal.model_validate(bad)
        rejected = InventoryGraphProposal.model_validate(dict(value, outcome='unsupported', definition=None))
        self.assertIsNone(rejected.definition)

    def test_completed_checkpoint_closes_without_model_or_second_revision(self):
        client, saver = AuthoringFixtureClient(), InMemorySaver()
        with tempfile.TemporaryDirectory() as directory:
            execute_request(client, client.record['request_ref'], mode='stub', model=AuthoringFixture(),
                            checkpointer=saver, trace_directory=Path(directory), stop_after_execution=True)
            self.assertEqual(client.record['status'], 'running')
            self.assertEqual(client.revisions, 2)
            calls = len(client.calls)
            checkpoint = saver.get_tuple({'configurable': {'thread_id': client.record['thread_ref']}})
            self.assertTrue(checkpoint.checkpoint['channel_values']['result']['draft_changed'])
            with patch('smb_runtime.authoring_worker.authoring_model', side_effect=AssertionError('Recovery must not construct a model')):
                execute_request(client, client.record['request_ref'], mode='stub', checkpointer=saver,
                                trace_directory=Path(directory))
                execute_request(client, client.record['request_ref'], mode='stub', checkpointer=saver,
                                trace_directory=Path(directory))
            self.assertEqual(client.record['status'], 'succeeded')
            self.assertEqual(len(client.calls), calls)
            self.assertEqual(client.revisions, 2)
            names = [e['payload']['result']['name'] for e in client.events if e['kind'] == 'tool.end']
            self.assertEqual(set(names), {'read_draft', 'read_authoring_rules'})
            decisions = [e['payload'] for e in client.events if e['kind'] == 'decision']
            self.assertEqual(decisions[0]['kind'], 'inventory_graph')
            self.assertEqual(decisions[0]['definition'], client.patch['candidate'])

    def test_plan_checkpoint_restarts_without_a_new_model_and_honors_cancellation(self):
        for cancelled in (False, True):
            with self.subTest(cancelled=cancelled), tempfile.TemporaryDirectory() as directory:
                client, saver = AuthoringFixtureClient(), InMemorySaver()
                execute_request(client, client.record['request_ref'], mode='stub', model=AuthoringFixture(),
                    checkpointer=saver, trace_directory=Path(directory), stop_after_plan=True)
                calls = len(client.calls)
                if cancelled:
                    client.record['cancelled_at'] = 'fixture-cancellation'
                with patch('smb_runtime.authoring_worker.authoring_model', side_effect=AssertionError('Persisted plan must not rerun')):
                    execute_request(client, client.record['request_ref'], mode='stub', checkpointer=saver,
                                    trace_directory=Path(directory))
                self.assertEqual(len(client.calls), calls)
                self.assertEqual(client.revisions, 1 if cancelled else 2)
                self.assertEqual(client.record['status'], 'cancelled' if cancelled else 'succeeded')

    def test_unknown_usage_never_reinvokes_model(self):
        client = AuthoringFixtureClient()
        client.calls.append({'ref': 'unknown', 'status': 'unknown'})
        with tempfile.TemporaryDirectory() as directory, patch('smb_runtime.authoring_worker.authoring_model') as provider:
            with self.assertRaisesRegex(RuntimeError, 'authoring_model_usage_unresolved'):
                execute_request(client, client.record['request_ref'], mode='stub', checkpointer=InMemorySaver(),
                                trace_directory=Path(directory))
            provider.assert_not_called()
        self.assertEqual(client.revisions, 1)


if __name__ == '__main__':
    unittest.main()
