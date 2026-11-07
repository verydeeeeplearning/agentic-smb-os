import json
from decimal import Decimal, InvalidOperation

from odoo import fields, models

from .agent_profile import PROFILES, cost_micro
from .control_record import ControlError, atomic, identifier, lookup, now, remember, role


def validate_trace(kind, payload):
    if kind not in ('model.input', 'model.output', 'model.error', 'tool.start', 'tool.end', 'tool.error',
                    'decision', 'result', 'failure', 'checkpoint') or not isinstance(payload, dict):
        raise ControlError('invalid_trace', 422)
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    if len(encoded.encode()) > 48000 or any('"' + k + '"' in encoded.lower() for k in (
            'api_key', 'authorization', 'lease_token', 'dispatch_token', 'reasoning', 'reasoning_content',
            'x-secret-key', 'x-access-key', 'secret_key', 'access_key')):
        raise ControlError('unsafe_trace', 422)


class SmbAgentRun(models.Model):
    _name = 'smb.agent.run'
    _inherit = 'smb.control.record'
    _description = 'SDK execution and received trace references'
    _order = 'id desc'

    goal_id = fields.Many2one('smb.goal', required=True, readonly=True, ondelete='restrict', check_company=True)
    actor_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    execution_kind = fields.Selection([('real', '실제 모델'), ('stub', '모델 대역')], required=True, readonly=True)
    status = fields.Selection([(v, v) for v in ('running', 'verified', 'stopped', 'failed')], required=True, readonly=True)
    profile = fields.Json(required=True, readonly=True)
    sdk_versions = fields.Json(required=True, readonly=True)
    started_at = fields.Datetime(required=True, readonly=True)
    finished_at = fields.Datetime(readonly=True)
    result = fields.Json(readonly=True)
    call_ids = fields.One2many('smb.agent.model.call', 'run_id', readonly=True)

    def _owned(self):
        run = self._scope()
        role(self.env, 'worker')
        if run.actor_id.id != self.env.uid:
            raise ControlError('run_owner', 403)
        run.goal_id._chain()
        return run

    def _as_payload(self):
        run = self._scope()
        return {'run_ref': run.public_id, 'goal_ref': run.goal_id.public_id, 'execution_kind': run.execution_kind,
                'status': run.status, 'profile': run.profile, 'sdk_versions': run.sdk_versions,
                'result': run.result or None, 'call_refs': run.call_ids.mapped('public_id')}

    @atomic
    def _reserve(self, key, epoch, lease_token):
        run = self._owned()
        goal = run.goal_id
        goal._lease_guard(epoch, lease_token)
        goal._new_guard()
        cached, kh, rh = lookup(self.env, 'model.reserve:' + run.public_id, key, [epoch])
        if cached:
            return self.env['smb.agent.model.call'].search([('public_id', '=', cached.response_payload['call_ref'])], limit=1)
        calls = goal.agent_call_ids
        if run.status != 'running' or calls.filtered(lambda c: c.status in ('held', 'unknown') or c.overrun):
            raise ControlError('model_usage_unresolved')
        budget = goal._agent_budget()
        profile = run.profile
        reserve_tokens = profile['max_input_tokens'] + profile['max_output_tokens']
        reserve_cost = cost_micro(profile['max_input_tokens'], profile['max_output_tokens'], profile)
        if (len(calls) >= goal.agent_max_calls or budget['used_or_held_tokens'] + reserve_tokens > goal.agent_token_limit
                or budget['used_or_held_micro_usd'] + reserve_cost > goal.agent_cost_limit_micro):
            raise ControlError('model_budget_exhausted')
        call = self.env['smb.agent.model.call']._make(goal.store_id, {
            'goal_id': goal.id, 'run_id': run.id, 'status': 'held',
            'reserved_tokens': reserve_tokens, 'reserved_micro_usd': reserve_cost,
        })
        goal._event('agent.model.reserved', {'run_ref': run.public_id, 'call_ref': call.public_id,
                                           'reserved_tokens': reserve_tokens, 'reserved_micro_usd': reserve_cost}, goal=goal)
        remember(self.env, goal.store_id, 'model.reserve:' + run.public_id, kh, rh, {'call_ref': call.public_id})
        return call

    @atomic
    def _log(self, kind, payload, key):
        run = self._owned()
        validate_trace(kind, payload)
        cached, kh, rh = lookup(self.env, 'agent.trace:' + run.public_id, key, [kind, payload])
        if not cached:
            event = run.goal_id._event('agent.' + kind, dict(payload, run_ref=run.public_id), goal=run.goal_id)
            remember(self.env, run.store_id, 'agent.trace:' + run.public_id, kh, rh, {'event_ref': event.public_id})
            return event.public_id
        return cached.response_payload['event_ref']

    @atomic
    def _finish(self, status, result):
        run = self._owned()
        if status not in ('verified', 'stopped', 'failed') or not isinstance(result, dict):
            raise ControlError('invalid_result', 422)
        if run.status != 'running':
            if run.status != status or run.result != result:
                raise ControlError('run_already_finished')
            return run
        if status == 'verified':
            if run.goal_id.status != 'succeeded' or not run.call_ids or any(c.status != 'settled' or c.overrun for c in run.call_ids):
                raise ControlError('run_not_verified')
            run._trace_ready()
            goal = run.goal_id
            if (result.get('verified') is not True or result.get('goal_ref') != goal.public_id
                    or result.get('goal_status') != goal.status or result.get('runtime_thread_id') != goal.runtime_thread_id
                    or result.get('snapshot_ref') != goal.deployment_snapshot_id.public_id
                    or result.get('operation_refs') != goal.operation_ids.mapped('public_id')
                    or result.get('model_budget') != goal._agent_budget()):
                raise ControlError('stored_result_mismatch')
        run._set({'status': status, 'result': result, 'finished_at': now(self.env)})
        if status == 'failed' and result.get('code') == 'model_budget_exhausted' and run.goal_id.status in ('active', 'waiting'):
            goal = run.goal_id
            budget = goal._agent_budget()
            if (budget['calls'] >= goal.agent_max_calls or budget['used_or_held_tokens'] + 11000 > goal.agent_token_limit
                    or budget['used_or_held_micro_usd'] + 1500 > goal.agent_cost_limit_micro):
                goal._set({'status': 'waiting', 'waiting_reason': 'budget_exhausted', 'revision': goal.revision + 1})
                goal._event('agent.budget_exhausted', {'run_ref': run.public_id}, goal=goal)
        return run

    def _trace_ready(self):
        run = self._scope()
        events = self.env['smb.control.event'].search([('goal_id', '=', run.goal_id.id)]).filtered(
            lambda e: e.payload.get('run_ref') == run.public_id)
        for call in run.call_ids:
            inputs = events.filtered(lambda e: e.kind == 'agent.model.input' and e.payload.get('call_ref') == call.public_id)
            outputs = events.filtered(lambda e: e.kind == 'agent.model.output' and e.payload.get('call_ref') == call.public_id)
            if not inputs or not any(e.payload.get('response_id') == call.provider_response_id
                                     and e.payload.get('input_tokens') == call.input_tokens
                                     and e.payload.get('output_tokens') == call.output_tokens for e in outputs):
                raise ControlError('trace_not_received')
        tool_names = {e.payload.get('result', {}).get('name') for e in events if e.kind == 'agent.tool.end'}
        if not run.call_ids or not {'read_goal', 'read_policy'} <= tool_names:
            raise ControlError('tool_evidence_missing')
        return events


