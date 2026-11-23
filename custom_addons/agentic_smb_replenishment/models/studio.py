from datetime import timedelta

from odoo import api, fields, models

from odoo.addons.agentic_smb.api.records import ControlError, atomic, digest, identifier, iso, lookup, now, remember, role
from odoo.addons.agentic_smb.api.registries import enabled_packs
from .replenishment import BOUNDARY, PROFILE, VIRTUAL
from .studio_compiler import COMPILER_VERSION, ERROR_MESSAGES, compile_definition, palette, template
from .studio_control_compiler import COMPILER_VERSION as CONTROL_COMPILER_VERSION, CONTROL_PROFILE, compile_definition as compile_control_definition
from ..inventory_control_contract import CONDITION_REGISTRY_VERSION, role_map
from .studio_expression_compiler import COMPILER_VERSION as EXPRESSION_COMPILER_VERSION, EXPRESSION_PROFILE, compile_definition as compile_expression_definition
from ..inventory_expression_contract import REGISTRY_VERSION as EXPRESSION_REGISTRY_VERSION, role_map as expression_roles

MANAGER = 'agentic_smb_replenishment.group_replenishment_manager'
WORKER = 'agentic_smb_replenishment.group_replenishment_worker'
NATIVE_COMPILERS = (COMPILER_VERSION, CONTROL_COMPILER_VERSION, EXPRESSION_COMPILER_VERSION)


def native_bundle(value, packs=None):
    nested = value.get('schema_version') == 5
    controlled = value.get('schema_version') in (4, 5)
    definition, definition_hash = (compile_expression_definition if nested else compile_control_definition if controlled else compile_definition)(value, packs)
    roles = expression_roles(definition) if nested else role_map(definition) if controlled else {
        kind: next(node['id'] for node in definition['nodes'] if node['kind'] == kind)
        for kind in ('start', 'agent', 'action', 'verify', 'end')}
    result = {'definition': definition, 'definition_hash': definition_hash,
        'ordered_node_ids': [node['id'] for node in definition['nodes']], 'node_roles': roles,
        'model_profile': dict(EXPRESSION_PROFILE if nested else CONTROL_PROFILE if controlled else PROFILE),
        'compiler_version': EXPRESSION_COMPILER_VERSION if nested else CONTROL_COMPILER_VERSION if controlled else COMPILER_VERSION, 'execution_mode': 'virtual_erp'}
    if controlled:
        result['condition_registry_version'] = EXPRESSION_REGISTRY_VERSION if nested else CONDITION_REGISTRY_VERSION
        result['deferred_edges'] = [edge for edge in definition['edges'] if edge['from'] == roles['wait'] and edge['port'] == 'recheck']
    return result


def native_manifest(value):
    return isinstance(value, dict) and value.get('compiler_version') in NATIVE_COMPILERS


def graph_error(error):
    code = error.code if isinstance(error, ControlError) else 'inventory_schema_required'
    return {'code': code, 'message': ERROR_MESSAGES.get(code, '정의와 실행 설정을 확인해 주세요.'),
            'node_ref': getattr(error, 'node_ref', None)}


def forbid_native_uninstall(records):
    if records:
        raise ControlError('native_asset_history_requires_module')


