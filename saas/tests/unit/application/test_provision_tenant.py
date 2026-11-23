"""ProvisionTenant: idempotency, cleanup on failure, retry, role selection and secret hygiene. Fake ports only."""

import logging
import unittest
from datetime import timedelta

from saas.application.dtos import ProvisionTenantRequest
from saas.application.errors import (DatabaseAlreadyExistsError, IdempotencyConflictError, RuntimeStoreExistsError,
                                     TemplateVerificationError, TenantAlreadyExistsError)
from saas.domain.errors import InvalidTenantIdError, UnknownPlanError
from saas.domain.secret import Secret
from saas.domain.tenant import TenantStatus
from saas.tests.fakes import GROWTH, STARTER, T0, World
from saas.tests.wiring import BUDGET, provision_tenant

LIFETIME = timedelta(days=90)


def provision_use_case(world):
    return provision_tenant(world)


def request(key='req-1', tenant_id='cafe1', plan='starter'):
    return ProvisionTenantRequest(key, tenant_id, plan)


class ProvisionTenantTest(unittest.TestCase):
    def setUp(self):
        self.world = World()
        self.use_case = provision_use_case(self.world)

    def test_a_tenant_is_cloned_from_the_template_of_its_plan_initialised_and_activated(self):
        result = self.use_case.execute(request())
        self.assertTrue(result.created)
        tenant = result.tenant
        self.assertEqual((tenant.tenant_id, tenant.plan_name, tenant.status, tenant.database_name),
                         ('cafe1', 'starter', 'active', 'smb_os_t_cafe1'))
        self.assertEqual(self.world.journal.names(), ['clone', 'initialize', 'tool_packs', 'secret_put', 'secret_put', 'runtime_create',
                                                      'secret_put', 'gateway_open', 'secret_put', 'secret_put'])
        self.assertEqual(self.world.journal[0], ('clone', 'smb_os_tpl_starter', 'smb_os_t_cafe1'))
        self.assertEqual(self.world.registry.get('cafe1').status, TenantStatus.ACTIVE)

    def test_the_admin_password_and_one_key_per_allowed_role_are_stored_by_name(self):
        self.use_case.execute(request())
        self.assertEqual(self.world.secrets.names('cafe1'),
                         ['admin_password', 'build_gateway_token', 'gateway_token', 'runtime_dsn', 'service/control_worker'])

    def test_a_role_is_only_created_when_its_module_is_installed(self):
        starter = self.use_case.execute(request('k1', 'cafestarter', 'starter')).tenant
        growth = self.use_case.execute(request('k2', 'cafegrowth', 'growth')).tenant
        self.assertEqual(starter.service_roles, ('control_worker',))
        self.assertEqual(growth.service_roles, ('control_worker', 'crm_worker'))
        self.assertEqual(self.world.secrets.names('cafegrowth'),
                         ['admin_password', 'build_gateway_token', 'gateway_token', 'runtime_dsn', 'service/control_worker', 'service/crm_worker'])

    def test_keys_expire_after_the_configured_lifetime(self):
        result = self.use_case.execute(request())
        self.assertEqual(result.tenant.keys_expire_at, T0 + LIFETIME)
        initialize = next(entry for entry in self.world.journal if entry[0] == 'initialize')
        self.assertEqual(initialize[3], T0 + LIFETIME)

    def test_the_same_request_key_provisions_one_tenant_only(self):
        first = self.use_case.execute(request())
        second = self.use_case.execute(request())
        self.assertEqual((first.created, second.created), (True, False))
        self.assertEqual(first.tenant, second.tenant)
        self.assertEqual(self.world.journal.names().count('clone'), 1)
        self.assertEqual(len(self.world.registry.list_all()), 1)

    def test_the_same_key_with_other_content_is_refused_and_changes_nothing(self):
        self.use_case.execute(request())
        before = list(self.world.journal)
        with self.assertRaises(IdempotencyConflictError):
            self.use_case.execute(request(plan='growth'))
        self.assertEqual(list(self.world.journal), before)

    def test_a_second_key_for_an_existing_tenant_is_refused_and_changes_nothing(self):
        self.use_case.execute(request())
        before = list(self.world.journal)
        with self.assertRaises(TenantAlreadyExistsError):
            self.use_case.execute(request(key='req-2'))
        self.assertEqual(list(self.world.journal), before)

    def test_an_unknown_plan_or_a_bad_id_is_refused_before_anything_is_registered(self):
        with self.assertRaises(UnknownPlanError):
            self.use_case.execute(request(plan='enterprise'))
        with self.assertRaises(InvalidTenantIdError):
            self.use_case.execute(request(tenant_id='Bad Id'))
        self.assertEqual((self.world.registry.list_all(), list(self.world.journal)), ((), []))


