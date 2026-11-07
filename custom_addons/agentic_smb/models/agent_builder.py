from datetime import timedelta
from uuid import uuid4

from odoo import fields, models

from .agent_compiler import COMPILER_VERSION, compile_definition
from .agent_profile import I4_PROFILE
from .control_record import ControlError, atomic, canonical, digest, identifier, lookup, now, remember, role


class AgentDefinition(models.Model):
    _name = 'smb.agent.definition'
    _inherit = 'smb.control.record'
    _description = 'Versioned GUI/JSON agent draft'
    _rec_name = 'name'

    name = fields.Char(required=True, readonly=True, string='Agent 이름')
    revision = fields.Integer(required=True, readonly=True, string='초안 수정 번호')
    current_revision_id = fields.Many2one('smb.agent.draft.revision', readonly=True, check_company=True, ondelete='restrict', string='현재 정의')
    latest_compilation_id = fields.Many2one('smb.agent.compilation', readonly=True, check_company=True, ondelete='restrict', string='최근 컴파일')
    published_version_id = fields.Many2one('smb.agent.version', readonly=True, check_company=True, ondelete='restrict', string='게시 자산')
    revision_ids = fields.One2many('smb.agent.draft.revision', 'definition_id', readonly=True)

    @atomic
    def _new(self, store, name, definition, key):
        role(self.env, 'manager')
        store = store.with_user(self.env.user)
        store.check_access('read')
        if not store.active or self.env.user not in store.sudo().member_ids or store.company_id not in self.env.companies:
            raise ControlError('store_unavailable', 403)
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
            raise ControlError('invalid_agent_name', 422)
        cached, kh, rh = lookup(self.env, 'builder.new', key, [store.public_id, name, definition])
        if cached:
            return self.search([('public_id', '=', cached.response_payload['definition_ref'])], limit=1)._scope()
        draft = self._make(store, {'name': name.strip(), 'revision': 0})
        draft._save(definition, 0, key)
        remember(self.env, store, 'builder.new', kh, rh, {'definition_ref': draft.public_id})
        return draft

    @atomic
    def _save(self, definition, expected_revision, key, origin='manual', authoring_patch=None):
        role(self.env, 'manager')
        draft = self._scope(active=True)
        draft._lock()
        if not isinstance(definition, dict) or len(canonical(definition).encode()) > 32000:
            raise ControlError('definition_size_or_type', 422)
        cached, kh, rh = lookup(self.env, 'builder.save:' + draft.public_id, key, [expected_revision, definition])
        if cached:
            return draft
        if type(expected_revision) is not int or draft.revision != expected_revision:
            raise ControlError('draft_revision_conflict')
        revision = self.env['smb.agent.draft.revision']._make(draft.store_id, {
            'definition_id': draft.id, 'revision': draft.revision + 1, 'definition': definition,
            'definition_hash': digest(definition), 'parent_id': draft.current_revision_id.id,
            'origin': origin, 'authoring_patch_id': authoring_patch.id if authoring_patch else False,
        })
        draft._set({'current_revision_id': revision.id, 'revision': revision.revision})
        remember(self.env, draft.store_id, 'builder.save:' + draft.public_id, kh, rh, {'revision_ref': revision.public_id})
        return draft

    @atomic
    def _compile(self):
        role(self.env, 'manager')
        draft = self._scope(active=True)
        draft._lock()
        head = draft.current_revision_id
        head.ensure_one()
        if digest(head.definition) != head.definition_hash:
            raise ControlError('draft_hash_mismatch')
        existing = self.env['smb.agent.compilation'].search([('revision_id', '=', head.id), ('valid', '=', True)], limit=1)
        if existing:
            existing._validate(fresh=True)
            return existing
        try:
            definition, definition_hash = compile_definition(head.definition)
            refs = definition['knowledge_slots'][0]['index_refs']
            indices = self.env['smb.knowledge.index'].search([('public_id', 'in', refs)])
            if len(indices) != len(refs) or indices.store_id != draft.store_id:
                raise ControlError('knowledge_binding_unavailable', 404)
            snapshot = self.env['smb.knowledge.snapshot']._capture(indices)
            bundle = {'definition': definition, 'definition_hash': definition_hash,
                      'knowledge_fingerprint': snapshot.fingerprint, 'model_profile': dict(I4_PROFILE),
                      'compiler_version': COMPILER_VERSION, 'execution_mode': 'synthetic'}
            asset_hash = digest(bundle)
            manifest = dict(bundle, artifact_hash=asset_hash, knowledge_snapshot_ref=snapshot.public_id)
            values = {'valid': True, 'manifest': manifest, 'artifact_hash': asset_hash,
                      'knowledge_snapshot_id': snapshot.id, 'errors': []}
        except (ControlError, TypeError, ValueError, KeyError) as exc:
            values = {'valid': False, 'manifest': {}, 'errors': [{'code': exc.code if isinstance(exc, ControlError) else 'invalid_definition',
                                                               'message': '정의·자료·노드 계약을 확인해 주세요.'}]}
        report = self.env['smb.agent.compilation']._make(draft.store_id, dict(values,
            revision_id=head.id, compiler_version=COMPILER_VERSION, compiled_at=now(self.env)))
        draft._set({'latest_compilation_id': report.id})
        return report

    def action_compile(self):
        report = self._compile()
        return {'type': 'ir.actions.act_window', 'name': '컴파일 결과', 'res_model': report._name, 'res_id': report.id, 'view_mode': 'form'}

    def action_edit(self):
        self._scope()
        return {'type': 'ir.actions.act_window', 'name': 'Agent 정의 편집', 'res_model': 'smb.agent.editor', 'view_mode': 'form', 'target': 'new',
                'context': {'default_definition_id': self.id, 'default_store_id': self.store_id.id,
                            'default_name': self.name, 'default_expected_revision': self.revision}}


