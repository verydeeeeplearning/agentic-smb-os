from datetime import timedelta

from odoo import api, fields, models

from .. import agent_question_states as states
from .control_record import ControlError, atomic, identifier, now
from .decision_source import DecisionSource, decision_source

_SOURCES = frozenset(('smb.pack.run', 'smb.flow.run', 'smb.replenishment.run', 'smb.intake.batch', 'smb.intake.line'))
_LABELS = {'open': '답변 대기', 'answered': '답변 받음', 'withdrawn': '철회', 'expired': '기한 지남', 'consumed': '답변 적용'}


class AgentQuestion(models.Model):
    _name = 'smb.agent.question'
    _inherit = 'smb.control.record'
    _description = 'Agent가 이어서 일하기 위해 물어본 내용'
    _order = 'id desc'

    source_model = fields.Char(required=True, readonly=True)
    source_id = fields.Integer(required=True, readonly=True)
    source_ref = fields.Char(required=True, readonly=True)
    owner_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    role_code = fields.Char(required=True, readonly=True)
    text = fields.Text(required=True, readonly=True)
    money_question = fields.Boolean(readonly=True)
    rule_key = fields.Char(readonly=True)
    rule_term = fields.Char(readonly=True)
    state = fields.Selection([(key, _LABELS[key]) for key in states.TRANSITIONS], required=True, readonly=True, index=True)
    expires_at = fields.Datetime(required=True, readonly=True, index=True)
    answer = fields.Text(readonly=True)
    answered_by_id = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    answered_at = fields.Datetime(readonly=True)

    _only_once = models.Constraint('UNIQUE(source_model, source_id)', 'One question per run.')

    @api.model
    @atomic
    def _ask(self, run, owner, *, text, role_code='R1', money=False, rule_key=None, rule_term=None, expires_at=None):
        run.ensure_one()
        run.check_access('read')
        owner.ensure_one()
        if (run._name not in _SOURCES or run.company_id not in self.env.companies
                or owner not in run.store_id.sudo().member_ids or not owner.active):
            raise ControlError('question_scope_unavailable', 403)
        if (not isinstance(text, str) or not 1 <= len(text.strip()) <= 600
                or role_code not in tuple(f'R{index}' for index in range(1, 14))
                or type(money) is not bool or rule_key not in (None, 'intake.word')
                or (rule_term is not None and (rule_key != 'intake.word' or not isinstance(rule_term, str)
                                                or not 1 <= len(rule_term.strip()) <= 100))):
            raise ControlError('invalid_question', 422)
        existing = self.search([('source_model', '=', run._name), ('source_id', '=', run.id)], limit=1)
        if existing:
            if (existing.text, existing.owner_id, existing.role_code, existing.money_question, existing.rule_key or None,
                    existing.rule_term or None) != (text.strip(), owner, role_code, money, rule_key, rule_term):
                raise ControlError('question_already_asked')
            return existing
        at = now(self.env)
        until = expires_at or at + timedelta(days=1)
        if until <= at or until > at + timedelta(days=31):
            raise ControlError('question_expiry_invalid', 422)
        record = self._make(run.store_id, {'source_model': run._name, 'source_id': run.id, 'source_ref': run.public_id,
            'owner_id': owner.id, 'role_code': role_code, 'text': text.strip(), 'money_question': money,
            'rule_key': rule_key or False, 'rule_term': rule_term, 'state': 'open', 'expires_at': until})
        record._event('agent.question.opened', {'question_ref': record.public_id, 'run_ref': run.public_id})
        return record

    def _can_answer(self, user):
        members = self.store_id.sudo().member_ids
        service_groups = self.env.ref('agentic_smb.privilege_smb_service').sudo().group_ids
        if not user.active or user.share or user not in members or not set(service_groups.ids).isdisjoint(user._get_group_ids()):
            return False
        if user == self.owner_id:
            return True
        return not self.money_question and self.env['smb.role.assignment']._has_function(user, self.company_id,
                                                                                       self.role_code, store=self.store_id)

    def _move(self, target, **values):
        if not states.allowed(self.state, target):
            raise ControlError('question_state_conflict')
        self._set(dict(values, state=target))
        self._event('agent.question.' + target, {'question_ref': self.public_id, 'run_ref': self.source_ref})

    def _source_run(self):
        self.ensure_one()
        if self.source_model not in _SOURCES or self.source_model not in self.env:
            raise ControlError('question_scope_unavailable')
        run = self.env[self.source_model].sudo().browse(self.source_id).exists()
        if not run or run.public_id != self.source_ref or run.store_id != self.store_id:
            raise ControlError('question_scope_unavailable')
        return run

    @atomic
    def _answer(self, text, *, hint_term=None, hint_kind=None, hint_value=None):
        record = self._scope(active=True)
        if not record._can_answer(self.env.user):
            raise ControlError('question_answer_forbidden', 403)
        run = record._source_run()
        getattr(run, '_question_lock', run._lock)()
        record._lock()
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 1600:
            raise ControlError('invalid_answer', 422)
        if record.state in ('answered', 'consumed') and record.answer == text.strip() and record.answered_by_id == self.env.user:
            return record
        at = now(self.env)
        if record.expires_at <= at:
            raise ControlError('question_expired', 422)
        if not run._question_waiting(record):
            raise ControlError('question_state_conflict')
        if hint_term:
            if record.money_question or record.rule_key != 'intake.word' or 'smb.rule.service' not in self.env:
                raise ControlError('question_rule_forbidden', 403)
            if record.rule_term and hint_term != record.rule_term:
                raise ControlError('question_rule_invalid', 422)
            meaning = {'kind': hint_kind}
            if hint_kind == 'approximate_day':
                meaning['day'] = hint_value
            elif hint_kind == 'won':
                meaning['amount_minor'] = hint_value
            elif hint_kind != 'month_end':
                raise ControlError('question_rule_invalid', 422)
            self.env['smb.rule.service'].save_import_hint(record.store_id, hint_term, meaning, identifier(record.public_id))
        record._move('answered', answer=text.strip(), answered_by_id=self.env.uid, answered_at=at)
        if hasattr(run, '_on_question_answered'):
            run._on_question_answered(record)
        return record

    def _consume(self, run):
        if self.source_id != run.id or self.source_model != run._name or self.source_ref != run.public_id or self.store_id != run.store_id:
            raise ControlError('question_scope_unavailable')
        self._lock()
        self._move('consumed')
        return self.answer

    @api.model
    def _expire_lapsed(self):
        if not self.env.su:
            raise ControlError('role_forbidden', 403)
        count = 0
        domain = [('expires_at', '<=', now(self.env)), '|', ('state', '=', 'open'),
                  '&', ('state', '=', 'answered'), ('rule_key', '=', 'intake.word')]
        for record in self.search(domain, order='expires_at,id', limit=100):
            with self.env.cr.savepoint():
                run = record._source_run()
                getattr(run, '_question_lock', run._lock)()
                record._lock()
                expires = (record.state == 'open' or
                           (record.state == 'answered' and run._name == 'smb.flow.run' and run.wait_for == 'rule'))
                if expires and record.expires_at <= now(self.env):
                    record._move('expired')
                    if hasattr(run, '_on_question_expired'):
                        run._on_question_expired(record)
                    count += 1
        return count

    def action_answer(self):
        self._scope(active=True)
        if self.state != 'open' or not self._can_answer(self.env.user):
            raise ControlError('question_answer_forbidden', 403)
        return {'type': 'ir.actions.act_window', 'res_model': 'smb.agent.question.answer', 'views': [(False, 'form')],
                'target': 'new', 'context': {'default_question_id': self.id, 'default_hint_term': self.rule_term}}


