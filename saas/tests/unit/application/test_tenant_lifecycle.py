"""Plan change, suspend and resume, key rotation, backup and deletion. Fake ports only.

The point of the plan-change and deletion tests is that nothing the tenant owns is removed by accident."""

import unittest
from datetime import timedelta

from saas.application.change_plan import ChangePlan
from saas.application.backup_tenant import BackupTenant
from saas.application.dtos import ChangeTenantPlanRequest, DeleteTenantRequest, ProvisionTenantRequest, TenantRequest
from saas.application.errors import (BackupRequiredError, ConfirmationMismatchError, DeletionNotAllowedError,
                                     TenantModulesMismatchError, TenantNotFoundError)
from saas.application.rotate_service_keys import RotateServiceKeys
from saas.domain.errors import InvalidTenantStateError, UnknownPlanError
from saas.domain.tenant import TenantStatus
from saas.tests.fakes import GROWTH, ROLES, STARTER, T0, World
from saas.tests.wiring import delete_tenant, provision_tenant, resume_tenant, suspend_tenant

LIFETIME = timedelta(days=90)


class Fixture:
    """A world with one active Starter tenant called cafe1 and every lifecycle use case built from it."""

    def __init__(self, plan='starter', effects=None):
        self.world = w = World(effects)
        provision_tenant(w).execute(ProvisionTenantRequest('req-1', 'cafe1', plan))
        w.journal.clear()
        self.change_plan = ChangePlan(w.registry, w.databases, w.runner, w.admin, w.manifests, w.catalog, w.tool_pack_catalog)
        self.suspend = suspend_tenant(w)
        self.resume = resume_tenant(w)
        self.rotate = RotateServiceKeys(w.registry, w.admin, w.secrets, w.clock, ROLES, key_lifetime=LIFETIME)
        self.backup = BackupTenant(w.registry, w.backups, w.clock)
        self.delete = delete_tenant(w)

    def tenant(self):
        return self.world.registry.get('cafe1')

    def calls(self):
        return self.world.journal.names()


class ChangePlanTest(unittest.TestCase):
    def test_an_upgrade_installs_the_missing_apps_and_records_the_new_plan(self):
        f = Fixture('starter')
        view = f.change_plan.execute(ChangeTenantPlanRequest('cafe1', 'growth'))
        self.assertEqual((view.plan_name, view.locked_modules), ('growth', ()))
        self.assertEqual(list(f.world.journal), [('install', 'smb_os_t_cafe1', ('crm',)),
                                                 ('tool_packs', 'smb_os_t_cafe1', ('crm.followup', 'shop.stock'))])
        self.assertEqual(f.world.databases.installed_modules('smb_os_t_cafe1'), GROWTH)

    def test_a_downgrade_locks_modules_and_never_removes_them_or_their_data(self):
        f = Fixture('growth')
        view = f.change_plan.execute(ChangeTenantPlanRequest('cafe1', 'starter'))
        self.assertEqual((view.plan_name, view.locked_modules), ('starter', ('crm',)))
        self.assertEqual(list(f.world.journal), [('lock', 'smb_os_t_cafe1', frozenset({'crm'})), ('tool_packs', 'smb_os_t_cafe1', ('shop.stock',))])
        self.assertEqual(f.world.databases.installed_modules('smb_os_t_cafe1'), GROWTH)  # still installed
        self.assertTrue(f.world.databases.exists('smb_os_t_cafe1'))
        for forbidden in ('drop', 'clone', 'uninstall', 'install'):
            self.assertNotIn(forbidden, f.calls())

    def test_upgrading_again_unlocks_without_installing_anything(self):
        f = Fixture('growth')
        f.change_plan.execute(ChangeTenantPlanRequest('cafe1', 'starter'))
        f.world.journal.clear()
        view = f.change_plan.execute(ChangeTenantPlanRequest('cafe1', 'growth'))
        self.assertEqual((view.plan_name, view.locked_modules), ('growth', ()))
        self.assertEqual(list(f.world.journal), [('unlock', 'smb_os_t_cafe1', frozenset({'crm'})),
                                                 ('tool_packs', 'smb_os_t_cafe1', ('crm.followup', 'shop.stock'))])

    def test_choosing_the_current_plan_changes_no_module_and_only_writes_the_same_tool_pack_list_again(self):
        f = Fixture('starter')
        view = f.change_plan.execute(ChangeTenantPlanRequest('cafe1', 'starter'))
        self.assertEqual((view.plan_name, list(f.world.journal)), ('starter', [('tool_packs', 'smb_os_t_cafe1', ('shop.stock',))]))

    def test_an_install_that_does_not_produce_the_plan_modules_leaves_the_tenant_on_its_old_plan(self):
        f = Fixture('starter', effects={})  # installing crm adds nothing
        with self.assertRaises(TenantModulesMismatchError) as raised:
            f.change_plan.execute(ChangeTenantPlanRequest('cafe1', 'growth'))
        self.assertIn('crm', str(raised.exception))
        self.assertEqual((f.tenant().plan_name, f.tenant().status), ('starter', TenantStatus.ACTIVE))

    def test_only_active_known_tenants_and_known_plans_are_accepted(self):
        f = Fixture('starter')
        with self.assertRaises(UnknownPlanError):
            f.change_plan.execute(ChangeTenantPlanRequest('cafe1', 'enterprise'))
        with self.assertRaises(TenantNotFoundError):
            f.change_plan.execute(ChangeTenantPlanRequest('nobody', 'growth'))
        f.suspend.execute(TenantRequest('cafe1'))
        with self.assertRaises(InvalidTenantStateError):
            f.change_plan.execute(ChangeTenantPlanRequest('cafe1', 'growth'))


