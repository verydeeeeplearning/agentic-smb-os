"""Rules of a provider connection as the control plane sees it: where its credentials are kept and how they are named."""

import json
import unittest

from saas.domain.connector import (CREDENTIAL_PREFIX, ConnectorProvider, InvalidConnectorError, check_connection, credential_name,
                                   credential_ref, unpack)
from saas.domain.secret import Secret

TOSS = ConnectorProvider('toss_place', '토스플레이스', '[1-9][0-9]{0,17}', ('access_key', 'secret_key'), (('orders', 'unverified'),))


def secrets(**values):
    return {name: Secret(value) for name, value in values.items()}


class CredentialNameTest(unittest.TestCase):
    def test_the_name_says_the_provider_and_the_store_and_is_a_valid_secret_name(self):
        self.assertEqual(credential_name('toss_place', '420000000001'), 'connector/toss_place/r_420000000001')
        self.assertEqual(credential_name('sample_pos', 'shop_77'), 'connector/sample_pos/r_shop_77')
        self.assertRegex(credential_name('sample_pos', 'SHOP-77'), r'^connector/sample_pos/h_[0-9a-f]{16}$')
        self.assertTrue(credential_name('toss_place', '420000000001').startswith(CREDENTIAL_PREFIX))

    def test_a_store_reference_that_does_not_fit_gets_a_digest_and_two_references_never_share_a_name(self):
        long_name = credential_name('sample_pos', 'SHOP-' + '9' * 80)
        self.assertLessEqual(len(long_name), 64)
        self.assertRegex(long_name, r'^connector/sample_pos/h_[0-9a-f]{16}$')
        self.assertRegex(credential_name('sample_pos', '9' * 60), r'^connector/sample_pos/h_[0-9a-f]{16}$')   # too long, not a wrong character
        self.assertNotEqual(credential_name('sample_pos', 'SHOP-77'), credential_name('sample_pos', 'shop_77'))
        self.assertRegex(credential_name('sample_pos', '---'), r'^connector/sample_pos/h_[0-9a-f]{16}$')
        self.assertRegex(credential_name('sample_pos', ''), r'^connector/sample_pos/h_[0-9a-f]{16}$')   # nothing is not a reference
        with self.assertRaises(InvalidConnectorError):                      # half a surrogate pair cannot be written as UTF-8
            credential_name('sample_pos', 'SHOP-\ud800')
        for provider_id in ('Sample POS', 'sample/pos', ''):                # a name is only made for a provider id that is one
            with self.subTest(provider_id=provider_id), self.assertRaises(InvalidConnectorError):
                credential_name(provider_id, 'SHOP-77')

    def test_the_provider_and_the_reference_are_kept_apart_so_no_two_pairs_share_a_name(self):
        providers = ('toss', 'toss_place', 'toss_place_b', 'sample_pos')
        references = ('place_42', '42', 'b_42', 'place', '', 'SHOP-77', 'shop_77', '0123456789abcdef', 'x' * 60)
        names = {}
        for provider_id in providers:
            for merchant_ref in references:
                name = credential_name(provider_id, merchant_ref)
                self.assertNotIn(name, names, f'{(provider_id, merchant_ref)} shares a name with {names.get(name)}')
                names[name] = (provider_id, merchant_ref)
        digest = credential_name('sample_pos', 'SHOP-77').rsplit('h_', 1)[1]
        self.assertNotEqual(credential_name('sample_pos', digest), credential_name('sample_pos', 'SHOP-77'))   # a reference that looks like a digest

    def test_every_name_fits_the_secret_store_even_with_the_longest_provider_id(self):
        longest = 'p' + 'q' * 31
        for merchant_ref in ('1', '9' * 18, 'a' * 19, 'a' * 20, 'SHOP-' + '9' * 80):
            with self.subTest(length=len(merchant_ref)):
                name = credential_name(longest, merchant_ref)
                self.assertLessEqual(len(name), 64)
                self.assertRegex(name, r'^[a-z][a-z0-9_/]{0,63}$')       # the name pattern of both secret stores
                self.assertEqual(credential_ref(name), 'control:' + name)
        at_limit = credential_name(longest, 'a' * 19)                       # the longest reference that is still used as it is
        self.assertEqual((len(at_limit), at_limit.split('/')[2][:2]), (64, 'r_'))
        self.assertEqual(credential_name(longest, 'a' * 20).split('/')[2][:2], 'h_')

    def test_a_store_reference_that_is_not_text_is_refused_as_a_connector_error(self):
        for bad in (None, 42, b'x', ['a'], object()):
            with self.subTest(bad=type(bad).__name__), self.assertRaises(InvalidConnectorError):
                credential_name('sample_pos', bad)

    def test_the_reference_a_customer_database_keeps_is_the_name_behind_a_prefix(self):
        self.assertEqual(credential_ref('connector/toss_place/r_420000000001'), 'control:connector/toss_place/r_420000000001')
        self.assertEqual(credential_ref('connector/sample_pos/h_0123456789abcdef'), 'control:connector/sample_pos/h_0123456789abcdef')
        for bad in ('service/control_worker', 'admin_password', 'connector/', 'connector/Upper', '', 'connector/toss_place_420000000001',
                    'connector/toss_place/x_1', 'connector/toss_place/r_', 'connector/toss_place/r_Upper', 'connector//r_1',
                    'connector/toss_place/r_1/extra', 'connector/toss_place/h_' + 'a' * 60):
            with self.subTest(bad=bad), self.assertRaises(InvalidConnectorError):
                credential_ref(bad)


