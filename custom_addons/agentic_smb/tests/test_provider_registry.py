"""A connection names a registered provider. What the provider may do is its registry entry; no provider is called."""

from uuid import uuid4

from odoo.tests import tagged

from ..models.control_record import ControlError
from ..provider_registry import REGISTRY, Provider
from .test_operations import OperationsCommon, envelope

MOCK_REF = 'local:mock-contract'


def entry(provider_id, pattern, **states):
    """A registry entry. ``states`` gives the state of each capability; the rest is unsupported."""
    contracts = {'orders': 'pos-orders@1', 'catalog': 'pos-catalog@1', 'payments': provider_id.replace('_', '-') + '-payments@1',
                 'webhook': provider_id.replace('_', '-') + '-hooks@1'}
    capabilities = {name: {'state': 'unsupported'} for name in contracts}
    capabilities.update({name: {'state': state, 'contract': contracts[name]} for name, state in states.items()})
    return {'schema_version': 1, 'provider_id': provider_id, 'title': 'Unit ' + provider_id, 'merchant_ref_pattern': pattern,
            'credential_fields': ['token'], 'capabilities': capabilities}


SAMPLE = entry('sample_pos', 'SHOP-[0-9]{1,12}', orders='unverified', catalog='unverified')


def registered(test, data):
    """Register a provider for one test."""
    provider = REGISTRY.register(Provider.from_dict(data))
    test.addCleanup(REGISTRY.unregister, provider.provider_id)
    return provider


def code_of(test, callback):
    with test.assertRaises(ControlError) as caught:
        callback()
    return caught.exception.code


