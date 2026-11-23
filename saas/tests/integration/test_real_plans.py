"""Plan catalog against the real Odoo manifests in this repository (no database, no Odoo process).

The expected numbers come from installing each plan into an empty database in Phase 0
(Starter 108, Growth 185, Full 238 modules for a Korean company)."""

import json
import tempfile
import unittest
from pathlib import Path

from saas.application.compute_plan_closure import ComputePlanClosure
from saas.application.dtos import PlanClosureRequest, PlanToolPacksRequest
from saas.application.plan_tool_packs import ShowPlanToolPacks
from saas.domain.errors import DuplicatePlanAppError, ToolPackModulesMissingError
from saas.infrastructure.manifest_reader import OdooManifestReader
from saas.infrastructure.plan_catalog_json import JsonPlanCatalogReader
from saas.infrastructure.tool_pack_catalog_json import JsonToolPackCatalogReader

ROOT = Path(__file__).resolve().parents[3]
COMMUNITY_PATHS = [ROOT / 'odoo' / 'addons', ROOT / 'addons']
ALL_PATHS = COMMUNITY_PATHS + [ROOT / 'custom_addons']
KOREA = frozenset({'KR'})


class RealPlansTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifests = OdooManifestReader(ALL_PATHS)
        cls.catalog = JsonPlanCatalogReader(ROOT / 'saas' / 'config' / 'plans.json')
        cls.closure = ComputePlanClosure(cls.manifests, cls.catalog)

    def count(self, plan, countries=frozenset()):
        return self.closure.execute(PlanClosureRequest(plan, countries)).module_count

    def test_module_counts_without_a_company_country(self):
        self.assertEqual([self.count(p) for p in ('starter', 'growth', 'full')], [111, 188, 241])

    def test_module_counts_for_a_korean_company_include_the_workspace(self):
        self.assertEqual([self.count(p, KOREA) for p in ('starter', 'growth', 'full')], [113, 190, 243])

    def test_workspace_and_rules_extend_the_original_odoo_template_modules(self):
        """The fixtures retain what Odoo installed when the original templates were built."""
        for plan in ('starter', 'growth', 'full'):
            fixture = json.loads((ROOT / 'saas' / 'tests' / 'fixtures' / f'installed-{plan}-kr.json').read_text(encoding='utf-8'))
            computed = set(self.closure.execute(PlanClosureRequest(plan, KOREA)).modules)
            added = {'agentic_smb_workspace', 'agentic_smb_rules', 'agentic_smb_data_format', 'agentic_smb_flow',
                     'agentic_smb_flow_purchase', 'agentic_smb_flow_sale'}
            self.assertEqual(computed, set(fixture['modules']) | added, plan)

    def test_a_korean_company_adds_the_chart_of_accounts_and_the_sales_localisation_only(self):
        for plan in ('starter', 'growth', 'full'):
            plain = set(self.closure.execute(PlanClosureRequest(plan)).modules)
            korean = set(self.closure.execute(PlanClosureRequest(plan, KOREA)).modules)
            self.assertEqual(korean - plain, {'l10n_kr', 'l10n_kr_sale'}, plan)
            self.assertFalse(plain - korean, plan)

    def test_each_plan_contains_the_previous_one(self):
        starter, growth, full = (set(self.closure.execute(PlanClosureRequest(p, KOREA)).modules) for p in ('starter', 'growth', 'full'))
        self.assertLess(starter, growth)
        self.assertLess(growth, full)

    def test_the_platform_modules_are_in_every_plan(self):
        for plan in ('starter', 'growth', 'full'):
            modules = self.closure.execute(PlanClosureRequest(plan, KOREA)).modules
            self.assertIn('agentic_smb', modules)
            self.assertIn('agentic_smb_replenishment', modules)
            self.assertIn('agentic_smb_workspace', modules)
            self.assertIn('agentic_smb_rules', modules)

    def test_the_full_plan_covers_every_community_app(self):
        community = OdooManifestReader(COMMUNITY_PATHS).read_all()
        apps = {name for name, item in community.items() if item.application and item.installable} - {'base'}
        full = set(self.closure.execute(PlanClosureRequest('full', KOREA)).modules)
        self.assertEqual(len(apps), 34)
        self.assertFalse(apps - full, sorted(apps - full))


