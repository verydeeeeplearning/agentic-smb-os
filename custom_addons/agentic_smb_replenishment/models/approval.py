"""Owner approval of a customer purchase: the Agent drafts it, only the owner confirms it.

In a customer environment the Agent may order, but an order only creates a draft purchase and opens one approval request. The owner of
the goal approves, turns down or withdraws the request, or nobody decides before its time limit. Only an approval confirms the
purchase, and the server checks everything again at that moment: who decides, the time limit, the goal, its monitor, the draft and
the stock. Whatever ends the request without an approval also cancels the draft and ends the goal, so no draft is left behind.

Every change of ``status`` goes through ``approval_states``. This file has no other rule about which state may follow which.
"""

import logging
from datetime import timedelta

from odoo import api, fields, models

from odoo.addons.agentic_smb.models.control_record import ControlError, atomic, iso, now, role

from .. import approval_messages as messages
from .. import approval_states as states
from .replenishment import APPROVAL_WINDOW_HOURS

_logger = logging.getLogger(__name__)

APPROVAL = 'smb.replenishment.approval'
DECISION = 'smb.replenishment.approval.decision'
TERMINAL_GOAL_STATUSES = ('succeeded', 'failed', 'cancelled')
REASON_LIMIT = 256
SETTABLE = frozenset({'status', 'reason', 'decided_by_id', 'decided_at', 'confirmed_at'})
DECISION_TITLE = {'approve': '발주 승인', 'decline': '발주 거절', 'withdraw': '발주 철회'}
EXPIRED_REASON = '점주가 기한 안에 결정하지 않았습니다.'
GOAL_ENDED_REASON = '재고 목표가 먼저 끝나 요청을 닫았습니다.'
CONFIRMING_STATES = ('to approve', 'purchase')  # the states of a purchase that has been confirmed; a draft may not be set to them by hand


def explained(error):
    """The same refusal with the sentence an owner reads. The code and the status stay for the callers and the tests."""
    refusal = ControlError(error.code, error.status)
    refusal.args = (messages.explain(error.code),)
    return refusal


def reason_text(reason):
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= REASON_LIMIT:
        raise ControlError('invalid_approval_reason', 422)
    return reason.strip()


