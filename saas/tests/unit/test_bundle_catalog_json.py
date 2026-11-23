"""The JSON files that describe feature bundles and customer packages, and the bundle catalog this repository ships."""

import json
import tempfile
import unittest
from pathlib import Path

from saas.domain.errors import (DuplicateBundleError, InvalidBundleError, InvalidPackageSpecError, RequiredBundleMissingError,
                                UnknownBundleError)
from saas.domain.acceptance import ROLE_OF_CHECK
from saas.domain.package import ACCEPTANCE_CHECKS, CROSS_CHECKS, CrossCheck, PackageSpec
from saas.domain.replenishment import BUNDLE, WORKER_ROLE
from saas.infrastructure.addon_bundle_declarations import AddonBundleDeclarationReader
from saas.infrastructure.bundle_catalog_json import JsonBundleCatalogReader, read_package_spec, write_package_spec
from saas.infrastructure.provider_catalog_json import AddonProviderCatalogReader
from saas.infrastructure.service_roles_json import load_service_roles
from saas.infrastructure.tool_pack_catalog_json import JsonToolPackCatalogReader

ROOT = Path(__file__).resolve().parents[3]
CONFIG = ROOT / 'saas' / 'config'
ADDON_PATHS = (ROOT / 'custom_addons', ROOT / 'addons', ROOT / 'odoo' / 'addons')
CORE = {'id': 'platform.core', 'title': 'Agent platform', 'modules': ['agentic_smb'], 'required': True}


class FileCase(unittest.TestCase):
    def write(self, name, data):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / name
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding='utf-8')
        return path


class BundleCatalogReaderTest(FileCase):
    def test_a_bundle_accepts_covers_tags_and_checks_their_shape(self):
        path = self.write('bundles.json', {'bundles': [dict(CORE, covers=['agent_work'])]})
        self.assertEqual(JsonBundleCatalogReader(path).load().get('platform.core').covers, ('agent_work',))
        bad = self.write('bundles.json', {'bundles': [dict(CORE, covers='agent_work')]})
        with self.assertRaises(InvalidBundleError):
            JsonBundleCatalogReader(bad).load()

    def test_bundles_are_read_with_every_item_and_missing_lists_are_empty(self):
        path = self.write('bundles.json', {'bundles': [CORE, {
            'id': 'pos.toss_sales', 'title': 'Toss POS sales', 'modules': ['agentic_smb_pos_sales'], 'tool_packs': ['pos.sales'],
            'connectors': ['toss_place'], 'workflows': ['pos.daily_close'], 'requires': ['platform.core'],
            'setup': ['warehouse'], 'checks': ['orders_collected', 'connection_registered']}]})
        catalog = JsonBundleCatalogReader(path).load()
        self.assertEqual(catalog.ids(), ('platform.core', 'pos.toss_sales'))
        self.assertEqual(catalog.required(), ('platform.core',))
        core, pos = catalog.get('platform.core'), catalog.get('pos.toss_sales')
        self.assertEqual((core.modules, core.tool_packs, core.connectors, core.workflows, core.requires, core.setup, core.checks),
                         (('agentic_smb',), (), (), (), (), (), ()))
        self.assertEqual(pos.checks, ('orders_collected', 'connection_registered'))
        self.assertEqual((pos.title, pos.modules, pos.tool_packs, pos.connectors, pos.workflows, pos.requires, pos.setup, pos.required),
                         ('Toss POS sales', ('agentic_smb_pos_sales',), ('pos.sales',), ('toss_place',), ('pos.daily_close',),
                          ('platform.core',), ('warehouse',), False))

    def test_an_item_the_reader_does_not_know_is_refused(self):
        for bad in (dict(CORE, price=100), dict(CORE, apps=['sale']), {'title': 'No id'}, {'id': 'sales.orders'}, 'platform.core',
                    dict(CORE, checks=['store_opened']), dict(CORE, checks='store_ready')):
            with self.subTest(bundle=bad), self.assertRaises(InvalidBundleError):
                JsonBundleCatalogReader(self.write('bundles.json', {'bundles': [bad]})).load()

    def test_a_file_that_is_not_a_list_of_bundles_is_refused(self):
        for bad in ({}, {'bundles': {}}, {'bundles': [CORE], 'plans': []}, []):
            with self.subTest(content=bad), self.assertRaises(InvalidBundleError):
                JsonBundleCatalogReader(self.write('bundles.json', bad)).load()

    def test_a_list_written_as_text_is_refused(self):
        with self.assertRaises(InvalidBundleError):
            JsonBundleCatalogReader(self.write('bundles.json', {'bundles': [dict(CORE, modules='agentic_smb')]})).load()

    def test_the_rules_of_the_catalog_apply_to_the_file(self):
        with self.assertRaises(DuplicateBundleError):
            JsonBundleCatalogReader(self.write('bundles.json', {'bundles': [CORE, CORE]})).load()
        with self.assertRaises(RequiredBundleMissingError):
            JsonBundleCatalogReader(self.write('bundles.json', {'bundles': [dict(CORE, required=False)]})).load()


