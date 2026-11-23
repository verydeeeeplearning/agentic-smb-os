"""Which providers a database knows and what each can do. No Odoo is needed.

The registry is the pure module of the common Odoo module; the entries are the JSON files Odoo modules ship. The tests
also hold the shipped entries against the worker side: a provider the server accepts needs an adapter, and the
credential fields an operator registers are the ones the adapter takes."""

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'custom_addons/agentic_smb'))

import pos_adapters  # noqa: E402
import provider_registry as registry  # noqa: E402
from provider_registry import Provider, ProviderError, ProviderRegistry  # noqa: E402

SHIPPED = ROOT / 'custom_addons' / 'agentic_smb_pos_sales' / 'providers'
SAMPLE = ROOT / 'dev' / 'smb_os' / 'addons' / 'agentic_smb_sample_pos' / 'providers'
ENTRY = {
    'schema_version': 1, 'provider_id': 'corner_pos', 'title': '모퉁이 POS', 'merchant_ref_pattern': 'C[0-9]{4}',
    'credential_fields': ['api_key'],
    'capabilities': {'orders': {'state': 'available', 'contract': 'pos-orders@1'},
                     'catalog': {'state': 'unverified', 'contract': 'pos-catalog@1'},
                     'payments': {'state': 'approval_required', 'contract': 'corner-payments@2'},
                     'webhook': {'state': 'unsupported'}},
}


def entry(**changes):
    data = copy.deepcopy(ENTRY)
    data.update(changes)
    return data


def code_of(test, call):
    with test.assertRaises(ProviderError) as caught:
        call()
    return caught.exception.code


class TestEntry(unittest.TestCase):
    def test_an_entry_names_the_provider_its_store_reference_its_credentials_and_one_state_per_capability(self):
        provider = Provider.from_dict(entry())
        self.assertEqual((provider.provider_id, provider.title, provider.credential_fields), ('corner_pos', '모퉁이 POS', ('api_key',)))
        self.assertEqual([provider.state(name) for name in registry.CAPABILITIES], ['available', 'unverified', 'approval_required', 'unsupported'])
        self.assertEqual([provider.contract(name) for name in registry.CAPABILITIES], ['pos-orders@1', 'pos-catalog@1', 'corner-payments@2', None])
        self.assertEqual(provider.to_dict(), entry())

    def test_there_are_exactly_four_states_and_every_capability_must_state_one(self):
        self.assertEqual(registry.STATES, ('available', 'unverified', 'approval_required', 'unsupported'))
        self.assertEqual(registry.CAPABILITIES, ('orders', 'catalog', 'payments', 'webhook'))
        missing = entry()
        del missing['capabilities']['webhook']
        self.assertEqual(code_of(self, lambda: Provider.from_dict(missing)), 'provider_entry_invalid')

    def test_an_entry_outside_the_schema_is_refused(self):
        def capability(name, **values):
            data = entry()
            data['capabilities'][name] = values
            return data
        cases = {
            'not an object': [],
            'schema version': entry(schema_version=2),
            'extra field': entry(note='x'),
            'missing field': {key: value for key, value in entry().items() if key != 'title'},
            'provider id with a capital': entry(provider_id='CornerPos'),
            'provider id too short': entry(provider_id='c'),
            'empty title': entry(title=' '),
            'pattern that does not compile': entry(merchant_ref_pattern='C[0-9'),
            'pattern too long': entry(merchant_ref_pattern='C' * 101),
            'no credential field': entry(credential_fields=[]),
            'repeated credential field': entry(credential_fields=['api_key', 'api_key']),
            'credential field that is not a name': entry(credential_fields=['API key']),
            'unknown capability': dict(entry(), capabilities=dict(entry()['capabilities'], refunds={'state': 'unsupported'})),
            'unknown state': capability('orders', state='beta', contract='pos-orders@1'),
            'orders in a provider-named contract': capability('orders', state='available', contract='corner-orders@1'),
            'catalog in another contract': capability('catalog', state='unverified', contract='pos-orders@1'),
            'usable capability without a contract': capability('payments', state='available'),
            'unsupported capability with a contract': capability('webhook', state='unsupported', contract='corner-hooks@1'),
            'contract that is not a name': capability('payments', state='available', contract='payments'),
            'extra capability field': capability('webhook', state='unsupported', note='soon'),
        }
        for name, data in cases.items():
            with self.subTest(case=name):
                self.assertEqual(code_of(self, lambda: Provider.from_dict(data)), 'provider_entry_invalid')


