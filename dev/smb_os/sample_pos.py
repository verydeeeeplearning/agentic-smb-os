"""A second, made-up POS provider behind the common contract. Test data only; it is never a real provider.

Nothing here talks to a service: the "provider" is a feed object that holds a fixture. Its raw data is deliberately
unlike Toss Place. A sale has a status word, rows with a SKU and a quantity, amounts written as decimal texts in won,
local times with an offset, and it is read through cursors instead of page numbers. The adapter turns that into the
snapshots of ``pos-orders@1`` and ``pos-catalog@1``.

It exists to show and to test what a new provider costs: this adapter and a registry entry. The sales module of Odoo
does not know the provider exists.
"""

from datetime import datetime, timedelta
import json
from pathlib import Path
import re

from pos_contract import (ProviderError, catalog_envelope, code, content_hash, count, identifier, orders_envelope, page_bounds,
                          reference, stamp, text, utc_now, valid_barcode, window)

PROVIDER = 'sample_pos'
SHOP = 'SHOP-77'
SALE_STATES = {'paid': 'COMPLETED', 'void': 'CANCELLED', 'open': 'OPENED'}
TENDER_STATES = {'captured': 'APPROVED', 'reversed': 'CANCELLED'}
PRODUCT_STATES = {'on_shelf': 'ON_SALE', 'out': 'SOLD_OUT'}
_WON = re.compile(r'0|[1-9][0-9]{0,18}')
_PRODUCTS = (('P-1', 'SKU-WATER-500', '생수 500ml', '1000'), ('P-2', 'SKU-RAMEN-01', '컵라면', '1500'),
             ('P-3', 'SKU-UMBRELLA', '우산', '7000'), ('P-4', None, '코드 없는 상품', '2000'))


