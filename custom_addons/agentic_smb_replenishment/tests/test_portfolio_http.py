"""Portfolio service routes over real HTTP; the model messages are explicit unit stubs."""

from datetime import datetime, timedelta
from uuid import uuid4

from odoo.tests import tagged
from odoo.addons.agentic_smb.tests.http_case import SmbHttpCase

from .common import ReplenishmentFixture
from .test_portfolio_run import PortfolioFixture, RUN


@tagged('-at_install', 'post_install')
class TestPortfolioHttp(PortfolioFixture, ReplenishmentFixture, SmbHttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.make_virtual_fixture()
        expires = datetime.now() + timedelta(days=1)
        cls.worker_key = cls.native['res.users.apikeys'].with_user(cls.worker)._generate(
            'smb_replenishment', 'Unit portfolio HTTP fixture', expires)
        cls.wrong_scope_key = cls.native['res.users.apikeys'].with_user(cls.worker)._generate(
            'smb_control', 'Unit portfolio wrong scope fixture', expires)
        cls.outsider_key = cls.native['res.users.apikeys'].with_user(cls.outsider)._generate(
            'smb_replenishment', 'Unit portfolio outsider fixture', expires)

    def setUp(self):
        super().setUp()
        self.monitor_record, self.refs, _ = self.three()

    def call(self, kind, reference, command, body=None, credential=None):
        return self.url_open('/smb/v1/replenishment/' + kind + '/' + reference + '/' + command,
            json={'jsonrpc': '2.0', 'method': 'call', 'params': body or {}, 'id': 1},
            headers={'Authorization': 'Bearer ' + (credential or self.worker_key), 'Idempotency-Key': str(uuid4())})

    def start(self, **extra):
        body = dict({'sdk_versions': {'fixture': 'Unit stub; no actual model called'}, 'execution_kind': 'stub'}, **extra)
        return self.call('portfolios', self.monitor_record.public_id, 'start', body).json()['result']

    def test_http_run_reads_applies_and_finishes_with_the_native_boundary(self):
        packet = self.start()
        self.assertTrue(packet['ok'], packet.get('error'))
        self.assertFalse(packet['boundary']['external_supplier_contacted'])
        run_ref = packet['data']['run_ref']
        self.assertEqual([item['line_ref'] for item in packet['data']['facts']['lines']], self.refs)
        read = self.call('portfolio-runs', run_ref, 'read').json()['result']
        self.assertEqual((read['data']['status'], read['data']['facts_hash']), ('running', packet['data']['facts_hash']))
        run = self.worker_record(self.native[RUN].search([('public_id', '=', run_ref)]))
        decision = self.decide(run, self.order_line(self.refs[0]), self.order_line(self.refs[1], priority=2),
                               self.hold_line(self.refs[2]))
        self.trace_portfolio(run, decision)
        applied = self.call('portfolio-runs', run_ref, 'apply', {'decision': decision}).json()['result']
        self.assertTrue(applied['ok'], applied.get('error'))
        self.assertEqual([item['line_ref'] for item in applied['data']['orders']], self.refs[:2])
        self.assertEqual(len(self.tasks(self.monitor_record)), 2)
        finished = self.call('portfolio-runs', run_ref, 'finish', {'status': 'verified', 'result': decision}).json()['result']
        self.assertEqual(finished['data']['status'], 'verified')
        recovered = self.call('portfolio-runs', run_ref, 'recover').json()['result']
        self.assertEqual(recovered['data']['status'], 'verified')

    def test_http_rejection_has_a_stable_code_and_no_effect(self):
        run_ref = self.start()['data']['run_ref']
        run = self.worker_record(self.native[RUN].search([('public_id', '=', run_ref)]))
        decision = self.decide(run, self.order_line(self.refs[0], qty='9'), self.hold_line(self.refs[1]),
                               self.hold_line(self.refs[2]))
        self.trace_portfolio(run, decision)
        result = self.call('portfolio-runs', run_ref, 'apply', {'decision': decision}).json()['result']
        self.assertFalse(result['ok'])
        self.assertEqual(result['error']['code'], 'allocation_quantity_mismatch')
        self.assertFalse(self.tasks(self.monitor_record))

    def test_http_start_is_idempotent_for_the_same_key(self):
        body = {'sdk_versions': {'fixture': 'Unit stub'}, 'execution_kind': 'stub'}
        headers = {'Authorization': 'Bearer ' + self.worker_key, 'Idempotency-Key': str(uuid4())}
        url = '/smb/v1/replenishment/portfolios/' + self.monitor_record.public_id + '/start'
        first = self.url_open(url, json={'jsonrpc': '2.0', 'method': 'call', 'params': body, 'id': 1}, headers=headers).json()
        second = self.url_open(url, json={'jsonrpc': '2.0', 'method': 'call', 'params': body, 'id': 2}, headers=headers).json()
        self.assertEqual(first['result']['data']['run_ref'], second['result']['data']['run_ref'])

    def test_http_rejects_wrong_scope_outsider_identity_injection_and_unknown_commands(self):
        reference = self.monitor_record.public_id
        self.assertIn('error', self.call('portfolios', reference, 'start', {'sdk_versions': {}}, self.wrong_scope_key).json())
        outsider = self.call('portfolios', reference, 'start', {'sdk_versions': {}}, self.outsider_key).json()['result']
        self.assertFalse(outsider['ok'])
        injected = self.start(owner_id=self.owner.id)
        self.assertEqual((injected['ok'], injected['error']['code']), (False, 'invalid_fields'))
        unknown = self.call('portfolios', reference, 'cancel').json()['result']
        self.assertEqual(unknown['error']['code'], 'unsupported_action')
        self.assertFalse(self.native[RUN].search([('monitor_id', '=', self.monitor_record.id)]))

    def test_http_run_routes_are_limited_to_the_assigned_worker(self):
        run_ref = self.start()['data']['run_ref']
        self.assertFalse(self.call('portfolio-runs', run_ref, 'read', credential=self.outsider_key).json()['result']['ok'])
        self.assertEqual(self.call('portfolio-runs', run_ref, 'delete').json()['result']['error']['code'], 'unsupported_action')
        injected = self.call('portfolio-runs', run_ref, 'read', {'monitor_id': 1}).json()['result']
        self.assertEqual(injected['error']['code'], 'invalid_fields')

    def test_http_browser_cookie_does_not_replace_the_service_bearer(self):
        self.authenticate(self.worker.login, self.worker.login)
        response = self.url_open('/smb/v1/replenishment/portfolios/' + self.monitor_record.public_id + '/start',
            json={'jsonrpc': '2.0', 'method': 'call', 'params': {'sdk_versions': {}}, 'id': 1},
            headers={'Idempotency-Key': str(uuid4()), 'Sec-Fetch-Dest': 'document',
                'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-User': '?1'})
        packet = response.json()['result']
        self.assertEqual((packet['ok'], packet['error']['code']), (False, 'bearer_required'))
