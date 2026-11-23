from uuid import uuid4

from odoo import api, fields, models

from odoo.addons.agentic_smb.api.records import ControlError, atomic, canonical, identifier, now, role
from odoo.addons.agentic_smb.api.profiles import PROFILE

from ..flow_schema import QUESTION, accepts, output_schema


class FlowAgentRun(models.Model):
    _name = 'smb.flow.agent.run'
    _inherit = 'smb.inference.run'
    _description = '업무 흐름의 Agent 단계 실행'
    _inference_call_model = 'smb.flow.agent.call'
    _inference_namespace = 'flow'
    _inference_trace_field = 'flow_agent_run_id'

    flow_id = fields.Many2one('smb.flow.run', required=True, readonly=True, check_company=True, ondelete='restrict')
    step_ref = fields.Char(required=True, readonly=True)
    packet = fields.Json(required=True, readonly=True)
    gateway_confirmed = fields.Boolean(readonly=True)
    call_ids = fields.One2many('smb.flow.agent.call', 'run_id', readonly=True)

    @api.model
    def _queue(self, mode):
        role(self.env, 'build_worker' if mode == 'trial' else 'worker')
        domain = [('mode', '=', mode), ('status', '=', 'waiting'), ('wait_for', '=', 'agent'),
                  ('store_id.active', '=', True), ('store_id.member_ids', 'in', [self.env.uid]),
                  ('company_id', 'in', self.env.companies.ids)]
        return self.env['smb.flow.run'].sudo().search(domain, limit=30, order='id').mapped('public_id')

    @api.model
    @atomic
    def _begin(self, reference, mode, execution_kind, sdk_versions):
        role(self.env, 'build_worker' if mode == 'trial' else 'worker')
        flow = self.env['smb.flow.run'].sudo().search([('public_id', '=', identifier(reference))], limit=1)
        if not flow or flow.mode != mode or flow.store_id.company_id not in self.env.companies \
                or not flow.store_id.active or self.env.user not in flow.store_id.member_ids:
            raise ControlError('flow_worker_mode', 403)
        if execution_kind not in ('real', 'stub') or not isinstance(sdk_versions, dict) or len(canonical(sdk_versions)) > 4000:
            raise ControlError('invalid_flow_agent_run', 422)
        flow._lock()
        if flow.status != 'waiting' or flow.wait_for != 'agent':
            raise ControlError('flow_step_not_waiting')
        actor_env = flow._actor_env()
        previous = self.sudo().search([('flow_id', '=', flow.id), ('step_ref', '=', flow.current_step)], order='id desc')
        running = previous.filtered(lambda run: run.status == 'running')
        if running:
            prior = running[0]
            if (prior.actor_id != self.env.user or prior.execution_kind != execution_kind
                    or prior.sdk_versions != sdk_versions):
                raise ControlError('flow_agent_owner', 403)
            return prior.with_env(self.env)
        version = flow.version_id.with_env(actor_env)._validate_asset()
        step = next(step for step in version.definition['definition']['steps']
                    if step['id'] == flow.current_step)
        config = step['config']
        if len(previous.mapped('call_ids')) >= config['calls']:
            raise ControlError('model_budget_exhausted')
        facts = flow.facts or {}
        answer = flow.trigger.get('answers', {}).get(step['id'])
        if answer:
            facts = {**facts, 'trial_answer': answer}
        try:
            schema = output_schema(config['output'], facts)
        except ValueError as error:
            raise ControlError(str(error), 422) from error
        packet = {'facts': facts, 'facts_hash': flow.facts_hash, 'instruction': config['instruction'], 'schema': schema,
                  'can_ask': not flow.question_id and (mode == 'trial' or config['calls'] > 1), 'max_bytes': config['input_bytes'],
                  'max_calls': config['calls']}
        if len(canonical(packet).encode()) > config['input_bytes']:
            raise ControlError('model_input_limit', 422)
        child = self._make(flow.store_id, {'flow_id': flow.id, 'step_ref': step['id'], 'actor_id': self.env.uid,
            'requested_by_id': flow.requested_by_id.id,
            'packet': packet, 'thread_ref': str(uuid4()), 'execution_kind': execution_kind, 'status': 'running',
            'profile': dict(PROFILE, version='flow-luna-1', max_input_tokens=config['input_bytes']), 'sdk_versions': sdk_versions,
            'decision_protocol': self._admit_decision_protocol(sdk_versions), 'started_at': now(self.env)})
        flow._event('flow.agent.started', {'run_ref': flow.public_id, **child._trace_context(), 'thread_ref': child.thread_ref})
        return child

    def _owned(self):
        child = self._scope(active=True)
        flow = child.flow_id.sudo()
        role(self.env, 'build_worker' if flow.mode == 'trial' else 'worker')
        if child.actor_id != self.env.user:
            raise ControlError('flow_agent_owner', 403)
        flow._lock()
        child._lock()
        flow._actor_env()
        return child

    def _before_inference_reserve(self, reserved_micro_usd):
        previous = self.sudo().search([('flow_id', '=', self.flow_id.id), ('step_ref', '=', self.step_ref)])
        if len(previous.mapped('call_ids')) >= self.packet['max_calls']:
            raise ControlError('model_budget_exhausted')

    def _trace_context(self):
        return {'flow_ref': self.flow_id.sudo().public_id, 'agent_run_ref': self.public_id, 'step_ref': self.step_ref,
                'facts_hash': self.packet['facts_hash']}

    def _trace_ready(self):
        # This step receives server-frozen inputs without calling business tools.
        events = self.env['smb.control.event'].sudo().search([('flow_agent_run_id', '=', self.id)], order='id')
        for call in self.call_ids:
            evidence = events.filtered(lambda event: event.payload.get('call_ref') == call.public_id)
            if (not any(event.kind == 'flow.agent.model.input' for event in evidence)
                    or not any(event.kind == 'flow.agent.model.output' and event.payload.get('response_id') == call.response_id
                               and event.payload.get('input_tokens') == call.input_tokens
                               and event.payload.get('output_tokens') == call.output_tokens for event in evidence)):
                raise ControlError('trace_not_received')
        return events

    def _payload(self):
        return {'run_ref': self.public_id, 'thread_ref': self.thread_ref, 'profile': self.profile, 'packet': self.packet,
                'status': self.status, 'mode': self.flow_id.sudo().mode,
                'unresolved': any(call.status in ('held', 'unknown') for call in self.call_ids),
                'response_ids': self.call_ids.filtered(lambda call: call.status == 'settled').mapped('response_id')}

    @atomic
    def _complete(self, result, confirmed):
        child = self._owned()
        if child.status == 'verified' and child.result == result:
            return child
        flow = child.flow_id.sudo()
        if (child.status != 'running' or flow.status != 'waiting' or flow.current_step != child.step_ref
                or flow.facts_hash != child.packet['facts_hash']):
            raise ControlError('flow_step_not_waiting')
        question = child.packet['can_ask'] and accepts(QUESTION, result)
        schema = QUESTION if question else child.packet['schema']
        if not accepts(schema, result) or not child.call_ids:
            raise ControlError('invalid_flow_model_result', 422)
        child._require_received_decision(schema['title'], result)
        refs = child.call_ids.mapped('response_id')
        if (not isinstance(confirmed, list) or any(not isinstance(ref, str) for ref in confirmed)
                or (flow.mode == 'trial' and child.execution_kind == 'real' and sorted(refs) != sorted(confirmed))
                or (flow.mode != 'trial' and confirmed)):
            raise ControlError('flow_gateway_confirmation_required', 422)
        child._set({'status': 'verified', 'finished_at': now(self.env), 'result': result,
                    'gateway_confirmed': flow.mode == 'trial' and child.execution_kind == 'real' and sorted(refs) == sorted(confirmed)})
        actor_flow = flow.with_user(flow.requested_by_id).with_context(allowed_company_ids=[flow.company_id.id])
        if question:
            if flow.mode == 'trial':
                flow._set({'status': 'stopped', 'evidence': {'code': 'answer_needed', 'step': child.step_ref, 'question': result['question']}})
                flow._event('flow.stopped', {'run_ref': flow.public_id, 'step': child.step_ref, 'code': 'answer_needed'})
            else:
                actor_flow._ask(result['question'], money=True)
        else:
            step = next(step for step in flow.version_id.definition['definition']['steps'] if step['id'] == child.step_ref)
            actor_flow._frozen_output(step, {'agent_run_ref': child.public_id, 'facts_hash': flow.facts_hash}, result, kind='model')
            actor_flow._advance()
        return child

    @atomic
    def _fail(self):
        child = self._owned()
        if child.status == 'running':
            child._set({'status': 'failed', 'finished_at': now(self.env)})
            flow = child.flow_id.sudo()
            flow._set({'status': 'failed', 'evidence': {'step': child.step_ref, 'code': 'flow_agent_failed'}})
            flow._event('flow.failed', {'run_ref': flow.public_id, **flow.evidence})
        return child


