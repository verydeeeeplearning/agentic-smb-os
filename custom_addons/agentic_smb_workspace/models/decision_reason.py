from odoo import fields, models


class DecisionReason(models.TransientModel):
    _name = 'smb.decision.reason'
    _description = '결정 거절 이유'

    notice_id = fields.Many2one('smb.decision.notice', required=True, readonly=True)
    reason = fields.Text(required=True, string='이유')

    def action_decline(self):
        self.ensure_one()
        self.check_access('read')
        self.notice_id._act('decline', {'reason': self.reason})
        return {'type': 'ir.actions.act_window_close'}
