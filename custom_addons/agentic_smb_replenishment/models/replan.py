from odoo import fields, models

from odoo.addons.agentic_smb.models.control_record import ControlError
from .. import portfolio_contract as contract
from .budget import rule

TASK = 'smb.replenishment.task'


class ReplannedReplenishmentTask(models.Model):
    _inherit = TASK

    reason = fields.Selection(selection_add=[('superseded_by_replan', '대안 계획으로 교체')])
    replan_of_id = fields.Many2one(TASK, readonly=True, check_company=True, ondelete='restrict', string='교체한 이전 업무')
    replan_attempt = fields.Integer(readonly=True, default=0, string='재계획 횟수')

    def _as_payload(self):
        task = self._scope()
        return dict(super()._as_payload(), replan_of_task_ref=task.replan_of_id.public_id or None,
                    replan_attempt=task.replan_attempt)


class ReplannedMonitorLine(models.Model):
    _inherit = 'smb.replenishment.monitor.line'

    def _replan_view(self):
        """Why this product's current goal needs another supplier plan, and whether the server may carry it out.

        Returns None when the plan still holds. A 'blocker' means the server must leave the goal to the owner.
        """
        line = self._scope(active=True)
        task = line.current_task_id
        if not task or not line.monitor_id.portfolio_cost_limit_micro:
            return None
        failed = task.status == 'failed' and task.reason == 'replenishment_replan_required'
        if task.status not in ('active', 'waiting') and not failed:
            return None
        inventory = task._inventory()
        if inventory['free'] >= int(line.target_qty):
            return None
        supplier = task._supplier()
        current = next((item for item in line.environment_id._supplier_candidates()
                        if item['supplier_id'] == supplier.id), None)
        if current is None:
            return None
        purchase = task.purchase_id.sudo()
        state = purchase.state if purchase else None
        reason = rule(contract.replan_trigger, current['status'], current['selectable'], state, failed)
        if not reason:
            return None
        facts = task._facts()['purchase']
        arrivals = len(task.arrival_ids)
        blocker = rule(contract.replan_blocker, state, facts['ordered_qty'], facts['received_qty'], arrivals,
                       inventory['incoming'], task.replan_attempt)
        hold = task.budget_hold_id
        release = int(hold.amount_minor) if hold.state in contract.ACTIVE_STATES else 0
        return {'task_ref': task.public_id, 'reason': reason, 'previous_supplier_id': supplier.id,
            'attempt': task.replan_attempt, 'purchase_state': state, 'ordered_qty': facts['ordered_qty'],
            'received_qty': facts['received_qty'], 'arrivals': arrivals, 'release_minor': str(release),
            'blocker': blocker}

    def _supersede(self, run):
        """Cancel the unreceived purchase of the current goal and retire the goal for its replacement.

        The caller holds the monitor lock and has checked the portfolio facts; this repeats the safety
        checks because a native purchase is cancelled here and the cancellation cannot be taken back.
        """
        line = self._scope(active=True)
        task = line.current_task_id
        view = line._replan_view()
        if not view or view['blocker'] or view['task_ref'] != task.public_id:
            raise ControlError('replan_not_allowed')
        task._lock()
        purchase = task.purchase_id.sudo()
        if task.status in ('active', 'waiting'):
            if purchase and purchase.state == 'purchase':
                purchase.with_env(task._owner_env()).button_cancel()
                purchase.invalidate_recordset()
                if purchase.state != 'cancel':
                    raise ControlError('native_purchase_cancel_failed')
            # The terminal write also releases the goal's budget hold, because its purchase is cancelled unreceived.
            task._set({'status': 'cancelled', 'reason': 'superseded_by_replan', 'authorization_active': False,
                       'active_key': False, 'revision': task.revision + 1, 'next_action_at': False})
        cancelled = {'purchase_id': purchase.id, 'state': purchase.state} if purchase else None
        run._event('portfolio.replan_superseded', {'run_ref': run.public_id, 'monitor_ref': line.monitor_id.public_id,
            'line_ref': line.public_id, 'task_ref': task.public_id, 'reason': view['reason'],
            'purchase_cancelled': bool(cancelled and cancelled['state'] == 'cancel'),
            'released_minor': view['release_minor']})
        return {'task': task, 'cancelled_purchase': cancelled, 'released_minor': view['release_minor']}
