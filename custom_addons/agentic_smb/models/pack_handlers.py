"""Server-side handlers of the tool packs that run on the generic pack runtime.

A pack declares its tools and evaluator by name in ``tool_packs/<pack id>.json``. The code behind each name lives here,
in five tables: the subject check of a run, the read tools, the draft tool, the evaluator and the send tool. The runtime
never runs a name that is not both declared by the pack and present in these tables. The send tool is not run by the Agent:
its handler only says what an approved draft would send and to whom, and the approval layer sends nothing without the owner.
A sixth, optional table gives the names a screen shows for the records a subject refers to; it decides nothing.

This file also holds the handlers of the sales and settlement pack. They read only what the synthetic POS reconciliation
already stored, and the draft they produce is a record: no journal entry, payment or message is created.
"""

from .control_record import ControlError
from .pos_record import BOUNDARY as POS_BOUNDARY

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


# --- sales and settlement -------------------------------------------------------------------------------------------

SETTLEMENT = 'sales.settlement'
POLICY, RECONCILIATION, DRAFT = 'read_settlement_policy', 'read_settlement_reconciliation', 'draft_settlement_note'
SEND, MAILBOX = 'send_settlement_note', 'settlement-mailbox'
POLICY_REF = 'settlement-policy@1'
SUMMARY_LIMIT = 600
NOTE_FIELDS = frozenset({'verdict', 'summary', 'difference_codes', 'captured_minor', 'refunded_minor', 'net_minor', 'evidence_refs'})


def connection_of(env, run):
    return env['smb.connector.connection'].sudo().search([('public_id', '=', run.subject['connection_ref'])], limit=1)


def latest_job(env, connection):
    return env['smb.reconcile.job'].sudo().search([('connection_id', '=', connection.id)], order='id desc', limit=1)


@subject_check(SETTLEMENT)
def settlement_subject(env, store, subject):
    connection = env['smb.connector.connection'].sudo().search([('public_id', '=', subject['connection_ref'])], limit=1)
    if not connection or connection.store_id != store or connection.status != 'active':
        raise ControlError('subject_unavailable', 404)


@read_handler(POLICY)
def read_policy(env, run):
    return {'evidence_ref': POLICY_REF, 'currency': 'KRW', 'coverage': 'received_events_only', 'draft_only': True,
            'summary_max_chars': SUMMARY_LIMIT, 'boundary': dict(POS_BOUNDARY)}


@read_handler(RECONCILIATION)
def read_reconciliation(env, run):
    connection = connection_of(env, run)
    job = latest_job(env, connection)
    if not job:
        raise ControlError('reconciliation_required', 409)
    result = job.result
    return {'evidence_ref': job.public_id, 'reconcile_job_ref': job.public_id, 'connection_ref': connection.public_id,
            'is_match': result['is_match'] is True, 'source_expected': dict(result['source_expected']),
            'projection_actual': dict(result['projection_actual']), 'difference_codes': sorted(set(result['difference_codes'])),
            'difference_count': result['difference_count'], 'unresolved_event_count': result['unresolved_event_count'],
            'pending_event_count': result['pending_event_count'], 'quarantined_event_count': result['quarantined_event_count'],
            'coverage': result['coverage'], 'scope_manifest_hash': job.scope_manifest_hash}


def expected_note(facts):
    """What a note must say, computed from the frozen facts alone."""
    reconciliation, policy = facts[RECONCILIATION], facts[POLICY]
    totals = reconciliation['source_expected']
    return {'verdict': 'matched' if reconciliation['is_match'] else 'needs_review',
            'difference_codes': list(reconciliation['difference_codes']), 'captured_minor': totals['captured_minor'],
            'refunded_minor': totals['refunded_minor'], 'net_minor': totals['net_minor'],
            'evidence_refs': [policy['evidence_ref'], reconciliation['evidence_ref']]}


@draft_handler(DRAFT)
def draft_note(env, run, payload):
    if not isinstance(payload, dict) or set(payload) != NOTE_FIELDS:
        raise ControlError('draft_payload_invalid', 422)
    summary = payload['summary']
    if not isinstance(summary, str) or not 1 <= len(summary.strip()) <= SUMMARY_LIMIT:
        raise ControlError('draft_payload_invalid', 422)
    expected = expected_note(run.facts or {})
    if any(payload[key] != value or type(payload[key]) is not type(value) for key, value in expected.items()):
        raise ControlError('draft_disagrees_with_facts', 422)
    return dict(payload, summary=summary.strip())


@evaluator('settlement_note_matches_reconcile@1')
def settlement_note_matches(env, run):
    facts, draft = run.facts or {}, run.draft_id
    reads_present = {POLICY, RECONCILIATION} <= set(facts)
    checks = {'reads_present': reads_present, 'draft_exists': bool(draft), 'reconciliation_unchanged': False, 'note_matches': False}
    if reads_present:
        latest = latest_job(env, connection_of(env, run))
        frozen = facts[RECONCILIATION]
        checks['reconciliation_unchanged'] = bool(latest) and (latest.public_id, latest.scope_manifest_hash) == (frozen['evidence_ref'], frozen['scope_manifest_hash'])
        if draft:
            payload = draft.payload
            checks['note_matches'] = all(payload.get(key) == value for key, value in expected_note(facts).items())
    return {'passed': all(checks.values()), 'checks': checks}


@send_handler(SEND)
def send_note(env, draft):
    """What an approved settlement note sends. It is computed from the draft alone, so the approval and the send cannot differ."""
    note = draft.payload
    return {'counterparty_ref': MAILBOX, 'amount_minor': '0', 'currency': 'KRW',
            'message': {'kind': 'settlement_note', 'connection_ref': draft.sudo().run_id.subject['connection_ref'],
                        **{key: note[key] for key in sorted(NOTE_FIELDS)}}}
