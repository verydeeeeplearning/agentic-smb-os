import hashlib
import json
import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ROWS = 5000
MAX_COLUMNS = 128
MAX_EXPANDED_BYTES = 32 * 1024 * 1024
FIELD_TYPES = ('char', 'text', 'integer', 'float', 'monetary', 'date', 'datetime', 'boolean', 'selection', 'many2one')
CREATE_FIELD_TYPES = ('char', 'text', 'integer', 'float', 'date', 'boolean', 'selection', 'many2one')
TARGETS = ('res.partner', 'product.template', 'product.supplierinfo', 'hr.employee')
KEY_FIELDS = ('vat', 'ref', 'default_code')
_FIELD_NAME = re.compile(r'x_smb_[a-z][a-z0-9_]{0,56}')
_AMOUNT = re.compile(r'[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?')
_KOREAN_DATE = re.compile(r'(?:(\d{4})\s*년\s*)?(\d{1,2})\s*월\s*(\d{1,2})\s*일')


def normalize_header(value):
    return ' '.join(unicodedata.normalize('NFKC', str(value)).casefold().split())


def header_signature(headers):
    raw = json.dumps([normalize_header(item) for item in headers], ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(raw.encode()).hexdigest()


def field_name(name, format_id, column):
    value = name.strip() if name else f'x_smb_f{format_id}_c{column}'
    if not _FIELD_NAME.fullmatch(value) or len(value) > 63:
        raise ValueError('새 항목 이름은 x_smb_로 시작하고 영문 소문자, 숫자, 밑줄을 쓸 수 있습니다.')
    return value


def explicitly_mapped(header, targets):
    title = normalize_header(header)
    if not title:
        return None, 'unmatched'
    exact = [field for field, labels in targets.items() if title in (normalize_header(label) for label in labels)]
    if exact:
        return (exact[0], 'auto_matched') if len(exact) == 1 else (None, 'unmatched')
    ranked = sorted(((max(SequenceMatcher(None, title, normalize_header(label)).ratio() for label in labels), field)
                     for field, labels in targets.items()), reverse=True)
    if ranked and ranked[0][0] >= .8 and (len(ranked) == 1 or ranked[0][0] > ranked[1][0]):
        return ranked[0][1], 'proposed'
    return None, 'unmatched'


def interpret(value, kind, *, year):
    if isinstance(value, (date, datetime)):
        return (value.date() if kind == 'date' and isinstance(value, datetime) else value).isoformat()
    text = str(value).strip()
    if not text:
        return ''
    if kind in ('float', 'integer', 'monetary'):
        percent = text.endswith('%')
        raw = text[:-1].rstrip() if percent or text.endswith('원') else text
        if not _AMOUNT.fullmatch(raw):
            raise ValueError('숫자로 읽을 수 없습니다.')
        try:
            number = Decimal(raw.replace(',', ''))
            if percent:
                number /= 100
        except InvalidOperation as error:
            raise ValueError('숫자로 읽을 수 없습니다.') from error
        if kind == 'integer' and number != number.to_integral_value():
            raise ValueError('이 항목에는 정수를 입력해야 합니다.')
        return str(int(number)) if kind == 'integer' else format(number, 'f')
    if kind == 'date':
        match = _KOREAN_DATE.fullmatch(text)
        if match:
            return date(int(match[1]) if match[1] else year, int(match[2]), int(match[3])).isoformat()
        return date.fromisoformat(text).isoformat()
    if kind == 'boolean':
        if text.casefold() in ('o', '○', 'true', 'yes', '1'):
            return 'True'
        if text.casefold() in ('x', '×', 'false', 'no', '0'):
            return 'False'
        raise ValueError('O 또는 X로 표시한 값을 입력하세요.')
    return text


def evidence_value(value):
    value = str(value).strip()
    if re.search(r'[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}', value):
        return '[전자우편]'
    if re.search(r'(?<!\d)\d{3}-?\d{2}-?\d{5}(?!\d)', value):
        return '[사업자등록번호]'
    if re.search(r'(?<!\d)0\d{1,2}[ -]?\d{3,4}[ -]?\d{4}(?!\d)', value):
        return '[전화번호]'
    return value[:50]


def samples(rows, position):
    values = dict.fromkeys(evidence_value(row[position]) for row in rows if row[position])
    return list(values)[:5]


def duplicate_rows(rows, position):
    found, repeated = {}, set()
    for number, cells in rows:
        key = normalize_header(cells[position])
        if key:
            if key in found:
                repeated.update((found[key], number))
            else:
                found[key] = number
    return repeated


def undo_plan(lines, blockers):
    result = []
    for line in lines:
        reason = blockers.get(line['record_id'])
        action = 'keep' if reason else 'delete' if line['operation'] == 'created' else 'restore'
        result.append({'record_id': line['record_id'], 'row': line['row'], 'action': action, 'reason': reason or ''})
    return result
