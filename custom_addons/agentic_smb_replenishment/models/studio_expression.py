"""Typed conditions and persistent nested retry frames on the existing workflow control API."""

from datetime import timedelta
import math

from odoo import api, fields, models
from odoo.addons.agentic_smb.api.records import ControlError, atomic, digest, iso, lookup, now, remember, role
from ..inventory_control_contract import PREDICATES, wait_port
from ..inventory_expression_contract import (FIELDS, REGISTRY_VERSION, evaluate_condition, expression_tree,
    initial_context, role_map, route_to_agent, template)
from .studio import MANAGER
from .studio_expression_compiler import COMPILER_VERSION


def nested(task):
    return task.studio_version_id.compilation_id.compiler_version == COMPILER_VERSION


def validate_context(definition, context, timer_count):
    refs = role_map(definition)['loop_refs']
    limits = {node['id']: node['config']['max_iterations'] for node in definition['nodes'] if node['kind'] == 'loop'}
    if (not isinstance(context, dict) or set(context) != {'frames', 'advance'} or type(context['advance']) is not bool
            or not isinstance(context['frames'], dict) or set(context['frames']) != set(refs)
            or any(type(value) is not int or not 0 <= value <= limits[ref] for ref, value in context['frames'].items())):
        raise ControlError('inventory_nested_context_invalid')
    frames = context['frames']
    count = frames[refs[-1]]
    for index, ref in enumerate(refs[:-1]):
        count += max(0, frames[ref] - 1) * math.prod(limits[item] for item in refs[index + 1:])
    if count + int(context['advance']) != timer_count:
        raise ControlError('inventory_nested_counter_mismatch')


