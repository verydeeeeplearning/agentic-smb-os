"""The tool packs a tenant may run: written when a tenant is provisioned and when its plan changes. Fake ports only."""

import unittest

from saas.application.dtos import ChangeTenantPlanRequest, PlanToolPacksRequest, ProvisionTenantRequest, TenantRequest
from saas.application.change_plan import ChangePlan
from saas.application.errors import TenantModulesMismatchError
from saas.application.plan_tool_packs import ShowPlanToolPacks
from saas.domain.errors import ToolPackModulesMissingError, UnknownPlanError, UnknownToolPackError
from saas.domain.plan import PlanCatalog, PlanTier
from saas.domain.tenant import TenantStatus
from saas.domain.tool_pack import ToolPackCatalog, ToolPackSpec
from saas.tests.fakes import World
from saas.tests.wiring import provision_tenant, suspend_tenant

DATABASE = 'smb_os_t_cafe1'
STARTER_PACKS = ('shop.stock',)
GROWTH_PACKS = ('crm.followup', 'shop.stock')


def request(key='req-1', tenant_id='cafe1', plan='starter'):
    return ProvisionTenantRequest(key, tenant_id, plan)


class Catalogs:
    """Replace one catalog of the world while the rest stays as it is."""

    def __init__(self, plans=None, packs=None):
        self._plans, self._packs = plans, packs

    def load(self):
        return self._plans if self._plans is not None else self._packs


class ProvisionWritesToolPacksTest(unittest.TestCase):
    def setUp(self):
        self.world = World()
        self.provision = provision_tenant(self.world)

    def test_the_packs_of_the_plan_are_written_to_the_new_database_right_after_it_is_initialised(self):
        self.provision.execute(request())
        names = self.world.journal.names()
        self.assertEqual(self.world.admin.tool_packs, {DATABASE: STARTER_PACKS})
        self.assertEqual(names[:3], ['clone', 'initialize', 'tool_packs'])
        self.assertEqual(self.world.journal[2], ('tool_packs', DATABASE, STARTER_PACKS))

    def test_a_plan_that_adds_packs_in_a_later_tier_gets_the_earlier_ones_too(self):
        self.provision.execute(request('k2', 'cafegrowth', 'growth'))
        self.assertEqual(self.world.admin.tool_packs['smb_os_t_cafegrowth'], GROWTH_PACKS)

    def test_a_plan_listing_a_pack_its_modules_cannot_run_fails_the_tenant_and_removes_what_was_created(self):
        plans = PlanCatalog((PlanTier('starter', ('sale',), ('crm.followup',)),))  # crm is not installed by this plan
        use_case = provision_tenant(self.world, catalog=Catalogs(plans=plans))
        with self.assertRaises(ToolPackModulesMissingError):
            use_case.execute(request())
        self.assertEqual(self.world.registry.get('cafe1').status, TenantStatus.FAILED)
        self.assertFalse(self.world.databases.exists(DATABASE))
        self.assertEqual(self.world.admin.tool_packs, {})

    def test_a_failure_while_writing_the_packs_fails_the_tenant_and_removes_the_database(self):
        self.world.journal.fail_at['tool_packs'] = RuntimeError('odoo shell failed')
        with self.assertRaises(RuntimeError):
            self.provision.execute(request())
        self.assertEqual(self.world.registry.get('cafe1').status, TenantStatus.FAILED)
        self.assertFalse(self.world.databases.exists(DATABASE))
        self.assertEqual(self.world.secrets.names('cafe1'), [])

    def test_repeating_the_request_does_not_write_the_packs_again(self):
        self.provision.execute(request())
        self.provision.execute(request())
        self.assertEqual(self.world.journal.names().count('tool_packs'), 1)


