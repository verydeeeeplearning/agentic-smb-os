"""Bounded, GET-only Toss Place collection; live credentials are never logged."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import requests

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / '.local/smb-os/i7'
BASE_URL = 'https://open-api.tossplace.com'
CONTRACT_VERSION = 'toss-place-payments@1'
OPENAPI_VERSION = '2026-11-01'
ORDER_STATES = ('REQUESTED', 'OPENED', 'COMPLETED', 'CANCELLED')
PAYMENT_STATES = ('APPROVED', 'CANCELLED')
SOURCE_TYPES = ('CASH', 'CARD', 'PREPAID_VALUE', 'ACCOUNT_TRANSFER', 'BARCODE', 'EXTERNAL')
MAX_INTEGER = 9223372036854775807


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def content_hash(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def stamp(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 64:
        raise ValueError('invalid_timestamp')
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('timestamp_offset_required')
    # fromisoformat normalizes invalid offset minutes instead of rejecting them.
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])', value):
        raise ValueError('invalid_timestamp')
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', value):
        raise ValueError('invalid_identifier')
    return value


def amount(value):
    if type(value) is not int or not 0 <= value <= MAX_INTEGER:
        raise ValueError('invalid_amount')
    return str(value)


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate_json_key')
        result[key] = value
    return result


def reject_constant(_value):
    raise ValueError('non_json_number')


class TossPlaceError(RuntimeError):
    def __init__(self, code, *, status=None, retry_after_seconds=None, raw_ref=None, pages=None):
        self.code, self.status = code, status
        self.retry_after_seconds, self.raw_ref = retry_after_seconds, raw_ref
        self.pages = pages or []
        super().__init__(code)

    def payload(self):
        return {'code': self.code, 'http_status': self.status, 'retry_after_seconds': self.retry_after_seconds,
                'raw_ref': self.raw_ref, 'completed_pages': self.pages}


class TossPlaceClient:
    def __init__(self, access_key, secret_key, merchant_ref, *, mode='live_readonly', base_url=BASE_URL,
                 raw_directory=None, allowed_mock_ports=(8877,)):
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
        self.mode, self.base_url, self.merchant_ref = mode, base_url, merchant_ref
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
            reference = path.relative_to(ROOT).as_posix()
        except ValueError:
            reference = path.name
        return reference, digest

    def _get(self, path, params=None):
        try:
            response = self.session.get(self.base_url + path, params=params, timeout=(3, 10),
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
        return packet['success'], {'raw_ref': raw_ref, 'raw_hash': digest,
                                  'received_at': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')}

    def _binding(self, value, receipt, pages=None):
        if type(value) is not int or str(value) != self.merchant_ref:
            raise TossPlaceError('merchant_binding_mismatch', raw_ref=receipt['raw_ref'], pages=pages)

    def collect(self, window_from, window_to, *, page_size=100, max_pages=20, sync_ref=None):
        start, end = stamp(window_from), stamp(window_to)
        if datetime.fromisoformat(start.replace('Z', '+00:00')) >= datetime.fromisoformat(end.replace('Z', '+00:00')):
            raise ValueError('invalid_window')
        if type(page_size) is not int or not 1 <= page_size <= 500 or type(max_pages) is not int or not 1 <= max_pages <= 100:
            raise ValueError('invalid_page_bound')
        sync_ref = sync_ref or str(uuid4())
        if str(UUID(sync_ref)) != sync_ref:
            raise ValueError('invalid_sync_ref')
        prefix = '/api-public/openapi/v1/merchants/' + self.merchant_ref
        merchant, self.merchant_receipt = self._get(prefix)
        if not isinstance(merchant, dict):
            raise TossPlaceError('invalid_merchant_response')
        self._binding(merchant.get('id'), self.merchant_receipt)
        pages, quarantines, observations, payments, page_hashes = [], [], [], {}, set()
        terminal = False
        for page in range(1, max_pages + 1):
            try:
                rows, receipt = self._get(prefix + '/order/orders', {'from': start, 'to': end,
                    'page': page, 'size': page_size, 'sortOrder': 'ASC', 'orderStates': list(ORDER_STATES)})
            except TossPlaceError as error:
                error.pages = pages
                raise
            if not isinstance(rows, list) or len(rows) > page_size:
                raise TossPlaceError('invalid_order_page', raw_ref=receipt['raw_ref'], pages=pages)
            terminal = not rows
            receipt.update(page_index=page, item_count=len(rows), terminal=terminal)
            pages.append(receipt)
            if terminal:
                break
            if receipt['raw_hash'] in page_hashes:
                raise TossPlaceError('repeated_order_page', raw_ref=receipt['raw_ref'], pages=pages)
            page_hashes.add(receipt['raw_hash'])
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
                            payment_id = identifier(payment.get('id'))
                            if payment.get('state') not in PAYMENT_STATES or payment.get('sourceType') not in SOURCE_TYPES:
                                raise ValueError('unsupported_payment_state_or_type')
                            normalized = {'payment_id': payment_id, 'order_id': order_id, 'status': payment['state'],
                                'amount_minor': amount(payment.get('amount')), 'updated_at': stamp(payment.get('updatedAt')),
                                'created_at': stamp(payment.get('createdAt')),
                                'approved_at': stamp(payment['approvedAt']) if payment.get('approvedAt') is not None else None,
                                'cancelled_at': stamp(payment['cancelledAt']) if payment.get('cancelledAt') is not None else None,
                                'raw_hash': content_hash(payment)}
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
        for receipt in pages:
            receipt['total_pages'] = len(pages)
        return {'sync_ref': sync_ref, 'merchant_ref': self.merchant_ref, 'mode': self.mode, 'contract_version': CONTRACT_VERSION,
                'window': {'from': start, 'to': end}, 'pages': pages, 'payments': sorted(payments.values(), key=lambda p: p['payment_id']),
                'completed_at': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
                'complete_window': terminal and not quarantines, 'quarantines': quarantines, 'observations': observations}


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