class SmbAgentModelCall(models.Model):
    _name = 'smb.agent.model.call'
    _inherit = 'smb.control.record'
    _description = 'Durable inference reservation and reported provider usage'

    goal_id = fields.Many2one('smb.goal', required=True, readonly=True, ondelete='restrict', check_company=True)
    run_id = fields.Many2one('smb.agent.run', required=True, readonly=True, ondelete='restrict', check_company=True)
    status = fields.Selection([(s, s) for s in ('held', 'settled', 'unknown')], required=True, readonly=True)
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
        if any(type(v) is not int or not 0 <= v <= 2147483647 for v in (input_tokens, output_tokens)):
            raise ControlError('invalid_usage', 422)
        identifier(response_id)
        if call.status == 'settled':
            if (call.input_tokens, call.output_tokens, call.provider_response_id) != (input_tokens, output_tokens, response_id):
                raise ControlError('usage_conflict')
            return call
        actual_cost = cost_micro(input_tokens, output_tokens, call.run_id.profile)
        call._set({'status': 'settled', 'input_tokens': input_tokens, 'output_tokens': output_tokens,
                   'actual_micro_usd': actual_cost, 'provider_response_id': response_id,
                   'overrun': input_tokens + output_tokens > call.reserved_tokens or actual_cost > call.reserved_micro_usd})
        call.goal_id._event('agent.model.settled', {'run_ref': call.run_id.public_id, 'call_ref': call.public_id,
                            'input_tokens': input_tokens, 'output_tokens': output_tokens,
                            'micro_usd': actual_cost, 'response_id': response_id}, goal=call.goal_id)
        return call

    @atomic
    def _unknown(self):
        call = self._scope()
        call.run_id._owned()
        call._lock()
        if call.status != 'settled':
            call._set({'status': 'unknown'})
        return call


