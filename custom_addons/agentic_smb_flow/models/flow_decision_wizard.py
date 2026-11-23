from odoo import fields, models


class FlowDecisionWizard(models.TransientModel):
    _name = 'smb.flow.decision.wizard'
    _description = '업무 흐름 결정 이유'

    decision_id = fields.Many2one('smb.flow.decision', required=True, readonly=True, ondelete='cascade')
    action = fields.Selection([('decline', '거절'), ('withdraw', '철회')], required=True, readonly=True)
    reason = fields.Text(required=True, string='이유')

    def action_confirm(self):
        self.ensure_one()
        self.check_access('read')
        if self.action == 'decline':
            self.decision_id._decline(self.reason)
        else:
            self.decision_id._withdraw(self.reason)
        return {'type': 'ir.actions.act_window_close'}
