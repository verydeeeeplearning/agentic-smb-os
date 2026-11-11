"""ChangePackage: a new revision adds modules behind a backup, locks what was taken out, and never removes anything.
Fake ports only."""

import unittest

from saas.application.change_plan import ChangePlan
from saas.application.dtos import ChangePackageRequest, ChangeTenantPlanRequest, ProvisionPackageRequest, ProvisionTenantRequest, TenantRequest
from saas.application.errors import (OdooCommandError, PackageChangeFailedError, PackageRevisionConflictError, PackageRevisionOrderError,
                                     TenantNotFoundError)
from saas.domain.errors import (CellMismatchError, CellRefusesCustomModulesError, InvalidTenantStateError, RequiredBundleNotIncludedError,
                                UnknownBundleError)
from saas.domain.package import PackageSpec
from saas.domain.tenant import TenantStatus
from saas.tests.fakes import GROWTH, STARTER, World
from saas.tests.wiring import BUDGET, change_package, provision_tenant, resume_tenant, suspend_tenant

CORE, SALES, CRM = 'platform.core', 'shop.sales', 'crm.pipeline'
DATABASE = 'smb_os_t_cafe1'
INSTALLS = {'sale': {'sale', 'kr_sale'}, 'crm': {'crm'}}


def package(revision, *bundles, tenant_id='cafe1', **options):
    return PackageSpec(tenant_id, revision, bundles, **options)


class ChangePackageCase(unittest.TestCase):
    """A world with one active tenant cafe1 on revision 1 of a package with the platform and the sales bundle."""

    def setUp(self):
        self.world = w = World(effects=dict(INSTALLS))
        provision_tenant(w).execute_package(ProvisionPackageRequest('req-1', package(1, CORE, SALES)))
        w.journal.clear()
        self.use_case = change_package(w)

    def change(self, spec):
        return self.use_case.execute(ChangePackageRequest(spec))

    def tenant(self):
        return self.world.registry.get('cafe1')

    def modules(self):
        return self.world.databases.installed_modules(DATABASE)

    def revisions(self):
        return [spec.revision for spec in self.world.registry.list_package_specs('cafe1')]


class AddBundleTest(ChangePackageCase):
    def test_a_new_bundle_is_installed_behind_a_backup_and_the_revision_is_recorded(self):
        result = self.change(package(2, CORE, SALES, CRM))
        self.assertEqual((result.tenant.package_revision, result.tenant.status, result.installed, result.locked, result.unlocked),
                         (2, 'active', ('crm',), (), ()))
        self.assertEqual(result.tool_packs, ('crm.followup', 'shop.stock'))
        self.assertEqual(result.backup, self.world.registry.list_backups('cafe1')[0].location)
        self.assertEqual((self.modules(), self.revisions(), self.tenant().package_revision), (GROWTH, [1, 2], 2))

    def test_the_tenant_is_out_of_service_only_while_modules_are_installed(self):
        self.change(package(2, CORE, SALES, CRM))
        self.assertEqual(self.world.journal.names(), [
            'gateway_active', 'accounts_active', 'backup', 'install', 'setup', 'accounts_active', 'gateway_active',
            'issue_keys', 'secret_put', 'tool_packs', 'workflows'])
        self.assertEqual(self.world.journal[3], ('install', DATABASE, ('crm',)))

    def test_a_role_whose_module_arrived_gets_an_account_and_a_key_that_expires_with_the_others(self):
        before = self.tenant()
        self.change(package(2, CORE, SALES, CRM))
        self.assertEqual(self.tenant().service_roles, ('control_worker', 'crm_worker'))
        self.assertIn(('issue_keys', DATABASE, ('crm_worker',), before.keys_expire_at), list(self.world.journal))
        self.assertIsNotNone(self.world.secrets.get('cafe1', 'service/crm_worker'))
        self.assertEqual(self.tenant().keys_expire_at, before.keys_expire_at)

    def test_the_model_budget_follows_the_package_and_falls_back_to_the_default(self):
        self.change(package(2, CORE, SALES, model_budget_micro_usd=7_000_000))
        self.assertEqual(self.world.gateway.find_by_tenant('cafe1').monthly_limit_micro_usd, 7_000_000)
        self.change(package(3, CORE, SALES))
        self.assertEqual(self.world.gateway.find_by_tenant('cafe1').monthly_limit_micro_usd, BUDGET)


