from odoo import fields, models
from odoo.exceptions import UserError

from odoo.addons.agentic_smb.api.records import atomic, digest, role

from .. import data_format_rules as rules


class DataFormatEdit(models.TransientModel):
    _name = 'smb.data.format.edit'
    _description = '기억한 자료 형식 고치기'

    format_id = fields.Many2one('smb.data.format', required=True, readonly=True, ondelete='cascade')
    operation = fields.Selection([('rename', '표시 이름 변경'), ('add_choice', '선택 값 추가'), ('hide_choice', '선택 값 숨기기'),
        ('hide_field', '항목 숨기기'), ('convert', '형식 변환')], required=True, default='rename', string='할 일')
    field_name = fields.Char(string='기존 항목 코드')
    label = fields.Char(string='표시 이름')
    choice = fields.Char(string='선택 값 코드')
    new_field = fields.Char(string='새 항목 코드')
    new_type = fields.Selection([(kind, kind) for kind in rules.CREATE_FIELD_TYPES if kind not in ('many2one', 'selection')],
                                string='바꿀 형식')
    preview = fields.Text(readonly=True, string='미리보기')
    fingerprint = fields.Char(readonly=True)

    def _format(self):
        self.ensure_one()
        self.check_access('read')
        role(self.env, 'manager')
        fmt = self.format_id._scope(active=True)
        if self.field_name and self.field_name not in fmt.column_ids.mapped('field_name'):
            raise UserError(self.env._('이 자료 형식에서 사용하는 항목을 고르세요.'))
        return fmt

    def _values(self, fmt, *, lock=False):
        if not self.field_name or not self.new_type:
            raise UserError(self.env._('기존 항목과 바꿀 형식을 모두 입력하세요.'))
        revisions = fmt.search([('store_id', '=', fmt.store_id.id), ('target_model', '=', fmt.target_model), ('signature', '=', fmt.signature)])
        source = self.env['smb.data.import.batch'].search([('format_id', 'in', revisions.ids),
            ('store_id', '=', fmt.store_id.id), ('status', '=', 'imported')])
        ids = sorted(set(source.sudo().line_ids.mapped('record_id')))
        target = self.env[fmt.target_model].with_context(allowed_company_ids=[fmt.company_id.id])
        records = target.search([('id', 'in', ids)])
        if lock and records:
            records.lock_for_update()
        converted, invalid = [], []
        for record in records:
            raw = record[self.field_name]
            if hasattr(raw, 'display_name'):
                raw = raw.display_name or ''
            try:
                normalized = rules.interpret(raw if raw is not False else '', self.new_type, year=fields.Date.context_today(self).year)
                if self.new_type == 'boolean' and normalized:
                    normalized = normalized == 'True'
            except ValueError:
                invalid.append(record.id)
            else:
                converted.append((record.id, normalized or False))
        return converted, invalid

    def _proof(self, values, invalid):
        return digest([self.format_id.id, self.operation, self.field_name, self.new_type, self.new_field, self.label, values, invalid])

    def action_preview(self):
        fmt = self._format()
        if self.operation != 'convert':
            raise UserError(self.env._('형식 변환을 고른 뒤 미리보기를 실행하세요.'))
        values, invalid = self._values(fmt)
        self.write({'preview': f'변환할 기록 {len(values)}건 · 변환할 수 없는 기록 {len(invalid)}건\n' + ', '.join(map(str, invalid)),
                    'fingerprint': self._proof(values, invalid)})
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'views': [(False, 'form')], 'target': 'new'}

    @atomic
    def action_confirm(self):
        fmt = self._format()
        fmt._lock()
        if fmt._latest() != fmt:
            raise UserError(self.env._('최신 개정에서 다시 고치세요.'))
        service = self.env['smb.data.schema.service']
        label = (self.label or '').strip()
        if self.operation == 'rename':
            if not 1 <= len(label) <= 160:
                raise UserError(self.env._('표시 이름을 160자 이내로 입력하세요.'))
            if self.field_name and self.field_name.startswith('x_smb_'):
                service.rename_format_field(fmt, self.field_name, label)
            revision = fmt._edit(name=label if not self.field_name else None, changed_field=self.field_name, new_heading=label)
        elif self.operation in ('add_choice', 'hide_choice'):
            service.edit_format_choice(fmt, self.field_name, self.choice, label, hide=self.operation == 'hide_choice')
            revision = fmt._edit()
        elif self.operation == 'hide_field':
            service.hide_format_field(fmt, self.field_name)
            revision = fmt._edit(changed_field=self.field_name, ignored=True)
        else:
            values, invalid = self._values(fmt, lock=True)
            if not self.fingerprint or self.fingerprint != self._proof(values, invalid) or invalid:
                raise UserError(self.env._('변환할 수 없는 값을 확인하고 미리보기를 다시 실행하세요.'))
            try:
                name = rules.field_name(self.new_field, fmt.id, 1)
            except ValueError as error:
                raise UserError(str(error)) from error
            service.add_conversion_field(fmt, self.field_name, name, self.new_type, label or name)
            target = self.env[fmt.target_model].with_context(allowed_company_ids=[fmt.company_id.id])
            for record_id, value in values:
                target.browse(record_id).write({name: value})
            service.hide_format_field(fmt, self.field_name)
            revision = fmt._edit(changed_field=self.field_name, new_field=name, new_heading=label)
        return {'type': 'ir.actions.act_window', 'res_model': fmt._name, 'res_id': revision.id, 'views': [(False, 'form')], 'target': 'current'}
