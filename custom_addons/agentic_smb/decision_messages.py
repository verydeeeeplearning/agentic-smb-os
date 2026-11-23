"""Messages for decision validation and permission errors."""

MESSAGES = {
    'role_forbidden': '대표만 결정 권한을 위임하거나 위임을 끝낼 수 있습니다.',
    'decision_scope_required': '발주 건별 또는 하루 합계 중 금액 기준을 선택하세요.',
    'invalid_amount': '한도를 0원 이상의 정수로 입력하세요.',
    'decision_delegate_period': '시작과 끝을 확인하세요. 위임은 최대 366일 동안 유효합니다.',
    'decision_delegate_grantee': '이 사업장을 관리하는 직원에게 위임할 수 있습니다.',
    'decision_delegate_required': '이 결정을 처리할 위임이 없습니다.',
    'decision_delegate_limit': '이 발주를 승인하면 위임받은 금액을 넘습니다.',
    'decision_delegate_grantor_revoked': '위임한 대표의 권한이 끝났습니다.',
    'decision_source_not_delegable': '이 종류의 결정은 위임할 수 없습니다.',
    'revision_conflict': '위임 내용이 바뀌었습니다. 화면을 새로 고친 뒤 다시 시도하세요.',
    'idempotency_conflict': '위임 내용이 바뀌었습니다. 입력 창을 다시 열어 주세요.',
}