class CellPlacementTest(ChangePackageCase):
    def test_a_revision_that_names_another_cell_changes_nothing(self):
        with self.assertRaises(CellMismatchError):
            self.change(package(2, CORE, SALES, CRM, cell='cafe1cell'))
        self.assertEqual((self.revisions(), list(self.world.journal)), ([1], []))

    def test_a_revision_with_modules_made_for_the_customer_changes_nothing_in_a_cell_that_does_not_carry_them(self):
        with self.assertRaises(CellRefusesCustomModulesError):
            self.change(package(2, CORE, SALES, custom_modules=('customer_cafe1_loyalty',)))
        self.assertEqual((self.revisions(), list(self.world.journal)), ([1], []))

    def test_the_cell_is_judged_before_the_revision_number(self):
        with self.assertRaises(CellMismatchError):
            self.change(package(3, CORE, SALES, cell='cafe1cell'))  # revision 3 is also out of order, since 2 comes first
        self.assertEqual((self.revisions(), list(self.world.journal)), ([1], []))

    def test_a_customer_that_is_out_of_service_is_refused_for_that_before_the_cell_is_looked_at(self):
        suspend_tenant(self.world).execute(TenantRequest('cafe1'))
        self.world.journal.clear()
        with self.assertRaises(InvalidTenantStateError):
            self.change(package(2, CORE, SALES, cell='cafe1cell'))
        self.assertEqual((self.revisions(), list(self.world.journal)), ([1], []))


class WorkflowTest(ChangePackageCase):
    def test_a_revision_that_adds_a_workflow_writes_the_new_list_and_installs_no_module(self):
        result = self.change(package(2, CORE, SALES, workflows=('shop.daily_close',)))
        self.assertEqual((result.installed, result.backup), ((), None))
        self.assertEqual(self.world.journal[-1], ('workflows', DATABASE, ('shop.daily_close',)))

    def test_a_revision_that_drops_a_workflow_writes_the_shorter_list(self):
        self.change(package(2, CORE, SALES, workflows=('shop.daily_close',)))
        self.change(package(3, CORE, SALES))
        self.assertEqual(self.world.journal[-1], ('workflows', DATABASE, ()))  # the definitions the customer has are not removed

    def test_a_failure_while_the_workflows_are_written_leaves_the_revision_unrecorded_and_a_repeat_finishes_it(self):
        self.world.journal.fail_at['workflows'] = OdooCommandError('odoo shell install_workflows failed')
        with self.assertRaises(OdooCommandError):
            self.change(package(2, CORE, SALES, workflows=('shop.daily_close',)))
        self.assertEqual((self.revisions(), self.tenant().package_revision), ([1], 1))
        del self.world.journal.fail_at['workflows']
        self.assertEqual(self.change(package(2, CORE, SALES, workflows=('shop.daily_close',))).tenant.package_revision, 2)


class RemoveBundleTest(ChangePackageCase):
    def setUp(self):
        super().setUp()
        self.change(package(2, CORE, SALES, CRM))
        self.world.journal.clear()

    def test_a_bundle_taken_out_is_locked_and_switched_off_and_nothing_is_uninstalled(self):
        result = self.change(package(3, CORE, SALES))
        self.assertEqual((result.installed, result.locked, result.tool_packs, result.backup), ((), ('crm',), ('shop.stock',), None))
        self.assertEqual((self.modules(), self.tenant().locked_modules, self.tenant().package_revision), (GROWTH, frozenset({'crm'}), 3))
        self.assertEqual(self.world.journal.names(), ['setup', 'lock', 'tool_packs', 'workflows'])  # no suspension: nothing was installed
        self.assertEqual(self.tenant().service_roles, ('control_worker', 'crm_worker'))  # the account stays; its pack is off

    def test_a_bundle_that_comes_back_is_unlocked_without_installing_anything(self):
        self.change(package(3, CORE, SALES))
        self.world.journal.clear()
        result = self.change(package(4, CORE, SALES, CRM))
        self.assertEqual((result.installed, result.unlocked, result.tool_packs), ((), ('crm',), ('crm.followup', 'shop.stock')))
        self.assertEqual((self.tenant().locked_modules, self.revisions()), (frozenset(), [1, 2, 3, 4]))
        self.assertEqual(self.world.journal.names(), ['setup', 'unlock', 'tool_packs', 'workflows'])