class SmbAgentGoal(models.Model):
    _inherit = 'smb.goal'

    agent_instruction = fields.Text(readonly=True, string='Agent 업무 요청')
    agent_max_calls = fields.Integer(readonly=True, string='모델 호출 한도')
    agent_token_limit = fields.Integer(readonly=True, string='모델 토큰 한도')
    agent_cost_limit_micro = fields.Integer(readonly=True)
    agent_run_ids = fields.One2many('smb.agent.run', 'goal_id', readonly=True)
    agent_call_ids = fields.One2many('smb.agent.model.call', 'goal_id', readonly=True)

    @atomic
    def _configure_agent(self, instruction, max_calls=4, token_limit=44000, cost_usd='0.006'):
        role(self.env, 'manager')
        goal = self._chain()
        if goal.agent_instruction or goal.operation_ids or goal.agent_run_ids:
            raise ControlError('agent_configuration_sealed')
        profile = goal.deployment_snapshot_id.normalized_settings.get('model_profile')
        if not isinstance(profile, dict) or profile != PROFILES.get(profile.get('version')):
            raise ControlError('agent_snapshot_required')
        if not isinstance(instruction, str) or not 1 <= len(instruction.strip()) <= 2000:
            raise ControlError('invalid_agent_instruction', 422)
        try:
            if not isinstance(cost_usd, str):
                raise ValueError()
            cost = Decimal(cost_usd) * 1000000
            if not cost.is_finite() or cost != int(cost) or not 0 <= cost <= 6000:
                raise ValueError()
        except (InvalidOperation, ValueError, TypeError, OverflowError) as exc:
            raise ControlError('invalid_model_budget', 422) from exc
        if type(max_calls) is not int or not 1 <= max_calls <= 4 or type(token_limit) is not int or not 0 <= token_limit <= 44000:
            raise ControlError('invalid_model_budget', 422)
        goal._set({'agent_instruction': instruction.strip(), 'agent_max_calls': max_calls,
                   'agent_token_limit': token_limit, 'agent_cost_limit_micro': int(cost)})
        goal._event('agent.configured', {'profile_version': profile['version']}, goal=goal)
        return goal

    def _agent_budget(self):
        goal = self._scope()
        calls = goal.agent_call_ids
        return {'max_calls': goal.agent_max_calls, 'calls': len(calls), 'token_limit': goal.agent_token_limit,
                'cost_limit_micro_usd': goal.agent_cost_limit_micro,
                'used_or_held_tokens': sum(c.input_tokens + c.output_tokens if c.status == 'settled' else c.reserved_tokens for c in calls),
                'used_or_held_micro_usd': sum(c.actual_micro_usd if c.status == 'settled' else c.reserved_micro_usd for c in calls),
                'unresolved_calls': len(calls.filtered(lambda c: c.status != 'settled'))}

    @atomic
    def _authorize(self, operation, epoch, lease_token, expected_revision, key):
        goal = self._chain(operation)
        if goal.agent_instruction and operation.status == 'prepared':
            goal._lease_guard(epoch, lease_token, expected_revision)
            budget = goal._agent_budget()
            if (budget['unresolved_calls'] or goal.agent_call_ids.filtered('overrun')
                    or budget['used_or_held_tokens'] > goal.agent_token_limit
                    or budget['used_or_held_micro_usd'] > goal.agent_cost_limit_micro):
                raise ControlError('model_budget_unresolved_or_exceeded')
            runs = goal.agent_run_ids.filtered(lambda r: r.status == 'running' and r.actor_id.id == self.env.uid)
            if not runs:
                raise ControlError('agent_decision_required')
            events = runs[0]._trace_ready()
            decisions = events.filtered(lambda e: e.kind == 'agent.decision').sorted('id', reverse=True)
            decision = decisions[0].payload if decisions else {}
            if (decision.get('action') != 'spend' or decision.get('amount_minor') != goal.amount_minor
                    or decision.get('observed_goal_revision') != goal.revision
                    or set(decision.get('evidence_refs', [])) != {goal.deployment_snapshot_id.public_id, goal.delegation_id.public_id}):
                raise ControlError('agent_decision_required')
        return super()._authorize(operation, epoch, lease_token, expected_revision, key)

    @atomic
    def _start_agent_run(self, epoch, lease_token, execution_kind, sdk_versions, key):
        role(self.env, 'worker')
        goal = self._chain()
        goal._lease_guard(epoch, lease_token)
        goal._new_guard()
        profile = goal.deployment_snapshot_id.normalized_settings.get('model_profile')
        if (not goal.agent_instruction or execution_kind not in ('real', 'stub') or not isinstance(sdk_versions, dict)
                or not isinstance(profile, dict) or profile != PROFILES.get(profile.get('version'))):
            raise ControlError('invalid_agent_run', 422)
        cached, kh, rh = lookup(self.env, 'agent.start:' + goal.public_id, key, [epoch, execution_kind, sdk_versions])
        if cached:
            return self.env['smb.agent.run'].search([('public_id', '=', cached.response_payload['run_ref'])], limit=1)
        running = goal.agent_run_ids.filtered(lambda r: r.actor_id.id == self.env.uid and r.status == 'running'
                                              and r.execution_kind == execution_kind and r.sdk_versions == sdk_versions)
        if running:
            run = running[0]
            remember(self.env, goal.store_id, 'agent.start:' + goal.public_id, kh, rh, {'run_ref': run.public_id})
            goal._event('agent.resumed', {'run_ref': run.public_id}, goal=goal)
            return run
        run = self.env['smb.agent.run']._make(goal.store_id, {
            'goal_id': goal.id, 'actor_id': self.env.uid, 'execution_kind': execution_kind, 'status': 'running',
            'profile': profile, 'sdk_versions': sdk_versions, 'started_at': now(self.env),
        })
        remember(self.env, goal.store_id, 'agent.start:' + goal.public_id, kh, rh, {'run_ref': run.public_id})
        goal._event('agent.started', {'run_ref': run.public_id, 'execution_kind': execution_kind}, goal=goal)
        return run

    def _as_payload(self):
        payload = super()._as_payload()
        if self.agent_instruction:
            payload['agent'] = {'instruction': self.agent_instruction, 'profile': self.deployment_snapshot_id.normalized_settings['model_profile'],
                                'budget': self._agent_budget(), 'runs': [run._as_payload() for run in self.agent_run_ids]}
            payload['boundary']['model'] = 'see_agent_runs'
        return payload
