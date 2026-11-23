"""Plan catalog, install closure and plan change rules. Pure Python, no Odoo and no database."""

import unittest

from saas.domain.errors import (
    DependencyCycleError, DuplicatePlanAppError, DuplicatePlanNameError, EmptyCatalogError,
    ModuleNotInstallableError, ReservedPlanNameError, UnknownModuleError, UnknownPlanError,
)
from saas.domain.plan import ModuleManifest, PlanCatalog, PlanTier, compute_install_closure, plan_change


def manifest(name, depends=(), **options):
    return ModuleManifest(name=name, depends=tuple(depends), **options)


def registry(*items):
    return {item.name: item for item in items}


class PlanCatalogTest(unittest.TestCase):
    def catalog(self):
        return PlanCatalog((PlanTier('starter', ('sale',)), PlanTier('growth', ('crm', 'hr')), PlanTier('full', ('mrp',))))

    def test_plans_are_cumulative_and_keep_their_order(self):
        catalog = self.catalog()
        self.assertEqual(catalog.names(), ('starter', 'growth', 'full'))
        self.assertEqual(catalog.selected_apps('starter'), ('sale',))
        self.assertEqual(catalog.selected_apps('growth'), ('sale', 'crm', 'hr'))
        self.assertEqual(catalog.selected_apps('full'), ('sale', 'crm', 'hr', 'mrp'))

    def test_unknown_plan_is_rejected(self):
        with self.assertRaises(UnknownPlanError):
            self.catalog().selected_apps('enterprise')

    def test_an_app_cannot_belong_to_two_tiers(self):
        with self.assertRaises(DuplicatePlanAppError):
            PlanCatalog((PlanTier('starter', ('sale',)), PlanTier('growth', ('sale', 'crm'))))

    def test_lab_cannot_be_selected_or_pulled_in_by_a_customer_dependency(self):
        lab = 'agentic_smb_lab'
        with self.assertRaises(ModuleNotInstallableError):
            PlanCatalog((PlanTier('starter', (lab,)),))
        modules = registry(manifest('base'), manifest(lab), manifest('custom_shop', [lab]))
        with self.assertRaises(ModuleNotInstallableError):
            compute_install_closure(['custom_shop'], modules)

    def test_tier_names_must_be_unique(self):
        with self.assertRaises(DuplicatePlanNameError):
            PlanCatalog((PlanTier('starter', ('sale',)), PlanTier('starter', ('crm',))))

    def test_catalog_needs_at_least_one_tier(self):
        with self.assertRaises(EmptyCatalogError):
            PlanCatalog(())