class RepeatAndOrderTest(ChangePackageCase):
    def test_the_same_revision_again_changes_no_module_and_stores_nothing_new(self):
        self.change(package(2, CORE, SALES, CRM))
        self.world.journal.clear()
        result = self.change(package(2, CORE, SALES, CRM))
        self.assertEqual((result.tenant.package_revision, result.installed, self.revisions()), (2, (), [1, 2]))
        self.assertEqual(self.world.journal.names(), ['setup', 'tool_packs', 'workflows'])  # written again, so a repeat also repairs them

    def test_a_change_interrupted_after_the_revision_was_stored_is_finished_by_repeating_it(self):
        original = self.world.registry.save

        def refuse_the_new_revision(tenant):
            if tenant.package_revision == 2:
                raise RuntimeError('the registry did not answer')
            original(tenant)

        self.world.registry.save = refuse_the_new_revision
        with self.assertRaisesRegex(RuntimeError, 'did not answer'):
            self.change(package(2, CORE, SALES, CRM))
        self.assertEqual((self.tenant().package_revision, self.revisions()), (1, [1, 2]))
        self.world.registry.save = original
        self.change(package(2, CORE, SALES, CRM))
        self.assertEqual((self.tenant().package_revision, self.revisions(), self.modules()), (2, [1, 2], GROWTH))

    def test_a_revision_follows_the_latest_one_and_a_stored_revision_never_changes(self):
        refused = ((package(3, CORE, SALES, CRM), PackageRevisionOrderError),  # 2 comes first
                   (package(1, CORE, SALES, CRM), PackageRevisionConflictError),  # revision 1 is stored with other content
                   (package(2, SALES), RequiredBundleNotIncludedError), (package(2, CORE, 'shop.unknown'), UnknownBundleError))
        for spec, error in refused:
            with self.subTest(error=error.__name__):
                with self.assertRaises(error):
                    self.change(spec)
                self.assertEqual((list(self.world.journal), self.revisions(), self.tenant().package_revision), ([], [1], 1))

    def test_an_older_revision_is_not_applied_again(self):
        self.change(package(2, CORE, SALES, CRM))
        self.world.journal.clear()
        with self.assertRaises(PackageRevisionOrderError):
            self.change(package(1, CORE, SALES))
        self.assertEqual((list(self.world.journal), self.tenant().package_revision), ([], 2))

    def test_only_an_active_package_tenant_is_changed(self):
        with self.assertRaises(TenantNotFoundError):
            self.change(package(2, CORE, SALES, tenant_id='ghost'))
        provision_tenant(self.world).execute(ProvisionTenantRequest('req-2', 'cafe2', 'starter'))
        suspend_tenant(self.world).execute(TenantRequest('cafe1'))
        self.world.journal.clear()
        for spec in (package(1, CORE, SALES, tenant_id='cafe2'), package(2, CORE, SALES, CRM)):  # on a plan; suspended
            with self.subTest(tenant=spec.tenant_id):
                with self.assertRaises(InvalidTenantStateError):
                    self.change(spec)
        self.assertEqual(list(self.world.journal), [])

    def test_a_package_tenant_does_not_change_plan(self):
        w = self.world
        change_plan = ChangePlan(w.registry, w.databases, w.runner, w.admin, w.manifests, w.catalog, w.tool_pack_catalog)
        with self.assertRaises(InvalidTenantStateError):
            change_plan.execute(ChangeTenantPlanRequest('cafe1', 'growth'))
        self.assertEqual((list(w.journal), self.tenant().plan_name, self.modules()), ([], 'package', STARTER))