def fixture(opened='2026-11-06T18:00:00+09:00'):
    """Four products and four sales of one shop: two paid (one with a markdown), one void and one still open.
    ``opened`` is the moment the first sale was opened; the others follow it."""
    start = datetime.fromisoformat(opened)

    def at(minutes):
        return (start + timedelta(minutes=minutes)).isoformat()

    def sale(number, status, rows, markdown, opened_at, changed_at):
        listed = sum(int(_PRODUCTS[position][3]) * quantity for position, quantity in rows)
        total = listed - markdown
        return {'sale_no': 'S-%d' % number, 'shop': SHOP, 'status': status, 'channel': 'counter', 'opened': at(opened_at),
                'changed': at(changed_at),
                'rows': [{'sku': _PRODUCTS[position][1], 'label': _PRODUCTS[position][2], 'group': '매장 상품', 'qty': quantity,
                          'each': _PRODUCTS[position][3], 'vat_free': False} for position, quantity in rows],
                'markdown': str(markdown), 'vat': str(total - total * 10 // 11), 'net': str(total * 10 // 11),
                'tender': [] if status == 'open' else [{'ref': 'T-%d' % number, 'state': 'reversed' if status == 'void' else 'captured',
                                                        'value': str(total)}]}
    return {'shop': SHOP,
            'products': [{'pid': pid, 'sku': sku, 'label': label, 'group': '매장 상품', 'shelf': 'on_shelf', 'visible': True, 'each': price,
                          'ean': None, 'changed': at(-600)} for pid, sku, label, price in _PRODUCTS],
            'sales': [sale(1001, 'paid', [(0, 2), (1, 1)], 0, 0, 5), sale(1002, 'paid', [(2, 1)], 700, 10, 15),
                      sale(1003, 'void', [(1, 2)], 0, 20, 30), sale(1004, 'open', [(0, 1)], 0, 40, 40)]}


class SampleFeed:
    """The stand-in for the provider's API over a fixture. It checks the token and the shop, selects sales by the time
    they were opened, and hands out cursor pages; the page after the last rows is empty and has no further cursor."""

    def __init__(self, data, *, token):
        self.data, self.token = data, token
        self.calls = []

    @classmethod
    def from_file(cls, path, *, token):
        return cls(json.loads(Path(path).read_text(encoding='utf-8')), token=token)

    def _page(self, resource, rows, token, shop, cursor, limit):
        self.calls.append((resource, cursor, limit))
        if token != self.token:
            return {'problem': 'denied'}
        if shop != self.data['shop']:
            return {'problem': 'no_such_shop'}
        offset = int(cursor or 0)
        chunk = rows[offset:offset + limit]
        return {resource: chunk, 'next': str(offset + len(chunk)) if chunk else None}

    def sales(self, token, shop, since, until, cursor, limit):
        begin, end = datetime.fromisoformat(since), datetime.fromisoformat(until)
        rows = [row for row in self.data['sales'] if begin <= datetime.fromisoformat(row['opened']) < end]
        return self._page('sales', rows, token, shop, cursor, limit)

    def products(self, token, shop, cursor, limit):
        return self._page('products', self.data['products'], token, shop, cursor, limit)


def won(value):
    """A whole amount of won written as a decimal text."""
    if not isinstance(value, str) or not _WON.fullmatch(value):
        raise ValueError('invalid_amount')
    return value


def sale_snapshot(sale):
    """One sale of the provider as an order of the contract, without the buyer and the remarks."""
    state = SALE_STATES[sale['status']]
    changed = stamp(sale['changed'])
    lines = []
    for ordinal, row in enumerate(sale['rows'], 1):
        if type(row['vat_free']) is not bool:
            raise ValueError('invalid_row')
        lines.append({'ordinal': ordinal, 'item_code': code(row['sku']), 'item_title': text(row['label']), 'category_title': text(row['group']),
                      'quantity': str(count(row['qty'])), 'price_type': 'FIXED', 'unit_price_minor': won(row['each']), 'options_minor': '0',
                      'option_codes': [], 'line_discount_minor': '0', 'tax_free': row['vat_free'], 'dining_option': 'TOGO'})
    listed = sum(int(line['unit_price_minor']) * int(line['quantity']) for line in lines)
    total = listed - int(won(sale['markdown']))
    if total < 0:
        raise ValueError('invalid_markdown')
    return {'order_id': identifier(sale['sale_no']), 'state': state, 'source': text(sale['channel'], 64), 'created_at': stamp(sale['opened']),
            'updated_at': changed, 'completed_at': changed if state == 'COMPLETED' else None,
            'cancelled_at': changed if state == 'CANCELLED' else None, 'lines': lines, 'lines_total_minor': str(listed),
            'charge': {'list_minor': str(listed), 'discount_minor': sale['markdown'], 'tip_minor': '0', 'service_minor': '0',
                       'tax_minor': won(sale['vat']), 'supply_minor': won(sale['net']), 'tax_exempt_minor': '0', 'total_minor': str(total)},
            'payments': [{'payment_id': identifier(tender['ref']), 'status': TENDER_STATES[tender['state']], 'amount_minor': won(tender['value'])}
                         for tender in sale['tender']],
            'raw_hash': content_hash(sale)}


def product_snapshot(product):
    barcode = product['ean']
    if type(product['visible']) is not bool or not valid_barcode(barcode):
        raise ValueError('invalid_product')
    return {'item_id': identifier(product['pid']), 'code': code(product['sku']), 'title': text(product['label']),
            'category_title': text(product['group']), 'state': PRODUCT_STATES[product['shelf']], 'enabled': product['visible'],
            'price_type': 'FIXED', 'price_minor': won(product['each']), 'barcode': barcode, 'updated_at': stamp(product['changed']),
            'raw_hash': content_hash(product)}


class SamplePosAdapter:
    provider = PROVIDER

    def __init__(self, feed, token, merchant_ref, *, mode='mock_contract'):
        if mode != 'mock_contract':
            raise ValueError('sample_provider_is_a_controlled_copy_only')
        if not isinstance(merchant_ref, str) or not re.fullmatch(r'SHOP-[0-9]{1,12}', merchant_ref):
            raise ValueError('invalid_merchant_ref')
        if not isinstance(token, str) or not 1 <= len(token) <= 4096:
            raise ValueError('provider_credentials_required')
        self.feed, self.token, self.merchant_ref, self.mode = feed, token, merchant_ref, mode

    def close(self):
        pass

    def _read(self, fetch, name, page_size, max_pages):
        """Follow the cursors until an empty page. Returns the rows of every page with its receipt, and all receipts."""
        pages, batches, cursor = [], [], None
        for index in range(1, max_pages + 1):
            answer = fetch(cursor, page_size)
            if answer.get('problem') == 'denied':
                raise ProviderError('auth_error', status=401, pages=pages)
            if 'problem' in answer or not isinstance(answer.get(name), list) or len(answer[name]) > page_size:
                raise ProviderError('provider_request_rejected', status=400, pages=pages)
            rows = answer[name]
            digest = content_hash(answer)
            pages.append({'page_index': index, 'raw_hash': digest, 'raw_ref': 'sample-pos/%s.json' % digest, 'received_at': utc_now(),
                          'item_count': len(rows), 'terminal': not rows})
            if not rows:
                break
            batches.append((rows, pages[-1]))
            cursor = answer['next']
        for receipt in pages:
            receipt['total_pages'] = len(pages)
        return batches, pages

    def _collect(self, fetch, name, snapshot, key, kind, page_size, max_pages):
        page_bounds(page_size, max_pages)
        kept, quarantines = {}, []
        batches, pages = self._read(fetch, name, page_size, max_pages)
        for rows, receipt in batches:
            for row in rows:
                try:
                    normalized = snapshot(row)
                except (ValueError, TypeError, KeyError, AttributeError):
                    quarantines.append({'kind': kind, 'raw_ref': receipt['raw_ref']})
                    continue
                kept[normalized[key]] = normalized
        return kept, quarantines, pages

    def collect_orders(self, window_from, window_to, *, page_size=100, max_pages=20, sync_ref=None):
        start, end = window(window_from, window_to)
        sync_ref = reference(sync_ref)
        orders, quarantines, pages = self._collect(
            lambda cursor, limit: self.feed.sales(self.token, self.merchant_ref, start.replace('Z', '+00:00'), end.replace('Z', '+00:00'), cursor, limit),
            'sales', sale_snapshot, 'order_id', 'invalid_order_snapshot', page_size, max_pages)
        return orders_envelope(provider=PROVIDER, merchant_ref=self.merchant_ref, mode=self.mode, sync_ref=sync_ref, window_from=start,
                               window_to=end, pages=pages, orders=orders.values(), quarantines=quarantines, observations=[])

    def collect_catalog(self, *, page_size=100, max_pages=20, catalog_ref=None):
        catalog_ref = reference(catalog_ref)
        items, quarantines, pages = self._collect(
            lambda cursor, limit: self.feed.products(self.token, self.merchant_ref, cursor, limit),
            'products', product_snapshot, 'item_id', 'invalid_item_snapshot', page_size, max_pages)
        return catalog_envelope(provider=PROVIDER, merchant_ref=self.merchant_ref, mode=self.mode, catalog_ref=catalog_ref, pages=pages,
                                items=items.values(), quarantines=quarantines, observations=[])