class SuspendResumeTest(unittest.TestCase):
    def test_suspending_disables_only_the_service_accounts_of_the_tenant(self):
        f = Fixture('growth')
        view = f.suspend.execute(TenantRequest('cafe1'))
        self.assertEqual((view.status, view.suspended_at), ('suspended', T0))
        self.assertEqual(list(f.world.journal), [('gateway_active', 'cafe1', False),
                                                 ('accounts_active', 'smb_os_t_cafe1', ('control_worker', 'crm_worker'), False)])

    def test_resuming_enables_them_again(self):
        f = Fixture('starter')
        f.suspend.execute(TenantRequest('cafe1'))
        f.world.journal.clear()
        view = f.resume.execute(TenantRequest('cafe1'))
        self.assertEqual((view.status, view.suspended_at), ('active', None))
        self.assertEqual(list(f.world.journal), [('accounts_active', 'smb_os_t_cafe1', ('control_worker',), True),
                                                 ('gateway_active', 'cafe1', True)])

    def test_repeating_either_call_is_harmless(self):
        f = Fixture('starter')
        f.suspend.execute(TenantRequest('cafe1'))
        f.world.journal.clear()
        self.assertEqual(f.suspend.execute(TenantRequest('cafe1')).status, 'suspended')
        f.resume.execute(TenantRequest('cafe1'))
        f.world.journal.clear()
        self.assertEqual(f.resume.execute(TenantRequest('cafe1')).status, 'active')
        self.assertEqual(list(f.world.journal), [])

    def test_a_failing_odoo_call_leaves_the_status_unchanged(self):
        f = Fixture('starter')
        f.world.journal.fail_at['accounts_active'] = RuntimeError('odoo down')
        with self.assertRaises(RuntimeError):
            f.suspend.execute(TenantRequest('cafe1'))
        self.assertEqual(f.tenant().status, TenantStatus.ACTIVE)

    def test_suspending_stops_model_spending_and_resuming_allows_it_again(self):
        f = Fixture('starter')
        token = f.world.secrets.get('cafe1', 'gateway_token')
        f.suspend.execute(TenantRequest('cafe1'))
        self.assertFalse(f.world.gateway.find_by_token(token).active)
        f.resume.execute(TenantRequest('cafe1'))
        self.assertTrue(f.world.gateway.find_by_token(token).active)

    def test_a_suspension_that_failed_halfway_is_finished_by_repeating_it(self):
        f = Fixture('starter')
        token = f.world.secrets.get('cafe1', 'gateway_token')
        f.world.journal.fail_at['accounts_active'] = RuntimeError('odoo down')
        with self.assertRaises(RuntimeError):
            f.suspend.execute(TenantRequest('cafe1'))
        self.assertFalse(f.world.gateway.find_by_token(token).active)  # spending already stopped
        f.world.journal.fail_at.clear()
        self.assertEqual(f.suspend.execute(TenantRequest('cafe1')).status, 'suspended')

    def test_a_gateway_that_cannot_be_reached_leaves_the_tenant_active_and_its_accounts_untouched(self):
        f = Fixture('starter')
        f.world.journal.fail_at['gateway_active'] = RuntimeError('gateway down')
        with self.assertRaises(RuntimeError):
            f.suspend.execute(TenantRequest('cafe1'))
        self.assertEqual(f.tenant().status, TenantStatus.ACTIVE)
        self.assertNotIn('accounts_active', f.calls())

    def test_unknown_tenants_are_reported(self):
        f = Fixture('starter')
        for use_case in (f.suspend, f.resume):
            with self.assertRaises(TenantNotFoundError):
                use_case.execute(TenantRequest('nobody'))


