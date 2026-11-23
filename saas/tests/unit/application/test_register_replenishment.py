"""An operator registers the replenishment of one product of a customer store.

The registration is made in the name of a replenishment manager of the store, so the rules of the customer database decide
what is accepted. The control plane checks what it knows: the tenant is in service and follows a package that carries the
replenishment bundle, and the terms are inside the limits of the module. It writes nothing of its own."""

import unittest

from saas.application.dtos import (ProvisionPackageRequest, ProvisionTenantRequest, RegisterReplenishmentRequest, ReplenishmentRegistered,
                                   TenantRequest)
from saas.application.errors import AcceptanceNotApplicableError, OdooCommandError, ReplenishmentRefusedError, TenantNotFoundError
from saas.application.register_replenishment import RegisterReplenishment
from saas.domain.errors import InvalidTenantStateError
from saas.domain.package import PackageSpec
from saas.domain.replenishment import InvalidReplenishmentError
from saas.tests.fakes import ROLES, World
from saas.tests.wiring import REPLENISHMENT_LIMITS, provision_tenant, register_replenishment, suspend_tenant

CORE, SALES, REPLENISH = 'platform.core', 'shop.sales', 'inventory.replenishment'
INSTALLS = {'sale': {'sale', 'kr_sale'}}
DATABASE, STORE = 'smb_os_t_cafe1', 'store-0001'


def request(**changes):
    values = dict(tenant_id='cafe1', store_ref=STORE, warehouse_code='WH', product_code='COFFEE-1KG', supplier_name='성수 원두 납품',
                  unit_price_minor=15000, reorder_point=3, target_qty=12, budget_minor=200000)
    values.update(changes)
    return RegisterReplenishmentRequest(**values)


def register(w):
    return register_replenishment(w)


