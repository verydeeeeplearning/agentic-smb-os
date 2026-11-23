"""Read model for decision sources and the timing of their local notices."""

from dataclasses import dataclass
from datetime import datetime, timedelta
import re
from zoneinfo import ZoneInfo

ALERT_ACTIONS = ('open', 'acknowledge')
APPROVAL_ACTIONS = ('open', 'approve', 'decline', 'withdraw')
SOURCE_ACTIONS = {
    'core.pack_effect': APPROVAL_ACTIONS,
    'replenishment.purchase': (*APPROVAL_ACTIONS, 'reopen'),
    'replenishment.goal_failed': ALERT_ACTIONS,
    'operations.incident': ALERT_ACTIONS,
    'pos.unmapped_product': ALERT_ACTIONS,
    'flow.decision': APPROVAL_ACTIONS,
    'agent.question': ('open', 'answer'),
    'agent.proposal': ('open', 'approve', 'decline'),
}
APPROVALS = frozenset(('core.pack_effect', 'replenishment.purchase', 'flow.decision'))
APPROVAL_STATES = frozenset(('pending', 'approved', 'declined', 'withdrawn', 'expired', 'dispatched', 'confirmed', 'unknown', 'rejected'))
REMINDER_LEAD = timedelta(hours=1)
LATE_DECISION = '기한이 지나 처리하지 않았습니다.'
REOPEN_MONITOR = '다음 재고 확인에서 재료가 여전히 모자라면 새 결정 카드가 옵니다.'


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _id(value):
    return type(value) is int and value > 0


def _won(value):
    return isinstance(value, str) and re.fullmatch(r'0|[1-9][0-9]{0,18}', value) and int(value) <= 9223372036854775807


def _timestamp(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError('Decision dates must include a time zone.')
    return value


@dataclass(frozen=True)
class DecisionLine:
    item: str
    quantity: str
    unit_price_minor: str
    amount_minor: str

    def __post_init__(self):
        if not (_text(self.item) and _text(self.quantity) and _won(self.unit_price_minor) and _won(self.amount_minor)):
            raise ValueError('Invalid decision line.')


@dataclass(frozen=True)
class DecisionCard:
    kind: str
    source_ref: str
    record_id: int
    store_id: int
    timezone: str
    question: str
    reason: str
    impact: str
    amount_minor: str | None
    lines: tuple[DecisionLine, ...]
    evidence: tuple[str, ...]
    opened_at: datetime
    expires_at: datetime | None
    expiry_text: str
    actions: tuple[str, ...]
    status: str
    decided_by_id: int | None = None
    decided_at: datetime | None = None
    decider_name: str = ''
    document_author_name: str = ''

    def __post_init__(self):
        if not _text(self.kind) or self.kind not in SOURCE_ACTIONS or not _text(self.source_ref):
            raise ValueError('Invalid decision source.')
        if not (_id(self.record_id) and _id(self.store_id) and _text(self.question)):
            raise ValueError('Decision card requires a record, business location and question.')
        if not all(isinstance(text, str) for text in
                   (self.reason, self.impact, self.expiry_text, self.decider_name, self.document_author_name)):
            raise ValueError('Invalid decision text.')
        if not isinstance(self.evidence, tuple) or not all(_text(ref) for ref in self.evidence):
            raise ValueError('Decision evidence must contain references.')
        if not isinstance(self.lines, tuple) or not all(isinstance(line, DecisionLine) for line in self.lines):
            raise ValueError('Invalid decision lines.')
        self._validate_state()
        if not _text(self.timezone):
            raise ValueError('Decision card requires a business time zone.')
        local_date(self.opened_at, self.timezone)
        if self.decided_by_id is not None and not _id(self.decided_by_id):
            raise ValueError('Invalid deciding user.')
        if self.decided_at is not None:
            _timestamp(self.decided_at)

    def _validate_state(self):
        if (not isinstance(self.actions, tuple) or not self.actions
                or any(action not in SOURCE_ACTIONS[self.kind] for action in self.actions)):
            raise ValueError('Action is not available for this decision source.')
        if not _text(self.status):
            raise ValueError('Invalid decision state.')
        if self.kind in APPROVALS:
            _timestamp(self.expires_at)
            if not _won(self.amount_minor) or self.status not in APPROVAL_STATES or not _text(self.expiry_text):
                raise ValueError('Approval requires a won amount, state and expiry text.')
        elif self.kind in ('agent.question', 'agent.proposal'):
            _timestamp(self.expires_at)
            if self.amount_minor is not None or self.lines or self.status not in ('pending', 'expired') or not _text(self.expiry_text):
                raise ValueError('A question or proposal requires a state and expiry text.')
        elif self.expires_at is not None or self.amount_minor is not None or self.lines or self.status not in ('open', 'closed'):
            raise ValueError('Invalid alert state.')


def local_date(value, timezone):
    return _timestamp(value).astimezone(ZoneInfo(timezone)).date()


def notice_change(card, now, *, exists=False, reminded=False, expiry_notified=False):
    """An expired approval is announced only after its native workflow records expiry."""
    if card is None or card.status not in ('pending', 'open'):
        if card and card.kind == 'replenishment.purchase' and card.status == 'expired':
            return None if expiry_notified else 'expire'
        return 'close' if exists else None
    if card.expires_at is not None and now >= card.expires_at:
        return None
    if not exists:
        return 'create'
    if card.kind == 'replenishment.purchase' and not reminded and card.expires_at - now <= REMINDER_LEAD:
        return 'remind'
    return None


def next_notice_times(cards, now):
    deadlines = [card.expires_at for card in cards
                 if card.kind == 'replenishment.purchase' and card.status == 'pending' and card.expires_at > now]
    reminders = [due - REMINDER_LEAD for due in deadlines if due - REMINDER_LEAD > now]
    return sorted({min(times) for times in (reminders, deadlines) if times})
