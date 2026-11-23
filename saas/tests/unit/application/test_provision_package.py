"""ProvisionTenant for a customer package: template choice, missing modules, setup steps, tool packs, budget, the stored
revision, and what a refused or failed request leaves behind. Fake ports only."""

import unittest

from saas.application.dtos import ProvisionPackageRequest, ProvisionTenantRequest
from saas.application.errors import (IdempotencyConflictError, PackageRevisionConflictError, PackageRevisionOrderError,
                                     TemplateNotFoundError, TemplateVerificationError, TenantAlreadyExistsError)
from saas.domain.errors import (CellMismatchError, CellRefusesCustomModulesError, RequiredBundleNotIncludedError, UnknownBundleError,
                                UnknownModuleError, UnknownPlanError)
from saas.domain.package import PackageSpec
from saas.domain.tenant import TenantStatus
from saas.tests.fakes import DEDICATED_CELL, GROWTH, SHARED_CELL, STARTER, World
from saas.tests.wiring import BUDGET, provision_tenant

CORE, SALES, CRM = 'platform.core', 'shop.sales', 'crm.pipeline'
DATABASE = 'smb_os_t_cafe1'
INSTALLS = {'sale': {'sale', 'kr_sale'}, 'crm': {'crm'}}  # what Odoo adds when asked for one of these modules


def package(*bundles, tenant_id='cafe1', revision=1, **options):
    return PackageSpec(tenant_id, revision, bundles or (CORE, SALES), **options)


def request(spec=None, key='req-1'):
    return ProvisionPackageRequest(key, spec or package())


def only_templates(world, *names):
    for name in [name for name in world.databases.databases if name.startswith('smb_os_tpl_') and name not in names]:
        del world.databases.databases[name]


