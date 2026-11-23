"""A ready provider order becomes exactly one confirmed sales order whose total is the provider's and whose delivery
moves the stock once. Whatever happens to the order afterwards is shown to a person, never reversed automatically."""

from unittest.mock import patch
from uuid import uuid4

from odoo import Command
from odoo.addons.agentic_smb.api.records import ControlError
from odoo.addons.base.tests.common import BaseCommon
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged
from odoo.tools import mute_logger

from .. import pos_sales_rules as rules
from .common import CATALOG, MERCHANT, order, orders_envelope


def code_of(test, callback):
    with test.assertRaises(ControlError) as caught:
        callback()
    return caught.exception.code


class ProjectionCommon(BaseCommon):
    """A store in a company that keeps its books in KRW, with ten units of every mapped product in stock."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        admin = cls.env(su=True)
        krw = admin.ref('base.KRW')
        krw.active = True
        cls.shop = admin['res.company'].create({'name': 'POS sales KRW shop', 'currency_id': krw.id, 'country_id': admin.ref('base.kr').id})
        companies = {'company_id': cls.shop.id, 'company_ids': [Command.set([cls.shop.id])]}
        cls.owner = new_test_user(cls.env, login='pos_proj_owner', groups='agentic_smb.group_smb_manager', **companies)
        cls.worker = new_test_user(cls.env, login='pos_proj_worker', groups='agentic_smb.group_smb_operations_worker', **companies)
        cls.outsider = new_test_user(cls.env, login='pos_proj_outsider', groups='agentic_smb.group_smb_manager', **companies)
        cls.store = admin['smb.store'].with_user(cls.owner).with_context(allowed_company_ids=[cls.shop.id]).create({
            'name': 'POS sales projection store', 'member_ids': [Command.link(cls.worker.id)]})
        cls.connection = admin['smb.provider.connection'].with_user(cls.owner)._new(
            cls.store, 'POS sales projection connection', MERCHANT, 'mock_contract', 'local:mock-contract', str(uuid4()))
        cls.warehouse = admin['stock.warehouse'].search([('company_id', '=', cls.shop.id)], limit=1)
        cls.products = {}
        for _item, code, title, price in CATALOG:
            if code:
                product = admin['product.product'].create({'name': title, 'type': 'consu', 'is_storable': True, 'sale_ok': True,
                                                           'list_price': price + 111, 'company_id': False})
                admin['stock.quant']._update_available_quantity(product, cls.warehouse.lot_stock_id, 10)
                cls.products[code] = product

    def setUp(self):
        super().setUp()
        self.admin = self.env(su=True)

    def as_worker(self):
        return self.connection.with_user(self.worker)

    def as_owner(self):
        return self.connection.with_user(self.owner)

    def prepare(self, orders=None, codes=None):
        self.as_worker()._ingest_orders(orders_envelope(orders), str(uuid4()))
        for code in self.products if codes is None else codes:
            self.as_owner()._map_product(code, self.products[code].with_user(self.owner), str(uuid4()))

    def pos_order(self, index='001'):
        return self.admin['smb.pos.sales.order'].search([('connection_id', '=', self.connection.id), ('order_ref', '=', 'MOCK-RETAIL-' + index)])

    def project(self, index='001', *, user=None, key=None):
        return self.pos_order(index).with_user(user or self.worker)._project(key or str(uuid4()))

    def stock(self, code):
        # Fixtures are read as superuser on purpose: the test user is neither a stock user nor a member of the shop company.
        return self.admin['stock.quant']._get_available_quantity(self.products[code].sudo(), self.warehouse.sudo().lot_stock_id)

    def sales(self):
        return self.admin['sale.order'].search([('company_id', '=', self.shop.id)], order='id')


@tagged('-at_install', 'post_install')
class TestProjection(ProjectionCommon):
    def test_a_ready_order_becomes_one_confirmed_sales_order_and_moves_stock(self):
        self.prepare()
        receipt = self.project('001')
        sale = receipt.sudo().sale_order_id
        self.assertEqual((sale.state, sale.company_id, sale.currency_id.name), ('sale', self.shop, 'KRW'))
        self.assertEqual(sale.client_order_ref, 'MOCK-RETAIL-001')
        self.assertEqual(sale.amount_total, 3500)
        self.assertEqual(sale.amount_tax, 0)
        self.assertEqual([(line.product_id, line.product_uom_qty, line.price_unit) for line in sale.order_line],
                         [(self.products['SKU-WATER-500'], 2, 1000), (self.products['SKU-RAMEN-01'], 1, 1500)])
        self.assertFalse(sale.order_line.tax_ids)
        self.assertEqual(sale.picking_ids.mapped('state'), ['done'])
        self.assertEqual(sale.order_line.mapped('qty_delivered'), [2, 1])
        self.assertEqual((self.stock('SKU-WATER-500'), self.stock('SKU-RAMEN-01'), self.stock('SKU-UMBRELLA')), (8, 9, 10))
        self.assertFalse(sale.invoice_ids)
        self.assertEqual((receipt.status, receipt.total_minor, receipt.tax_minor, receipt.supply_minor, receipt.discount_minor),
                         ('projected', '3500', '319', '3181', '0'))
        self.assertEqual(receipt.sale_order_name, sale.name)
        self.assertEqual(receipt.source_hash, self.pos_order('001').source_hash)
        self.assertEqual(sorted(receipt.mapping_refs), ['SKU-RAMEN-01', 'SKU-WATER-500'])
        self.assertEqual(receipt.mapping_text.splitlines(), ['SKU-RAMEN-01 → 컵라면 (1차 대응)', 'SKU-WATER-500 → 생수 500ml (1차 대응)'])
        self.assertEqual(receipt.projected_by_id, self.worker)
        order_record = self.pos_order('001')
        self.assertEqual((order_record.projection_state, order_record.receipt_id), ('projected', receipt))
        self.assertEqual(sale.partner_id, self.connection.sudo().pos_partner_id)
        self.assertFalse(sale.user_id)

    def test_an_order_discount_is_one_negative_line_and_the_total_is_the_providers(self):
        self.prepare()
        sale = self.project('002').sudo().sale_order_id
        self.assertEqual(sale.amount_total, 6300)
        self.assertEqual([(line.product_uom_qty, line.price_unit) for line in sale.order_line], [(1, 7000), (1, -700)])
        self.assertEqual(sale.order_line[1].product_id, self.env.ref('agentic_smb_pos_sales.product_pos_discount'))
        self.assertEqual(self.stock('SKU-UMBRELLA'), 9)

    def test_product_list_price_and_product_taxes_do_not_change_the_amount(self):
        group = self.admin['account.tax.group'].create({'name': 'POS sales unit VAT group', 'company_id': self.shop.id})
        tax = self.admin['account.tax'].create({'name': 'POS sales unit VAT', 'amount': 10, 'amount_type': 'percent',
                                               'type_tax_use': 'sale', 'company_id': self.shop.id, 'tax_group_id': group.id})
        self.products['SKU-WATER-500'].sudo().taxes_id = [Command.set(tax.ids)]
        self.prepare()
        sale = self.project('001').sudo().sale_order_id
        self.assertEqual((sale.amount_total, sale.amount_tax), (3500, 0))
        self.assertFalse(sale.order_line.tax_ids)

    def test_projecting_again_returns_the_same_receipt_and_moves_nothing(self):
        self.prepare()
        key = str(uuid4())
        receipt = self.project('001', key=key)
        self.assertEqual(self.project('001', key=key), receipt)
        self.assertEqual(self.project('001'), receipt)
        self.assertEqual(self.project('001', user=self.owner), receipt)
        self.assertEqual(len(self.sales()), 1)
        self.assertEqual(self.stock('SKU-WATER-500'), 8)

    def test_orders_that_are_not_ready_are_refused_and_create_nothing(self):
        self.prepare(codes=['SKU-WATER-500'])
        for index in ('001', '003', '004'):
            with self.subTest(order=index):
                self.assertEqual(code_of(self, lambda: self.project(index)), 'order_not_ready')
        self.assertFalse(self.sales())
        self.assertFalse(self.admin['smb.pos.sales.receipt'].search([('connection_id', '=', self.connection.id)]))
        self.assertEqual(self.stock('SKU-WATER-500'), 10)

    def test_a_mapping_removed_after_the_order_became_ready_stops_the_projection(self):
        self.prepare()
        stale = self.pos_order('002')
        self.assertEqual(stale.readiness, 'ready')
        # The stored readiness is not trusted: the mapping is read again under the lock.
        mapping = self.connection.sudo()._pos_active_mapping('SKU-UMBRELLA')
        mapping._set({'status': 'retired'})
        self.assertEqual(code_of(self, lambda: self.project('002')), 'order_not_ready')

    def test_only_the_worker_or_a_manager_of_the_store_can_project(self):
        self.prepare()
        clerk = new_test_user(self.env, login='pos_proj_clerk', groups='agentic_smb.group_smb_worker',
                              company_id=self.shop.id, company_ids=[Command.set([self.shop.id])])
        self.store.sudo().write({'member_ids': [Command.link(clerk.id)]})
        self.assertEqual(code_of(self, lambda: self.project('001', user=clerk)), 'role_forbidden')
        with self.assertRaises((ControlError, AccessError)):
            self.project('001', user=self.outsider)
        self.assertFalse(self.sales())

    def test_a_company_that_does_not_keep_krw_is_refused(self):
        self.prepare()
        self.shop.sudo().currency_id = self.admin.ref('base.USD')
        self.assertEqual(code_of(self, lambda: self.project('001')), 'currency_not_supported')
        self.assertFalse(self.sales())

    def test_a_company_without_a_warehouse_is_refused(self):
        # Outside tests Odoo does not create a warehouse for a new company, so this is what a fresh tenant company looks like.
        self.prepare()
        # A warehouse that holds stock cannot be archived, so the lookup is made to find none.
        with patch.object(self.registry['stock.warehouse'], 'search', lambda model, *args, **kwargs: model.browse()):
            self.assertEqual(code_of(self, lambda: self.project('001')), 'warehouse_required')
            with self.assertRaises(UserError) as caught:
                self.pos_order('001').with_user(self.owner).action_project()
        self.assertIn('warehouse_required', str(caught.exception))
        self.assertFalse(self.sales())

    def test_the_sales_order_uses_the_warehouse_of_the_store_company(self):
        connection_model = self.env['smb.provider.connection']
        self.assertEqual(connection_model._pos_projection_warehouse(self.shop), self.warehouse)
        self.prepare()
        self.assertEqual(self.project('001').sudo().sale_order_id.warehouse_id, self.warehouse)

    def test_a_document_whose_total_differs_from_the_provider_is_rolled_back(self):
        self.prepare()
        real = rules.sale_plan

        def wrong(order_snapshot, products, fulfilment):
            plan = real(order_snapshot, products, fulfilment)
            plan['lines'][0]['unit_minor'] += 1
            return plan
        with patch.object(rules, 'sale_plan', wrong):
            self.assertEqual(code_of(self, lambda: self.project('001')), 'projection_amount_mismatch')
        self.assertFalse(self.sales())
        self.assertEqual(self.stock('SKU-WATER-500'), 10)
        self.assertEqual(self.pos_order('001').projection_state, 'pending')
        self.assertEqual(self.project('001').status, 'projected')            # the same order projects once the fault is gone

    def test_one_order_has_one_receipt(self):
        self.prepare()
        receipt = self.project('001')
        with self.assertRaises(Exception), mute_logger('odoo.sql_db'), self.env.cr.savepoint():
            self.admin['smb.pos.sales.receipt']._make(self.store, {
                'connection_id': self.connection.id, 'order_id': receipt.order_id.id, 'sale_order_id': receipt.sudo().sale_order_id.id,
                'sale_order_name': 'X', 'status': 'projected', 'total_minor': '1', 'tax_minor': '0', 'supply_minor': '0',
                'discount_minor': '0', 'source_hash': '0' * 64, 'mapping_refs': {}, 'projected_at': receipt.projected_at,
                'projected_by_id': self.worker.id})
        with self.assertRaises(AccessError):
            receipt.with_user(self.owner).write({'status': 'reviewed'})


@tagged('-at_install', 'post_install')
class TestProjectionBatch(ProjectionCommon):
    def test_ready_orders_are_projected_and_the_rest_is_left(self):
        self.prepare()
        key = str(uuid4())
        result = self.as_worker()._project_ready(key)
        self.assertEqual(result['projected'], ['MOCK-RETAIL-001', 'MOCK-RETAIL-002'])
        self.assertEqual((result['failed'], result['remaining_ready']), ([], 0))
        self.assertEqual(sorted(self.sales().mapped('amount_total')), [3500, 6300])
        self.assertEqual(self.as_worker()._project_ready(key), result)
        again = self.as_worker()._project_ready(str(uuid4()))
        self.assertEqual((again['projected'], again['failed']), ([], []))
        self.assertEqual(len(self.sales()), 2)
        summary = self.as_worker()._pos_sales_payload()
        self.assertEqual(summary['projected_orders'], 2)

    def test_one_failing_order_does_not_stop_the_others(self):
        self.prepare()
        real = rules.sale_plan

        def wrong_for_first(order_snapshot, products, fulfilment):
            plan = real(order_snapshot, products, fulfilment)
            if order_snapshot['order_id'] == 'MOCK-RETAIL-001':
                plan['lines'][0]['unit_minor'] += 1
            return plan
        with patch.object(rules, 'sale_plan', wrong_for_first):
            result = self.as_worker()._project_ready(str(uuid4()))
        self.assertEqual(result['projected'], ['MOCK-RETAIL-002'])
        self.assertEqual(result['failed'], [{'order_id': 'MOCK-RETAIL-001', 'code': 'projection_amount_mismatch'}])
        self.assertEqual(result['remaining_ready'], 1)
        self.assertEqual(self.pos_order('001').projection_error, 'projection_amount_mismatch')
        self.assertEqual(self.sales().mapped('amount_total'), [6300])
        self.as_worker()._project_ready(str(uuid4()))
        self.assertFalse(self.pos_order('001').projection_error)

    def test_limit_and_role(self):
        self.prepare()
        self.assertEqual(self.as_worker()._project_ready(str(uuid4()), 1)['remaining_ready'], 1)
        for value in (0, 201, '5', True):
            with self.subTest(limit=value):
                self.assertEqual(code_of(self, lambda: self.as_worker()._project_ready(str(uuid4()), value)), 'invalid_limit')
        with self.assertRaises((ControlError, AccessError)):
            self.connection.with_user(self.outsider)._project_ready(str(uuid4()))


@tagged('-at_install', 'post_install')
class TestAfterProjection(ProjectionCommon):
    def incidents(self):
        return self.admin['smb.operations.incident'].search([('connection_id', '=', self.connection.id), ('kind', '=', 'projection_review')])

    def test_a_cancellation_after_projection_asks_a_person_and_reverses_nothing(self):
        self.prepare()
        receipt = self.project('001')
        sale = receipt.sudo().sale_order_id
        cancelled = order('001', [(0, 2), (1, 1)], state='CANCELLED', minutes=30)
        self.as_worker()._ingest_orders(orders_envelope([cancelled]), str(uuid4()))
        self.assertEqual((receipt.status, receipt.review_reason), ('review', 'cancelled_after_projection'))
        self.assertEqual(self.pos_order('001').projection_state, 'review')
        self.assertEqual((sale.state, self.stock('SKU-WATER-500')), ('sale', 8))
        self.assertEqual(self.incidents().mapped('status'), ['open'])
        self.assertEqual(code_of(self, lambda: receipt.with_user(self.worker)._resolve_review(str(uuid4()))), 'role_forbidden')
        receipt.with_user(self.owner)._resolve_review(str(uuid4()))
        self.assertEqual((receipt.status, receipt.reviewed_by_id), ('reviewed', self.owner))
        self.assertEqual(self.pos_order('001').projection_state, 'reviewed')
        self.assertEqual(self.incidents().mapped('status'), ['resolved'])
        self.assertEqual((sale.state, self.stock('SKU-WATER-500')), ('sale', 8))      # still nothing reversed
        self.assertEqual(self.project('001'), receipt)                                 # and it is never projected again

    def test_a_changed_order_after_projection_asks_a_person(self):
        self.prepare()
        receipt = self.project('001')
        changed = order('001', [(0, 3), (1, 1)], minutes=30)
        self.as_worker()._ingest_orders(orders_envelope([changed]), str(uuid4()))
        self.assertEqual((receipt.status, receipt.review_reason), ('review', 'changed_after_projection'))
        self.assertEqual(len(self.sales()), 1)
        # The changed order is never projected a second time; the other ready order still is.
        self.assertEqual(self.as_worker()._project_ready(str(uuid4()))['projected'], ['MOCK-RETAIL-002'])
        self.assertEqual(len(self.sales()), 2)
        self.assertEqual(self.pos_order('001').receipt_id, receipt)

    def test_the_incident_stays_open_while_another_receipt_waits(self):
        self.prepare()
        first, second = self.project('001'), self.project('002')
        self.as_worker()._ingest_orders(orders_envelope([
            order('001', [(0, 2), (1, 1)], state='CANCELLED', minutes=30),
            order('002', [(2, 1)], discount=700, state='CANCELLED', minutes=30)]), str(uuid4()))
        self.assertEqual(len(self.incidents()), 1)
        first.with_user(self.owner)._resolve_review(str(uuid4()))
        self.assertEqual(self.incidents().status, 'open')
        second.with_user(self.owner)._resolve_review(str(uuid4()))
        self.assertEqual(self.incidents().status, 'resolved')

    def test_screen_actions_explain_refusals_in_korean(self):
        self.prepare(codes=['SKU-WATER-500'])
        with self.assertRaises(UserError) as caught:
            self.pos_order('001').with_user(self.owner).action_project()
        self.assertNotIsInstance(caught.exception, ControlError)
        self.assertIn('order_not_ready', str(caught.exception))
        self.prepare(orders=[], codes=['SKU-RAMEN-01'])
        self.assertTrue(self.pos_order('001').with_user(self.owner).action_project())
        self.assertEqual(self.pos_order('001').projection_state, 'projected')
