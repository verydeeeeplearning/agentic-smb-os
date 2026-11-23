"""The generic runtime of tool packs: runs, model-call reservations and drafts.

A run executes one compiled ``smb-pack-1`` asset against one subject (for sales and settlement, a synthetic POS
connection). The worker reads the pack's tools through the server, which freezes each result; the Agent proposes one
draft; the server validates the draft against the frozen facts, evaluates it, and only then accepts the run as verified.
The only effect a run can have is a draft record.
"""

import json

from odoo import api, fields, models
from odoo.tools import SQL

from .. import decision_protocol as protocol
from .. import function_scope_rules
from .. import read_rules
from .. import pack_run_view as display
from .. import tool_pack_contract as contract
from .agent_profile import cost_micro
from .agent_inference import validate_trace
from .control_record import ControlError, atomic, digest, identifier, lookup, now, remember, role
from .pack_builder import PACK_COMPILER_NAMES
from .pack_compiler import EXECUTION_MODE
from .pack_effect import live_effects_on
from .pack_handlers import DRAFT_HANDLERS, EVALUATORS, READ_HANDLERS, SUBJECT_CHECKS, handler, names_of_subject
from .read_handlers import find_read_tool, read_business_tool
from .tool_pack import require_pack

END_STATES = ('verified', 'stopped', 'failed')


def check_pack_functions(env, user, store, pack, tool_keys, stage):
    tools = [pack.tool(key) for key in tool_keys]
    if any(tool is None for tool in tools):
        raise ControlError('tool_not_in_asset', 403)
    try:
        keys = function_scope_rules.required(tools)
    except ValueError as error:
        raise ControlError(str(error), 403) from error
    env['smb.job.function']._require(user, store, keys, stage)


def check_pack_admission(env, user, store, pack, version):
    nodes = version.definition['definition']['nodes']
    keys = (node['config']['tool_key'] for node in nodes if node['kind'] in ('read', 'action'))
    check_pack_functions(env, user, store, pack, keys, 'admit')
    for declared in version.definition.get('optional_reads', ()):
        tool = find_read_tool(env, declared['key'])
        if tool.to_dict() != declared:
            raise ControlError('pack_agent_changed')
        env['smb.job.function']._require(user, store, [tool.function], 'admit')


def forbid_pack_uninstall(records):
    if records:
        raise ControlError('pack_asset_history_requires_module')


class PackAgentVersion(models.Model):
    _inherit = 'smb.agent.version'

    execution_mode = fields.Selection(selection_add=[(EXECUTION_MODE, '도구 팩 초안 실행')], ondelete={EXECUTION_MODE: forbid_pack_uninstall})
    # The verified real-model run a published pack asset rests on. `evaluation_run_id` names a spend-goal run and stays empty.
    pack_evaluation_run_id = fields.Many2one('smb.pack.run', readonly=True, check_company=True, ondelete='restrict', string='실제 모델 실행 근거')

    def _validate_asset(self):
        # A pack asset never starts a spend goal or a deployment.
        if self.execution_mode == EXECUTION_MODE:
            raise ControlError('pack_asset_not_for_goals')
        return super()._validate_asset()

    def _validate_pack_asset(self):
        version = self._scope(active=True)
        report = version.compilation_id
        if version.execution_mode != EXECUTION_MODE or not report or report.compiler_version not in PACK_COMPILER_NAMES:
            raise ControlError('pack_asset_required')
        report = report._validate()
        if (version.definition != report.manifest or version.artifact_hash != report.artifact_hash
                or version.publication_kind not in ('evaluation_candidate', 'published_asset')):
            raise ControlError('version_artifact_mismatch')
        return version


