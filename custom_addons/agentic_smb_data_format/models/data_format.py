from odoo import fields, models
from odoo.exceptions import UserError

from odoo.addons.agentic_smb.api.records import atomic, role
from odoo.addons.agentic_smb.api.registries import config_validator


@config_validator('data_format')
def _validate_tracked_format(item):
    model = item.env['smb.data.format'].sudo()
    root = model.browse(item.source_id).exists()
    if not root or root.store_id != item.store_id:
        return ('data_format_source_missing',)
    latest = root._latest()
    names = [column.field_name for column in latest.column_ids if not column.ignored]
    if latest.target_model not in item.env or any(not name or name not in item.env[latest.target_model]._fields for name in names):
        return ('data_format_field_missing',)
    return ()


class DataFormat(models.Model):
    _name = 'smb.data.format'
    _inherit = 'smb.control.record'
    _description = '기억한 자료 형식'
    _rec_name = 'name'
    _order = 'revision desc, id desc'

    name = fields.Char(required=True, readonly=True)
    target_model = fields.Char(required=True, readonly=True)
    signature = fields.Char(required=True, readonly=True, index=True)
    revision = fields.Integer(required=True, readonly=True)
    root_format_id = fields.Many2one('smb.data.format', readonly=True, ondelete='restrict', check_company=True)
    column_ids = fields.One2many('smb.data.format.column', 'format_id', readonly=True)

    _revision_unique = models.Constraint('UNIQUE(store_id, target_model, signature, revision)', 'A format revision must be unique.')

    @atomic
    def _remember(self, session):
        session._scope()
        role(self.env, 'manager')
        columns = session._checked_columns()
        domain = [('store_id', '=', session.store_id.id), ('target_model', '=', session.target_model), ('signature', '=', session.signature)]
        previous = self.search(domain, limit=1)
        if previous:
            previous._lock()
            old = [(item.position, item.field_name or '', item.ignored) for item in previous.column_ids]
            if old == [(item.position, item.field_name or '', item.ignored) for item in columns]:
                return previous
        fmt = self._make(session.store_id, {'name': session.filename, 'target_model': session.target_model,
                                             'signature': session.signature, 'revision': previous.revision + 1,
                                             'root_format_id': (previous.root_format_id or previous).id})
        for item in columns:
            self.env['smb.data.format.column']._make(session.store_id, {'format_id': fmt.id, 'position': item.position,
                'heading': item.heading, 'field_name': item.field_name, 'ignored': item.ignored})
        fmt._track_change()
        return fmt

    def _latest(self):
        self.ensure_one()
        return self.search([('store_id', '=', self.store_id.id), ('target_model', '=', self.target_model),
                            ('signature', '=', self.signature)], limit=1)

    def _track_change(self):
        root = self.root_format_id or self
        payload = {'name': self.name, 'target': self.target_model, 'signature': self.signature, 'revision': self.revision,
                   'columns': [[row.position, row.heading, row.field_name or '', row.ignored] for row in self.column_ids]}
        self.env['smb.config.item']._track_source(self.store_id, 'data_format', root.public_id, payload, root)
        self._event('data_format.remembered', {'format_ref': self.public_id, 'revision': self.revision})

    @atomic
    def _edit(self, *, name=None, changed_field=None, new_field=None, new_heading=None, ignored=None):
        current = self._scope(active=True)
        role(self.env, 'manager')
        current._lock()
        if current != current._latest():
            raise UserError(self.env._('새 개정이 생겼습니다. 최신 형식을 열어 다시 고치세요.'))
        next_name = (name or current.name).strip()
        if not 1 <= len(next_name) <= 160:
            raise UserError(self.env._('기억한 형식의 이름은 160자 이내로 적으세요.'))
        fmt = self._make(current.store_id, {'name': next_name, 'target_model': current.target_model,
                        'signature': current.signature, 'revision': current.revision + 1,
                        'root_format_id': (current.root_format_id or current).id})
        for column in current.column_ids:
            mapping = {'heading': column.heading, 'field_name': column.field_name, 'ignored': column.ignored}
            if changed_field and changed_field == column.field_name:
                mapping.update(heading=new_heading or column.heading, field_name=new_field or column.field_name,
                               ignored=column.ignored if ignored is None else ignored)
            self.env['smb.data.format.column']._make(fmt.store_id, dict(mapping, format_id=fmt.id, position=column.position))
        fmt._track_change()
        return fmt

    def action_edit(self):
        self._scope(active=True)
        role(self.env, 'manager')
        return {'type': 'ir.actions.act_window', 'res_model': 'smb.data.format.edit', 'views': [(False, 'form')], 'target': 'new',
                'context': {'default_format_id': self.id}}

    def action_export(self):
        self._scope()
        return {'type': 'ir.actions.act_url', 'url': f'/smb/v1/data_format/{self.id}/spreadsheet', 'target': 'download'}


class DataFormatColumn(models.Model):
    _name = 'smb.data.format.column'
    _inherit = 'smb.control.record'
    _description = '기억한 자료 형식의 열'
    _order = 'position'

    format_id = fields.Many2one('smb.data.format', required=True, readonly=True, check_company=True, ondelete='restrict')
    position = fields.Integer(required=True, readonly=True)
    heading = fields.Char(required=True, readonly=True)
    field_name = fields.Char(readonly=True)
    ignored = fields.Boolean(readonly=True)
