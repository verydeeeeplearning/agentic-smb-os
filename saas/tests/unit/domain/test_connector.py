"""Rules of a provider connection as the control plane sees it: where its credentials are kept and how they are named."""

import json
import unittest

from saas.domain.connector import (CREDENTIAL_PREFIX, ConnectorProvider, InvalidConnectorError, check_connection, credential_name,
                                   credential_ref, unpack)
from saas.domain.secret import Secret

TOSS = ConnectorProvider('toss_place', '토스플레이스', '[1-9][0-9]{0,17}', ('access_key', 'secret_key'))


def secrets(**values):
    return {name: Secret(value) for name, value in values.items()}


class CredentialNameTest(unittest.TestCase):
    def test_the_name_says_the_provider_and_the_store_and_is_a_valid_secret_name(self):
        self.assertEqual(credential_name('toss_place', '420000000001'), 'connector/toss_place_420000000001')
        self.assertEqual(credential_name('sample_pos', 'shop_77'), 'connector/sample_pos_shop_77')
        self.assertRegex(credential_name('sample_pos', 'SHOP-77'), r'^connector/sample_pos_[0-9a-f]{16}$')
        self.assertTrue(credential_name('toss_place', '420000000001').startswith(CREDENTIAL_PREFIX))

    def test_a_store_reference_that_does_not_fit_gets_a_digest_and_two_references_never_share_a_name(self):
        long_name = credential_name('sample_pos', 'SHOP-' + '9' * 80)
        self.assertLessEqual(len(long_name), 64)
        self.assertRegex(long_name, r'^connector/sample_pos_[0-9a-f]{16}$')
        self.assertNotEqual(credential_name('sample_pos', 'SHOP-77'), credential_name('sample_pos', 'shop_77'))
        self.assertRegex(credential_name('sample_pos', '---'), r'^connector/sample_pos_[0-9a-f]{16}$')
        self.assertRegex(credential_name('sample_pos', ''), r'^connector/sample_pos_[0-9a-f]{16}$')   # nothing is not a reference
        with self.assertRaises(InvalidConnectorError):                      # half a surrogate pair cannot be written as UTF-8
            credential_name('sample_pos', 'SHOP-\ud800')
        for provider_id in ('Sample POS', 'sample/pos', ''):                # a name is only made for a provider id that is one
            with self.subTest(provider_id=provider_id), self.assertRaises(InvalidConnectorError):
                credential_name(provider_id, 'SHOP-77')

    def test_the_reference_a_customer_database_keeps_is_the_name_behind_a_prefix(self):
        self.assertEqual(credential_ref('connector/toss_place_420000000001'), 'control:connector/toss_place_420000000001')
        for bad in ('service/control_worker', 'admin_password', 'connector/', 'connector/Upper', ''):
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