class ManifestReaderTest(unittest.TestCase):
    def test_reads_depends_auto_install_countries_and_flags(self):
        manifests = OdooManifestReader(ALL_PATHS).read_all()
        sale = manifests['l10n_kr_sale']
        self.assertEqual(sale.depends, ('sale', 'l10n_kr'))
        self.assertEqual(sale.auto_install_on, frozenset({'sale', 'l10n_kr'}))
        self.assertEqual({c.upper() for c in sale.countries}, {'KR'})
        self.assertTrue(manifests['agentic_smb'].application)
        self.assertIsNone(manifests['sale'].auto_install_on)

    def test_list_valued_auto_install_keeps_only_the_listed_triggers(self):
        manifests = OdooManifestReader(ALL_PATHS).read_all()
        listed = [m for m in manifests.values() if m.auto_install_on is not None and set(m.auto_install_on) < set(m.depends)]
        self.assertTrue(listed, 'expected at least one module whose auto_install list is shorter than depends')


class ToolPackConfigTest(unittest.TestCase):
    """The pack catalog of the control plane, the pack list of each plan and the declarations inside the Odoo modules agree."""

    @classmethod
    def setUpClass(cls):
        cls.manifests = OdooManifestReader(ALL_PATHS)
        cls.plans = JsonPlanCatalogReader(ROOT / 'saas' / 'config' / 'plans.json')
        cls.packs = JsonToolPackCatalogReader(ROOT / 'saas' / 'config' / 'tool_packs.json')
        cls.show = ShowPlanToolPacks(cls.manifests, cls.plans, cls.packs)

    def declarations(self):
        found = {}
        for path in sorted((ROOT / 'custom_addons').glob('*/tool_packs/*.json')):
            data = json.loads(path.read_text(encoding='utf-8'))
            found[data['pack_id']] = data
        return found

    def test_every_plan_can_run_every_pack_it_lists(self):
        for plan in ('starter', 'growth', 'full'):
            with self.subTest(plan=plan):
                result = self.show.execute(PlanToolPacksRequest(plan, KOREA))
                self.assertEqual(result.tool_packs, ('inventory.replenishment',))
                self.assertEqual(result.always_on, ('invoices.read', 'partners.read', 'purchase.read', 'sales.read', 'stock.read'))

    def test_the_catalog_has_the_same_packs_modules_and_always_on_flags_as_the_odoo_declarations(self):
        declared = self.declarations()
        catalog = self.packs.load()
        self.assertEqual(set(catalog.ids()), set(declared))
        for pack_id, data in declared.items():
            with self.subTest(pack=pack_id):
                spec = catalog.get(pack_id)
                self.assertEqual(spec.requires_modules, frozenset(data['requires_modules']))
                self.assertEqual(spec.always_on, data['always_on'])

    def test_every_module_a_pack_needs_is_a_module_of_this_deployment(self):
        known = set(self.manifests.read_all())
        for pack_id in self.packs.load().ids():
            with self.subTest(pack=pack_id):
                self.assertFalse(self.packs.load().get(pack_id).requires_modules - known)

    def test_a_plan_without_the_stock_purchase_link_could_not_run_the_replenishment_pack(self):
        modules = frozenset(ComputePlanClosure(self.manifests, self.plans).execute(PlanClosureRequest('starter', KOREA)).modules)
        self.assertEqual(self.packs.load().enabled(['inventory.replenishment'], modules), ('inventory.replenishment',))
        with self.assertRaises(ToolPackModulesMissingError) as raised:
            self.packs.load().enabled(['inventory.replenishment'], modules - {'purchase_stock'})
        self.assertIn('purchase_stock', str(raised.exception))


class JsonPlanCatalogReaderTest(unittest.TestCase):
    def test_default_catalog_lists_three_plans_in_order(self):
        catalog = JsonPlanCatalogReader(ROOT / 'saas' / 'config' / 'plans.json').load()
        self.assertEqual(catalog.names(), ('starter', 'growth', 'full'))
        self.assertEqual([len(catalog.selected_apps(n)) for n in catalog.names()], [15, 28, 39])

    def test_invalid_catalogs_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'plans.json'
            path.write_text(json.dumps({'plans': [{'name': 'a', 'apps': ['x']}, {'name': 'b', 'apps': ['x']}]}), encoding='utf-8')
            with self.assertRaises(DuplicatePlanAppError):
                JsonPlanCatalogReader(path).load()


if __name__ == '__main__':
    unittest.main()