class AgentDraftRevision(models.Model):
    _name = 'smb.agent.draft.revision'
    _inherit = 'smb.control.record'
    _description = 'Immutable agent definition revision'

    definition_id = fields.Many2one('smb.agent.definition', required=True, readonly=True, check_company=True, ondelete='restrict')
    parent_id = fields.Many2one('smb.agent.draft.revision', readonly=True, check_company=True, ondelete='restrict')
    revision = fields.Integer(required=True, readonly=True)
    definition = fields.Json(required=True, readonly=True)
    definition_hash = fields.Char(required=True, readonly=True)

    _revision_unique = models.Constraint('UNIQUE(definition_id, revision)', 'This draft revision already exists.')

    def _set(self, values):
        raise ControlError('draft_revision_is_immutable')


class AgentCompilation(models.Model):
    _name = 'smb.agent.compilation'
    _inherit = 'smb.control.record'
    _description = 'Immutable compiler and dependency report'

    revision_id = fields.Many2one('smb.agent.draft.revision', required=True, readonly=True, check_company=True, ondelete='restrict')
    valid = fields.Boolean(readonly=True, string='정적 검증 통과')
    errors = fields.Json(readonly=True, string='오류')
    manifest = fields.Json(readonly=True, string='컴파일 정의·의존 버전')
    artifact_hash = fields.Char(readonly=True)
    knowledge_snapshot_id = fields.Many2one('smb.knowledge.snapshot', readonly=True, check_company=True, ondelete='restrict')
    compiler_version = fields.Char(required=True, readonly=True)
    compiled_at = fields.Datetime(required=True, readonly=True)
    version_ids = fields.One2many('smb.agent.version', 'compilation_id', readonly=True)

    def _set(self, values):
        raise ControlError('compilation_is_immutable')

    def _validate(self, fresh=False):
        report = self._scope(active=True)
        if not report.valid or report.compiler_version != COMPILER_VERSION:
            raise ControlError('valid_compilation_required')
        if not isinstance(report.manifest, dict):
            raise ControlError('compiled_artifact_mismatch')
        report.knowledge_snapshot_id._validate(fresh=fresh)
        payload = {k: v for k, v in report.manifest.items() if k not in ('artifact_hash', 'knowledge_snapshot_ref')}
        if digest(payload) != report.artifact_hash or report.manifest.get('artifact_hash') != report.artifact_hash:
            raise ControlError('compiled_artifact_mismatch')
        return report

    @atomic
    def _candidate(self):
        role(self.env, 'manager')
        report = self._scope(active=True)
        draft = report.revision_id.definition_id
        draft._lock()
        report._validate(fresh=True)
        if draft.current_revision_id != report.revision_id:
            raise ControlError('draft_head_changed')
        existing = report.version_ids.filtered(lambda v: v.publication_kind == 'evaluation_candidate')
        return existing or self.env['smb.agent.version']._make(report.store_id, {
            'name': draft.name + ' · 시험 후보', 'definition': report.manifest, 'artifact_hash': report.artifact_hash,
            'execution_mode': 'synthetic', 'publication_kind': 'evaluation_candidate', 'compilation_id': report.id,
        })

    def action_evaluate(self):
        return self._candidate().action_new_goal()

    @atomic
    def _publish(self):
        role(self.env, 'manager')
        report = self._scope(active=True)
        draft = report.revision_id.definition_id
        draft._lock()
        report._validate(fresh=True)
        if draft.current_revision_id != report.revision_id:
            raise ControlError('draft_head_changed')
        published = report.version_ids.filtered(lambda v: v.publication_kind == 'published_asset')
        if published:
            return published
        runs = self.env['smb.agent.run'].search([('goal_id.agent_version_id.compilation_id', '=', report.id),
                                                ('execution_kind', '=', 'real'), ('status', '=', 'verified')], order='id desc')
        accepted = runs.filtered(lambda r: r.result.get('artifact_hash') == report.artifact_hash
                                 and r.result.get('knowledge_snapshot_ref') == report.knowledge_snapshot_id.public_id)
        if not accepted:
            raise ControlError('exact_candidate_real_evaluation_required')
        run = accepted[0]
        run._trace_ready()
        run.goal_id._validate_citations(run.result['decision'], run)
        version = self.env['smb.agent.version']._make(report.store_id, {
            'name': draft.name, 'definition': report.manifest, 'artifact_hash': report.artifact_hash,
            'execution_mode': 'synthetic', 'publication_kind': 'published_asset', 'compilation_id': report.id,
            'evaluation_run_id': run.id,
        })
        draft._set({'published_version_id': version.id})
        report._event('agent.published', {'version_ref': version.public_id, 'artifact_hash': report.artifact_hash, 'evaluation_run_ref': run.public_id})
        return version

    def action_publish(self):
        version = self._publish()
        return {'type': 'ir.actions.act_window', 'name': '게시 Agent', 'res_model': version._name, 'res_id': version.id, 'view_mode': 'form'}


