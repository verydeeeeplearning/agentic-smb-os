"""The life of an effect request and the only table that says which change may follow which.

An effect request is one draft of a tool pack that the store owner may let go outside the database. It first waits for the
owner (pending), then is approved or turned down. Only an approved request may be authorized for sending (dispatched). A sent
request ends as confirmed or rejected, or waits as unknown while nobody can say whether the provider acted.

This file has no Odoo import. The model, the routes and the tests all read the same table, so a change that is not in the table
cannot happen anywhere.
"""

PENDING, APPROVED, DECLINED, WITHDRAWN, EXPIRED = 'pending', 'approved', 'declined', 'withdrawn', 'expired'
DISPATCHED, UNKNOWN, CONFIRMED, REJECTED = 'dispatched', 'unknown', 'confirmed', 'rejected'
INITIAL = PENDING

# The label of each state in the database selection, in the order of the table.
SELECTION = (
    (PENDING, '승인 대기'), (APPROVED, '승인됨'), (DECLINED, '거절됨'), (WITHDRAWN, '철회됨'), (EXPIRED, '기한 만료'),
    (DISPATCHED, '전송 인가'), (UNKNOWN, '결과 불명'), (CONFIRMED, '효과 확인'), (REJECTED, '미실행 확정'),
)
STATES = tuple(key for key, _label in SELECTION)

TRANSITIONS = {
    PENDING: {'approve': APPROVED, 'decline': DECLINED, 'withdraw': WITHDRAWN, 'expire': EXPIRED},
    APPROVED: {'authorize': DISPATCHED, 'withdraw': WITHDRAWN, 'expire': EXPIRED},
    DISPATCHED: {'lose': UNKNOWN, 'confirm': CONFIRMED, 'refuse': REJECTED},
    UNKNOWN: {'confirm': CONFIRMED, 'refuse': REJECTED},
    DECLINED: {}, WITHDRAWN: {}, EXPIRED: {}, CONFIRMED: {}, REJECTED: {},
}
EVENTS = tuple(sorted({event for row in TRANSITIONS.values() for event in row}))
TERMINAL = frozenset(state for state, row in TRANSITIONS.items() if not row)


class EffectStateError(ValueError):
    code = 'effect_transition_invalid'

    def __init__(self, state, event):
        super().__init__(f'{self.code}: {event} is not possible from {state}')


def can(state, event):
    return event in TRANSITIONS.get(state, {})


def next_state(state, event):
    try:
        return TRANSITIONS[state][event]
    except (KeyError, TypeError):
        raise EffectStateError(state, event) from None
