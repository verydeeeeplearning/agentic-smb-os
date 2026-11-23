from uuid import uuid4

from odoo import api, fields, models
from odoo.exceptions import UserError

from .control_record import ControlError


def _role_error(env, error):
    messages = {
        'role_admin_required': env._('직원 역할을 관리할 권한이 필요합니다.'),
        'owner_role_required': env._('대표만 대표 역할과 설정 권한을 관리할 수 있습니다.'),
        'last_owner_role': env._('회사에 대표가 한 명 이상 있어야 합니다.'),
        'role_store_scope_unavailable': env._('관리할 수 있는 사업장만 지정할 수 있습니다.'),
        'role_store_scope_invalid': env._('역할 범위에 맞게 사업장을 선택하세요.'),
        'role_requires_internal_person': env._('사용 중인 내부 직원 계정을 선택하세요.'),
        'invalid_role_functions': env._('업무를 하나 이상 선택하세요. 대표 역할에는 운영과 설정 권한이 필요합니다.'),
        'role_request_conflict': env._('역할 지정 내용이 바뀌었습니다. 창을 다시 열어 주세요.'),
    }
    return UserError(messages.get(error.code, env._('이 역할 변경을 처리할 수 없습니다.')))


class RoleGrantWizard(models.TransientModel):
    _name = 'smb.role.grant.wizard'
    _description = '직원 역할 지정'

    company_id = fields.Many2one('res.company', default=lambda self: self.env.company, required=True)
    user_id = fields.Many2one('res.users', string='직원', required=True)
    template_id = fields.Many2one('smb.role.template', string='역할', required=True)
    store_ids = fields.Many2many('smb.store', string='사업장')
    scope = fields.Selection(related='template_id.scope')
    group_summary = fields.Text(compute='_compute_group_summary', string='적용하는 권한')
    request_key = fields.Char(default=lambda self: str(uuid4()), readonly=True, required=True)

    @api.depends('template_id.function_ids', 'store_ids', 'scope')
    def _compute_group_summary(self):
        roles = self.env['smb.role.assignment']
        for wizard in self:
            groups = roles._group_ids({name for func in wizard.template_id.function_ids for name in func.group_xmlids})
            stores = self.env._('전체 사업장') if wizard.scope == 'company' else ', '.join(wizard.store_ids.mapped('name'))
            wizard.group_summary = '\n'.join(filter(None, (', '.join(sorted(groups.mapped('name'))), stores)))

    def action_grant(self):
        self.ensure_one()
        self.check_access('read')
        try:
            self.env['smb.role.assignment']._grant(self.user_id, self.template_id, self.store_ids, self.request_key)
        except ControlError as error:
            raise _role_error(self.env, error) from error
        return {'type': 'ir.actions.act_window_close'}


class RoleEditWizard(models.TransientModel):
    _name = 'smb.role.template.edit.wizard'
    _description = '역할 업무 변경'

    template_id = fields.Many2one('smb.role.template', string='역할', required=True, readonly=True)
    function_ids = fields.Many2many('smb.job.function', string='업무', required=True)

    def action_save(self):
        self.ensure_one()
        self.check_access('read')
        try:
            self.template_id._set_functions(self.function_ids)
        except ControlError as error:
            raise _role_error(self.env, error) from error
        return {'type': 'ir.actions.act_window_close'}


class RoleAssignment(models.Model):
    _inherit = 'smb.role.assignment'

    def action_revoke(self):
        self.ensure_one()
        self.check_access('read')
        try:
            self._revoke()
        except ControlError as error:
            raise _role_error(self.env, error) from error
        return True


class Users(models.Model):
    _inherit = 'res.users'

    smb_has_role = fields.Boolean(compute='_compute_smb_has_role', groups='base.group_erp_manager')

    def _compute_smb_has_role(self):
        assigned = self.env['smb.role.assignment'].sudo().search([
            ('user_id', 'in', self.ids), ('company_id', 'in', self.env.companies.ids), ('active', '=', True),
        ]).user_id
        for user in self:
            user.smb_has_role = user in assigned