class CompiledAgentVersion(models.Model):
    _inherit = 'smb.agent.version'

    compilation_id = fields.Many2one('smb.agent.compilation', readonly=True, check_company=True, ondelete='restrict')
    evaluation_run_id = fields.Many2one('smb.agent.run', readonly=True, check_company=True, ondelete='restrict')

    _compiled_stage_unique = models.Constraint('UNIQUE(compilation_id, publication_kind)', 'This compiled publication stage already exists.')

    def _validate_asset(self):
        version = self._scope(active=True)
        if version.compilation_id:
            report = version.compilation_id._validate()
            if version.definition != report.manifest or version.artifact_hash != report.artifact_hash:
                raise ControlError('version_artifact_mismatch')
            if version.publication_kind not in ('evaluation_candidate', 'published_asset'):
                raise ControlError('unsupported_publication_kind')
        return version

    @atomic
    def _new_trial_goal(self, instruction, cost_usd='0.006'):
        role(self.env, 'manager')
        version = self._validate_asset()
        if not version.compilation_id:
            raise ControlError('compiled_asset_required')
        setup = self.env['smb.agent.deployment']._setup(version.store_id, version.name, '50000', str(uuid4()), agent_version=version)
        deployment = self.env['smb.agent.deployment'].search([('public_id', '=', setup['deployment_ref'])])
        delegation = self.env['smb.delegation'].search([('public_id', '=', setup['delegation_ref'])])
        goal = self.env['smb.goal']._start(deployment, delegation, 'knowledge-' + uuid4().hex, '10000', now(self.env) + timedelta(hours=2), str(uuid4()))
        goal._configure_agent(instruction, cost_usd=cost_usd)
        return goal

    def action_new_goal(self):
        goal = self._new_trial_goal('승인 자료와 현재 목표·정책을 조회하고 원문을 인용해 허용된 합성 요청을 한 번 실행한 뒤 저장 결과를 확인해 주세요.')
        return {'type': 'ir.actions.act_window', 'name': '자료 기반 Agent 시험', 'res_model': goal._name, 'res_id': goal.id, 'view_mode': 'form'}