class PackageSpecFileTest(FileCase):
    def test_a_package_file_becomes_a_spec(self):
        path = self.write('cafe001.json', {'tenant_id': 'cafe001', 'revision': 2, 'bundles': ['platform.core'],
                                           'limits': {'model_budget_micro_usd': 100}})
        self.assertEqual(read_package_spec(path), PackageSpec('cafe001', 2, ('platform.core',), model_budget_micro_usd=100))

    def test_a_file_that_is_not_json_or_not_a_package_is_refused(self):
        for bad in ('{not json', '[]', json.dumps({'tenant_id': 'cafe001', 'revision': 1, 'bundles': ['platform.core'], 'plan': 'x'})):
            with self.subTest(content=bad), self.assertRaises(InvalidPackageSpecError):
                read_package_spec(self.write('cafe001.json', bad))


    def test_a_file_that_is_not_utf8_text_is_refused_by_name(self):
        """PowerShell 5.1 writes UTF-16 when output is redirected into a file."""
        path = self.write('cafe001.json', '')
        path.write_text(json.dumps({'tenant_id': 'cafe001', 'revision': 1, 'bundles': ['platform.core']}), encoding='utf-16')
        with self.assertRaisesRegex(InvalidPackageSpecError, 'cafe001.json'):
            read_package_spec(path)


    def test_a_file_nested_deeper_than_the_reader_can_follow_is_refused_by_name(self):
        with self.assertRaisesRegex(InvalidPackageSpecError, 'cafe001.json'):
            read_package_spec(self.write('cafe001.json', '[' * 200_000))


class PackageSpecWriterTest(unittest.TestCase):
    SPEC = PackageSpec('cafe001', 2, ('platform.core', 'pos.toss_sales'), workflows=('pos.daily_close',), model_budget_micro_usd=100)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_a_written_package_is_read_back_equal_and_is_text_a_person_can_edit(self):
        path = self.folder / 'cafe001-r2.json'
        write_package_spec(path, self.SPEC)
        self.assertEqual(read_package_spec(path), self.SPEC)
        text = path.read_text(encoding='utf-8')
        self.assertTrue(text.endswith('}\n'))
        self.assertGreater(len(text.splitlines()), 5)  # one item per line, not one long line

    def test_a_file_that_exists_is_never_replaced(self):
        path = self.folder / 'cafe001-r2.json'
        path.write_text('the agreed package', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'cafe001-r2.json'):
            write_package_spec(path, self.SPEC)
        self.assertEqual(path.read_text(encoding='utf-8'), 'the agreed package')

    def test_a_folder_that_does_not_exist_is_refused_by_name(self):
        with self.assertRaisesRegex(ValueError, 'cafe001-r2.json'):
            write_package_spec(self.folder / 'no-such-folder' / 'cafe001-r2.json', self.SPEC)


