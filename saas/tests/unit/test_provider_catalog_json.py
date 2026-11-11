"""The providers the control plane knows are the registry entries the Odoo modules ship. One source for both sides."""

import json
import tempfile
import unittest
from pathlib import Path

from saas.domain.connector import InvalidConnectorError
from saas.infrastructure.provider_catalog_json import AddonProviderCatalogReader

REPO = Path(__file__).resolve().parents[3]
ENTRY = {'schema_version': 1, 'provider_id': 'shop_pos', 'title': 'Shop POS', 'merchant_ref_pattern': 'S[0-9]{3}',
         'credential_fields': ['token'], 'capabilities': {'orders': {'state': 'unverified', 'contract': 'pos-orders@1'}}}


class AddonProviderCatalogTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addons = Path(folder.name) / 'addons'

    def entry(self, module, name, content):
        path = self.addons / module / 'providers' / f'{name}.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content if isinstance(content, str) else json.dumps(content), encoding='utf-8')
        return path

    def test_the_product_addons_register_toss_place_with_the_fields_its_keys_have(self):
        providers = AddonProviderCatalogReader([REPO / 'custom_addons']).load()
        self.assertEqual(sorted(providers), ['toss_place'])
        toss = providers['toss_place']
        self.assertEqual(toss.credential_fields, ('access_key', 'secret_key'))
        self.assertEqual(toss.check_merchant_ref('420000000001'), '420000000001')

    def test_the_test_provider_is_known_only_when_its_addon_folder_is_given(self):
        providers = AddonProviderCatalogReader([REPO / 'custom_addons', REPO / 'dev' / 'smb_os' / 'addons']).load()
        self.assertEqual(sorted(providers), ['sample_pos', 'toss_place'])
        self.assertEqual(providers['sample_pos'].credential_fields, ('token',))

    def test_every_module_of_every_folder_is_read_and_a_folder_that_is_missing_adds_nothing(self):
        self.entry('module_a', 'shop_pos', ENTRY)
        self.entry('module_b', 'other_pos', dict(ENTRY, provider_id='other_pos'))
        (self.addons / 'module_c').mkdir()
        providers = AddonProviderCatalogReader([self.addons, self.addons.parent / 'missing']).load()
        self.assertEqual(sorted(providers), ['other_pos', 'shop_pos'])
        self.assertEqual(AddonProviderCatalogReader([]).load(), {})

    def test_one_provider_id_in_two_modules_is_refused(self):
        self.entry('module_a', 'shop_pos', ENTRY)
        self.entry('module_b', 'shop_pos', ENTRY)
        with self.assertRaisesRegex(InvalidConnectorError, 'shop_pos'):
            AddonProviderCatalogReader([self.addons]).load()

    def test_a_file_that_is_not_an_entry_is_refused_by_name(self):
        for content in ('not json', '[]', {key: value for key, value in ENTRY.items() if key != 'credential_fields'},
                        dict(ENTRY, provider_id='other_pos')):  # the file name is the provider id
            with self.subTest(content=str(content)[:30]):
                path = self.entry('module_a', 'shop_pos', content)
                with self.assertRaisesRegex(InvalidConnectorError, 'shop_pos.json'):
                    AddonProviderCatalogReader([self.addons]).load()
                path.unlink()


if __name__ == '__main__':
    unittest.main()