class TestWhatAProviderMayDo(unittest.TestCase):
    def setUp(self):
        self.provider = Provider.from_dict(entry())

    def test_an_available_capability_may_be_used_with_a_real_store_and_with_a_controlled_copy(self):
        for mode in registry.MODES:
            self.provider.require('orders', mode)

    def test_an_unverified_capability_may_only_be_used_with_a_controlled_copy(self):
        self.provider.require('catalog', 'mock_contract')
        self.assertEqual(code_of(self, lambda: self.provider.require('catalog', 'live_readonly')), 'provider_not_verified')

    def test_a_capability_that_needs_approval_or_is_not_built_may_not_be_used_at_all(self):
        for mode in registry.MODES:
            self.assertEqual(code_of(self, lambda: self.provider.require('payments', mode)), 'provider_approval_required')
            self.assertEqual(code_of(self, lambda: self.provider.require('webhook', mode)), 'provider_capability_unsupported')

    def test_an_unknown_capability_or_mode_is_refused(self):
        self.assertEqual(code_of(self, lambda: self.provider.require('refunds', 'mock_contract')), 'provider_capability_unknown')
        self.assertEqual(code_of(self, lambda: self.provider.require('orders', 'production')), 'provider_mode_invalid')

    def test_a_mode_is_allowed_when_some_data_capability_may_be_used_in_it(self):
        self.assertTrue(self.provider.allows('mock_contract'))
        self.assertTrue(self.provider.allows('live_readonly'))  # orders are available
        unverified = Provider.from_dict(dict(entry(), capabilities=dict(entry()['capabilities'], orders={'state': 'unverified', 'contract': 'pos-orders@1'})))
        self.assertTrue(unverified.allows('mock_contract'))
        self.assertFalse(unverified.allows('live_readonly'))
        self.assertFalse(unverified.allows('production'))

    def test_a_webhook_alone_does_not_allow_a_mode(self):
        capabilities = {name: {'state': 'unsupported'} for name in registry.CAPABILITIES}
        capabilities['webhook'] = {'state': 'available', 'contract': 'corner-hooks@1'}
        self.assertFalse(Provider.from_dict(entry(capabilities=capabilities)).allows('mock_contract'))

    def test_the_store_reference_must_have_the_shape_the_provider_uses(self):
        self.assertEqual(self.provider.check_merchant_ref('C0042'), 'C0042')
        for bad in ('C42', 'C00421', 'c0042', ' C0042', '', None, 42):
            with self.subTest(bad=bad):
                self.assertEqual(code_of(self, lambda: self.provider.check_merchant_ref(bad)), 'provider_merchant_ref_invalid')

    def test_the_states_are_described_in_the_words_of_the_screen(self):
        self.assertEqual(self.provider.describe(), [('주문', '사용 가능'), ('상품 목록', '시험 환경에서 사용 가능(실제 계정 검증 전)'),
                                                    ('결제', '공급자 승인 필요'), ('웹훅', '지원하지 않음')])


