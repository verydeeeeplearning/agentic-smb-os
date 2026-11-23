from datetime import timedelta
from uuid import uuid4

from odoo import api, fields, models

from odoo.addons.agentic_smb.api.records import now

from ..accountant_rules import prior_period
from .accountant_export import accountant_today, check_accountant_role
from .accountant_format import accountant_layout


def show(record, *, target='current'):
    return {'type': 'ir.actions.act_window', 'res_model': record._name, 'res_id': record.id,
            'views': [(False, 'form')], 'target': target}


class AccountantPeriod(models.AbstractModel):
    _name = 'smb.accountant.period'
    _description = '세무사 자료 기간'

    store_id = fields.Many2one('smb.store', required=True, string='사업장')
    shortcut = fields.Selection([('month', '지난달'), ('quarter', '지난 분기'), ('half', '지난 반기')],
                                default='month', string='기간')
    start = fields.Date(required=True, string='시작일')
    end = fields.Date(required=True, string='종료일')
    scope = fields.Selection('_scope_options', default='accounting', required=True, string='자료 범위')
    format_id = fields.Many2one('smb.data.format', string='열 구성')

    @api.model
    def _scope_options(self):
        result = [('accounting', '회계')]
        if 'agentic_smb_accountant_work' in self.env.registry._init_modules:
            result += [('work', '근무'), ('both', '회계와 근무')]
        return result

    @api.onchange('store_id', 'shortcut')
    def _set_period(self):
        if self.store_id and self.shortcut:
            self.start, self.end = prior_period(accountant_today(self.store_id), self.shortcut)


class AccountantExportWizard(models.TransientModel):
    _name = 'smb.accountant.export.wizard'
    _inherit = 'smb.accountant.period'
    _description = '세무사 자료 만들기'

    def action_build(self):
        self.ensure_one()
        self.check_access('read')
        layout = accountant_layout(self.format_id, self.store_id)
        return show(self.env['smb.accountant.export']._build(self.store_id, self.start, self.end, scope=self.scope, layout=layout))


class AccountantGrantWizard(models.TransientModel):
    _name = 'smb.accountant.grant.wizard'
    _inherit = 'smb.accountant.period'
    _description = '세무사에게 자료 접근 맡기기'

    partner_id = fields.Many2one('res.partner', required=True, string='세무사 거래처')
    expires_at = fields.Datetime(default=lambda self: now(self.env) + timedelta(days=30), required=True, string='접근 기한')
    request_key = fields.Char(default=lambda self: str(uuid4()), readonly=True)

    def action_grant(self):
        self.ensure_one()
        self.check_access('read')
        return show(self.env['smb.accountant.grant']._grant(
            self.store_id, self.partner_id, self.scope, self.start, self.end, self.expires_at, self.request_key, fmt=self.format_id))


class AccountantRevokeWizard(models.TransientModel):
    _name = 'smb.accountant.revoke.wizard'
    _description = '세무사 자료 접근 철회'

    grant_id = fields.Many2one('smb.accountant.grant', required=True, readonly=True, ondelete='cascade')
    reason = fields.Char(required=True, string='철회 이유')

    def action_revoke(self):
        self.ensure_one()
        self.check_access('read')
        return show(self.grant_id._revoke(self.reason))


class AccountantGrantActions(models.Model):
    _inherit = 'smb.accountant.grant'

    def action_revoke(self):
        self._scope(active=True)
        check_accountant_role(self.store_id, ('R1',))
        return {'type': 'ir.actions.act_window', 'res_model': 'smb.accountant.revoke.wizard', 'views': [(False, 'form')],
                'target': 'new', 'context': {'default_grant_id': self.id}}