class ProvisionPackageTest(unittest.TestCase):
    def setUp(self):
        self.world = World(effects=INSTALLS)
        self.use_case = provision_tenant(self.world)

    def test_a_package_is_cloned_from_the_largest_template_that_fits_set_up_and_activated(self):
        result = self.use_case.execute_package(request())
        tenant = result.tenant
        self.assertTrue(result.created)
        self.assertEqual((tenant.tenant_id, tenant.plan_name, tenant.package_revision, tenant.status, tenant.database_name),
                         ('cafe1', 'package', 1, 'active', DATABASE))
        self.assertEqual(self.world.journal[0], ('clone', 'smb_os_tpl_starter', DATABASE))  # holds every module of the package
        self.assertEqual(self.world.journal.names(), ['clone', 'setup', 'initialize', 'tool_packs', 'workflows', 'secret_put', 'secret_put',
                                                      'runtime_create', 'secret_put', 'gateway_open', 'secret_put', 'secret_put'])
        self.assertEqual(self.world.registry.get('cafe1').status, TenantStatus.ACTIVE)

    def test_a_larger_package_takes_the_larger_template(self):
        self.use_case.execute_package(request(package(CORE, SALES, CRM)))
        self.assertEqual(self.world.journal[0], ('clone', 'smb_os_tpl_growth', DATABASE))
        self.assertEqual(self.world.databases.installed_modules(DATABASE), GROWTH)

    def test_the_smallest_package_copies_the_smallest_template_and_needs_no_setup(self):
        self.use_case.execute_package(request(package(CORE)))
        self.assertEqual(self.world.journal[0], ('clone', 'smb_os_tpl_core', DATABASE))
        self.assertNotIn('setup', self.world.journal.names())
        self.assertNotIn('install', self.world.journal.names())

    def test_modules_the_template_lacks_are_installed_into_the_copy_and_never_into_the_template(self):
        only_templates(self.world, 'smb_os_tpl_core')
        self.use_case.execute_package(request())
        self.assertEqual(self.world.journal[:3], [('clone', 'smb_os_tpl_core', DATABASE), ('install', DATABASE, ('sale',)),
                                                  ('setup', DATABASE, ('warehouse',))])
        self.assertEqual(self.world.databases.installed_modules(DATABASE), STARTER)
        self.assertEqual(self.world.databases.installed_modules('smb_os_tpl_core'), frozenset({'base', 'mail'}))

    def test_a_template_with_a_module_the_package_lacks_is_never_copied(self):
        only_templates(self.world, 'smb_os_tpl_growth')  # it holds crm, which this package does not have
        with self.assertRaises(TemplateNotFoundError):
            self.use_case.execute_package(request())
        self.assertEqual((self.world.registry.list_all(), list(self.world.journal)), ((), []))

    def test_the_tool_packs_are_those_of_the_bundles(self):
        self.use_case.execute_package(request(package(CORE, SALES, CRM)))
        self.use_case.execute_package(request(package(CORE, tenant_id='cafe2'), key='req-2'))
        self.assertEqual(self.world.admin.tool_packs[DATABASE], ('crm.followup', 'shop.stock'))
        self.assertEqual(self.world.admin.tool_packs['smb_os_t_cafe2'], ())

    def test_the_model_budget_of_the_package_replaces_the_default(self):
        self.use_case.execute_package(request(package(model_budget_micro_usd=5_000_000)))
        self.use_case.execute_package(request(package(tenant_id='cafe2'), key='req-2'))
        self.assertEqual(self.world.gateway.find_by_tenant('cafe1').monthly_limit_micro_usd, 5_000_000)
        self.assertEqual(self.world.gateway.find_by_tenant('cafe2').monthly_limit_micro_usd, BUDGET)

    def test_the_workflows_of_the_package_are_written_into_the_database_after_its_tool_packs(self):
        self.use_case.execute_package(request(package(workflows=('shop.daily_close',))))
        steps = [entry for entry in self.world.journal if entry[0] in ('tool_packs', 'workflows')]
        self.assertEqual(steps, [('tool_packs', DATABASE, ('shop.stock',)), ('workflows', DATABASE, ('shop.daily_close',))])

    def test_a_package_without_workflows_writes_an_empty_list_so_the_database_delivers_none(self):
        self.use_case.execute_package(request())
        self.assertIn(('workflows', DATABASE, ()), self.world.journal)

    def test_the_package_is_stored_as_revision_1_once_everything_else_worked(self):
        spec = package(model_budget_micro_usd=5_000_000)
        self.use_case.execute_package(request(spec))
        self.assertEqual(self.world.registry.list_package_specs('cafe1'), (spec,))

    def test_a_failure_stores_no_revision_and_leaves_nothing_this_call_created(self):
        for step in ('install', 'setup', 'initialize', 'workflows', 'gateway_open'):
            with self.subTest(step=step):
                world = World(effects=INSTALLS)
                only_templates(world, 'smb_os_tpl_core')
                world.journal.fail_at[step] = RuntimeError(f'boom at {step}')
                with self.assertRaisesRegex(RuntimeError, f'boom at {step}'):
                    provision_tenant(world).execute_package(request())
                self.assertIsNone(world.registry.latest_package_spec('cafe1'))
                self.assertNotIn(DATABASE, world.databases.databases)
                self.assertEqual((world.runtime.stores, world.secrets.names('cafe1')), ({}, []))
                self.assertEqual(world.registry.get('cafe1').status, TenantStatus.FAILED)

    def test_a_copy_that_does_not_end_up_with_exactly_the_modules_of_the_package_is_removed(self):
        world = World(effects={'sale': {'sale'}})  # Odoo did not add kr_sale
        only_templates(world, 'smb_os_tpl_core')
        with self.assertRaisesRegex(TemplateVerificationError, 'kr_sale'):
            provision_tenant(world).execute_package(request())
        self.assertNotIn(DATABASE, world.databases.databases)
        self.assertNotIn('setup', world.journal.names())
        self.assertEqual(world.registry.get('cafe1').status, TenantStatus.FAILED)

    def test_a_package_the_catalog_refuses_registers_nothing(self):
        refused = ((package(SALES), RequiredBundleNotIncludedError), (package(CORE, 'shop.unknown'), UnknownBundleError),
                   (package(revision=2), PackageRevisionOrderError))  # a new customer starts at revision 1
        for spec, error in refused:
            with self.subTest(error=error.__name__):
                with self.assertRaises(error):
                    self.use_case.execute_package(request(spec))
                self.assertEqual((self.world.registry.list_all(), list(self.world.journal)), ((), []))

    def test_the_same_request_key_provisions_one_tenant_only(self):
        first = self.use_case.execute_package(request())
        second = self.use_case.execute_package(request())
        self.assertEqual((first.created, second.created), (True, False))
        self.assertEqual(first.tenant, second.tenant)
        self.assertEqual(self.world.journal.names().count('clone'), 1)

    def test_the_same_key_with_another_package_or_a_second_key_for_the_tenant_is_refused_and_changes_nothing(self):
        self.use_case.execute_package(request())
        before = list(self.world.journal)
        with self.assertRaises(PackageRevisionConflictError):  # revision 1 of this customer is stored with other content
            self.use_case.execute_package(request(package(CORE, SALES, CRM)))
        with self.assertRaises(IdempotencyConflictError):
            self.use_case.execute(ProvisionTenantRequest('req-1', 'cafe1', 'starter'))
        with self.assertRaises(TenantAlreadyExistsError):
            self.use_case.execute_package(request(key='req-2'))
        self.assertEqual(list(self.world.journal), before)

    def test_a_failed_tenant_is_provisioned_again_with_a_new_key(self):
        self.world.journal.fail_at['initialize'] = RuntimeError('boom')
        with self.assertRaises(RuntimeError):
            self.use_case.execute_package(request())
        del self.world.journal.fail_at['initialize']
        other = package(CORE, SALES, CRM)  # nothing was stored, so the retry may carry another package
        result = self.use_case.execute_package(request(other, key='req-2'))
        self.assertEqual((result.tenant.status, self.world.registry.latest_package_spec('cafe1')), ('active', other))

    def test_a_failed_tenant_whose_revision_was_stored_is_retried_with_that_package_only(self):
        original, saves = self.world.registry.save, []

        def fail_the_activation_once(tenant):
            saves.append(tenant.status)
            if tenant.status is TenantStatus.ACTIVE and saves.count(TenantStatus.ACTIVE) == 1:
                raise RuntimeError('the registry did not answer')
            original(tenant)

        self.world.registry.save = fail_the_activation_once
        with self.assertRaisesRegex(RuntimeError, 'did not answer'):
            self.use_case.execute_package(request())
        self.assertEqual(self.world.registry.get('cafe1').status, TenantStatus.FAILED)
        before = list(self.world.journal)
        with self.assertRaises(PackageRevisionConflictError):
            self.use_case.execute_package(request(package(CORE, SALES, CRM), key='req-2'))
        self.assertEqual(list(self.world.journal), before)
        result = self.use_case.execute_package(request(key='req-3'))
        self.assertEqual((result.tenant.status, result.tenant.package_revision), ('active', 1))
        self.assertEqual(len(self.world.registry.list_package_specs('cafe1')), 1)


