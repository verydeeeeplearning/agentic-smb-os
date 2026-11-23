from odoo import fields, models


class ControlEventLab(models.Model):
    _inherit = 'smb.control.event'

    goal_id = fields.Many2one('smb.goal', readonly=True, ondelete='restrict', check_company=True)
    operation_id = fields.Many2one('smb.operation', readonly=True, ondelete='restrict', check_company=True)