class KnowledgeAgentGoal(models.Model):
    _inherit = 'smb.goal'

    def _new_guard(self):
        super()._new_guard()
        self.agent_version_id._validate_asset()

    def _validate_citations(self, decision, run):
        goal = self._scope()
        report = goal.agent_version_id.compilation_id._validate()
        citations = decision.get('citations')
        if not isinstance(citations, list) or not 1 <= len(citations) <= 4:
            raise ControlError('source_citation_required')
        checked = []
        cited_nodes = set()
        for citation in citations:
            if not isinstance(citation, dict) or set(citation) != {'hit_ref', 'quote'}:
                raise ControlError('invalid_citation')
            identifier(citation['hit_ref'])
            hit = self.env['smb.knowledge.hit'].search([('public_id', '=', citation['hit_ref'])], limit=1)
            if (not hit or hit.query_id.goal_id != goal or hit.query_id.run_id != run
                    or hit.query_id.snapshot_id != report.knowledge_snapshot_id):
                raise ControlError('citation_scope', 403)
            passage = hit._payload()
            quote = citation['quote']
            if not isinstance(quote, str) or not 8 <= len(quote) <= 300 or quote not in passage['text']:
                raise ControlError('citation_quote_mismatch')
            checked.append(dict(passage, quote=quote, query_ref=hit.query_id.public_id))
            cited_nodes.add(hit.query_id.node_id)
        required_nodes = {n['id'] for n in report.manifest['definition']['nodes'] if n['kind'] == 'knowledge'}
        if cited_nodes != required_nodes:
            raise ControlError('required_knowledge_node_missing')
        return checked

    @atomic
    def _authorize(self, operation, epoch, lease_token, expected_revision, key):
        goal = self._chain(operation)
        if goal.agent_version_id.compilation_id and operation.status == 'prepared':
            runs = goal.agent_run_ids.filtered(lambda r: r.status == 'running' and r.actor_id.id == self.env.uid)
            if not runs:
                raise ControlError('agent_decision_required')
            events = runs[0]._trace_ready()
            decisions = events.filtered(lambda e: e.kind == 'agent.decision').sorted('id', reverse=True)
            goal._validate_citations(decisions[0].payload if decisions else {}, runs[0])
        return super()._authorize(operation, epoch, lease_token, expected_revision, key)

    def _as_payload(self):
        payload = super()._as_payload()
        version = self.agent_version_id
        if version.compilation_id:
            report = version.compilation_id
            payload['asset'] = {'version_ref': version.public_id, 'publication_kind': version.publication_kind,
                'artifact_hash': version.artifact_hash, 'compilation_ref': report.public_id,
                'knowledge_snapshot_ref': report.knowledge_snapshot_id.public_id, 'manifest': version.definition}
        return payload


class KnowledgeAgentRun(models.Model):
    _inherit = 'smb.agent.run'

    @atomic
    def _finish(self, status, result):
        if status == 'verified' and self.goal_id.agent_version_id.compilation_id:
            self._owned()
            goal = self.goal_id
            checked = goal._validate_citations(result.get('decision', {}), self)
            if (result.get('artifact_hash') != goal.agent_version_id.artifact_hash
                    or result.get('knowledge_snapshot_ref') != goal.agent_version_id.compilation_id.knowledge_snapshot_id.public_id
                    or result.get('citations') != checked):
                raise ControlError('knowledge_result_mismatch')
        return super()._finish(status, result)
