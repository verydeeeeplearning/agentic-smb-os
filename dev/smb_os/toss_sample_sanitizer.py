"""Raw Toss Place responses become samples a person can hand over. No input, no output, no network.

A real store fills some fields with personal data: the orderer, memos, card details, the store's own name and business number,
and sometimes the free text of a product line. The sanitizer therefore never tries to find personal data inside a text. It
copies nothing that a person typed:
- It keeps only the fields the adapter reads. A field it does not know is never copied.
- Every identifier, product code, product title, category title and barcode is replaced by a stable alias (``ORDER-0001``,
  ``CODE-0003``, ``TITLE-0007``). The same value gets the same alias in every order and in the catalog, so links between
  records, repeated codes and missing codes survive.
- Numbers, times and flags are copied when they look like what they are, and statuses only when they look like a status.

Two rules keep a sample as informative as the original:
- A value of the wrong type or shape is replaced by a placeholder that is still wrong for the adapter, so the adapter refuses the
  sample for the same reason it refuses the original. The same holds for an identifier, code or text that is too long.
- ``diagnose_order`` and ``diagnose_item`` name the rule that refuses a row, so a person can compare the verdict on the original
  with the verdict on the sample. A difference means the sanitizer changed something the adapter cares about.

What stays: amounts, times, the structure of an order and the statuses are exactly those of the store, so a sample still says
what the store sold and when. It cannot be told from the store's own records by anyone who has them.

``shape_of`` describes the fields a response really has (path, type, how often) without any value, except the values of status
fields that look like a status (``COMPLETED``), so a report can be read without seeing personal data.
"""

from collections import Counter
import re

from pos_contract import valid_barcode
from toss_place import item_snapshot, order_snapshot, valid_cursor

SAMPLE_MERCHANT = 900000000001
MAX_ELEMENTS = 501      # one more than the 500 lines an order may have, so an order that is too long stays too long
MAX_KEYS = 20           # an object with more keys than this is data (a map), not a record: its keys are not listed
LIMITS = {'code': 64, 'title': 200, 'category': 200}   # what the adapter accepts; a longer text gets a longer alias

_TOKEN = re.compile(r'[A-Z][A-Z_]{1,31}')
_IDENTIFIER = re.compile(r'[A-Za-z0-9_.:-]{1,128}')
_KEY = re.compile(r'[a-z][A-Za-z]{0,29}')
_TIME = re.compile(r'[0-9TZ:.+-]{1,64}')
_NUMBER = re.compile(r'-?[0-9]{1,19}(?:\.[0-9]+)?')
_RULE_NAME = re.compile(r'[a-z][a-z_]*')

# The sample keeps these fields and no others. A string names the kind of the value; a dict, a nested object; a list, the
# element of a list.
ORDER_SPEC = {
    'id': 'id:order', 'merchantId': 'merchant', 'orderState': 'enum', 'source': 'enum', 'createdAt': 'time', 'updatedAt': 'time',
    'completedAt': 'time', 'cancelledAt': 'time',
    'lineItems': [{
        'quantity': 'num', 'diningOption': 'enum',
        'item': {'code': 'label:code', 'title': 'label:title', 'category': {'title': 'label:category'}},
        'itemPrice': {'priceType': 'enum', 'priceValue': 'num', 'isTaxFree': 'bool'},
        'optionChoices': [{'code': 'label:code', 'priceValue': 'num', 'quantity': 'num'}],
        'appliedDiscounts': [{'amount': 'num'}]}],
    'chargePrice': dict.fromkeys(('listPrice', 'discountAmount', 'tipAmount', 'serviceChargeAmount', 'taxAmount', 'supplyAmount',
                                  'taxExemptAmount', 'totalAmount'), 'num'),
    'payments': [{'id': 'id:payment', 'merchantId': 'merchant', 'orderId': 'id:order', 'state': 'enum', 'sourceType': 'enum',
                  'amount': 'num', 'createdAt': 'time', 'updatedAt': 'time', 'approvedAt': 'time', 'cancelledAt': 'time'}],
}
ITEM_SPEC = {
    'id': 'id:item', 'merchantId': 'merchant', 'code': 'label:code', 'title': 'label:title', 'state': 'enum', 'enabled': 'bool',
    'category': {'title': 'label:category'}, 'price': {'priceType': 'enum', 'priceValue': 'num', 'barcode': 'barcode'},
    'updatedAt': 'time',
}
# The fields whose values are a status. Their values are counted in a report.
ORDER_ENUMS = ('orderState', 'source', 'lineItems[].diningOption', 'lineItems[].itemPrice.priceType', 'payments[].state',
               'payments[].sourceType')
