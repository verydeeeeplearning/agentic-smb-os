"""Fixtures in the shape of the orders and catalog contracts. No provider, store or model is called."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from odoo import Command
from odoo.addons.agentic_smb.models.control_record import digest
from odoo.addons.base.tests.common import BaseCommon
from odoo.tests import new_test_user

MERCHANT = '420000000001'
CATALOG = (('MOCK-ITEM-001', 'SKU-WATER-500', '생수 500ml', 1000), ('MOCK-ITEM-002', 'SKU-RAMEN-01', '컵라면', 1500),
           ('MOCK-ITEM-003', 'SKU-UMBRELLA', '우산', 7000), ('MOCK-ITEM-004', None, '코드 없는 상품', 2000))


def iso(value):
    return value.isoformat().replace('+00:00', 'Z')


ANCHOR = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=2)


def anchor():
    """One fixed moment per test process, so two snapshots built in different seconds still share a version."""
    return ANCHOR


def order(index, lines, *, discount=0, state='COMPLETED', minutes=0, paid=None, days=0):
    """An order snapshot of (catalog position, quantity) lines. ``minutes`` moves its update time forward and ``days``
    moves the whole order into the past."""
    start = anchor() - timedelta(days=days)
    at = iso(start + timedelta(minutes=minutes))
    rows = [{'ordinal': ordinal, 'item_code': CATALOG[position][1], 'item_title': CATALOG[position][2], 'category_title': '매장 상품',
             'quantity': str(quantity), 'price_type': 'FIXED', 'unit_price_minor': str(CATALOG[position][3]), 'options_minor': '0',
             'option_codes': [], 'line_discount_minor': '0', 'tax_free': False, 'dining_option': 'TOGO'}
            for ordinal, (position, quantity) in enumerate(lines, 1)]
    listed = sum(int(row['unit_price_minor']) * int(row['quantity']) for row in rows)
    total = listed - discount
    cancelled = state == 'CANCELLED'
    data = {'order_id': 'MOCK-RETAIL-' + index, 'state': state, 'source': 'POS', 'created_at': iso(start - timedelta(minutes=30)),
            'updated_at': at, 'completed_at': None if cancelled else at, 'cancelled_at': at if cancelled else None,
            'lines': rows, 'lines_total_minor': str(listed),
            'charge': {'list_minor': str(listed), 'discount_minor': str(discount), 'tip_minor': '0', 'service_minor': '0',
                       'tax_minor': str(total - total * 10 // 11), 'supply_minor': str(total * 10 // 11),
                       'tax_exempt_minor': '0', 'total_minor': str(total)},
            'payments': [{'payment_id': 'MOCK-RETAIL-PAY-' + index, 'status': 'CANCELLED' if cancelled else 'APPROVED',
                          'amount_minor': str(total if paid is None else paid)}]}
    return dict(data, raw_hash=digest(data))


def retail_orders():
    return [order('001', [(0, 2), (1, 1)]), order('002', [(2, 1)], discount=700), order('003', [(1, 2)], state='CANCELLED'),
            order('004', [(3, 1)])]


def item(position, **changes):
    item_id, code, title, price = CATALOG[position]
    data = {'item_id': item_id, 'code': code, 'title': title, 'category_title': '매장 상품', 'state': 'ON_SALE', 'enabled': True,
            'price_type': 'FIXED', 'price_minor': str(price), 'barcode': None, 'updated_at': iso(anchor())}
    data.update(changes)
    return dict(data, raw_hash=digest(data))


def pages(counts):
    stamp = iso(datetime.now(timezone.utc).replace(microsecond=0))
    result = []
    for index, count in enumerate(counts, 1):
        raw_hash = digest(['pos-sales unit page', index, count, str(uuid4())])
        result.append({'page_index': index, 'total_pages': len(counts), 'raw_hash': raw_hash,
                       'raw_ref': '.local/smb-os/pos-sales/provider-raw/' + raw_hash + '.json', 'received_at': stamp,
                       'item_count': count, 'terminal': index == len(counts) and count == 0})
    return result


def orders_envelope(orders=None, *, sync_ref=None, window=None):
    orders = retail_orders() if orders is None else orders
    return {'provider': 'toss_place', 'sync_ref': sync_ref or str(uuid4()), 'merchant_ref': MERCHANT, 'mode': 'mock_contract',
            'contract_version': 'pos-orders@1',
            'window': window or {'from': iso(anchor() - timedelta(hours=1)), 'to': iso(anchor() + timedelta(hours=1))},
            'pages': pages((len(orders), 0)), 'orders': orders, 'completed_at': iso(datetime.now(timezone.utc).replace(microsecond=0)),
            'complete_window': True, 'quarantines': [], 'observations': []}


def catalog_envelope(items=None, *, catalog_ref=None):
    items = [item(position) for position in range(4)] if items is None else items
    return {'provider': 'toss_place', 'catalog_ref': catalog_ref or str(uuid4()), 'merchant_ref': MERCHANT, 'mode': 'mock_contract',
            'contract_version': 'pos-catalog@1', 'pages': pages((len(items), 0)), 'items': items,
            'completed_at': iso(datetime.now(timezone.utc).replace(microsecond=0)), 'complete': True,
            'quarantines': [], 'observations': []}


class PosSalesCommon(BaseCommon):
    _test_user_groups = ('agentic_smb.group_smb_manager',)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = new_test_user(cls.env, login='pos_sales_owner', groups='agentic_smb.group_smb_manager', company_id=cls.company.id)
        cls.worker = new_test_user(cls.env, login='pos_sales_worker', groups='agentic_smb.group_smb_operations_worker', company_id=cls.company.id)
        cls.outsider = new_test_user(cls.env, login='pos_sales_outsider', groups='agentic_smb.group_smb_manager', company_id=cls.company.id)
        cls.store = cls.env['smb.store'].with_user(cls.owner).create({
            'name': 'POS sales unit store', 'member_ids': [Command.link(cls.worker.id)]})
        cls.connection = cls.env['smb.provider.connection'].with_user(cls.owner)._new(
            cls.store, 'POS sales unit connection', MERCHANT, 'mock_contract', 'local:mock-contract', str(uuid4()))
        cls.products = {code: cls.env['product.product'].create({
            'name': title, 'type': 'consu', 'is_storable': True, 'sale_ok': True, 'list_price': price, 'company_id': False})
            for _item, code, title, price in CATALOG if code}

    def as_worker(self):
        return self.connection.with_user(self.worker)

    def as_owner(self):
        return self.connection.with_user(self.owner)

    def ingest_orders(self, data=None, *, key=None):
        return self.as_worker()._ingest_orders(orders_envelope() if data is None else data, key or str(uuid4()))

    def ingest_catalog(self, data=None, *, key=None):
        return self.as_worker()._ingest_catalog(catalog_envelope() if data is None else data, key or str(uuid4()))

    def map_code(self, code, product=None, *, key=None):
        product = self.products[code] if product is None else product
        return self.as_owner()._map_product(code, product.with_user(self.owner), key or str(uuid4()))

    def readiness(self):
        orders = self.env['smb.pos.sales.order'].sudo().search([('connection_id', '=', self.connection.id)], order='order_ref')
        return {record.order_ref: record.readiness for record in orders}