class PackRun(models.Model):
    _name = 'smb.pack.run'
    _inherit = 'smb.control.record'
    _description = 'One execution of a compiled tool pack workflow'
    _order = 'id desc'

    version_id = fields.Many2one('smb.agent.version', required=True, readonly=True, ondelete='restrict', check_company=True)
    pack_ref = fields.Char(required=True, readonly=True)
    subject = fields.Json(required=True, readonly=True)
    status = fields.Selection([(value, value) for value in ('pending', 'running', 'waiting_answer', *END_STATES)],
                              required=True, readonly=True)
    requested_by_id = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    question_id = fields.Many2one('smb.agent.question', readonly=True, ondelete='set null', check_company=True)
    actor_id = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    execution_kind = fields.Selection([('real', '실제 모델'), ('stub', '모델 대역')], readonly=True)
    sdk_versions = fields.Json(readonly=True)
    decision_protocol = fields.Integer(required=True, readonly=True, default=protocol.LEGACY)
    agent_hash = fields.Char(readonly=True)
    profile = fields.Json(required=True, readonly=True)
    max_calls = fields.Integer(required=True, readonly=True)
    facts = fields.Json(readonly=True)  # an empty dict is stored as NULL, so read it as `run.facts or {}`
    facts_hash = fields.Char(required=True, readonly=True)
    draft_id = fields.Many2one('smb.tool.draft', readonly=True, ondelete='restrict', check_company=True)
    started_at = fields.Datetime(readonly=True)
    finished_at = fields.Datetime(readonly=True)
    result = fields.Json(readonly=True)
    call_ids = fields.One2many('smb.pack.call', 'run_id', readonly=True)
    # Text for the run record screen. It is computed from what the run stored, so the screen adds no rule of its own.
    workflow_name = fields.Char(compute='_compute_display')
    pack_title = fields.Char(compute='_compute_display')
    status_text = fields.Char(compute='_compute_display')
    kind_text = fields.Char(compute='_compute_display')
    subject_text = fields.Text(compute='_compute_display')
    subject_line = fields.Char(compute='_compute_display')
    facts_text = fields.Text(compute='_compute_display')
    draft_text = fields.Text(compute='_compute_display')
    evaluation_text = fields.Text(compute='_compute_display')
    headline = fields.Char(compute='_compute_display')
    cost_text = fields.Char(compute='_compute_display')

    @api.depends('pack_ref', 'version_id', 'status', 'execution_kind', 'subject', 'facts', 'draft_id', 'result', 'call_ids.status',
                 'call_ids.actual_micro_usd')
    def _compute_display(self):
        for run in self:
            pack = run._pack()
            draft = run.draft_id.payload if run.draft_id else None
            run.workflow_name = run.version_id.sudo().name  # the name only; the version record keeps its own access rules
            run.pack_title = pack.title if pack else run.pack_ref
            run.status_text = display.status_label(run.status)
            run.kind_text = display.kind_label(run.execution_kind)
            run.subject_text = display.describe_subject(run.subject, names_of_subject(self.env, run.pack_ref, run.store_id, run.subject))
            run.subject_line = ' · '.join(run.subject_text.splitlines())
            run.facts_text = display.describe_facts(run.facts, {tool.key: tool.summary for tool in pack.tools} if pack else {})
            run.draft_text = display.describe_draft(draft)
            run.evaluation_text = display.describe_evaluation(run.result)
            run.headline = display.headline(draft)
            run.cost_text = display.format_cost(sum(run.call_ids.filtered(lambda call: call.status == 'settled').mapped('actual_micro_usd')))

    @api.depends('version_id.name', 'subject')
    def _compute_display_name(self):
        """A title a person can read: the workflow and what it ran for. The reference stays the name records are searched by."""
        for run in self:
            run.display_name = display.record_title(run.version_id.sudo().name, run.subject) or run.public_id

    def _pack(self):
        return contract.REGISTRY.get(self.pack_ref)

    def _set(self, values):
        if {'decision_protocol', 'agent_hash'} & values.keys():
            raise ControlError('decision_protocol_is_immutable')
        return super()._set(values)

    @api.model
    def _new_decision_protocol(self):
        return protocol.CURRENT

    def _node_keys(self, kind, name):
        return [node['config'][name] for node in self.version_id.definition['definition']['nodes'] if node['kind'] == kind]

    def _facts_digest(self):
        return digest(self.facts or {})

    def _owned(self, *, running=True):
        run = self._scope()
        role(self.env, 'worker')
        if run.status == 'pending':
            raise ControlError('run_not_started')
        if run.actor_id != self.env.user:
            raise ControlError('run_owner', 403)
        if running and run.status != 'running':
            raise ControlError('run_not_running')
        return run

    @atomic
    def _new(self, version, subject, key):
        role(self.env, 'manager')
        version = version.with_env(self.env)._validate_pack_asset()
        pack, store = self._checked_subject(version, subject)
        check_pack_admission(self.env, self.env.user, store, pack, version)
        cached, kh, rh = lookup(self.env, 'pack.new', key, [version.public_id, subject])
        if cached:
            return self.search([('public_id', '=', cached.response_payload['run_ref'])], limit=1)._scope()
        run = self._open(store, version, pack, subject, {'requested_by_id': self.env.uid})
        remember(self.env, store, 'pack.new', kh, rh, {'run_ref': run.public_id})
        return run

    def _checked_subject(self, version, subject):
        """The pack and the store of a run of this asset, once the pack is on and accepts the subject."""
        pack = require_pack(self.env, version.definition['pack_id'])
        if (not isinstance(subject, dict) or set(subject) != set(pack.subject_fields)
                or any(not isinstance(value, str) for value in subject.values())):
            raise ControlError('invalid_subject', 422)
        for value in subject.values():
            identifier(value)
        store = version.store_id
        handler(SUBJECT_CHECKS, pack.pack_id)(self.env, store, subject)
        return pack, store

    def _open(self, store, version, pack, subject, origin=None):
        """Create the pending run. ``origin`` holds what a schedule adds to it."""
        selected = self._new_decision_protocol()
        run = self._make(store, dict(origin or {}, version_id=version.id, pack_ref=pack.pack_id, subject=subject, status='pending',
                                     profile=version.definition['model_profile'], max_calls=pack.agent['max_calls'], facts_hash=digest({}),
                                     decision_protocol=selected, agent_hash=digest(pack.agent) if selected == protocol.CURRENT else False))
        run._event('pack.created', {'run_ref': run.public_id, 'pack_id': pack.pack_id, 'version_ref': version.public_id})
        return run

    @atomic
    def _begin(self, execution_kind, sdk_versions, key):
        role(self.env, 'worker')
        run = self._scope(active=True)
        run._lock()
        if execution_kind not in ('real', 'stub') or not isinstance(sdk_versions, dict):
            raise ControlError('invalid_pack_run', 422)
        if run.decision_protocol == protocol.CURRENT:
            if not protocol.supports_current(sdk_versions):
                raise ControlError('decision_protocol_unsupported')
            if run.agent_hash != digest(run._pack().agent):
                raise ControlError('pack_agent_changed')
        cached, kh, rh = lookup(self.env, 'pack.begin:' + run.public_id, key, [execution_kind, sdk_versions])
        if cached:
            return run
        if run.status == 'pending':
            run._set({'status': 'running', 'actor_id': self.env.uid, 'execution_kind': execution_kind,
                      'sdk_versions': sdk_versions, 'started_at': now(self.env)})
            run._event('pack.started', {'run_ref': run.public_id, 'execution_kind': execution_kind})
        elif run.status == 'waiting_answer':
            if run.actor_id != self.env.user or run.execution_kind != execution_kind:
                raise ControlError('run_owner', 403)
            question = run.question_id
            if question.state == 'answered':
                facts = dict(run.facts or {}, **{'answer:' + question.public_id: question._consume(run)})
                run._set({'status': 'running', 'sdk_versions': sdk_versions, 'facts': facts, 'facts_hash': digest(facts)})
                run._event('pack.resumed_after_answer', {'run_ref': run.public_id, 'question_ref': question.public_id,
                                                       'facts_hash': run.facts_hash})
            return run
        elif run.status == 'running':
            stored = run.sdk_versions
            compared = sdk_versions
            if run.decision_protocol != protocol.CURRENT:
                stored = {key: value for key, value in stored.items() if key != protocol.SDK_KEY}
                compared = {key: value for key, value in compared.items() if key != protocol.SDK_KEY}
            if run.actor_id != self.env.user or (run.execution_kind, stored) != (execution_kind, compared):
                raise ControlError('run_owner', 403)
            run._event('pack.resumed', {'run_ref': run.public_id})
        else:
            raise ControlError('run_not_running')
        remember(self.env, run.store_id, 'pack.begin:' + run.public_id, kh, rh, {'run_ref': run.public_id})
        return run

    def _requester(self):
        self.ensure_one()
        run = self.sudo()
        if run.requested_by_id or run.schedule_id.enabled_by_id:
            return run.requested_by_id or run.schedule_id.enabled_by_id
        events = self.env['smb.control.event']
        events.flush_model(['kind', 'actor_id', 'store_id', 'payload'])
        self.env.cr.execute(SQL(
            """SELECT actor_id FROM smb_control_event
               WHERE kind = 'pack.created' AND store_id = %s AND payload->>'run_ref' = %s
               ORDER BY id LIMIT 1""", run.store_id.id, run.public_id))
        row = self.env.cr.fetchone()
        return self.env['res.users'].browse(row[0] if row else ())

    def _require_tool(self, tool_key, stage, user=None):
        return check_pack_functions(self.env, self._requester() if user is None else user, self.store_id,
                                    require_pack(self.env, self.pack_ref), [tool_key], stage)

    @atomic
    def _ask(self, text):
        run = self._owned(running=False)
        run._lock()
        existing = run.question_id
        if existing and run.status == 'waiting_answer' and existing.text == text:
            return run
        if (run.status != 'running' or existing or not run._requester()
                or run.decision_protocol != protocol.CURRENT or run.draft_id
                or not run.call_ids or len(run.call_ids) >= run.max_calls
                or any(call.status != 'settled' or call.overrun for call in run.call_ids)):
            raise ControlError('question_unavailable')
        outputs = (event.payload.get('message') for event in run._trace_ready() if event.kind == 'pack.model.output')
        if protocol.tool_matches(outputs, 'PackQuestion', {'question': text}) != 1:
            raise ControlError('pack_question_not_received')
        question = self.env['smb.agent.question']._ask(run, run._requester(), text=text, money=True)
        run._set({'status': 'waiting_answer', 'question_id': question.id})
        run._event('pack.waiting_answer', {'run_ref': run.public_id, 'question_ref': question.public_id})
        return run

    def _question_waiting(self, question):
        return self.status == 'waiting_answer' and self.question_id == question

    def _on_question_expired(self, question):
        if self._question_waiting(question):
            self._set({'status': 'stopped', 'finished_at': now(self.env), 'result': {'code': 'question_expired'}})
            self._event('pack.finished', {'run_ref': self.public_id, 'status': 'stopped', 'code': 'question_expired'})

    @atomic
    def _read_tool(self, tool_key, key, args=None):
        run = self._owned()
        identifier(key)
        definition = run.version_id.definition['definition']
        chosen = [key for node in definition['nodes'] if node['kind'] == 'agent' for key in node['config'].get('tools', ())]
        if not isinstance(tool_key, str) or tool_key not in (*run._node_keys('read', 'tool_key'), *chosen):
            raise ControlError('tool_not_in_asset', 403)
        if tool_key in chosen:
            return run._read_scoped_tool(tool_key, args)
        if args not in (None, {}):
            raise ControlError('read_arguments_invalid', 422)
        run._require_tool(tool_key, 'call')
        run._lock()
        run.invalidate_recordset(['facts'])
        facts = run.facts or {}
        if tool_key in facts:
            return facts[tool_key]
        output = handler(READ_HANDLERS, tool_key)(self.env, run)
        facts = dict(facts, **{tool_key: output})
        run._set({'facts': facts, 'facts_hash': digest(facts)})
        run._event('pack.tool.read', {'run_ref': run.public_id, 'tool_key': tool_key, 'evidence_ref': output.get('evidence_ref')})
        return output

    def _read_scoped_tool(self, tool_key, args):
        tool = find_read_tool(self.env, tool_key)
        compiled = self.version_id.definition.get('optional_reads', ())
        if tool.to_dict() not in compiled:
            raise ControlError('pack_agent_changed')
        requester = self._requester()
        self.env['smb.job.function']._require(requester, self.store_id, [tool.function], 'call')
        try:
            args = tool.checked_arguments(args)
            frozen_key, args_hash = read_rules.read_key(tool_key, args)
        except ValueError as error:
            raise ControlError(str(error), 422) from error
        self._lock()
        facts = self.facts or {}
        if frozen_key in facts:
            return facts[frozen_key]
        try:
            index, remaining = read_rules.budget(facts)
        except ValueError as error:
            raise ControlError(str(error), 422) from error
        output = read_business_tool(self.env, requester, self.store_id, tool_key, args)
        output['evidence_ref'] = f'read:{self.public_id}:{index}'
        size = len(read_rules.json_bytes(output))
        if size > remaining:
            raise ControlError('read_limit_exceeded', 422)
        facts = dict(facts, **{frozen_key: output})
        self._set({'facts': facts, 'facts_hash': digest(facts)})
        self._event('pack.tool.read', {'run_ref': self.public_id, 'tool_key': tool_key, 'evidence_ref': output['evidence_ref'],
            'arguments_hash': args_hash, 'rows': len(output['rows']), 'bytes': size})
        return output

    def budget(self):
        run = self._scope()
        calls = run.call_ids.filtered(lambda call: call.status != 'refused')
        return {'max_calls': run.max_calls, 'calls': len(calls), 'token_limit': run.max_calls * self._reserve_tokens(),
                'cost_limit_micro_usd': run.max_calls * self._reserve_cost(),
                'used_or_held_tokens': sum(c.input_tokens + c.output_tokens if c.status == 'settled' else c.reserved_tokens for c in calls),
                'used_or_held_micro_usd': sum(c.actual_micro_usd if c.status == 'settled' else c.reserved_micro_usd for c in calls),
                'unresolved_calls': len(calls.filtered(lambda c: c.status != 'settled'))}

    def _reserve_tokens(self):
        return self.profile['max_input_tokens'] + self.profile['max_output_tokens']

    def _reserve_cost(self):
        return cost_micro(self.profile['max_input_tokens'], self.profile['max_output_tokens'], self.profile)

    @atomic
    def _reserve(self, key):
        run = self._owned()
        run._lock()
        cached, kh, rh = lookup(self.env, 'pack.reserve:' + run.public_id, key, [])
        if cached:
            return self.env['smb.pack.call'].search([('public_id', '=', cached.response_payload['call_ref'])], limit=1)
        calls = run.call_ids
        if calls.filtered(lambda c: c.status in ('held', 'unknown') or c.overrun):
            raise ControlError('model_usage_unresolved')
        budget = run.budget()
        if (budget['calls'] >= run.max_calls or budget['used_or_held_tokens'] + run._reserve_tokens() > budget['token_limit']
                or budget['used_or_held_micro_usd'] + run._reserve_cost() > budget['cost_limit_micro_usd']):
            raise ControlError('model_budget_exhausted')
        call = self.env['smb.pack.call']._make(run.store_id, {'run_id': run.id, 'status': 'held',
                                                              'reserved_tokens': run._reserve_tokens(), 'reserved_micro_usd': run._reserve_cost()})
        run._event('pack.model.reserved', {'run_ref': run.public_id, 'call_ref': call.public_id,
                                           'reserved_tokens': call.reserved_tokens, 'reserved_micro_usd': call.reserved_micro_usd})
        remember(self.env, run.store_id, 'pack.reserve:' + run.public_id, kh, rh, {'call_ref': call.public_id})
        return call

    @atomic
    def _log(self, kind, payload, key):
        run = self._owned()
        validate_trace(kind, payload)
        cached, kh, rh = lookup(self.env, 'pack.trace:' + run.public_id, key, [kind, payload])
        if cached:
            return cached.response_payload['event_ref']
        event = run._event('pack.' + kind, dict(payload, run_ref=run.public_id))
        remember(self.env, run.store_id, 'pack.trace:' + run.public_id, kh, rh, {'event_ref': event.public_id})
        return event.public_id

    def _trace_ready(self):
        run = self._scope()
        events = self.env['smb.control.event'].sudo().search([('store_id', '=', run.store_id.id)]).filtered(
            lambda e: e.payload.get('run_ref') == run.public_id)
        for call in run.call_ids.filtered(lambda call: call.status != 'refused'):
            inputs = events.filtered(lambda e: e.kind == 'pack.model.input' and e.payload.get('call_ref') == call.public_id)
            outputs = events.filtered(lambda e: e.kind == 'pack.model.output' and e.payload.get('call_ref') == call.public_id)
            if not inputs or not any(e.payload.get('response_id') == call.provider_response_id
                                     and e.payload.get('input_tokens') == call.input_tokens
                                     and e.payload.get('output_tokens') == call.output_tokens for e in outputs):
                raise ControlError('trace_not_received')
        selected = {key.split('#', 1)[0]: [] for key in (run.facts or {}) if '#' in key}
        if selected:
            starts = {event.payload.get('sdk_run_id'): event.payload.get('name') for event in events if event.kind == 'pack.tool.start'}
            for event in events.filtered(lambda row: row.kind == 'pack.tool.end'):
                name = starts.get(event.payload.get('sdk_run_id'))
                if name in selected:
                    output = event.payload.get('result')
                    if isinstance(output, dict) and isinstance(output.get('content'), str):
                        try:
                            output = json.loads(output['content'])
                        except ValueError:
                            continue
                    selected[name].append(output)
            if any(value not in selected[key.split('#', 1)[0]] for key, value in (run.facts or {}).items() if '#' in key):
                raise ControlError('trace_not_received')
        return events

    @atomic
    def _draft(self, tool_key, payload, key):
        run = self._owned()
        identifier(key)
        actions = run._node_keys('action', 'tool_key')
        if not isinstance(tool_key, str) or tool_key not in actions or tool_key not in run._pack().action_tool_keys:
            raise ControlError('tool_not_in_asset', 403)
        run._require_tool(tool_key, 'call')
        run._lock()
        run.invalidate_recordset(['facts', 'draft_id'])
        if not set(run._node_keys('read', 'tool_key')) <= set(run.facts or {}):
            raise ControlError('reads_incomplete')
        if not run.call_ids.filtered(lambda c: c.status == 'settled'):
            raise ControlError('model_call_required')
        if run.decision_protocol == protocol.CURRENT:
            schema = run._pack().agent['decision_schema']
            if not isinstance(payload, dict) or not set(schema['required']) <= set(payload) <= schema['properties'].keys():
                raise ControlError('draft_payload_invalid', 422)
            messages = (event.payload.get('message') for event in run._trace_ready() if event.kind == 'pack.model.output')
            if protocol.tool_matches(messages, 'PackDecision', payload) != 1:
                raise ControlError('pack_decision_not_received')
        normalized = handler(DRAFT_HANDLERS, tool_key)(self.env, run, payload)
        payload_hash = digest(normalized)
        if run.draft_id:
            if run.draft_id.payload_hash != payload_hash or run.draft_id.tool_key != tool_key:
                raise ControlError('draft_conflict')
            return run.draft_id
        draft = self.env['smb.tool.draft']._make(run.store_id, {'run_id': run.id, 'pack_ref': run.pack_ref, 'tool_key': tool_key,
                                                                'payload': normalized, 'payload_hash': payload_hash,
                                                                'status': 'draft', 'created_at': now(self.env)})
        run._set({'draft_id': draft.id})
        run._event('pack.draft.created', {'run_ref': run.public_id, 'draft_ref': draft.public_id, 'tool_key': tool_key,
                                          'payload_hash': payload_hash})
        return draft

    def _evaluate(self):
        run = self._scope()
        key = run._node_keys('verify', 'evaluator')[0]
        return dict(handler(EVALUATORS, key)(self.env, run), evaluator=key)

    @atomic
    def _finish(self, status, result):
        run = self._owned(running=False)
        if status not in END_STATES or not isinstance(result, dict):
            raise ControlError('invalid_result', 422)
        run._lock()
        run.invalidate_recordset(['status', 'result'])
        if run.status != 'running':
            if run.status != status or run.result != result:
                raise ControlError('run_already_finished')
            return run
        if status == 'verified':
            calls = run.call_ids.filtered(lambda call: call.status != 'refused')
            if not run.draft_id or not calls or any(c.status != 'settled' or c.overrun for c in calls):
                raise ControlError('run_not_verified')
            run._trace_ready()
            evaluation = run._evaluate()
            if not evaluation['passed']:
                raise ControlError('evaluation_failed')
            if (result.get('verified') is not True or result.get('run_ref') != run.public_id
                    or result.get('draft_ref') != run.draft_id.public_id or result.get('facts_hash') != run.facts_hash
                    or result.get('evaluation') != evaluation):
                raise ControlError('stored_result_mismatch')
        run._set({'status': status, 'result': result, 'finished_at': now(self.env)})
        run._event('pack.finished', {'run_ref': run.public_id, 'status': status})
        if status == 'verified' and run.version_id.publication_kind == 'published_asset' and live_effects_on(self.env):
            # The draft becomes a request for the owner's approval. Nothing is sent from here.
            self.env['smb.pack.effect']._open(run.draft_id)
        return run

    def _as_payload(self):
        run = self._scope()
        version, pack = run.version_id, run._pack()
        agent = pack.agent if pack else None
        if pack and run.decision_protocol != protocol.CURRENT:
            agent = pack.legacy_agent or agent
        return {'run_ref': run.public_id, 'pack_id': run.pack_ref, 'status': run.status, 'execution_kind': run.execution_kind,
                'question_capable': bool(run._requester() and run.decision_protocol == protocol.CURRENT and run.max_calls > 1),
                'question_state': run.question_id.state or None,
                'decision_protocol': run.decision_protocol, 'agent_hash': run.agent_hash or None,
                'subject': run.subject, 'facts': run.facts or {}, 'facts_hash': run.facts_hash, 'profile': run.profile,
                'budget': run.budget(), 'draft_ref': run.draft_id.public_id or None, 'result': run.result or None,
                'asset': {'version_ref': version.public_id, 'artifact_hash': version.artifact_hash, 'manifest': version.definition,
                          'agent': agent, 'pack': pack.to_dict() if pack else None}}


