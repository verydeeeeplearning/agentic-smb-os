"""Bounded deferred workflow control on existing native Tasks and inference Runs."""

from datetime import timedelta

from odoo import Command, api, fields, models

from odoo.addons.agentic_smb.api.records import ControlError, atomic, digest, iso, lookup, now, remember
from ..inventory_control_contract import PREDICATES, WAIT_PORTS, evaluate_predicate, route_to_agent, wait_port
from .replenishment import whole
from .studio_control_compiler import COMPILER_VERSION, template
from .studio_expression_compiler import COMPILER_VERSION as EXPRESSION_COMPILER_VERSION

CASES = ('replenishment', 'sufficient', 'over_budget')


def controlled(task):
    return task.studio_version_id.compilation_id.compiler_version in (COMPILER_VERSION, EXPRESSION_COMPILER_VERSION)


class ControlTask(models.Model):
    _inherit = 'smb.replenishment.task'

    studio_case_kind = fields.Selection([(case, case) for case in CASES], readonly=True, default='replenishment')
    workflow_cursor = fields.Char(readonly=True)
    workflow_epoch = fields.Integer(readonly=True, default=0)
    workflow_timer_count = fields.Integer(readonly=True, default=0)
    workflow_wait_state = fields.Selection([(state, state) for state in ('idle', 'scheduled', 'exhausted', 'terminal', 'blocked')],
                                         readonly=True, default='idle')
    workflow_last_observation_id = fields.Many2one('smb.control.event', readonly=True, check_company=True, ondelete='restrict')

    def _control_parts(self):
        version = self.studio_version_id._validate_asset()
        if not controlled(self):
            raise ControlError('inventory_control_required', 422)
        definition = version.definition['definition']
        roles = version.definition['node_roles']
        config = next(node['config'] for node in definition['nodes'] if node['id'] == roles['wait'])
        return definition, roles, config

    def _runtime_profile(self):
        return dict(self.studio_version_id.definition['model_profile']) if controlled(self) else super()._runtime_profile()

    def _workflow_route(self, facts, cursor, control=None):
        return route_to_agent(self._control_parts()[0], facts, cursor)

    def _workflow_snapshot(self, cursor, route):
        return {'cursor': cursor, 'entry_node_ref': cursor, 'epoch': self.workflow_epoch,
                'timer_count': self.workflow_timer_count, 'case_kind': self.studio_case_kind, 'route': route}

    def _workflow_resume_node(self, port):
        return self._control_parts()[1]['first_read']

    def _commit_workflow_route(self, route):
        return None

    def _workflow_park_context(self):
        return {}

    def _decision_due(self, facts):
        if self.reason == 'question_pending' and self.question_id.state == 'open':
            return False
        due = super()._decision_due(facts)
        if controlled(self):
            return due or bool(self.workflow_wait_state == 'scheduled' and self.next_action_at and self.next_action_at <= now(self.env))
        return due

    def _control_payload(self):
        _definition, roles, config = self._control_parts()
        return {'cursor': self.workflow_cursor or roles['start'], 'epoch': self.workflow_epoch,
            'timer_count': self.workflow_timer_count, 'max_rechecks': config['max_rechecks'],
            'next_check_at': iso(self.next_action_at), 'state': 'terminal' if self.status in ('succeeded', 'failed', 'cancelled') else self.workflow_wait_state,
            'wait_node_ref': roles['wait'], 'loop_ref': self.public_id + ':' + roles['wait']}

    def _as_payload(self):
        result = super()._as_payload()
        if controlled(self):
            result.update(workflow_control=self._control_payload(), case_kind=self.studio_case_kind)
        return result

    def _workflow_event(self, phase, payload, run=None):
        data = dict(payload, task_ref=self.public_id, goal_thread_ref=self.goal_thread_ref,
            version_ref=self.studio_version_id.public_id, definition_ref=self.studio_definition_id.public_id)
        if run:
            data['run_ref'] = run.public_id
        return self._event('replenishment.workflow.' + phase, data)

    @atomic
    def _start_run(self, sdk_versions, key, execution_kind='real'):
        if not controlled(self):
            return super()._start_run(sdk_versions, key, execution_kind)
        task = self._studio_worker_scope()
        task._lock()
        definition, roles, _config = task._control_parts()
        cursor = task.workflow_cursor or roles['start']
        expected = task._workflow_route(task._facts(), cursor)
        if not expected['agent_ref']:
            raise ControlError('workflow_observation_only')
        run = super()._start_run(sdk_versions, key, execution_kind)
        if run.status == 'running' and not run.workflow_control:
            route = task._workflow_route(run.facts, cursor)
            run._set({'workflow_control': task._workflow_snapshot(cursor, route)})
            task._workflow_event('run_started', {'control': run.workflow_control, 'facts_hash': run.facts_hash}, run)
        return run

    @atomic
    def _start_or_observe(self, sdk_versions, key, execution_kind='real'):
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
        changed = super()._decision_due(facts)
        due = bool(task.next_action_at and task.next_action_at <= now(self.env)
                   and task.workflow_wait_state == 'scheduled' and task.workflow_timer_count < config['max_rechecks'])
        cursor = task.workflow_cursor or roles['start']
        route = route_to_agent(definition, facts, cursor)
        if route['agent_ref']:
            if not changed:
                return {'kind': 'observation', 'observation': {'state': 'not_due', 'timer_accepted': False}, 'task': task._as_payload()}
            run = task._start_run(sdk_versions, key, execution_kind)
            remember(self.env, task.store_id, 'workflow.admit:' + task.public_id, kh, rh,
                     {'kind': 'run', 'run_ref': run.public_id})
            return {'kind': 'run', 'run': run._as_payload()}
        if not changed and not due:
            return {'kind': 'observation', 'observation': {'state': 'not_due', 'timer_accepted': False}, 'task': task._as_payload()}
        before = task.workflow_timer_count
        count = before + int(due)
        port = wait_port(task.status, count, config['max_rechecks'])
        state = 'exhausted' if port == 'exhausted' else 'scheduled'
        next_at = False if port == 'exhausted' else min(now(self.env) + timedelta(seconds=config['interval_seconds']), task.due_at)
        task._set({'workflow_timer_count': count, 'workflow_cursor': roles['first_read'], 'workflow_wait_state': state,
                   'next_action_at': next_at, 'last_facts_hash': digest(facts)})
        observation = {'loop_ref': task.public_id + ':' + roles['wait'], 'epoch': task.workflow_epoch,
            'timer_count_before': before, 'timer_count': count, 'max_rechecks': config['max_rechecks'],
            'timer_accepted': due, 'facts_hash': digest(facts), 'facts': facts, 'route': route,
            'port': port, 'state': state, 'next_check_at': iso(next_at), 'model_calls_delta': 0,
            'run_count': len(task.run_ids), 'call_count': len(task.run_ids.mapped('call_ids')), 'recorded_at': iso(now(self.env))}
        event = task._workflow_event('observation', observation)
        task._set({'workflow_last_observation_id': event.id})
        remember(self.env, task.store_id, 'workflow.admit:' + task.public_id, kh, rh,
                 {'kind': 'observation', 'observation': event.payload})
        return {'kind': 'observation', 'observation': event.payload, 'task': task._as_payload()}

    def _validate_studio_evaluation(self, report):
        if not controlled(self):
            return super()._validate_studio_evaluation(report)
        task = self._scope(active=True)
        version = task.studio_version_id._validate_asset()
        if (not task.studio_trial or version.publication_kind != 'evaluation_candidate' or version.compilation_id != report
                or task.active_run_id or not task.run_ids or task.studio_case_kind not in CASES):
            raise ControlError('exact_candidate_real_inventory_evaluation_required')
        expected_status = 'failed' if task.studio_case_kind == 'over_budget' else 'succeeded'
        if task.status != expected_status or (task.studio_case_kind == 'over_budget' and task.reason != 'budget_exhausted'):
            raise ControlError('inventory_case_outcome_mismatch')
        actions = []
        for run in task.run_ids:
            if run.execution_kind != 'real':
                raise ControlError('exact_candidate_real_inventory_evaluation_required')
            if run.status == 'blocked' and run.superseded_receipt:
                run._validate_superseded()
                continue
            if run.status != 'verified':
                raise ControlError('exact_candidate_real_inventory_evaluation_required')
            run._decision_ready(run._submitted_result())
            run._verify_effect()
            run._validate_control_trace(final=True)
            actions.append(run.effect_receipt['action'])
        evidence = task.completion_evidence or {}
        if task.studio_case_kind != 'over_budget' and (evidence.get('inventory', {}).get('free', -1) < int(task.target_qty)
                or evidence.get('purchase', {}).get('outstanding_qty') != 0):
            raise ControlError('stock_target_not_met')
        if task.studio_case_kind == 'replenishment':
            if not {'order', 'receive'} <= set(actions):
                raise ControlError('native_order_and_receipt_evaluation_required')
            observations = self.env['smb.control.event'].search([('workflow_task_id', '=', task.id),
                ('kind', '=', 'replenishment.workflow.observation')])
            accepted = observations.filtered(lambda event: event.payload.get('timer_accepted') is True)
            if not accepted:
                raise ControlError('workflow_timer_evaluation_required')
            for event in accepted:
                payload = event.payload
                route = task._workflow_route(payload['facts'], payload['route']['entry_node_ref'], payload.get('workflow_control'))
                if (payload.get('version_ref') != version.public_id or payload['route'] != route or route['agent_ref']
                        or digest(payload['facts']) != payload['facts_hash'] or payload['model_calls_delta'] != 0
                        or payload['timer_count'] != payload['timer_count_before'] + 1):
                    raise ControlError('workflow_observation_mismatch')
        elif task.studio_case_kind == 'sufficient':
            if actions != ['complete'] or task.purchase_id or int(task.initial_onhand) < int(task.target_qty):
                raise ControlError('inventory_case_outcome_mismatch')
        elif actions != ['fail'] or task.purchase_id:
            raise ControlError('inventory_case_outcome_mismatch')
        return task

    def _studio_panel(self):
        result = super()._studio_panel()
        if controlled(self):
            events = self.env['smb.control.event'].search([('workflow_task_id', '=', self.id)], order='id')
            result.update(case_kind=self.studio_case_kind, workflow_control=self._control_payload(),
                control_events=[{'ref': event.public_id, 'kind': event.kind, 'payload': event.payload} for event in events],
                case_coverage=self.studio_version_id.compilation_id._control_case_coverage())
            try:
                self.studio_version_id.compilation_id._accepted_control_cases()
                result['can_publish'] = self.studio_definition_id.current_revision_id == self.studio_version_id.compilation_id.revision_id
            except ControlError:
                result['can_publish'] = False
        return result


