"""Use cases that turn a plan name into an install set, using fake ports only."""

import unittest

from saas.application.compute_plan_closure import ComputePlanChange, ComputePlanClosure
from saas.application.dtos import PlanChangeRequest, PlanClosureRequest
from saas.domain.errors import DependencyCycleError, UnknownPlanError
from saas.domain.plan import ModuleManifest, PlanCatalog, PlanTier


def manifest(name, depends=(), **options):
    return ModuleManifest(name=name, depends=tuple(depends), **options)


class FakeManifests:
    def __init__(self, *items):
        self.items = {item.name: item for item in items}

    def read_all(self):
        return self.items


class FakeCatalog:
    def __init__(self, catalog):
        self.catalog = catalog

    def load(self):
        return self.catalog


def fixture():
    manifests = FakeManifests(
        manifest('base'), manifest('mail', ['base']), manifest('sale', ['mail']), manifest('crm', ['mail']),
        manifest('kr_sale', ['sale'], auto_install_on=frozenset({'sale'}), countries=frozenset({'kr'})))
    catalog = FakeCatalog(PlanCatalog((PlanTier('starter', ('sale',)), PlanTier('growth', ('crm',)))))
    return manifests, catalog


class ComputePlanClosureTest(unittest.TestCase):
    def test_returns_a_sorted_install_set_with_its_size(self):
        manifests, catalog = fixture()
        result = ComputePlanClosure(manifests, catalog).execute(PlanClosureRequest('growth'))
        self.assertEqual(result.plan_name, 'growth')
        self.assertEqual(result.modules, ('base', 'crm', 'mail', 'sale'))
        self.assertEqual(result.module_count, 4)

    def test_company_country_adds_country_specific_modules(self):
        manifests, catalog = fixture()
        result = ComputePlanClosure(manifests, catalog).execute(PlanClosureRequest('starter', frozenset({'KR'})))
        self.assertIn('kr_sale', result.modules)
        self.assertEqual(result.modules, ('base', 'kr_sale', 'mail', 'sale'))
        self.assertEqual(result.module_count, 4)

    def test_unknown_plan_is_rejected(self):
        manifests, catalog = fixture()
        with self.assertRaises(UnknownPlanError):
            ComputePlanClosure(manifests, catalog).execute(PlanClosureRequest('enterprise'))

    def test_domain_errors_reach_the_caller(self):
        manifests = FakeManifests(manifest('base'), manifest('sale', ['crm']), manifest('crm', ['sale']))
        catalog = FakeCatalog(PlanCatalog((PlanTier('starter', ('sale',)),)))
        with self.assertRaises(DependencyCycleError):
            ComputePlanClosure(manifests, catalog).execute(PlanClosureRequest('starter'))


class ComputePlanChangeTest(unittest.TestCase):
    def test_upgrade_lists_only_modules_to_install(self):
        manifests, catalog = fixture()
        result = ComputePlanChange(manifests, catalog).execute(PlanChangeRequest('starter', 'growth'))
        self.assertEqual((result.install, result.lock), (('crm',), ()))

    def test_downgrade_lists_modules_to_lock_and_none_to_remove(self):
        manifests, catalog = fixture()
        result = ComputePlanChange(manifests, catalog).execute(PlanChangeRequest('growth', 'starter'))
        self.assertEqual((result.install, result.lock), ((), ('crm',)))
        self.assertFalse(hasattr(result, 'remove'))


if __name__ == '__main__':
    unittest.main()
