"""A second provider needs a registry entry and nothing in this module: its orders arrive in the common contract and
become sales orders through the same rules. The provider is registered by the test; no provider is called."""

import copy
from uuid import uuid4

from odoo.addons.agentic_smb.provider_registry import REGISTRY, Provider
from odoo.addons.agentic_smb.tests.test_provider_registry import SAMPLE, entry, registered
from odoo.tests import tagged

from .common import catalog_envelope, orders_envelope
from .test_projection import ProjectionCommon, code_of

SHOP = 'SHOP-77'


def of_sample(data):
    """The same envelope as the second provider would send it for its own store."""
    return dict(copy.deepcopy(data), provider='sample_pos', merchant_ref=SHOP)


@tagged('-at_install', 'post_install')
class TestSecondProvider(ProjectionCommon):
    def setUp(self):
        super().setUp()
        registered(self, SAMPLE)
        self.second = self.admin['smb.provider.connection'].with_user(self.owner)._new(
            self.store, 'Second provider connection', SHOP, 'mock_contract', 'local:mock-contract', str(uuid4()), 'sample_pos')

    def worker_of(self, connection):
        return connection.with_user(self.worker)

    def orders_of(self, connection):
        return self.admin['smb.pos.sales.order'].search([('connection_id', '=', connection.id)], order='order_ref')

    def test_orders_of_the_second_provider_become_sales_orders_through_the_same_rules(self):
        worker = self.worker_of(self.second)
        self.assertEqual(worker._ingest_catalog(of_sample(catalog_envelope()), str(uuid4())).status, 'complete')
        self.assertEqual(worker._ingest_orders(of_sample(orders_envelope()), str(uuid4())).status, 'complete')
        for code, product in self.products.items():
            self.second.with_user(self.owner)._map_product(code, product.with_user(self.owner), str(uuid4()))
        result = worker._project_ready(str(uuid4()))
        self.assertEqual((result['projected'], result['failed'], result['remaining_ready']), (['MOCK-RETAIL-001', 'MOCK-RETAIL-002'], [], 0))
        sales = self.sales()
        self.assertEqual([(sale.state, sale.amount_total, sale.client_order_ref) for sale in sales],
                         [('sale', 3500, 'MOCK-RETAIL-001'), ('sale', 6300, 'MOCK-RETAIL-002')])
        self.assertEqual(sales.mapped('picking_ids.state'), ['done', 'done'])
        self.assertEqual((self.stock('SKU-WATER-500'), self.stock('SKU-RAMEN-01'), self.stock('SKU-UMBRELLA')), (8, 9, 9))
        self.assertEqual(sales.mapped('partner_id'), self.second.sudo().pos_partner_id)
        self.assertFalse(self.orders_of(self.connection))       # nothing reached the connection of the first provider

    def test_the_summary_tells_the_worker_which_adapter_and_which_credentials_the_connection_needs(self):
        summary = self.worker_of(self.second)._pos_sales_payload()
        self.assertEqual((summary['provider'], summary['merchant_ref'], summary['credential_ref'], summary['source_mode'], summary['fulfilment']),
                         ('sample_pos', SHOP, 'local:mock-contract', 'mock_contract', 'immediate'))
        self.assertEqual(self.worker_of(self.connection)._pos_sales_payload()['provider'], 'toss_place')

    def test_an_envelope_of_another_provider_or_store_is_refused_on_each_connection(self):
        for connection, envelope in ((self.second, orders_envelope()), (self.connection, of_sample(orders_envelope())),
                                     (self.second, dict(of_sample(orders_envelope()), merchant_ref='SHOP-78'))):
            with self.subTest(connection=connection.sudo().name, provider=envelope['provider'], merchant_ref=envelope['merchant_ref']):
                self.assertEqual(code_of(self, lambda: self.worker_of(connection)._ingest_orders(envelope, str(uuid4()))), 'provider_envelope_mismatch')
        self.assertEqual(code_of(self, lambda: self.worker_of(self.second)._ingest_catalog(catalog_envelope(), str(uuid4()))), 'provider_envelope_mismatch')
        self.assertFalse(self.orders_of(self.second) | self.orders_of(self.connection))

    def test_the_same_order_id_at_two_providers_is_two_orders(self):
        self.worker_of(self.connection)._ingest_orders(orders_envelope(), str(uuid4()))
        self.worker_of(self.second)._ingest_orders(of_sample(orders_envelope()), str(uuid4()))
        self.assertEqual(self.orders_of(self.connection).mapped('order_ref'), self.orders_of(self.second).mapped('order_ref'))
        self.assertEqual(len(self.orders_of(self.connection) | self.orders_of(self.second)), 8)

    def test_orders_and_catalog_follow_the_state_of_their_own_capability(self):
        registered(self, entry('gated_pos', 'G[0-9]{3}', orders='approval_required', catalog='unverified'))
        gated = self.admin['smb.provider.connection'].with_user(self.owner)._new(
            self.store, 'Gated provider connection', 'G001', 'mock_contract', 'local:mock-contract', str(uuid4()), 'gated_pos')

        def of_gated(data):
            return dict(copy.deepcopy(data), provider='gated_pos', merchant_ref='G001')
        self.assertEqual(code_of(self, lambda: self.worker_of(gated)._ingest_orders(of_gated(orders_envelope()), str(uuid4()))), 'provider_approval_required')
        self.assertEqual(self.worker_of(gated)._ingest_catalog(of_gated(catalog_envelope()), str(uuid4())).status, 'complete')

    def test_a_provider_that_is_taken_out_of_the_registry_is_served_no_longer(self):
        self.worker_of(self.second)._ingest_orders(of_sample(orders_envelope()), str(uuid4()))
        REGISTRY.unregister('sample_pos')
        self.assertEqual(code_of(self, lambda: self.worker_of(self.second)._ingest_orders(of_sample(orders_envelope()), str(uuid4()))), 'provider_unknown')
        self.assertEqual(code_of(self, lambda: self.worker_of(self.second)._project_ready(str(uuid4()))), 'provider_unknown')
        REGISTRY.register(Provider.from_dict(SAMPLE))            # the cleanup of the test takes it out again
