from uuid import uuid4

from odoo import Command, fields, models

from odoo.addons.agentic_smb.api.records import ControlError, atomic

from ..accountant_rules import COLUMNS, MOVE_COLUMNS, MOVE_FIELDS, column_layout
from .accountant_export import check_accountant_role


def accountant_layout(fmt, store):
    if not fmt:
        return None
    fmt = fmt._scope(active=True)
    if fmt.target_model != 'account.move' or fmt.store_id != store:
        raise ControlError('accountant_format_invalid', 422)
    try:
        return column_layout([(None if col.ignored else MOVE_COLUMNS[col.field_name], col.heading)
                              for col in fmt.column_ids])
    except (KeyError, ValueError) as error:
        raise ControlError('accountant_format_invalid', 422) from error


class AccountantFormat(models.Model):
    _inherit = 'smb.data.format'

    def action_edit(self):
        self.ensure_one()
        if self.target_model != 'account.move':
            return super().action_edit()
        latest = self._scope(active=True)._latest()
        check_accountant_role(latest.store_id, ('R1', 'R3'))
        return {'type': 'ir.actions.act_window', 'res_model': 'smb.accountant.format.wizard', 'views': [(False, 'form')],
                'target': 'new', 'context': {'default_format_id': latest.id, 'default_store_id': latest.store_id.id,
                    'default_name': latest.name, 'default_line_ids': [Command.create({
                        'position': col.position, 'heading': col.heading,
                        'column_key': MOVE_COLUMNS.get(col.field_name) if not col.ignored else False}) for col in latest.column_ids]}}


class AccountantFormatWizard(models.TransientModel):
    _name = 'smb.accountant.format.wizard'
    _description = '세무사 표의 열 구성'

    name = fields.Char(required=True, string='형식 이름')
    store_id = fields.Many2one('smb.store', required=True, string='사업장')
    format_id = fields.Many2one('smb.data.format', readonly=True)
    sample = fields.Binary(string='견본 파일', attachment=False)
    filename = fields.Char()
    line_ids = fields.One2many('smb.accountant.format.line', 'wizard_id', string='열')

    def action_read_headers(self):
        self.ensure_one()
        self.check_access('write')
        check_accountant_role(self.store_id, ('R1', 'R3'))
        if not self.sample or not self.filename:
            raise ControlError('accountant_sample_required', 422)
        headers, _rows = self.env['smb.data.import.adapter'].read_sheet(self.filename, bytes(self.sample), 'account.move')
        keys = {value: key for key, value in COLUMNS.items()}
        self.write({'sample': False, 'filename': False, 'line_ids': [Command.clear(), *(
            Command.create({'position': position, 'heading': heading.strip(), 'column_key': keys.get(heading.strip())})
            for position, heading in enumerate(headers, 1) if heading.strip())]})
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'views': [(False, 'form')], 'target': 'new'}

    @atomic
    def action_save(self):
        self.ensure_one()
        self.check_access('read')
        check_accountant_role(self.store_id, ('R1', 'R3'))
        if not 1 <= len(self.name.strip()) <= 160 or len(self.line_ids) > 128:
            raise ControlError('accountant_format_invalid', 422)
        model = self.env['smb.data.format']
        previous = self.format_id
        if previous:
            accountant_layout(previous, self.store_id)
            previous._lock()
            if previous._latest() != previous:
                raise ControlError('accountant_format_stale', 409)
        try:
            columns = column_layout([(line.column_key or None, line.heading) for line in self.line_ids.sorted('position')])
        except ValueError as error:
            raise ControlError('accountant_format_invalid', 422) from error
        fmt = model._make(self.store_id, {'name': self.name.strip(), 'target_model': 'account.move',
            'signature': previous.signature or str(uuid4()), 'revision': previous.revision + 1,
            'root_format_id': (previous.root_format_id or previous).id})
        for position, (key, heading) in enumerate(columns, 1):
            self.env['smb.data.format.column']._make(self.store_id, {'format_id': fmt.id, 'position': position,
                'heading': heading, 'field_name': MOVE_FIELDS.get(key), 'ignored': key is None})
        fmt._track_change()
        return {'type': 'ir.actions.act_window', 'res_model': fmt._name, 'res_id': fmt.id,
                'views': [(False, 'form')], 'target': 'current'}


class AccountantFormatLine(models.TransientModel):
    _name = 'smb.accountant.format.line'
    _description = '세무사 표의 열'
    _order = 'position,id'

    wizard_id = fields.Many2one('smb.accountant.format.wizard', required=True, ondelete='cascade')
    position = fields.Integer(default=10)
    heading = fields.Char(required=True, string='열 이름')
    column_key = fields.Selection(list(COLUMNS.items()), string='장부 항목')