class ExpressionTask(models.Model):
    _inherit = 'smb.replenishment.task'

    workflow_loop_frames = fields.Json(readonly=True)

    def _workflow_route(self, facts, cursor, control=None):
        if not nested(self):
            return super()._workflow_route(facts, cursor, control)
        definition, roles, _config = self._control_parts()
        context = control.get('loop_context') if control is not None else self.env.context.get('smb_nested_admission_context')
        context = context or initial_context(definition, self.workflow_loop_frames or None)
        count = control['timer_count'] if control is not None else self.workflow_timer_count
        validate_context(definition, context, count)
        allowed = (roles['loop_refs'][-1],) if context['advance'] else (roles['start'], roles['first_read'])
        if cursor not in allowed:
            raise ControlError('inventory_nested_cursor_invalid')
        try:
            return route_to_agent(definition, facts, cursor, context)
        except (ValueError, KeyError, TypeError) as error:
            raise ControlError('inventory_nested_route_invalid') from error

    def _workflow_snapshot(self, cursor, route):
        result = super()._workflow_snapshot(cursor, route)
        if nested(self):
            result['loop_context'] = self.env.context['smb_nested_admission_context']
        return result

    def _workflow_resume_node(self, port):
        if nested(self):
            roles = self._control_parts()[1]
            return roles['loop_refs'][-1] if port == 'recheck' else roles['first_read']
        return super()._workflow_resume_node(port)

    def _commit_workflow_route(self, route):
        if nested(self):
            self._set({'workflow_loop_frames': route['loop_context_after']['frames']})
        return super()._commit_workflow_route(route)

    def _workflow_park_context(self):
        if nested(self):
            return {'loop_frames': self.workflow_loop_frames}
        return super()._workflow_park_context()

    def _control_payload(self):
        result = super()._control_payload()
        if nested(self):
            definition, roles, _config = self._control_parts()
            nodes = {node['id']: node for node in definition['nodes']}
            frames = self.workflow_loop_frames or initial_context(definition)['frames']
            result['loops'] = [{'node_ref': ref, 'parent_loop': nodes[ref]['config']['parent_loop'],
                'iteration': frames[ref], 'max_iterations': nodes[ref]['config']['max_iterations'], 'depth': index + 1}
                for index, ref in enumerate(roles['loop_refs'])]
        return result

    @atomic
    def _start_run(self, sdk_versions, key, execution_kind='real'):
        if nested(self) and 'smb_nested_admission_context' not in self.env.context:
            raise ControlError('workflow_admission_required')
        return super()._start_run(sdk_versions, key, execution_kind)

    @atomic
    def _start_or_observe(self, sdk_versions, key, execution_kind='real'):
        if not nested(self):
            return super()._start_or_observe(sdk_versions, key, execution_kind)
        task = self._studio_worker_scope()
        task._lock()
        if not isinstance(sdk_versions, dict) or len(str(sdk_versions)) > 4000 or execution_kind not in ('real', 'stub'):
            raise ControlError('invalid_run_configuration', 422)
        definition, roles, config = task._control_parts()
        cached, kh, rh = lookup(self.env, 'workflow.admit:' + task.public_id, key, [sdk_versions, execution_kind])
        if cached:
            receipt = cached.response_payload
            if receipt['kind'] == 'run':
                run = self.env['smb.replenishment.run'].search([('public_id', '=', receipt['run_ref'])], limit=1)
                if run.status == 'running':
                    raise ControlError('replenishment_run_in_progress')
                return {'kind': 'run', 'run': run._as_payload()}
            return {'kind': 'observation', 'observation': receipt['observation'], 'task': task._as_payload()}
        if task.status not in ('active', 'waiting'):
            raise ControlError('replenishment_task_terminal')
        if not task._authorized():
            raise ControlError('replenishment_authorization_revoked', 403)
        if task.run_ids.filtered(lambda run: run.status == 'running'):
            raise ControlError('replenishment_run_in_progress')
        if task.run_ids.mapped('call_ids').filtered(lambda call: call.status != 'settled' or call.overrun):
            raise ControlError('model_usage_unresolved')
        facts = task._facts()
        if facts['policy']['deadline_passed']:
            task._set({'status': 'failed', 'reason': 'deadline_passed', 'active_key': False,
                'next_action_at': False, 'workflow_wait_state': 'terminal', 'last_facts_hash': digest(facts)})
            event = task._workflow_event('deadline_expired', {'facts': facts, 'facts_hash': digest(facts),
                'loop_frames': task.workflow_loop_frames, 'model_calls_delta': 0, 'timer_accepted': False})
            remember(self.env, task.store_id, 'workflow.admit:' + task.public_id, kh, rh,
                {'kind': 'observation', 'observation': event.payload})
            return {'kind': 'observation', 'observation': event.payload, 'task': task._as_payload()}
        changed = digest(facts) != task.last_facts_hash
        due = bool(task.next_action_at and task.next_action_at <= now(self.env)
            and task.workflow_wait_state == 'scheduled' and task.workflow_timer_count < config['max_rechecks'])
        if not changed and not due:
            return {'kind': 'observation', 'observation': {'state': 'not_due', 'timer_accepted': False}, 'task': task._as_payload()}
        before = task.workflow_timer_count
        cursor = roles['loop_refs'][-1] if due else roles['start'] if task.workflow_epoch == 0 else roles['first_read']
        context = initial_context(definition, task.workflow_loop_frames or None, due)
        bound = task.with_context(smb_nested_admission_context=context)
        task._set({'workflow_timer_count': before + int(due), 'workflow_cursor': cursor})
        route = bound._workflow_route(facts, cursor)
        task._commit_workflow_route(route)
        if route['agent_ref']:
            run = bound._start_run(sdk_versions, key, execution_kind)
            remember(self.env, task.store_id, 'workflow.admit:' + task.public_id, kh, rh, {'kind': 'run', 'run_ref': run.public_id})
            return {'kind': 'run', 'run': run._as_payload()}
        count = task.workflow_timer_count
        port = wait_port(task.status, count, config['max_rechecks'])
        next_at = min(now(self.env) + timedelta(seconds=config['interval_seconds']), task.due_at) if port == 'recheck' else False
        task._set({'workflow_cursor': roles['loop_refs'][-1] if next_at else roles['first_read'],
            'workflow_wait_state': 'scheduled' if next_at else 'exhausted', 'next_action_at': next_at,
            'last_facts_hash': digest(facts)})
        control = {'loop_context': context, 'timer_count': count}
        observation = {'loop_ref': task.public_id + ':' + roles['wait'], 'epoch': task.workflow_epoch,
            'timer_count_before': before, 'timer_count': count, 'max_rechecks': config['max_rechecks'],
            'timer_accepted': due, 'facts_hash': digest(facts), 'facts': facts, 'route': route,
            'workflow_control': control, 'loop_frames': task.workflow_loop_frames, 'port': port,
            'state': task.workflow_wait_state, 'next_check_at': iso(next_at), 'model_calls_delta': 0,
            'run_count': len(task.run_ids), 'call_count': len(task.run_ids.mapped('call_ids')), 'recorded_at': iso(now(self.env))}
        event = task._workflow_event('observation', observation)
        task._set({'workflow_last_observation_id': event.id})
        remember(self.env, task.store_id, 'workflow.admit:' + task.public_id, kh, rh,
            {'kind': 'observation', 'observation': event.payload})
        return {'kind': 'observation', 'observation': event.payload, 'task': task._as_payload()}

    def _validate_studio_evaluation(self, report):
        result = super()._validate_studio_evaluation(report)
        if nested(self) and self.studio_case_kind == 'replenishment':
            roles = self._control_parts()[1]
            root = roles['loop_refs'][0]
            nodes = {node['id']: node for node in self._control_parts()[0]['nodes']}
            if len(roles['loop_refs']) > 1 and nodes[root]['config']['max_iterations'] > 1:
                observations = self.env['smb.control.event'].search([('workflow_task_id', '=', self.id),
                    ('kind', '=', 'replenishment.workflow.observation')])
                routes = [event.payload['route'] for event in observations] + [run.workflow_control['route'] for run in self.run_ids if run.workflow_control]
                if not any(step['node_ref'] == root and step['port'] == 'body' and step['iteration'] >= 2
                        for route in routes for step in route.get('loop_steps', [])):
                    raise ControlError('inventory_nested_rollover_evaluation_required')
        return result


