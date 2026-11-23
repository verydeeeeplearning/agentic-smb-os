import hashlib
from uuid import uuid4

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from odoo.addons.agentic_smb.api.records import ControlError, atomic, digest, now
from odoo.addons.agentic_smb.api.profiles import BUILD_REQUEST_CAP_MICRO_USD

from .. import data_format_rules as rules
from .build_purposes import packet

_TARGET_LABELS = {'res.partner': '거래처', 'product.template': '상품', 'product.supplierinfo': '공급자 가격', 'hr.employee': '직원'}
_RELATIONS = frozenset(('res.partner', 'res.country', 'res.country.state', 'res.currency', 'product.template', 'product.product',
                        'product.category', 'uom.uom', 'account.payment.term', 'hr.department', 'hr.job'))
_EXCLUDED = frozenset(('id', 'company_id', 'x_company_id', 'display_name', 'access_token', 'active', 'user_ids', 'barcode'))


class ImportSession(models.TransientModel):
    _name = 'smb.data.import.session'
    _description = '가져올 자료의 준비'
    _transient_max_hours = 12

    store_id = fields.Many2one('smb.store', required=True, string='사업장', ondelete='cascade')
    target_model = fields.Selection(selection='_target_models', required=True, string='자료 종류')
    new_model_name = fields.Char(string='새 자료 종류의 코드')
    new_model_label = fields.Char(string='새 자료 종류의 이름')
    file = fields.Binary(string='파일', attachment=False)
    filename = fields.Char(string='파일 이름')
    signature = fields.Char(readonly=True)
    file_sha256 = fields.Char(readonly=True)
    row_map = fields.Json(readonly=True)
    row_count = fields.Integer(readonly=True, string='자료 행 수')
    column_ids = fields.One2many('smb.data.import.column', 'session_id', string='파일의 열')
    status = fields.Selection([('draft', '파일 선택'), ('mapping', '열 연결'), ('checked', '연결 확인')],
                              default='draft', required=True, readonly=True)
    recognized_format_id = fields.Many2one('smb.data.format', readonly=True, string='기억한 형식')
    field_help = fields.Text(readonly=True, string='연결 가능한 항목과 코드')
    build_request_id = fields.Many2one('smb.build.request', readonly=True, string='Agent 제안 요청', ondelete='set null')
    value_proposal = fields.Json(readonly=True)
    pending_schema = fields.Boolean(compute='_compute_pending_schema')
    build_allowance_known = fields.Boolean(compute='_compute_build_allowance')
    build_remaining_micro_usd = fields.Integer(compute='_compute_build_allowance', string='남은 제작 한도 (마이크로달러)')
    build_max_micro_usd = fields.Integer(compute='_compute_build_allowance', string='제안 1건의 최대 비용 (마이크로달러)')

    @api.depends('store_id', 'status', 'build_request_id')
    @api.depends_context('uid', 'company')
    def _compute_build_allowance(self):
        allowances = self.env['smb.build.allowance']
        for session in self:
            remaining = None
            if session.store_id and session.status in ('mapping', 'checked'):
                session._scope()
                remaining = allowances._remaining(session.store_id.company_id, now(self.env))
            session.build_allowance_known = remaining is not None
            session.build_remaining_micro_usd = remaining or 0
            session.build_max_micro_usd = BUILD_REQUEST_CAP_MICRO_USD

    @api.model
    def _target_models(self):
        models = [(name, _TARGET_LABELS[name]) for name in rules.TARGETS if name in self.env]
        if self.env.user.has_group('agentic_smb.group_smb_user'):
            custom = self.env['smb.data.schema.change'].search([('registry_model', '=', 'ir.model'), ('state', '=', 'active')])
            models.extend((name, self.env[name]._description) for name in sorted(set(custom.mapped('target_model'))) if name in self.env)
        if self.env.user.has_group('agentic_smb.group_smb_manager'):
            models.append(('new', '새 자료 종류'))
        return models

    @api.depends('target_model', 'column_ids.new_field_type', 'column_ids.field_name', 'column_ids.ignored')
    def _compute_pending_schema(self):
        for session in self:
            session.pending_schema = session.target_model == 'new' or any(row.new_field_type and not row.field_name and not row.ignored
                                                                           for row in session.column_ids)

    @api.model_create_multi
    def create(self, vals_list):
        for values in vals_list:
            if set(values) - {'store_id', 'target_model', 'file', 'filename', 'new_model_name', 'new_model_label'}:
                raise AccessError(self.env._('자료 준비 기록은 지정된 화면에서 만드세요.'))
        records = super().create(vals_list)
        for session in records:
            session._scope()
        return records

    def write(self, values):
        if set(values) == {'column_ids'} and all(command[0] == 1 and command[1] in self.column_ids.ids for command in values['column_ids']):
            self._scope()
            return super().write(values)
        allowed = {'store_id', 'target_model', 'file', 'filename', 'new_model_name', 'new_model_label'}
        if set(values) - allowed or self.filtered(lambda row: row.status != 'draft'):
            raise AccessError(self.env._('파일을 열고 나면 파일 내용과 사업장을 바꿀 수 없습니다.'))
        result = super().write(values)
        for session in self:
            session._scope()
        return result

    def _scope(self):
        self.ensure_one()
        self.check_access('read')
        if self.create_uid != self.env.user:
            raise AccessError(self.env._('본인이 올린 자료만 열 수 있습니다.'))
        self.env['smb.rule.service']._store(self.store_id)
        return self

    def _target(self):
        if self.target_model not in self.env or (self.target_model not in rules.TARGETS and not self._is_custom_target(self.target_model)):
            raise UserError(self.env._('지원하지 않는 자료 종류입니다.'))
        target = self.env[self.target_model].with_company(self.store_id.company_id)
        if not target.has_access('create'):
            raise UserError(self.env._('이 자료 종류에 새 기록을 추가할 권한이 필요합니다.'))
        return target

    def _candidate_fields(self):
        if self.target_model == 'new':
            return {'x_name': {'string': '이름', 'type': 'char'}}
        return {name: info for name, info in self._target().fields_get(attributes=['string', 'type', 'readonly', 'relation']).items()
                if name not in _EXCLUDED and not info.get('readonly') and info['type'] in rules.FIELD_TYPES
                and (info['type'] != 'many2one' or info['relation'] in _RELATIONS)}

    def _is_custom_target(self, name):
        return name.startswith('x_smb_') and bool(self.env['smb.data.schema.change'].search_count([
            ('target_model', '=', name), ('registry_model', '=', 'ir.model'), ('store_id', '=', self.store_id.id), ('state', '=', 'active')], limit=1))

    def _checked_columns(self):
        candidates = self._candidate_fields()
        seen = set()
        for column in self.column_ids:
            if column.ignored:
                continue
            field = column.field_name
            if column.status not in ('auto_matched', 'checked') or field not in candidates or field in seen:
                raise UserError(self.env._('각 열을 항목 하나에 연결하거나 가져오지 않도록 선택하세요.'))
            seen.add(field)
        if not seen:
            raise UserError(self.env._('가져올 열이 하나 이상 필요합니다.'))
        return self.column_ids

    def _unmapped_columns(self):
        return self.column_ids.filtered(lambda row: not row.ignored and row.status in ('unmatched', 'proposed'))

    def _available_mapping_fields(self):
        reserved = set(self.column_ids.filtered(lambda row: not row.ignored and row.status in ('auto_matched', 'checked')).mapped('field_name'))
        return {name: info for name, info in self._candidate_fields().items() if name not in reserved}

    def _unresolved_terms(self):
        result = {}
        candidates = self._candidate_fields()
        rule_service = self.env['smb.rule.service']
        for column in self.column_ids.filtered(lambda row: not row.ignored and row.field_name in candidates):
            kind = candidates[column.field_name]['type']
            if kind not in ('date', 'integer', 'float', 'monetary'):
                continue
            for _number, cells in self.row_map:
                text = cells[column.position].strip()
                if not text or len(text) > 50 or rules.evidence_value(text) != text:
                    continue
                try:
                    rules.interpret(text, kind, year=self.create_date.year)
                except ValueError:
                    if text not in (column.confirmed_values or {}) and not rule_service.interpret(self.store_id, text)['value']:
                        result[text] = None
                    if len(result) >= 10:
                        return list(result)
        return list(result)

    @atomic
    def _request_proposal(self, purpose):
        self._scope()
        self._lock()
        if self.status not in ('mapping', 'checked'):
            raise UserError(self.env._('파일을 먼저 연 뒤 제안을 요청하세요.'))
        if self.build_request_id and self.build_request_id._payload()['status'] in ('queued', 'running', 'proposed'):
            return self.build_request_id
        if purpose == 'import_mapping':
            columns = self._unmapped_columns()
            if not columns:
                raise UserError(self.env._('연결을 제안할 열이 없습니다.'))
            candidates = self._available_mapping_fields()
            model_input = {'target': self.target_model, 'allowed_new_types': list(rules.CREATE_FIELD_TYPES),
                           'allowed_fields': [[name, detail['type']] for name, detail in candidates.items()],
                           'columns': [{'position': column.position, 'heading': rules.evidence_value(column.heading),
                                        'examples': rules.samples((cells for _line, cells in self.row_map), column.position)}
                                       for column in columns]}
        else:
            terms = self._unresolved_terms()
            if not terms:
                raise UserError(self.env._('뜻을 해석할 값이 없습니다.'))
            model_input = {'terms': terms}
        try:
            request = self.env['smb.build.request']._new(self.store_id, purpose, packet(purpose, model_input), str(uuid4()),
                                                        source_ref=str(self.id))
        except ControlError as error:
            if error.code == 'build_allowance_exhausted':
                raise UserError(self.env._('이번 달 제작 한도를 다 썼습니다. 열을 직접 연결할 수 있습니다.')) from error
            if error.code == 'invalid_build_input':
                raise UserError(self.env._('제안에 필요한 자료가 너무 큽니다. 열 일부를 직접 연결하고 다시 요청하세요.')) from error
            raise
        self._update({'build_request_id': request.id})
        return request

    def _apply_columns(self, proposal):
        self._lock()
        by_position = {row.position: row for row in self._unmapped_columns()}
        for item in proposal['columns']:
            column = by_position[item['position']]
            column._update({'field_name': item['field'] or False, 'new_field_type': item['field_type'] or False,
                            'question': item['question'] or False, 'ignored': item['action'] == 'ignore', 'status': 'proposed'})

    def action_request_mapping(self):
        self._request_proposal('import_mapping')
        return self._form()

    def action_request_values(self):
        self._request_proposal('value_interpretation')
        return self._form()

    def action_view_proposal(self):
        self._scope()
        self.build_request_id._owner()
        return {'type': 'ir.actions.act_window', 'res_model': 'smb.build.request', 'res_id': self.build_request_id.id,
                'view_mode': 'form', 'views': [(False, 'form')], 'target': 'new'}

    def action_apply_proposal(self):
        self._scope()
        self.build_request_id._apply()
        return self._form()

    def action_make_schema(self):
        return self.env['smb.data.schema.service'].create_schema(self)._form()

    @atomic
    def _open(self):
        self._scope()
        self._lock()
        if self.status != 'draft':
            return self
        if not self.file or not self.filename:
            raise UserError(self.env._('가져올 파일을 선택하세요.'))
        candidates = self._candidate_fields()
        raw = self.file.content
        headers, data = self.env['smb.data.import.adapter'].read_sheet(self.filename, raw, self.target_model)
        signature = rules.header_signature(headers)
        formats = self.env['smb.data.format']
        known = formats.search([('store_id', '=', self.store_id.id), ('signature', '=', signature),
                                ('target_model', '=', self.target_model)], limit=1)
        saved = {column.position: column for column in known.column_ids}
        names = {name: (name, info['string']) for name, info in candidates.items()}
        columns = self.env['smb.data.import.column']
        for position, heading in enumerate(headers):
            previous = saved.get(position)
            if previous and (previous.ignored or previous.field_name in candidates):
                field, status, ignored = previous.field_name, 'checked', previous.ignored
            else:
                field, status = rules.explicitly_mapped(heading, names)
                ignored = False
            columns._prepare_line({'session_id': self.id, 'position': position, 'heading': heading or str(position + 1),
                                   'status': status, 'field_name': field or False, 'ignored': ignored})
        ready = bool(known) and len(saved) == len(headers) and all(column.status == 'checked' for column in self.column_ids)
        self._update({'row_map': data, 'row_count': len(data), 'file_sha256': hashlib.sha256(raw).hexdigest(), 'signature': signature,
                      'recognized_format_id': known.id, 'status': 'checked' if ready else 'mapping',
                      'field_help': '\n'.join(f'{info["string"]} ({name})' for name, info in sorted(candidates.items()))})
        return self

    def _lock(self):
        self.flush_recordset()
        self.env.cr.execute('SELECT id FROM smb_data_import_session WHERE id = %s FOR UPDATE', [self.id])
        self.invalidate_recordset()

    def _update(self, values):
        return super(ImportSession, self).write(values)

    def _form(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'views': [(False, 'form')], 'target': 'current'}

    def action_open(self):
        return self._open()._form()

    def action_check(self):
        self._scope()
        self._lock()
        self._checked_columns()
        self._update({'status': 'checked'})
        return self._form()

    def action_remember(self):
        self._scope()
        self._lock()
        self._update({'recognized_format_id': self.env['smb.data.format']._remember(self).id})
        return self._form()