class ProvisionRuntimeAndGatewayTest(unittest.TestCase):
    """Each tenant gets a private runtime store and a gateway account, and nothing of either outlives a failed provisioning."""

    def setUp(self):
        self.world = World()
        self.use_case = provision_use_case(self.world)

    def test_the_tenant_gets_a_private_runtime_store_whose_connection_string_is_kept_as_a_secret(self):
        self.use_case.execute(request())
        dsn = self.world.secrets.get('cafe1', 'runtime_dsn')
        self.assertIn('cafe1', dsn.reveal())
        self.assertEqual(list(self.world.runtime.stores), ['cafe1'])

    def test_the_tenant_gets_a_gateway_account_with_the_default_budget_and_a_token_that_works(self):
        self.use_case.execute(request())
        account = self.world.gateway.find_by_token(self.world.secrets.get('cafe1', 'gateway_token'))
        self.assertEqual((account.tenant_id, account.active, account.monthly_limit_micro_usd), ('cafe1', True, BUDGET))

    def test_the_runtime_password_and_the_gateway_token_are_new_values_nobody_else_has(self):
        self.use_case.execute(request('k1', 'cafeone'))
        self.use_case.execute(request('k2', 'cafetwo'))
        tokens = {self.world.secrets.get(tenant, 'gateway_token').reveal() for tenant in ('cafeone', 'cafetwo')}
        self.assertEqual(len(tokens), 2)
        self.assertIsNone(self.world.gateway.find_by_token(Secret('not-a-token')))

    def test_a_failure_at_the_gateway_removes_the_runtime_store_the_database_and_the_secrets(self):
        self.world.journal.fail_at['gateway_open'] = RuntimeError('boom at gateway_open')
        with self.assertRaisesRegex(RuntimeError, 'boom at gateway_open'):
            self.use_case.execute(request())
        self.assertEqual((self.world.runtime.stores, self.world.secrets.names('cafe1')), ({}, []))
        self.assertNotIn('smb_os_t_cafe1', self.world.databases.databases)
        self.assertEqual(self.world.registry.get('cafe1').status, TenantStatus.FAILED)

    def test_a_failure_at_the_runtime_store_does_not_touch_what_was_never_created(self):
        self.world.journal.fail_at['runtime_create'] = RuntimeError('boom at runtime_create')
        with self.assertRaises(RuntimeError):
            self.use_case.execute(request())
        self.assertNotIn('runtime_drop', self.world.journal.names())  # create is all or nothing, so there is nothing to drop
        self.assertNotIn('gateway_close', self.world.journal.names())

    def test_a_failure_after_the_gateway_account_was_opened_closes_it(self):
        original = self.world.secrets.put

        def refuse_token(tenant_id, name, secret):
            if name == 'gateway_token':
                raise RuntimeError('boom at token store')
            original(tenant_id, name, secret)

        self.world.secrets.put = refuse_token
        with self.assertRaises(RuntimeError):
            self.use_case.execute(request())
        self.assertIn('gateway_close', self.world.journal.names())
        self.assertEqual(self.world.runtime.stores, {})

    def test_an_existing_runtime_store_is_never_dropped_by_a_call_that_did_not_create_it(self):
        self.world.runtime.stores['cafe1'] = Secret('someone-elses')
        with self.assertRaises(RuntimeStoreExistsError):
            self.use_case.execute(request())
        self.assertIn('cafe1', self.world.runtime.stores)
        self.assertNotIn('runtime_drop', self.world.journal.names())

    def test_no_value_made_for_the_runtime_store_or_the_gateway_reaches_the_failure_text(self):
        self.world.journal.fail_at['gateway_open'] = RuntimeError('dsn was ' + 'postgresql://rt_cafe1:SECRET-3@runtime.invalid/runtime')
        with self.assertRaises(RuntimeError):
            self.use_case.execute(request())
        self.assertNotIn('SECRET-3', self.world.registry.get('cafe1').failure)


