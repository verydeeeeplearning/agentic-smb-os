"""Operations service authorization checks with explicitly simulated merchant data."""

from datetime import datetime, timedelta
from uuid import uuid4

from odoo import Command
from odoo.tests import new_test_user, tagged
from .http_case import SmbHttpCase

from .test_operations import envelope, toss_fixture


@tagged('-at_install', 'post_install')
class TestOperationsHttp(SmbHttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.enterClassContext(toss_fixture(cls.env))
        cls.owner = new_test_user(cls.env, login='i7_http_owner', groups='agentic_smb.group_smb_manager')
        cls.worker = new_test_user(cls.env, login='i7_http_ops', groups='agentic_smb.group_smb_operations_worker')
        cls.other = new_test_user(cls.env, login='i7_http_unassigned', groups='agentic_smb.group_smb_operations_worker')
        cls.legacy = new_test_user(cls.env, login='i7_http_legacy', groups='agentic_smb.group_smb_worker')
        expires = datetime.now() + timedelta(days=1)

        def key(user, scope):
            return cls.env['res.users.apikeys'].with_user(user)._generate(scope, 'I7 unit operations fixture', expires)

        cls.worker_key = key(cls.worker, 'smb_operations')
        cls.wrong_scope_key = key(cls.worker, 'smb_control')
        cls.other_key = key(cls.other, 'smb_operations')
        cls.wrong_role_key = key(cls.legacy, 'smb_operations')
        cls.store = cls.env['smb.store'].with_user(cls.owner).create({
            'name': 'I7 HTTP public-contract fixture', 'member_ids': [Command.link(cls.worker.id), Command.link(cls.legacy.id)]})
        cls.connection = cls.env['smb.provider.connection'].with_user(cls.owner)._new(cls.store, 'I7 HTTP connector',
            '420000000001', 'mock_contract', 'local:mock-contract', str(uuid4()))
        cls.reference = cls.connection.public_id

    def call(self, command, body=None, *, credential=None, key=None):
        return self.url_open('/smb/v1/operations/connections/' + self.reference + '/' + command,
            json={'jsonrpc': '2.0', 'method': 'call', 'params': body or {}, 'id': 1},
            headers={'Authorization': 'Bearer ' + (credential or self.worker_key), 'Idempotency-Key': key or str(uuid4())})

    def test_operations_bearer_reads_and_ingests_explicit_mock_window_once(self):
        packet = self.call('read').json()['result']
        self.assertTrue(packet['ok'], packet.get('error'))
        self.assertEqual(packet['data']['source_mode'], 'mock_contract')
        body, key = {'envelope': envelope()}, str(uuid4())
        first = self.call('ingest', body, key=key).json()['result']
        self.assertTrue(first['ok'], first.get('error'))
        second = self.call('ingest', body, key=key).json()['result']
        self.assertEqual(first['data'], second['data'])
        self.assertNotIn(self.worker_key, str(first))

    def test_old_runtime_scope_and_role_do_not_authorize_provider_ingest(self):
        wrong_scope = self.call('read', credential=self.wrong_scope_key).json()
        self.assertIn('error', wrong_scope)
        self.assertNotIn('result', wrong_scope)
        wrong_role = self.call('read', credential=self.wrong_role_key).json()['result']
        self.assertFalse(wrong_role['ok'])
        self.assertEqual(wrong_role['error']['code'], 'role_forbidden')

    def test_service_key_without_store_membership_cannot_read_provider_data(self):
        packet = self.call('read', credential=self.other_key).json()['result']
        self.assertFalse(packet['ok'])
        self.assertEqual(packet['error']['code'], 'not_found')

    def test_identity_and_merchant_binding_injection_are_rejected(self):
        packet = self.call('read', {'actor_id': self.owner.id}).json()['result']
        self.assertFalse(packet['ok'])
        self.assertEqual(packet['error']['code'], 'invalid_fields')
        data = envelope()
        data['merchant_ref'] = '420000000999'
        packet = self.call('ingest', {'envelope': data}).json()['result']
        self.assertFalse(packet['ok'])
        self.assertFalse(self.connection.latest_sync_id)

    def test_browser_session_cannot_replace_operations_bearer(self):
        self.authenticate(self.worker.login, self.worker.login)
        response = self.url_open('/smb/v1/operations/connections/' + self.reference + '/read',
            json={'jsonrpc': '2.0', 'method': 'call', 'params': {}, 'id': 1},
            headers={'Idempotency-Key': str(uuid4()), 'Sec-Fetch-Dest': 'document',
                     'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-User': '?1'})
        packet = response.json()['result']
        self.assertFalse(packet['ok'])
        self.assertEqual(packet['error']['code'], 'bearer_required')
