"""State transitions of a question that can resume a workflow."""

TRANSITIONS = {
    'open': frozenset(('answered', 'withdrawn', 'expired')),
    'answered': frozenset(('consumed', 'withdrawn', 'expired')),
    'withdrawn': frozenset(),
    'expired': frozenset(),
    'consumed': frozenset(),
}


def allowed(current, target):
    return target in TRANSITIONS.get(current, ())
