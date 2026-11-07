from odoo import fields, models


class SmbGoalRevision(models.TransientModel):
    _name = 'smb.goal.revision'
    _description = 'Revise an active synthetic goal deadline'

    goal_id = fields.Many2one('smb.goal', required=True, string='목표')
    expected_revision = fields.Integer(required=True, string='현재 수정 번호')
    due_at = fields.Datetime(required=True, string='변경 기한')

    def action_apply(self):
        self.ensure_one()
        self.check_access('read')
        self.goal_id._revise_deadline(self.due_at, self.expected_revision)
        return {'type': 'ir.actions.act_window_close'}