class InstallClosureTest(unittest.TestCase):
    def test_closure_contains_transitive_dependencies_and_the_preinstalled_base(self):
        modules = registry(manifest('base'), manifest('mail', ['base']), manifest('sale', ['mail']), manifest('crm', ['mail']))
        self.assertEqual(compute_install_closure(['sale'], modules), frozenset({'base', 'mail', 'sale'}))

    def test_auto_install_needs_every_trigger_dependency(self):
        modules = registry(manifest('base'), manifest('a', ['base']), manifest('b', ['base']),
                           manifest('a_b', ['a', 'b'], auto_install_on=frozenset({'a', 'b'})))
        self.assertNotIn('a_b', compute_install_closure(['a'], modules))
        self.assertIn('a_b', compute_install_closure(['a', 'b'], modules))

    def test_auto_install_may_depend_on_more_modules_than_its_triggers(self):
        modules = registry(manifest('base'), manifest('a', ['base']), manifest('extra', ['base']),
                           manifest('a_extra', ['a', 'extra'], auto_install_on=frozenset({'a'})))
        closure = compute_install_closure(['a'], modules)
        self.assertEqual(closure, frozenset({'base', 'a', 'extra', 'a_extra'}))

    def test_auto_install_on_base_alone_is_included_for_an_empty_database(self):
        modules = registry(manifest('base'), manifest('always', ['base'], auto_install_on=frozenset({'base'})), manifest('a', ['base']))
        self.assertIn('always', compute_install_closure(['a'], modules))

    def test_auto_install_with_only_preinstalled_triggers_is_ignored_in_an_existing_database(self):
        modules = registry(manifest('base'), manifest('always', ['base'], auto_install_on=frozenset({'base'})), manifest('a', ['base']))
        self.assertNotIn('always', compute_install_closure(['a'], modules, preinstalled=frozenset({'base'})))

    def test_auto_install_modules_can_chain(self):
        modules = registry(manifest('base'), manifest('a', ['base']),
                           manifest('first', ['a'], auto_install_on=frozenset({'a'})),
                           manifest('second', ['first'], auto_install_on=frozenset({'first'})))
        self.assertEqual(compute_install_closure(['a'], modules), frozenset({'base', 'a', 'first', 'second'}))

    def test_country_specific_auto_install_needs_a_company_in_that_country(self):
        modules = registry(manifest('base'), manifest('sale', ['base']),
                           manifest('kr_sale', ['sale'], auto_install_on=frozenset({'sale'}), countries=frozenset({'kr'})))
        self.assertNotIn('kr_sale', compute_install_closure(['sale'], modules))
        self.assertNotIn('kr_sale', compute_install_closure(['sale'], modules, company_countries=frozenset({'FR'})))
        self.assertIn('kr_sale', compute_install_closure(['sale'], modules, company_countries=frozenset({'KR'})))

    def test_non_installable_auto_install_candidate_is_skipped(self):
        modules = registry(manifest('base'), manifest('a', ['base']),
                           manifest('broken', ['a'], auto_install_on=frozenset({'a'}), installable=False))
        self.assertNotIn('broken', compute_install_closure(['a'], modules))

    def test_result_does_not_depend_on_manifest_order(self):
        items = [manifest('base'), manifest('a', ['base']), manifest('b', ['a']),
                 manifest('ab', ['a', 'b'], auto_install_on=frozenset({'a', 'b'}))]
        forward = compute_install_closure(['b'], registry(*items))
        backward = compute_install_closure(['b'], registry(*reversed(items)))
        self.assertEqual(forward, backward)

    def test_missing_dependency_is_reported_with_its_name(self):
        modules = registry(manifest('base'), manifest('a', ['ghost']))
        with self.assertRaises(UnknownModuleError) as raised:
            compute_install_closure(['a'], modules)
        self.assertIn('ghost', str(raised.exception))

    def test_unknown_selected_module_is_rejected(self):
        with self.assertRaises(UnknownModuleError):
            compute_install_closure(['ghost'], registry(manifest('base')))

    def test_selected_module_that_cannot_be_installed_is_rejected(self):
        modules = registry(manifest('base'), manifest('a', ['base'], installable=False))
        with self.assertRaises(ModuleNotInstallableError):
            compute_install_closure(['a'], modules)

    def test_dependency_that_cannot_be_installed_is_rejected(self):
        modules = registry(manifest('base'), manifest('a', ['b']), manifest('b', ['base'], installable=False))
        with self.assertRaises(ModuleNotInstallableError):
            compute_install_closure(['a'], modules)

    def test_dependency_cycle_is_rejected(self):
        modules = registry(manifest('base'), manifest('a', ['b']), manifest('b', ['a']))
        with self.assertRaises(DependencyCycleError):
            compute_install_closure(['a'], modules)


class PlanChangeTest(unittest.TestCase):
    def test_upgrade_installs_only_the_new_modules(self):
        change = plan_change(frozenset({'base', 'sale'}), frozenset({'base', 'sale', 'crm'}))
        self.assertEqual((change.install, change.lock), (frozenset({'crm'}), frozenset()))

    def test_the_name_kept_for_package_tenants_cannot_be_a_plan(self):
        with self.assertRaises(ReservedPlanNameError):
            PlanCatalog((PlanTier('starter', ('sale',)), PlanTier('package', ('crm',))))

    def test_downgrade_locks_modules_and_never_removes_them(self):
        change = plan_change(frozenset({'base', 'sale', 'crm'}), frozenset({'base', 'sale'}))
        self.assertEqual((change.install, change.lock), (frozenset(), frozenset({'crm'})))

    def test_same_plan_changes_nothing(self):
        modules = frozenset({'base', 'sale'})
        change = plan_change(modules, modules)
        self.assertEqual((change.install, change.lock), (frozenset(), frozenset()))


if __name__ == '__main__':
    unittest.main()