class ImportColumn(models.TransientModel):
    _name = 'smb.data.import.column'
    _description = '가져올 열의 연결'
    _order = 'position'
    _transient_max_hours = 12

    session_id = fields.Many2one('smb.data.import.session', required=True, readonly=True, ondelete='cascade')
    position = fields.Integer(required=True, readonly=True)
    heading = fields.Char(required=True, readonly=True, string='머리글')
    field_name = fields.Char(string='연결 항목 코드')
    ignored = fields.Boolean(string='가져오지 않음')
    question = fields.Char(readonly=True, string='Agent가 확인할 내용')
    new_field_type = fields.Selection([(kind, kind) for kind in rules.CREATE_FIELD_TYPES], string='새 항목의 형식')
    new_field_name = fields.Char(string='새 항목 코드')
    new_field_relation = fields.Char(string='연결할 자료 종류 코드')
    new_field_choices = fields.Text(string='선택 목록(JSON)')
    confirmed_values = fields.Json(readonly=True)
    answer_term = fields.Char(string='들어온 값')
    answer_kind = fields.Selection([('month_end', '말일'), ('approximate_day', '특정 일 무렵'), ('won', '원 금액')], string='값의 뜻')
    answer_number = fields.Integer(string='날짜 또는 금액')
    answer_partner_id = fields.Many2one('res.partner', string='연결할 거래처')
    status = fields.Selection([('unmatched', '연결 필요'), ('auto_matched', '자동 연결'), ('proposed', '제안'), ('checked', '확인됨')],
                              required=True, readonly=True, string='상태')

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError(self.env._('파일을 열 때 머리글에서 열을 만듭니다.'))

    def unlink(self):
        if self.env.su:
            return super().unlink()
        raise AccessError(self.env._('가져오지 않는 열로 표시하세요.'))

    def _prepare_line(self, values):
        return super(ImportColumn, self).create(values)

    def _update(self, values):
        return super(ImportColumn, self).write(values)

    @atomic
    def action_save_answer(self):
        self.ensure_one()
        session = self.session_id._scope()
        session._lock()
        raw = (self.answer_term or '').strip()
        actual = [cells[self.position].strip() for _row, cells in session.row_map]
        if not raw or raw not in actual or len(raw) > 50:
            raise UserError(self.env._('파일의 이 열에 있는 값을 50자 이내로 적으세요.'))
        service = self.env['smb.rule.service']
        if self.answer_partner_id:
            rule = service.save_import_alias(session.store_id, raw, self.answer_partner_id,
                                             digest([session.id, self.id, raw, self.answer_partner_id.id]))
            answer = {'kind': 'partner', 'id': self.answer_partner_id.id, 'rule_ref': rule.public_id}
        else:
            meaning = {'kind': self.answer_kind}
            if self.answer_kind == 'approximate_day' and 1 <= self.answer_number <= 31:
                meaning['day'] = self.answer_number
            elif self.answer_kind == 'won' and self.answer_number >= 0:
                meaning['amount_minor'] = self.answer_number
            elif self.answer_kind != 'month_end':
                raise UserError(self.env._('값의 뜻과 숫자를 입력하세요.'))
            rule = service.save_import_hint(session.store_id, raw, meaning, digest([session.id, self.id, raw, meaning]))
            answer = {**meaning, 'rule_ref': rule.public_id}
        self._update({'confirmed_values': {**(self.confirmed_values or {}), raw: answer}, 'status': 'checked'})
        return session._form()

    def write(self, values):
        mapping = {'field_name', 'ignored', 'new_field_type', 'new_field_name', 'new_field_relation', 'new_field_choices'}
        if set(values) - (mapping | {'answer_term', 'answer_kind', 'answer_number', 'answer_partner_id'}):
            raise AccessError(self.env._('연결하는 항목만 바꿀 수 있습니다.'))
        for session in self.session_id:
            session._scope()
            session._lock()
            if session.status not in ('mapping', 'checked'):
                raise UserError(self.env._('열 연결을 바꿀 수 없는 상태입니다.'))
            if values.get('field_name') and values['field_name'] not in session._candidate_fields():
                raise UserError(self.env._('지원하는 연결 항목 코드를 입력하세요.'))
            if mapping & values.keys():
                session._update({'status': 'mapping'})
        return self._update(dict(values, status='checked') if mapping & values.keys() else values)
