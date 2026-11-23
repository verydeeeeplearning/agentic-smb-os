import json

from odoo import Command, api, fields, models

from .agent_compiler import PACK_ID, PORTS, compile_definition, template
from .control_record import ControlError, canonical
from .tool_pack import enabled_packs


class KnowledgeRegistration(models.TransientModel):
    _name = 'smb.knowledge.registration'
    _description = 'Register a text/Markdown/HTML source'

    store_id = fields.Many2one('smb.store', required=True, string='사업장')
    name = fields.Char(required=True, string='자료 이름')
    filename = fields.Char(required=True, default='manual.txt', string='파일 이름')
    file_data = fields.Binary(attachment=False, string='파일 업로드')
    text = fields.Text(string='또는 원문 붙여넣기')

    def action_register(self):
        self.ensure_one()
        self.check_access('read')
        if bool(self.file_data) == bool(self.text):
            raise ControlError('select_file_or_text', 422)
        raw = self.file_data.content if self.file_data else self.text.encode('utf-8')
        source = self.env['smb.knowledge.document']._register_source(self.store_id, self.name, self.filename, raw, 'registration-' + str(self.id))
        return {'type': 'ir.actions.act_window', 'res_model': source._name, 'res_id': source.id, 'view_mode': 'form'}


class KnowledgeCorrection(models.TransientModel):
    _name = 'smb.knowledge.correction'
    _description = 'Correct a rendition as a new reviewed version'

    rendition_id = fields.Many2one('smb.knowledge.rendition', required=True, readonly=True, string='교정 대상')
    expected_revision = fields.Integer(required=True, readonly=True)
    text = fields.Text(required=True, string='교정 본문')
    reason = fields.Char(required=True, string='교정 이유')

    def action_correct(self):
        self.ensure_one()
        self.check_access('read')
        return self.rendition_id._correct(self.text, self.reason, self.expected_revision)._form_action()


class KnowledgePreview(models.TransientModel):
    _name = 'smb.knowledge.preview'
    _description = 'Preview a pinned lexical retrieval'

    index_id = fields.Many2one('smb.knowledge.index', required=True, string='검색할 색인')
    query = fields.Char(required=True, default='합성 요청', string='검색어')
    top_k = fields.Integer(required=True, default=2, string='최대 결과 수')

    def action_search(self):
        self.ensure_one()
        self.check_access('read')
        snapshot = self.env['smb.knowledge.snapshot']._capture(self.index_id)
        result = snapshot._retrieve(self.query, self.top_k, 'preview-' + str(self.id))
        receipt = self.env['smb.knowledge.query'].search([('public_id', '=', result['query_ref'])], limit=1)
        return {'type': 'ir.actions.act_window', 'res_model': receipt._name, 'res_id': receipt.id, 'view_mode': 'form'}