class MissingPackageFileTest(unittest.TestCase):
    def test_a_package_file_that_cannot_be_read_is_refused_like_a_bad_package(self):
        with self.assertRaisesRegex(InvalidPackageSpecError, 'nothing-here.json'):
            read_package_spec(Path(tempfile.gettempdir()) / 'saas-no-such-folder' / 'nothing-here.json')


class ShippedCatalogTest(unittest.TestCase):
    """saas/config/bundles.json, as it is committed."""

    def test_every_workflow_of_a_bundle_is_shipped_by_a_module_of_that_bundle_for_one_of_its_tool_packs(self):
        offered = {name for bundle in self.catalog.bundles for name in bundle.workflows}
        self.assertIn('pos.daily_close', offered)
        for bundle in self.catalog.bundles:
            for workflow_id in bundle.workflows:
                with self.subTest(bundle=bundle.bundle_id, workflow=workflow_id):
                    files = [path / module / 'workflows' / f'{workflow_id}.json' for path in ADDON_PATHS for module in bundle.modules]
                    found = [file for file in files if file.is_file()]
                    self.assertEqual(len(found), 1, files)
                    self.assertIn(json.loads(found[0].read_text(encoding='utf-8'))['pack_id'], bundle.tool_packs)

    @classmethod
    def setUpClass(cls):
        cls.catalog = JsonBundleCatalogReader(CONFIG / 'bundles.json', AddonBundleDeclarationReader(ADDON_PATHS).load).load()

    def test_the_agent_platform_checks_the_store_and_the_account_that_runs_workflows(self):
        self.assertEqual(self.catalog.get('platform.core').checks, ('store_ready', 'run_account_joined'))

    def test_the_agent_platform_contains_the_decision_workspace(self):
        self.assertIn('agentic_smb_workspace', self.catalog.get('platform.core').modules)

    def test_the_toss_bundle_checks_the_connection_the_first_collections_and_the_first_reconciled_day(self):
        self.assertEqual(set(self.catalog.get('pos.toss_sales').checks),
                         {'collect_account_joined', 'connection_registered', 'catalog_collected', 'orders_collected', 'day_reconciled'})

    def test_the_replenishment_bundle_checks_the_environment_the_monitor_and_the_account_that_runs_it(self):
        bundle = self.catalog.get(BUNDLE)
        self.assertEqual(set(bundle.checks), {'replenishment_account_joined', 'replenishment_environment_registered', 'replenishment_monitor_enabled'})
        self.assertEqual(ROLE_OF_CHECK['replenishment_account_joined'], WORKER_ROLE)

    def test_the_toss_bundle_offers_the_connector_of_a_provider_this_product_ships(self):
        self.assertEqual(self.catalog.get('pos.toss_sales').connectors, ('toss_place',))
        shipped = AddonProviderCatalogReader([ROOT / 'custom_addons']).load()
        offered = {name for bundle in self.catalog.bundles for name in bundle.connectors}
        self.assertEqual(offered, {'toss_place'})
        self.assertLessEqual(offered, set(shipped))
        contents = self.catalog.resolve(PackageSpec('cafe001', 1, self.catalog.ids(), connectors=('toss_place',)))
        self.assertEqual(contents.connectors, ('toss_place',))

    def test_every_role_an_acceptance_check_asks_for_is_a_service_role_of_this_deployment(self):
        addon_roles = tuple(role for entry in self.catalog.declarations.values() for role in entry.service_roles)
        roles = {role.name for role in load_service_roles(CONFIG / 'service_roles.json', addon_roles)}
        declared = {check for bundle in self.catalog.bundles for check in bundle.checks}
        for check, role in ROLE_OF_CHECK.items():
            with self.subTest(check=check):
                self.assertIn(check, ACCEPTANCE_CHECKS)
                self.assertIn(role, roles)
        self.assertLessEqual(set(ROLE_OF_CHECK), declared)  # each of them is used by a shipped bundle

    def test_the_agent_platform_is_the_bundle_every_package_carries(self):
        self.assertEqual(self.catalog.required(), ('platform.core',))
        self.assertIn('agentic_smb', self.catalog.get('platform.core').modules)

    def test_every_module_of_a_bundle_exists_in_this_repository(self):
        for bundle in self.catalog.bundles:
            for module in bundle.modules:
                with self.subTest(bundle=bundle.bundle_id, module=module):
                    self.assertTrue(any((folder / module / '__manifest__.py').is_file() for folder in ADDON_PATHS))

    def test_every_tool_pack_of_a_bundle_is_in_the_pack_catalog(self):
        packs = set(JsonToolPackCatalogReader(CONFIG / 'tool_packs.json').load().ids())
        for bundle in self.catalog.bundles:
            with self.subTest(bundle=bundle.bundle_id):
                self.assertLessEqual(set(bundle.tool_packs), packs)

    def test_a_package_of_every_bundle_resolves(self):
        contents = self.catalog.resolve(PackageSpec('cafe001', 1, self.catalog.ids()))
        self.assertIn('agentic_smb', contents.modules)
        self.assertEqual(len(contents.modules), len(set(contents.modules)))


