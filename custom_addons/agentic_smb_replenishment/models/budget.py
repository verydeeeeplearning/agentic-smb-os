from odoo import api, fields, models

from odoo.addons.agentic_smb.models.control_record import ControlError, money
from .. import portfolio_contract as contract

ALLOWED_FIELDS = frozenset({'state', 'amount_minor', 'released_reason'})


def rule(call, *args):
    """Run one pure budget rule and report its failure with the service's error type."""
    try:
        return call(*args)
    except ValueError as error:
        raise ControlError(str(error)) from None


class ReplenishmentBudgetHold(models.Model):
    _name = 'smb.replenishment.budget.hold'
    _inherit = 'smb.control.record'
    _description = 'Shared inventory budget held for one monitored replenishment task'
    _order = 'id'
    _rec_name = 'task_id'

    monitor_id = fields.Many2one('smb.replenishment.monitor', required=True, readonly=True, check_company=True,
                                 ondelete='restrict', string='상시 재고 감시')
    task_id = fields.Many2one('smb.replenishment.task', required=True, readonly=True, check_company=True,
                              ondelete='restrict', string='재고 보충 목표')
    state = fields.Selection([('reserved', '예약'), ('committed', '발주 확정'), ('released', '해제')],
                             required=True, readonly=True, string='예산 상태')
    amount_minor = fields.Char(required=True, readonly=True, string='보유 금액(KRW)')
    reserved_minor = fields.Char(required=True, readonly=True, string='최초 예약 금액(KRW)')
    released_reason = fields.Char(readonly=True, string='해제 사유 코드')
    released_reason_label = fields.Char(compute='_compute_reason_label', string='해제 사유')

    _task_unique = models.Constraint('UNIQUE(task_id)', 'This task already has a shared budget hold.')

    @api.depends('released_reason')
    def _compute_reason_label(self):
        # The code is the task's reason or status, so the owner reads the same words the task screen uses.
        task_fields = self.env['smb.replenishment.task']._fields
        labels = dict(task_fields['status']._description_selection(self.env))
        labels.update(task_fields['reason']._description_selection(self.env))
        for hold in self:
            hold.released_reason_label = labels.get(hold.released_reason, hold.released_reason or '')

    def _set(self, values):
        if set(values) - ALLOWED_FIELDS:
            raise ControlError('budget_hold_field_immutable')
        hold = self.ensure_one()
        state = values.get('state', hold.state)
        if 'state' in values:
            rule(contract.check_transition, hold.state, state)
        if 'amount_minor' in values and state in contract.ACTIVE_STATES:
            # The new value must fit beside every other hold, so a direct call cannot overspend the budget.
            amount = money(values['amount_minor'])
            others = hold.monitor_id._hold_pairs(exclude=hold)
            if not contract.can_reserve(int(hold.monitor_id.shared_budget_minor), others, amount):
                raise ControlError('shared_budget_exhausted')
        return super()._set(values)

    @api.model
    def _reserve(self, monitor, task, amount):
        """Reserve value for a new task; the caller already holds the monitor row lock."""
        hold = self._make(monitor.store_id, {'monitor_id': monitor.id, 'task_id': task.id, 'state': 'reserved',
                                              'amount_minor': str(amount), 'reserved_minor': str(amount)})
        task._set({'budget_hold_id': hold.id})
        hold._record('replenishment.monitor_budget_reserved')
        return hold

    def _commit(self, total):
        """Turn the reservation into the real purchase value, within the budget that is still unused."""
        hold = self.ensure_one()
        amount = rule(contract.commit_amount, int(hold.amount_minor), total, hold.monitor_id._budget_remaining())
        hold._set({'state': 'committed', 'amount_minor': str(amount)})
        hold._record('replenishment.monitor_budget_committed')
        return hold

    def _settle(self):
        """Release what a finished task did not spend; a purchase that received stock stays committed."""
        for hold in self:
            purchase = hold.task_id.purchase_id.sudo()
            received = sum(purchase.order_line.mapped('qty_received')) if purchase else 0
            target = rule(contract.settle_on_terminal, hold.state, purchase.state if purchase else None, received)
            if target:
                hold._set({'state': target, 'released_reason': hold.task_id.reason or hold.task_id.status})
                hold._record('replenishment.monitor_budget_released')

    def _record(self, kind):
        hold = self.ensure_one()
        return hold._event(kind, {'monitor_ref': hold.monitor_id.public_id, 'task_ref': hold.task_id.public_id,
            'hold_ref': hold.public_id, 'state': hold.state, 'amount_minor': hold.amount_minor,
            'reserved_minor': hold.reserved_minor, 'reason': hold.released_reason or None})
