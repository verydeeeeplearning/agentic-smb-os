"""How a pack run is written for the people of a store: what it read, what it drafted and how the draft was checked.

This file has no Odoo import. Every text is computed from what the run stored, so the screen cannot say something the
server did not record. A field that has no Korean label is shown under its own name rather than left out."""

import json

try:
    from .pack_effect_view import format_amount
except ImportError:  # read without the package, as the tests in dev/smb_os do
    from pack_effect_view import format_amount

NO_FACTS = '읽은 사실이 없습니다.'
NO_DRAFT = '초안이 없습니다.'
NOT_EVALUATED = '평가하지 않았습니다.'
NOTHING = '없음'
HEADLINE_CHARS = 80

STATUS = {'pending': '대기', 'running': '실행 중', 'waiting_answer': '답변 대기', 'verified': '검증 완료',
          'stopped': '중단', 'failed': '실패'}
KIND = {'real': '실제 모델', 'stub': '모델 대역'}
VERDICT = {'matched': '일치', 'needs_review': '확인 필요'}

# Known fields of subjects, facts and drafts, in the order they are shown. Fields not listed here follow, sorted by name.
LABELS = (
    ('business_date', '영업일'), ('connection_ref', '연결'), ('timezone', '시간대'), ('currency', '통화'), ('source_mode', '자료 종류'),
    ('verdict', '판정'), ('summary', '요약'), ('is_match', '대조 일치'), ('source_complete', '수집 완료'),
    ('provider', 'POS 주문'), ('odoo', '판매 주문'), ('difference_codes', '차이 코드'), ('difference_count', '차이 건수'),
    ('differences', '차이 내역'), ('code', '차이 코드'),
    ('completed_minor', 'POS 완료 합계'), ('cancelled_minor', 'POS 취소 합계'), ('sale_minor', '판매 주문 합계'),
    ('unprojected_minor', '반영되지 않은 금액'), ('captured_minor', '결제 합계'), ('refunded_minor', '환불 합계'), ('net_minor', '순 합계'),
    ('order_count', '주문 수'), ('coverage', '대조 범위'), ('draft_only', '초안만 작성'), ('boundary', '하지 않는 일'),
    ('evidence_ref', '근거'), ('evidence_refs', '근거'), ('reconcile_ref', '대조 기록'),
    ('order_id', '주문 번호'), ('readiness', '반영 준비 상태'),
    ('completed_count', 'POS 완료 주문 수'), ('cancelled_count', 'POS 취소 주문 수'), ('open_count', '진행 중인 주문 수'),
    ('sale_order_count', '판매 주문 수'), ('summary_max_chars', '요약 글자 수 한도'), ('difference_sample', '차이 내역 표시 한도'),
    ('invoice_created', '청구서 생성'), ('accounting_posted', '회계 전표 기록'), ('automatic_reversal', '자동 취소'), ('message_sent', '메시지 전송'),
)
_LABEL = dict(LABELS)
_ORDER = {key: position for position, (key, _label) in enumerate(LABELS)}

# Codes the server stores, in the words of the screens. The code follows in brackets, because support asks for it.
_DIFFERENCE = {
    'not_projected': '판매 주문으로 반영되지 않음', 'amount_mismatch': '판매 주문 합계가 다름',
    'sale_order_not_confirmed': '판매 주문이 확정 상태가 아님', 'delivery_not_done': '출고 수량이 주문 수량과 다름',
    'review_pending': '반영 뒤의 변경을 아직 확인하지 않음', 'cancelled_after_projection': '취소된 주문의 판매 주문이 확정 상태임',
    'source_incomplete': '주문 수집이 완료되지 않음',
}
_READINESS = {
    'ready': '반영 가능', 'mapping_required': '상품 대응 필요', 'code_missing': '상품 코드 없음', 'amount_review': '금액 확인 필요',
    'payment_review': '결제 확인 필요', 'unsupported_price': '지원하지 않는 가격 종류', 'no_lines': '품목 없음', 'open': '진행 중인 주문',
    'cancelled': '취소된 주문',
}
VALUES = {'code': _DIFFERENCE, 'difference_codes': _DIFFERENCE, 'readiness': _READINESS,
          'source_mode': {'mock_contract': '가상 환경', 'live_readonly': '실제 사업장'}}

CHECKS = (
    ('reads_present', '필요한 사실을 모두 읽음'), ('draft_exists', '초안이 있음'),
    ('reconciliation_unchanged', '대조 뒤에 주문과 판매 주문이 변경되지 않음'), ('note_matches', '초안이 대조 결과와 같음'),
)
_CHECK = dict(CHECKS)
_CHECK_ORDER = {key: position for position, (key, _label) in enumerate(CHECKS)}
_REASONS = ('code', 'reason', 'error')  # how a worker names why a run ended without a verified result
_RESULT_PARTS = {'verified', 'run_ref', 'draft_ref', 'facts_hash', 'evaluation', *_REASONS}  # shown elsewhere on the screen


def status_label(status):
    return STATUS.get(status, status or '')


def kind_label(kind):
    return KIND.get(kind, kind or '')