class RegisterReplenishmentTest(unittest.TestCase):
    def setUp(self):
        self.w = World(effects=dict(INSTALLS))
        provision_tenant(self.w).execute_package(ProvisionPackageRequest('req-cafe1', PackageSpec('cafe1', 1, (CORE, REPLENISH))))
        self.w.admin.connector_stores[DATABASE] = {STORE: 'owner@cafe1'}
        self.w.admin.replenishment_masters[DATABASE] = {'warehouses': {'WH'}, 'products': {'COFFEE-1KG'}, 'suppliers': set()}
        self.journal_before = len(self.w.journal)

    def ask(self, **changes):
        return register(self.w).execute(request(**changes))

    def calls(self):
        return [step for step in self.w.journal[self.journal_before:] if step[0] == 'register_replenishment']

    def test_one_registration_makes_the_environment_the_monitor_and_a_supplier_that_was_missing(self):
        view = self.ask(supplier_email='order@bean.example.com')
        self.assertEqual((view.tenant_id, view.store_ref, view.warehouse_code, view.product_code, view.supplier_name),
                         ('cafe1', STORE, 'WH', 'COFFEE-1KG', '성수 원두 납품'))
        self.assertEqual((view.name, view.owner_login), ('COFFEE-1KG 재고 보충', 'owner@cafe1'))
        self.assertEqual((view.environment_created, view.monitor_created, view.supplier_created), (True, True, True))
        self.assertTrue(view.environment_ref and view.monitor_ref)
        self.assertEqual((view.environments, view.monitors), (1, 1))
        self.assertEqual(self.calls(), [('register_replenishment', DATABASE, STORE, 'WH', 'COFFEE-1KG', 'svc_replenishment_worker')])
        self.assertEqual(self.w.admin.replenishment_masters[DATABASE]['suppliers'], {'성수 원두 납품'})

    def test_registering_the_same_terms_again_finds_everything_and_creates_nothing(self):
        first = self.ask()
        again = self.ask()
        self.assertEqual((again.environment_ref, again.monitor_ref), (first.environment_ref, first.monitor_ref))
        self.assertEqual((again.environment_created, again.monitor_created, again.supplier_created), (False, False, False))
        self.assertEqual((again.environments, again.monitors), (1, 1))

    def test_other_terms_for_the_same_warehouse_and_product_are_refused_and_change_nothing(self):
        first = self.ask()
        for code, changes in {'environment_exists_with_other_terms': dict(unit_price_minor=16000),
                              'monitor_exists_with_other_policy': dict(reorder_point=4)}.items():
            with self.subTest(code=code), self.assertRaises(ReplenishmentRefusedError) as caught:
                self.ask(**changes)
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(self.ask().environment_ref, first.environment_ref)
        self.assertEqual(len(self.w.admin.replenishments[DATABASE]), 1)

    def test_the_deadline_hours_reach_the_database_and_other_hours_are_other_terms(self):
        first = self.ask(deadline_hours=200)
        (known,) = self.w.admin.replenishments[DATABASE].values()
        self.assertEqual(known['binding'], ('성수 원두 납품', 15000, 200))
        self.assertEqual(self.ask(deadline_hours=200).environment_ref, first.environment_ref)
        with self.assertRaises(ReplenishmentRefusedError) as caught:
            self.ask()  # the week that is the default is not the 200 hours that were registered
        self.assertEqual(caught.exception.code, 'environment_exists_with_other_terms')

    def test_the_deadline_is_a_week_when_nothing_else_is_said(self):
        self.ask()
        (known,) = self.w.admin.replenishments[DATABASE].values()
        self.assertEqual(known['binding'], ('성수 원두 납품', 15000, 168))

    def test_a_named_manager_must_be_a_manager_of_the_store_and_an_unknown_store_is_refused(self):
        self.assertEqual(self.ask(owner_login='owner@cafe1').owner_login, 'owner@cafe1')
        for code, changes in {'owner_not_manager': dict(owner_login='someone@else'), 'store_not_found': dict(store_ref='store-9999')}.items():
            with self.subTest(code=code), self.assertRaises(ReplenishmentRefusedError) as caught:
                self.ask(**changes)
            self.assertEqual(caught.exception.code, code)

    def test_the_reasons_of_the_customer_database_come_through_and_leave_nothing_behind(self):
        for code, changes in {'warehouse_not_found': dict(warehouse_code='NOPE'), 'product_not_found': dict(product_code='NOPE-1')}.items():
            with self.subTest(code=code), self.assertRaises(ReplenishmentRefusedError) as caught:
                self.ask(**changes)
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(self.w.admin.replenishments.get(DATABASE, {}), {})
        self.assertEqual(self.w.admin.replenishment_masters[DATABASE]['suppliers'], set())

    def test_terms_outside_the_limits_are_refused_before_the_database_is_asked(self):
        for changes in (dict(unit_price_minor=0), dict(reorder_point=13), dict(max_tasks=101), dict(supplier_email='no-at-sign'),
                        dict(product_code=' '), dict(interval_seconds=True), dict(deadline_hours=24), dict(deadline_hours=2161)):
            with self.subTest(changes=changes), self.assertRaises(InvalidReplenishmentError):
                self.ask(**changes)
        self.assertEqual(self.calls(), [])

    def test_a_package_without_the_replenishment_bundle_gets_no_registration(self):
        w = World(effects=dict(INSTALLS))
        provision_tenant(w).execute_package(ProvisionPackageRequest('req-cafe2', PackageSpec('cafe2', 1, (CORE,))))
        with self.assertRaises(ReplenishmentRefusedError) as caught:
            register(w).execute(request(tenant_id='cafe2'))
        self.assertEqual(caught.exception.code, 'bundle_not_in_package')
        self.assertEqual([step for step in w.journal if step[0] == 'register_replenishment'], [])

    def test_a_control_plane_without_the_worker_role_cannot_say_who_runs_the_monitor(self):
        with self.assertRaises(ReplenishmentRefusedError) as caught:
            RegisterReplenishment(self.w.registry, self.w.registry, self.w.admin, ROLES, REPLENISHMENT_LIMITS).execute(request())
        self.assertEqual(caught.exception.code, 'worker_role_not_configured')
        self.assertEqual(self.calls(), [])

    def test_a_tenant_that_is_not_in_service_or_does_not_follow_a_package_gets_no_registration(self):
        w = World(effects=dict(INSTALLS))
        provision_tenant(w).execute(ProvisionTenantRequest('req-plan', 'planco', 'starter'))
        with self.assertRaises(InvalidTenantStateError):
            register(w).execute(request(tenant_id='planco'))
        suspend_tenant(self.w).execute(TenantRequest('cafe1'))
        with self.assertRaises(InvalidTenantStateError):
            self.ask()
        with self.assertRaises(TenantNotFoundError):
            register(self.w).execute(request(tenant_id='nobody'))
        self.assertEqual(self.calls(), [])
        self.assertEqual([step for step in w.journal if step[0] == 'register_replenishment'], [])

    def test_the_applied_revision_decides_and_a_revision_that_was_only_stored_does_not(self):
        self.w.registry.add_package_spec(PackageSpec('cafe1', 2, (CORE,)), self.w.clock.now())  # stored, never applied: it has no bundle
        self.assertTrue(self.ask().environment_created)

    def test_what_the_database_says_is_passed_on_field_by_field(self):
        self.w.admin.register_replenishment = lambda database, **_terms: ReplenishmentRegistered('env-9', 'mon-9', True, False, True, 'boss@cafe1', 3, 2)
        view = self.ask()
        self.assertEqual((view.environment_ref, view.monitor_ref, view.environment_created, view.monitor_created, view.supplier_created,
                          view.owner_login, view.environments, view.monitors), ('env-9', 'mon-9', True, False, True, 'boss@cafe1', 3, 2))

    def test_a_package_revision_that_is_not_on_record_gives_no_registration(self):
        self.w.registry.list_package_specs = lambda tenant_id: ()
        with self.assertRaises(AcceptanceNotApplicableError):
            self.ask()
        self.assertEqual(self.calls(), [])

    def test_a_database_that_cannot_be_asked_is_reported_as_it_is(self):
        self.w.admin.fail_replenishment = OdooCommandError('the shell did not answer')
        with self.assertRaises(OdooCommandError):
            self.ask()


if __name__ == '__main__':
    unittest.main()
