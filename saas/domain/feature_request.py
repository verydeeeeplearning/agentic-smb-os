import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from saas.domain.errors import DomainError


class FeatureStatus(StrEnum):
    NEW = 'new'
    REVIEWING = 'reviewing'
    PLANNED = 'planned'
    DONE = 'done'
    DECLINED = 'declined'


_TRANSITIONS = {
    FeatureStatus.NEW: {FeatureStatus.REVIEWING, FeatureStatus.DECLINED},
    FeatureStatus.REVIEWING: {FeatureStatus.PLANNED, FeatureStatus.DECLINED},
    FeatureStatus.PLANNED: {FeatureStatus.DONE, FeatureStatus.DECLINED, FeatureStatus.REVIEWING},
    FeatureStatus.DONE: set(),
    FeatureStatus.DECLINED: {FeatureStatus.REVIEWING},
}
_EMAIL = re.compile(r'[a-zA-Z0-9.!#$%&\'*+/=?^_`{|}~-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+')
_PHONE = re.compile(r'(?<!\d)0\d{1,2}[ -]?\d{3,4}[ -]?\d{4}(?!\d)')


def safe_text(text: str) -> str:
    if not isinstance(text, str) or not text.strip():
        raise DomainError('기능 요청의 내용과 이유를 입력하세요.')
    return _PHONE.sub('[연락처]', _EMAIL.sub('[연락처]', text.strip()))[:1600]


@dataclass(frozen=True)
class FeatureSource:
    source_id: int
    public_ref: str
    source_kind: str
    source_ref: str
    store_ref: str
    request_text: str
    reason: str
    observed_at: datetime


@dataclass(frozen=True)
class FeatureRequest:
    id: int
    tenant_id: str
    source: FeatureSource
    status: FeatureStatus


@dataclass(frozen=True)
class FeatureEvent:
    feature_id: int
    previous: FeatureStatus
    status: FeatureStatus
    note: str
    resolved_by: str
    changed_at: datetime


def change_status(current: FeatureRequest, expected: FeatureStatus, target: FeatureStatus,
                  note: str, resolved_by: str, at: datetime) -> FeatureEvent:
    if current.status != expected:
        raise DomainError('기능 요청의 상태가 바뀌었습니다. 화면을 새로고침하고 다시 선택하세요.')
    if target not in _TRANSITIONS[expected]:
        raise DomainError('이 상태로 바꿀 수 없습니다.')
    if target in (FeatureStatus.DONE, FeatureStatus.DECLINED) and not note.strip():
        raise DomainError('이 상태를 선택한 이유를 적으세요.')
    if target is FeatureStatus.DONE and not resolved_by.strip():
        raise DomainError('요청을 해결한 묶음, 단계 종류 또는 도구의 식별자를 적으세요.')
    return FeatureEvent(current.id, expected, target, safe_text(note) if note.strip() else '',
                        safe_text(resolved_by) if resolved_by.strip() else '', at)


def allowed_statuses(current: FeatureStatus) -> tuple[FeatureStatus, ...]:
    return tuple(value for value in FeatureStatus if value in _TRANSITIONS[current])