class RotateKeysTest(unittest.TestCase):
    def test_new_keys_replace_the_stored_ones_and_the_expiry_moves(self):
        f = Fixture('growth')
        old = {name: f.world.secrets.get('cafe1', name).reveal() for name in ('service/control_worker', 'service/crm_worker')}
        f.world.clock.advance(days=30)
        view = f.rotate.execute(TenantRequest('cafe1'))
        self.assertEqual(view.keys_expire_at, T0 + timedelta(days=30) + LIFETIME)
        self.assertEqual(list(f.world.journal)[0][:3], ('issue_keys', 'smb_os_t_cafe1', ('control_worker', 'crm_worker')))
        for name, value in old.items():
            self.assertNotEqual(f.world.secrets.get('cafe1', name).reveal(), value)
        self.assertIsNotNone(f.world.secrets.get('cafe1', 'admin_password'))  # untouched

    def test_only_active_tenants_rotate(self):
        f = Fixture('starter')
        f.suspend.execute(TenantRequest('cafe1'))
        with self.assertRaises(InvalidTenantStateError):
            f.rotate.execute(TenantRequest('cafe1'))


class BackupTest(unittest.TestCase):
    def test_a_suspended_tenant_is_backed_up_and_the_record_is_kept(self):
        f = Fixture('starter')
        f.suspend.execute(TenantRequest('cafe1'))
        f.world.clock.advance(minutes=5)
        view = f.backup.execute(TenantRequest('cafe1'))
        self.assertEqual((view.kind, view.location, view.taken_at), ('cluster_snapshot', 'smb_os_bk_cafe1', T0 + timedelta(minutes=5)))
        self.assertEqual(f.world.registry.latest_backup('cafe1').location, 'smb_os_bk_cafe1')

    def test_an_active_tenant_cannot_be_snapshotted(self):
        f = Fixture('starter')
        with self.assertRaises(InvalidTenantStateError):
            f.backup.execute(TenantRequest('cafe1'))
        self.assertNotIn('backup', f.calls())


