import json
import re

from lxml import etree

from odoo import api, models
from odoo.exceptions import UserError

from odoo.addons.agentic_smb.api.records import atomic, role

from .. import data_format_rules as rules

_MODEL_NAME = re.compile(r'x_smb_[a-z][a-z0-9_]{0,56}')
_CHOICE = re.compile(r'[a-z][a-z0-9_]{0,31}')
_RELATIONS = frozenset(('res.partner', 'product.template', 'uom.uom', 'res.country', 'res.currency', 'account.payment.term'))


class SchemaService(models.AbstractModel):
    _name = 'smb.data.schema.service'
    _description = '자료 가져오기용 사용자 정의 항목 만들기'

    @api.model
    @atomic
    def create_schema(self, session):
        session._scope()
        role(self.env, 'manager')
        session._lock()
        if self.env.context.get('import_file') or session.status not in ('mapping', 'checked', 'trialed'):
            raise UserError(self.env._('시험 중에는 항목을 만들 수 없습니다. 자료를 연 뒤 새 항목 만들기를 실행하세요.'))
        target = session.target_model
        new_model = target == 'new'
        columns = session.column_ids.filtered(lambda row: not row.ignored and row.new_field_type and not row.field_name)
        if not new_model and not columns:
            raise UserError(self.env._('만들 항목이 없습니다.'))
        if new_model:
            target = (session.new_model_name or '').strip()
            if not _MODEL_NAME.fullmatch(target) or not 1 <= len((session.new_model_label or '').strip()) <= 120:
                raise UserError(self.env._('새 자료 종류의 이름과 x_smb_로 시작하는 영문 코드를 입력하세요.'))
        elif target not in rules.TARGETS and not session._is_custom_target(target):
            raise UserError(self.env._('지원하지 않는 자료 종류입니다.'))
        definitions = [self._field_values(session, column) for column in columns]
        names = [row['name'] for row, _choices in definitions]
        if len(names) != len(set(names)):
            raise UserError(self.env._('같은 이름으로 항목을 두 번 만들 수 없습니다.'))
        metadata = self.env['ir.model'].sudo().search([('model', '=', target)], limit=1)
        if new_model:
            if metadata or target in self.env:
                raise UserError(self.env._('같은 코드의 자료 종류가 이미 있습니다.'))
            metadata = self._make(session, target, 'ir.model', {'name': session.new_model_label.strip(), 'model': target,
                                                              'state': 'manual', 'field_id': []}, target)
            self._add_field(session, target, metadata.id, {'name': 'x_name', 'field_description': '이름', 'ttype': 'char'}, ())
            self._add_field(session, target, metadata.id, {'name': 'x_company_id', 'field_description': '회사', 'ttype': 'many2one',
                                                         'relation': 'res.company', 'required': True}, ())
            self._grant_model_access(session, target, metadata.id)
        if not metadata:
            raise UserError(self.env._('대상 모형을 찾을 수 없습니다.'))
        if self.env['ir.model.fields'].sudo().search_count([('model_id', '=', metadata.id), ('name', 'in', names)], limit=1):
            raise UserError(self.env._('같은 코드의 항목이 이미 있습니다.'))
        for column, (values, choices) in zip(columns, definitions):
            self._add_field(session, target, metadata.id, values, choices)
            column._update({'field_name': values['name'], 'status': 'checked'})
        self._views(session, target, names, new_model)
        session._update({'status': 'mapping', 'target_model': target})
        return session

    def _field_values(self, session, column):
        kind = column.new_field_type
        label = column.heading.strip()
        if kind not in rules.CREATE_FIELD_TYPES or not label or len(label) > 160:
            raise UserError(self.env._('허용된 항목 형식과 160자 이내의 머리글을 사용하세요.'))
        try:
            name = rules.field_name(column.new_field_name, session.id, column.position + 1)
        except ValueError as error:
            raise UserError(str(error)) from error
        values = {'name': name, 'field_description': label, 'ttype': kind}
        choices = ()
        if kind == 'many2one':
            relation = column.new_field_relation
            if relation not in _RELATIONS or relation not in self.env:
                raise UserError(self.env._('연결할 수 있는 Odoo 자료 종류를 선택하세요.'))
            values['relation'] = relation
        if kind == 'selection':
            try:
                choices = json.loads(column.new_field_choices or '[]')
                if (not isinstance(choices, list) or not 1 <= len(choices) <= 30
                        or any(not isinstance(item, list) or len(item) != 2 or not isinstance(item[0], str)
                               or not _CHOICE.fullmatch(item[0]) or not isinstance(item[1], str)
                               or not 1 <= len(item[1].strip()) <= 100 for item in choices)
                        or len({item[0] for item in choices}) != len(choices)):
                    raise ValueError
            except (ValueError, TypeError) as error:
                raise UserError(self.env._('선택형은 영문 코드와 표시 이름 쌍을 JSON 목록에 30개 이하로 적으세요.')) from error
        return values, choices

    def _add_field(self, session, target, model_id, values, choices):
        field = self._make(session, target, 'ir.model.fields', dict(values, state='manual', model_id=model_id), values['name'])
        for key, label in choices:
            self._make(session, target, 'ir.model.fields.selection', {'field_id': field.id, 'value': key, 'name': label}, key)

    def _grant_model_access(self, session, target, model_id):
        for xmlid, operation in (('group_smb_user', 'r'), ('group_smb_manager', 'crud'), (None, 'crud')):
            group = self.env.ref('agentic_smb.' + xmlid).id if xmlid else False
            name = f'{target}.{xmlid or "company"}'
            values = {'name': name, 'model_id': model_id, 'group_id': group, 'operation': operation}
            if not group:
                values['domain'] = "[('x_company_id', 'in', company_ids)]"
            self._make(session, target, 'ir.access', values, name)

    def _views(self, session, target, names, new_model):
        if new_model:
            for kind in ('form', 'list', 'search'):
                arch = etree.Element(kind)
                group = etree.SubElement(etree.SubElement(arch, 'sheet'), 'group') if kind == 'form' else arch
                for name in ['x_name', *(['x_company_id'] if kind == 'form' else []), *(names if kind != 'search' else [])]:
                    etree.SubElement(group, 'field', name=name)
                self._create_view(session, target, kind, arch)
            return
        target_model = self.env[target]
        for kind in ('form', 'list'):
            base_arch, base = target_model._get_view(view_type=kind)
            if not base:
                continue
            if kind == 'form':
                notebook = base_arch.find('.//notebook')
                if notebook is not None:
                    arch = etree.Element('xpath', expr='(//notebook)[1]', position='inside')
                    subsection = etree.SubElement(arch, 'page', string='우리 회사 항목')
                else:
                    expression = '(//sheet)[1]' if base_arch.find('.//sheet') is not None else '//form'
                    arch = etree.Element('xpath', expr=expression, position='inside')
                    subsection = etree.SubElement(arch, 'group', string='우리 회사 항목')
            else:
                arch = etree.Element('xpath', expr='//list', position='inside')
                subsection = arch
            for name in names:
                etree.SubElement(subsection, 'field', name=name)
            self._create_view(session, target, kind, arch, base)

    def _create_view(self, session, target, kind, arch, inherited=None):
        name = f'{target}.smb_import_{session.id}.{kind}'
        self._make(session, target, 'ir.ui.view', {'name': name, 'model': target, 'type': kind,
            'arch': etree.tostring(arch, encoding='unicode'), 'inherit_id': inherited.id if inherited else False}, name)

    def _make(self, session, target, model, values, label):
        record = self.env[model].sudo().create(values)
        self._remember_meta(session.store_id, str(session.id), target, record, label)
        return record

    def _remember_meta(self, store, reference, target, record, label):
        self.env['smb.data.schema.change']._make(store, {'session_ref': reference, 'target_model': target,
            'registry_model': record._name, 'registry_record_id': record.id, 'name': label})

    def _format_field(self, fmt, name):
        fmt._scope(active=True)
        role(self.env, 'manager')
        changes = self.env['smb.data.schema.change'].search([('store_id', '=', fmt.store_id.id), ('target_model', '=', fmt.target_model),
            ('registry_model', '=', 'ir.model.fields'), ('name', '=', name), ('state', '=', 'active')], limit=1)
        field = self.env['ir.model.fields'].sudo().browse(changes.registry_record_id).exists()
        if not field or field.state != 'manual' or field.model != fmt.target_model or field.name != name:
            raise UserError(self.env._('이 사업장에서 만든 항목만 바꿀 수 있습니다.'))
        return field, changes

    def rename_format_field(self, fmt, name, label):
        field, _change = self._format_field(fmt, name)
        field.write({'field_description': label})

    def edit_format_choice(self, fmt, name, code, label, *, hide):
        field, _change = self._format_field(fmt, name)
        if field.ttype != 'selection' or not _CHOICE.fullmatch(code or ''):
            raise UserError(self.env._('선택형 항목과 영문 선택 코드를 입력하세요.'))
        selected = field.selection_ids.filtered(lambda row: row.value == code)
        if hide:
            if not selected:
                raise UserError(self.env._('숨길 선택 값을 찾을 수 없습니다.'))
            self._remember_meta(fmt.store_id, fmt.public_id, fmt.target_model, selected, code)
            updated = self.env['smb.data.schema.change'].sudo().search([('store_id', '=', fmt.store_id.id),
                ('registry_model', '=', selected._name), ('registry_record_id', '=', selected.id)])
            updated._set({'state': 'hidden'})
        else:
            if selected or not 1 <= len((label or '').strip()) <= 100:
                raise UserError(self.env._('이미 쓰는 코드이거나 선택 이름이 비었습니다.'))
            selection = self.env['ir.model.fields.selection'].sudo().create({'field_id': field.id, 'value': code, 'name': label.strip()})
            self._remember_meta(fmt.store_id, fmt.public_id, fmt.target_model, selection, code)

    def hide_format_field(self, fmt, name):
        _field, change = self._format_field(fmt, name)
        self._change_view_fields(fmt, name, None)
        change._set({'state': 'hidden'})

    def _change_view_fields(self, fmt, name, add):
        views = self.env['smb.data.schema.change'].sudo().search([('target_model', '=', fmt.target_model),
            ('store_id', '=', fmt.store_id.id), ('registry_model', '=', 'ir.ui.view'), ('state', '=', 'active')])
        for view in self.env['ir.ui.view'].sudo().browse(views.mapped('registry_record_id')).exists():
            arch = etree.fromstring(view.arch_db.encode())
            nodes = arch.xpath('.//field[@name=$name]', name=name)
            for node in nodes:
                if add:
                    node.addnext(etree.Element('field', name=add))
                else:
                    node.getparent().remove(node)
            if nodes:
                view.write({'arch': etree.tostring(arch, encoding='unicode')})

    def add_conversion_field(self, fmt, old_name, new_name, new_kind, label):
        old, _change = self._format_field(fmt, old_name)
        if new_kind not in rules.CREATE_FIELD_TYPES or new_kind in ('selection', 'many2one') or new_name == old_name:
            raise UserError(self.env._('변환할 항목의 새 코드와 문자·숫자·날짜·참/거짓 형식을 고르세요.'))
        if self.env['ir.model.fields'].sudo().search_count([('model', '=', fmt.target_model), ('name', '=', new_name)], limit=1):
            raise UserError(self.env._('같은 이름의 새 항목이 이미 있습니다.'))
        row = self.env['ir.model.fields'].sudo().create({'model_id': old.model_id.id, 'name': new_name,
            'field_description': label, 'ttype': new_kind, 'state': 'manual'})
        self._remember_meta(fmt.store_id, fmt.public_id, fmt.target_model, row, new_name)
        self._change_view_fields(fmt, old_name, new_name)

    def _hide_views(self, store, session_ref):
        changes = self.env['smb.data.schema.change'].sudo().search([('store_id', '=', store.id), ('session_ref', '=', session_ref),
            ('registry_model', '=', 'ir.ui.view'), ('state', '=', 'active')])
        self.env['ir.ui.view'].sudo().browse(changes.mapped('registry_record_id')).exists().write({'active': False})
        changes._set({'state': 'hidden'})
