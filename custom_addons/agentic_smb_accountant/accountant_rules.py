"""Bounded monthly evidence periods and safe archive members."""

import re
from calendar import monthrange
from datetime import date
from decimal import Decimal

COLUMNS = {
    'invoice_date': '날짜', 'number': '문서 번호', 'kind': '문서 종류', 'partner': '거래처',
    'vat': '사업자등록번호', 'issuance': '증빙 종류', 'electronic_ref': '전자 문서 번호',
    'untaxed': '공급가액', 'tax': '세액', 'total': '합계', 'residual': '미수·미지급', 'payment_state': '결제 상태',
}
MOVE_FIELDS = {
    'invoice_date': 'invoice_date', 'number': 'name', 'kind': 'move_type', 'partner': 'partner_id', 'vat': 'commercial_partner_id',
    'issuance': 'l10n_kr_issuance_type', 'electronic_ref': 'l10n_kr_edocument_number', 'untaxed': 'amount_untaxed_signed',
    'tax': 'amount_tax_signed', 'total': 'amount_total_signed', 'residual': 'amount_residual_signed', 'payment_state': 'payment_state',
}
MOVE_COLUMNS = {field: key for key, field in MOVE_FIELDS.items()}


def _month(index):
    year, month = divmod(index, 12)
    return date(year, month + 1, 1)


def prior_period(today, kind):
    length = {'month': 1, 'quarter': 3, 'half': 6}.get(kind)
    if not length:
        raise ValueError('accountant_period_invalid')
    current = today.year * 12 + today.month - 1
    stop = _month(current - current % length - 1)
    return _month(current - current % length - length), date(stop.year, stop.month, monthrange(stop.year, stop.month)[1])


def check_period(start, end, today):
    if type(start) is not date or type(end) is not date or start > end or end > today:
        raise ValueError('accountant_period_invalid')
    last_month = _month(start.year * 12 + start.month + 10)
    if end > date(last_month.year, last_month.month, monthrange(last_month.year, last_month.month)[1]):
        raise ValueError('accountant_period_limit')
    return start, end


def signed(value, refund):
    amount = abs(Decimal(str(value)))
    return -amount if refund else amount


def verify_totals(rows, taxes):
    zero = Decimal(0)
    total = {key: sum((row[key] for row in rows), zero) for key in ('untaxed', 'tax', 'total', 'residual')}
    if total['untaxed'] + total['tax'] != total['total'] or total['tax'] != sum(taxes, zero):
        raise ValueError('totals_mismatch')
    return total


def column_layout(columns=None):
    if columns is None:
        return tuple(COLUMNS.items())
    if (not isinstance(columns, (list, tuple)) or not columns
            or any(not isinstance(row, (list, tuple)) or len(row) != 2
                   or (row[0] is not None and (not isinstance(row[0], str) or row[0] not in COLUMNS))
                   or not isinstance(row[1], str) or not 1 <= len(row[1].strip()) <= 80 for row in columns)
            or not any(row[0] is not None for row in columns)
            or len({row[0] for row in columns if row[0] is not None}) != sum(row[0] is not None for row in columns)):
        raise ValueError('accountant_format_invalid')
    return tuple((key, label.strip()) for key, label in columns)


def evidence_filename(day, kind, partner, number, extension, used):
    if extension not in ('pdf', 'png', 'jpg', 'xml'):
        raise ValueError('accountant_evidence_type_invalid')
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', f'{day}_{kind}_{partner}_{number}').strip(' .')
    suffix, counter = '', 1
    while True:
        name = f'{stem[:120-len(extension)-len(suffix)-1]}{suffix}.{extension}'
        if name.casefold() not in used:
            used.add(name.casefold())
            return name
        counter += 1
        suffix = f'_{counter}'