class CellPlacementTest(unittest.TestCase):
    """A customer belongs to the cell it is made in, and only a cell that carries them takes the modules made for the customer."""

    def setUp(self):
        self.world = World(effects=INSTALLS)

    def provision(self, cell, spec):
        return provision_tenant(self.world, cell=cell).execute_package(request(spec))

    def test_the_tenant_belongs_to_the_cell_it_is_made_in(self):
        self.assertEqual(self.provision(SHARED_CELL, package()).tenant.cell, 'shared')
        self.assertEqual(self.world.registry.get('cafe1').cell, 'shared')
        other = World(effects=INSTALLS)
        provision_tenant(other, cell=DEDICATED_CELL).execute_package(request(package()))
        self.assertEqual(other.registry.get('cafe1').cell, 'cafe1cell')

    def test_a_tenant_made_for_a_plan_belongs_to_the_cell_it_is_made_in_as_well(self):
        provision_tenant(self.world, cell=DEDICATED_CELL).execute(ProvisionTenantRequest('req-plan', 'cafe1', 'starter'))
        self.assertEqual(self.world.registry.get('cafe1').cell, 'cafe1cell')

    def test_a_package_that_names_another_cell_is_refused_before_anything_is_registered_or_cloned(self):
        with self.assertRaises(CellMismatchError):
            self.provision(SHARED_CELL, package(cell='cafe1cell'))
        self.assertEqual((self.world.registry.list_all(), list(self.world.journal)), ((), []))
        self.provision(DEDICATED_CELL, package(cell='cafe1cell'))                         # in the cell it names it is made

    def test_modules_made_for_the_customer_are_refused_in_a_cell_that_does_not_carry_them(self):
        spec = package(custom_modules=('customer_cafe1_loyalty',))
        with self.assertRaises(CellRefusesCustomModulesError):
            self.provision(SHARED_CELL, spec)
        self.assertEqual((self.world.registry.list_all(), list(self.world.journal)), ((), []))

    def test_a_cell_that_carries_them_still_needs_the_modules_to_exist_in_its_module_folders(self):
        with self.assertRaises(UnknownModuleError):                                          # the fake deployment has no such module
            self.provision(DEDICATED_CELL, package(custom_modules=('customer_cafe1_loyalty',)))
        self.assertEqual((self.world.registry.list_all(), list(self.world.journal)), ((), []))


class PlanRequestsStayAsTheyWereTest(unittest.TestCase):
    def setUp(self):
        self.world = World(effects=INSTALLS)
        self.use_case = provision_tenant(self.world)

    def test_a_plan_tenant_copies_the_template_of_its_plan_and_has_no_package(self):
        result = self.use_case.execute(ProvisionTenantRequest('req-1', 'cafe1', 'starter'))
        self.assertEqual((result.tenant.plan_name, result.tenant.package_revision), ('starter', None))
        self.assertEqual(self.world.journal[0], ('clone', 'smb_os_tpl_starter', DATABASE))
        self.assertFalse({'install', 'setup', 'workflows'} & set(self.world.journal.names()))  # a plan delivers no workflow
        self.assertIsNone(self.world.registry.latest_package_spec('cafe1'))

    def test_a_plan_template_that_lacks_a_module_is_still_an_error_and_is_not_repaired(self):
        self.world.databases.databases['smb_os_tpl_starter'].discard('kr_sale')
        with self.assertRaises(TemplateVerificationError):
            self.use_case.execute(ProvisionTenantRequest('req-1', 'cafe1', 'starter'))
        self.assertNotIn('install', self.world.journal.names())

    def test_the_name_kept_for_package_tenants_is_not_a_plan(self):
        with self.assertRaises(UnknownPlanError):
            self.use_case.execute(ProvisionTenantRequest('req-1', 'cafe1', 'package'))
        self.assertEqual((self.world.registry.list_all(), list(self.world.journal)), ((), []))


if __name__ == '__main__':
    unittest.main()
