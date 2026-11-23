from uuid import uuid4

from odoo import Command, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.agentic_smb.api.records import ControlError, atomic, role
from odoo.addons.agentic_smb.api.registries import flow_effect, installed_modules

from ..flow_contract import CATALOG, SCHEMA, FlowError, catalog, validate
from .flow_handlers import available_readers


class FlowSheet(models.TransientModel):
    _name = 'smb.flow.sheet'
    _description = '업무 흐름 단계 카드'

    definition_id = fields.Many2one('smb.agent.definition', readonly=True, ondelete='cascade')
    source_revision = fields.Integer(readonly=True)
    name = fields.Char(required=True, string='업무 이름')
    store_id = fields.Many2one('smb.store', required=True, string='사업장')
    owner_function = fields.Char(required=True, default='R1', string='업무를 맡길 역할')
    stage = fields.Selection([('draft', '초안'), ('tested', '시험 완료'), ('live', '사용 중')], default='draft', readonly=True)
    trigger_data = fields.Json(default=lambda self: {'kind': 'button'}, string='시작 조건')
    trigger_slots = fields.Json(compute='_compute_trigger_slots')
    step_ids = fields.One2many('smb.flow.sheet.step', 'sheet_id', string='단계 카드')

    @api.depends('trigger_data')
    def _compute_trigger_slots(self):
        for sheet in self:
            trigger = sheet.trigger_data or {}
            kind = trigger.get('kind', 'button')
            mode = trigger.get('mode')
            slots = {'kind': {'type': 'choice', 'values': ['button', 'time', 'upload', 'data'], 'label': '시작 조건'}}
            if kind == 'time':
                slots['mode'] = {'type': 'choice', 'values': ['weekly', 'interval', 'business_day_close'], 'label': '시각 기준'}
                if mode == 'weekly':
                    slots['at'] = {'type': 'time', 'label': '사업장 시각'}
                    slots['weekdays'] = {'type': 'weekdays', 'label': '실행 요일'}
                else:
                    slots['minutes'] = {'type': 'integer', 'min': 1, 'label': '간격 (분)'}
            elif kind in ('upload', 'data'):
                slots['event'] = {'type': 'choice', 'values': ['data_format.batch_imported', 'pos_sales.day_reconciled'],
                                  'label': '자료 종류'}
            sheet.trigger_slots = {'slots': slots}

    @api.model
    def _open(self, definition):
        role(self.env, 'manager')
        draft = definition.with_env(self.env)._scope(active=True)
        source = draft.current_revision_id.definition
        if not isinstance(source, dict) or source.get('schema_version') != SCHEMA:
            raise ControlError('flow_definition_required', 422)
        report = draft.latest_compilation_id
        current = report and report.revision_id == draft.current_revision_id
        published = draft.published_version_id
        try:
            live = published and published.definition.get('definition') == validate(source)
        except FlowError:
            live = False
        trials = self.env['smb.flow.run'].search_count([('version_id.compilation_id', '=', report.id), ('mode', '=', 'trial'),
            ('status', '=', 'verified')]) if current else 0
        return self.create({'definition_id': draft.id, 'source_revision': draft.revision, 'name': draft.name,
            'store_id': draft.store_id.id, 'owner_function': source['owner_function'], 'trigger_data': source['trigger'],
            'stage': 'live' if live else ('tested' if trials else 'draft'),
            'step_ids': [Command.create({'sequence': slot * 10, 'node_key': step['id'], 'kind': step['kind'],
                'configuration': step['config'], 'successor': step['next'], 'branch': step.get('branch')})
                for slot, step in enumerate(source['steps'], 1)]})

    def _authorize(self):
        self.ensure_one()
        self.check_access('read')
        role(self.env, 'manager')
        store = self.store_id
        store.check_access('read')
        if not store.active or store.company_id not in self.env.companies or self.env.user not in store.sudo().member_ids:
            raise ControlError('store_unavailable', 403)

    def _definition(self, exclude=()):
        rows = self.step_ids.filtered(lambda row: row.id not in exclude).sorted(lambda row: (row.sequence, row.id))
        branched = any(row.kind == 'branch' for row in rows)
        steps = []
        for index, row in enumerate(rows):
            successor = row.successor if branched else (rows[index + 1].node_key if index + 1 < len(rows) else None)
            item = {'id': row.node_key, 'kind': row.kind, 'config': row.configuration or {}, 'next': successor or None}
            if row.kind == 'branch':
                item['branch'] = row.branch
            steps.append(item)
        return {'schema_version': SCHEMA, 'catalog': CATALOG, 'owner_function': self.owner_function, 'trigger': self.trigger_data,
                'steps': steps}

    @atomic
    def _commit(self):
        self._authorize()
        try:
            graph = validate(self._definition())
        except FlowError as error:
            raise UserError(error.issue.message) from error
        key = str(uuid4())
        if not self.definition_id:
            draft = self.env['smb.agent.definition']._new(self.store_id, self.name, graph, key)
        else:
            draft = self.definition_id._scope(active=True)
            if draft.store_id != self.store_id or draft.revision != self.source_revision:
                raise UserError(self.env._('다른 화면에서 초안을 고쳤습니다. 최신 초안을 다시 열어 주세요.'))
            try:
                previous = validate(draft.current_revision_id.definition)
            except FlowError:
                previous = None
            if previous != graph:
                draft._save(graph, self.source_revision, key)
        return draft

    def _form(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'views': [(False, 'form')], 'target': 'current', 'name': self.name}

    def action_commit(self):
        return self._open(self._commit())._form()

    def action_add(self):
        self._authorize()
        return {'type': 'ir.actions.act_window', 'res_model': 'smb.flow.step.add', 'views': [(False, 'form')],
                'target': 'new', 'context': {'default_sheet_id': self.id}}

    def action_trial(self):
        draft = self._commit()
        return self.env['smb.flow.trial.wizard']._open(draft._compile())._form()

    def action_start(self):
        draft = self._commit()
        active = draft.published_version_id
        if active and active.definition.get('definition') == validate(draft.current_revision_id.definition):
            report = active.compilation_id
        else:
            report = draft._compile()
        return self.env['smb.flow.start.wizard']._open(report)._form()

    def action_chat(self):
        self._authorize()
        return self.env['smb.flow.chat']._open(self.store_id, self.definition_id)


