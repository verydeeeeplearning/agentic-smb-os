"""The JSON files that describe feature bundles and customer packages, and the bundle catalog this repository ships."""

import json
import tempfile
import unittest
from pathlib import Path

from saas.domain.errors import DuplicateBundleError, InvalidBundleError, InvalidPackageSpecError, RequiredBundleMissingError
from saas.domain.package import PackageSpec
from saas.infrastructure.bundle_catalog_json import JsonBundleCatalogReader, read_package_spec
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
    def test_bundles_are_read_with_every_item_and_missing_lists_are_empty(self):
        path = self.write('bundles.json', {'bundles': [CORE, {
            'id': 'pos.toss_sales', 'title': 'Toss POS sales', 'modules': ['agentic_smb_pos_sales'], 'tool_packs': ['pos.sales'],
            'connectors': ['toss_place'], 'workflows': ['pos.daily_close'], 'requires': ['platform.core'],
            'setup': ['warehouse']}]})
        catalog = JsonBundleCatalogReader(path).load()
        self.assertEqual(catalog.ids(), ('platform.core', 'pos.toss_sales'))
        self.assertEqual(catalog.required(), ('platform.core',))
        core, pos = catalog.get('platform.core'), catalog.get('pos.toss_sales')
        self.assertEqual((core.modules, core.tool_packs, core.connectors, core.workflows, core.requires, core.setup),
                         (('agentic_smb',), (), (), (), (), ()))
        self.assertEqual((pos.title, pos.modules, pos.tool_packs, pos.connectors, pos.workflows, pos.requires, pos.setup, pos.required),
                         ('Toss POS sales', ('agentic_smb_pos_sales',), ('pos.sales',), ('toss_place',), ('pos.daily_close',),
                          ('platform.core',), ('warehouse',), False))

    def test_an_item_the_reader_does_not_know_is_refused(self):
        for bad in (dict(CORE, price=100), dict(CORE, apps=['sale']), {'title': 'No id'}, {'id': 'sales.orders'}, 'platform.core'):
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


class MissingPackageFileTest(unittest.TestCase):
    def test_a_package_file_that_cannot_be_read_is_refused_like_a_bad_package(self):
        with self.assertRaisesRegex(InvalidPackageSpecError, 'nothing-here.json'):
            read_package_spec(Path(tempfile.gettempdir()) / 'saas-no-such-folder' / 'nothing-here.json')


class ShippedCatalogTest(unittest.TestCase):
    """saas/config/bundles.json, as it is committed."""

    @classmethod
    def setUpClass(cls):
        cls.catalog = JsonBundleCatalogReader(CONFIG / 'bundles.json').load()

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


if __name__ == '__main__':
    unittest.main()
