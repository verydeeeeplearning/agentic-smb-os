"""Which tenants a schedule service has to serve: the active package tenants whose applied package delivers a workflow."""

import unittest

from saas.application.dtos import ChangePackageRequest, ProvisionPackageRequest, ProvisionTenantRequest, TenantRequest
from saas.application.schedule_assignments import RUN_ROLE, WORKLOAD, ListScheduleAssignments
from saas.domain.package import PackageSpec
from saas.domain.service_role import ServiceRole
from saas.tests.fakes import ROLES, World
from saas.tests.wiring import change_package, provision_tenant, resume_tenant, suspend_tenant

CORE, SALES = 'platform.core', 'shop.sales'
INSTALLS = {'sale': {'sale', 'kr_sale'}, 'crm': {'crm'}}
CLOSE = ('shop.daily_close',)


def package(tenant_id, revision=1, workflows=CLOSE):
    return PackageSpec(tenant_id, revision, (CORE, SALES), workflows=workflows)


class ScheduleAssignmentsTest(unittest.TestCase):
    def setUp(self):
        self.world = World(effects=dict(INSTALLS))

    def provision(self, tenant_id, workflows=CLOSE, roles=ROLES):
        provision_tenant(self.world, roles=roles).execute_package(ProvisionPackageRequest('req-' + tenant_id, package(tenant_id, workflows=workflows)))

    def assignments(self):
        return ListScheduleAssignments(self.world.registry, self.world.registry).execute()

    def test_an_active_package_tenant_with_a_delivered_workflow_is_served_with_the_roles_it_has(self):
        self.provision('cafe1')
        assignment, = self.assignments()
        self.assertEqual((assignment.tenant_id, assignment.workload, assignment.workflows), ('cafe1', WORKLOAD, CLOSE))
        self.assertEqual((assignment.roles, RUN_ROLE), (('control_worker',), 'control_worker'))  # this world has no operations role

    def test_the_collection_role_is_asked_for_when_the_tenant_has_it(self):
        roles = (*ROLES, ServiceRole('operations_worker', ('agentic_smb.group_smb_operations_worker',), 'smb_operations'))
        self.provision('cafe1', roles=roles)
        self.assertEqual(self.assignments()[0].roles, ('control_worker', 'operations_worker'))

    def test_a_package_without_workflows_and_a_plan_tenant_need_no_schedule_service(self):
        self.provision('cafe1', workflows=())
        provision_tenant(self.world).execute(ProvisionTenantRequest('req-plan', 'shop2', 'starter'))
        self.assertEqual(self.assignments(), ())

    def test_a_suspended_tenant_is_left_out_until_it_is_resumed(self):
        self.provision('cafe1')
        suspend_tenant(self.world).execute(TenantRequest('cafe1'))
        self.assertEqual(self.assignments(), ())
        resume_tenant(self.world).execute(TenantRequest('cafe1'))
        self.assertEqual([item.tenant_id for item in self.assignments()], ['cafe1'])

    def test_the_applied_revision_decides_not_the_first_one(self):
        self.provision('cafe1')
        change_package(self.world).execute(ChangePackageRequest(package('cafe1', 2, workflows=())))
        self.assertEqual(self.assignments(), ())
        change_package(self.world).execute(ChangePackageRequest(package('cafe1', 3)))
        self.assertEqual([item.workflows for item in self.assignments()], [CLOSE])

    def test_a_revision_that_was_stored_but_not_applied_does_not_count(self):
        self.provision('cafe1', workflows=())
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

    def test_a_tenant_without_the_role_that_runs_workflows_cannot_be_served(self):
        self.provision('cafe1', roles=ROLES[1:])
        self.assertEqual(self.assignments(), ())

    def test_tenants_come_in_the_order_of_their_ids(self):
        for tenant_id in ('shop9', 'cafe1', 'mart5'):
            self.provision(tenant_id)
        self.assertEqual([item.tenant_id for item in self.assignments()], ['cafe1', 'mart5', 'shop9'])


if __name__ == '__main__':
    unittest.main()
