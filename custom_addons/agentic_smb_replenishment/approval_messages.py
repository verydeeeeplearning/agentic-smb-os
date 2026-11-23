"""What the store owner and the staff read when the server refuses a decision about a purchase approval.

The server refuses with a short English code. The screens turn the code into a Korean sentence and keep the code in
parentheses, so the owner knows what to do and the support team knows what happened. The screens never decide anything:
every refusal comes from a server rule, and this file only words it.

This file has no Odoo import."""

ERROR_TEXT = {
    'approval_not_pending': '이미 결정했거나 기한이 지난 요청입니다. 화면을 새로 고쳐 상태를 확인하세요.',
    'approval_expired': '승인 기한이 지나 요청이 만료되었습니다. 승인하지 않았고, 발주 초안은 취소됩니다.',
    'approval_changed': '발주 초안이 요청한 뒤에 바뀌었거나 취소되어 승인할 수 없습니다. 이 요청을 거절하고, 필요하면 재고 목표를 새로 맡기세요.',
    'approval_no_longer_needed': '현재 재고가 목표 이상이어서 이 발주는 더 필요하지 않습니다. 이 요청을 거절하세요.',
    'invalid_approval_reason': '이유를 1자 이상 256자 이하로 적어 주세요.',
    'replenishment_owner_required': '이 요청은 재고 목표를 맡긴 점주만 결정할 수 있습니다.',
    'replenishment_authorization_revoked': '재고 목표의 실행 위임이 철회되어 승인할 수 없습니다. 이 요청을 거절하세요.',
    'replenishment_deadline_passed': '재고 목표의 완료 기한이 지나 승인할 수 없습니다. 이 요청을 거절하세요.',
    'replenishment_task_terminal': '재고 목표가 이미 끝나 승인할 수 없습니다.',
    'monitor_authorization_revoked': '상시 재고 감시가 꺼져 있어 승인할 수 없습니다. 감시를 다시 켠 뒤 승인하세요.',
    'native_purchase_confirmation_required': 'Odoo가 발주를 확정하지 못해 승인하지 않았습니다. 발주 초안을 확인하세요.',
    'replenishment_approval_required': '이 발주는 점주가 승인해야 확정할 수 있습니다. 재고 보충의 발주 승인 화면에서 요청을 확인하세요.',
    'replenishment_goal_locked': '재고 목표의 발주 초안은 목표를 맡긴 점주만 만들 수 있고, 초안과 목표의 연결은 바꿀 수 없습니다.',
    'replenishment_approved_amount_changed': '승인한 발주 금액을 넘도록 품목 수량이나 단가를 바꿀 수 없습니다.',
    'decision_delegate_required': '이 결정을 처리할 위임이 없습니다.',
    'decision_delegate_grantee': '이 사업장의 관리 권한이 없어 대신 결정할 수 없습니다.',
    'decision_delegate_period': '대신 결정할 수 있는 기간이 아닙니다.',
    'decision_delegate_limit': '발주 금액이 건별 위임 한도를 넘습니다.',
    'decision_day_limit': '이 발주를 더하면 하루 위임 한도를 넘습니다.',
    'decision_delegate_grantor_revoked': '위임한 대표의 권한이 끝났습니다.',
    'role_forbidden': '이 작업은 사업장 관리자만 할 수 있습니다.',
    'decider_function_missing': '이 사업장의 구매·발주 역할이 있어야 결정할 수 있습니다.',
    'store_unavailable': '사업장을 쓸 수 없거나 이 사업장의 구성원이 아닙니다.',
}

UNKNOWN = '처리하지 못했습니다.'


def explain(code):
    """The sentence for a refusal code, followed by the code in parentheses."""
    if not isinstance(code, str) or not code:
        return UNKNOWN
    return f'{ERROR_TEXT.get(code, UNKNOWN)} ({code})'