class FlowAgentCall(models.Model):
    _name = 'smb.flow.agent.call'
    _inherit = 'smb.inference.call'
    _description = '업무 흐름의 모델 호출'

    run_id = fields.Many2one('smb.flow.agent.run', required=True, readonly=True, check_company=True, ondelete='restrict')
    status = fields.Selection(selection_add=[('refused', '호출 거절')], ondelete={'refused': 'set default'}, default='held')

    @atomic
    def _refused(self):
        self.run_id._owned()
        if self.status not in ('held', 'refused'):
            raise ControlError('model_usage_conflict')
        self._set({'status': 'refused'})


class FlowAgentEvent(models.Model):
    _inherit = 'smb.control.event'

    flow_agent_run_id = fields.Many2one('smb.flow.agent.run', readonly=True, index=True, check_company=True, ondelete='set null')

    def _make(self, store, values):
        reference = values.get('payload', {}).get('agent_run_ref')
        if reference and values.get('kind', '').startswith('flow.agent.'):
            run = self.env['smb.flow.agent.run'].sudo().search([('public_id', '=', reference)], limit=1)
            if not run or run.store_id != store:
                raise ControlError('flow_agent_trace_scope', 403)
            values = dict(values, flow_agent_run_id=run.id)
        return super()._make(store, values)