class CrossCheckFileTest(unittest.TestCase):
    """The file may declare checks that belong to two bundles together, next to the list of bundles."""

    def read(self, data):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'bundles.json'
            path.write_text(json.dumps(data), encoding='utf-8')
            return JsonBundleCatalogReader(path).load()

    BUNDLES = [{'id': 'platform.core', 'title': 'Platform', 'required': True}, {'id': 'sales.orders', 'title': 'Sales'},
               {'id': 'inventory.stock', 'title': 'Stock'}]
    LINK = {'check': 'pos_replenishment_same_store', 'bundles': ['sales.orders', 'inventory.stock']}

    def test_a_file_without_them_reads_as_before(self):
        self.assertEqual(self.read({'bundles': self.BUNDLES}).cross_checks, ())

    def test_a_declaration_is_read_with_its_check_and_its_bundles(self):
        catalog = self.read({'bundles': self.BUNDLES, 'cross_checks': [self.LINK]})
        self.assertEqual(catalog.cross_checks, (CrossCheck('pos_replenishment_same_store', ('sales.orders', 'inventory.stock')),))

    def test_a_declaration_that_is_not_shaped_as_agreed_is_refused(self):
        for bad in ({}, None, 7, 'pos_replenishment_same_store', [self.LINK, 'x'], [{'check': 'pos_replenishment_same_store'}], [{'bundles': ['a.b', 'c.d']}],
                    [dict(self.LINK, extra=1)], [dict(self.LINK, bundles='sales.orders')], [dict(self.LINK, check='store_ready')],
                    [dict(self.LINK, bundles=['sales.orders', 'no.such'])], [self.LINK, self.LINK]):
            with self.subTest(cross_checks=bad), self.assertRaises((InvalidBundleError, UnknownBundleError)):
                self.read({'bundles': self.BUNDLES, 'cross_checks': bad})

    def test_another_key_beside_the_two_is_still_an_error(self):
        with self.assertRaises(InvalidBundleError):
            self.read({'bundles': self.BUNDLES, 'cross_check': [self.LINK]})

    def test_the_shipped_file_joins_the_pos_bundle_and_the_replenishment_bundle_with_the_three_checks(self):
        catalog = JsonBundleCatalogReader(CONFIG / 'bundles.json', AddonBundleDeclarationReader(ADDON_PATHS).load).load()
        self.assertEqual([(row.name, row.with_bundles) for row in catalog.declarations[BUNDLE].cross_checks],
                         [(check, ('pos.toss_sales',)) for check in CROSS_CHECKS])


if __name__ == '__main__':
    unittest.main()
