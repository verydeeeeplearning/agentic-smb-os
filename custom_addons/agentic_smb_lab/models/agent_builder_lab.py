from datetime import timedelta
from uuid import uuid4

from odoo import fields, models

from odoo.addons.agentic_smb.models.control_record import ControlError, atomic, identifier, now, role


class KnowledgeCompilation(models.Model):
    _inherit = 'smb.agent.compilation'

    def action_evaluate(self):
        return self._candidate().action_new_goal()

    @atomic
    def _publish(self):
        if self._is_pack():
            return super()._publish()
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


class KnowledgeAgentVersion(models.Model):
    _inherit = 'smb.agent.version'

    evaluation_run_id = fields.Many2one('smb.agent.run', readonly=True, check_company=True, ondelete='restrict')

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