class ProviderTest(unittest.TestCase):
    def test_an_entry_of_the_registry_gives_the_provider(self):
        entry = {'schema_version': 1, 'provider_id': 'toss_place', 'title': '토스플레이스', 'merchant_ref_pattern': '[1-9][0-9]{0,17}',
                 'credential_fields': ['access_key', 'secret_key'], 'capabilities': {'orders': {'state': 'unverified', 'contract': 'pos-orders@1'}}}
        self.assertEqual(ConnectorProvider.from_entry(entry), TOSS)
        for broken in ({}, dict(entry, provider_id=5), dict(entry, credential_fields=[]), dict(entry, credential_fields='access_key'),
                       dict(entry, merchant_ref_pattern='[0-9'), {key: value for key, value in entry.items() if key != 'title'}, []):
            with self.subTest(broken=str(broken)[:40]), self.assertRaises(InvalidConnectorError):
                ConnectorProvider.from_entry(broken)

    def test_the_store_reference_must_have_the_shape_of_the_provider(self):
        self.assertEqual(TOSS.check_merchant_ref('420000000001'), '420000000001')
        for bad in ('SHOP-77', '0420', '', None, 42):
            with self.subTest(bad=bad), self.assertRaises(InvalidConnectorError):
                TOSS.check_merchant_ref(bad)

    def test_credentials_are_packed_as_one_secret_with_exactly_the_fields_of_the_provider(self):
        packed = TOSS.pack(secrets(access_key='ACCESS-VALUE', secret_key='SECRET-VALUE'))
        self.assertIsInstance(packed, Secret)
        self.assertNotIn('SECRET-VALUE', repr(packed))
        self.assertEqual(json.loads(packed.reveal()), {'access_key': 'ACCESS-VALUE', 'secret_key': 'SECRET-VALUE'})
        self.assertEqual(unpack(packed), {'access_key': 'ACCESS-VALUE', 'secret_key': 'SECRET-VALUE'})

    def test_missing_extra_or_unusable_credential_values_are_refused_without_showing_them(self):
        cases = {
            'missing': secrets(access_key='ACCESS-VALUE'),
            'extra': secrets(access_key='ACCESS-VALUE', secret_key='SECRET-VALUE', token='TOKEN-VALUE'),
            'too long': secrets(access_key='ACCESS-VALUE', secret_key='S' * 4097),
            'line break': secrets(access_key='ACCESS-VALUE', secret_key='SECRET\nVALUE'),
            'surrounding blank': secrets(access_key=' ACCESS-VALUE', secret_key='SECRET-VALUE'),
            'text that cannot be stored': secrets(access_key='ACCESS-VALUE', secret_key='SECRET\ud800VALUE'),
            'plain text instead of a secret': {'access_key': 'ACCESS-VALUE', 'secret_key': 'SECRET-VALUE'},
        }
        for name, values in cases.items():
            with self.subTest(case=name), self.assertRaises(InvalidConnectorError) as caught:
                TOSS.pack(values)
            self.assertNotIn('VALUE', str(caught.exception))

    def test_a_stored_secret_that_is_not_a_credential_object_is_refused(self):
        for text in ('not json', '[]', '{"access_key": 5}', '{}'):
            with self.subTest(text=text), self.assertRaises(InvalidConnectorError) as caught:
                unpack(Secret(text))
            self.assertNotIn(text, str(caught.exception))