class AgentEditor(models.TransientModel):
    _name = 'smb.agent.editor'
    _description = 'Edit the same canonical agent in list or JSON form'

    definition_id = fields.Many2one('smb.agent.definition', readonly=True)
    expected_revision = fields.Integer(readonly=True)
    store_id = fields.Many2one('smb.store', required=True, string='사업장')
    name = fields.Char(required=True, string='Agent 이름')
    edit_mode = fields.Selection([('list', '단계 목록'), ('json', 'JSON 가져오기·편집')], default='list', required=True, string='편집 방식')
    last_edit_mode = fields.Char(default='list')
    index_ids = fields.Many2many('smb.knowledge.index', string='자료 색인')
    definition_json = fields.Text(string='정의 JSON(import/export)')
    node_ids = fields.One2many('smb.agent.editor.node', 'editor_id', string='실행 단계')

    @api.model
    def default_get(self, field_names):
        values = super().default_get(field_names)
        draft = self.env['smb.agent.definition'].browse(values.get('definition_id') or self.env.context.get('default_definition_id')).exists()
        packs = enabled_packs(self.env)
        if draft:
            draft._scope()
            definition = draft.current_revision_id.definition
            values.update(store_id=draft.store_id.id, name=draft.name, expected_revision=draft.revision)
        elif packs.has(PACK_ID):
            definition = template([])
        else:
            definition = {}
        values['definition_json'] = canonical(definition)
        if not packs.has(PACK_ID):
            values.update(edit_mode='json', last_edit_mode='json')
            return {key: value for key, value in values.items() if key in field_names}
        if draft:
            try:
                normalized, _hash = compile_definition(definition, packs)
                if normalized != definition:
                    raise ControlError('json_normalization_required')
            except (ControlError, TypeError, ValueError, KeyError):
                values.update(edit_mode='json', last_edit_mode='json')
                return {key: value for key, value in values.items() if key in field_names}
        nodes = definition.get('nodes', [])
        if any(not isinstance(n, dict) or n.get('kind') not in (*PORTS, 'end') for n in nodes):
            values['edit_mode'] = 'json'
            values['last_edit_mode'] = 'json'
            return {key: value for key, value in values.items() if key in field_names}
        values['node_ids'] = [Command.create({'sequence': i * 10, 'node_key': n['id'], 'kind': n['kind'],
            'tool_key': n.get('config', {}).get('tool_key'), 'query': n.get('config', {}).get('query'),
            'top_k': n.get('config', {}).get('top_k', 2), 'instruction': n.get('config', {}).get('instruction')}) for i, n in enumerate(nodes)]
        slots = definition.get('knowledge_slots', [])
        if slots and isinstance(slots[0], dict):
            indices = self.env['smb.knowledge.index'].search([('public_id', 'in', slots[0].get('index_refs', []))])
            values['index_ids'] = [Command.set(indices.ids)]
        values['last_edit_mode'] = values.get('edit_mode') or 'list'
        return {key: value for key, value in values.items() if key in field_names}

    @api.onchange('edit_mode')
    def _sync_edit_mode(self):
        if self.edit_mode == self.last_edit_mode:
            return
        if self.edit_mode == 'json':
            self.definition_json = canonical(self._definition(mode='list'))
        else:
            try:
                value, _hash = compile_definition(self._definition(mode='json'), enabled_packs(self.env))
                refs = value['knowledge_slots'][0]['index_refs']
                indices = self.env['smb.knowledge.index'].search([('public_id', 'in', refs), ('store_id', '=', self.store_id.id)])
                if len(indices) != len(refs):
                    raise ControlError('knowledge_binding_unavailable')
            except (ControlError, TypeError, ValueError, KeyError):
                self.edit_mode = 'json'
                return {'warning': {'title': 'JSON 확인', 'message': '지원하는 정의와 현재 사업장 자료 참조를 확인한 뒤 단계 목록으로 전환해 주세요.'}}
            self.index_ids = indices
            self.node_ids = [Command.clear(), *[Command.create({'sequence': i * 10, 'node_key': n['id'], 'kind': n['kind'],
                'tool_key': n['config'].get('tool_key'), 'query': n['config'].get('query'),
                'top_k': n['config'].get('top_k', 2), 'instruction': n['config'].get('instruction')}) for i, n in enumerate(value['nodes'])]]
        self.last_edit_mode = self.edit_mode

    def _definition(self, mode=None):
        self.ensure_one()
        if (mode or self.edit_mode) == 'json':
            try:
                value = json.loads(self.definition_json or '')
                canonical(value)
                return value
            except (ValueError, TypeError) as exc:
                raise ControlError('invalid_definition_json', 422) from exc
        nodes = []
        for row in self.node_ids.sorted(lambda r: (r.sequence, r.id)):
            config = {}
            if row.kind == 'knowledge':
                config = {'slot': 'manual', 'query': row.query or '', 'top_k': row.top_k}
            elif row.kind == 'agent':
                config = {'instruction': row.instruction or ''}
            elif row.kind in ('read', 'action'):
                config = {'tool_key': row.tool_key or ''}
            elif row.kind == 'verify':
                config = {'evaluator': 'spend_with_citation@1'}
            nodes.append({'id': row.node_key, 'kind': row.kind, 'config': config})
        result = template(self.index_ids.mapped('public_id'))
        result['nodes'] = nodes
        result['edges'] = [{'from': a['id'], 'port': PORTS.get(a['kind'], ''), 'to': b['id']} for a, b in zip(nodes, nodes[1:])]
        return result

    def action_save(self):
        self.ensure_one()
        self.check_access('read')
        definition = self._definition()
        if self.definition_id:
            if self.store_id != self.definition_id.store_id:
                raise ControlError('definition_store_mismatch', 403)
            draft = self.definition_id._save(definition, self.expected_revision, 'editor-' + str(self.id))
        else:
            draft = self.env['smb.agent.definition']._new(self.store_id, self.name, definition, 'editor-' + str(self.id))
        return {'type': 'ir.actions.act_window', 'res_model': draft._name, 'res_id': draft.id, 'view_mode': 'form'}


class AgentEditorNode(models.TransientModel):
    _name = 'smb.agent.editor.node'
    _description = 'Typed native GUI node'
    _order = 'sequence, id'

    editor_id = fields.Many2one('smb.agent.editor', required=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    node_key = fields.Char(required=True, string='단계 ID')
    kind = fields.Selection([(k, v) for k, v in (
        ('start', '시작'), ('knowledge', '지식 검색'), ('read', '현재 정보 조회'), ('agent', 'Agent 판단'),
        ('action', '합성 실행'), ('verify', '결과 대조'), ('end', '종료'))], required=True, string='단계 종류')
    tool_key = fields.Char(string='등록 도구')
    query = fields.Char(string='검색어')
    top_k = fields.Integer(default=2, string='검색 결과 수')
    instruction = fields.Text(string='Agent 지시')