def format_cost(micro_usd):
    """A model cost in whole micro dollars, written in dollars with all six decimals so small costs stay visible."""
    return f'${micro_usd // 1_000_000}.{micro_usd % 1_000_000:06d}'


def _ordered(keys, order=_ORDER):
    return sorted(keys, key=lambda key: (order.get(key, len(order)), key))


def _scalar(key, value, currency):
    if value is True or value is False:
        return '예' if value else '아니오'
    if value is None:
        return NOTHING
    if key == 'verdict':
        return VERDICT.get(value, str(value))
    if key.endswith('_minor'):
        return format_amount(value, currency)
    words = VALUES.get(key, {}).get(value) if isinstance(value, str) else None
    return f'{words} ({value})' if words else str(value)


def _inline(record, currency):
    """A small record on one line, for the items of a list."""
    if not isinstance(record, dict):
        return _scalar('', record, currency)
    return ', '.join(f'{_LABEL.get(key, key)}: {_inline_value(key, record[key], currency)}' for key in _ordered(record))


def _inline_value(key, value, currency):
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return _scalar(key, value, currency)


def _lines(record, currency, indent=''):
    """One line per field of a record. A nested record is indented under its label, a list of records gets one line each."""
    lines = []
    for key in _ordered(record):
        value, label = record[key], _LABEL.get(key, key)
        if isinstance(value, dict) and value:
            lines.append(f'{indent}{label}:')
            lines.extend(_lines(value, currency, indent + '  '))
        elif isinstance(value, (list, tuple)) and any(isinstance(item, dict) for item in value):
            lines.append(f'{indent}{label}:')
            lines.extend(f'{indent}  - {_inline(item, currency)}' for item in value)
        elif isinstance(value, (list, tuple, dict)):
            lines.append(f'{indent}{label}: ' + (', '.join(_scalar(key, item, currency) for item in value) or NOTHING))
        else:
            lines.append(f'{indent}{label}: {_scalar(key, value, currency)}')
    return lines


def describe_subject(subject, names=None):
    """What the run was about, one line per field. ``names`` gives the name of the record a field refers to, where the
    caller found one; without it the reference itself is shown."""
    if not isinstance(subject, dict):
        return ''
    return '\n'.join(_lines({key: (names or {}).get(key) or value for key, value in subject.items()}, 'KRW'))


def record_title(workflow_name, subject):
    """How one run is named in a title: its workflow and what it ran for. References are left out: they say nothing to a reader."""
    parts = [str(workflow_name)] if workflow_name else []
    if isinstance(subject, dict):
        parts += [str(subject[key]) for key in _ordered(subject) if not key.endswith('_ref') and isinstance(subject[key], (str, int))]
    return ' · '.join(parts)


def describe_facts(facts, titles):
    """Everything the run read, under one heading per tool. Tools with a title come first, in the order of `titles`."""
    if not isinstance(facts, dict) or not facts:
        return NO_FACTS
    known = [key for key in titles if key in facts]
    blocks = []
    for key in (*known, *sorted(set(facts) - set(known))):
        fact = facts[key]
        body = _lines(fact, fact.get('currency', 'KRW')) if isinstance(fact, dict) else [str(fact)]
        blocks.append('\n'.join([f'[{titles.get(key, key)}]', *body]))
    return '\n\n'.join(blocks)


def describe_draft(payload, currency='KRW'):
    """The draft of the run, one line per field."""
    if not isinstance(payload, dict) or not payload:
        return NO_DRAFT
    return '\n'.join(_lines(payload, currency))


def describe_evaluation(result):
    """How the server checked the draft, and the reason the worker gave when the run ended without a verified result."""
    if not isinstance(result, dict) or not result:
        return NOT_EVALUATED
    evaluation = result.get('evaluation')
    if isinstance(evaluation, dict):
        lines = ['평가 결과: ' + ('통과' if evaluation.get('passed') is True else '미통과')]
        if evaluation.get('evaluator'):
            lines.append(f'평가 기준: {evaluation["evaluator"]}')
        checks = evaluation.get('checks') if isinstance(evaluation.get('checks'), dict) else {}
        lines.extend(f'{_CHECK.get(key, key)}: ' + ('통과' if checks[key] is True else '미통과') for key in _ordered(checks, _CHECK_ORDER))
    else:
        lines = [NOT_EVALUATED]
    lines.extend(f'사유: {result[key]}' for key in _REASONS if result.get(key))
    lines.extend(f'{key}: {_inline_value(key, result[key], "KRW")}' for key in sorted(set(result) - _RESULT_PARTS))
    return '\n'.join(lines)


def headline(payload):
    """One line for a list: the verdict of the draft and the start of its summary. Empty when there is no draft."""
    if not isinstance(payload, dict):
        return ''
    summary = str(payload.get('summary') or '')
    if len(summary) > HEADLINE_CHARS:
        summary = summary[:HEADLINE_CHARS] + '…'
    verdict = VERDICT.get(payload.get('verdict'), str(payload.get('verdict') or ''))
    return ' · '.join(part for part in (verdict, summary) if part)
