from datetime import timedelta, timezone

from odoo import api, fields, models
from odoo.exceptions import UserError

from odoo.addons.agentic_smb.api.records import BigEpoch, ControlError, atomic, decision_amount_within, now
from odoo.addons.agentic_smb.api.registries import APPROVAL_ACTIONS, DecisionLine, DecisionSource, decision_source, local_date

from .. import flow_decision_states as states

SOURCE = 'flow.decision'
_CARD = {'open': 'pending', 'auto_approved': 'approved', 'executed': 'confirmed'}
_LABELS = {'open': '결정 대기', 'approved': '승인', 'auto_approved': '기준에 따라 승인', 'declined': '거절',
           'withdrawn': '철회', 'expired': '기한 지남', 'executed': '실행됨'}


class FlowDecision(models.Model):
    _name = 'smb.flow.decision'
    _inherit = 'smb.control.record'
    _description = '업무 흐름 결정 요청'
    _order = 'id desc'

    run_id = fields.Many2one('smb.flow.run', required=True, readonly=True, ondelete='restrict', check_company=True)
    step_ref = fields.Char(required=True, readonly=True)
    status = fields.Selection([(key, _LABELS[key]) for key in states.TRANSITIONS], required=True, readonly=True, index=True)
    role_code = fields.Char(required=True, readonly=True)
    scope = fields.Selection([('per_order', '건별'), ('per_day', '하루 합계')], required=True, readonly=True)
    limit_minor = BigEpoch(required=True, readonly=True)
    amount_minor = BigEpoch(readonly=True)
    documents = fields.Json(readonly=True)
    opened_at = fields.Datetime(required=True, readonly=True)
    expires_at = fields.Datetime(required=True, readonly=True, index=True)
    decided_at = fields.Datetime(readonly=True)
    decided_by_id = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    reason = fields.Char(readonly=True)
    basis = fields.Json(readonly=True)

    _one_per_step = models.Constraint('UNIQUE(run_id, step_ref)', 'A step opens one decision.')

    @api.model
    @atomic
    def _open(self, run, step):
        run = run.with_env(self.env)._scope(active=True)
        if run.mode != 'live' or run.status != 'waiting' or run.current_step != step['id'] or run.wait_for != 'decision':
            raise ControlError('flow_decision_unavailable')
        used = {order['order_id'] for decision in self.search([('run_id', '=', run.id), ('status', '=', 'executed')])
                for order in decision.documents or []}
        receipts = [result for item in run.step_ids.filtered(lambda row: row.step_kind == 'draft')
                    for result in (item.output or {}).get('purchase_orders', ()) if result['order_id'] not in used]
        values = step['config']
        at = now(self.env)
        request = self._make(run.store_id, {'run_id': run.id, 'step_ref': step['id'], 'status': 'open', 'role_code': values['role'],
            'scope': values['scope'], 'limit_minor': values['limit_minor'], 'documents': receipts,
            'amount_minor': sum(order['amount_minor'] for order in receipts), 'opened_at': at,
            'expires_at': at + timedelta(hours=values['hours'])})
        request._event('flow.decision_opened', {'run_ref': run.public_id, 'decision_ref': request.public_id})
        return request

    def _asked_role(self, user):
        try:
            self.env['smb.job.function']._require(user, self.store_id, [self.role_code], 'decide')
        except ControlError:
            return False
        return True

    def _grant(self, user):
        return self.env['smb.decision.delegate'].sudo().search([('store_id', '=', self.store_id.id), ('source_kind', '=', SOURCE),
                                                                  ('grantee_id', '=', user.id), ('status', '=', 'active')], limit=1)

    def _move(self, target, **values):
        if not states.allowed(self.status, target):
            raise ControlError('flow_decision_state_conflict')
        self._set(dict(values, status=target))
        self._event('flow.decision_' + target, {'run_ref': self.run_id.public_id, 'decision_ref': self.public_id,
                                               'basis': values.get('basis')})

    def _amount(self, scope):
        amounts = [item['amount_minor'] for item in self.documents or []]
        return max(amounts, default=0) if scope == 'per_order' else sum(amounts)

    def _authorise(self, grant, at, policy=None):
        if grant:
            grant._lock()
        counter = self.env['smb.decision.day.total']._lock_day(self.store_id, 'purchase', at) if self.amount_minor else None
        total = counter.amount_minor if counter else 0
        if not decision_amount_within(self.scope, self.limit_minor, self._amount(self.scope), total):
            raise ControlError('flow_decision_limit', 403)
        if grant:
            grant._allows(self.env.user, SOURCE, self._amount(grant.scope), total, at)
        if policy:
            values = policy['value']
            if not decision_amount_within(values['scope'], values['limit_minor'], self._amount(values['scope']), total):
                raise ControlError('flow_decision_limit', 403)
        if counter:
            counter._increment(self.amount_minor)
        return {'scope': self.scope, 'limit_minor': self.limit_minor, 'previous_day_minor': total,
                'day': local_date(at.replace(tzinfo=timezone.utc), self.store_id.timezone).isoformat(),
                'delegation_ref': grant.public_id if grant else None,
                'rule_ref': policy['rule_ref'] if policy else None, 'rule_revision': policy['revision'] if policy else None}

    def _try_auto(self, step):
        if not self.documents:
            return False
        rule = self.env['smb.rule.service'].value(self.store_id, 'flow.purchase_threshold', as_of=self.opened_at)
        if not rule['value']:
            return False
        try:
            with self.env.cr.savepoint():
                basis = self._authorise(None, self.opened_at, policy=rule)
        except ControlError as error:
            if error.code == 'flow_decision_limit':
                return False
            raise
        self._move('auto_approved', decided_at=self.opened_at, basis=basis)
        self.run_id._frozen_output(step, {'decision_ref': self.public_id}, {'decision_ref': self.public_id, 'status': 'auto_approved'})
        return True

    @atomic
    def _approve(self):
        request = self._scope(active=True)
        run = request.run_id
        run._lock()
        request._lock()
        if request.status in ('approved', 'executed') and request.decided_by_id == self.env.user:
            return request
        if request.status != 'open' or run.status != 'waiting' or run.wait_for != 'decision' or run.current_step != request.step_ref:
            raise ControlError('flow_decision_state_conflict')
        at = now(self.env)
        if request.expires_at <= at:
            raise ControlError('approval_expired', 422)
        grant = None if request._asked_role(self.env.user) else request._grant(self.env.user)
        if not request._asked_role(self.env.user) and not grant:
            raise ControlError('flow_decider_required', 403)
        if grant and request.documents:
            self.env['smb.job.function']._require(self.env.user, request.store_id, ['purchasing'], 'decide')
        requester_env = run._actor_env()
        request._move('approved', decided_by_id=self.env.uid, decided_at=at, basis=request._authorise(grant, at))
        actor_run = run.with_env(requester_env)
        step = next(row for row in run.version_id.definition['definition']['steps'] if row['id'] == request.step_ref)
        actor_run._frozen_output(step, {'decision_ref': request.public_id}, {'decision_ref': request.public_id, 'status': 'approved'})
        actor_run._advance()
        return request

    @atomic
    def _decline(self, reason):
        request = self._scope(active=True)
        request.run_id._lock()
        request._lock()
        if not request._asked_role(self.env.user):
            raise ControlError('flow_decider_required', 403)
        return request._close('declined', reason)

    @atomic
    def _withdraw(self, reason):
        request = self._scope(active=True)
        request.run_id._lock()
        request._lock()
        if request.run_id.requested_by_id != self.env.user and not request._asked_role(self.env.user):
            raise ControlError('flow_decider_required', 403)
        return request._close('withdrawn', reason)

    def _close(self, status, reason):
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 400:
            raise ControlError('flow_decision_reason_required', 422)
        at = now(self.env)
        if status != 'expired' and self.expires_at <= at:
            raise ControlError('approval_expired', 422)
        self._move(status, reason=reason.strip(), decided_at=at, decided_by_id=self.env.uid if status != 'expired' else False)
        if self.run_id.status in ('pending', 'running', 'waiting'):
            self.run_id._set({'status': 'stopped', 'wait_for': False, 'wait_until': False, 'evidence': {'code': 'decision_' + status}})
        return self

    @api.model
    def _expire_lapsed(self):
        if not self.env.su:
            raise ControlError('role_forbidden', 403)
        expired = self.search([('status', 'in', ('open', 'approved', 'auto_approved')), ('expires_at', '<=', now(self.env))])
        count = 0
        for request in expired:
            with self.env.cr.savepoint():
                request.run_id._lock()
                request._lock()
                if states.allowed(request.status, 'expired') and request.expires_at <= now(self.env):
                    request._close('expired', '결정 기한이 지났습니다.')
                    count += 1
        return count

    def action_approve(self):
        try:
            self._approve()
        except ControlError as error:
            text = {'approval_expired': '기한이 지나 처리하지 않았습니다.', 'flow_decision_limit': '발주 금액이 결정 범위를 넘었습니다.'}
            raise UserError(self.env._(text.get(error.code, '현재 권한이나 요청 상태를 확인하세요.'))) from error
        return True

    def _reason_wizard(self, action):
        self._scope(active=True)
        return {'type': 'ir.actions.act_window', 'res_model': 'smb.flow.decision.wizard', 'views': [(False, 'form')], 'target': 'new',
                'context': {'default_decision_id': self.id, 'default_action': action}}

    def action_decline(self):
        return self._reason_wizard('decline')

    def action_withdraw(self):
        return self._reason_wizard('withdraw')