class ControlRun(models.Model):
    _inherit = 'smb.replenishment.run'

    workflow_control = fields.Json(readonly=True)
    park_receipt = fields.Json(readonly=True)
    superseded_receipt = fields.Json(readonly=True)

    def _as_payload(self):
        result = super()._as_payload()
        if controlled(self.task_id):
            result.update(workflow_control=self.workflow_control, park_receipt=self.park_receipt or None,
                          superseded_receipt=self.superseded_receipt or None)
        return result

    def _control_snapshot(self):
        definition, roles, config = self.task_id._control_parts()
        frozen = self.facts.get('workflow_asset', {})
        version = self.task_id.studio_version_id
        if (frozen.get('version_ref') != version.public_id or frozen.get('definition_hash') != version.definition['definition_hash']
                or frozen.get('definition') != definition or frozen.get('compiler_version') != version.compilation_id.compiler_version):
            raise ControlError('studio_evaluation_version_mismatch')
        control = self.workflow_control
        if (not isinstance(control, dict) or control.get('cursor') != control.get('entry_node_ref')
                or type(control.get('epoch')) is not int or control['epoch'] < 0
                or type(control.get('timer_count')) is not int or not 0 <= control['timer_count'] <= config['max_rechecks']
                or control.get('case_kind') != self.task_id.studio_case_kind):
            raise ControlError('workflow_control_snapshot_mismatch')
        try:
            expected = self.task_id._workflow_route(self.facts, control['cursor'], control)
        except ValueError as error:
            raise ControlError('workflow_control_snapshot_mismatch') from error
        if control.get('route') != expected or not expected['agent_ref']:
            raise ControlError('workflow_control_snapshot_mismatch')
        return definition, roles, config, expected

    def _validate_control_trace(self, final=False):
        definition, roles, _config, expected = self._control_snapshot()
        events = self.env['smb.control.event'].search([('replenishment_run_id', '=', self.id),
            ('kind', '=', 'replenishment.agent.checkpoint')], order='id')
        ends = [event.payload for event in events if event.payload.get('phase') == 'workflow.node.end']
        kinds = {node['id']: node['kind'] for node in definition['nodes']}
        for event in events:
            payload = event.payload
            if payload.get('phase') in ('workflow.node.start', 'workflow.node.end'):
                if (payload.get('workflow_control') != self.workflow_control
                        or payload.get('node_kind') != kinds.get(payload.get('node_ref'))):
                    raise ControlError('workflow_control_trace_mismatch')
        wanted = list(expected['node_refs'])
        if final:
            if not self.park_receipt:
                raise ControlError('workflow_park_receipt_required')
            wanted += [roles['action'], roles['verify'], roles['wait']]
            if self.park_receipt['port'] in ('done', 'exhausted'):
                wanted.append(roles['end'])
        if [event.get('node_ref') for event in ends] != wanted:
            raise ControlError('workflow_node_trace_missing')
        for branch in expected['branches']:
            output = next(event.get('output') for event in ends if event.get('node_ref') == branch['node_ref'])
            if output != self._workflow_condition_output(branch, definition):
                raise ControlError('workflow_branch_trace_mismatch')
        if final and next(event.get('output') for event in ends if event['node_ref'] == roles['wait']) != self.park_receipt:
            raise ControlError('workflow_park_trace_mismatch')
        return True

    def _workflow_condition_output(self, branch, definition):
        return evaluate_predicate(branch['predicate'], self.facts)

    def _decision_ready(self, decision):
        decision = super()._decision_ready(decision)
        if controlled(self.task_id):
            _definition, roles, _config, expected = self._control_snapshot()
            if expected['agent_ref'] == roles['budget_fail_agent'] and decision['action'] != 'fail':
                raise ControlError('workflow_branch_action_mismatch')
            self._validate_control_trace(final=bool(self.park_receipt))
        return decision

    def _before_inference_reserve(self, reserved_micro_usd):
        if controlled(self.task_id):
            self._control_snapshot()
            if not self.task_id._authorized():
                raise ControlError('replenishment_authorization_revoked', 403)
            if self.park_receipt or self.superseded_receipt:
                raise ControlError('workflow_segment_already_closed')
        return super()._before_inference_reserve(reserved_micro_usd)

    @atomic
    def _park(self, node_ref, key):
        run = self._owned()
        _definition, roles, config, _route = run._control_snapshot()
        if node_ref != roles['wait']:
            raise ControlError('workflow_wait_node_mismatch')
        if run.park_receipt:
            return run.park_receipt
        if run.status != 'running':
            raise ControlError('run_already_finished')
        run._verify_effect()
        task = run.task_id
        task._commit_workflow_route(run.workflow_control['route'])
        port = wait_port(task.status, task.workflow_timer_count, config['max_rechecks'])
        state = 'terminal' if port == 'done' else 'exhausted' if port == 'exhausted' else 'scheduled'
        next_at = min(now(self.env) + timedelta(seconds=config['interval_seconds']), task.due_at) if port == 'recheck' else False
        if port == 'recheck' and not task._authorized():
            next_at, state = False, 'blocked'
        epoch = task.workflow_epoch + 1
        resume = task._workflow_resume_node(port)
        task._set({'workflow_cursor': resume if port != 'done' else False, 'workflow_epoch': epoch,
                   'workflow_wait_state': state, 'next_action_at': next_at})
        receipt = {'node_ref': node_ref, 'port': port, 'task_ref': task.public_id, 'run_ref': run.public_id,
            'loop_ref': task.public_id + ':' + roles['wait'], 'epoch': epoch, 'timer_count': task.workflow_timer_count,
            'max_rechecks': config['max_rechecks'], 'next_check_at': iso(next_at), 'state': state,
            'resume_node_ref': resume if port != 'done' else None, 'goal_status': task.status,
            'facts_hash': digest(task._facts()), 'recorded_at': iso(now(self.env)), **task._workflow_park_context()}
        run._set({'park_receipt': receipt})
        task._workflow_event('parked', receipt, run)
        return receipt

    @atomic
    def _supersede(self):
        run = self._owned()
        run._control_snapshot()
        if run.superseded_receipt:
            return run
        if run.status != 'running' or run.effect_receipt or run.call_ids.filtered(lambda call: call.status != 'settled' or call.overrun):
            raise ControlError('workflow_supersede_not_safe')
        if run.call_ids:
            run._trace_ready()
        current = run.task_id._facts()
        if not run.task_id._authorized() or current['policy']['deadline_passed']:
            raise ControlError('workflow_supersede_authority_expired', 403)
        if digest(current) == run.facts_hash:
            raise ControlError('workflow_facts_not_changed')
        receipt = {'run_ref': run.public_id, 'task_ref': run.task_id.public_id, 'reason': 'replenishment_facts_changed',
            'facts_before_hash': run.facts_hash, 'facts_after_hash': digest(current), 'facts_after': current,
            'no_effect': True, 'recorded_at': iso(now(self.env))}
        run._set({'status': 'blocked', 'result': {'code': 'replenishment_facts_changed', 'superseded': True},
                  'superseded_receipt': receipt, 'finished_at': now(self.env)})
        run.task_id._set({'active_run_id': False})
        run.task_id._workflow_event('superseded', receipt, run)
        return run

    def _validate_superseded(self):
        self._control_snapshot()
        receipt = self.superseded_receipt or {}
        if (self.status != 'blocked' or self.effect_receipt or receipt.get('reason') != 'replenishment_facts_changed'
                or receipt.get('facts_before_hash') != self.facts_hash or receipt.get('no_effect') is not True
                or receipt.get('facts_after_hash') == self.facts_hash
                or digest(receipt.get('facts_after')) != receipt.get('facts_after_hash')
                or self.call_ids.filtered(lambda call: call.status != 'settled' or call.overrun)):
            raise ControlError('workflow_superseded_evidence_invalid')
        event = self.env['smb.control.event'].search([('replenishment_run_id', '=', self.id),
            ('kind', '=', 'replenishment.workflow.superseded')], limit=1)
        if not event or any(event.payload.get(key) != value for key, value in receipt.items()):
            raise ControlError('workflow_superseded_evidence_invalid')
        if self.call_ids:
            self._trace_ready()
        return True

    def _finish(self, status, result):
        if controlled(self.task_id) and status == 'verified':
            self._validate_control_trace(final=True)
        return super()._finish(status, result)

    def _trace_context(self):
        result = super()._trace_context()
        if self.workflow_control:
            result.update(workflow_cursor=self.workflow_control['cursor'], workflow_epoch=self.workflow_control['epoch'],
                          workflow_timer_count=self.workflow_control['timer_count'])
        return result


