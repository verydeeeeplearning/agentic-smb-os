from dataclasses import dataclass
from datetime import timedelta

PURPOSES = ('import_mapping', 'value_interpretation', 'workflow_chat', 'ops_chat')
MAX_INPUT_BYTES = 8000
MAX_CALLS = 2
CALL_CAP_MICRO_USD = 1500
REQUEST_CAP_MICRO_USD = MAX_CALLS * CALL_CAP_MICRO_USD
FRESHNESS = timedelta(minutes=15)
REQUEST_LIFETIME = timedelta(hours=2)

TRANSITIONS = {
    'queued': frozenset(('running', 'cancelled', 'expired')),
    'running': frozenset(('proposed', 'failed', 'refused', 'cancelled', 'expired')),
    'proposed': frozenset(('applied', 'cancelled', 'expired')),
}
STATES = tuple(TRANSITIONS) + ('applied', 'failed', 'refused', 'cancelled', 'expired')
CALL_STATES = ('held', 'settled', 'unknown', 'refused')


def call_limit(purpose):
    return 3 if purpose == 'ops_chat' else MAX_CALLS


def remaining(cap, used, held, queued, queued_ops=0):
    return max(0, cap - used - held - queued * REQUEST_CAP_MICRO_USD - queued_ops * CALL_CAP_MICRO_USD)


@dataclass(frozen=True)
class BuildPurpose:
    module: str
    validate: object
    apply: object


_HANDLERS: dict[str, BuildPurpose] = {}


def register_build_purpose(purpose, module, validate, apply):
    if purpose not in PURPOSES or not module or not callable(validate) or not callable(apply):
        raise ValueError('invalid build purpose')
    item = BuildPurpose(module, validate, apply)
    if purpose in _HANDLERS and _HANDLERS[purpose] != item:
        raise ValueError(f'build purpose {purpose} already registered')
    _HANDLERS[purpose] = item


def build_purpose(name, modules):
    entry = _HANDLERS.get(name)
    return entry if entry and entry.module in modules else None
