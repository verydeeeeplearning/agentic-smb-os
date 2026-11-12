"""Rules for provider orders and catalog items that Odoo stores and later turns into sales orders. No Odoo is needed.

The contracts are common to every provider: ``pos-orders@1`` and ``pos-catalog@1``. A provider adapter (for example
``dev/smb_os/toss_place.py``) turns the provider's own data into these snapshots and puts them in an envelope that names
the provider. This module is what the server accepts. It checks every envelope and every snapshot again because the
server does not trust a worker to have followed the contract.
"""

import json
import re
from datetime import date, datetime, timedelta, timezone

ORDERS_CONTRACT = 'pos-orders@1'
CATALOG_CONTRACT = 'pos-catalog@1'
MODES = ('mock_contract', 'live_readonly')
ORDER_ENVELOPE = frozenset({'provider', 'sync_ref', 'merchant_ref', 'mode', 'contract_version', 'window', 'pages', 'orders',
                            'completed_at', 'complete_window', 'quarantines', 'observations'})
CATALOG_ENVELOPE = frozenset({'provider', 'catalog_ref', 'merchant_ref', 'mode', 'contract_version', 'pages', 'items',
                              'completed_at', 'complete', 'quarantines', 'observations'})
PAGE_KEYS = frozenset({'page_index', 'total_pages', 'raw_hash', 'raw_ref', 'received_at', 'item_count', 'terminal'})
ORDER_STATES = ('REQUESTED', 'OPENED', 'COMPLETED', 'CANCELLED')
PAYMENT_STATES = ('APPROVED', 'CANCELLED')
PRICE_TYPES = ('FIXED', 'VARIABLE', 'UNIT')
DINING_OPTIONS = ('HERE', 'TOGO', 'DELIVERY', 'PICKUP')
ITEM_STATES = ('ON_SALE', 'SOLD_OUT')
ORDER_KEYS = frozenset({'order_id', 'state', 'source', 'created_at', 'updated_at', 'completed_at', 'cancelled_at', 'lines',
                        'lines_total_minor', 'charge', 'payments', 'raw_hash'})
LINE_KEYS = frozenset({'ordinal', 'item_code', 'item_title', 'category_title', 'quantity', 'price_type', 'unit_price_minor',
                       'options_minor', 'option_codes', 'line_discount_minor', 'tax_free', 'dining_option'})
CHARGE_KEYS = frozenset({'list_minor', 'discount_minor', 'tip_minor', 'service_minor', 'tax_minor', 'supply_minor',
                         'tax_exempt_minor', 'total_minor'})
PAYMENT_KEYS = frozenset({'payment_id', 'status', 'amount_minor'})
ITEM_KEYS = frozenset({'item_id', 'code', 'title', 'category_title', 'state', 'enabled', 'price_type', 'price_minor',
                       'barcode', 'updated_at', 'raw_hash'})
# Why an order is or is not ready to become a sales order. The first reason that applies is the answer.
READINESS = ('cancelled', 'open', 'no_lines', 'unsupported_price', 'amount_review', 'payment_review', 'code_missing',
             'mapping_required', 'ready')
# When the goods of a projected order leave the stock. ``immediate``: at once, the sale was handed over at the counter.
# ``deferred``: the delivery waits, because the order is shipped later (an online order).
FULFILMENT = ('immediate', 'deferred')
IDENTIFIER = re.compile(r'[A-Za-z0-9_.:-]{1,128}')
PROVIDER = re.compile(r'[a-z][a-z0-9_]{1,31}')
TIME = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])')
RAW_REF = re.compile(r'[A-Za-z0-9_./-]{1,240}')
MAX_WINDOW = timedelta(days=31)
AMOUNT = re.compile(r'0|[1-9][0-9]{0,18}')
HASH = re.compile(r'[a-f0-9]{64}')
MAX_INTEGER = 9223372036854775807
DAY = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
COLLECT_MINUTES = (5, 1440)
_EPOCH = datetime(1970, 1, 1)
_SLOT_FORMAT = '%Y-%m-%dT%H:%MZ'
# What a daily close note holds. Everything except the summary is copied from the reconciliation.
NOTE_FIELDS = frozenset({'verdict', 'summary', 'difference_codes', 'completed_minor', 'sale_minor', 'unprojected_minor',
                         'evidence_refs'})


