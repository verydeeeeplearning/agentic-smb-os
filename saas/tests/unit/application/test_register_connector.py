"""An operator registers the provider credentials of one store of a customer.

The credentials go to the secret store of the control plane; the customer database gets a connection that names them.
Nothing else ever holds them: not the request in its printed form, not the result, not the journal of what was done."""

import json
import unittest

from saas.application.dtos import AssignWorkerRequest, ProvisionTenantRequest, RegisterConnectorRequest, TenantRequest
from saas.application.errors import ConnectorRefusedError, OdooCommandError, TenantNotFoundError, UnknownProviderError
from saas.application.register_connector import ListConnectors, RegisterConnector
from saas.domain.connector import InvalidConnectorError
from saas.domain.errors import InvalidTenantStateError
from saas.domain.secret import Secret
from saas.domain.service_role import ServiceRole
from saas.tests.fakes import ROLES, World
from saas.tests.wiring import assign_worker, provision_tenant, suspend_tenant

ACCESS, SECRET = 'ACCESS-KEY-VALUE-123', 'SECRET-KEY-VALUE-456'
STORE = 'store-0001'
COLLECT = ServiceRole('operations_worker', ('agentic_smb.group_smb_operations_worker',), 'smb_operations')


def world():
    w = World()
    provision_tenant(w, roles=ROLES + (COLLECT,)).execute(ProvisionTenantRequest('k1', 'cafe1', 'starter'))
    w.admin.connector_stores['smb_os_t_cafe1'] = {STORE: 'owner@cafe1'}
    return w


def request(**changes):
    values = dict(tenant_id='cafe1', store_ref=STORE, provider='toss_place', merchant_ref='420000000001', name='성수 본점 토스',
                  credentials={'access_key': Secret(ACCESS), 'secret_key': Secret(SECRET)}, mode='mock_contract')
    values.update(changes)
    return RegisterConnectorRequest(**values)


def register(w):
    return RegisterConnector(w.registry, w.providers, w.secrets, w.admin)