class StudioAgentDefinition(models.Model):
    _inherit = 'smb.agent.definition'

    studio_task_ids = fields.One2many('smb.replenishment.task', 'studio_definition_id', readonly=True)

    @atomic
    def _compile(self):
        if self.current_revision_id.definition.get('schema_version') not in (3, 4, 5):
            return super()._compile()
        role(self.env, MANAGER)
        draft = self._scope(active=True)
        draft._lock()
        head = draft.current_revision_id
        compiler_version = EXPRESSION_COMPILER_VERSION if head.definition.get('schema_version') == 5 else CONTROL_COMPILER_VERSION if head.definition.get('schema_version') == 4 else COMPILER_VERSION
        if digest(head.definition) != head.definition_hash:
            raise ControlError('draft_hash_mismatch')
        existing = self.env['smb.agent.compilation'].search([
            ('revision_id', '=', head.id), ('valid', '=', True), ('compiler_version', '=', compiler_version)], limit=1)
        if existing:
            return existing._validate(fresh=True)
        try:
            bundle = native_bundle(head.definition, enabled_packs(self.env))
            artifact_hash = digest(bundle)
            values = {'valid': True, 'manifest': dict(bundle, artifact_hash=artifact_hash),
                      'artifact_hash': artifact_hash, 'errors': []}
        except (ControlError, TypeError, ValueError, KeyError) as error:
            values = {'valid': False, 'manifest': {}, 'errors': [graph_error(error)]}
        report = self.env['smb.agent.compilation']._make(draft.store_id, dict(values,
            revision_id=head.id, compiler_version=compiler_version, compiled_at=now(self.env)))
        draft._set({'latest_compilation_id': report.id})
        return report

    @api.model
    def _studio_definition(self, reference):
        role(self.env, MANAGER)
        identifier(reference)
        record = self.search([('public_id', '=', reference)], limit=1)
        if not record:
            raise ControlError('studio_definition_unavailable', 404)
        record._scope(active=True)
        if record.current_revision_id.definition.get('schema_version') not in (3, 4, 5):
            raise ControlError('inventory_schema_required', 422)
        return record

    @api.model
    def _studio_environment(self, reference, store):
        identifier(reference)
        environment = self.env['smb.replenishment.environment'].search([('public_id', '=', reference)], limit=1)
        if not environment:
            raise ControlError('studio_environment_unavailable', 404)
        environment._validate(mode=VIRTUAL)
        if environment.store_id != store or environment.owner_id != self.env.user:
            raise ControlError('studio_environment_scope', 403)
        worker = environment.studio_worker_id.sudo()
        if (not worker or not worker.active or not worker.with_user(worker).has_group(WORKER)
                or worker not in store.sudo().member_ids or store.company_id not in worker.company_ids):
            raise ControlError('studio_worker_not_configured', 403)
        return environment

    def _studio_head(self, expected_revision):
        self._scope(active=True)
        if type(expected_revision) is not int or expected_revision != self.revision:
            raise ControlError('draft_revision_conflict')
        return self

    def _studio_document(self):
        draft = self._scope()
        report = draft.latest_compilation_id
        trials = draft.studio_task_ids.filtered('studio_trial').sorted('id', reverse=True)
        executions = draft.studio_task_ids.filtered(lambda task: not task.studio_trial).sorted('id', reverse=True)
        published = draft.published_version_id
        return {'ref': draft.public_id, 'name': draft.name, 'store_ref': draft.store_id.public_id,
            'revision': draft.revision, 'definition': draft.current_revision_id.definition,
            'current_compilation': {'ref': report.public_id, 'valid': report.valid, 'errors': report.errors or [],
                'revision': report.revision_id.revision, 'stale': report.revision_id != draft.current_revision_id,
                'artifact_hash': report.artifact_hash} if report else None,
            'published_version': {'ref': published.public_id, 'revision': published.compilation_id.revision_id.revision,
                'artifact_hash': published.artifact_hash} if published else None,
            'evaluation_task': trials[0]._studio_panel() if trials else None,
            'execution_task': executions[0]._studio_panel() if executions else None, 'boundary': dict(BOUNDARY)}

    def action_edit(self):
        if self.current_revision_id.definition.get('schema_version') in (3, 4, 5):
            self._scope()
            return {'type': 'ir.actions.client', 'tag': 'agentic_smb_replenishment.studio',
                    'name': 'Workflow Studio', 'params': {'definition_ref': self.public_id}}
        return super().action_edit()

    @api.model
    def studio_bootstrap(self):
        role(self.env, MANAGER)
        environments = self.env['smb.replenishment.environment'].search([('owner_id', '=', self.env.uid), ('mode', '=', VIRTUAL)], order='id')
        environments = environments.filtered(lambda item: item.store_id.active)
        stores = environments.mapped('store_id')
        drafts = self.search([('store_id', 'in', stores.ids)], order='id desc', limit=100)
        drafts = drafts.filtered(lambda draft: draft.current_revision_id.definition.get('schema_version') in (3, 4, 5))
        return {'stores': [{'ref': store.public_id, 'name': store.name} for store in stores],
            'environments': [{'ref': item.public_id, 'name': item.name, 'store_ref': item.store_id.public_id,
                'product_name': item.product_id.sudo().display_name, 'configured': bool(item.studio_worker_id)} for item in environments],
            'definitions': [{'ref': item.public_id, 'name': item.name, 'revision': item.revision,
                'published_version_ref': item.published_version_id.public_id or None} for item in drafts],
            'palette': palette(), 'template': template(), 'boundary': dict(BOUNDARY)}

    @api.model
    def studio_create(self, store_ref, name, definition, key):
        role(self.env, MANAGER)
        identifier(store_ref)
        store = self.env['smb.store'].search([('public_id', '=', store_ref)], limit=1)
        if not store:
            raise ControlError('store_unavailable', 403)
        if not isinstance(definition, dict) or definition.get('schema_version') not in (3, 4, 5):
            raise ControlError('inventory_schema_required', 422)
        return self._new(store, name, definition, key)._studio_document()

    @api.model
    def studio_open(self, definition_ref):
        return self._studio_definition(definition_ref)._studio_document()

    @api.model
    def studio_save(self, definition_ref, definition, expected_revision, key):
        draft = self._studio_definition(definition_ref)
        if not isinstance(definition, dict) or definition.get('schema_version') not in (3, 4, 5):
            raise ControlError('inventory_schema_required', 422)
        draft._save(definition, expected_revision, key)
        return draft._studio_document()

    @api.model
    def studio_compile(self, definition_ref, expected_revision):
        draft = self._studio_definition(definition_ref)._studio_head(expected_revision)
        draft._compile()
        return draft._studio_document()

    @api.model
    def studio_test(self, definition_ref, expected_revision, environment_ref, key, case_kind='replenishment'):
        draft = self._studio_definition(definition_ref)._studio_head(expected_revision)
        report = draft._compile()._validate(fresh=True)
        environment = self._studio_environment(environment_ref, draft.store_id)
        report._candidate()._new_inventory_task(environment, key, trial=True, case_kind=case_kind)
        return draft._studio_document()

    @api.model
    def studio_poll(self, task_ref):
        role(self.env, MANAGER)
        identifier(task_ref)
        task = self.env['smb.replenishment.task'].search([('public_id', '=', task_ref)], limit=1)
        if not task or not task.studio_version_id:
            raise ControlError('studio_task_unavailable', 404)
        return task._studio_panel()

    @api.model
    def studio_arrival(self, task_ref, quantity, external_ref, key):
        role(self.env, MANAGER)
        identifier(task_ref)
        task = self.env['smb.replenishment.task'].search([('public_id', '=', task_ref)], limit=1)
        if not task or not task.studio_version_id:
            raise ControlError('studio_task_unavailable', 404)
        task._scope(active=True)
        task._arrival(external_ref, quantity, key)
        return task._studio_panel()

    @api.model
    def studio_publish(self, definition_ref, expected_revision):
        draft = self._studio_definition(definition_ref)._studio_head(expected_revision)
        draft._compile()._publish()
        return draft._studio_document()

    @api.model
    def studio_execute_published(self, definition_ref, version_ref, environment_ref, key):
        draft = self._studio_definition(definition_ref)
        identifier(version_ref)
        version = self.env['smb.agent.version'].search([('public_id', '=', version_ref)], limit=1)
        if (not version or version.compilation_id.revision_id.definition_id != draft
                or version.publication_kind != 'published_asset' or version.execution_mode != 'virtual_erp'):
            raise ControlError('published_inventory_asset_required', 403)
        environment = self._studio_environment(environment_ref, draft.store_id)
        version._new_inventory_task(environment, key, trial=False)
        return draft._studio_document()


