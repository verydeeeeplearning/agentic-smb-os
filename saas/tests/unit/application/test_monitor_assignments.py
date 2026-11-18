"""Which tenants a monitor service has to serve: the active package tenants whose applied package carries the replenishment bundle."""

import unittest

from saas.application.dtos import ChangePackageRequest, ProvisionPackageRequest, ProvisionTenantRequest, TenantRequest
from saas.application.monitor_assignments import ROLE, WORKLOAD, ListMonitorAssignments
from saas.domain.package import PackageSpec
from saas.tests.fakes import REPLENISHMENT_WORKER, ROLES, World
from saas.tests.wiring import change_package, provision_tenant, resume_tenant, suspend_tenant

CORE, SALES, REPLENISH = 'platform.core', 'shop.sales', 'inventory.replenishment'
INSTALLS = {'sale': {'sale', 'kr_sale'}, 'crm': {'crm'}}
WITH_WORKER = (*ROLES, REPLENISHMENT_WORKER)


def package(tenant_id, revision=1, bundles=(CORE, REPLENISH)):
    return PackageSpec(tenant_id, revision, bundles)


class MonitorAssignmentsTest(unittest.TestCase):
    def setUp(self):
        self.world = World(effects=dict(INSTALLS))

    def provision(self, tenant_id, bundles=(CORE, REPLENISH), roles=WITH_WORKER):
        provision_tenant(self.world, roles=roles).execute_package(
            ProvisionPackageRequest('req-' + tenant_id, package(tenant_id, bundles=bundles)))

    def assignments(self):
        return ListMonitorAssignments(self.world.registry, self.world.registry).execute()

    def test_an_active_package_tenant_with_the_replenishment_bundle_is_served_with_the_monitor_role_only(self):
        self.provision('cafe1')
        assignment, = self.assignments()
        self.assertEqual((assignment.tenant_id, assignment.workload, assignment.roles), ('cafe1', WORKLOAD, (ROLE,)))
        self.assertEqual((WORKLOAD, ROLE), ('monitors', 'replenishment_worker'))

    def test_a_package_without_the_replenishment_bundle_and_a_plan_tenant_need_no_monitor_service(self):
        self.provision('cafe1', bundles=(CORE, SALES))
        provision_tenant(self.world, roles=WITH_WORKER).execute(ProvisionTenantRequest('req-plan', 'shop2', 'starter'))
        self.assertEqual(self.assignments(), ())

    def test_a_tenant_without_the_service_account_of_the_monitor_cannot_be_served(self):
        self.provision('cafe1', roles=ROLES)
        self.assertEqual(self.assignments(), ())

    def test_a_suspended_tenant_is_left_out_until_it_is_resumed(self):
        self.provision('cafe1')
        suspend_tenant(self.world).execute(TenantRequest('cafe1'))
        self.assertEqual(self.assignments(), ())
        resume_tenant(self.world).execute(TenantRequest('cafe1'))
        self.assertEqual([item.tenant_id for item in self.assignments()], ['cafe1'])

    def test_the_applied_revision_decides_not_the_first_one(self):
        self.provision('cafe1')
        change_package(self.world).execute(ChangePackageRequest(package('cafe1', 2, bundles=(CORE, SALES))))
        self.assertEqual(self.assignments(), ())
        change_package(self.world).execute(ChangePackageRequest(package('cafe1', 3)))
        self.assertEqual([item.tenant_id for item in self.assignments()], ['cafe1'])

    def test_a_revision_that_was_stored_but_not_applied_does_not_count(self):
        self.provision('cafe1', bundles=(CORE, SALES))
        self.world.registry.add_package_spec(package('cafe1', 2), self.world.clock.now())  # a change that stopped before the tenant was saved
        self.assertEqual(self.assignments(), ())

    def test_a_tenant_whose_applied_revision_is_not_on_record_is_left_out(self):
        self.provision('cafe1')
        self.world.registry.list_package_specs = lambda tenant_id: ()  # the record of the package is gone: nothing says what was delivered
        self.assertEqual(self.assignments(), ())

    def test_a_tenant_that_failed_while_it_was_created_is_left_out(self):
        self.world.journal.fail_at['initialize'] = RuntimeError('boom')
        with self.assertRaises(RuntimeError):
            self.provision('cafe1')
        self.assertEqual(self.assignments(), ())

    def test_tenants_come_in_the_order_of_their_ids_whatever_order_the_registry_lists_them_in(self):
        for tenant_id in ('shop9', 'cafe1', 'mart5'):
            self.provision(tenant_id)
        listed = self.world.registry.list_all
        self.world.registry.list_all = lambda: tuple(reversed(listed()))  # the fake registry lists by id, another store may not
        self.assertEqual([item.tenant_id for item in self.assignments()], ['cafe1', 'mart5', 'shop9'])


if __name__ == '__main__':
    unittest.main()
