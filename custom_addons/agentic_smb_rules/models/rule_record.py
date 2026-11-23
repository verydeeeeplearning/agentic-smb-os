from odoo import api, fields, models
from odoo.exceptions import UserError

from odoo.addons.agentic_smb.api.records import ControlError, atomic, digest, identifier, lookup, now, remember, role

from .rule_declaration import OBSERVERS
from ..rule_logic import CONFIRMED, PROPOSED, RETIRED, TRANSITIONS
from ..rule_messages import ERROR_TEXT


class RuleRecord(models.AbstractModel):
    _name = 'smb.rule.record'
    _inherit = 'smb.control.record'
    _description = '사업장 규칙의 개정 기록'
    _order = 'revision desc, id desc'

    rule_key = fields.Char(required=True, readonly=True, index=True)
    revision = fields.Integer(required=True, readonly=True, string='개정')
    status = fields.Selection([(PROPOSED, '제안'), (CONFIRMED, '확정'), (RETIRED, '끝남')],
                              required=True, readonly=True, string='상태')
    proposed_by_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict', string='제안한 사람')
    proposed_via = fields.Selection([('owner', '사람'), ('agent', 'Agent'), ('import', '가져오기'), ('vendor', '공급사')],
                                    required=True, readonly=True, string='제안 경로')
    confirmed_by_id = fields.Many2one('res.users', readonly=True, ondelete='restrict', string='확정한 사람')
    reason = fields.Char(readonly=True, string='이유')
    question_ref = fields.Char(readonly=True, string='질문 참조')
    effective_from = fields.Datetime(readonly=True, string='적용 시작')
    retired_at = fields.Datetime(readonly=True, string='적용 종료')
    last_used_at = fields.Datetime(readonly=True, string='마지막 사용')
    application_count = fields.Integer(readonly=True, string='적용 건수')

    _revision_unique = models.Constraint('UNIQUE(store_id, rule_key, revision)', 'A rule revision is unique in each store.')
    _confirmed_unique = models.UniqueIndex("(store_id, rule_key) WHERE status = 'confirmed'", 'Only one rule revision can be confirmed.')

    @api.model
    def _prepare(self, store, values):
        raise NotImplementedError

    @api.model
    def _actor_is_service(self):
        group_ids = self.env.ref('agentic_smb.privilege_smb_service').sudo().group_ids
        return bool(self.env.user.sudo().all_group_ids & group_ids) or self.env.user.login.startswith('svc_')

    @api.model
    @atomic
    def _propose(self, store, values, key, *, via='owner', reason='', question_ref=None):
        role(self.env, 'user')
        store = store.with_env(self.env)
        store.ensure_one()
        store.check_access('read')
        if not store.active or store.company_id not in self.env.companies or self.env.user not in store.sudo().member_ids:
            raise ControlError('store_unavailable', 403)
        if via not in ('owner', 'agent', 'import', 'vendor') or (via == 'agent') != self._actor_is_service():
            raise ControlError('rule_proposal_actor_invalid', 403)
        if not isinstance(reason, str) or len(reason) > 256:
            raise ControlError('rule_reason_invalid', 422)
        if question_ref:
            question_ref = identifier(question_ref)
        prepared = self._prepare(store, values)
        route = self._name + '.propose'
        cached, kh, rh = lookup(self.env, route, key, [store.public_id, prepared, via, reason, question_ref])
        if cached:
            return self.search([('public_id', '=', cached.response_payload['rule_ref'])], limit=1)._scope()
        store.sudo().lock_for_update(allow_referencing=True)
        previous = self.sudo().search([('store_id', '=', store.id), ('rule_key', '=', prepared['rule_key'])], limit=1)
        record = self._make(store, {
            **prepared, 'revision': (previous.revision or 0) + 1, 'status': PROPOSED, 'proposed_by_id': self.env.uid,
            'proposed_via': via, 'reason': reason, 'question_ref': question_ref,
        })
        record._changed('proposed')
        remember(self.env, store, route, kh, rh, {'rule_ref': record.public_id})
        return record

    def _requires_owner(self):
        return False

    def _check_confirmer(self):
        if self._actor_is_service():
            raise ControlError('rule_confirm_forbidden', 403)
        if self._requires_owner() and not self.env['smb.role.assignment']._has_function(
                self.env.user, self.company_id, 'R1', store=self.store_id):
            raise ControlError('rule_owner_required', 403)
        role(self.env, 'manager')

    def _current(self):
        self.ensure_one()
        return self.search([('store_id', '=', self.store_id.id), ('rule_key', '=', self.rule_key),
                            ('status', '=', CONFIRMED)], limit=1)

    def _confirmation_proof(self, current):
        return digest([self.public_id, self.revision, current.public_id or None, current.revision or None])

    @atomic
    def _confirm(self, proof=None):
        record = self._scope(active=True)
        record._check_confirmer()
        record.store_id.sudo().lock_for_update(allow_referencing=True)
        record._lock()
        if record.status == CONFIRMED:
            return record
        if CONFIRMED not in TRANSITIONS[record.status]:
            raise ControlError('rule_transition_invalid')
        current = record._current()
        if current and current.revision >= record.revision:
            raise ControlError('rule_revision_superseded')
        if record._requires_owner() and proof != record._confirmation_proof(current):
            raise ControlError('rule_confirmation_required', 422)
        stamp = now(self.env)
        if current:
            current._set({'status': RETIRED, 'retired_at': stamp})
            current.flush_recordset(['status', 'retired_at'])
            current._changed('retired')
        record._set({'status': CONFIRMED, 'effective_from': stamp, 'confirmed_by_id': self.env.uid})
        record._changed('confirmed')
        record._notify()
        return record

    @atomic
    def _retire(self):
        record = self._scope(active=True)
        record._check_confirmer()
        record.store_id.sudo().lock_for_update(allow_referencing=True)
        record._lock()
        if record.status == RETIRED:
            return record
        if RETIRED not in TRANSITIONS[record.status]:
            raise ControlError('rule_transition_invalid')
        was_confirmed = record.status == CONFIRMED
        record._set({'status': RETIRED, 'retired_at': now(self.env)})
        record._changed('retired')
        if was_confirmed:
            record._notify()
        return record

    def _changed(self, action):
        self._event('rule.' + action, {'rule_ref': self.public_id, 'model': self._name, 'revision': self.revision})

    def _notify(self):
        source = getattr(self, 'source_kind', False)
        observers = OBSERVERS.get(source, {})
        if not observers:
            return
        modules = self.env['ir.module.module'].sudo().search([
            ('name', 'in', list(observers)), ('state', 'in', ('installed', 'to upgrade'))])
        for module in modules:
            observers[module.name](self)

    def action_confirm(self):
        self.ensure_one()
        self.check_access('read')
        try:
            self._check_confirmer()
            if self._requires_owner():
                preview = self.env['smb.rule.money.confirm']._start(self)
                return {'type': 'ir.actions.act_window', 'res_model': preview._name, 'res_id': preview.id,
                        'views': [(False, 'form')], 'target': 'new'}
            self._confirm()
            return True
        except ControlError as error:
            raise UserError(ERROR_TEXT.get(error.code, '이 규칙을 확정할 수 없습니다.')) from error

    def action_retire(self):
        self.ensure_one()
        self._retire()
        return True