class ReplenishmentApproval(models.Model):
    _name = APPROVAL
    _inherit = 'smb.control.record'
    _description = 'Owner approval of the draft purchase of a customer replenishment goal'
    _order = 'id desc'
    _rec_name = 'task_id'

    task_id = fields.Many2one('smb.replenishment.task', required=True, readonly=True, check_company=True, ondelete='restrict',
                              index=True, string='재고 보충 목표')
    purchase_id = fields.Many2one('purchase.order', required=True, readonly=True, check_company=True, ondelete='restrict', string='발주 초안')
    supplier_id = fields.Many2one('res.partner', required=True, readonly=True, check_company=True, ondelete='restrict', string='공급자')
    product_name = fields.Char(required=True, readonly=True, string='상품')
    quantity = fields.Char(required=True, readonly=True, string='발주 수량')
    unit_price_minor = fields.Char(required=True, readonly=True, string='단가(KRW)')
    amount_minor = fields.Char(required=True, readonly=True, string='발주 금액(KRW)')
    status = fields.Selection(states.SELECTION, required=True, readonly=True, string='승인 상태')
    expires_at = fields.Datetime(required=True, readonly=True, string='승인 기한')
    reason = fields.Char(readonly=True, string='결정 이유')
    decided_by_id = fields.Many2one('res.users', readonly=True, ondelete='restrict', string='결정한 사람')
    decided_at = fields.Datetime(readonly=True, string='결정 시각')
    confirmed_at = fields.Datetime(readonly=True, string='발주 확정 시각')

    _task_unique = models.Constraint('UNIQUE(task_id)', 'This goal already has its purchase approval.')
    _purchase_unique = models.Constraint('UNIQUE(purchase_id)', 'This purchase already has an approval request.')

    # --- the only way status changes ------------------------------------------------------------------------------

    def _set(self, values):
        if set(values) - SETTABLE:
            raise ControlError('approval_field_immutable')
        if 'status' in values and values['status'] not in states.TRANSITIONS.get(self.status, {}).values():
            raise ControlError('approval_transition_invalid')
        return super()._set(values)

    def _move(self, event, **values):
        try:
            status = states.next_state(self.status, event)
        except states.ApprovalStateError as error:
            raise ControlError(error.code) from error
        self._set(dict(values, status=status))
        return self

    def _record(self, kind):
        return self._event('replenishment.approval_' + kind, {
            'approval_ref': self.public_id, 'task_ref': self.task_id.public_id, 'purchase_id': self.purchase_id.id,
            'status': self.status, 'quantity': self.quantity, 'amount_minor': self.amount_minor})

    # --- opening ----------------------------------------------------------------------------------------------------

    @api.model
    def _open(self, task, purchase, count, total):
        """Open the request for the draft purchase that the Agent just created. The caller has checked the goal and the quantity.

        The request ends at the time limit, or at the deadline of the goal when that comes first, because an approval after the
        deadline is refused anyway."""
        stamp = now(self.env)
        approval = self._make(task.store_id, {
            'task_id': task.id, 'purchase_id': purchase.id, 'supplier_id': purchase.partner_id.id,
            'product_name': task.environment_id.sudo().product_id.display_name, 'quantity': str(count),
            'unit_price_minor': task._unit_price(), 'amount_minor': str(total), 'status': states.INITIAL,
            'expires_at': min(stamp + timedelta(hours=APPROVAL_WINDOW_HOURS), task.due_at)})
        approval._record('requested')
        return approval

    # --- the owner decides ------------------------------------------------------------------------------------------

    def _decider(self):
        """The request as its owner sees it, with the goal and then the request locked (every path locks in this order)."""
        role(self.env, 'manager')
        approval = self._scope(active=True)
        task = approval.task_id
        if task.owner_id != self.env.user:
            raise ControlError('replenishment_owner_required', 403)
        task._lock()
        approval._lock()
        return approval

    def _require_pending(self):
        if self.status != states.PENDING:
            raise ControlError('approval_not_pending')

    @atomic
    def _approve(self):
        """Confirm the purchase after the server has checked everything again. Any refusal leaves the request pending."""
        approval = self._decider()
        approval._require_pending()
        if approval.expires_at <= now(self.env):
            raise ControlError('approval_expired', 422)  # the expiry job ends the request; a refusal must not change it
        task = approval.task_id._effect_scope()
        task._guard()
        purchase, count = approval.purchase_id.sudo(), int(approval.quantity)
        if purchase.state != 'draft' or not task._purchase_terms_match(purchase, count):
            raise ControlError('approval_changed')
        if not task._facts()['inventory']['new_order_qty']:
            raise ControlError('approval_no_longer_needed')
        approval._move('approve', decided_by_id=self.env.uid, decided_at=now(self.env))
        task._commit_budget(count)
        confirmed = purchase.with_env(task._owner_env())
        confirmed.button_confirm()
        if confirmed.state != 'purchase':  # Odoo may hold a purchase for its own second approval step
            raise ControlError('native_purchase_confirmation_required')
        approval._move('confirm', confirmed_at=now(self.env))
        task._set({'status': 'waiting', 'reason': task._spec()['wait_reason']['none']})
        task._after_effect()  # the confirmation is not news for the model
        approval._record('approved')
        return approval

    def _decline(self, reason):
        return self._conclude('decline', reason)

    def _withdraw(self, reason):
        return self._conclude('withdraw', reason)

    @atomic
    def _conclude(self, event, reason):
        approval = self._decider()
        text = reason_text(reason)
        approval._require_pending()
        approval._close(event, text, decided_by_id=self.env.uid)
        approval._end_goal()
        return approval

    # --- ending without an approval ---------------------------------------------------------------------------------

    def _close(self, event, reason, **values):
        """Give a request that nobody approved its final state and cancel the draft purchase that was never confirmed."""
        self._move(event, reason=reason, decided_at=now(self.env), **values)
        self._cancel_draft()
        self._record(self.status)

    def _cancel_draft(self):
        purchase = self.purchase_id.sudo()
        if purchase.state in ('draft', 'sent', 'to approve'):
            purchase.with_env(self.task_id._owner_env()).button_cancel()
            if purchase.state != 'cancel':
                raise ControlError('native_purchase_cancel_failed')

    def _end_goal(self):
        """The goal ends with its request: the owner does not want this purchase, and the Agent does not ask again."""
        task = self.task_id
        task._set({'status': 'failed', 'reason': 'approval_' + self.status, 'active_key': False,
                   'revision': task.revision + 1, 'next_action_at': False})

    @atomic
    def _expire_one(self):
        """Lock one request, look at it again, and end it if it is still waiting past its time."""
        self.task_id._lock()
        self._lock()  # a decision that committed first has changed the status by now
        if self.status != states.PENDING or self.expires_at > now(self.env):
            return 0
        self._close('expire', EXPIRED_REASON)
        self._end_goal()
        return 1

    @api.model
    def _expire_due(self):
        """End every request that waited past its time. The scheduled job calls this; the caller is not a store member.

        A request that cannot be ended is logged and left for the next run, so one bad request never blocks the others.
        Returns how many requests it ended."""
        waiting = self.sudo().search([('status', '=', states.PENDING), ('expires_at', '<=', now(self.env))])
        ended = 0
        for approval in waiting:
            try:
                ended += approval._expire_one()
            except Exception as error:  # noqa: BLE001 - the job must go on with the other requests
                _logger.warning('could not expire approval %s: %s', approval.public_id, error)
        return ended

    # --- the buttons of the owner's screen -------------------------------------------------------------------------

    def _open_decision(self, decision):
        self.ensure_one()
        role(self.env, 'manager')
        approval = self._scope()
        return {'type': 'ir.actions.act_window', 'name': DECISION_TITLE[decision], 'res_model': DECISION, 'view_mode': 'form',
                'target': 'new', 'context': {'default_approval_id': approval.id, 'default_decision': decision}}

    def action_open_approve(self):
        return self._open_decision('approve')

    def action_open_decline(self):
        return self._open_decision('decline')

    def action_open_withdraw(self):
        return self._open_decision('withdraw')