@tagged('-at_install', 'post_install')
class TestProviderRegistry(OperationsCommon):
    def new(self, *, provider='toss_place', merchant_ref='420000000001', mode='mock_contract', credential_ref=MOCK_REF, user=None):
        model = self.ops_env(user)['smb.provider.connection']
        return model._new(self.store, 'Unit ' + str(provider), merchant_ref, mode, credential_ref, str(uuid4()), provider)

    def test_the_shipped_provider_is_registered_and_a_connection_names_it(self):
        self.assertEqual(REGISTRY.require('toss_place').title, '토스플레이스')
        connection = self.connection()                      # the provider is toss_place unless another one is named
        self.assertEqual(connection.provider, 'toss_place')
        self.assertEqual(connection.with_user(self.worker)._as_payload()['provider'], 'toss_place')
        self.assertIn(('toss_place', '토스플레이스'), connection._fields['provider'].get_description(self.env)['selection'])

    def test_a_connection_of_an_unregistered_provider_is_refused(self):
        for provider in ('sample_pos', 'naver_smartstore', '', None, 5):
            with self.subTest(provider=provider):
                self.assertEqual(code_of(self, lambda: self.new(provider=provider, merchant_ref='SHOP-77')), 'provider_unknown')
        self.assertFalse(self.env['smb.provider.connection'].sudo().search_count([('store_id', '=', self.store.id)]))

    def test_a_registered_second_provider_gets_a_connection_with_its_own_store_reference(self):
        registered(self, SAMPLE)
        connection = self.new(provider='sample_pos', merchant_ref='SHOP-77')
        self.assertEqual((connection.provider, connection.merchant_ref, connection.mode), ('sample_pos', 'SHOP-77', 'mock_contract'))
        self.assertIn(('sample_pos', 'Unit sample_pos'), connection._fields['provider'].get_description(self.env)['selection'])
        self.assertEqual(code_of(self, lambda: self.new(provider='sample_pos', merchant_ref='420000000001')), 'provider_merchant_ref_invalid')
        self.assertEqual(code_of(self, lambda: self.new(provider='toss_place', merchant_ref='SHOP-77')), 'provider_merchant_ref_invalid')

    def test_a_real_store_is_refused_while_nothing_of_the_provider_is_verified(self):
        registered(self, SAMPLE)
        for provider, merchant_ref in (('toss_place', '420000000001'), ('sample_pos', 'SHOP-77')):
            for credential_ref in (MOCK_REF, 'control:connector/unit'):
                with self.subTest(provider=provider, credential_ref=credential_ref):
                    self.assertEqual(code_of(self, lambda: self.new(provider=provider, merchant_ref=merchant_ref, mode='live_readonly',
                                                                    credential_ref=credential_ref)),
                                     'actual_store_authorization_not_configured')
        self.assertEqual(code_of(self, lambda: self.new(mode='production')), 'actual_store_authorization_not_configured')

    def test_a_real_store_is_allowed_once_a_capability_is_verified_and_needs_registered_credentials(self):
        registered(self, entry('verified_pos', 'V[0-9]{3}', orders='available', catalog='unverified'))
        connection = self.new(provider='verified_pos', merchant_ref='V042', mode='live_readonly', credential_ref='control:connector/verified_pos_v042')
        self.assertEqual((connection.mode, connection.credential_ref), ('live_readonly', 'control:connector/verified_pos_v042'))
        connection.with_user(self.worker)._enabled()
        # The mock reference belongs to a controlled copy; a real store never uses it.
        self.assertEqual(code_of(self, lambda: self.new(provider='verified_pos', merchant_ref='V043', mode='live_readonly')), 'invalid_provider_setup')

    def test_a_provider_that_offers_no_data_gets_no_connection(self):
        registered(self, entry('hook_pos', 'H[0-9]{3}', webhook='available', payments='approval_required'))
        self.assertEqual(code_of(self, lambda: self.new(provider='hook_pos', merchant_ref='H001')), 'provider_not_usable')

    def test_the_credential_reference_is_the_mock_one_or_a_name_in_the_control_plane(self):
        for index, credential_ref in enumerate(('control:connector/toss_place/r_420000000001', 'control:a', 'control:' + 'a' * 64)):
            with self.subTest(credential_ref=credential_ref):
                self.assertEqual(self.new(merchant_ref=str(420000000100 + index), credential_ref=credential_ref).credential_ref, credential_ref)
        for credential_ref in ('control:', 'control:Connector/x', 'control:connector/../x', 'control:' + 'a' * 65, 'vault:x', 'local:other',
                               'control:connector/x y', '', None, ['control:a'], 'MOCK-SECRET-I7'):
            with self.subTest(credential_ref=credential_ref):
                self.assertEqual(code_of(self, lambda: self.new(merchant_ref='420000000200', credential_ref=credential_ref)), 'invalid_provider_setup')

    def test_data_of_a_capability_the_provider_may_not_use_is_refused_before_it_is_read(self):
        registered(self, SAMPLE)                            # no payments
        registered(self, entry('gated_pos', 'G[0-9]{3}', payments='approval_required', orders='unverified'))
        sample = self.new(provider='sample_pos', merchant_ref='SHOP-77')
        gated = self.new(provider='gated_pos', merchant_ref='G001')
        self.assertEqual(code_of(self, lambda: self.ingest(sample)), 'provider_capability_unsupported')
        self.assertEqual(code_of(self, lambda: self.ingest(gated)), 'provider_approval_required')
        self.assertFalse(self.env['smb.provider.sync'].sudo().search_count([('connection_id', 'in', (sample | gated).ids)]))
        self.assertEqual(self.ingest(self.connection(), envelope()).status, 'complete')   # toss_place payments are usable with a mock

    def test_a_connection_stops_when_its_provider_is_no_longer_registered(self):
        registered(self, SAMPLE)
        connection = self.new(provider='sample_pos', merchant_ref='SHOP-77')
        REGISTRY.unregister('sample_pos')
        self.assertEqual(code_of(self, lambda: connection.with_user(self.worker)._enabled()), 'provider_unknown')
        self.assertEqual(connection.capability_text, '등록되지 않은 공급자입니다. 이 연결은 사용할 수 없습니다.')

    def test_the_form_shows_the_state_of_every_capability(self):
        self.assertEqual(self.connection().capability_text.splitlines(), [
            '주문: 가상 매장에서만 사용 가능 (실제 계정으로 검증 전)', '상품 목록: 가상 매장에서만 사용 가능 (실제 계정으로 검증 전)',
            '결제: 가상 매장에서만 사용 가능 (실제 계정으로 검증 전)', '웹훅: 지원하지 않음'])

    def test_the_registration_window_takes_the_provider(self):
        registered(self, SAMPLE)
        intake = self.env['smb.operations.intake'].with_user(self.owner)
        self.assertEqual(intake.default_get(['provider'])['provider'], 'toss_place')
        action = intake.create({'store_id': self.store.id, 'name': 'Unit window', 'merchant_ref': 'SHOP-78', 'provider': 'sample_pos'}).action_register()
        connection = self.env['smb.provider.connection'].sudo().browse(action['res_id'])
        self.assertEqual((connection.provider, connection.merchant_ref, connection.credential_ref), ('sample_pos', 'SHOP-78', MOCK_REF))
