"""Bounded, GET-only Toss Place collection; live credentials are never logged.

Orders and catalog items leave this adapter in the common contract (``pos_contract``), in an envelope that names the
provider. The payment collection keeps its own, older contract ``toss-place-payments@1``.
"""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

import requests

from .pos_contract import (
    CATALOG_CONTRACT, MAX_INTEGER, ORDERS_CONTRACT, ProviderError, amount, canonical as canonical,
    catalog_envelope, code, content_hash, count, identifier, optional_stamp, orders_envelope, page_bounds,
    reference, stamp, text, utc_now, valid_barcode, window,
)

# Published credentials of the loopback-only development fixture.
MOCK_MERCHANT_REF = '420000000001'
MOCK_ACCESS_KEY = 'MOCK-ACCESS-I7'
MOCK_SECRET_KEY = 'MOCK-SECRET-I7'

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / '.local/smb-os/i7'
BASE_URL = 'https://open-api.tossplace.com'
PROVIDER = 'toss_place'
CONTRACT_VERSION = 'toss-place-payments@1'
OPENAPI_VERSION = '2026-11-11'   # the order list is read by cursor, as that version describes it
ORDER_STATES = ('REQUESTED', 'OPENED', 'COMPLETED', 'CANCELLED')
PAYMENT_STATES = ('APPROVED', 'CANCELLED')
SOURCE_TYPES = ('CASH', 'CARD', 'PREPAID_VALUE', 'ACCOUNT_TRANSFER', 'BARCODE', 'EXTERNAL')
ORDERS_CONTRACT_VERSION, CATALOG_CONTRACT_VERSION = ORDERS_CONTRACT, CATALOG_CONTRACT
PRICE_TYPES = ('FIXED', 'VARIABLE', 'UNIT')
DINING_OPTIONS = ('HERE', 'TOGO', 'DELIVERY', 'PICKUP')
ITEM_STATES = ('ON_SALE', 'SOLD_OUT')


def discount_amount(value):
    """The size of a discount. The provider's own order example writes the order's discount as -300 and one applied discount
    as 1000, so both signs mean a reduction and only the size is kept. A value that is no whole number is still refused."""
    return amount(abs(value) if type(value) is int else value)


# The contract name, the provider's field and how its value is read. Only a discount may be written with a minus sign.
CHARGE_FIELDS = (('list_minor', 'listPrice', amount), ('discount_minor', 'discountAmount', discount_amount),
                 ('tip_minor', 'tipAmount', amount), ('service_minor', 'serviceChargeAmount', amount),
                 ('tax_minor', 'taxAmount', amount), ('supply_minor', 'supplyAmount', amount),
                 ('tax_exempt_minor', 'taxExemptAmount', amount), ('total_minor', 'totalAmount', amount))


def payment_snapshot(payment, order_id):
    payment_id = identifier(payment.get('id'))
    if payment.get('state') not in PAYMENT_STATES or payment.get('sourceType') not in SOURCE_TYPES:
        raise ValueError('unsupported_payment_state_or_type')
    return {'payment_id': payment_id, 'order_id': order_id, 'status': payment['state'],
            'amount_minor': amount(payment.get('amount')), 'updated_at': stamp(payment.get('updatedAt')),
            'created_at': stamp(payment.get('createdAt')), 'approved_at': optional_stamp(payment.get('approvedAt')),
            'cancelled_at': optional_stamp(payment.get('cancelledAt')), 'raw_hash': content_hash(payment)}


