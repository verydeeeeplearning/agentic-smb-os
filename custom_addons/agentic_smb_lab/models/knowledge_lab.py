from odoo import fields, models


class KnowledgeQueryLab(models.Model):
    _inherit = 'smb.knowledge.query'

    goal_id = fields.Many2one('smb.goal', readonly=True, check_company=True, ondelete='restrict')
    run_id = fields.Many2one('smb.agent.run', readonly=True, check_company=True, ondelete='restrict')
