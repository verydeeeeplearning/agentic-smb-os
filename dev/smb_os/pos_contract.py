"""The common POS collection contract, as a provider adapter sees it. No HTTP and no Odoo.

Odoo accepts orders and catalog items of every provider in one shape: the contracts ``pos-orders@1`` and
``pos-catalog@1``. An adapter reads its provider, turns each order and item into the snapshot of the contract, and puts
them in an envelope built here. The envelope names the provider, so the server can tell whose data it is.

What the server accepts is decided by the pure rules of the sales module (``pos_sales_rules``), exported here as
``rules``. An adapter is tested against exactly those rules (``test_pos_contract.py``).

An adapter is an object with
- ``provider``, ``merchant_ref`` and ``mode`` (``mock_contract`` or ``live_readonly``),
- ``collect_orders(window_from, window_to, *, page_size=100, max_pages=20, sync_ref=None)`` returning an orders envelope,
- ``collect_catalog(*, page_size=100, max_pages=20, catalog_ref=None)`` returning a catalog envelope,
- ``close()``.
It raises ``ProviderError`` when the provider cannot be read, and ``ValueError`` when it is asked for something invalid.
"""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
from uuid import UUID, uuid4

_RULES = str(Path(__file__).resolve().parents[2] / 'custom_addons' / 'agentic_smb_pos_sales')
if _RULES not in sys.path:
    sys.path.insert(0, _RULES)

import pos_sales_rules as rules  # noqa: E402

ORDERS_CONTRACT, CATALOG_CONTRACT = rules.ORDERS_CONTRACT, rules.CATALOG_CONTRACT
MAX_INTEGER = 9223372036854775807


class ProviderError(RuntimeError):
    """The provider could not be read. ``code`` names the cause; ``status`` is the HTTP status when there was one."""

    def __init__(self, code, *, status=None, retry_after_seconds=None, raw_ref=None, pages=None):
        self.code, self.status = code, status
        self.retry_after_seconds, self.raw_ref = retry_after_seconds, raw_ref
        self.pages = pages or []
        super().__init__(code)

    def payload(self):
        return {'code': self.code, 'http_status': self.status, 'retry_after_seconds': self.retry_after_seconds,
                'raw_ref': self.raw_ref, 'completed_pages': self.pages}


# --- normalizers: provider values become the texts of the contract, or a ValueError ----------------------------------------

def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def content_hash(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def utc_now():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def stamp(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 64:
        raise ValueError('invalid_timestamp')
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise ValueError('invalid_timestamp') from None
    if parsed.tzinfo is None:
        raise ValueError('timestamp_offset_required')
    # fromisoformat normalizes invalid offset minutes instead of rejecting them.
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])', value):
        raise ValueError('invalid_timestamp')
    try:
        return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')
    except OverflowError:  # the text is a time, but the instant is outside the calendar once it is written in UTC
        raise ValueError('invalid_timestamp') from None


def optional_stamp(value):
    return stamp(value) if value is not None else None


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', value):
        raise ValueError('invalid_identifier')
    return value


def amount(value):
    if type(value) is not int or not 0 <= value <= MAX_INTEGER:
        raise ValueError('invalid_amount')
    return str(value)


def count(value, minimum=1, maximum=100000):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError('invalid_count')
    return value


def text(value, limit=200):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
        raise ValueError('invalid_text')
    return value.strip()


def code(value, limit=64):
    """A provider code that an operator typed. A missing or blank code is None; it is never replaced by a title."""
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError('invalid_code')
    return value.strip() or None


_BARCODE = re.compile(r'[0-9A-Za-z-]{1,64}')


def valid_barcode(value):
    """True when there is no barcode, or the barcode is a text of the shape pos-catalog@1 allows."""
    return value is None or (isinstance(value, str) and _BARCODE.fullmatch(value) is not None)


def window(window_from, window_to):
    """The two ends of a collection window as contract texts. The start must be before the end."""
    start, end = stamp(window_from), stamp(window_to)
    if datetime.fromisoformat(start.replace('Z', '+00:00')) >= datetime.fromisoformat(end.replace('Z', '+00:00')):
        raise ValueError('invalid_window')
    return start, end


# --- envelopes -------------------------------------------------------------------------------------------------------------

def reference(value=None):
    """The reference of one collection: the given UUID text, or a new one."""
    value = value or str(uuid4())
    try:
        if isinstance(value, str) and str(UUID(value)) == value:
            return value
    except ValueError:
        pass
    raise ValueError('invalid_sync_ref')


def page_bounds(page_size, max_pages):
    if type(page_size) is not int or not 1 <= page_size <= 500 or type(max_pages) is not int or not 1 <= max_pages <= 100:
        raise ValueError('invalid_page_bound')


def _complete(pages, quarantines):
    return bool(pages) and pages[-1]['terminal'] and not quarantines


def orders_envelope(*, provider, merchant_ref, mode, sync_ref, window_from, window_to, pages, orders, quarantines, observations):
    """The envelope of one orders collection. ``orders`` are snapshots of the contract, one per order id."""
    return {'provider': provider, 'sync_ref': sync_ref, 'merchant_ref': merchant_ref, 'mode': mode, 'contract_version': ORDERS_CONTRACT,
            'window': {'from': window_from, 'to': window_to}, 'pages': pages, 'orders': sorted(orders, key=lambda row: row['order_id']),
            'completed_at': utc_now(), 'complete_window': _complete(pages, quarantines), 'quarantines': quarantines,
            'observations': observations}


def catalog_envelope(*, provider, merchant_ref, mode, catalog_ref, pages, items, quarantines, observations):
    """The envelope of one catalog collection: the items the provider lists now."""
    return {'provider': provider, 'catalog_ref': catalog_ref, 'merchant_ref': merchant_ref, 'mode': mode,
            'contract_version': CATALOG_CONTRACT, 'pages': pages, 'items': sorted(items, key=lambda row: row['item_id']),
            'completed_at': utc_now(), 'complete': _complete(pages, quarantines), 'quarantines': quarantines, 'observations': observations}
