"""Normalize pasted order rows and project only redacted candidates to an Agent."""

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass

if __package__:
    from odoo.addons.agentic_smb.api.records import LIMITS
else:
    from platform_limits import LIMITS

MAX_LINES = 40
MAX_CHARS = 2000
MAX_MODEL_BYTES = 6000
_BULLET = re.compile(r'^(?:[•▪·*\-]\s*|\d{1,2}[.)]\s+)')
_EMAIL = re.compile(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}')
_PHONE = re.compile(r'(?<!\d)(?:(?:\+82[ -]?)?(?:0?1\d|02|0[3-6]\d)[ -]?\d{3,4}[ -]?\d{4})(?!\d)')
_NUMBER = re.compile(r'(?<!\d)\d{10,}(?!\d)')
_NAME = re.compile(r'(?<![가-힣])[가-힣]{2,6}\s*(?:(?:과장|사장|부장|팀장|대표|점장|대리|선생)\s*)?님(?![가-힣])')
_LEADING = re.compile(r'^(\d{1,6})\s*([가-힣]{1,8})\s+(.+)$')
_TRAILING = re.compile(r'^(.+?)(?<![\d.])\s*(\d{1,6})\s*([가-힣]{1,8})?$')
_PRODUCT = re.compile(r'[A-Za-z가-힣]')
_HINT_LABEL = re.compile(r'^(?:배송일|납기|날짜|요청일|주문 금액|합계|총액|금액)(?:\s*[:：]\s*|\s+)(.+)$')


@dataclass(frozen=True)
class Candidate:
    line: int
    product: str
    quantity: int
    unit: str


def normalize(text):
    text = unicodedata.normalize('NFKC', text).replace('\r\n', '\n').replace('\r', '\n')
    return ' '.join(text.split())


def redact(text):
    for matcher in (_EMAIL, _PHONE, _NUMBER, _NAME):
        text = matcher.sub('[가림]', text)
    return text


def split_lines(text):
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_CHARS:
        raise ValueError('intake_text_too_long')
    rows = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    if len(rows) > MAX_LINES:
        raise ValueError('intake_text_too_long')
    return tuple((index, _BULLET.sub('', normalize(row)).strip()) for index, row in enumerate(rows, 1) if row.strip())


def text_hash(text):
    rows = split_lines(text)
    return hashlib.sha256('\n'.join(row for _index, row in rows).encode()).hexdigest()


def hint_term(text):
    labeled = _HINT_LABEL.fullmatch(text)
    return labeled[1] if labeled else text


def parse_line(index, text, unit_words=None):
    masked = redact(text)
    match = _LEADING.fullmatch(masked)
    if match:
        quantity, unit, product = match.groups()
    else:
        match = _TRAILING.fullmatch(masked)
        if match:
            product, quantity, unit = match.groups()
        else:
            matches = [(word, entry) for word, entry in (unit_words or {}).items() if masked.endswith(' ' + word)]
            if not matches:
                return None
            word, (quantity, unit) = max(matches, key=lambda group: len(group[0]))
            product = masked[:-len(word)]
    product = ' '.join(product.replace('[가림]', ' ').split())
    if not 1 <= len(product) <= 120 or not _PRODUCT.search(product) or not 1 <= int(quantity) <= LIMITS['replenishment.max_quantity']:
        return None
    return Candidate(index, product, int(quantity), unit or '')


def model_packet(candidates):
    rows = [{'line': row.line, 'product': row.product, 'quantity': row.quantity, 'unit': row.unit} for row in candidates]
    if len(json.dumps(rows, ensure_ascii=False, separators=(',', ':')).encode()) > MAX_MODEL_BYTES:
        raise ValueError('intake_model_input_too_long')
    return rows