class DeleteTenantTest(unittest.TestCase):
    def suspended(self, with_backup=True):
        f = Fixture('starter')
        f.suspend.execute(TenantRequest('cafe1'))
        f.world.clock.advance(minutes=1)
        if with_backup:
            f.backup.execute(TenantRequest('cafe1'))
        f.world.journal.clear()
        return f

    def assert_untouched(self, f, status=TenantStatus.SUSPENDED):
        self.assertTrue(f.world.databases.exists('smb_os_t_cafe1'))
        self.assertEqual(f.tenant().status, status)
        self.assertNotIn('drop', f.calls())
        self.assertNotIn('secrets_deleted', f.calls())
        self.assertNotIn('runtime_drop', f.calls())
        self.assertNotIn('gateway_close', f.calls())
        self.assertIn('cafe1', f.world.runtime.stores)

    def test_a_suspended_tenant_with_a_fresh_backup_and_the_right_confirmation_is_deleted(self):
        f = self.suspended()
        view = f.delete.execute(DeleteTenantRequest('cafe1', 'cafe1'))
        self.assertEqual(view.status, 'deleted')
        self.assertFalse(f.world.databases.exists('smb_os_t_cafe1'))
        self.assertEqual(f.world.secrets.names('cafe1'), [])
        self.assertEqual(f.calls(), ['drop', 'runtime_drop', 'gateway_close', 'secrets_deleted'])

    def test_deleting_removes_the_runtime_store_and_the_gateway_token_stops_working(self):
        f = self.suspended()
        token = f.world.secrets.get('cafe1', 'gateway_token')
        f.delete.execute(DeleteTenantRequest('cafe1', 'cafe1'))
        self.assertEqual(f.world.runtime.stores, {})
        self.assertIsNone(f.world.gateway.find_by_token(token))

    def test_a_deletion_that_failed_at_the_runtime_store_is_finished_by_repeating_it(self):
        f = self.suspended()
        f.world.journal.fail_at['runtime_drop'] = RuntimeError('runtime down')
        with self.assertRaises(RuntimeError):
            f.delete.execute(DeleteTenantRequest('cafe1', 'cafe1'))
        self.assertEqual(f.tenant().status, TenantStatus.DELETING)
        f.world.journal.fail_at.clear()
        self.assertEqual(f.delete.execute(DeleteTenantRequest('cafe1', 'cafe1')).status, 'deleted')
        self.assertEqual(f.world.runtime.stores, {})

    def test_the_backup_survives_the_deletion(self):
        f = self.suspended()
        f.delete.execute(DeleteTenantRequest('cafe1', 'cafe1'))
        self.assertIsNotNone(f.world.registry.latest_backup('cafe1'))
        self.assertTrue(f.world.databases.exists('smb_os_tpl_starter'))

    def test_an_active_tenant_cannot_be_deleted(self):
        f = Fixture('starter')
        with self.assertRaises(DeletionNotAllowedError):
            f.delete.execute(DeleteTenantRequest('cafe1', 'cafe1'))
        self.assert_untouched(f, TenantStatus.ACTIVE)

    def test_without_a_backup_the_deletion_is_refused(self):
        f = self.suspended(with_backup=False)
        with self.assertRaises(BackupRequiredError):
            f.delete.execute(DeleteTenantRequest('cafe1', 'cafe1'))
        self.assert_untouched(f)

    def test_a_backup_older_than_the_suspension_is_refused(self):
        f = Fixture('starter')
        f.suspend.execute(TenantRequest('cafe1'))
        f.world.registry.add_backup('cafe1', f.world.backups.create('cafe1', 'smb_os_t_cafe1', T0 - timedelta(hours=1)))
        f.world.journal.clear()
        with self.assertRaises(BackupRequiredError):
            f.delete.execute(DeleteTenantRequest('cafe1', 'cafe1'))
        self.assert_untouched(f)

    def test_a_missing_or_wrong_confirmation_is_refused(self):
        f = self.suspended()
        for confirm in ('', 'CAFE1', 'cafe', 'yes', 'smb_os_t_cafe1'):
            with self.subTest(confirm=confirm):
                with self.assertRaises(ConfirmationMismatchError):
                    f.delete.execute(DeleteTenantRequest('cafe1', confirm))
        self.assert_untouched(f)

    def test_deleting_again_is_harmless(self):
        f = self.suspended()
        f.delete.execute(DeleteTenantRequest('cafe1', 'cafe1'))
        f.world.journal.clear()
        self.assertEqual(f.delete.execute(DeleteTenantRequest('cafe1', 'cafe1')).status, 'deleted')
        self.assertEqual(list(f.world.journal), [])

    def test_a_failed_drop_leaves_the_tenant_in_deleting_and_a_retry_finishes_it(self):
        f = self.suspended()
        f.world.databases.fail_drop = True
        with self.assertRaises(RuntimeError):
            f.delete.execute(DeleteTenantRequest('cafe1', 'cafe1'))
        self.assertEqual(f.tenant().status, TenantStatus.DELETING)
        self.assertTrue(f.world.databases.exists('smb_os_t_cafe1'))
        f.world.databases.fail_drop = False
        self.assertEqual(f.delete.execute(DeleteTenantRequest('cafe1', 'cafe1')).status, 'deleted')
        self.assertFalse(f.world.databases.exists('smb_os_t_cafe1'))

    def test_an_unknown_tenant_is_reported(self):
        f = self.suspended()
        with self.assertRaises(TenantNotFoundError):
            f.delete.execute(DeleteTenantRequest('nobody', 'nobody'))

    def test_a_deleted_tenant_id_cannot_be_provisioned_again(self):
        f = self.suspended()
        f.delete.execute(DeleteTenantRequest('cafe1', 'cafe1'))
        from saas.application.errors import TenantAlreadyExistsError
        w = f.world
        use_case = provision_tenant(w)
        with self.assertRaises(TenantAlreadyExistsError):
            use_case.execute(ProvisionTenantRequest('req-9', 'cafe1', 'starter'))
        self.assertEqual(STARTER, frozenset(w.databases.databases['smb_os_tpl_starter']))


if __name__ == '__main__':
    unittest.main()
