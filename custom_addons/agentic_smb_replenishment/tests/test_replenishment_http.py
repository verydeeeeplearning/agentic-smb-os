"""Dedicated bearer scope never grants a browser or a legacy worker native ERP effects."""

from datetime import datetime, timedelta
from uuid import uuid4

from odoo.tests import new_test_user, tagged
from odoo.addons.agentic_smb.tests.http_case import SmbHttpCase
from odoo.addons.agentic_smb.api.records import BOUNDARY as CORE_BOUNDARY, ControlError, now

from .common import ReplenishmentFixture


@tagged('-at_install', 'post_install')
class TestReplenishmentHttp(ReplenishmentFixture, SmbHttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.make_virtual_fixture()
        cls.legacy = new_test_user(cls.native, login='replenishment_legacy_' + uuid4().hex[:8],
            groups='agentic_smb.group_smb_worker', company_id=cls.virtual_company.id)
        cls.store.sudo().write({'member_ids': [(4, cls.legacy.id)]})
        expires = datetime.now() + timedelta(days=1)

        def key(user, scope):
            return cls.native['res.users.apikeys'].with_user(user)._generate(scope, 'Virtual ERP HTTP unit fixture', expires)

        cls.worker_key = key(cls.worker, 'smb_replenishment')
        cls.wrong_scope_key = key(cls.worker, 'smb_control')
        cls.legacy_key = key(cls.legacy, 'smb_replenishment')
        cls.outsider_key = key(cls.outsider, 'smb_replenishment')
        cls.goal = cls.native['smb.replenishment.task'].with_user(cls.owner)._new(cls.environment,
            '12', '20000', now(cls.env) + timedelta(hours=2), str(uuid4()))
        cls.reference = cls.goal.public_id

    def call(self, command, body=None, *, credential=None, namespace='tasks', reference=None):
        return self.url_open('/smb/v1/replenishment/' + namespace + '/' + (reference or self.reference) + '/' + command,
            json={'jsonrpc': '2.0', 'method': 'call', 'params': body or {}, 'id': 1},
            headers={'Authorization': 'Bearer ' + (credential or self.worker_key), 'Idempotency-Key': str(uuid4())})

    def test_dedicated_service_reads_inventory_and_starts_explicit_stub_run(self):
        packet = self.call('read').json()['result']
        self.assertTrue(packet['ok'], packet.get('error'))
        self.assertEqual(packet['data']['inventory']['onhand'], 2)
        self.assertEqual(packet['data']['inventory']['new_order_qty'], 10)
        self.assertFalse(packet['data']['boundary']['external_supplier_contacted'])
        started = self.call('start', {'sdk_versions': {'fixture': 'No actual model'}, 'execution_kind': 'stub'}).json()['result']
        self.assertTrue(started['ok'], started.get('error'))
        self.assertEqual(started['data']['execution_kind'], 'stub')
        self.assertNotIn(self.worker_key, str(started))

    def test_optional_native_addon_preserves_legacy_synthetic_http_boundary(self):
        env = self.native['smb.goal'].with_user(self.owner).env
        setup = env['smb.agent.deployment']._setup(self.store, 'Legacy synthetic boundary fixture', '50000', str(uuid4()))
        deployment = env['smb.agent.deployment'].search([('public_id', '=', setup['deployment_ref'])])
        delegation = env['smb.delegation'].search([('public_id', '=', setup['delegation_ref'])])
        goal = env['smb.goal']._start(deployment, delegation, 'unit-legacy-boundary', '10000',
            now(env) + timedelta(hours=1), str(uuid4()))
        credential = self.native['res.users.apikeys'].with_user(self.legacy)._generate(
            'smb_control', 'Legacy boundary unit fixture', datetime.now() + timedelta(days=1))
        response = self.url_open('/smb/v1/runtime/goals/' + goal.public_id + '/read',
            json={'jsonrpc': '2.0', 'method': 'call', 'params': {}, 'id': 1},
            headers={'Authorization': 'Bearer ' + credential, 'Idempotency-Key': str(uuid4())})
        packet = response.json()['result']
        self.assertTrue(packet['ok'], packet.get('error'))
        self.assertEqual(packet['boundary'], CORE_BOUNDARY)
        native = self.call('read').json()['result']
        self.assertTrue(native['ok'], native.get('error'))
        self.assertTrue(native['boundary']['native_purchase_and_stock'])
        self.assertNotEqual(native['boundary'], packet['boundary'])

    def test_the_response_boundary_names_the_virtual_mode(self):
        read = self.call('read').json()['result']
        self.assertEqual((read['boundary']['mode'], read['data']['policy']['mode']), ('virtual_erp', 'virtual_erp'))
        started = self.call('start', {'sdk_versions': {'fixture': 'No actual model'}, 'execution_kind': 'stub'}).json()['result']
        self.assertTrue(started['ok'], started.get('error'))
        self.assertEqual(started['boundary']['mode'], 'virtual_erp')

    def test_wrong_scope_role_or_unassigned_store_cannot_read_task(self):
        self.assertIn('error', self.call('read', credential=self.wrong_scope_key).json())
        role = self.call('read', credential=self.legacy_key).json()['result']
        self.assertFalse(role['ok'])
        self.assertEqual(role['error']['code'], 'role_forbidden')
        outsider = self.call('read', credential=self.outsider_key).json()['result']
        self.assertFalse(outsider['ok'])
        self.assertEqual(outsider['error']['code'], 'not_found')

    def test_identity_or_physical_arrival_injection_is_not_a_worker_command(self):
        packet = self.call('read', {'owner_id': self.owner.id}).json()['result']
        self.assertFalse(packet['ok'])
        self.assertEqual(packet['error']['code'], 'invalid_fields')
        arrival = self.call('arrival', {'external_ref': 'forged', 'quantity': '10'}).json()['result']
        self.assertFalse(arrival['ok'])
        self.assertEqual(arrival['error']['code'], 'unsupported_action')
        self.assertFalse(self.goal.arrival_ids)
        self.assertFalse(self.goal.purchase_id)

    def test_browser_cookie_does_not_replace_explicit_replenishment_bearer(self):
        self.authenticate(self.worker.login, self.worker.login)
        response = self.url_open('/smb/v1/replenishment/tasks/' + self.reference + '/read',
            json={'jsonrpc': '2.0', 'method': 'call', 'params': {}, 'id': 1},
            headers={'Idempotency-Key': str(uuid4()), 'Sec-Fetch-Dest': 'document', 'Sec-Fetch-Mode': 'navigate',
                     'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-User': '?1'})
        packet = response.json()['result']
        self.assertFalse(packet['ok'])
        self.assertEqual(packet['error']['code'], 'bearer_required')


@tagged('-at_install', 'post_install')
class TestCustomerReplenishmentHttp(ReplenishmentFixture, SmbHttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.env.ref('base.main_company').sudo()
        company.currency_id = cls.env.ref('base.KRW').sudo()
        parts = cls.build_environment(company, mode='customer_erp', public_master=True)
        cls.parts, cls.native, cls.owner, cls.worker = parts, parts.native, parts.owner, parts.worker
        cls.worker_key = cls.native['res.users.apikeys'].with_user(cls.worker)._generate(
            'smb_replenishment', 'Customer ERP HTTP unit fixture', datetime.now() + timedelta(days=1))
        goal = cls.native['smb.replenishment.task'].with_user(cls.owner)._new(parts.environment,
            '12', '20000', now(cls.env) + timedelta(hours=parts.environment.deadline_hours), str(uuid4()))
        cls.reference = goal.public_id

    def call(self, command, body=None):
        return self.url_open('/smb/v1/replenishment/tasks/' + self.reference + '/' + command,
            json={'jsonrpc': '2.0', 'method': 'call', 'params': body or {}, 'id': 1},
            headers={'Authorization': 'Bearer ' + self.worker_key, 'Idempotency-Key': str(uuid4())})

    def test_the_worker_sees_a_pending_approval_and_cannot_decide_it(self):
        self.switch_environment(self.parts)
        task = self.native['smb.replenishment.task'].search([('public_id', '=', self.reference)])
        self.step(task, 'order', '12')
        approval = task.approval_ids
        read = self.call('read').json()['result']
        self.assertTrue(read['ok'], read.get('error'))
        self.assertEqual((read['data']['approval']['status'], read['data']['purchase']['state'], read['data']['reason']), ('pending', 'draft', 'approval_pending'))
        self.assertEqual(read['data']['approval']['approval_ref'], approval.public_id)
        with self.assertRaises(ControlError) as caught:
            approval.with_user(self.worker)._approve()
        self.assertEqual(caught.exception.code, 'decider_function_missing')
        self.assertEqual((approval.status, task.purchase_id.state), ('pending', 'draft'))

    def test_the_response_boundary_names_the_customer_mode(self):
        read = self.call('read').json()['result']
        self.assertTrue(read['ok'], read.get('error'))
        self.assertEqual((read['boundary']['mode'], read['data']['policy']['mode']), ('customer_erp', 'customer_erp'))
        self.assertFalse(read['boundary']['external_supplier_contacted'])
        started = self.call('start', {'sdk_versions': {'fixture': 'No actual model'}, 'execution_kind': 'stub'}).json()['result']
        self.assertTrue(started['ok'], started.get('error'))
        self.assertEqual(started['boundary']['mode'], 'customer_erp')
        self.assertEqual(started['data']['profile']['prompt_version'], 'customer-replenishment@3')
        run = self.url_open('/smb/v1/replenishment/runs/' + started['data']['run_ref'] + '/read',
            json={'jsonrpc': '2.0', 'method': 'call', 'params': {}, 'id': 1},
            headers={'Authorization': 'Bearer ' + self.worker_key, 'Idempotency-Key': str(uuid4())}).json()['result']
        self.assertTrue(run['ok'], run.get('error'))
        self.assertEqual((run['boundary']['mode'], run['data']['boundary']['mode']), ('customer_erp', 'customer_erp'))