class FlowSheetStep(models.TransientModel):
    _name = 'smb.flow.sheet.step'
    _description = '업무 흐름 단계 카드 한 장'
    _order = 'sequence, id'

    sheet_id = fields.Many2one('smb.flow.sheet', required=True, readonly=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    node_key = fields.Char(required=True, readonly=True)
    kind = fields.Selection(lambda self: [(key, row['title']) for key, row in catalog().items()], required=True, readonly=True)
    configuration = fields.Json()
    successor = fields.Char()
    branch = fields.Json()
    slots = fields.Json(compute='_compute_slots')
    protected = fields.Boolean(compute='_compute_slots')

    @api.depends('kind', 'sheet_id.step_ids.sequence', 'sheet_id.step_ids.kind', 'sheet_id.step_ids.node_key')
    def _compute_slots(self):
        specs = catalog()
        for step in self:
            definition = specs.get(step.kind, {})
            slots = {name: dict(rule) for name, rule in definition.get('slots', {}).items()}
            for rule in slots.values():
                if rule['type'] == 'identifier':
                    earlier = step.sheet_id.step_ids.filtered(lambda row: row.sequence < step.sequence)
                    rule.update(type='choice', values=earlier.mapped('node_key'),
                                names={row.node_key: f'{index}. {specs[row.kind]["title"]}' for index, row in enumerate(earlier, 1)})
            if step.kind == 'read':
                slots['source']['values'] = list(available_readers(step.env))
            elif step.kind == 'draft':
                modules = installed_modules(step.env)
                slots['document']['values'] = [name for name in slots['document']['values'] if flow_effect(name, modules)]
            step.protected = step.kind == 'decision' and step._deletion_refused(step.ids)
            step.slots = {'title': definition.get('title'), 'slots': slots,
                          'warning': '이 결정을 사용하는 발주 확정 단계가 있습니다.' if step.protected else None}

    def _deletion_refused(self, exclude):
        try:
            validate(self.sheet_id._definition(exclude))
        except FlowError as error:
            return error.issue.code == 'decision_required'
        return False

    @api.ondelete(at_uninstall=False)
    def _protect_decisions(self):
        for decision in self.filtered(lambda row: row.kind == 'decision'):
            if decision._deletion_refused(self.ids):
                raise UserError(self.env._('발주 확정 단계가 이 결정을 사용합니다. 발주 확정 단계를 먼저 지우세요.'))

    def action_remove(self):
        self.ensure_one()
        sheet = self.sheet_id
        sheet._authorize()
        self.unlink()
        return sheet._form()


class FlowStepAdd(models.TransientModel):
    _name = 'smb.flow.step.add'
    _description = '업무 흐름에 단계 더하기'

    sheet_id = fields.Many2one('smb.flow.sheet', required=True, readonly=True, ondelete='cascade')
    kind = fields.Selection('_kinds', required=True, string='단계 종류')

    @api.model
    def _kinds(self):
        modules = installed_modules(self.env)
        supported = {'compute', 'agent', 'question', 'decision', 'wait', 'branch'}
        if available_readers(self.env):
            supported.add('read')
        for key in ('purchase_confirm', 'notice'):
            if flow_effect(key, modules):
                supported.add(key)
        if any(flow_effect(key, modules) for key in ('purchase_order', 'sale_order', 'booking', 'invoice', 'message')):
            supported.add('draft')
        return [(kind, spec['title']) for kind, spec in catalog().items() if kind in supported]

    def action_add(self):
        self.ensure_one()
        self.check_access('read')
        sheet = self.sheet_id
        sheet._authorize()
        if self.kind not in dict(self._kinds()):
            raise UserError(self.env._('이 사업장에 설치된 도구가 이 단계를 지원하지 않습니다.'))
        spec = catalog()[self.kind]
        rows = sheet.step_ids.sorted(lambda row: (row.sequence, row.id))
        node_key = 'step-' + uuid4().hex[:12]
        configuration = {name: rule['default'] for name, rule in spec['slots'].items() if 'default' in rule}
        if rows and (self.kind == 'branch' or any(row.kind == 'branch' for row in rows)):
            for index, row in enumerate(rows):
                if not row.successor and row.kind != 'branch':
                    row.successor = rows[index + 1].node_key if index + 1 < len(rows) else node_key
        branch = ({'when': {'step': rows[-1].node_key if rows else '', 'field': '', 'op': '==', 'value': True}, 'then': [], 'else': []}
                  if self.kind == 'branch' else None)
        self.env['smb.flow.sheet.step'].create({'sheet_id': sheet.id, 'kind': self.kind, 'node_key': node_key,
            'sequence': max(rows.mapped('sequence'), default=0) + 10, 'configuration': configuration, 'branch': branch})
        return sheet._form()
