"""Server-side handlers of the tool packs that run on the generic pack runtime.

A pack declares its tools and evaluator by name in ``tool_packs/<pack id>.json``. The code behind each name lives here,
in five tables: the subject check of a run, the read tools, the draft tool, the evaluator and the send tool. The runtime
never runs a name that is not both declared by the pack and present in these tables. The send tool is not run by the Agent:
its handler only says what an approved draft would send and to whom, and the approval layer sends nothing without the owner.
A sixth, optional table gives the names a screen shows for the records a subject refers to; it decides nothing.
"""

from .control_record import ControlError

READ_HANDLERS, DRAFT_HANDLERS, EVALUATORS, SUBJECT_CHECKS, SEND_HANDLERS = {}, {}, {}, {}, {}


def _register(table, key):
    def decorate(function):
        if key in table:
            raise ValueError('Pack handler already registered: ' + key)
        table[key] = function
        return function
    return decorate


def read_handler(key):
    return _register(READ_HANDLERS, key)


def draft_handler(key):
    return _register(DRAFT_HANDLERS, key)


def evaluator(key):
    return _register(EVALUATORS, key)


def subject_check(pack_id):
    return _register(SUBJECT_CHECKS, pack_id)


SUBJECT_NAMES = {}  # optional, per pack: (env, store, subject) -> {subject field: the name of the record it refers to}


def subject_names(pack_id):
    return _register(SUBJECT_NAMES, pack_id)


def names_of_subject(env, pack_id, store, subject):
    """The names a screen shows instead of the references of a subject. A pack that registered nothing names nothing."""
    describe = SUBJECT_NAMES.get(pack_id)
    return describe(env, store, subject) if describe and isinstance(subject, dict) else {}


def send_handler(key):
    return _register(SEND_HANDLERS, key)


def handler(table, key):
    function = table.get(key)
    if function is None:
        raise ControlError('pack_handler_missing', 500)
    return function
