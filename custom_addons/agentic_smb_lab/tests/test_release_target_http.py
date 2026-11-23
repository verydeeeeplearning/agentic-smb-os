"""Release-target HTTP authorization tests with a publication-validation test double."""

from datetime import datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from odoo import Command
from odoo.tests import new_test_user, tagged
from odoo.addons.agentic_smb.tests.http_case import SmbHttpCase

from odoo.addons.agentic_smb.models.agent_profile import PROFILE
from odoo.addons.agentic_smb.models.control_record import digest


@tagged('-at_install', 'post_install')
class TestReleaseTargetHttp(SmbHttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = new_test_user(cls.env, login='i6_http_owner', groups='agentic_smb.group_smb_manager')
        cls.executor = new_test_user(cls.env, login='i6_http_executor', groups='agentic_smb.group_smb_release_executor')
        cls.worker = new_test_user(cls.env, login='i6_http_worker', groups='agentic_smb.group_smb_worker')
        cls.other = new_test_user(cls.env, login='i6_http_unassigned', groups='agentic_smb.group_smb_release_executor')
        expires = datetime.now() + timedelta(days=1)
        cls.key = cls.executor.env['res.users.apikeys'].with_user(cls.executor)._generate('smb_release', 'I6 executor fixture', expires)
        cls.other_key = cls.other.env['res.users.apikeys'].with_user(cls.other)._generate('smb_release', 'I6 nonmember fixture', expires)
        cls.worker_key = cls.worker.env['res.users.apikeys'].with_user(cls.worker)._generate('smb_control', 'I6 worker fixture', expires)
        cls.worker_release_key = cls.worker.env['res.users.apikeys'].with_user(cls.worker)._generate('smb_release', 'I6 wrong role fixture', expires)
        cls.store = cls.env['smb.store'].with_user(cls.owner).create({
            'name': 'I6 HTTP unit store', 'member_ids': [Command.link(cls.executor.id), Command.link(cls.worker.id)]})
        env = cls.env['smb.agent.deployment'].with_user(cls.owner).env
        versions = [env['smb.agent.version']._make(cls.store, {
            'name': 'I6 HTTP unit fixture ' + str(i),
            'definition': {'fixture': i, 'definition_hash': digest(['unit-definition', i]),
                'knowledge_fingerprint': digest(['unit-knowledge', i]), 'model_profile': dict(PROFILE)},
            'artifact_hash': digest(['i6-http-fixture', i]), 'execution_mode': 'synthetic', 'publication_kind': 'published_asset',
        }) for i in range(2)]
        setup = env['smb.agent.deployment']._setup(cls.store, 'I6 HTTP target', '50000', str(uuid4()), agent_version=versions[0])
        cls.deployment = env['smb.agent.deployment'].search([('public_id', '=', setup['deployment_ref'])], limit=1)
        model = env['smb.release.target.request']
        with patch.object(type(model), '_validate_release_asset', lambda record, version: version):
            cls.request_record = model._new(cls.deployment, versions[1], 'I6 HTTP synthetic unit check', str(uuid4()))
        cls.reference = cls.request_record.public_id

    def call(self, action, body=None, *, credential=None):
        response = self.url_open('/smb/v1/release-target/requests/' + self.reference + '/' + action,
            json={'jsonrpc': '2.0', 'method': 'call', 'params': body or {}, 'id': 1},
            headers={'Authorization': 'Bearer ' + (credential or self.key), 'Idempotency-Key': str(uuid4())})
        return response

    def test_release_bearer_applies_exact_target_and_replays_one_receipt(self):
        body = {'release_ref': str(uuid4()), 'operation_ref': str(uuid4()), 'lease_epoch': 1,
            'expected_revision': self.request_record.expected_revision,
            'candidate_bundle_hash': self.request_record.candidate_bundle_hash}
        with patch.object(type(self.request_record), '_validate_release_asset', lambda record, version: version):
            packet = self.call('apply', body).json()['result']
            self.assertTrue(packet['ok'], packet.get('error'))
            receipt = packet['data']
            self.assertEqual(receipt['status'], 'confirmed')
            replay = self.call('apply', body).json()['result']
            self.assertEqual(replay['data'], receipt)
        readback = self.call('read-receipt', {'operation_ref': body['operation_ref']}).json()['result']
        self.assertEqual(readback['data'], receipt)
        self.assertIsNone(self.call('read-receipt', {'operation_ref': str(uuid4())}).json()['result']['data'])
        self.assertEqual(self.env['smb.agent.deployment.snapshot'].search_count([('deployment_id', '=', self.deployment.id)]), 2)

    def test_worker_key_scope_and_worker_role_cannot_be_release_executor(self):
        wrong_scope = self.call('read', credential=self.worker_key)
        self.assertIn('error', wrong_scope.json())
        self.assertNotIn('result', wrong_scope.json())
        wrong_role = self.call('read', credential=self.worker_release_key).json()['result']
        self.assertFalse(wrong_role['ok'])
        self.assertEqual(wrong_role['error']['code'], 'role_forbidden')

    def test_release_key_for_another_store_and_identity_injection_are_denied(self):
        other = self.call('read', credential=self.other_key).json()['result']
        self.assertFalse(other['ok'])
        self.assertEqual(other['error']['code'], 'not_found')
        injection = self.call('read', {'actor_id': self.owner.id}).json()['result']
        self.assertFalse(injection['ok'])
        self.assertEqual(injection['error']['code'], 'invalid_fields')

    def test_verify_command_accepts_action_body_and_rejects_unbound_goal(self):
        packet = self.call('verify', {'goal_ref': str(uuid4()), 'action': 'apply'}).json()['result']
        self.assertFalse(packet['ok'])
        self.assertEqual(packet['error']['code'], 'release_verification_scope')

    def test_browser_cookie_cannot_replace_release_bearer(self):
        self.authenticate(self.executor.login, self.executor.login)
        response = self.url_open('/smb/v1/release-target/requests/' + self.reference + '/read',
            json={'jsonrpc': '2.0', 'method': 'call', 'params': {}, 'id': 1},
            headers={'Idempotency-Key': str(uuid4()), 'Sec-Fetch-Dest': 'document',
                'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-User': '?1'})
        result = response.json()['result']
        self.assertFalse(result['ok'])
        self.assertEqual(result['error']['code'], 'bearer_required')