class StudioCompilation(models.Model):
    _inherit = 'smb.agent.compilation'

    def _validate(self, fresh=False):
        if self.compiler_version not in NATIVE_COMPILERS:
            return super()._validate(fresh=fresh)
        report = self._scope(active=True)
        if not report.valid or not native_manifest(report.manifest):
            raise ControlError('valid_compilation_required')
        bundle = native_bundle(report.revision_id.definition)
        if (digest(report.revision_id.definition) != report.revision_id.definition_hash
                or report.compiler_version != bundle['compiler_version']
                or digest(bundle) != report.artifact_hash
                or report.manifest != dict(bundle, artifact_hash=report.artifact_hash)):
            raise ControlError('compiled_artifact_mismatch')
        return report

    @atomic
    def _candidate(self):
        if self.compiler_version not in NATIVE_COMPILERS:
            return super()._candidate()
        role(self.env, MANAGER)
        report = self._validate(fresh=True)
        draft = report.revision_id.definition_id
        draft._lock()
        if draft.current_revision_id != report.revision_id:
            raise ControlError('draft_head_changed')
        existing = report.version_ids.filtered(lambda version: version.publication_kind == 'evaluation_candidate')
        return existing or self.env['smb.agent.version']._make(report.store_id, {
            'name': draft.name + ' · 시험 후보', 'definition': report.manifest, 'artifact_hash': report.artifact_hash,
            'execution_mode': 'virtual_erp', 'publication_kind': 'evaluation_candidate', 'compilation_id': report.id})

    def action_evaluate(self):
        if self.compiler_version in NATIVE_COMPILERS:
            self._scope()
            return {'type': 'ir.actions.client', 'tag': 'agentic_smb_replenishment.studio',
                    'name': 'Workflow Studio', 'params': {'definition_ref': self.revision_id.definition_id.public_id}}
        return super().action_evaluate()

    def _accepted_inventory_trial(self):
        report = self._validate()
        candidates = report.version_ids.filtered(lambda version: version.publication_kind == 'evaluation_candidate')
        tasks = self.env['smb.replenishment.task'].search([
            ('studio_version_id', 'in', candidates.ids), ('studio_trial', '=', True), ('status', '=', 'succeeded')], order='id desc')
        for task in tasks:
            try:
                task._validate_studio_evaluation(report)
                return task
            except ControlError:
                continue
        raise ControlError('exact_candidate_real_inventory_evaluation_required')

    @atomic
    def _publish(self):
        if self.compiler_version not in NATIVE_COMPILERS:
            return super()._publish()
        role(self.env, MANAGER)
        report = self._validate(fresh=True)
        draft = report.revision_id.definition_id
        draft._lock()
        if draft.current_revision_id != report.revision_id:
            raise ControlError('draft_head_changed')
        existing = report.version_ids.filtered(lambda version: version.publication_kind == 'published_asset')
        if existing:
            existing._validate_asset()
            return existing
        task = report._accepted_inventory_trial()
        version = self.env['smb.agent.version']._make(report.store_id, {
            'name': draft.name, 'definition': report.manifest, 'artifact_hash': report.artifact_hash,
            'execution_mode': 'virtual_erp', 'publication_kind': 'published_asset', 'compilation_id': report.id,
            'native_evaluation_task_id': task.id, **report._evaluation_version_values(task)})
        draft._set({'published_version_id': version.id})
        report._event('agent.inventory_published', {'version_ref': version.public_id,
            'artifact_hash': report.artifact_hash, 'evaluation_task_ref': task.public_id})
        return version

    def _evaluation_version_values(self, task):
        return {}


