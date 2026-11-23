"""Server-side handlers of the POS sales pack, which runs on the generic pack runtime.

The pack reads a fixed policy and the stored reconciliation of one business day, and drafts one close note. The note
repeats the reconciliation; only its summary is free text. The pack declares no send tool, so nothing leaves the
database and the approval layer has nothing to ask the owner.
"""

from odoo.addons.agentic_smb.api import decision_protocol as protocol
from odoo.addons.agentic_smb.api.records import ControlError
from odoo.addons.agentic_smb.api.registries import draft_handler, evaluator, read_handler, subject_check, subject_names
from odoo.addons.agentic_smb.api.records import LIMITS

from .. import pos_sales_rules as rules
from .pos_sales import RECONCILE, checked

PACK = 'pos.sales'
POLICY, RECONCILIATION, DRAFT = 'read_pos_sales_policy', 'read_pos_sales_reconciliation', 'draft_pos_sales_close_note'
POLICY_REF = 'pos-sales-policy@1'
SUMMARY_LIMIT = LIMITS['note.summary_max_chars']
# A run freezes only the first differences, within these two limits, because the worker sends the frozen facts to the
# model and refuses an input above 8000 bytes. The stored reconciliation keeps all of them.
DIFFERENCE_SAMPLE, DIFFERENCE_BYTES = LIMITS['note.difference_sample'], 2000


def connection_of(env, reference):
    return env['smb.provider.connection'].sudo().search([('public_id', '=', reference)], limit=1)


def subject_of(env, run):
    return connection_of(env, run.subject['connection_ref']), rules.parse_day(run.subject['business_date'])


@subject_check(PACK)
def pos_sales_subject(env, store, subject):
    connection = connection_of(env, subject['connection_ref'])
    if not connection or connection.store_id != store:
        raise ControlError('subject_unavailable', 404)
    checked(rules.parse_day, subject['business_date'])


@subject_names(PACK)
def pos_sales_subject_names(env, store, subject):
    """The connection of a run or a schedule by its name. Only a connection of the same store is named."""
    connection = connection_of(env, subject.get('connection_ref'))
    return {'connection_ref': connection.name} if connection and connection.store_id == store else {}


@read_handler(POLICY)
def read_policy(env, run):
    connection, _day = subject_of(env, run)
    return {'evidence_ref': POLICY_REF, 'currency': 'KRW', 'coverage': 'provider_orders_created_on_one_business_day',
            'timezone': connection.store_id.timezone, 'draft_only': True, 'summary_max_chars': SUMMARY_LIMIT,
            'difference_sample': DIFFERENCE_SAMPLE,
            'boundary': {'invoice_created': False, 'accounting_posted': False, 'automatic_reversal': False, 'message_sent': False}}


@read_handler(RECONCILIATION)
def read_reconciliation(env, run):
    connection, day = subject_of(env, run)
    job = env[RECONCILE].sudo().search([('connection_id', '=', connection.id), ('business_date', '=', day)], order='id desc', limit=1)
    if not job:
        raise ControlError('reconciliation_required', 409)
    if connection._pos_reconcile_scope(day)[2] != job.scope_manifest_hash:
        raise ControlError('reconciliation_stale', 409)
    result = job.result
    return {'evidence_ref': job.public_id, 'reconcile_ref': job.public_id, 'connection_ref': connection.public_id,
            'business_date': run.subject['business_date'], 'timezone': job.timezone, 'source_mode': connection.mode,
            'is_match': result['is_match'] is True, 'source_complete': job.source_complete, 'order_count': job.order_count,
            'provider': dict(result['provider']), 'odoo': dict(result['odoo']), 'unprojected_minor': result['unprojected_minor'],
            'difference_codes': sorted(set(result['difference_codes'])), 'difference_count': result['difference_count'],
            'differences': rules.sample(result['differences'], DIFFERENCE_SAMPLE, DIFFERENCE_BYTES),
            'scope_manifest_hash': job.scope_manifest_hash}


@draft_handler(DRAFT)
def draft_close_note(env, run, payload):
    facts = run.facts or {}
    if getattr(run, 'decision_protocol', protocol.LEGACY) == protocol.CURRENT:
        payload = {**payload, **rules.close_note(facts[POLICY], facts[RECONCILIATION])}
    return checked(rules.check_close_note, payload, facts[POLICY], facts[RECONCILIATION])


@evaluator('pos_sales_close_note_matches_reconcile@1')
def close_note_matches(env, run):
    facts, draft = run.facts or {}, run.draft_id
    reads_present = {POLICY, RECONCILIATION} <= set(facts)
    checks = {'reads_present': reads_present, 'draft_exists': bool(draft), 'reconciliation_unchanged': False, 'note_matches': False}
    if reads_present:
        connection, day = subject_of(env, run)
        frozen = facts[RECONCILIATION]
        # The compared orders and sales orders are read again: a note about documents that changed since is not verified.
        checks['reconciliation_unchanged'] = connection._pos_reconcile_scope(day)[2] == frozen['scope_manifest_hash']
        if draft:
            checks['note_matches'] = all(draft.payload.get(key) == value
                                         for key, value in rules.close_note(facts[POLICY], frozen).items())
    return {'passed': all(checks.values()), 'checks': checks}
