"""The owner's wizards on the screen of an effect request: decide it, or make the budget and delegation that approving it needs.

A wizard only carries what the owner chose to the server methods that the routes call (``_approve``, ``_decline``,
``_withdraw``, ``_new`` and ``_grant``). It has no rule of its own: the state table, the delegation checks and the budget
checks all stay on the server, and a refusal comes back as a code that ``pack_effect_messages`` turns into a sentence for the
owner.
"""

from uuid import uuid4

from odoo import api, fields, models
from odoo.exceptions import UserError

from .. import pack_effect_messages as messages
from .control_record import ControlError

KINDS = [('approve', '승인'), ('decline', '거절'), ('withdraw', '철회')]
DELEGATION_NEEDED = '승인에 쓸 위임을 고르세요.'
BUDGET_NEEDED = '예산을 고르거나, 새 예산의 이름과 한도를 적어 주세요. 둘 중 하나만 정해야 합니다.'
BUDGET_CURRENCY = 'KRW'


class PackEffectWizard(models.AbstractModel):
    _name = 'smb.pack.effect.wizard'
    _description = 'What the wizards of an effect request share'

    effect_id = fields.Many2one('smb.pack.effect', required=True, string='승인 요청')
    request_key = fields.Char(required=True, default=lambda self: str(uuid4()))  # one key for one opened dialog, so pressing twice repeats one request

    def _key(self, purpose):
        return f'{self.request_key}:{purpose}'

    def _carry_out(self, call, *args):
        """Call a server method. A refusal of the server is raised again as a sentence that the owner can read."""
        try:
            return call(*args)
        except ControlError as error:
            raise UserError(messages.explain(error.code)) from error


class PackEffectDecision(models.TransientModel):
    _name = 'smb.pack.effect.decision'
    _inherit = ['smb.pack.effect.wizard']
    _description = 'The owner approves, declines or withdraws one effect request'

    kind = fields.Selection(KINDS, required=True, string='결정')
    counterparty_ref = fields.Char(related='effect_id.counterparty_ref', string='상대')
    amount_display = fields.Char(related='effect_id.amount_display', string='금액')
    message_text = fields.Text(related='effect_id.message_text', string='보낼 내용')
    usable_delegation_ids = fields.Many2many('smb.delegation', compute='_compute_usable_delegations', string='쓸 수 있는 위임')
    delegation_id = fields.Many2one('smb.delegation', string='위임')
    reason = fields.Char(string='이유')

    @api.depends('effect_id')
    def _compute_usable_delegations(self):
        """The active delegations of the store that the server would accept for this request now. The server still checks again."""
        delegations = self.env['smb.delegation']
        for wizard in self:
            effect, usable = wizard.effect_id, delegations
            if effect:
                for delegation in delegations.search([('store_id', '=', effect.store_id.id), ('status', '=', 'active')], order='id'):
                    try:
                        delegation._usable_for(effect.send_tool_key, effect.counterparty_ref, int(effect.amount_minor))
                    except ControlError:
                        continue
                    usable |= delegation
            wizard.usable_delegation_ids = usable

    def action_confirm(self):
        self.ensure_one()
        if self.kind == 'approve' and not self.delegation_id:
            raise UserError(DELEGATION_NEEDED)
        effect, key = self.effect_id, self._key('decision')
        if self.kind == 'approve':
            decided = self._carry_out(effect._approve, self.delegation_id, key)
        elif self.kind == 'decline':
            decided = self._carry_out(effect._decline, self.reason, key)
        else:
            decided = self._carry_out(effect._withdraw, self.reason, key)
        close = {'type': 'ir.actions.act_window_close'}  # the request screen under the dialog keeps its place in the list and reloads
        if decided.status == 'expired':  # the server found that the time was over, so nothing was approved and the expiry is kept
            return {'type': 'ir.actions.client', 'tag': 'display_notification',
                    'params': {'type': 'warning', 'sticky': True, 'message': messages.EXPIRED, 'next': close}}
        return close


class PackEffectGrant(models.TransientModel):
    _name = 'smb.pack.effect.grant'
    _inherit = ['smb.pack.effect.wizard']
    _description = 'The owner makes a budget and a delegation for one effect request'

    store_id = fields.Many2one(related='effect_id.store_id')
    send_tool_key = fields.Char(related='effect_id.send_tool_key', string='도구')
    counterparty_ref = fields.Char(related='effect_id.counterparty_ref', string='상대')
    amount_display = fields.Char(related='effect_id.amount_display', string='요청 금액')
    budget_id = fields.Many2one('smb.budget.account', string='기존 예산')
    new_budget_name = fields.Char(string='새 예산 이름')
    new_budget_limit = fields.Char(string='새 예산 한도(원)')
    amount_limit_minor = fields.Char(string='한 건당 한도(원)')
    hours = fields.Integer(string='유효 시간', default=24)

    def _budget(self):
        """The budget the owner chose, or a new one. The owner names one of the two, never both and never neither."""
        named = bool(self.new_budget_name or self.new_budget_limit)
        if bool(self.budget_id) == named:
            raise UserError(BUDGET_NEEDED)
        if self.budget_id:
            return self.budget_id
        return self._carry_out(self.env['smb.budget.account']._new, self.effect_id.store_id, self.new_budget_name, BUDGET_CURRENCY,
                               (self.new_budget_limit or '').strip(), self._key('budget'))

    def action_confirm(self):
        self.ensure_one()
        effect, limit = self.effect_id, (self.amount_limit_minor or '').strip()
        if limit.isascii() and limit.isdigit() and int(limit) < int(effect.amount_minor):
            raise UserError(messages.explain('delegation_limit'))  # a delegation that cannot carry this request is a mistake on this screen
        budget = self._budget()
        delegation = self._carry_out(self.env['smb.delegation']._grant, effect.store_id, budget, [effect.send_tool_key],
                                     [effect.counterparty_ref], limit, self.hours, self._key('delegation'))
        return effect._open_decision('approve', delegation_id=delegation.id)