class TestRegistry(unittest.TestCase):
    def setUp(self):
        self.registry = ProviderRegistry()

    def test_a_registered_provider_is_found_and_an_unknown_one_is_refused(self):
        provider = self.registry.register(Provider.from_dict(entry()))
        self.assertIs(self.registry.require('corner_pos'), provider)
        self.assertEqual(self.registry.get('other_pos'), None)
        for unknown in ('other_pos', None, 5, ['corner_pos']):
            with self.subTest(unknown=unknown):
                self.assertEqual(code_of(self, lambda: self.registry.require(unknown)), 'provider_unknown')

    def test_the_same_entry_may_be_registered_again_but_not_another_one_under_the_same_id(self):
        self.registry.register(Provider.from_dict(entry()))
        self.registry.register(Provider.from_dict(entry()))
        self.assertEqual(code_of(self, lambda: self.registry.register(Provider.from_dict(entry(title='다른 POS')))), 'provider_already_registered')
        self.assertEqual([provider.provider_id for provider in self.registry.providers()], ['corner_pos'])

    def test_a_provider_can_be_taken_out_again(self):
        self.registry.register(Provider.from_dict(entry()))
        self.registry.unregister('corner_pos')
        self.assertEqual(self.registry.providers(), [])

    def test_entries_are_read_from_the_providers_folder_of_a_module(self):
        with tempfile.TemporaryDirectory() as folder:
            module = Path(folder) / 'some_module'
            (module / 'providers').mkdir(parents=True)
            (module / 'models').mkdir()
            (module / '__manifest__.py').write_text('{}', encoding='utf-8')
            (module / 'providers' / 'corner_pos.json').write_text(json.dumps(entry(), ensure_ascii=False), encoding='utf-8')
            (module / 'providers' / 'zeta_pos.json').write_text(json.dumps(entry(provider_id='zeta_pos'), ensure_ascii=False), encoding='utf-8')
            loaded = registry.register_module_providers(module / 'models' / 'thing.py', self.registry)
            self.assertEqual([provider.provider_id for provider in loaded], ['corner_pos', 'zeta_pos'])
            self.assertEqual([provider.provider_id for provider in self.registry.providers()], ['corner_pos', 'zeta_pos'])
            self.assertEqual(self.registry.providers({'some_module'}), loaded)
            self.assertIsNone(self.registry.get('corner_pos', {'another_module'}))
            empty = Path(folder) / 'no_providers'
            empty.mkdir()
            (empty / '__manifest__.py').write_text('{}', encoding='utf-8')
            self.assertEqual(registry.register_module_providers(empty / '__init__.py', self.registry), [])

    def test_a_file_that_is_not_an_entry_or_is_named_after_another_provider_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            (path / 'other_pos.json').write_text(json.dumps(entry()), encoding='utf-8')
            self.assertEqual(code_of(self, lambda: registry.load_provider_file(path / 'other_pos.json')), 'provider_file_name_mismatch')
            (path / 'corner_pos.json').write_text('{"provider_id": "corner_pos", "provider_id": "corner_pos"}', encoding='utf-8')
            self.assertEqual(code_of(self, lambda: registry.load_provider_file(path / 'corner_pos.json')), 'provider_file_invalid')
            (path / 'corner_pos.json').write_text('not json', encoding='utf-8')
            self.assertEqual(code_of(self, lambda: registry.load_provider_file(path / 'corner_pos.json')), 'provider_file_invalid')
            self.assertEqual(code_of(self, lambda: registry.load_provider_file(path / 'missing.json')), 'provider_file_invalid')


class TestShippedEntries(unittest.TestCase):
    def shipped(self, folder):
        loaded = ProviderRegistry()
        loaded.load_directory(folder)
        return loaded

    def test_toss_place_is_the_one_shipped_provider_and_nothing_of_it_is_verified_with_a_real_account(self):
        shipped = self.shipped(SHIPPED)
        self.assertEqual([provider.provider_id for provider in shipped.providers()], ['toss_place'])
        toss = shipped.require('toss_place')
        self.assertEqual({name: toss.state(name) for name in registry.CAPABILITIES},
                         {'orders': 'unverified', 'catalog': 'unverified', 'payments': 'unverified', 'webhook': 'unsupported'})
        self.assertEqual(toss.contract('payments'), 'toss-place-payments@1')
        self.assertTrue(toss.allows('mock_contract'))
        self.assertFalse(toss.allows('live_readonly'))
        self.assertEqual(toss.check_merchant_ref('420000000001'), '420000000001')

    def test_the_sample_provider_is_an_entry_of_a_test_module_outside_the_shipped_modules(self):
        sample = self.shipped(SAMPLE).require('sample_pos')
        self.assertEqual({name: sample.state(name) for name in registry.CAPABILITIES},
                         {'orders': 'unverified', 'catalog': 'unverified', 'payments': 'unsupported', 'webhook': 'unsupported'})
        self.assertFalse(sample.allows('live_readonly'))
        self.assertEqual(sample.check_merchant_ref('SHOP-77'), 'SHOP-77')
        self.assertFalse((ROOT / 'custom_addons' / 'agentic_smb_sample_pos').exists())

    def test_every_provider_whose_orders_may_be_used_has_an_adapter_that_takes_the_registered_credentials(self):
        for folder in (SHIPPED, SAMPLE):
            for provider in self.shipped(folder).providers():
                with self.subTest(provider=provider.provider_id):
                    self.assertIn(provider.provider_id, pos_adapters.BUILDERS)
                    self.assertEqual(pos_adapters.CREDENTIAL_FIELDS[provider.provider_id], provider.credential_fields)
                    self.assertEqual(pos_adapters.ADAPTER_TYPES[provider.provider_id].provider, provider.provider_id)

    def test_the_common_contracts_of_the_registry_are_the_ones_the_sales_rules_accept(self):
        from pos_contract import rules
        self.assertEqual(registry.COMMON_CONTRACTS, {'orders': rules.ORDERS_CONTRACT, 'catalog': rules.CATALOG_CONTRACT})


if __name__ == '__main__':
    unittest.main()