class ExpressionRun(models.Model):
    _inherit = 'smb.replenishment.run'

    def _decision_ready(self, decision):
        decision = super()._decision_ready(decision)
        if nested(self.task_id):
            _definition, roles, _config, route = self._control_snapshot()
            if route['agent_ref'] == roles['complete_agent'] and decision['action'] not in ('complete', 'fail'):
                raise ControlError('workflow_branch_action_mismatch')
        return decision

    def _workflow_condition_output(self, branch, definition):
        if nested(self.task_id):
            node = next(node for node in definition['nodes'] if node['id'] == branch['node_ref'])
            return evaluate_condition(node, self.facts)
        return super()._workflow_condition_output(branch, definition)

    def _validate_control_trace(self, final=False):
        result = super()._validate_control_trace(final)
        if nested(self.task_id):
            events = self.env['smb.control.event'].search([('replenishment_run_id', '=', self.id),
                ('kind', '=', 'replenishment.agent.checkpoint')], order='id')
            ends = [event.payload for event in events if event.payload.get('phase') == 'workflow.node.end']
            actual = [event.get('output') for event in ends if event['node_kind'] == 'loop']
            if actual != self.workflow_control['route']['loop_steps']:
                raise ControlError('inventory_nested_trace_mismatch')
            visits = {}
            opened = None
            for event in events:
                payload = event.payload
                if payload.get('phase') == 'workflow.node.start':
                    if opened is not None:
                        raise ControlError('inventory_nested_visit_mismatch')
                    opened = (payload['node_ref'], payload.get('visit'))
                elif payload.get('phase') == 'workflow.node.end':
                    if opened != (payload['node_ref'], payload.get('visit')):
                        raise ControlError('inventory_nested_visit_mismatch')
                    opened = None
            if final and opened is not None:
                raise ControlError('inventory_nested_visit_mismatch')
            for event in ends:
                ref = event['node_ref']
                visits[ref] = visits.get(ref, 0) + 1
                if event.get('visit') != visits[ref]:
                    raise ControlError('inventory_nested_visit_mismatch')
        return result


class ExpressionDefinition(models.Model):
    _inherit = 'smb.agent.definition'

    @api.model
    def studio_validate_expression(self, expression):
        role(self.env, MANAGER)
        try:
            expression_tree(expression)
            return {'valid': True, 'registry_version': REGISTRY_VERSION}
        except ValueError as error:
            return {'valid': False, 'code': str(error), 'registry_version': REGISTRY_VERSION}

    @api.model
    def studio_bootstrap(self):
        result = super().studio_bootstrap()
        graph = template()
        palette = []
        for node in graph['nodes']:
            if node['kind'] in ('condition', 'loop', 'wait'):
                ports = PREDICATES[node['config']['role']] if node['kind'] == 'condition' else (
                    [('body', '반복 본문'), ('exhausted', '상위 반복·종료')] if node['kind'] == 'loop' else
                    [('done', '업무 종료'), ('recheck', '다음 시각에 재확인'), ('exhausted', '전체 재확인 상한')])
                palette.append({'kind': node['kind'], 'label': {'condition': '직접 조건식', 'loop': '중첩 반복', 'wait': '대기'}[node['kind']] + ' · ' + node['id'],
                    'default_config': node['config'], 'ports': [{'key': key, 'label': label} for key, label in ports]})
        result.update(expression_template=graph, expression_palette=result['palette'] + palette,
            expression_fields=FIELDS, expression_registry_version=REGISTRY_VERSION)
        return result