class FailureTest(ChangePackageCase):
    def assert_back_on_revision_1(self, status=TenantStatus.SUSPENDED):
        self.assertEqual((self.modules(), self.revisions(), self.tenant().package_revision, self.tenant().status),
                         (STARTER, [1], 1, status))
        self.assertEqual(self.world.admin.tool_packs[DATABASE], ('shop.stock',))

    def test_an_install_that_fails_puts_the_database_back_from_the_backup_and_leaves_the_tenant_out_of_service(self):
        self.world.journal.fail_at['install'] = OdooCommandError('odoo install exited with 1')
        with self.assertRaisesRegex(PackageChangeFailedError, 'exited with 1.*restored from dump/cafe1/.*stays out of service'):
            self.change(package(2, CORE, SALES, CRM))
        self.assertEqual(self.world.journal.names(), ['gateway_active', 'accounts_active', 'backup', 'install', 'drop', 'restore'])
        self.assert_back_on_revision_1()

    def test_after_an_operator_resumes_the_tenant_the_same_revision_can_be_applied(self):
        self.world.journal.fail_at['install'] = OdooCommandError('odoo install exited with 1')
        with self.assertRaises(PackageChangeFailedError):
            self.change(package(2, CORE, SALES, CRM))
        del self.world.journal.fail_at['install']
        with self.assertRaises(InvalidTenantStateError):  # still out of service
            self.change(package(2, CORE, SALES, CRM))
        resume_tenant(self.world).execute(TenantRequest('cafe1'))
        result = self.change(package(2, CORE, SALES, CRM))
        self.assertEqual((result.tenant.package_revision, result.tenant.status, self.modules(), self.revisions()), (2, 'active', GROWTH, [1, 2]))

    def test_an_install_that_does_not_bring_every_module_is_put_back_too(self):
        self.world.runner.effects['crm'] = set()  # Odoo reported success but crm is not there
        with self.assertRaisesRegex(PackageChangeFailedError, 'crm'):
            self.change(package(2, CORE, SALES, CRM))
        self.assertIn('restore', self.world.journal.names())
        self.assert_back_on_revision_1()

    def test_a_setup_step_that_fails_after_an_install_is_put_back_too(self):
        self.world.journal.fail_at['setup'] = OdooCommandError('odoo shell run_setup failed')
        with self.assertRaises(PackageChangeFailedError):
            self.change(package(2, CORE, SALES, CRM))
        self.assert_back_on_revision_1()

    def test_when_the_backup_cannot_be_restored_the_tenant_stays_out_of_service(self):
        self.world.journal.fail_at['install'] = OdooCommandError('odoo install exited with 1')
        self.world.dumps.fail_restore = RuntimeError('pg_restore failed')
        with self.assertRaisesRegex(PackageChangeFailedError, 'exited with 1.*pg_restore failed'):
            self.change(package(2, CORE, SALES, CRM))
        self.assertEqual((self.tenant().status, self.tenant().package_revision, self.revisions()), (TenantStatus.SUSPENDED, 1, [1]))

    def test_when_neither_the_backup_nor_the_resume_works_the_first_error_is_raised_and_the_second_is_noted(self):
        original = self.world.admin.set_service_accounts_active

        def refuse_to_enable(database, roles, active):
            if active:
                raise OdooCommandError('odoo shell set_accounts_active failed')
            original(database, roles, active)

        self.world.admin.set_service_accounts_active = refuse_to_enable
        self.world.dumps.fail_for[DATABASE] = RuntimeError('pg_dump failed')
        with self.assertRaisesRegex(RuntimeError, 'pg_dump failed') as caught:
            self.change(package(2, CORE, SALES, CRM))
        self.assertIn('could not be resumed either', ' '.join(caught.exception.__notes__))
        self.assertNotIn('install', self.world.journal.names())
        self.assert_back_on_revision_1()

    def test_without_a_backup_nothing_is_installed_and_the_tenant_goes_back_in_service(self):
        self.world.dumps.fail_for[DATABASE] = RuntimeError('pg_dump failed')
        with self.assertRaisesRegex(RuntimeError, 'pg_dump failed'):
            self.change(package(2, CORE, SALES, CRM))
        self.assertNotIn('install', self.world.journal.names())
        self.assert_back_on_revision_1(TenantStatus.ACTIVE)


if __name__ == '__main__':
    unittest.main()