def line_snapshot(ordinal, line):
    item, price = line['item'], line['itemPrice']
    choices, discounts = line['optionChoices'], line['appliedDiscounts']
    if (price.get('priceType') not in PRICE_TYPES or line.get('diningOption') not in DINING_OPTIONS
            or type(price.get('isTaxFree')) is not bool or not isinstance(choices, list) or not isinstance(discounts, list)
            or len(choices) > 100 or len(discounts) > 100):
        raise ValueError('unsupported_line')
    # An option choice is priced per unit of the item. The order total is checked against the list price downstream,
    # so an order where the provider means something else is held back instead of being projected with a wrong amount.
    options = sum(int(amount(choice.get('priceValue'))) * count(choice.get('quantity'), 0) for choice in choices)
    return {'ordinal': ordinal, 'item_code': code(item.get('code')), 'item_title': text(item.get('title')),
            'category_title': text(item['category'].get('title')), 'quantity': str(count(line.get('quantity'))),
            'price_type': price['priceType'], 'unit_price_minor': amount(price.get('priceValue')),
            'options_minor': str(options), 'option_codes': [code(choice.get('code')) for choice in choices],
            'line_discount_minor': str(sum(int(discount_amount(discount.get('amount'))) for discount in discounts)),
            'tax_free': price['isTaxFree'], 'dining_option': line['diningOption']}


def order_snapshot(order):
    """One provider order without the orderer, memos or card details. Raises on anything the contract does not name."""
    order_id = identifier(order.get('id'))
    lines, payments, charge = order.get('lineItems'), order.get('payments'), order['chargePrice']
    if (order.get('orderState') not in ORDER_STATES or not isinstance(lines, list) or len(lines) > 500
            or not isinstance(payments, list) or len(payments) > 100):
        raise ValueError('unsupported_order')
    if any(payment.get('orderId') != order_id for payment in payments):
        raise ValueError('payment_order_binding_mismatch')
    normalized = [line_snapshot(ordinal, line) for ordinal, line in enumerate(lines, 1)]
    total = sum((int(line['unit_price_minor']) + int(line['options_minor'])) * int(line['quantity']) for line in normalized)
    return {'order_id': order_id, 'state': order['orderState'], 'source': text(order.get('source'), 64),
            'created_at': stamp(order.get('createdAt')), 'updated_at': stamp(order.get('updatedAt')),
            'completed_at': optional_stamp(order.get('completedAt')), 'cancelled_at': optional_stamp(order.get('cancelledAt')),
            'lines': normalized, 'lines_total_minor': str(total),
            'charge': {name: read(charge.get(field)) for name, field, read in CHARGE_FIELDS},
            'payments': [{key: snapshot[key] for key in ('payment_id', 'status', 'amount_minor')}
                         for snapshot in (payment_snapshot(payment, order_id) for payment in payments)],
            'raw_hash': content_hash(order)}


def item_snapshot(item):
    price = item['price']
    barcode = price.get('barcode')
    if (item.get('state') not in ITEM_STATES or type(item.get('enabled')) is not bool or price.get('priceType') not in PRICE_TYPES
            or not valid_barcode(barcode)):
        raise ValueError('unsupported_item')
    return {'item_id': identifier(item.get('id')), 'code': code(item.get('code')), 'title': text(item.get('title')),
            'category_title': text(item['category'].get('title')), 'state': item['state'], 'enabled': item['enabled'],
            'price_type': price['priceType'], 'price_minor': amount(price.get('priceValue')), 'barcode': barcode,
            'updated_at': stamp(item.get('updatedAt')), 'raw_hash': content_hash(item)}


CURSOR = re.compile(r'[\x21-\x7e]{1,1024}')   # the provider's own text; it is passed back as it came, so only its shape is checked


def valid_cursor(value):
    return isinstance(value, str) and CURSOR.fullmatch(value) is not None


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate_json_key')
        result[key] = value
    return result


def reject_constant(_value):
    raise ValueError('non_json_number')


class TossPlaceError(ProviderError):
    """Toss Place could not be read."""