class ControlCompilation(models.Model):
    _inherit = 'smb.agent.compilation'

    def _accepted_control_cases(self):
        report = self._validate()
        versions = report.version_ids.filtered(lambda version: version.publication_kind == 'evaluation_candidate')
        tasks = self.env['smb.replenishment.task'].search([('studio_version_id', 'in', versions.ids), ('studio_trial', '=', True)], order='id desc')
        result = {}
        for case in CASES:
            for task in tasks.filtered(lambda item: item.studio_case_kind == case):
                try:
                    task._validate_studio_evaluation(report)
                    result[case] = task
                    break
                except ControlError:
                    continue
            if case not in result:
                raise ControlError('workflow_three_case_evaluation_required')
        if len({task.studio_version_id.id for task in result.values()}) != 1:
            raise ControlError('studio_evaluation_version_mismatch')
        if len({task.environment_id.id for task in result.values()}) != 3:
            raise ControlError('workflow_distinct_case_environments_required')
        return result

    def _control_case_coverage(self):
        versions = self.version_ids.filtered(lambda version: version.publication_kind == 'evaluation_candidate')
        tasks = self.env['smb.replenishment.task'].search([('studio_version_id', 'in', versions.ids), ('studio_trial', '=', True)], order='id desc')
        rows = []
        for case in CASES:
            candidates = tasks.filtered(lambda item: item.studio_case_kind == case)
            accepted, reason = False, 'not_run'
            chosen = candidates[:1]
            for task in candidates:
                try:
                    task._validate_studio_evaluation(self)
                    chosen, accepted, reason = task, True, None
                    break
                except ControlError as error:
                    if task == chosen:
                        reason = error.code
            rows.append({'case_kind': case, 'task_ref': chosen.public_id if chosen else None,
                'status': chosen.status if chosen else 'missing', 'accepted': accepted, 'reason': reason,
                'environment_ref': chosen.environment_id.public_id if chosen else None})
        return rows

    def _accepted_inventory_trial(self):
        return self._accepted_control_cases()['replenishment'] if self.compiler_version in (COMPILER_VERSION, EXPRESSION_COMPILER_VERSION) else super()._accepted_inventory_trial()

    def _evaluation_version_values(self, task):
        if self.compiler_version in (COMPILER_VERSION, EXPRESSION_COMPILER_VERSION):
            return {'native_evaluation_task_ids': [Command.set([item.id for item in self._accepted_control_cases().values()])]}
        return super()._evaluation_version_values(task)