ITEM_ENUMS = ('state', 'price.priceType')
_KINDS = {'order': (ORDER_SPEC, ORDER_ENUMS), 'item': (ITEM_SPEC, ITEM_ENUMS)}

_DROP = object()


def _join(path, key):
    return path + '.' + key if path else key


class Sanitizer:
    """One run's sanitizer. The aliases are stable inside a run, so the links between an order and its payments survive."""

    def __init__(self, merchant_ref):
        self._real = int(merchant_ref)
        self._aliases = {}
        self.dropped = Counter()    # path -> how many values were not copied because their type was not the expected one

    def order(self, row):
        return self._row(row, ORDER_SPEC)

    def item(self, row):
        return self._row(row, ITEM_SPEC)

    def cursor(self, value):
        """A name for the cursor that leads to the next page. No cursor stays no cursor, so the end of a list stays the end."""
        if value is None:
            return None
        if not valid_cursor(value):
            return '(not a cursor)'   # the blanks make it a text the adapter refuses too
        return self._name('cursor', value)

    def merchant(self, row):
        return {'id': self._merchant(row.get('id'))} if isinstance(row, dict) and 'id' in row else {}

    def _row(self, row, spec):
        """A row that is no object stays something the adapter cannot read either; its content is not copied."""
        if isinstance(row, dict):
            return self._walk(row, spec, '')
        if isinstance(row, list):
            return []
        return None if row is None else _scalar(row)

    # --- walking ---------------------------------------------------------------------------------------------------------

    def _walk(self, value, spec, path):
        if isinstance(spec, dict):
            if not isinstance(value, dict):
                return self._drop(path)
            kept = {}
            for key, inner in spec.items():
                if key in value:
                    result = self._walk(value[key], inner, _join(path, key))
                    if result is not _DROP:
                        kept[key] = result
            return kept
        if isinstance(spec, list):
            if not isinstance(value, list):
                return self._drop(path)
            elements = (self._walk(element, spec[0], path + '[]') for element in value[:MAX_ELEMENTS])
            return [element for element in elements if element is not _DROP]
        return self._leaf(value, spec, path)

    def _drop(self, path):
        self.dropped[path or '(root)'] += 1
        return _DROP

    def _leaf(self, value, kind, path):
        if value is None:
            return None
        if isinstance(value, (dict, list)):
            return self._drop(path)
        if kind.startswith('id:'):
            return self._alias(kind[3:], value)
        if kind == 'merchant':
            return self._merchant(value)
        if not isinstance(value, str):
            return _scalar(value)   # the text rules below only ever see a text
        if kind.startswith('label:'):
            return self._label(kind[6:], value)
        return {'enum': _token, 'time': _time, 'num': _number, 'bool': _scalar, 'barcode': self._barcode}[kind](value)

    # --- values ----------------------------------------------------------------------------------------------------------

    def _name(self, namespace, key, pattern='%s-%04d'):
        """The stable name of ``key`` inside its namespace: the next number the first time, the same name afterwards."""
        names = self._aliases.setdefault(namespace, {})
        if key not in names:
            names[key] = pattern % (namespace.upper(), len(names) + 1)
        return names[key]

    def _alias(self, kind, value):
        """A stable name for an identifier. An identifier the adapter refuses, of any type, gets a name it refuses too."""
        valid = isinstance(value, str) and _IDENTIFIER.fullmatch(value)
        return self._name(kind, value, '%s-%04d' if valid else 'INVALID ID %s %04d')

    def _label(self, namespace, value):
        """A name for a text a person typed. The same text (blanks around it do not count) always gets the same name."""
        text = value.strip()
        if not text:
            return value   # blank carries nothing, and the adapter treats it as no value
        name = self._name(namespace, text)
        return name.ljust(LIMITS[namespace] + 1, 'X') if len(value) > LIMITS[namespace] else name

    def _barcode(self, value):
        return self._name('barcode', value) if valid_barcode(value) else '(other)'

    def _merchant(self, value):
        if type(value) is not int:
            return '(not an integer)'
        return SAMPLE_MERCHANT if value == self._real else SAMPLE_MERCHANT + 1