class AgentQuestionAnswer(models.TransientModel):
    _name = 'smb.agent.question.answer'
    _description = 'Agent 질문에 답하기'

    question_id = fields.Many2one('smb.agent.question', required=True, readonly=True, ondelete='cascade')
    question_text = fields.Text(related='question_id.text')
    can_remember = fields.Boolean(compute='_compute_can_remember')
    answer = fields.Text(required=True)
    hint_term = fields.Char(string='규칙으로 기억할 표현')
    hint_kind = fields.Selection([('month_end', '말일'), ('approximate_day', '특정 일 무렵'), ('won', '원 금액')], string='표현의 뜻')
    hint_value = fields.Integer(string='날짜 또는 금액')

    @api.depends('question_id.money_question', 'question_id.rule_key')
    def _compute_can_remember(self):
        for record in self:
            record.can_remember = not record.question_id.money_question and record.question_id.rule_key == 'intake.word'

    def action_answer(self):
        self.ensure_one()
        self.check_access('read')
        self.question_id._answer(self.answer, hint_term=self.hint_term, hint_kind=self.hint_kind, hint_value=self.hint_value)
        return {'type': 'ir.actions.act_window_close'}


@decision_source('agent.question')
class QuestionSource(DecisionSource):
    model = 'smb.agent.question'
    domain = [('state', '=', 'open')]

    def _decision_cards(self, domain=()):
        for card in super()._decision_cards(domain):
            record = self.env[self.model].browse(card.record_id)
            if self.env.su or record._can_answer(self.env.user):
                yield card

    def _decision_recipients(self, record):
        return {user.id: 'answerer' for user in self._people(record.store_id) if record._can_answer(user)}

    def _card(self, record):
        actions = ('open', 'answer') if record._can_answer(self.env.user) else ('open',)
        return self._make_card(record, question=record.text, status='pending', actions=actions, expires_at=record.expires_at,
                               expiry_text='기한 안에 답하면 Agent가 이어서 실행합니다.')

    def _act_record(self, record, action, values, key):
        if action == 'answer':
            return record.action_answer()
        return super()._act_record(record, action, values, key)

    def _decision_expire(self):
        return self._expire('_expire_lapsed')