class RegisterConnectorTest(unittest.TestCase):
    def test_a_request_always_says_its_mode(self):
        with self.assertRaises(TypeError):
            RegisterConnectorRequest('cafe1', STORE, 'toss_place', '420000000001', '성수 본점 토스', {'access_key': Secret(ACCESS)})

    def test_a_second_store_cannot_take_the_provider_store_of_another_and_the_keys_of_the_first_are_kept(self):
        w = world()
        w.admin.connector_stores['smb_os_t_cafe1']['store-0002'] = 'owner@cafe1'
        register(w).execute(request())
        other = {'access_key': Secret('OTHER-ACCESS-KEY'), 'secret_key': Secret('OTHER-SECRET-KEY')}
        with self.assertRaises(ConnectorRefusedError) as caught:
            register(w).execute(request(store_ref='store-0002', credentials=other))
        self.assertEqual(caught.exception.code, 'credential_reference_in_use')
        self.assertEqual(json.loads(w.secrets.get('cafe1', 'connector/toss_place/r_420000000001').reveal())['access_key'], ACCESS)
        self.assertEqual(len(w.admin.connections['smb_os_t_cafe1']), 1)

    def test_the_credentials_are_stored_in_the_control_plane_and_the_customer_database_gets_only_their_name(self):
        w = world()
        result = register(w).execute(request())
        self.assertEqual((result.tenant_id, result.provider, result.merchant_ref, result.store_ref, result.created),
                         ('cafe1', 'toss_place', '420000000001', STORE, True))
        self.assertEqual(result.credential_ref, 'control:connector/toss_place/r_420000000001')
        self.assertEqual(json.loads(w.secrets.get('cafe1', 'connector/toss_place/r_420000000001').reveal()),
                         {'access_key': ACCESS, 'secret_key': SECRET})
        connection = w.admin.connections['smb_os_t_cafe1'][result.connection_ref]
        self.assertEqual(connection, {'store_ref': STORE, 'provider': 'toss_place', 'merchant_ref': '420000000001', 'name': '성수 본점 토스',
                                      'mode': 'mock_contract', 'credential_ref': 'control:connector/toss_place/r_420000000001',
                                      'fulfilment': 'immediate', 'owner_login': 'owner@cafe1'})

    def test_no_credential_value_appears_in_the_request_the_result_or_the_journal(self):
        w = world()
        asked = request()
        result = register(w).execute(asked)
        text = repr(asked) + repr(result) + repr(list(w.journal)) + repr(w.admin.connections)
        for value in (ACCESS, SECRET):
            self.assertNotIn(value, text)

    def test_registering_again_replaces_the_credentials_and_keeps_the_one_connection(self):
        w = world()
        first = register(w).execute(request())
        second = register(w).execute(request(credentials={'access_key': Secret('NEW-ACCESS'), 'secret_key': Secret('NEW-SECRET')}))
        self.assertEqual((second.connection_ref, second.created, second.credential_ref), (first.connection_ref, False, first.credential_ref))
        self.assertEqual(len(w.admin.connections['smb_os_t_cafe1']), 1)
        self.assertEqual(json.loads(w.secrets.get('cafe1', 'connector/toss_place/r_420000000001').reveal())['access_key'], 'NEW-ACCESS')

    def test_the_fulfilment_policy_the_mode_and_the_owner_are_passed_on(self):
        w = world()
        w.admin.connector_stores['smb_os_t_cafe1'][STORE] = 'manager@cafe1'
        result = register(w).execute(request(fulfilment='deferred', owner_login='manager@cafe1'))
        connection = w.admin.connections['smb_os_t_cafe1'][result.connection_ref]
        self.assertEqual((connection['fulfilment'], connection['owner_login'], result.fulfilment, result.mode),
                         ('deferred', 'manager@cafe1', 'deferred', 'mock_contract'))

    def test_what_the_rules_refuse_reaches_neither_the_secret_store_nor_the_customer_database(self):
        cases = {
            'unknown provider': (request(provider='naver_smartstore'), UnknownProviderError),
            'store reference of another provider': (request(merchant_ref='SHOP-77'), InvalidConnectorError),
            'missing credential field': (request(credentials={'access_key': Secret(ACCESS)}), InvalidConnectorError),
            'extra credential field': (request(credentials={'access_key': Secret(ACCESS), 'secret_key': Secret(SECRET), 'token': Secret('T')}),
                                       InvalidConnectorError),
            'unknown mode': (request(mode='production'), InvalidConnectorError),
            'unknown fulfilment': (request(fulfilment='later'), InvalidConnectorError),
            'empty name': (request(name=' '), InvalidConnectorError),
            'unknown tenant': (request(tenant_id='nobody'), TenantNotFoundError),
        }
        for name, (asked, error) in cases.items():
            with self.subTest(case=name):
                w = world()
                with self.assertRaises(error) as caught:
                    register(w).execute(asked)
                self.assertNotIn(ACCESS, str(caught.exception))
                self.assertEqual([secret for secret in w.secrets.names('cafe1') if secret.startswith('connector/')], [])
                self.assertEqual(w.admin.connections.get('smb_os_t_cafe1', {}), {})

    def test_a_tenant_that_is_not_in_service_gets_no_connection(self):
        w = world()
        suspend_tenant(w).execute(TenantRequest('cafe1'))
        with self.assertRaises(InvalidTenantStateError):
            register(w).execute(request())
        self.assertEqual(w.admin.connections.get('smb_os_t_cafe1', {}), {})

    def test_a_refusal_of_the_customer_database_stores_no_credentials(self):
        w = world()
        with self.assertRaises(ConnectorRefusedError) as caught:
            register(w).execute(request(store_ref='store-9999'))
        self.assertIn('store_not_found', str(caught.exception))
        self.assertEqual([name for name in w.secrets.names('cafe1') if name.startswith('connector/')], [])

    def test_a_failing_odoo_process_stores_no_credentials(self):
        w = world()
        w.admin.fail_register = OdooCommandError('odoo shell register_connection failed')
        with self.assertRaises(OdooCommandError):
            register(w).execute(request())
        self.assertEqual([name for name in w.secrets.names('cafe1') if name.startswith('connector/')], [])

    def test_two_stores_of_one_customer_keep_separate_credentials(self):
        w = world()
        w.admin.connector_stores['smb_os_t_cafe1']['store-0002'] = 'owner@cafe1'
        first = register(w).execute(request())
        second = register(w).execute(request(store_ref='store-0002', merchant_ref='420000000002',
                                             credentials={'access_key': Secret('OTHER-ACCESS'), 'secret_key': Secret('OTHER-SECRET')}))
        self.assertNotEqual(first.credential_ref, second.credential_ref)
        self.assertEqual(ListConnectors(w.registry, w.secrets).execute(TenantRequest('cafe1')),
                         ('connector/toss_place/r_420000000001', 'connector/toss_place/r_420000000002'))


class WorkerCredentialsTest(unittest.TestCase):
    """A worker gets connector credentials through its assignment, and only when it asked for the role that collects."""

    def assign(self, w, roles):
        return assign_worker(w).execute(AssignWorkerRequest('cafe1', 'pack-schedules', 'worker-a', 60, roles))

    def test_the_collecting_role_receives_the_credentials_of_every_connection_of_its_tenant(self):
        w = world()
        register(w).execute(request())
        got = self.assign(w, ('control_worker', 'operations_worker'))
        self.assertEqual(sorted(got.connector_credentials), ['connector/toss_place/r_420000000001'])
        self.assertEqual(json.loads(got.connector_credentials['connector/toss_place/r_420000000001'].reveal())['secret_key'], SECRET)
        self.assertNotIn(SECRET, repr(got))

    def test_a_worker_that_does_not_collect_receives_none(self):
        w = world()
        register(w).execute(request())
        self.assertEqual(dict(self.assign(w, ('control_worker',)).connector_credentials), {})

    def test_a_tenant_without_a_registered_connection_gives_an_empty_set(self):
        self.assertEqual(dict(self.assign(world(), ('control_worker', 'operations_worker')).connector_credentials), {})

    def test_other_secrets_of_the_tenant_are_never_handed_out_as_connector_credentials(self):
        w = world()
        register(w).execute(request())
        got = self.assign(w, ('operations_worker',))
        self.assertTrue(all(name.startswith('connector/') for name in got.connector_credentials))
        self.assertNotIn(w.secrets.get('cafe1', 'admin_password').reveal(), [secret.reveal() for secret in got.connector_credentials.values()])


if __name__ == '__main__':
    unittest.main()
