from odoo import api, fields, models


class McpIssueWizard(models.TransientModel):
    _name = 'smb.mcp.issue'
    _description = '외부 Agent 연결 만들기'

    name = fields.Char(required=True, string='연결 이름')
    store_id = fields.Many2one('smb.store', required=True, string='사업장')
    days = fields.Integer(default=1, required=True, string='유효 기간(일)')
    url = fields.Char(compute='_display_key', string='접속 주소')
    issued_key = fields.Char(compute='_display_key', string='접속 키')

    @api.depends_context('new_mcp_key')
    def _display_key(self):
        base = self.env['ir.config_parameter'].sudo().get_str('web.base.url').rstrip('/')
        for record in self:
            record.url = base + '/smb/mcp/v1'
            record.issued_key = self.env.context.get('new_mcp_key', '')

    def action_issue(self):
        self.ensure_one()
        self.check_access('read')
        key = self.env['smb.mcp.client']._issue(self.store_id, self.name, self.days)
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'target': 'new',
                'views': [(self.env.ref('agentic_smb_mcp.mcp_key_form').id, 'form')],
                'context': {'new_mcp_key': key}}