class ProvisionFailureTest(unittest.TestCase):
    def setUp(self):
        self.world = World()
        self.use_case = provision_use_case(self.world)

    def fail_at(self, step):
        self.world.journal.fail_at[step] = RuntimeError('boom at ' + step)

    def test_a_failure_after_the_clone_drops_the_database_removes_secrets_and_records_failed(self):
        self.fail_at('initialize')
        with self.assertRaisesRegex(RuntimeError, 'boom at initialize'):
            self.use_case.execute(request())
        self.assertNotIn('smb_os_t_cafe1', self.world.databases.databases)
        self.assertEqual(self.world.secrets.names('cafe1'), [])
        stored = self.world.registry.get('cafe1')
        self.assertEqual(stored.status, TenantStatus.FAILED)
        self.assertIn('boom at initialize', stored.failure)

    def test_a_failure_while_storing_secrets_also_cleans_up(self):
        self.fail_at('secret_put')
        with self.assertRaises(RuntimeError):
            self.use_case.execute(request())
        self.assertNotIn('smb_os_t_cafe1', self.world.databases.databases)
        self.assertEqual(self.world.secrets.names('cafe1'), [])
        self.assertEqual(self.world.registry.get('cafe1').status, TenantStatus.FAILED)

    def test_a_failure_that_cannot_be_recorded_still_raises_the_original_error_with_a_note(self):
        self.fail_at('initialize')
        original_save = self.world.registry.save

        def refusing(tenant):
            if tenant.status is TenantStatus.FAILED:
                raise RuntimeError('registry down')
            original_save(tenant)

        self.world.registry.save = refusing
        with self.assertRaisesRegex(RuntimeError, 'boom at initialize') as raised:
            self.use_case.execute(request())
        self.assertIn('registry down', ' '.join(raised.exception.__notes__))
        self.assertNotIn('smb_os_t_cafe1', self.world.databases.databases)  # cleanup still happened

    def test_a_template_that_does_not_match_its_plan_is_refused(self):
        self.world.databases.databases['smb_os_tpl_starter'].add('crm')
        with self.assertRaises(TemplateVerificationError) as raised:
            self.use_case.execute(request())
        self.assertIn('crm', str(raised.exception))
        self.assertNotIn('smb_os_t_cafe1', self.world.databases.databases)
        self.assertEqual(self.world.registry.get('cafe1').status, TenantStatus.FAILED)

    def test_replaying_a_failed_request_reports_the_failure_without_working_again(self):
        self.fail_at('initialize')
        with self.assertRaises(RuntimeError):
            self.use_case.execute(request())
        before = list(self.world.journal)
        replay = self.use_case.execute(request())
        self.assertEqual((replay.created, replay.tenant.status), (False, 'failed'))
        self.assertEqual(list(self.world.journal), before)

    def test_a_new_key_retries_a_failed_tenant(self):
        self.fail_at('initialize')
        with self.assertRaises(RuntimeError):
            self.use_case.execute(request())
        del self.world.journal.fail_at['initialize']
        retry = self.use_case.execute(request(key='req-2'))
        self.assertEqual((retry.created, retry.tenant.status), (True, 'active'))

    def test_a_leftover_database_is_reported_and_never_dropped_by_a_retry(self):
        self.fail_at('initialize')
        self.world.databases.fail_drop = True
        with self.assertRaises(RuntimeError):
            self.use_case.execute(request())
        self.assertIn('smb_os_t_cafe1', self.world.databases.databases)  # cleanup failed, so it is left behind
        self.assertIn('drop failed', self.world.registry.get('cafe1').failure)
        self.world.databases.fail_drop = False
        del self.world.journal.fail_at['initialize']
        with self.assertRaises(DatabaseAlreadyExistsError):  # the operator removes the leftover, not the retry
            self.use_case.execute(request(key='req-2'))
        self.assertIn('smb_os_t_cafe1', self.world.databases.databases)
        self.world.databases.drop('smb_os_t_cafe1')
        retry = self.use_case.execute(request(key='req-3'))
        self.assertEqual(retry.tenant.status, 'active')

    def test_a_database_that_already_exists_for_a_new_tenant_is_never_dropped(self):
        self.world.databases.databases['smb_os_t_cafe1'] = {'base'}  # someone else's database
        with self.assertRaises(DatabaseAlreadyExistsError):
            self.use_case.execute(request())
        self.assertIn('smb_os_t_cafe1', self.world.databases.databases)
        self.assertNotIn('drop', self.world.journal.names())
        self.assertEqual(self.world.registry.get('cafe1').status, TenantStatus.FAILED)


class SecretHygieneTest(unittest.TestCase):
    """The generated admin password and the issued keys must not leave the secret store."""

    def test_no_secret_appears_in_logs_results_or_the_stored_tenant(self):
        world = World()
        use_case = provision_use_case(world)
        with self.assertLogs('saas', level=logging.DEBUG) as logs:
            result = use_case.execute(request())
        stored = world.registry.get('cafe1')
        secrets = world.generator.issued + [world.secrets.get('cafe1', 'service/control_worker').reveal()]
        visible = '\n'.join([*logs.output, repr(result), repr(stored), str(result.tenant)])
        for secret in secrets:
            self.assertNotIn(secret, visible)

    def test_a_secret_inside_an_adapter_error_is_not_kept_in_the_failure_text_or_the_log(self):
        world = World()
        use_case = provision_use_case(world)

        def leaking_initialize(database, admin_password, roles, keys_expire_at):
            raise RuntimeError('password rejected: ' + admin_password.reveal())

        world.admin.initialize = leaking_initialize
        with self.assertLogs('saas', level=logging.DEBUG) as logs, self.assertRaises(RuntimeError):
            use_case.execute(request())
        failure = world.registry.get('cafe1').failure
        self.assertIn('password rejected', failure)
        for secret in world.generator.issued:
            self.assertNotIn(secret, failure)
            self.assertNotIn(secret, '\n'.join(logs.output))


class TemplateDriftTest(unittest.TestCase):
    def test_the_growth_template_is_checked_against_the_growth_plan(self):
        world = World()
        self.assertEqual(frozenset(world.databases.databases['smb_os_tpl_growth']), GROWTH)
        self.assertEqual(frozenset(world.databases.databases['smb_os_tpl_starter']), STARTER)
        world.databases.databases['smb_os_tpl_growth'].discard('crm')
        with self.assertRaises(TemplateVerificationError):
            provision_use_case(world).execute(request(plan='growth'))


if __name__ == '__main__':
    unittest.main()