class RuleError(ValueError):
    """A snapshot the server refuses. ``code`` is the stable name of the reason."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _require(condition, code):
    if not condition:
        raise RuleError(code)


def _amount(value):
    _require(isinstance(value, str) and AMOUNT.fullmatch(value) and int(value) <= MAX_INTEGER, 'invalid_provider_amount')
    return int(value)


def _text(value, limit=200):
    _require(isinstance(value, str) and 1 <= len(value) <= limit and value == value.strip(), 'invalid_provider_text')


def clean_code(value):
    """A product code as a mapping key: 1 to 64 characters without surrounding blanks."""
    _require(isinstance(value, str) and 1 <= len(value) <= 64 and value == value.strip(), 'invalid_item_code')
    return value


def _optional_code(value):
    if value is not None:
        clean_code(value)


def _identifier(value):
    _require(isinstance(value, str) and IDENTIFIER.fullmatch(value), 'invalid_provider_identifier')


def moment(value):
    """A provider time as a naive UTC datetime. It must carry an offset, and one that exists."""
    # fromisoformat normalizes invalid offset minutes instead of rejecting them, so the text is checked first.
    _require(isinstance(value, str) and 10 <= len(value) <= 40 and TIME.fullmatch(value), 'invalid_provider_time')
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError) as error:  # the second: the instant is outside the calendar once it is written in UTC
        raise RuleError('invalid_provider_time') from error


def unit_minor(line):
    """What one unit of a line costs: its unit price plus its options."""
    return int(line['unit_price_minor']) + int(line['options_minor'])


def lines_total(order):
    return sum(unit_minor(line) * int(line['quantity']) for line in order['lines'])


def check_order(order):
    """Accept exactly the order snapshot of the orders contract. Times are checked by the caller, which owns the clock."""
    _require(isinstance(order, dict) and set(order) == ORDER_KEYS, 'invalid_provider_order')
    _identifier(order['order_id'])
    _text(order['source'], 64)
    _require(order['state'] in ORDER_STATES and isinstance(order['raw_hash'], str) and HASH.fullmatch(order['raw_hash']),
             'invalid_provider_order')
    lines, payments, charge = order['lines'], order['payments'], order['charge']
    _require(isinstance(lines, list) and len(lines) <= 500 and isinstance(payments, list) and len(payments) <= 100
             and isinstance(charge, dict) and set(charge) == CHARGE_KEYS, 'invalid_provider_order')
    for ordinal, line in enumerate(lines, 1):
        _require(isinstance(line, dict) and set(line) == LINE_KEYS and type(line['ordinal']) is int and line['ordinal'] == ordinal
                 and line['price_type'] in PRICE_TYPES and line['dining_option'] in DINING_OPTIONS
                 and type(line['tax_free']) is bool and isinstance(line['option_codes'], list) and len(line['option_codes']) <= 100,
                 'invalid_provider_line')
        _optional_code(line['item_code'])
        _text(line['item_title'])
        _text(line['category_title'])
        for code in line['option_codes']:
            _optional_code(code)
        _require(1 <= _amount(line['quantity']) <= 100000, 'invalid_provider_line')
        for field in ('unit_price_minor', 'options_minor', 'line_discount_minor'):
            _amount(line[field])
    for value in charge.values():
        _amount(value)
    seen = set()
    for payment in payments:
        _require(isinstance(payment, dict) and set(payment) == PAYMENT_KEYS and payment['status'] in PAYMENT_STATES,
                 'invalid_provider_payment')
        _identifier(payment['payment_id'])
        _amount(payment['amount_minor'])
        _require(payment['payment_id'] not in seen, 'invalid_provider_payment')
        seen.add(payment['payment_id'])
    _require(_amount(order['lines_total_minor']) == lines_total(order), 'provider_lines_total_mismatch')


def check_item(item):
    _require(isinstance(item, dict) and set(item) == ITEM_KEYS and item['state'] in ITEM_STATES and type(item['enabled']) is bool
             and item['price_type'] in PRICE_TYPES and isinstance(item['raw_hash'], str) and HASH.fullmatch(item['raw_hash'])
             and (item['barcode'] is None or (isinstance(item['barcode'], str) and re.fullmatch(r'[0-9A-Za-z-]{1,64}', item['barcode']))),
             'invalid_provider_item')
    _identifier(item['item_id'])
    _optional_code(item['code'])
    _text(item['title'])
    _text(item['category_title'])
    _amount(item['price_minor'])


def _envelope(envelope, keys, contract, reference, flag, binding, last_page_may_hold_items=False):
    """The checks both envelopes share. Returns whether the collection says it is complete and its pages agree."""
    _require(isinstance(envelope, dict) and set(envelope) == keys and envelope['contract_version'] == contract
             and isinstance(envelope['provider'], str) and PROVIDER.fullmatch(envelope['provider'])
             and envelope['mode'] in MODES and isinstance(envelope['merchant_ref'], str) and 1 <= len(envelope['merchant_ref']) <= 64
             and all(envelope[name] == value for name, value in (binding or {}).items()), 'provider_envelope_mismatch')
    _require(isinstance(envelope[reference], str) and IDENTIFIER.fullmatch(envelope[reference]), 'invalid_identifier')
    moment(envelope['completed_at'])
    pages = envelope['pages']
    _require(isinstance(pages, list) and 1 <= len(pages) <= 100, 'provider_window_bound')
    for ordinal, page in enumerate(pages, 1):
        _require(isinstance(page, dict) and set(page) == PAGE_KEYS and type(page['page_index']) is int and page['page_index'] == ordinal
                 and type(page['total_pages']) is int and page['total_pages'] == len(pages)
                 and isinstance(page['raw_hash'], str) and HASH.fullmatch(page['raw_hash'])
                 and isinstance(page['raw_ref'], str) and RAW_REF.fullmatch(page['raw_ref'])
                 and '..' not in page['raw_ref'].split('/') and not page['raw_ref'].startswith('/')
                 and type(page['item_count']) is int and 0 <= page['item_count'] <= 10000 and type(page['terminal']) is bool,
                 'invalid_provider_page')
        moment(page['received_at'])
    _require(type(envelope[flag]) is bool and isinstance(envelope['quarantines'], list) and isinstance(envelope['observations'], list),
             'invalid_provider_completeness')
    # A provider is read to its end when the last page says so and no earlier page claims to be the last. A list that ends with an
    # empty page has an empty last page. A list read by cursor ends with the page that has no next cursor, and that page can hold items.
    last = pages[-1]
    terminal = last['terminal'] and (last_page_may_hold_items or last['item_count'] == 0) and not any(page['terminal'] for page in pages[:-1])
    return bool(envelope[flag] and terminal and not envelope['quarantines'])


def check_orders_envelope(envelope, binding=None):
    """Accept exactly an envelope of the orders contract and return whether its collection is complete.

    ``binding`` holds the provider, the store reference and the mode of the connection the envelope is posted to; an
    envelope of another connection is refused. An incomplete collection is still a valid envelope."""
    complete = _envelope(envelope, ORDER_ENVELOPE, ORDERS_CONTRACT, 'sync_ref', 'complete_window', binding, last_page_may_hold_items=True)
    window, orders = envelope['window'], envelope['orders']
    _require(isinstance(window, dict) and set(window) == {'from', 'to'}, 'invalid_provider_window')
    start, end = moment(window['from']), moment(window['to'])
    _require(start < end and end - start <= MAX_WINDOW, 'invalid_provider_window')
    _require(isinstance(orders, list) and len(orders) <= 5000, 'provider_window_bound')
    seen = set()
    for order in orders:
        check_order(order)
        created, updated = moment(order['created_at']), moment(order['updated_at'])
        for name in ('completed_at', 'cancelled_at'):
            if order[name] is not None:
                moment(order[name])
        _require(order['order_id'] not in seen and updated >= created, 'provider_order_scope')
        seen.add(order['order_id'])
    return complete


def check_catalog_envelope(envelope, binding=None):
    """Accept exactly an envelope of the catalog contract and return whether its collection is complete."""
    complete = _envelope(envelope, CATALOG_ENVELOPE, CATALOG_CONTRACT, 'catalog_ref', 'complete', binding)
    items = envelope['items']
    _require(isinstance(items, list) and len(items) <= 10000, 'provider_window_bound')
    seen = set()
    for item in items:
        check_item(item)
        moment(item['updated_at'])
        _require(item['item_id'] not in seen, 'provider_item_scope')
        seen.add(item['item_id'])
    return complete


def readiness(order, mapped_codes):
    """Why this order can or cannot become one sales order now. ``mapped_codes`` are the codes with a current mapping."""
    if order['state'] == 'CANCELLED':
        return 'cancelled'
    if order['state'] != 'COMPLETED':
        return 'open'
    lines, charge = order['lines'], {name: int(value) for name, value in order['charge'].items()}
    if not lines:
        return 'no_lines'
    if any(line['price_type'] != 'FIXED' for line in lines):
        return 'unsupported_price'
    # Tips and service charges have no sales order line yet, so an order that has them is held back, not approximated.
    if (lines_total(order) != charge['list_minor'] or charge['tip_minor'] or charge['service_minor']
            or charge['discount_minor'] > charge['list_minor']
            or charge['list_minor'] - charge['discount_minor'] != charge['total_minor']
            or sum(int(line['line_discount_minor']) for line in lines) > charge['discount_minor']):
        return 'amount_review'
    if sum(int(p['amount_minor']) for p in order['payments'] if p['status'] == 'APPROVED') != charge['total_minor']:
        return 'payment_review'
    if any(line['item_code'] is None for line in lines):
        return 'code_missing'
    if any(line['item_code'] not in mapped_codes for line in lines):
        return 'mapping_required'
    return 'ready'


def blocking_lines(order, mapped_codes):
    """The (code, title) of every line that keeps a completed order from being mapped: no code, or a code without a mapping."""
    seen, result = set(), []
    for line in order['lines']:
        key = (line['item_code'], line['item_title'])
        if (line['item_code'] is None or line['item_code'] not in mapped_codes) and key not in seen:
            seen.add(key)
            result.append(key)
    return result


def sale_plan(order, products, fulfilment='immediate'):
    """What one sales order for this provider order must contain. ``products`` maps each mapped code to a product.

    The plan is refused unless the order is ready with exactly these mappings, so a caller cannot project an order that
    was ready a moment ago. The amounts are the provider's: lines at the unit price plus options, one discount amount,
    and a total that the created document must equal. ``fulfilment`` is the policy of the connection: it decides whether
    the delivery is finished with the projection (``deliver_now``) or left waiting.
    """
    if not isinstance(fulfilment, str) or fulfilment not in FULFILMENT:
        raise RuleError('invalid_fulfilment')
    if readiness(order, set(products)) != 'ready':
        raise RuleError('order_not_ready')
    charge = {name: int(value) for name, value in order['charge'].items()}
    lines = [{'ordinal': line['ordinal'], 'code': line['item_code'], 'product': products[line['item_code']],
              'title': line['item_title'], 'quantity': int(line['quantity']), 'unit_minor': unit_minor(line)}
             for line in order['lines']]
    plan = {'lines': lines, 'discount_minor': charge['discount_minor'], 'total_minor': charge['total_minor'],
            'tax_minor': charge['tax_minor'], 'supply_minor': charge['supply_minor'], 'deliver_now': fulfilment == 'immediate'}
    if sum(line['unit_minor'] * line['quantity'] for line in lines) - plan['discount_minor'] != plan['total_minor']:
        raise RuleError('order_not_ready')
    return plan


def review_reason(projected_hash, order):
    """Why a projected order needs a person now, or None. Nothing is reversed automatically: stock and money are real."""
    if order['state'] == 'CANCELLED':
        return 'cancelled_after_projection'
    if order['raw_hash'] != projected_hash:
        return 'changed_after_projection'
    return None


def reconcile(entries, source_complete=True):
    """Compare the provider orders of one business day with the sales orders they became, order by order.

    Each entry is ``{'order_id', 'state', 'total_minor', 'readiness', 'receipt'}`` where ``receipt`` is None or
    ``{'status', 'sale_state', 'sale_total_minor', 'delivery_done', 'fulfilment'}`` read from the real documents. Two
    things agree when a completed order has a confirmed sales order of the same amount, or when a cancelled order has no
    sales order or a cancelled one. An order that was projected for immediate fulfilment must also have a finished
    delivery; one projected for deferred fulfilment may still wait for it. Equal sums are never enough: every order is
    checked on its own.
    """
    provider = {'completed_count': 0, 'completed_minor': 0, 'cancelled_count': 0, 'cancelled_minor': 0, 'open_count': 0}
    sale_count = sale_minor = unprojected = 0
    differences = [] if source_complete else [{'order_id': None, 'code': 'source_incomplete'}]

    def differ(entry, code, **more):
        differences.append(dict({'order_id': entry['order_id'], 'code': code}, **more))

    for entry in sorted(entries, key=lambda row: row['order_id']):
        total, state, receipt = int(entry['total_minor']), entry['state'], entry['receipt']
        if state == 'COMPLETED':
            provider['completed_count'] += 1
            provider['completed_minor'] += total
        elif state == 'CANCELLED':
            provider['cancelled_count'] += 1
            provider['cancelled_minor'] += total
        else:
            provider['open_count'] += 1
        if not receipt:
            if state == 'COMPLETED':
                unprojected += total
                differ(entry, 'not_projected', readiness=entry['readiness'])
            continue
        confirmed = receipt['sale_state'] == 'sale'
        if confirmed:
            sale_count += 1
            sale_minor += int(receipt['sale_total_minor'] or 0)
        if state == 'CANCELLED':
            if confirmed:
                differ(entry, 'cancelled_after_projection')
        elif not confirmed:
            differ(entry, 'sale_order_not_confirmed')
        else:
            if receipt['sale_total_minor'] is None or int(receipt['sale_total_minor']) != total:
                differ(entry, 'amount_mismatch')
            if receipt['fulfilment'] == 'immediate' and not receipt['delivery_done']:
                differ(entry, 'delivery_not_done')
        if receipt['status'] == 'review':
            differ(entry, 'review_pending')
    return {'provider': {name: str(value) if name.endswith('_minor') else value for name, value in provider.items()},
            'odoo': {'sale_order_count': sale_count, 'sale_minor': str(sale_minor)}, 'unprojected_minor': str(unprojected),
            'differences': differences, 'difference_codes': sorted({row['code'] for row in differences}),
            'difference_count': len(differences), 'is_match': not differences}


def parse_day(value):
    """The business day a reconciliation is about, written as ``YYYY-MM-DD``."""
    if not isinstance(value, str) or not DAY.fullmatch(value):
        raise RuleError('invalid_business_date')
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise RuleError('invalid_business_date') from error


def reached(windows, start):
    """How far the collection windows, taken together, go from ``start`` without a gap."""
    end = start
    for begin, finish in sorted(windows):
        if begin > end:
            break
        end = max(end, finish)
    return end


def covered(windows, start, end):
    """Whether the collection windows, taken together, leave no gap between ``start`` and ``end``."""
    return reached(windows, start) >= end


def check_collect_minutes(minutes):
    """How often the running business day is collected: every 5 minutes at the most, once a day at the least."""
    _require(type(minutes) is int and COLLECT_MINUTES[0] <= minutes <= COLLECT_MINUTES[1], 'invalid_collect_interval')
    return minutes


def collection_due(now, every_minutes, enabled_at, attempted_slot):
    """The slot whose collection is due now, or None. Slots are ``every_minutes`` long and aligned to the clock.

    A slot is attempted once, whatever comes of the attempt: a provider that refuses is not asked again every minute.
    Nothing is due while the collection is off. All datetimes are naive UTC."""
    if not every_minutes or enabled_at is None:
        return None
    minutes = int((now - _EPOCH).total_seconds() // 60)
    slot = (_EPOCH + timedelta(minutes=minutes - minutes % every_minutes)).strftime(_SLOT_FORMAT)
    return None if slot == attempted_slot else slot


def collection_window(now, day_start, windows):
    """What a collection of the running business day reads: from where the complete collections of the day end to now.

    ``windows`` are the windows of the complete collections. A slot that failed or was incomplete left no window, so the
    next collection starts at the same place again and reads what was missed. None when nothing is left to read."""
    start = reached(windows, day_start)
    return (start, now) if start < now else None


def close_note(policy, reconciliation):
    """What a close note must say, computed from the frozen facts alone. The summary is the only free text."""
    return {'verdict': 'matched' if reconciliation['is_match'] else 'needs_review',
            'difference_codes': list(reconciliation['difference_codes']),
            'completed_minor': reconciliation['provider']['completed_minor'], 'sale_minor': reconciliation['odoo']['sale_minor'],
            'unprojected_minor': reconciliation['unprojected_minor'],
            'evidence_refs': [policy['evidence_ref'], reconciliation['evidence_ref']]}


def check_close_note(payload, policy, reconciliation):
    """Accept a proposed note only when it repeats the facts exactly. Returns the note with its summary trimmed."""
    if not isinstance(payload, dict) or set(payload) != NOTE_FIELDS:
        raise RuleError('draft_payload_invalid')
    summary = payload['summary']
    if not isinstance(summary, str) or not 1 <= len(summary.strip()) <= policy['summary_max_chars']:
        raise RuleError('draft_payload_invalid')
    expected = close_note(policy, reconciliation)
    if any(payload[key] != value or type(payload[key]) is not type(value) for key, value in expected.items()):
        raise RuleError('draft_disagrees_with_facts')
    return dict(payload, summary=summary.strip())


def sample(rows, max_items, max_bytes):
    """The first rows that fit both a count and a size budget, in their order. The size is that of their JSON text."""
    taken, used = [], 0
    for row in rows[:max_items]:
        used += len(json.dumps(row, ensure_ascii=False).encode())
        if used > max_bytes:
            break
        taken.append(row)
    return taken
