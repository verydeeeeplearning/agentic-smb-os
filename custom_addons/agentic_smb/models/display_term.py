from odoo import api, fields, models
from odoo.exceptions import AccessError

from .control_record import ControlError, atomic, now


class DisplayTerm(models.Model):
    _name = 'smb.display.term'
    _description = '회사별 표시 이름'
    _order = 'key, revision desc'

    company_id = fields.Many2one('res.company', required=True, readonly=True, index=True, ondelete='restrict')
    key = fields.Selection([('site', '사업장')], required=True, readonly=True)
    name = fields.Char(required=True, readonly=True)
    active = fields.Boolean(default=True, readonly=True)
    revision = fields.Integer(required=True, readonly=True)
    changed_by_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    changed_at = fields.Datetime(required=True, readonly=True)

    _one_active_name = models.UniqueIndex('(company_id, key) WHERE active', 'Only one display name can be active.')
    _unique_revision = models.Constraint('UNIQUE(company_id, key, revision)', 'The display name revision is unique.')

    @api.model
    def _current(self, company, key):
        return self.search([('company_id', '=', company.id), ('key', '=', key), ('active', '=', True)], limit=1)

    @api.model
    def _term(self, key):
        if key != 'site':
            raise ControlError('display_term_unknown', 422)
        return self._current(self.env.company, key).name or self.env._('사업장')

    @api.model
    @atomic
    def _rename(self, key, name):
        company = self.env.company
        roles = self.env['smb.role.assignment']
        if not roles._has_function(self.env.user, company, 'R13'):
            raise ControlError('role_forbidden', 403)
        if key != 'site':
            raise ControlError('display_term_unknown', 422)
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 40 or not name.strip().isprintable():
            raise ControlError('display_term_name_invalid', 422)
        name = name.strip()
        roles._lock_company(company)
        model = self.sudo()
        old = model._current(company, key)
        if old and old.name == name:
            return old.with_env(self.env)
        if old:
            super(DisplayTerm, old).write({'active': False})
        return super(DisplayTerm, model).create({
            'company_id': company.id, 'key': key, 'name': name, 'revision': (old.revision or 1) + 1,
            'changed_by_id': self.env.uid, 'changed_at': now(self.env),
        }).with_env(self.env)

    @api.model_create_multi
    def create(self, values):
        raise AccessError(self.env._('회사 표시 이름은 변경 기능에서 바꿀 수 있습니다.'))

    def write(self, values):
        raise AccessError(self.env._('표시 이름 기록은 직접 편집할 수 없습니다.'))

    def unlink(self):
        raise AccessError(self.env._('표시 이름 기록은 삭제할 수 없습니다.'))
