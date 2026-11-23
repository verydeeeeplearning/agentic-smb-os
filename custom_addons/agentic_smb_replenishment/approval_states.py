"""The life of a purchase approval and the only table that says which change may follow which.

A customer purchase approval is one request to the store owner: the Agent drafted a purchase and may not confirm it. The request
first waits for the owner (pending). The owner approves it, turns it down or withdraws it, or nobody decides before the deadline
(expired). An approved request ends as confirmed once the server has checked the facts again and confirmed the purchase.

This file has no Odoo import. The model, the routes and the tests all read the same table, so a change that is not in the table
cannot happen anywhere.
"""

PENDING, APPROVED, DECLINED, WITHDRAWN, EXPIRED, CONFIRMED = 'pending', 'approved', 'declined', 'withdrawn', 'expired', 'confirmed'
INITIAL = PENDING

# The label of each state in the database selection, in the order of the table.
SELECTION = (
    (PENDING, '승인 대기'), (APPROVED, '승인됨'), (CONFIRMED, '발주 확정'),
    (DECLINED, '거절됨'), (WITHDRAWN, '철회됨'), (EXPIRED, '기한 만료'),
)
STATES = tuple(key for key, _label in SELECTION)

TRANSITIONS = {
    PENDING: {'approve': APPROVED, 'auto_approve': APPROVED, 'decline': DECLINED, 'withdraw': WITHDRAWN, 'expire': EXPIRED},
    APPROVED: {'confirm': CONFIRMED},
    DECLINED: {}, WITHDRAWN: {}, EXPIRED: {}, CONFIRMED: {},
}
EVENTS = tuple(sorted({event for row in TRANSITIONS.values() for event in row}))
TERMINAL = frozenset(state for state, row in TRANSITIONS.items() if not row)


class ApprovalStateError(ValueError):
    code = 'approval_transition_invalid'

    def __init__(self, state, event):
        super().__init__(f'{self.code}: {event} is not possible from {state}')


def can(state, event):
    return event in TRANSITIONS.get(state, {})


def next_state(state, event):
    try:
        return TRANSITIONS[state][event]
    except (KeyError, TypeError):
        raise ApprovalStateError(state, event) from None