class PackCall(models.Model):
    _name = 'smb.pack.call'
    _inherit = 'smb.control.record'
    _description = 'Durable model-call reservation and reported usage of a pack run'

    run_id = fields.Many2one('smb.pack.run', required=True, readonly=True, ondelete='restrict', check_company=True)
    status = fields.Selection([(value, value) for value in ('held', 'settled', 'unknown', 'refused')], required=True, readonly=True)
    reserved_tokens = fields.Integer(required=True, readonly=True)
    reserved_micro_usd = fields.Integer(required=True, readonly=True)
    input_tokens = fields.Integer(readonly=True)
    output_tokens = fields.Integer(readonly=True)
    actual_micro_usd = fields.Integer(readonly=True)
    provider_response_id = fields.Char(readonly=True)
    overrun = fields.Boolean(readonly=True)

    @atomic
    def _settle(self, input_tokens, output_tokens, response_id):
        call = self._scope()
        call.run_id._owned()
        call._lock()
        if any(type(value) is not int or not 0 <= value <= 2147483647 for value in (input_tokens, output_tokens)):
            raise ControlError('invalid_usage', 422)
        identifier(response_id)
        if call.status == 'settled':
            if (call.input_tokens, call.output_tokens, call.provider_response_id) != (input_tokens, output_tokens, response_id):
                raise ControlError('usage_conflict')
            return call
        if call.status == 'refused':
            raise ControlError('usage_conflict')
        actual = cost_micro(input_tokens, output_tokens, call.run_id.profile)
        call._set({'status': 'settled', 'input_tokens': input_tokens, 'output_tokens': output_tokens, 'actual_micro_usd': actual,
                   'provider_response_id': response_id,
                   'overrun': input_tokens + output_tokens > call.reserved_tokens or actual > call.reserved_micro_usd})
        call._event('pack.model.settled', {'run_ref': call.run_id.public_id, 'call_ref': call.public_id, 'input_tokens': input_tokens,
                                           'output_tokens': output_tokens, 'micro_usd': actual, 'response_id': response_id})
        return call

    @atomic
    def _unknown(self):
        call = self._scope()
        call.run_id._owned()
        call._lock()
        if call.status == 'held':
            call._set({'status': 'unknown'})
        return call

    @atomic
    def _refused(self):
        call = self._scope()
        call.run_id._owned()
        call._lock()
        if call.status == 'refused':
            return call
        if call.status != 'held':
            raise ControlError('usage_conflict')
        call._set({'status': 'refused', 'actual_micro_usd': 0})
        call._event('pack.model.refused', {'run_ref': call.run_id.public_id, 'call_ref': call.public_id, 'micro_usd': 0})
        return call


class ToolDraft(models.Model):
    _name = 'smb.tool.draft'
    _inherit = 'smb.control.record'
    _description = 'A draft made by a tool pack; nothing in it has been posted, paid or sent'
    _order = 'id desc'

    run_id = fields.Many2one('smb.pack.run', required=True, readonly=True, ondelete='restrict', check_company=True)
    pack_ref = fields.Char(required=True, readonly=True)
    tool_key = fields.Char(required=True, readonly=True)
    payload = fields.Json(required=True, readonly=True)
    payload_hash = fields.Char(required=True, readonly=True)
    status = fields.Selection([('draft', '초안')], required=True, readonly=True)
    created_at = fields.Datetime(required=True, readonly=True)

    def _set(self, values):
        raise ValueError('Tool drafts are immutable.')

    def _as_payload(self):
        draft = self._scope()
        return {'draft_ref': draft.public_id, 'run_ref': draft.run_id.public_id, 'pack_id': draft.pack_ref, 'tool_key': draft.tool_key,
                'status': draft.status, 'payload': draft.payload, 'payload_hash': draft.payload_hash}