class ApprovedReplenishmentTask(models.Model):
    _inherit = 'smb.replenishment.task'

    reason = fields.Selection(selection_add=[('approval_pending', '점주 승인 대기'), ('approval_declined', '점주가 거절'),
                                             ('approval_withdrawn', '점주가 철회'), ('approval_expired', '승인 기한 만료')])
    approval_ids = fields.One2many(APPROVAL, 'task_id', readonly=True, string='점주 승인')

    def _set(self, values):
        if values.get('status') in TERMINAL_GOAL_STATUSES:
            # Every way a goal ends writes through this method, so an open request never outlives its goal.
            for approval in self.approval_ids.filtered(lambda item: item.status == states.PENDING):
                approval._close('withdraw', GOAL_ENDED_REASON)
        return super()._set(values)

    def _facts(self):
        result = super()._facts()
        approval = self.approval_ids[:1]
        if approval:
            result['approval'] = {'approval_ref': approval.public_id, 'status': approval.status, 'expires_at': iso(approval.expires_at)}
        return result


class ApprovalGuardedPurchase(models.Model):
    _inherit = 'purchase.order'

    def _require_replenishment_approval(self, accepted=(states.APPROVED,)):
        """A purchase of a goal that needs the owner's approval is confirmed only while its request is approved (`_approve`)."""
        for order in self.sudo():
            task = order.replenishment_task_id  # empty for a purchase that no goal made, which needs no approval
            approval = task.approval_ids.filtered(lambda item, order=order: item.purchase_id == order)
            if task.environment_id.approval_required and approval.status not in accepted:
                raise explained(ControlError('replenishment_approval_required', 403))

    @api.model_create_multi
    def create(self, vals_list):
        """Only the owner of a goal makes a purchase for it, and a purchase of a goal that needs the owner's approval is never made as a
        confirmed one. The state and the goal may come from the defaults of the context as well as from the values."""
        defaults = self.default_get(['state', 'replenishment_task_id'])
        tasks = self.env['smb.replenishment.task'].sudo()
        for values in vals_list:
            task = tasks.browse(values.get('replenishment_task_id', defaults.get('replenishment_task_id')))
            if values.get('state', defaults.get('state')) in CONFIRMING_STATES and task.environment_id.approval_required:
                raise explained(ControlError('replenishment_approval_required', 403))
            if task and not self.env.su and task.owner_id.id != self.env.uid:
                raise explained(ControlError('replenishment_goal_locked', 403))
        return super().create(vals_list)

    def write(self, values):
        """The buttons are not the only way to confirm: an employee who may write purchases could also set the state of the draft or detach
        it from its goal. The link is set once, when the goal makes its draft. The confirmed states are written only while the request is
        approved: `_approve` sets that status first and Odoo's `button_confirm` and `button_approve` write them after their check."""
        if 'replenishment_task_id' in values and not self.env.su:
            raise explained(ControlError('replenishment_goal_locked', 403))
        if values.get('state') in CONFIRMING_STATES:
            self._require_replenishment_approval()
        return super().write(values)

    def button_confirm(self):
        self._require_replenishment_approval()
        return super().button_confirm()

    def button_approve(self, force=False):
        self._require_replenishment_approval()
        return super().button_approve(force=force)


class ReplenishmentApprovalDecision(models.TransientModel):
    _name = DECISION
    _description = 'The owner approves, declines or withdraws one purchase approval'

    approval_id = fields.Many2one(APPROVAL, required=True, string='승인 요청')
    decision = fields.Selection([('approve', '승인'), ('decline', '거절'), ('withdraw', '철회')], required=True, string='결정')
    product_name = fields.Char(related='approval_id.product_name')
    quantity = fields.Char(related='approval_id.quantity')
    amount_minor = fields.Char(related='approval_id.amount_minor')
    supplier_id = fields.Many2one(related='approval_id.supplier_id')
    reason = fields.Char(string='이유')

    def action_apply(self):
        """Carry the choice to the server method that decides it. A refusal comes back as a sentence the owner can read."""
        self.ensure_one()
        approval = self.approval_id
        try:
            if self.decision == 'approve':
                approval._approve()
            elif self.decision == 'decline':
                approval._decline(self.reason)
            else:
                approval._withdraw(self.reason)
        except ControlError as error:
            raise explained(error) from error
        return {'type': 'ir.actions.act_window_close'}
