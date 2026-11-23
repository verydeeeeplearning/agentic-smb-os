from datetime import datetime, timedelta
from uuid import uuid4

from odoo import Command
from odoo.tests import new_test_user, tagged
from odoo.addons.agentic_smb.tests.http_case import SmbHttpCase

from odoo.addons.agentic_smb.models.control_record import now, signature


@tagged('-at_install', 'post_install')
class TestControlHttp(SmbHttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = new_test_user(cls.env, login='i2_http_owner', groups='agentic_smb.group_smb_manager')
        cls.worker = new_test_user(cls.env, login='i2_http_worker', groups='agentic_smb.group_smb_worker')
        cls.executor = new_test_user(cls.env, login='i2_http_executor', groups='agentic_smb.group_smb_executor')
        cls.other = new_test_user(cls.env, login='i2_http_other', groups='agentic_smb.group_smb_worker')
        cls.worker_key = cls.worker.env['res.users.apikeys'].with_user(cls.worker)._generate('smb_control', 'I2 worker', datetime.now() + timedelta(days=1))
        cls.executor_key = cls.executor.env['res.users.apikeys'].with_user(cls.executor)._generate('smb_control', 'I2 executor', datetime.now() + timedelta(days=1))
        cls.other_key = cls.other.env['res.users.apikeys'].with_user(cls.other)._generate('smb_control', 'I2 unassigned', datetime.now() + timedelta(days=1))
        cls.store = cls.env['smb.store'].with_user(cls.owner).create({
            'name': 'I2 HTTP store', 'member_ids': [Command.link(cls.worker.id), Command.link(cls.executor.id)],
        })
        env = cls.env['smb.goal'].with_user(cls.owner).env
        setup = env['smb.agent.deployment']._setup(cls.store, 'I2 HTTP fixture', '50000', str(uuid4()))
        dep = env['smb.agent.deployment'].search([('public_id', '=', setup['deployment_ref'])])
        delegation = env['smb.delegation'].search([('public_id', '=', setup['delegation_ref'])])
        cls.goal = env['smb.goal']._start(dep, delegation, 'http-intent', '10000', now(env) + timedelta(hours=1), str(uuid4()))
        cls.goal_ref = cls.goal.public_id
        cls.env['ir.config_parameter'].sudo().set_str('agentic_smb.i2_receipt_secret', 'i2-http-key')

    def _call(self, action, body=None, *, executor=False, operation=None, key=None, credential=None):
        reference = operation or self.goal_ref
        route = 'executor/operations' if executor else 'runtime/goals'
        response = self.url_open('/smb/v1/' + route + '/' + reference + '/' + action,
                                 json={'jsonrpc': '2.0', 'method': 'call', 'params': body or {}, 'id': 1},
                                 headers={'Authorization': 'Bearer ' + (credential or (self.executor_key if executor else self.worker_key)),
                                          'Idempotency-Key': key or str(uuid4())})
        packet = response.json()
        self.assertNotIn('error', packet)
        return packet['result']

    def test_header_auth_runs_complete_effect_path(self):
        lease = self._call('claim')['data']
        context = {'lease_epoch': lease['lease_epoch'], 'lease_token': lease['lease_token'], 'expected_revision': 1}
        prepared = self._call('prepare', context)
        self.assertTrue(prepared['ok'], prepared.get('error'))
        ref = prepared['data']['operation_ref']
        dispatch = self._call('dispatch', dict(context, operation_ref=ref))
        self.assertTrue(dispatch['ok'], dispatch.get('error'))
        ticket = self._call('ticket', executor=True, operation=ref)['data']
        payload = {'operation_ref': ref, 'dispatch_ref': ticket['dispatch_ref'], 'payload_hash': ticket['payload_hash'],
                   'outcome': 'confirmed', 'actual_amount_minor': '10000', 'provider_request_id': 'http-provider-1'}
        received = self._call('evidence', {'payload': payload, 'signature': signature(self.env, payload)}, executor=True, operation=ref)
        self.assertTrue(received['ok'], received.get('error'))
        self.assertEqual(self._call('read')['data']['status'], 'succeeded')
        self.assertEqual(self._call('read')['data']['budget']['committed_minor'], '10000')
        self.assertIn('operation.confirmed', [e['kind'] for e in self._call('events')['data']])

    def test_worker_and_executor_roles_cannot_replace_each_other(self):
        denied = self._call('read', credential=self.executor_key)
        self.assertFalse(denied['ok'])
        self.assertEqual(denied['error']['code'], 'role_forbidden')
        lease = self._call('claim')['data']
        prepared = self._call('prepare', {'lease_epoch': lease['lease_epoch'], 'lease_token': lease['lease_token'], 'expected_revision': 1})
        denied = self._call('ticket', executor=True, operation=prepared['data']['operation_ref'], credential=self.worker_key)
        self.assertEqual(denied['error']['code'], 'role_forbidden')

    def test_scope_and_identity_injection_are_rejected(self):
        self.assertEqual(self._call('read', credential=self.other_key)['error']['code'], 'not_found')
        denied = self._call('claim', {'ttl': 30, 'actor_id': 1, 'tenant_id': 'other'})
        self.assertFalse(denied['ok'])
        self.assertEqual(denied['error']['code'], 'invalid_fields')

    def test_browser_cookie_cannot_replace_bearer_header(self):
        self.authenticate(self.worker.login, self.worker.login)
        response = self.url_open('/smb/v1/runtime/goals/' + self.goal_ref + '/read',
                                 json={'jsonrpc': '2.0', 'method': 'call', 'params': {}, 'id': 1},
                                 headers={'Idempotency-Key': str(uuid4()), 'Sec-Fetch-Dest': 'document',
                                          'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-User': '?1'})
        packet = response.json()
        self.assertEqual(packet['result']['error']['code'], 'bearer_required')

    def test_scoped_service_key_cannot_use_general_json2_rpc(self):
        response = self.url_open('/json/2/res.partner/search_count', json={'domain': []},
                                 headers={'Authorization': 'Bearer ' + self.worker_key})
        self.assertIn(response.status_code, (401, 403))

    def test_lease_request_replay_does_not_increment_epoch(self):
        key = str(uuid4())
        first = self._call('claim', {'ttl': 30}, key=key)
        second = self._call('claim', {'ttl': 30}, key=key)
        self.assertEqual(first['data'], second['data'])
        self.assertEqual(self._call('claim', {'ttl': 10}, key=key)['error']['code'], 'idempotency_conflict')

    def test_sdk_bearer_reservation_and_usage_path(self):
        goal = self.env['smb.goal'].with_user(self.owner).browse(self.goal.id)
        goal.deployment_id._activate({'profile': 'i3-luna-1'}, goal.deployment_id.revision)
        sdk_goal = goal._start(goal.deployment_id, goal.delegation_id, 'sdk-http-intent', '10000',
                               now(goal.env) + timedelta(hours=1), str(uuid4()))
        sdk_goal._configure_agent('조회한 목표의 합성 실행과 결과를 확인합니다.')
        self.goal_ref = sdk_goal.public_id
        lease = self._call('claim')['data']

        def sdk(namespace, reference, action, params):
            response = self.url_open('/smb/v1/sdk/' + namespace + '/' + reference + '/' + action,
                                     json={'jsonrpc': '2.0', 'method': 'call', 'params': params, 'id': 1},
                                     headers={'Authorization': 'Bearer ' + self.worker_key, 'Idempotency-Key': str(uuid4())})
            result = response.json()['result']
            self.assertTrue(result['ok'], result.get('error'))
            return result['data']
        context = {k: lease[k] for k in ('lease_epoch', 'lease_token')}
        run = sdk('goals', self.goal_ref, 'start', dict(context, execution_kind='stub', sdk_versions={'langchain': 'fixture'}))
        call = sdk('runs', run['run_ref'], 'reserve', context)
        settled = sdk('calls', call['call_ref'], 'settle', {'input_tokens': 100, 'output_tokens': 20, 'response_id': 'fixture-http'})
        self.assertEqual(settled['status'], 'settled')
        self.assertEqual(sdk('goals', self.goal_ref, 'policy', {})['model_budget']['calls'], 1)

    def test_sdk_route_rejects_wrong_role_and_identity_injection(self):
        for credential, params, expected in ((self.executor_key, {}, 'role_forbidden'),
                                             (self.other_key, {}, 'not_found'),
                                             (self.worker_key, {'actor_id': 1}, 'invalid_fields')):
            response = self.url_open('/smb/v1/sdk/goals/' + self.goal_ref + '/policy',
                                     json={'jsonrpc': '2.0', 'method': 'call', 'params': params, 'id': 1},
                                     headers={'Authorization': 'Bearer ' + credential, 'Idempotency-Key': str(uuid4())})
            self.assertEqual(response.json()['result']['error']['code'], expected)

    def _knowledge_fixture(self):
        from odoo.addons.agentic_smb.models.agent_compiler import template
        env = self.env['smb.goal'].with_user(self.owner).env
        source = env['smb.knowledge.document']._register_source(self.store, 'HTTP manual', 'manual.md',
            '합성 요청 기준 금액은 10,000원입니다.'.encode(), str(uuid4()))
        source.action_convert()
        source.current_rendition_id.action_approve()
        source.current_rendition_id.action_index()
        draft = env['smb.agent.definition']._new(self.store, 'HTTP compiled', template([source.current_index_id.public_id]), str(uuid4()))
        goal_id = draft._compile().action_evaluate()['res_id']
        goal = env['smb.goal'].browse(goal_id)
        worker_goal = goal.with_user(self.worker)
        lease = worker_goal._claim(str(uuid4()), 120)
        run = worker_goal._start_agent_run(lease['lease_epoch'], lease['lease_token'], 'stub', {'sdk': 'fixture'}, str(uuid4()))
        return source, goal.public_id, run.public_id

    def _knowledge_call(self, goal_ref, action, body, credential=None):
        response = self.url_open('/smb/v1/sdk/knowledge/' + goal_ref + '/' + action,
            json={'jsonrpc': '2.0', 'method': 'call', 'params': body, 'id': 1},
            headers={'Authorization': 'Bearer ' + (credential or self.worker_key), 'Idempotency-Key': str(uuid4())})
        return response.json()['result']

    def test_knowledge_search_and_citation_use_real_http_store(self):
        source, goal, run = self._knowledge_fixture()
        result = self._knowledge_call(goal, 'search', {'run_ref': run, 'node_id': 'manual'})
        self.assertTrue(result['ok'], result.get('error'))
        hit = result['data']['hits'][0]
        decision = {'citations': [{'hit_ref': hit['hit_ref'], 'quote': '합성 요청 기준 금액은 10,000원입니다.'}]}
        checked = self._knowledge_call(goal, 'claims', {'run_ref': run, 'decision': decision})
        self.assertTrue(checked['ok'], checked.get('error'))
        self.assertEqual(checked['data']['citations'][0]['document_ref'], source.public_id)

    def test_knowledge_http_scope_and_identity_boundaries(self):
        source, goal, run = self._knowledge_fixture()
        body = {'run_ref': run, 'node_id': 'manual'}
        self.assertEqual(self._knowledge_call(goal, 'search', body, self.other_key)['error']['code'], 'not_found')
        self.assertEqual(self._knowledge_call(goal, 'search', body, self.executor_key)['error']['code'], 'role_forbidden')
        self.assertEqual(self._knowledge_call(goal, 'search', dict(body, index_refs=['forged']))['error']['code'], 'invalid_fields')
        self.assertEqual(self._knowledge_call(goal, 'search', dict(body, node_id='missing'))['error']['code'], 'knowledge_node_unavailable')

    def test_knowledge_http_rechecks_withdrawal(self):
        source, goal, run = self._knowledge_fixture()
        self.assertTrue(self._knowledge_call(goal, 'search', {'run_ref': run, 'node_id': 'manual'})['ok'])
        source.with_user(self.owner).action_withdraw()
        result = self._knowledge_call(goal, 'search', {'run_ref': run, 'node_id': 'manual'})
        self.assertFalse(result['ok'])
        self.assertEqual(result['error']['code'], 'knowledge_withdrawn')