def _scalar(value):
    """A number or a boolean is not personal data. Anything else in its place is not copied."""
    return value if isinstance(value, (bool, int, float)) else '(other)'


def _token(value, limit=64):
    """A status value as it is when it looks like one; otherwise a placeholder that is no status and no valid text either."""
    if not value.strip():
        return value
    if len(value) > limit:
        return '(other)'.ljust(limit + 1, '*')
    return value if _TOKEN.fullmatch(value) else '(other)'


def _time(value):
    return value if _TIME.fullmatch(value) else '(invalid time)'


def _number(value):
    return value if _NUMBER.fullmatch(value) else '(not a number)'


# --- diagnosis ----------------------------------------------------------------------------------------------------------------

def _reason(error):
    """The name of the rule that refused a row, or the kind of error. Never a value: the error text may carry one."""
    if isinstance(error, KeyError):
        key = error.args[0] if error.args else None
        return 'missing_field:%s' % key if isinstance(key, str) and _KEY.fullmatch(key) else 'KeyError'
    if isinstance(error, ValueError) and error.args and isinstance(error.args[0], str) and _RULE_NAME.fullmatch(error.args[0]):
        return error.args[0]
    return type(error).__name__


def _diagnose(snapshot, row):
    try:
        snapshot(row)
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        return _reason(error)
    return None


def diagnose_order(row):
    """None when the adapter accepts the order, otherwise why it does not."""
    return _diagnose(order_snapshot, row)


def diagnose_item(row):
    """None when the adapter accepts the catalog item, otherwise why it does not."""
    return _diagnose(item_snapshot, row)


# --- shape --------------------------------------------------------------------------------------------------------------------

def shape_of(rows, kind):
    """Which fields the rows have, how often, and which fields the adapter expects but a row lacks. No values, except statuses."""
    if kind not in _KINDS:
        raise ValueError('unknown_kind')
    spec, enum_paths = _KINDS[kind]
    fields, missing, enums = {}, Counter(), {path: Counter() for path in enum_paths}
    for row in rows:
        _observe(row, '', spec, fields, missing, enums)
    return {'rows': len(rows),
            'fields': {path: {'types': sorted(info['types']), 'count': info['count'], 'read': info['read']}
                       for path, info in sorted(fields.items())},
            'missing': dict(sorted(missing.items())),
            'enums': {path: dict(counts.most_common()) for path, counts in enums.items() if counts}}


def _type_name(value):
    return 'null' if value is None else type(value).__name__


def _record(path, value, known, fields, enums):
    info = fields.setdefault(path, {'types': set(), 'count': 0, 'read': known})
    info['types'].add(_type_name(value))
    info['count'] += 1
    if path in enums:
        enums[path][_status(value)] += 1


def _status(value):
    if not isinstance(value, str):
        return '(not text)'
    return value if _TOKEN.fullmatch(value) else '(other)'


def _observe(value, path, spec, fields, missing, enums):
    if isinstance(value, dict):
        collapsed = len(value) > MAX_KEYS
        for key, inner in value.items():
            safe = key if not collapsed and isinstance(key, str) and _KEY.fullmatch(key) else '{*}'
            sub = spec.get(key) if isinstance(spec, dict) and safe != '{*}' else None
            child = _join(path, safe)
            _record(child, inner, sub is not None, fields, enums)
            _observe(inner, child, sub, fields, missing, enums)
        if isinstance(spec, dict):
            for key in spec:
                if key not in value:
                    missing[_join(path, key)] += 1
    elif isinstance(value, list):
        child = path + '[]'
        inner = spec[0] if isinstance(spec, list) else None
        for element in value:
            if isinstance(element, dict):
                _observe(element, child, inner, fields, missing, enums)
            else:
                _record(child, element, inner is not None, fields, enums)
