"""Controlled local HTTP contract server. It is never a real merchant or provider."""

import argparse
import copy
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import time
from urllib.parse import parse_qs, urlsplit

from toss_place import DIRECTORY, MOCK_ACCESS_KEY as ACCESS_KEY, MOCK_MERCHANT_REF as MERCHANT_REF, MOCK_SECRET_KEY as SECRET_KEY
from toss_place import OPENAPI_VERSION, ORDER_STATES

WINDOW_FROM = '2026-11-06T00:00:00Z'
WINDOW_TO = '2026-11-07T00:00:00Z'
SCENARIOS = ('normal', 'cancelled', 'auth_failure', 'rate_limited', 'unavailable', 'partial_page_failure',
             'conflicting_snapshot', 'unknown_enum', 'invalid_amount', 'merchant_mismatch', 'repeat_page', 'malformed', 'redirect',
             'retail', 'slow')
CURSOR_STYLES = ('until_empty', 'last_page')   # the list ends with an empty page, or with the page that has no next cursor
CURSOR_PREFIX = 'MOCK-CURSOR-'
# A small retail catalog: three items with a product code and one without, which a store must fix before it can be mapped.
CATALOG = (('MOCK-ITEM-001', 'SKU-WATER-500', '생수 500ml', 1000, '8800000000017'),
           ('MOCK-ITEM-002', 'SKU-RAMEN-01', '컵라면', 1500, '8800000000024'),
           ('MOCK-ITEM-003', 'SKU-UMBRELLA', '우산', 7000, None),
           ('MOCK-ITEM-004', None, '코드 없는 상품', 2000, None))


def payment(index, amount, state='APPROVED', updated='2026-11-06T10:00:00Z'):
    return {'id': 'MOCK-PAYMENT-' + index, 'merchantId': int(MERCHANT_REF), 'orderId': 'MOCK-ORDER-' + index,
            'state': state, 'sourceType': 'CARD', 'paymentMethod': 'CARD_NFC', 'amount': amount,
            'taxAmount': 0, 'supplyAmount': amount, 'taxExemptAmount': 0, 'tipAmount': 0,
            'approvedNo': 'MOCK-APPROVAL', 'approvedAt': '2026-11-06T09:00:00Z',
            'cancelledAt': updated if state == 'CANCELLED' else None,
            'createdAt': '2026-11-06T09:00:00Z', 'updatedAt': updated}


def order(row):
    return {'id': row['orderId'], 'merchantId': int(MERCHANT_REF), 'source': 'POS',
            'orderState': 'CANCELLED' if row['state'] == 'CANCELLED' else 'COMPLETED',
            'orderKey': row['orderId'], 'createdAt': row['createdAt'], 'updatedAt': row['updatedAt'],
            'lineItems': [], 'payments': [row], 'discounts': [], 'accruals': [], 'redemptions': [],
            'chargePrice': {'listPrice': row['amount'], 'discountAmount': 0, 'tipAmount': 0,
                'serviceChargeAmount': 0, 'taxAmount': 0, 'supplyAmount': row['amount'],
                'taxExemptAmount': 0, 'totalAmount': row['amount']}}


def catalog_for(_scenario):
    return [{'id': item_id, 'merchantId': int(MERCHANT_REF), 'title': title, 'code': code, 'state': 'ON_SALE', 'enabled': True,
             'order': index, 'description': '', 'imageUrl': None, 'labels': [], 'diningOptions': ['TOGO'], 'options': [],
             'category': {'id': 'MOCK-CATEGORY-001', 'merchantId': int(MERCHANT_REF), 'title': '매장 상품', 'code': None,
                          'enabled': True, 'order': 1, 'createdAt': '2026-11-01T00:00:00Z', 'updatedAt': '2026-11-01T00:00:00Z'},
             'price': {'title': '기본', 'priceType': 'FIXED', 'priceUnit': 1, 'priceValue': price, 'barcode': barcode},
             'createdAt': '2026-11-01T00:00:00Z', 'updatedAt': '2026-11-05T00:00:00Z'}
            for index, (item_id, code, title, price, barcode) in enumerate(CATALOG, 1)]