class ControlVersion(models.Model):
    _inherit = 'smb.agent.version'

    native_evaluation_task_ids = fields.Many2many('smb.replenishment.task', 'smb_control_version_evaluation_rel',
        'version_id', 'task_id', readonly=True, check_company=True)

    def _inventory_case_values(self, environment, trial, case_kind):
        if self.compilation_id.compiler_version not in (COMPILER_VERSION, EXPRESSION_COMPILER_VERSION):
            return super()._inventory_case_values(environment, trial, case_kind)
        if not trial:
            if case_kind != 'replenishment':
                raise ControlError('inventory_evaluation_case_invalid', 422)
            return {'studio_case_kind': case_kind}
        start = next(node['config'] for node in self.definition['definition']['nodes'] if node['kind'] == 'start')
        product = environment.product_id.sudo().with_company(environment.company_id).with_context(warehouse_id=environment.warehouse_id.id)
        product.invalidate_recordset(['qty_available', 'free_qty', 'incoming_qty'])
        free, target = whole(product.free_qty), int(start['target_qty'])
        exceeded = max(target - free, 0) * int(environment.unit_price_minor) > int(start['budget_minor'])
        if ((case_kind == 'sufficient' and free < target)
                or (case_kind == 'over_budget' and (free >= target or not exceeded))
                or (case_kind == 'replenishment' and (free >= target or exceeded))):
            raise ControlError('inventory_case_environment_mismatch', 422)
        return {'studio_case_kind': case_kind}

    def _validate_asset(self):
        version = super()._validate_asset()
        if version.compilation_id.compiler_version in (COMPILER_VERSION, EXPRESSION_COMPILER_VERSION) and version.publication_kind == 'published_asset':
            tasks = version.native_evaluation_task_ids
            if (set(tasks.mapped('studio_case_kind')) != set(CASES) or len(tasks) != 3
                    or any(task.studio_version_id.compilation_id != version.compilation_id or not task.studio_trial for task in tasks)
                    or any(task.studio_version_id.publication_kind != 'evaluation_candidate' for task in tasks)
                    or len(set(tasks.mapped('studio_version_id').ids)) != 1
                    or len(set(tasks.mapped('environment_id').ids)) != 3
                    or tasks.filtered(lambda task: task.store_id != version.store_id)
                    or any(task.status != ('failed' if task.studio_case_kind == 'over_budget' else 'succeeded') for task in tasks)
                    or version.native_evaluation_task_id != tasks.filtered(lambda task: task.studio_case_kind == 'replenishment')):
                raise ControlError('workflow_three_case_evaluation_required')
        return version