class ChangePlanWritesToolPacksTest(unittest.TestCase):
    def fixture(self, plan='starter', effects=None):
        world = World(effects)
        provision_tenant(world).execute(request(plan=plan))
        world.journal.clear()
        change = ChangePlan(world.registry, world.databases, world.runner, world.admin, world.manifests, world.catalog, world.tool_pack_catalog)
        return world, change

    def test_an_upgrade_installs_first_and_then_writes_the_larger_list(self):
        world, change = self.fixture('starter')
        change.execute(ChangeTenantPlanRequest('cafe1', 'growth'))
        self.assertEqual(world.journal.names(), ['install', 'tool_packs'])
        self.assertEqual(world.journal[-1], ('tool_packs', DATABASE, GROWTH_PACKS))

    def test_a_downgrade_writes_the_smaller_list_and_keeps_the_modules(self):
        world, change = self.fixture('growth')
        change.execute(ChangeTenantPlanRequest('cafe1', 'starter'))
        self.assertEqual(world.admin.tool_packs[DATABASE], STARTER_PACKS)
        self.assertEqual(world.journal.names(), ['lock', 'tool_packs'])
        for forbidden in ('drop', 'uninstall', 'install'):
            self.assertNotIn(forbidden, world.journal.names())

    def test_choosing_the_current_plan_writes_the_list_again_so_a_missing_one_is_repaired(self):
        world, change = self.fixture('starter')
        world.admin.tool_packs.clear()
        change.execute(ChangeTenantPlanRequest('cafe1', 'starter'))
        self.assertEqual(world.journal.names(), ['tool_packs'])
        self.assertEqual(world.admin.tool_packs, {DATABASE: STARTER_PACKS})

    def test_nothing_is_written_when_the_install_did_not_produce_the_plan_modules(self):
        world, change = self.fixture('starter', effects={})
        with self.assertRaises(TenantModulesMismatchError):
            change.execute(ChangeTenantPlanRequest('cafe1', 'growth'))
        self.assertNotIn('tool_packs', world.journal.names())

    def test_a_failed_write_leaves_the_old_plan_and_the_same_call_finishes_the_change(self):
        world, change = self.fixture('starter')
        world.journal.fail_at['tool_packs'] = RuntimeError('odoo shell failed')
        with self.assertRaises(RuntimeError):
            change.execute(ChangeTenantPlanRequest('cafe1', 'growth'))
        self.assertEqual(world.registry.get('cafe1').plan_name, 'starter')
        world.journal.fail_at.clear()
        change.execute(ChangeTenantPlanRequest('cafe1', 'growth'))
        self.assertEqual((world.registry.get('cafe1').plan_name, world.admin.tool_packs[DATABASE]), ('growth', GROWTH_PACKS))

    def test_a_suspended_tenant_gets_no_write(self):
        world, change = self.fixture('starter')
        suspend_tenant(world).execute(TenantRequest('cafe1'))
        world.journal.clear()
        with self.assertRaises(Exception):
            change.execute(ChangeTenantPlanRequest('cafe1', 'growth'))
        self.assertEqual(world.journal.names(), [])


class ShowPlanToolPacksTest(unittest.TestCase):
    def setUp(self):
        self.world = World()
        self.show = ShowPlanToolPacks(self.world.manifests, self.world.catalog, self.world.tool_pack_catalog)

    def test_it_lists_the_packs_a_plan_switches_on_and_the_packs_that_are_always_on(self):
        result = self.show.execute(PlanToolPacksRequest('growth', frozenset({'KR'})))
        self.assertEqual((result.plan_name, result.tool_packs, result.always_on), ('growth', GROWTH_PACKS, ('core.base',)))

    def test_an_unknown_plan_is_refused(self):
        with self.assertRaises(UnknownPlanError):
            self.show.execute(PlanToolPacksRequest('enterprise'))

    def test_a_plan_that_lists_a_pack_missing_from_the_pack_catalog_is_refused(self):
        show = ShowPlanToolPacks(self.world.manifests, self.world.catalog, Catalogs(packs=ToolPackCatalog((ToolPackSpec('core.base', frozenset(), True),))))
        with self.assertRaises(UnknownToolPackError):
            show.execute(PlanToolPacksRequest('starter'))


if __name__ == '__main__':
    unittest.main()
