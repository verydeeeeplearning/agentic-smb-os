"""State transitions of a workflow decision."""

TRANSITIONS = {
    'open': frozenset(('approved', 'auto_approved', 'declined', 'withdrawn', 'expired')),
    'approved': frozenset(('executed', 'withdrawn', 'expired')),
    'auto_approved': frozenset(('executed', 'withdrawn', 'expired')),
    'declined': frozenset(),
    'withdrawn': frozenset(),
    'expired': frozenset(),
    'executed': frozenset(),
}


def allowed(current, target):
    return target in TRANSITIONS.get(current, ())