def retail_order(index, lines, *, discount=0, state='COMPLETED', at='2026-11-06T10:00:00Z'):
    """A retail order made of (catalog position, quantity) lines, paid in full by one card payment."""
    items = [(CATALOG[position], quantity) for position, quantity in lines]
    listed = sum(price * quantity for (_id, _code, _title, price, _barcode), quantity in items)
    total = listed - discount
    cancelled = state == 'CANCELLED'
    return {'id': 'MOCK-RETAIL-' + index, 'merchantId': int(MERCHANT_REF), 'source': 'POS', 'orderState': state,
            'orderKey': 'MOCK-RETAIL-' + index, 'orderNumber': index, 'createdAt': '2026-11-06T09:00:00Z', 'updatedAt': at,
            'completedAt': None if cancelled else at, 'cancelledAt': at if cancelled else None,
            'lineItems': [{'diningOption': 'TOGO', 'quantity': quantity, 'memo': None, 'optionChoices': [], 'appliedDiscounts': [],
                           'item': {'title': title, 'code': code, 'category': {'title': '매장 상품', 'code': None}},
                           'itemPrice': {'title': '기본', 'priceType': 'FIXED', 'priceUnit': 1, 'priceValue': price,
                                         'isTaxFree': False, 'taxPercentage': 10, 'taxInclusive': True}}
                          for (_id, code, title, price, _barcode), quantity in items],
            'payments': [{'id': 'MOCK-RETAIL-PAY-' + index, 'merchantId': int(MERCHANT_REF), 'orderId': 'MOCK-RETAIL-' + index,
                          'state': 'CANCELLED' if cancelled else 'APPROVED', 'sourceType': 'CARD', 'paymentMethod': 'CARD_NFC',
                          'amount': total, 'taxAmount': total - total * 10 // 11, 'supplyAmount': total * 10 // 11,
                          'taxExemptAmount': 0, 'tipAmount': 0, 'approvedNo': 'MOCK-APPROVAL',
                          'approvedAt': '2026-11-06T09:00:00Z', 'cancelledAt': at if cancelled else None,
                          'createdAt': '2026-11-06T09:00:00Z', 'updatedAt': at}],
            'discounts': [{'title': '매장 할인', 'type': 'FIXED_AMOUNT', 'code': None, 'amount': discount, 'percentage': 0.0,
                           'fixedAmount': discount}] if discount else [],
            'accruals': [], 'redemptions': [],
            'chargePrice': {'listPrice': listed, 'discountAmount': discount, 'tipAmount': 0, 'serviceChargeAmount': 0,
                            'taxAmount': total - total * 10 // 11, 'supplyAmount': total * 10 // 11, 'taxExemptAmount': 0,
                            'totalAmount': total}}


def rows_for(scenario):
    if scenario == 'retail':
        return [retail_order('001', [(0, 2), (1, 1)]), retail_order('002', [(2, 1)], discount=700, at='2026-11-06T10:30:00Z'),
                retail_order('003', [(1, 2)], state='CANCELLED', at='2026-11-06T11:00:00Z'),
                retail_order('004', [(3, 1)], at='2026-11-06T11:30:00Z')]
    first = payment('001', 10000)
    second = payment('002', 2500, 'CANCELLED', '2026-11-06T11:00:00Z')
    if scenario == 'cancelled':
        newer = payment('001', 10000, 'CANCELLED', '2026-11-06T12:00:00Z')
        return [order(newer), order(first), order(second), order(copy.deepcopy(newer))]
    if scenario == 'conflicting_snapshot':
        changed = dict(first, amount=11000)
        return [order(first), order(changed)]
    if scenario == 'unknown_enum':
        first['state'] = 'UNDEFINED'
    elif scenario == 'invalid_amount':
        first['amount'] = True
    elif scenario == 'merchant_mismatch':
        first['merchantId'] += 1
    return [order(first), order(second), order(copy.deepcopy(first))]


class MockTossServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, *, state_path=None, log_path=None, scenario='normal', slow_seconds=2.0, cursor_style='until_empty'):
        if address[0] != '127.0.0.1' or scenario not in SCENARIOS or cursor_style not in CURSOR_STYLES:
            raise ValueError('controlled_loopback_only')
        self.slow_seconds = slow_seconds  # how long the 'slow' scenario waits before it answers
        self.cursor_style = cursor_style  # how the cursor list ends: with an empty page, or with the page that has no next cursor
        self.state_path = Path(state_path) if state_path else None
        self.log_path = Path(log_path) if log_path else None
        self.scenario = scenario
        self.audit = []
        self.audit_lock = threading.Lock()
        super().__init__(address, MockHandler)

    def current_scenario(self):
        if self.state_path:
            value = json.loads(self.state_path.read_text(encoding='utf-8'))['scenario']
        else:
            value = self.scenario
        if value not in SCENARIOS:
            raise ValueError('unknown_mock_scenario')
        return value

    def record(self, method, path, status, scenario):
        record = {'method': method, 'path': path, 'status': status, 'scenario': scenario,
                  'at': datetime.now(timezone.utc).isoformat()}
        with self.audit_lock:
            self.audit.append(record)
            if self.log_path:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with self.log_path.open('a', encoding='utf-8') as stream:
                    stream.write(json.dumps(record) + '\n')


class MockHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def respond(self, status, payload, scenario, headers=None):
        body = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        try:
            self.end_headers()
            self.wfile.write(body)
        except ConnectionError:
            pass  # the client stopped waiting for a slow answer
        self.server.record(self.command, self.path, status, scenario)

    def do_GET(self):
        try:
            scenario = self.server.current_scenario()
        except (ValueError, KeyError, OSError):
            return self.respond(503, {'resultType': 'FAIL'}, 'invalid_local_control')
        if (scenario == 'auth_failure' or self.headers.get('x-access-key') != ACCESS_KEY
                or self.headers.get('x-secret-key') != SECRET_KEY):
            return self.respond(401, {'resultType': 'FAIL', 'error': {'errorCode': '4010'}}, scenario)
        if scenario == 'slow':
            time.sleep(self.server.slow_seconds)  # the answer itself is a normal one; only its time differs
        if scenario == 'rate_limited':
            return self.respond(429, {'resultType': 'FAIL'}, scenario, {'Retry-After': '1'})
        if scenario == 'unavailable':
            return self.respond(503, {'resultType': 'FAIL'}, scenario)
        if scenario == 'redirect':
            return self.respond(302, {'resultType': 'FAIL'}, scenario, {'Location': 'http://127.0.0.1:1/do-not-follow'})
        parsed = urlsplit(self.path)
        prefix = '/api-public/openapi/v1/merchants/' + MERCHANT_REF
        if parsed.path == '/api-public/openapi/v1/version':
            return self.respond(200, {'resultType': 'SUCCESS', 'success': {'version': OPENAPI_VERSION}}, scenario)
        if parsed.path == prefix:
            return self.respond(200, {'resultType': 'SUCCESS', 'success': {'id': int(MERCHANT_REF),
                'name': 'MOCK CONTRACT STORE', 'displayName': 'MOCK CONTRACT STORE', 'businessNumber': '0000000000'}}, scenario)
        if parsed.path == prefix + '/catalog/items':
            try:
                query = parse_qs(parsed.query)
                page, size = int(query['page'][0]), int(query['size'][0])
                if not 1 <= page <= 100 or not 1 <= size <= 500:
                    raise ValueError('invalid_query')
            except (ValueError, KeyError):
                return self.respond(400, {'resultType': 'FAIL'}, scenario)
            return self.respond(200, {'resultType': 'SUCCESS', 'success': catalog_for(scenario)[(page - 1) * size:page * size]}, scenario)
        if parsed.path != prefix + '/order/orders/by-cursor':
            return self.respond(404, {'resultType': 'FAIL'}, scenario)
        try:
            query = parse_qs(parsed.query)
            size = int(query['size'][0])
            if not 1 <= size <= 500:
                raise ValueError('invalid_query')
            # The cursor is opaque to the client. Here it holds the offset of the next page.
            cursor = query.get('cursor', [CURSOR_PREFIX + '0'])[0]
            number = cursor[len(CURSOR_PREFIX):]
            if not (cursor.startswith(CURSOR_PREFIX) and (number.isdigit() or number == 'REPEAT')):
                raise ValueError('invalid_cursor')
            offset = int(number) if number.isdigit() else 0
            page = offset // size + 1
            if (not 1 <= page <= 100 or query.get('sortOrder') != ['ASC']
                    or set(query.get('orderStates', [])) != set(ORDER_STATES)
                    or not query.get('from') or not query.get('to')):
                raise ValueError('invalid_query')
        except (ValueError, KeyError):
            return self.respond(400, {'resultType': 'FAIL'}, scenario)
        if scenario == 'partial_page_failure' and page == 2:
            return self.respond(503, {'resultType': 'FAIL'}, scenario)
        if scenario == 'malformed':
            return self.respond(200, {'resultType': 'SUCCESS', 'success': {'not': 'an order list'}}, scenario)
        data = rows_for(scenario)
        items = data[offset:offset + size]
        more = bool(items) if self.server.cursor_style == 'until_empty' else offset + size < len(data)
        token = 'REPEAT' if scenario == 'repeat_page' else str(offset + size)
        following = CURSOR_PREFIX + token if more else None
        return self.respond(200, {'resultType': 'SUCCESS', 'error': None, 'success': {'items': items, 'cursor': following}}, scenario)

    def do_POST(self):
        self.respond(405, {'resultType': 'FAIL'}, 'write_forbidden')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--log', type=Path, required=True)
    parser.add_argument('--port', type=int, default=8877)
    args = parser.parse_args()
    for path in (args.state, args.log):
        if not path.resolve().is_relative_to(DIRECTORY.resolve()):
            raise SystemExit('Mock control and audit must stay under the ignored I7 directory')
    server = MockTossServer(('127.0.0.1', args.port), state_path=args.state, log_path=args.log)
    print(json.dumps({'mode': 'mock_contract', 'url': 'http://127.0.0.1:' + str(server.server_port),
                      'merchant_ref': MERCHANT_REF}), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
