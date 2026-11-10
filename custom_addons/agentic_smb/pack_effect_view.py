"""How an effect request is written for the store owner: the amount and the content of the message.

This file has no Odoo import. The screen shows what the server will send, so the text is computed from the stored request
alone and never from anything the owner typed. A field that has no Korean label is shown under its own name rather than left
out, because an owner must never approve something that the screen did not show."""

import json

NO_MESSAGE = '보낼 내용이 없습니다.'

# Known fields of the messages, in the order they are shown. Fields not listed here follow, sorted by name.
LABELS = (
    ('kind', '종류'), ('connection_ref', '연결'), ('verdict', '대조 판정'), ('summary', '요약'), ('difference_codes', '차이 코드'),
    ('captured_minor', '결제 합계'), ('refunded_minor', '환불 합계'), ('net_minor', '순 합계'), ('evidence_refs', '근거'),
)
_LABEL = dict(LABELS)
_ORDER = {key: position for position, (key, _label) in enumerate(LABELS)}


def format_amount(value, currency='KRW'):
    """A whole amount in minor units, written for reading. Korean won has no smaller unit. Anything else is returned as text."""
    if value is None:
        return ''
    text = str(value)
    if not text.isascii() or not text.isdigit() or (len(text) > 1 and text[0] == '0'):
        return text
    number = f'{int(text):,}'
    return f'{number}원' if currency == 'KRW' else f'{number} {currency}'


def _value(key, value, currency):
    if key.endswith('_minor'):
        return format_amount(value, currency)
    if isinstance(value, (list, tuple)):
        return ', '.join(str(item) for item in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


HEADLINE_KEYS = ('verdict', 'net_minor', 'summary')  # what tells one request from another in a list


def headline(payload):
    """One line for a list: the parts of the message that tell requests apart. Empty when the message has none of them."""
    message = payload.get('message') if isinstance(payload, dict) else None
    if not isinstance(message, dict):
        return ''
    currency = payload.get('currency', 'KRW')
    return ' · '.join(f'{_LABEL[key]}: {_value(key, message[key], currency)}' for key in HEADLINE_KEYS if message.get(key) not in (None, ''))


def describe_delegation(budget_name, limit_minor, until):
    """A delegation named by what it allows: its budget, the limit of one request and the end of its period (a local datetime)."""
    parts = [budget_name or '예산 없음']
    if limit_minor is not None:
        parts.append(f'한 건당 {format_amount(limit_minor)}')
    if until:
        parts.append(f'{until:%m/%d %H:%M}까지')
    return ' · '.join(parts)


def describe_message(payload):
    """The message of a request as one line per field, ``label: value``."""
    message = payload.get('message') if isinstance(payload, dict) else None
    if not isinstance(message, dict) or not message:
        return NO_MESSAGE
    currency = payload.get('currency', 'KRW')
    keys = sorted(message, key=lambda key: (_ORDER.get(key, len(_ORDER)), key))
    return '\n'.join(f'{_LABEL.get(key, key)}: {_value(key, message[key], currency)}' for key in keys)