class CapabilityTest(unittest.TestCase):
    """What the registry entry says a provider can do. Only the state of each capability is kept; the contracts stay with Odoo."""

    @staticmethod
    def entry(**states):
        return {'schema_version': 1, 'provider_id': 'toss_place', 'title': '토스플레이스', 'merchant_ref_pattern': '[1-9][0-9]{0,17}',
                'credential_fields': ['access_key', 'secret_key'],
                'capabilities': {name: {'state': state} if state == 'unsupported' else {'state': state, 'contract': f'pos-{name}@1'}
                                 for name, state in states.items()}}

    def provider(self, **states):
        return ConnectorProvider.from_entry(self.entry(**states))

    def test_the_state_of_every_capability_is_kept_in_one_fixed_order(self):
        provider = self.provider(orders='available', webhook='unsupported', catalog='unverified', payments='approval_required')
        self.assertEqual(provider.capabilities, (('catalog', 'unverified'), ('orders', 'available'), ('payments', 'approval_required'),
                                                 ('webhook', 'unsupported')))
        self.assertEqual(provider, self.provider(payments='approval_required', catalog='unverified', webhook='unsupported', orders='available'))

    def test_a_real_store_may_be_read_only_when_orders_and_catalog_are_both_available(self):
        cases = ((dict(orders='available', catalog='available'), True),
                 (dict(orders='available', catalog='available', payments='unverified', webhook='unsupported'), True),
                 (dict(orders='available', catalog='unverified'), False), (dict(orders='unverified', catalog='available'), False),
                 (dict(orders='available'), False), (dict(catalog='available'), False),
                 (dict(orders='approval_required', catalog='available'), False), (dict(orders='available', catalog='unsupported'), False),
                 (dict(orders='unverified', catalog='unverified'), False), (dict(payments='available', webhook='available'), False))
        for states, ready in cases:
            with self.subTest(states=states):
                self.assertIs(self.provider(**states).live_ready, ready)

    def test_a_provider_without_capabilities_is_never_ready(self):
        entry = self.entry(orders='available', catalog='available')
        del entry['capabilities']
        provider = ConnectorProvider.from_entry(entry)
        self.assertEqual(provider.capabilities, ())
        self.assertIs(provider.live_ready, False)
        self.assertIs(TOSS.live_ready, False)

    def test_a_state_this_version_does_not_know_is_refused_and_never_taken_as_available(self):
        good = self.entry(orders='available', catalog='available')['capabilities']
        for broken in ({'orders': {'state': 'live'}}, {'orders': {'state': 'AVAILABLE'}}, {'orders': {'state': None}}, {'orders': {'state': 5}},
                       {'orders': {'contract': 'pos-orders@1'}}, {'orders': 'available'}, {'orders': None}, {5: {'state': 'available'}},
                       [('orders', 'available')], 'available', 5, None):
            with self.subTest(broken=str(broken)[:50]), self.assertRaises(InvalidConnectorError):
                ConnectorProvider.from_entry(dict(self.entry(), capabilities={**good, **broken} if isinstance(broken, dict) else broken))

    def test_a_capability_name_has_the_shape_of_a_field_name(self):
        fields = ('toss_place', 'Toss', '[0-9]+', ('token',))
        for name in ('', 'Orders', 'order s', '1orders', 'orders/list', 'o' * 33):
            with self.subTest(name=name), self.assertRaises(InvalidConnectorError):
                ConnectorProvider(*fields, ((name, 'available'),))
            with self.subTest(name=name, source='entry'), self.assertRaises(InvalidConnectorError):
                ConnectorProvider.from_entry(dict(self.entry(), capabilities={name: {'state': 'available'}}))

    def test_a_capability_without_a_state_is_refused_for_its_capabilities_and_not_for_the_other_fields_of_the_entry(self):
        with self.assertRaisesRegex(InvalidConnectorError, 'capabilities'):
            ConnectorProvider.from_entry(dict(self.entry(), capabilities={'orders': {'contract': 'pos-orders@1'}}))

    def test_a_provider_built_by_hand_is_checked_like_one_read_from_an_entry(self):
        fields = ('toss_place', '토스플레이스', '[1-9][0-9]{0,17}', ('access_key',))
        ConnectorProvider(*fields, (('orders', 'available'), ('catalog', 'available')))
        for broken in ([('orders', 'available')], (('orders', 'live'),), (('orders',),), (('orders', 'available', 'extra'),),
                       (('orders', 'available'), ('orders', 'unverified')), ((5, 'available'),), 'available'):
            with self.subTest(broken=str(broken)), self.assertRaises(InvalidConnectorError):
                ConnectorProvider(*fields, broken)


class ConnectionTest(unittest.TestCase):
    def test_a_connection_has_a_name_a_known_mode_and_a_known_fulfilment(self):
        check_connection(name='성수 본점 토스', mode='mock_contract', fulfilment='immediate')
        check_connection(name='x', mode='live_readonly', fulfilment='deferred')
        for values in (dict(name='', mode='mock_contract', fulfilment='immediate'), dict(name=' x', mode='mock_contract', fulfilment='immediate'),
                       dict(name='x' * 101, mode='mock_contract', fulfilment='immediate'), dict(name='x', mode='production', fulfilment='immediate'),
                       dict(name='x', mode='mock_contract', fulfilment='later'), dict(name=None, mode='mock_contract', fulfilment='immediate')):
            with self.subTest(values=values), self.assertRaises(InvalidConnectorError):
                check_connection(**values)


if __name__ == '__main__':
    unittest.main()
