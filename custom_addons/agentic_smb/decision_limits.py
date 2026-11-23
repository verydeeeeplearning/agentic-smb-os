"""Shared purchase limits for delegated and automatic decisions."""

from datetime import timedelta


SCOPES = (
    ('per_order', '발주 건별'),
    ('per_day', '하루 합계'),
)
MAX_MINOR = 9223372036854775807


def within(scope, limit_minor, amount_minor, day_total_minor):
    if scope not in ('per_order', 'per_day'):
        raise ValueError('decision_scope_required')
    if any(type(value) is not int or not 0 <= value <= MAX_MINOR
           for value in (limit_minor, amount_minor, day_total_minor)):
        raise ValueError('invalid_amount')
    total = amount_minor if scope == 'per_order' else day_total_minor + amount_minor
    return total <= limit_minor


def valid_period(start, end):
    return bool(start and end and timedelta() < end - start <= timedelta(days=366))


def active_at(start, end, at):
    return start <= at < end


def scope_hint(scope):
    if scope == 'per_day':
        return '거래처를 나누어 발주해도 하루 동안 승인한 금액을 모두 합산합니다.'
    if scope == 'per_order':
        return '발주 한 건의 금액에 한도를 적용합니다.'
    return ''