class ControlDefinition(models.Model):
    _inherit = 'smb.agent.definition'

    @api.model
    def studio_bootstrap(self):
        result = super().studio_bootstrap()
        graph = template()
        palette = []
        labels = {'condition': '조건 분기', 'wait': '대기·재확인'}
        for node in graph['nodes']:
            if node['kind'] in ('condition', 'wait'):
                descriptors = PREDICATES[node['config']['predicate']] if node['kind'] == 'condition' else WAIT_PORTS
                palette.append({'kind': node['kind'], 'label': labels[node['kind']] + ' · ' + node['id'],
                    'default_config': node['config'], 'ports': [{'key': key, 'label': label} for key, label in descriptors]})
        result.update(control_template=graph, control_palette=result['palette'] + palette)
        return result

    def _studio_document(self):
        result = super()._studio_document()
        report = self.latest_compilation_id
        result['case_coverage'] = report._control_case_coverage() if report and report.compiler_version in (COMPILER_VERSION, EXPRESSION_COMPILER_VERSION) else []
        return result


class ControlEvent(models.Model):
    _inherit = 'smb.control.event'

    workflow_task_id = fields.Many2one('smb.replenishment.task', readonly=True, check_company=True, ondelete='restrict')

    def _make(self, store, values):
        if values.get('kind', '').startswith('replenishment.workflow.'):
            task = self.env['smb.replenishment.task'].search([('public_id', '=', values.get('payload', {}).get('task_ref'))], limit=1)._scope()
            if task.store_id != store:
                raise ControlError('workflow_observation_scope', 403)
            values = dict(values, workflow_task_id=task.id)
        return super()._make(store, values)
