"""The providers the control plane knows are the registry entries the Odoo modules ship. One source for both sides."""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from saas.domain.connector import CAPABILITY_STATES, LIVE_CAPABILITIES, InvalidConnectorError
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

    def test_the_states_of_the_shipped_entries_reach_the_control_plane_exactly_as_odoo_reads_them(self):
        odoo = self.odoo_registry()
        folders = [REPO / 'custom_addons', REPO / 'dev' / 'smb_os' / 'addons']
        shipped = odoo.ProviderRegistry()
        for folder in folders:
            for directory in sorted(folder.glob('*/providers')):
                shipped.load_directory(directory)
        providers = AddonProviderCatalogReader(folders).load()
        self.assertEqual(sorted(providers), [provider.provider_id for provider in shipped.providers()])
        self.assertEqual(CAPABILITY_STATES, odoo.STATES)
        for provider_id, provider in providers.items():
            with self.subTest(provider=provider_id):
                states = {name: state for name, state, _contract in shipped.require(provider_id).capabilities}
                self.assertEqual(dict(provider.capabilities), states)
                self.assertEqual(set(states), set(odoo.CAPABILITIES))
                may_read_a_real_store = all(states[name] in odoo.USABLE['live_readonly'] for name in LIVE_CAPABILITIES)
                self.assertIs(provider.live_ready, may_read_a_real_store)

    @staticmethod
    def complete(**states):
        """An entry that gives every capability a state, as Odoo requires; the capabilities not named are unverified."""
        contracts = {'orders': 'pos-orders@1', 'catalog': 'pos-catalog@1', 'payments': 'pos-payments@1', 'webhook': 'pos-webhook@1'}
        return dict(ENTRY, capabilities={name: {'state': states.get(name, 'unverified'), 'contract': contract} for name, contract in contracts.items()})

    def test_an_entry_is_ready_for_a_real_store_exactly_when_odoo_lets_a_real_store_read_orders_and_catalog(self):
        odoo = self.odoo_registry()
        for states in (dict(orders='available', catalog='available'), dict(orders='available'), dict(catalog='available'),
                       dict(orders='available', catalog='approval_required'), dict(payments='available', webhook='available'), {}):
            with self.subTest(states=states):
                path = self.entry('module_a', 'shop_pos', self.complete(**states))
                shipped = odoo.ProviderRegistry()
                shipped.load_directory(path.parent)
                ours = AddonProviderCatalogReader([self.addons]).load()['shop_pos']
                theirs = shipped.require('shop_pos')
                self.assertIs(ours.live_ready, all(theirs.state(name) in odoo.USABLE['live_readonly'] for name in LIVE_CAPABILITIES))
                self.assertIs(ours.live_ready, states.get('orders') == 'available' and states.get('catalog') == 'available')
                path.unlink()

    def test_a_file_with_a_byte_order_mark_is_read_as_odoo_reads_it(self):
        path = self.entry('module_a', 'shop_pos', self.complete())
        path.write_text(json.dumps(self.complete()), encoding='utf-8-sig')
        self.odoo_registry().ProviderRegistry().load_directory(path.parent)
        self.assertEqual(sorted(AddonProviderCatalogReader([self.addons]).load()), ['shop_pos'])

    @staticmethod
    def odoo_registry():
        """The registry module of the Odoo addon. It imports nothing of Odoo, so the file can be loaded by itself."""
        spec = importlib.util.spec_from_file_location('odoo_provider_registry', REPO / 'custom_addons' / 'agentic_smb' / 'provider_registry.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_a_state_a_file_gives_that_this_version_does_not_know_is_refused_by_name(self):
        for states in ({'orders': {'state': 'live', 'contract': 'pos-orders@1'}}, {'orders': {'contract': 'pos-orders@1'}}, 'available'):
            with self.subTest(states=str(states)[:40]):
                path = self.entry('module_a', 'shop_pos', dict(ENTRY, capabilities=states))
                with self.assertRaisesRegex(InvalidConnectorError, 'shop_pos.json'):
                    AddonProviderCatalogReader([self.addons]).load()
                path.unlink()
        self.entry('module_a', 'shop_pos', dict(ENTRY, capabilities={'orders': {'state': 'available', 'contract': 'pos-orders@1'},
                                                                     'catalog': {'state': 'available', 'contract': 'pos-catalog@1'}}))
        self.assertTrue(AddonProviderCatalogReader([self.addons]).load()['shop_pos'].live_ready)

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