class TossPlaceClient:
    provider = PROVIDER

    def __init__(self, access_key, secret_key, merchant_ref, *, mode='live_readonly', base_url=BASE_URL,
                 raw_directory=None, allowed_mock_ports=(8877,), timeout=(3, 10)):
        if mode not in ('live_readonly', 'mock_contract'):
            raise ValueError('invalid_provider_mode')
        parsed = urlsplit(base_url)
        if mode == 'live_readonly':
            if base_url != BASE_URL:
                raise ValueError('official_host_required')
        elif (parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or parsed.port not in allowed_mock_ports
              or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment):
            raise ValueError('explicit_mock_loopback_required')
        if (not isinstance(merchant_ref, str) or not re.fullmatch(r'[1-9][0-9]{0,18}', merchant_ref)
                or int(merchant_ref) > MAX_INTEGER):
            raise ValueError('invalid_merchant_ref')
        if any(not isinstance(key, str) or not 1 <= len(key) <= 4096 for key in (access_key, secret_key)):
            raise ValueError('provider_credentials_required')
        if (not isinstance(timeout, tuple) or len(timeout) != 2
                or any(type(value) not in (int, float) or not 0 < value <= 60 for value in timeout)):
            raise ValueError('invalid_timeout')
        self.mode, self.base_url, self.merchant_ref, self.timeout = mode, base_url, merchant_ref, timeout
        self.raw_directory = Path(raw_directory or DIRECTORY / 'provider-raw').resolve()
        self.raw_directory.mkdir(parents=True, exist_ok=True)
        self.session = requests.Session()
        self.session.trust_env = False
        self.session.headers.update({'x-access-key': access_key, 'x-secret-key': secret_key,
                                     'Content-Type': 'application/json', 'Accept': 'application/json',
                                     'User-Agent': 'AgenticSMBOS-readonly/0.9'})

    def close(self):
        self.session.close()

    def _raw(self, body):
        digest = hashlib.sha256(body).hexdigest()
        path = self.raw_directory / (digest + '.json')
        if not path.exists():
            path.write_bytes(body)
        try:
            raw_ref = path.relative_to(ROOT).as_posix()
        except ValueError:
            raw_ref = path.name
        return raw_ref, digest

    def _get(self, path, params=None):
        try:
            response = self.session.get(self.base_url + path, params=params, timeout=self.timeout,
                                        allow_redirects=False, stream=True)
            with response:
                chunks, size = [], 0
                for chunk in response.iter_content(65536):
                    size += len(chunk)
                    if size > 2_000_000:
                        raise TossPlaceError('response_too_large', status=response.status_code)
                    chunks.append(chunk)
                body = b''.join(chunks)
                raw_ref, digest = self._raw(body)
                status, headers = response.status_code, response.headers
        except requests.RequestException:
            raise TossPlaceError('transport_unavailable') from None
        if status in (401, 403):
            raise TossPlaceError('auth_error', status=status, raw_ref=raw_ref)
        if status == 429:
            retry_after = headers.get('Retry-After', '')
            if retry_after.isdigit() and 0 <= int(retry_after) <= 3600:
                delay = int(retry_after)
            else:
                reset = headers.get('x-ratelimit-reset', '')
                seconds = (int(reset) / 1000 - time.time()) if reset.isdigit() else -1
                delay = int(seconds) + 1 if 0 <= seconds <= 3600 else None
            raise TossPlaceError('rate_limited', status=status, retry_after_seconds=delay, raw_ref=raw_ref)
        if 300 <= status < 400:
            raise TossPlaceError('redirect_disallowed', status=status, raw_ref=raw_ref)
        if status != 200:
            raise TossPlaceError('provider_unavailable' if status >= 500 else 'provider_request_rejected', status=status, raw_ref=raw_ref)
        if headers.get('Content-Type', '').split(';')[0].strip().lower() != 'application/json':
            raise TossPlaceError('invalid_content_type', status=status, raw_ref=raw_ref)
        try:
            packet = json.loads(body, object_pairs_hook=unique_pairs, parse_constant=reject_constant)
        except (ValueError, UnicodeError, RecursionError):
            raise TossPlaceError('invalid_json', status=status, raw_ref=raw_ref) from None
        if not isinstance(packet, dict) or packet.get('resultType') != 'SUCCESS' or 'success' not in packet:
            raise TossPlaceError('provider_result_rejected', status=status, raw_ref=raw_ref)
        return packet['success'], {'raw_ref': raw_ref, 'raw_hash': digest, 'received_at': utc_now()}

    def _binding(self, value, receipt, pages=None):
        if type(value) is not int or str(value) != self.merchant_ref:
            raise TossPlaceError('merchant_binding_mismatch', raw_ref=receipt['raw_ref'], pages=pages)

    def _prefix(self):
        return '/api-public/openapi/v1/merchants/' + self.merchant_ref

    def merchant(self):
        """The connection check: the keys must read the store that was named. Returns the receipt of the answer; nothing else of the store is kept."""
        body, receipt = self._get(self._prefix())
        if not isinstance(body, dict):
            raise TossPlaceError('invalid_merchant_response')
        self._binding(body.get('id'), receipt)
        return receipt

    def api_version(self):
        """The version the provider reports for its Open API (a plain text, or None) and the names of the fields it answers with."""
        value, _receipt = self._get('/api-public/openapi/v1/version')
        fields = []
        if isinstance(value, dict):
            fields = sorted(key for key in value if isinstance(key, str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,39}', key))
            value = value.get('version')
        plain = isinstance(value, str) and re.fullmatch(r'[0-9A-Za-z._-]{1,64}', value)
        return {'version': value if plain else None, 'fields': fields}

    def _get_page(self, path, query, pages):
        """`_get` for one page of a list. A failure carries the receipts of the pages read so far."""
        try:
            return self._get(path, query)
        except TossPlaceError as error:
            error.pages = pages
            raise

    @staticmethod
    def _close_pages(pages):
        for receipt in pages:
            receipt['total_pages'] = len(pages)

    def _pages(self, path, params, page_size, max_pages, name, pages):
        """Yield (rows, receipt) of 1-based pages until an empty page, appending every receipt to `pages`."""
        page_hashes = set()
        for page in range(1, max_pages + 1):
            rows, receipt = self._get_page(path, dict(params, page=page, size=page_size), pages)
            if not isinstance(rows, list) or len(rows) > page_size:
                raise TossPlaceError('invalid_' + name, raw_ref=receipt['raw_ref'], pages=pages)
            receipt.update(page_index=page, item_count=len(rows), terminal=not rows)
            pages.append(receipt)
            if not rows:
                break
            if receipt['raw_hash'] in page_hashes:
                raise TossPlaceError('repeated_' + name, raw_ref=receipt['raw_ref'], pages=pages)
            page_hashes.add(receipt['raw_hash'])
            yield rows, receipt
        self._close_pages(pages)

    def _cursor_pages(self, path, params, page_size, max_pages, name, pages):
        """Yield (rows, receipt) of the cursor pages until a page has no next cursor, appending every receipt to `pages`.

        The cursor is passed back as it came, with every other parameter unchanged. A page without rows that names a next cursor does
        not end the list; the page limit does. A cursor that comes twice cannot advance. A page that comes twice names the same cursor
        twice, so it needs no check of its own."""
        base, cursors, cursor = dict(params, size=page_size), set(), None
        for page in range(1, max_pages + 1):
            answer, receipt = self._get_page(path, base if cursor is None else dict(base, cursor=cursor), pages)
            answer = answer if isinstance(answer, dict) else {}
            rows, cursor = answer.get('items'), answer.get('cursor')
            if not isinstance(rows, list) or len(rows) > page_size or (cursor is not None and not valid_cursor(cursor)):
                raise TossPlaceError('invalid_' + name, raw_ref=receipt['raw_ref'], pages=pages)
            receipt.update(page_index=page, item_count=len(rows), terminal=cursor is None)
            pages.append(receipt)
            if cursor in cursors:
                raise TossPlaceError('repeated_' + name, raw_ref=receipt['raw_ref'], pages=pages)
            cursors.add(cursor)
            yield rows, receipt
            if cursor is None:
                break
        self._close_pages(pages)

    def _order_pages(self, params, page_size, max_pages, pages):
        return self._cursor_pages(self._prefix() + '/order/orders/by-cursor', params, page_size, max_pages, 'order_page', pages)

    def _order_query(self, window_from, window_to, page_size, max_pages):
        start, end = window(window_from, window_to)
        page_bounds(page_size, max_pages)
        return start, end, {'from': start, 'to': end, 'sortOrder': 'ASC', 'orderStates': list(ORDER_STATES)}

    def _envelope(self, sync_ref, contract, start, end, pages, name, rows, quarantines, observations):
        return {'sync_ref': sync_ref, 'merchant_ref': self.merchant_ref, 'mode': self.mode, 'contract_version': contract,
                'window': {'from': start, 'to': end}, 'pages': pages, name: rows, 'completed_at': utc_now(),
                'complete_window': bool(pages) and pages[-1]['terminal'] and not quarantines,
                'quarantines': quarantines, 'observations': observations}

    def collect(self, window_from, window_to, *, page_size=100, max_pages=20, sync_ref=None):
        start, end, params = self._order_query(window_from, window_to, page_size, max_pages)
        sync_ref = reference(sync_ref)
        self.merchant()
        pages, quarantines, observations, payments = [], [], [], {}
        for rows, receipt in self._order_pages(params, page_size, max_pages, pages):
            for order in rows:
                try:
                    if not isinstance(order, dict):
                        raise ValueError('invalid_order')
                    self._binding(order.get('merchantId'), receipt, pages)
                    order_id = identifier(order.get('id'))
                    if order.get('orderState') not in ORDER_STATES or not isinstance(order.get('payments'), list):
                        raise ValueError('unsupported_order_state_or_payments')
                    for payment in order['payments']:
                        try:
                            if not isinstance(payment, dict):
                                raise ValueError('invalid_payment')
                            self._binding(payment.get('merchantId'), receipt, pages)
                            if payment.get('orderId') != order_id:
                                raise TossPlaceError('payment_order_binding_mismatch', raw_ref=receipt['raw_ref'], pages=pages)
                            normalized = payment_snapshot(payment, order_id)
                            payment_id = normalized['payment_id']
                            prior = payments.get(payment_id)
                            if prior and prior['order_id'] != order_id:
                                raise TossPlaceError('payment_order_binding_mismatch', raw_ref=receipt['raw_ref'], pages=pages)
                            if prior and normalized['updated_at'] < prior['updated_at']:
                                observations.append({'kind': 'older_snapshot_ignored', 'payment_id': payment_id})
                            elif prior and normalized['updated_at'] == prior['updated_at'] and normalized['raw_hash'] != prior['raw_hash']:
                                quarantines.append({'kind': 'same_version_conflict', 'payment_id': payment_id, 'raw_ref': receipt['raw_ref']})
                            else:
                                if prior and normalized == prior:
                                    observations.append({'kind': 'duplicate_snapshot_ignored', 'payment_id': payment_id})
                                payments[payment_id] = normalized
                            if len(payments) > 10000 or len(quarantines) > 1000:
                                raise TossPlaceError('collection_limit_exceeded', pages=pages)
                        except (ValueError, TypeError, KeyError):
                            quarantines.append({'kind': 'invalid_payment_snapshot', 'raw_ref': receipt['raw_ref']})
                except (ValueError, TypeError, KeyError):
                    quarantines.append({'kind': 'invalid_order_snapshot', 'raw_ref': receipt['raw_ref']})
        return self._envelope(sync_ref, CONTRACT_VERSION, start, end, pages, 'payments',
                              sorted(payments.values(), key=lambda p: p['payment_id']), quarantines, observations)

    def collect_orders(self, window_from, window_to, *, page_size=100, max_pages=20, sync_ref=None):
        """Orders with their lines, charge and payment states. The window and paging rules are those of `collect`."""
        start, end, params = self._order_query(window_from, window_to, page_size, max_pages)
        sync_ref = reference(sync_ref)
        self.merchant()
        pages, quarantines, observations, orders = [], [], [], {}
        for rows, receipt in self._order_pages(params, page_size, max_pages, pages):
            for order in rows:
                try:
                    if not isinstance(order, dict):
                        raise ValueError('invalid_order')
                    self._binding(order.get('merchantId'), receipt, pages)
                    for payment in order.get('payments') or []:
                        self._binding(payment.get('merchantId'), receipt, pages)
                    normalized = order_snapshot(order)
                except (ValueError, TypeError, KeyError, AttributeError):
                    quarantines.append({'kind': 'invalid_order_snapshot', 'raw_ref': receipt['raw_ref']})
                    continue
                order_id = normalized['order_id']
                prior = orders.get(order_id)
                if not prior:
                    orders[order_id] = normalized
                elif normalized == prior:
                    observations.append({'kind': 'duplicate_snapshot_ignored', 'order_id': order_id})
                elif normalized['updated_at'] == prior['updated_at']:
                    quarantines.append({'kind': 'same_version_conflict', 'order_id': order_id, 'raw_ref': receipt['raw_ref']})
                else:
                    observations.append({'kind': 'older_snapshot_ignored', 'order_id': order_id})
                    if normalized['updated_at'] > prior['updated_at']:
                        orders[order_id] = normalized
                if len(orders) > 5000 or len(quarantines) > 1000:
                    raise TossPlaceError('collection_limit_exceeded', pages=pages)
        return orders_envelope(provider=PROVIDER, merchant_ref=self.merchant_ref, mode=self.mode, sync_ref=sync_ref, window_from=start,
                               window_to=end, pages=pages, orders=orders.values(), quarantines=quarantines, observations=observations)

    def collect_catalog(self, *, page_size=100, max_pages=20, catalog_ref=None):
        """The merchant's catalog items as the provider lists them now. It is a current list, not a window of changes."""
        page_bounds(page_size, max_pages)
        catalog_ref = reference(catalog_ref)
        self.merchant()
        pages, quarantines, items = [], [], {}
        for rows, receipt in self._pages(self._prefix() + '/catalog/items', {}, page_size, max_pages, 'catalog_page', pages):
            for item in rows:
                try:
                    if not isinstance(item, dict):
                        raise ValueError('invalid_item')
                    self._binding(item.get('merchantId'), receipt, pages)
                    normalized = item_snapshot(item)
                except (ValueError, TypeError, KeyError, AttributeError):
                    quarantines.append({'kind': 'invalid_item_snapshot', 'raw_ref': receipt['raw_ref']})
                    continue
                if normalized['item_id'] in items:
                    quarantines.append({'kind': 'duplicate_item', 'item_id': normalized['item_id'], 'raw_ref': receipt['raw_ref']})
                    continue
                items[normalized['item_id']] = normalized
                if len(items) > 10000 or len(quarantines) > 1000:
                    raise TossPlaceError('collection_limit_exceeded', pages=pages)
        codes = Counter(item['code'] for item in items.values() if item['code'] is not None)
        return catalog_envelope(provider=PROVIDER, merchant_ref=self.merchant_ref, mode=self.mode, catalog_ref=catalog_ref, pages=pages,
                                items=items.values(), quarantines=quarantines,
                                observations=[{'kind': 'duplicate_item_code', 'code': value} for value in sorted(codes) if codes[value] > 1])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--from', dest='window_from', required=True)
    parser.add_argument('--to', dest='window_to', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--page-size', type=int, default=100)
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding='utf-8-sig'))
    client = TossPlaceClient(config['access_key'], config['secret_key'], config['merchant_ref'],
                             mode=config['mode'], base_url=config['base_url'])
    try:
        result = client.collect(args.window_from, args.window_to, page_size=args.page_size)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps({'complete_window': result['complete_window'], 'payments': len(result['payments']),
                          'pages': len(result['pages']), 'mode': result['mode'], 'output': str(args.output)}))
        raise SystemExit(0 if result['complete_window'] else 2)
    except TossPlaceError as error:
        print(json.dumps(error.payload()))
        raise SystemExit(1) from None
    finally:
        client.close()


if __name__ == '__main__':
    main()
