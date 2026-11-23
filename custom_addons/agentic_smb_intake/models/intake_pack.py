from uuid import uuid4

from odoo import fields, models
from odoo.exceptions import AccessError

from odoo.addons.agentic_smb.api.records import ControlError, atomic, canonical, digest, now
from odoo.addons.agentic_smb.api.registries import (
    check_pack_admission, draft_handler, enabled_packs, evaluator, pack_template as template, read_handler, subject_check,
)

from ..intake_rules import redact
from .intake import _sales

PACK = 'intake.paste'
READ = 'read_intake_candidates'
DRAFT = 'draft_intake_matching'


def _batch(env, store, subject):
    candidate = env['smb.intake.batch'].sudo().search([('public_id', '=', subject['batch_ref']),
        ('store_id', '=', store.id), ('status', '=', 'waiting'), ('expires_at', '>', now(env))], limit=1)
    if not candidate:
        raise ControlError('subject_unavailable', 404)
    return candidate


@subject_check(PACK)
def intake_subject(env, store, subject):
    _batch(env, store, subject)


@read_handler(READ)
def intake_candidates(env, run):
    batch = _batch(env, run.store_id, run.subject)
    owner = batch.with_user(batch.owner_id).with_context(allowed_company_ids=[batch.company_id.id])
    _sales(owner.env, owner.store_id)
    rows = [{'line': line.position, 'item': line.masked_item, 'unit': line.unit_text or '', 'qty': line.requested_qty}
            for line in batch.line_ids if line.status != 'resolved']
    products = owner.env['product.product'].search([('active', '=', True), ('sale_ok', '=', True),
        ('company_id', 'in', (False, batch.company_id.id))], limit=30, order='id')
    choices = [{'id': product.id, 'name': redact(product.name)[:60],
                'code': redact(product.default_code or '')[:32]} for product in products]
    facts = {'rows': rows, 'products': choices, 'input_hash': batch.text_hash}
    while choices and len(canonical(facts).encode()) > 6000:
        choices.pop()
    if len(canonical(facts).encode()) > 6000:
        raise ControlError('intake_model_input_too_long', 422)
    return facts


@draft_handler(DRAFT)
def draft_intake_matching(env, run, payload):
    batch = _batch(env, run.store_id, run.subject)
    batch._lock()
    facts = (run.facts or {}).get(READ)
    matches = payload.get('matches') if isinstance(payload, dict) else None
    if (not facts or not isinstance(matches, list) or len(matches) > len(facts['rows'])
            or any(not isinstance(item, dict) or set(item) != {'line', 'product_id'} or type(item['line']) is not int
                   or (item['product_id'] is not None and type(item['product_id']) is not int) for item in matches)):
        raise ControlError('draft_invalid', 422)
    positions = {row['line'] for row in facts['rows']}
    if len(set(item['line'] for item in matches)) != len(matches) or any(item['line'] not in positions for item in matches):
        raise ControlError('draft_invalid', 422)
    allowed = {row['id'] for row in facts['products']}
    lines = {line.position: line for line in batch.line_ids if line.status != 'resolved'}
    proposed = []
    owner = batch.with_user(batch.owner_id).with_context(allowed_company_ids=[batch.company_id.id])
    _sales(owner.env, owner.store_id)
    for item in matches:
        line = lines.get(item['line'])
        product_id = item['product_id']
        if not line or product_id not in allowed:
            continue
        product = owner.env['product.product'].browse(product_id).exists()
        if not product or not product.has_access('read') or not product.active or not product.sale_ok:
            continue
        if product.company_id and product.company_id != batch.company_id:
            continue
        try:
            proposal = env['smb.rule.alias']._propose(batch.store_id.with_env(env), {'source_kind': 'intake_product',
                'match_kind': 'text', 'raw_term': line.masked_item, 'product_id': product_id},
                digest([run.public_id, line.position]), via='agent', question_ref=(line.question_id or batch.question_id).public_id or None)
        except (AccessError, ControlError):
            continue
        line._set({'proposal_id': proposal.id, 'status': 'proposed'})
        proposed.append({'line': line.position, 'rule_ref': proposal.public_id})
    return {'proposals': proposed, 'question_ref': batch.question_id.public_id or None,
            'question_refs': batch.line_ids.question_id.mapped('public_id')}


@evaluator('intake_matching@1')
def intake_matches(env, run):
    batch = _batch(env, run.store_id, run.subject)
    facts = (run.facts or {}).get(READ)
    passed = bool(facts and run.draft_id and facts['input_hash'] == batch.text_hash and not batch.sale_id)
    return {'passed': passed, 'checks': {'batch_unchanged': passed}}


class IntakePackBatch(models.Model):
    _inherit = 'smb.intake.batch'

    pack_run_id = fields.Many2one('smb.pack.run', readonly=True, ondelete='restrict', check_company=True)

    @atomic
    def _resolve(self):
        batch = super()._resolve()
        if batch.status == 'waiting' and not batch.pack_run_id and enabled_packs(self.env).has(PACK):
            batch._queue_matching()
        return batch

    def _queue_matching(self):
        actor = self.store_id.sudo().member_ids.filtered(lambda user: user.active and user.has_group(
            'agentic_smb.group_smb_manager') and self.company_id in user.company_ids)[:1]
        if not actor:
            return
        builder = self.with_user(actor).with_context(allowed_company_ids=[self.company_id.id]).env
        graph = template(PACK)
        definition = builder['smb.agent.definition'].search([('store_id', '=', self.store_id.id),
            ('current_revision_id.definition_hash', '=', digest(graph)), ('name', '=', '붙여넣기 연결 제안')], limit=1)
        if not definition:
            definition = builder['smb.agent.definition']._new(self.store_id, '붙여넣기 연결 제안', graph, str(uuid4()))
        version = definition._compile()._candidate()
        runs = builder['smb.pack.run']
        pack, store = runs._checked_subject(version, {'batch_ref': self.public_id})
        check_pack_admission(builder, self.owner_id, store, pack, version)
        run = runs._open(store, version, pack, {'batch_ref': self.public_id}, {'requested_by_id': self.owner_id.id})
        self._set({'pack_run_id': run.id})


class IntakePackLine(models.Model):
    _inherit = 'smb.intake.line'

    status = fields.Selection(selection_add=[('proposed', '연결 제안')], ondelete={'proposed': 'set default'}, default='unresolved')
    proposal_id = fields.Many2one('smb.rule.alias', readonly=True, ondelete='set null', check_company=True, string='연결 제안')
