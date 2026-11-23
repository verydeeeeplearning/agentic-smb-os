from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.addons.agentic_smb.api.records import ControlError, atomic
from odoo.addons.agentic_smb.api.registries import HOME_NUMBERS, widgets_for

from .home import DECISIONS, NUMBER_KEYS, OWNER_LAYOUT, TASKS


class RoleHomeLayout(models.Model):
    _inherit = 'smb.role.template'

    home_number_keys = fields.Json(readonly=True, default=lambda self: list(NUMBER_KEYS))
    home_layout_initialized = fields.Boolean(readonly=True, default=False, copy=False)

    @api.model_create_multi
    def create(self, values):
        templates = super().create(values)
        templates._apply_home_defaults()
        return templates

    def _apply_home_defaults(self):
        if not self.env.su:
            raise AccessError(self.env._('역할 설정 초기화는 설치 과정에서만 할 수 있습니다.'))
        for template in self.filtered(lambda item: not item.home_layout_initialized):
            codes = set(template.function_ids.mapped('code'))
            defaults = OWNER_LAYOUT if 'R1' in codes else (DECISIONS, TASKS) if 'R2' in codes else (TASKS,)
            template.write({'home_layout_initialized': True, 'widget_keys': template.widget_keys or list(defaults)})

    @api.model
    def _setup_home_defaults(self):
        self.with_context(active_test=False).search([('home_layout_initialized', '=', False)])._apply_home_defaults()

    def action_edit_home_layout(self):
        self.ensure_one()
        self.check_access('read')
        if not self.env.user.has_group('agentic_smb.group_smb_role_admin'):
            raise AccessError(self.env._('역할 관리자만 오늘 화면을 설정할 수 있습니다.'))
        keys = self.widget_keys or []
        defaults = {f'default_widget_{i}': key for i, key in enumerate(keys, 1)}
        defaults.update({f'default_number_{i}': key for i, key in enumerate(self.home_number_keys or NUMBER_KEYS, 1)})
        return {'type': 'ir.actions.act_window', 'name': self.env._('오늘 화면 설정'),
                'res_model': 'smb.home.layout.wizard', 'views': [(False, 'form')], 'target': 'new',
                'context': {'default_template_id': self.id, **defaults}}

    @atomic
    def _set_home_layout(self, widgets, numbers):
        if len(numbers) != 3 or set(numbers) != set(NUMBER_KEYS):
            raise ControlError('home_number_selection_invalid', 422)
        self._set_widgets(widgets)
        self.sudo().write({'home_number_keys': numbers, 'home_layout_initialized': True})


class HomeLayoutWizard(models.TransientModel):
    _name = 'smb.home.layout.wizard'
    _description = '역할별 오늘 화면 설정'

    template_id = fields.Many2one('smb.role.template', string='역할', required=True, readonly=True)
    widget_1 = fields.Selection('_widget_options', string='첫 번째')
    widget_2 = fields.Selection('_widget_options', string='두 번째')
    widget_3 = fields.Selection('_widget_options', string='세 번째')
    widget_4 = fields.Selection('_widget_options', string='네 번째')
    number_1 = fields.Selection('_number_options', string='첫 번째 숫자')
    number_2 = fields.Selection('_number_options', string='두 번째 숫자')
    number_3 = fields.Selection('_number_options', string='세 번째 숫자')

    @api.model
    def _widget_options(self):
        return [(key, self.env._(widget.title)) for key, widget in widgets_for(self.env).items()]

    @api.model
    def _number_options(self):
        return [(key, self.env._(title)) for key, title, _unit in HOME_NUMBERS]

    def action_apply(self):
        self.ensure_one()
        self.check_access('read')
        widgets = [key for key in (self.widget_1, self.widget_2, self.widget_3, self.widget_4) if key]
        try:
            self.template_id._set_home_layout(widgets, [self.number_1, self.number_2, self.number_3])
        except ControlError as error:
            raise UserError(self.env._('이 역할에 맞는 화면을 중복 없이 고르고 아침 숫자 세 가지의 순서를 정해 주세요.')) from error
        return {'type': 'ir.actions.act_window_close'}