@decision_source(SOURCE)
class FlowDecisionSource(DecisionSource):
    model = 'smb.flow.decision'
    delegable = True

    def _notice_cards(self, since):
        return self._decision_cards(['|', ('status', '=', 'open'), ('decided_at', '>=', since)])

    def _decision_recipients(self, record):
        return {user.id: 'decider' if record._asked_role(user) else 'delegate' for user in self._people(record.store_id)
                if record._asked_role(user) or record._grant(user)}

    def _card(self, record):
        asked = record._asked_role(self.env.user)
        actions = ('open',)
        if record.status == 'open':
            if asked:
                actions = APPROVAL_ACTIONS
            elif record._grant(self.env.user):
                actions += ('approve',)
            if not asked and record.run_id.requested_by_id == self.env.user:
                actions += ('withdraw',)
        lines = tuple(DecisionLine(str(line['name']), str(line['qty']), str(line['price_minor']), str(line['amount_minor']))
                      for document in record.documents or [] for line in document.get('lines', ()))
        return self._make_card(record, question='이 발주를 확정할까요?', status=_CARD.get(record.status, record.status),
            actions=actions, amount_minor=str(record.amount_minor), lines=lines, opened_at=record.opened_at, expires_at=record.expires_at,
            reason=record.reason or '', decided_at=record.decided_at, decided_by_id=record.decided_by_id.id,
            expiry_text='기한이 지나면 발주를 확정하지 않습니다.')

    def _act_record(self, record, action, values, key):
        if action == 'approve':
            record.action_approve()
        elif action == 'decline':
            return record.action_decline()
        elif action == 'withdraw':
            return record.action_withdraw()
        else:
            return super()._act_record(record, action, values, key)
        return True

    def _decision_expire(self):
        return self._expire('_expire_lapsed')
