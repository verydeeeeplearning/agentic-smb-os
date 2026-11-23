"""Normalization and declaration checks for Store OS business rules."""

import re
import unicodedata
from calendar import monthrange
from collections.abc import Mapping
from datetime import timedelta
from decimal import Decimal, localcontext


PROPOSED, CONFIRMED, RETIRED = 'proposed', 'confirmed', 'retired'
TRANSITIONS = {PROPOSED: (CONFIRMED, RETIRED), CONFIRMED: (RETIRED,), RETIRED: ()}
KEY = re.compile(r'[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+')
DECIMAL = re.compile(r'(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,12})?')
KINDS = ('integer', 'text', 'boolean', 'decision_limit', 'hint_map', 'recipe')
SCOPES = ('store', 'environment', 'product')


def normalize(text, *, code=False):
    if not isinstance(text, str) or not text.strip() or len(text) > 120:
        raise ValueError('rule_term_invalid')
    return text if code else ' '.join(unicodedata.normalize('NFKC', text).lower().split())


def decimal_value(value, *, positive=False):
    if not isinstance(value, str) or not DECIMAL.fullmatch(value):
        raise ValueError('rule_decimal_invalid')
    number = Decimal(value)
    if positive and not number:
        raise ValueError('rule_decimal_invalid')
    return number


def convert_quantity(quantity, rate):
    with localcontext() as context:
        context.prec = 48
        return format(decimal_value(quantity) * decimal_value(rate, positive=True), 'f')


def valid_value(declaration, value):
    if value is None:
        return True
    kind = declaration['kind']
    if kind == 'boolean':
        return type(value) is bool
    if kind == 'text':
        return isinstance(value, str) and 1 <= len(value) <= 120
    if kind == 'decision_limit':
        if (not isinstance(value, dict) or set(value) != {'scope', 'limit_minor'}
                or value['scope'] not in ('per_order', 'per_day')):
            return False
        value = value['limit_minor']
    if kind in ('integer', 'decision_limit'):
        return type(value) is int and declaration['minimum'] <= value <= declaration['maximum']
    if kind == 'recipe':
        return valid_recipe(value)
    return (kind == 'hint_map' and isinstance(value, dict) and len(value) <= 100
            and all(isinstance(key, str) and 0 < len(key) <= 120 and _valid_hint(result, declaration['maximum'])
                    for key, result in value.items()))


def valid_recipe(value):
    if not isinstance(value, dict) or set(value) != {'yield', 'lines'}:
        return False
    lines = value['lines']
    if not isinstance(lines, list) or not 1 <= len(lines) <= 50:
        return False
    try:
        decimal_value(value['yield'], positive=True)
        for line in lines:
            if (not isinstance(line, dict) or not {'product_id', 'uom_id', 'quantity'} <= line.keys()
                    <= {'product_id', 'uom_id', 'quantity', 'option'}
                    or any(type(line[k]) is not int or not 0 < line[k] < 2**31 for k in ('product_id', 'uom_id'))):
                return False
            decimal_value(line['quantity'], positive=True)
            if 'option' in line:
                normalize(line['option'])
    except ValueError:
        return False
    return True


def _valid_hint(value, maximum):
    if not isinstance(value, dict):
        return False
    if value.get('kind') in ('month_end', 'next_day'):
        return set(value) == {'kind'}
    if value.get('kind') == 'approximate_day':
        return set(value) == {'kind', 'day'} and type(value['day']) is int and 1 <= value['day'] <= 31
    return (value.get('kind') == 'won' and set(value) == {'kind', 'amount_minor'}
            and type(value['amount_minor']) is int and 0 <= value['amount_minor'] <= maximum)


def validate_declaration(declaration, limits):
    required = {'key', 'kind', 'scope', 'title', 'description', 'requires_owner', 'default'}
    optional = {'unit', 'minimum', 'maximum', 'platform_limit'}
    if not isinstance(declaration, dict) or not required <= declaration.keys() <= required | optional:
        raise ValueError('rule_declaration_invalid')
    key, kind = declaration['key'], declaration['kind']
    if (not isinstance(key, str) or not KEY.fullmatch(key) or kind not in KINDS or declaration['scope'] not in SCOPES
            or any(not isinstance(declaration[key], str) or not declaration[key].strip() for key in ('title', 'description'))
            or type(declaration['requires_owner']) is not bool):
        raise ValueError('rule_declaration_invalid')
    if kind == 'decision_limit' or declaration.get('unit') == 'KRW':
        if not declaration['requires_owner']:
            raise ValueError('rule_owner_required')
    if kind in ('integer', 'decision_limit', 'hint_map'):
        platform = limits.get(declaration.get('platform_limit'))
        if isinstance(platform, Mapping):
            platform = platform.get('max')
        floor, cap = declaration.get('minimum', 0), declaration.get('maximum', platform)
        if type(floor) is not int or type(cap) is not int or type(platform) is not int or not 0 <= floor <= cap <= platform:
            raise ValueError('rule_range_invalid')
        declaration = {**declaration, 'minimum': floor, 'maximum': cap}
    if not valid_value(declaration, declaration['default']):
        raise ValueError('rule_default_invalid')
    return declaration


def interpret_hint(text, values):
    return values.get(normalize(text))


def hint_date(hint, today):
    kind = hint['kind']
    if kind == 'next_day':
        return today + timedelta(days=1)
    last_day = monthrange(today.year, today.month)[1]
    if kind == 'month_end':
        return today.replace(day=last_day)
    if kind == 'approximate_day' and hint['day'] <= last_day:
        return today.replace(day=hint['day'])
    return None
