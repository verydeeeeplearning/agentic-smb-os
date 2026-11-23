from datetime import datetime, timedelta
from uuid import uuid4

from odoo import Command
from odoo.tests import new_test_user, tagged
from odoo.addons.agentic_smb.tests.http_case import SmbHttpCase

from odoo.addons.agentic_smb.models.agent_compiler import template


@tagged('-at_install', 'post_install')
class TestAuthoringHttp(SmbHttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = new_test_user(cls.env, login='i4a_http_owner', groups='agentic_smb.group_smb_manager')
        cls.worker = new_test_user(cls.env, login='i4a_http_worker', groups='agentic_smb.group_smb_worker')
        cls.other = new_test_user(cls.env, login='i4a_http_other', groups='agentic_smb.group_smb_worker')
        cls.executor = new_test_user(cls.env, login='i4a_http_executor', groups='agentic_smb.group_smb_executor')
        cls.keys = {user.id: user.env['res.users.apikeys'].with_user(user)._generate('smb_control', 'I4a HTTP fixture', datetime.now() + timedelta(days=1))
                    for user in (cls.worker, cls.other, cls.executor)}
        store = cls.env['smb.store'].with_user(cls.owner).create({'name': 'I4a HTTP fixture', 'member_ids': [Command.link(cls.worker.id), Command.link(cls.executor.id)]})
        env = cls.env['smb.agent.definition'].with_user(cls.owner).env
        source = env['smb.knowledge.document']._register_source(store, 'manual', 'manual.txt', '합성 요청 기준은 10,000원입니다.'.encode(), str(uuid4()))
        source.action_convert()
        source.current_rendition_id.action_approve()
        source.current_rendition_id.action_index()
        cls.draft = env['smb.agent.definition']._new(store, 'HTTP draft', template([source.current_index_id.public_id]), str(uuid4()))
        cls.record = env['smb.authoring.request']._new(cls.draft, '결과 수를 1로 바꿔 주세요.', ['manual'], 'suggest_only', str(uuid4()))

    def call(self, action, body=None, user=None, call_ref=None, key=None):
        namespace = 'calls' if call_ref else 'requests'
        response = self.url_open('/smb/v1/authoring/' + namespace + '/' + (call_ref or self.record.public_id) + '/' + action,
            json={'jsonrpc': '2.0', 'method': 'call', 'params': body or {}, 'id': 1},
            headers={'Authorization': 'Bearer ' + self.keys[(user or self.worker).id], 'Idempotency-Key': key or str(uuid4())})
        packet = response.json()
        self.assertNotIn('error', packet)
        return packet['result']

    def test_bearer_start_reserve_replay_and_usage_after_cancel(self):
        started = self.call('start', {'instance': str(uuid4()), 'execution_kind': 'stub', 'sdk_versions': {'fixture': 'HTTP'}})
        self.assertTrue(started['ok'], started.get('error'))
        lease = {k: started['data'][k] for k in ('lease_epoch', 'lease_token')}
        key = str(uuid4())
        call = self.call('reserve', lease, key=key)
        self.assertTrue(call['ok'], call.get('error'))
        self.assertEqual(call['data'], self.call('reserve', lease, key=key)['data'])
        self.record.action_cancel()
        usage = self.call('settle', {'input_tokens': 100, 'output_tokens': 10, 'response_id': 'fixture-late-http'}, call_ref=call['data']['call_ref'])
        self.assertEqual(usage['data']['status'], 'settled')
        self.assertFalse(self.call('reserve', lease)['ok'])
        self.assertEqual(self.call('read')['data']['budget']['unresolved_calls'], 0)

    def test_wrong_role_scope_and_identity_injection_are_rejected(self):
        self.assertEqual(self.call('read', user=self.other)['error']['code'], 'not_found')
        self.assertEqual(self.call('read', user=self.executor)['error']['code'], 'role_forbidden')
        self.assertEqual(self.call('start', {'instance': str(uuid4()), 'execution_kind': 'stub', 'sdk_versions': {}, 'actor_id': 1})['error']['code'], 'invalid_fields')

    def test_browser_cookie_cannot_replace_worker_bearer(self):
        self.authenticate(self.worker.login, self.worker.login)
        response = self.url_open('/smb/v1/authoring/requests/' + self.record.public_id + '/read',
            json={'jsonrpc': '2.0', 'method': 'call', 'params': {}, 'id': 1}, headers={'Idempotency-Key': str(uuid4()),
                'Sec-Fetch-Dest': 'document', 'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-User': '?1'})
        self.assertEqual(response.json()['result']['error']['code'], 'bearer_required')

    def test_reconnect_get_reads_same_request_without_starting_execution(self):
        self.authenticate(self.owner.login, self.owner.login)
        url = '/smb/v1/authoring_requests/' + self.record.public_id
        first = self.url_open(url)
        second = self.url_open(url)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json(), second.json())
        self.assertEqual(first.json()['status'], 'queued')
        self.assertEqual(first.json()['budget']['calls'], 0)
        self.assertEqual(first.json()['received_model_inputs'], 0)