class StudioVersion(models.Model):
    _inherit = 'smb.agent.version'

    execution_mode = fields.Selection(selection_add=[('virtual_erp', '가상 환경에서 Odoo 실행')],
                                      ondelete={'virtual_erp': forbid_native_uninstall})
    native_evaluation_task_id = fields.Many2one('smb.replenishment.task', readonly=True, check_company=True, ondelete='restrict')

    def _validate_asset(self):
        if self.execution_mode != 'virtual_erp':
            return super()._validate_asset()
        version = self._scope(active=True)
        report = version.compilation_id._validate()
        if (report.compiler_version not in NATIVE_COMPILERS or version.definition != report.manifest
                or version.artifact_hash != report.artifact_hash
                or version.publication_kind not in ('evaluation_candidate', 'published_asset')):
            raise ControlError('version_artifact_mismatch')
        if version.publication_kind == 'published_asset' and not version.native_evaluation_task_id:
            raise ControlError('exact_candidate_real_inventory_evaluation_required')
        if version.publication_kind == 'published_asset':
            trial = version.native_evaluation_task_id._scope()
            if (not trial.studio_trial or trial.status != 'succeeded' or trial.store_id != version.store_id
                    or trial.studio_version_id.publication_kind != 'evaluation_candidate'
                    or trial.studio_version_id.compilation_id != report):
                raise ControlError('studio_evaluation_version_mismatch')
        return version

    def _new_trial_goal(self, instruction, cost_usd='0.006'):
        if self.execution_mode == 'virtual_erp':
            raise ControlError('use_inventory_studio')
        return super()._new_trial_goal(instruction, cost_usd=cost_usd)

    @atomic
    def _new_inventory_task(self, environment, key, trial=False, case_kind='replenishment'):
        role(self.env, MANAGER)
        version = self._validate_asset()
        if trial != (version.publication_kind == 'evaluation_candidate'):
            raise ControlError('inventory_asset_stage_mismatch')
        environment = environment.with_env(self.env)._validate()
        if environment.store_id != version.store_id or environment.owner_id != self.env.user:
            raise ControlError('studio_environment_scope', 403)
        self.env['smb.agent.definition']._studio_environment(environment.public_id, version.store_id)
        controlled = version.compilation_id.compiler_version in (CONTROL_COMPILER_VERSION, EXPRESSION_COMPILER_VERSION)
        if case_kind not in ('replenishment', 'sufficient', 'over_budget') or (not controlled and case_kind != 'replenishment'):
            raise ControlError('inventory_evaluation_case_invalid', 422)
        semantic = [version.public_id, environment.public_id, trial]
        if controlled:
            semantic.append(case_kind)
        cached, kh, rh = lookup(self.env, 'studio.inventory_task', key, semantic)
        if cached:
            return self.env['smb.replenishment.task'].search([('public_id', '=', cached.response_payload['task_ref'])], limit=1)._scope()
        start = next(node for node in version.definition['definition']['nodes'] if node['kind'] == 'start')['config']
        case_values = version._inventory_case_values(environment, trial, case_kind)
        task = self.env['smb.replenishment.task']._new(environment, start['target_qty'], start['budget_minor'],
            now(self.env) + timedelta(hours=2), 'studio:' + digest([version.public_id, environment.public_id, key]))
        task._set(dict(case_values, studio_version_id=version.id, studio_trial=trial,
                   studio_definition_id=version.compilation_id.revision_id.definition_id.id))
        remember(self.env, version.store_id, 'studio.inventory_task', kh, rh, {'task_ref': task.public_id})
        task._event('studio.inventory_task_created', {'task_ref': task.public_id, 'version_ref': version.public_id,
            'compilation_ref': version.compilation_id.public_id, 'trial': trial})
        return task

    def _inventory_case_values(self, environment, trial, case_kind):
        return {}


