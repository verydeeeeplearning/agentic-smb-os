"""What the store owner reads when the server refuses a decision about an effect request.

The server refuses with a short English code. The screen turns the code into a Korean sentence and keeps the code in
parentheses, so the owner knows what to do and the support team knows what happened. The screens never decide anything:
every refusal comes from the server rule, and this file only words it.

This file has no Odoo import. ``NOT_SHOWN`` lists the codes of paths that no screen reaches (the executor, the receipts),
so a test can tell a code that was forgotten from a code that is left out on purpose."""

ERROR_TEXT = {
    'effect_transition_invalid': '이미 처리되었거나 지금은 할 수 없는 요청입니다. 화면을 새로 고쳐 상태를 확인하세요.',
    'invalid_reason': '이유를 1자 이상 256자 이하로 적어 주세요.',
    'delegation_required': '이 위임은 지금 쓸 수 없습니다. 철회되었거나 유효 기간이 아닙니다.',
    'delegation_scope': '이 위임이 허용한 도구나 상대에 이 요청이 들어 있지 않습니다.',
    'delegation_limit': '요청 금액이 이 위임의 한도를 넘습니다.',
    'delegation_store_mismatch': '다른 사업장의 위임은 고를 수 없습니다.',
    'grantor_permission_revoked': '위임을 만든 사람이 더 이상 이 사업장의 관리자가 아닙니다. 새 위임을 만들어 주세요.',
    'budget_exhausted': '위임에 연결된 예산이 부족합니다.',
    'role_forbidden': '이 작업은 사업장 관리자만 할 수 있습니다.',
    'store_unavailable': '사업장을 쓸 수 없거나 이 사업장의 구성원이 아닙니다.',
    'invalid_delegation': '위임 내용이 올바르지 않습니다. 도구, 상대, 한도, 기간(1시간에서 720시간)을 확인하세요.',
    'invalid_budget': '예산 이름과 한도를 확인하세요. 이름은 100자 이하이고 통화는 원(KRW)만 쓸 수 있습니다.',
    'invalid_amount': '금액은 숫자(원)로 적어 주세요. 예산 한도는 0보다 커야 합니다.',
    'invalid_identifier': '입력한 이름이나 번호의 형식이 올바르지 않습니다.',
    'record_reference_internal': '이 기록의 번호는 시스템에서 정합니다.',
    'idempotency_conflict': '같은 요청이 다른 내용으로 이미 처리되었습니다. 창을 닫고 다시 시도하세요.',
    'live_effects_off': '외부 효과가 꺼져 있어 지금은 처리할 수 없습니다.',
    'published_asset_required': '사용 중인 업무 흐름에서 나온 요청만 처리할 수 있습니다.',
    'requester_function_missing': '이 사업장에서 업무에 필요한 역할을 받은 뒤 다시 시작하세요.',
    'requester_function_revoked': '맡긴 사람의 업무 권한을 다시 확인해 주세요.',
    'decider_function_missing': '이 사업장에서 이 결정을 할 수 있는 역할을 받은 사람이 처리해야 합니다.',
    'tool_function_undeclared': '이 도구에 필요한 업무 역할이 등록되지 않았습니다.',
}

NOT_SHOWN = frozenset({
    'effect_not_approved', 'effect_payload_changed', 'evidence_scope', 'evidence_signature', 'evidence_without_authorization',
    'invalid_evidence', 'invalid_send', 'pack_has_no_send_tool', 'run_not_verified',  # the executor, the receipts and the proposal
    'revision_conflict',  # the revoke button
    'server_secret_unavailable', 'synthetic_provider_unconfigured',  # the server is not configured
})

UNKNOWN = '처리하지 못했습니다.'
EXPIRED = '요청의 기한이 지나 만료되었습니다. 승인하지 않았습니다.'


def explain(code):
    """The sentence for a refusal code, followed by the code in parentheses."""
    if not isinstance(code, str) or not code:
        return UNKNOWN
    return f'{ERROR_TEXT.get(code, UNKNOWN)} ({code})'