class StudioEnvironment(models.Model):
    _inherit = 'smb.replenishment.environment'

    studio_worker_id = fields.Many2one('res.users', readonly=True, ondelete='restrict', string='제작 시험 실행 계정')


class StudioInventoryTask(models.Model):
    _inherit = 'smb.replenishment.task'

    studio_version_id = fields.Many2one('smb.agent.version', readonly=True, check_company=True, ondelete='restrict')
    studio_definition_id = fields.Many2one('smb.agent.definition', readonly=True, check_company=True, ondelete='restrict')
    studio_trial = fields.Boolean(readonly=True)

    def _studio_worker_scope(self):
        role(self.env, WORKER)
        task = self._scope(active=True)
        if task.environment_id.studio_worker_id != self.env.user or not self.env.user.active:
            raise ControlError('studio_worker_required', 403)
        task.studio_version_id._validate_asset()
        return task

    @atomic
    def _start_run(self, sdk_versions, key, execution_kind='real'):
        if self.studio_version_id:
            self._studio_worker_scope()
        return super()._start_run(sdk_versions, key, execution_kind)

    def _guard(self):
        task = super()._guard()
        if task.studio_version_id:
            version = task.studio_version_id._validate_asset()
            if version.store_id != task.store_id or version.compilation_id.revision_id.definition_id != task.studio_definition_id:
                raise ControlError('studio_version_scope', 403)
            start = next(node for node in version.definition['definition']['nodes'] if node['kind'] == 'start')['config']
            if task.target_qty != start['target_qty'] or task.budget_minor != start['budget_minor']:
                raise ControlError('studio_start_policy_mismatch')
        return task

    def _facts(self):
        payload = super()._facts()
        if self.studio_version_id:
            version = self.studio_version_id._validate_asset()
            report = version.compilation_id
            payload['workflow_asset'] = {'version_ref': version.public_id, 'compilation_ref': report.public_id,
                'definition_ref': report.revision_id.definition_id.public_id, 'draft_revision': report.revision_id.revision,
                'definition_hash': report.manifest['definition_hash'], 'definition': report.manifest['definition'],
                'compiler_version': report.compiler_version, 'publication_kind': version.publication_kind,
                'ordered_node_ids': report.manifest['ordered_node_ids'], 'node_roles': report.manifest['node_roles']}
        return payload

    def _validate_studio_evaluation(self, report):
        task = self._scope(active=True)
        version = task.studio_version_id._validate_asset()
        evidence = task.completion_evidence or {}
        if (not task.studio_trial or version.publication_kind != 'evaluation_candidate' or version.compilation_id != report
                or task.status != 'succeeded' or task.active_run_id or not task.run_ids
                or task.run_ids.filtered(lambda run: run.execution_kind != 'real' or run.status != 'verified')
                or evidence.get('inventory', {}).get('free', -1) < int(task.target_qty)
                or evidence.get('purchase', {}).get('outstanding_qty') != 0):
            raise ControlError('exact_candidate_real_inventory_evaluation_required')
        actions = set()
        for run in task.run_ids:
            run._decision_ready(run._submitted_result())
            run._verify_effect()
            frozen = run.facts.get('workflow_asset', {})
            if frozen.get('version_ref') != version.public_id or frozen.get('definition_hash') != report.manifest['definition_hash']:
                raise ControlError('studio_evaluation_version_mismatch')
            events = self.env['smb.control.event'].search([('replenishment_run_id', '=', run.id),
                ('kind', '=', 'replenishment.agent.checkpoint')], order='id')
            ended = [event.payload.get('node_ref') for event in events if event.payload.get('phase') == 'workflow.node.end']
            if ended != report.manifest['ordered_node_ids']:
                raise ControlError('workflow_node_trace_missing')
            actions.add(run.effect_receipt.get('action'))
        if not {'order', 'receive'} <= actions:
            raise ControlError('native_order_and_receipt_evaluation_required')
        return task

    def _studio_panel(self):
        task = self._scope()
        payload = task._facts()
        runs = []
        for run in task.run_ids.sorted('id'):
            events = self.env['smb.control.event'].search([('replenishment_run_id', '=', run.id),
                ('kind', '=', 'replenishment.agent.checkpoint')], order='id')
            node_events = [event.payload for event in events if event.payload.get('phase', '').startswith('workflow.node.')]
            runs.append({'ref': run.public_id, 'status': run.status, 'thread_ref': run.thread_ref,
                'result': run.result or None, 'effect_receipt': run.effect_receipt or None, 'node_events': node_events,
                'calls': len(run.call_ids), 'usage': run._budget(), 'execution_kind': run.execution_kind})
        can_publish = False
        if task.studio_trial:
            try:
                report = task.studio_version_id.compilation_id
                task._validate_studio_evaluation(report)
                can_publish = report.revision_id == task.studio_definition_id.current_revision_id
            except ControlError:
                pass
        return {'ref': task.public_id, 'environment_ref': task.environment_id.public_id, 'status': task.status, 'reason': task.reason or None,
            'inventory': payload['inventory'], 'purchase': payload['purchase'], 'arrivals': payload['arrivals'],
            'runs': runs, 'can_publish': can_publish, 'boundary': dict(BOUNDARY),
            'version_ref': task.studio_version_id.public_id, 'trial': task.studio_trial,
            'draft_revision': task.studio_version_id.compilation_id.revision_id.revision,
            'definition_hash': task.studio_version_id.definition['definition_hash'],
            'artifact_hash': task.studio_version_id.artifact_hash,
            'publication_kind': task.studio_version_id.publication_kind,
            'goal_thread_ref': task.goal_thread_ref, 'completed_at': iso(task.completed_at)}

    @api.model
    def _studio_queue(self):
        role(self.env, WORKER)
        # shortcut: first 100 active goals; add cursor scheduling before larger installations.
        tasks = self.search([('studio_version_id', '!=', False),
            ('environment_id.studio_worker_id', '=', self.env.uid), '|',
            ('status', 'in', ['active', 'waiting']), ('run_ids.status', '=', 'running')], order='id', limit=100)
        return {'task_refs': tasks.mapped('public_id'), 'boundary': dict(BOUNDARY)}


class StudioInventoryRun(models.Model):
    _inherit = 'smb.replenishment.run'

    def _trace_context(self):
        result = super()._trace_context()
        asset = self.facts.get('workflow_asset')
        if asset:
            result.update(workflow_version_ref=asset['version_ref'], workflow_compilation_ref=asset['compilation_ref'],
                workflow_definition_ref=asset['definition_ref'], workflow_definition_hash=asset['definition_hash'],
                workflow_draft_revision=asset['draft_revision'])
        return result

    def _before_inference_reserve(self, reserved_micro_usd):
        if self.task_id.studio_version_id:
            self.task_id._studio_worker_scope()
        return super()._before_inference_reserve(reserved_micro_usd)
