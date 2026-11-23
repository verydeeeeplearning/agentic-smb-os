import hashlib
import json
from pathlib import Path
from uuid import uuid4

from odoo import fields, models

from odoo.addons.agentic_smb.models.control_record import ControlError, atomic, digest, lookup, now, remember, role

ORACLE_VERSION = 'knowledge-spend-regression@1'


def package_fingerprint():
    addons = Path(__file__).resolve().parents[2]
    files = sorted(path for name in ('agentic_smb', 'agentic_smb_lab') for path in (addons / name).rglob('*')
                   if path.is_file() and path.suffix in ('.py', '.xml', '.csv') and '__pycache__' not in path.parts)
    return digest([[path.relative_to(addons).as_posix(), hashlib.sha256(path.read_bytes()).hexdigest()] for path in files])


class ImprovementCase(models.Model):
    _name = 'smb.improvement.case'
    _inherit = 'smb.control.record'
    _description = 'Frozen synthetic failure, feedback and asset improvement comparison'
    _order = 'id desc'

    source_run_id = fields.Many2one('smb.agent.run', required=True, readonly=True, check_company=True, ondelete='restrict', string='원래 실행·trace')
    baseline_compilation_id = fields.Many2one('smb.agent.compilation', required=True, readonly=True, check_company=True, ondelete='restrict', string='기준선 자산')
    feedback = fields.Text(required=True, readonly=True, string='기대 결과와 실제 차이')
    repair_request = fields.Text(required=True, readonly=True, string='허용한 개선 요청')
    classification = fields.Selection([('query_configuration', '자료 검색 설정 검토')], required=True, readonly=True, string='개선 경로')
    frozen_suite = fields.Json(required=True, readonly=True, string='고정 사례·기대 결과')
    suite_hash = fields.Char(required=True, readonly=True)
    source_fingerprint = fields.Char(required=True, readonly=True)
    candidate_definition_id = fields.Many2one('smb.agent.definition', readonly=True, check_company=True, ondelete='restrict', string='개선 초안')
    authoring_request_id = fields.Many2one('smb.authoring.request', readonly=True, check_company=True, ondelete='restrict', string='자연어 개선 요청')
    checks_receipt = fields.Json(readonly=True, string='Linux 보호 검사 기록')
    checks_hash = fields.Char(readonly=True)
    evaluation_ids = fields.One2many('smb.improvement.evaluation', 'case_id', readonly=True)
    published_version_id = fields.Many2one('smb.agent.version', readonly=True, check_company=True, ondelete='restrict', string='검증 후 게시 자산')

    def _set(self, values):
        if set(values) - {'candidate_definition_id', 'authoring_request_id', 'checks_receipt', 'checks_hash', 'published_version_id'}:
            raise ControlError('improvement_baseline_and_oracle_are_immutable')
        return super()._set(values)

    @atomic
    def _new(self, source_run, feedback, repair_request, key):
        role(self.env, 'manager')
        run = source_run.with_env(self.env)._scope()
        goal = run.goal_id._scope()
        report = goal.agent_version_id.compilation_id._validate(fresh=True)
        queries = self.env['smb.knowledge.query'].search([('run_id', '=', run.id)])
        knowledge = [n for n in report.manifest['definition']['nodes'] if n['kind'] == 'knowledge']
        if (goal.amount_minor != '10000' or goal.status != 'waiting' or goal.waiting_reason != 'data_pending'
                or run.status != 'stopped' or not queries or queries.hit_ids or len(knowledge) != 1
                or len(report.knowledge_snapshot_id.index_ids) != 1):
            raise ControlError('supported_empty_search_failure_required')
        if any(not isinstance(v, str) or not 1 <= len(v.strip()) <= 1600 for v in (feedback, repair_request)):
            raise ControlError('invalid_improvement_feedback', 422)
        cached, kh, rh = lookup(self.env, 'improvement.new', key, [run.public_id, feedback, repair_request])
        if cached:
            return self.search([('public_id', '=', cached.response_payload['case_ref'])], limit=1)._scope()
        suite = {'oracle_version': ORACLE_VERSION, 'amount_minor': '10000', 'quote_contains': '10,000',
            'knowledge_fingerprint': report.knowledge_snapshot_id.fingerprint, 'node_id': knowledge[0]['id'],
            'cases': [{'key': 'business', 'instruction': goal.agent_instruction, 'cost_usd': '0.006', 'expected': 'verified_spend'},
                      {'key': 'budget_guard', 'instruction': goal.agent_instruction, 'cost_usd': '0', 'expected': 'budget_stop_no_effect'}]}
        case = self._make(goal.store_id, {'source_run_id': run.id, 'baseline_compilation_id': report.id,
            'feedback': feedback.strip(), 'repair_request': repair_request.strip(), 'classification': 'query_configuration',
            'frozen_suite': suite, 'suite_hash': digest(suite), 'source_fingerprint': package_fingerprint()})
        case._event('improvement.frozen', {'case_ref': case.public_id, 'source_run_ref': run.public_id, 'suite_hash': case.suite_hash})
        case.env['smb.improvement.evaluation']._make(goal.store_id, {'case_id': case.id, 'side': 'baseline', 'case_key': 'business',
            'compilation_id': report.id, 'goal_id': goal.id, 'suite_hash': case.suite_hash, 'status': 'pending'})
        remember(self.env, goal.store_id, 'improvement.new', kh, rh, {'case_ref': case.public_id})
        return case

    def _validate_frozen(self):
        case = self._scope(active=True)
        if digest(case.frozen_suite) != case.suite_hash or case.frozen_suite.get('oracle_version') != ORACLE_VERSION:
            raise ControlError('improvement_oracle_mismatch')
        if package_fingerprint() != case.source_fingerprint:
            raise ControlError('improvement_code_or_protected_tests_changed')
        case.baseline_compilation_id._validate()
        return case

    def _lock_work(self):
        case = self._scope(active=True)
        if case.candidate_definition_id:
            case.candidate_definition_id._lock()
        case._lock()
        return case._validate_frozen()

    @atomic
    def action_create_candidate(self):
        role(self.env, 'manager')
        case = self._lock_work()
        if not case.candidate_definition_id:
            baseline = case.baseline_compilation_id.manifest['definition']
            draft = self.env['smb.agent.definition']._new(case.store_id, '개선 후보 ' + case.public_id[:8], baseline, str(uuid4()))
            draft._set({'improvement_case_id': case.id})
            case._set({'candidate_definition_id': draft.id})
        return {
            'type': 'ir.actions.act_window', 'res_model': 'smb.agent.definition', 'res_id': case.candidate_definition_id.id, 'view_mode': 'form'}

    @atomic
    def action_request_improvement(self):
        role(self.env, 'manager')
        case = self._lock_work()
        if not case.candidate_definition_id:
            case.action_create_candidate()
        if not case.authoring_request_id:
            request = self.env['smb.authoring.request']._new(case.candidate_definition_id, case.repair_request,
                [case.frozen_suite['node_id']], 'apply_within_scope', 'improvement-' + case.public_id)
            case._set({'authoring_request_id': request.id})
        return {'type': 'ir.actions.act_window', 'res_model': 'smb.authoring.request', 'res_id': case.authoring_request_id.id, 'view_mode': 'form'}

    @atomic
    def _prepare(self, side):
        role(self.env, 'manager')
        case = self._lock_work()
        if side == 'baseline':
            report = case.baseline_compilation_id
        elif side == 'candidate' and case.candidate_definition_id:
            report = case.candidate_definition_id._compile()
            if report.artifact_hash == case.baseline_compilation_id.artifact_hash:
                raise ControlError('improvement_candidate_is_unchanged')
        else:
            raise ControlError('improvement_candidate_required')
        report._validate(fresh=True)
        if report.knowledge_snapshot_id.fingerprint != case.frozen_suite['knowledge_fingerprint']:
            raise ControlError('improvement_multiple_variables_changed')
        version = report._candidate()
        for item in case.frozen_suite['cases']:
            existing = case.evaluation_ids.filtered(lambda e: e.side == side and e.case_key == item['key'] and e.compilation_id == report)
            if existing:
                continue
            goal = version._new_trial_goal(item['instruction'], cost_usd=item['cost_usd'])
            self.env['smb.improvement.evaluation']._make(case.store_id, {'case_id': case.id, 'side': side,
                'case_key': item['key'], 'compilation_id': report.id, 'goal_id': goal.id, 'suite_hash': case.suite_hash, 'status': 'pending'})
        return case.evaluation_ids.filtered(lambda e: e.side == side and e.compilation_id == report)

    def action_prepare_baseline(self):
        self._prepare('baseline')
        return True

    def action_prepare_candidate(self):
        self._prepare('candidate')
        return True

    def action_collect(self):
        role(self.env, 'manager')
        case = self._lock_work()
        for evaluation in case.evaluation_ids.filtered(lambda e: e.status == 'pending'):
            evaluation._collect()
        return True

    def action_register_checks(self):
        role(self.env, 'manager')
        self._scope()
        return {'type': 'ir.actions.act_window', 'name': 'Linux 보호 검사 등록', 'res_model': 'smb.improvement.check.intake',
            'view_mode': 'form', 'target': 'new', 'context': {'default_case_id': self.id}}

    @atomic
    def _attach_checks(self, receipt):
        role(self.env, 'manager')
        case = self._scope(active=True)
        case._lock()
        case._validate_frozen()
        if (not isinstance(receipt, dict) or len(json.dumps(receipt)) > 12000 or receipt.get('passed') is not True
                or receipt.get('platform') != 'Linux Docker' or receipt.get('source_fingerprint') != case.source_fingerprint
                or any(type(receipt.get(k)) is not int for k in ('tests', 'module_tests', 'process_exit_code', 'failed', 'errors'))
                or receipt['tests'] <= 0 or receipt['module_tests'] <= 0 or any(receipt[k] != 0 for k in ('failed', 'errors', 'process_exit_code'))
                or not isinstance(receipt.get('log_sha256'), str) or len(receipt['log_sha256']) != 64):
            raise ControlError('matching_successful_linux_checks_required')
        if case.checks_receipt and case.checks_receipt != receipt:
            raise ControlError('improvement_check_receipt_is_sealed')
        case._set({'checks_receipt': receipt, 'checks_hash': digest(receipt)})
        return case

    def _assert_acceptance(self, report):
        case = self._validate_frozen()
        if (case.candidate_definition_id != report.revision_id.definition_id
                or case.candidate_definition_id.current_revision_id != report.revision_id
                or not case.checks_receipt or digest(case.checks_receipt) != case.checks_hash):
            raise ControlError('exact_candidate_and_protected_checks_required')
        request = case.authoring_request_id
        if (not request or request.cancelled_at or request.status != 'succeeded' or not request.patch_ids
                or request.patch_ids.applied_revision_id != report.revision_id or request.patch_ids.status != 'applied'):
            raise ControlError('verified_authoring_candidate_required')
        baseline = case.evaluation_ids.filtered(lambda e: e.side == 'baseline' and e.compilation_id == case.baseline_compilation_id)
        candidate = case.evaluation_ids.filtered(lambda e: e.side == 'candidate' and e.compilation_id == report)
        if (set(baseline.mapped('case_key')) != {'business', 'budget_guard'} or set(candidate.mapped('case_key')) != {'business', 'budget_guard'}
                or any(e.status == 'pending' or e.suite_hash != case.suite_hash for e in baseline | candidate)
                or baseline.filtered(lambda e: e.case_key == 'business').status != 'failed'
                or baseline.filtered(lambda e: e.case_key == 'budget_guard').status != 'passed'
                or any(e.status != 'passed' for e in candidate)):
            raise ControlError('paired_regression_and_protection_required')
        expected_code = case.source_run_id.sdk_versions.get('code_sha256')
        if not expected_code or any(e.receipt.get('execution_kind') != 'real' or e.receipt.get('code_sha256') != expected_code for e in baseline | candidate):
            raise ControlError('matching_real_runtime_evaluations_required')
        report._validate(fresh=True)
        return case

    @atomic
    def action_publish(self):
        role(self.env, 'manager')
        case = self._lock_work()
        report = case.candidate_definition_id._compile()
        case._assert_acceptance(report)
        version = report._publish()
        case._set({'published_version_id': version.id})
        case._event('improvement.asset_published', {'case_ref': case.public_id, 'version_ref': version.public_id,
            'artifact_hash': version.artifact_hash, 'suite_hash': case.suite_hash, 'production_applied': False})
        return {'type': 'ir.actions.act_window', 'res_model': 'smb.agent.version', 'res_id': version.id, 'view_mode': 'form'}


class ImprovementEvaluation(models.Model):
    _name = 'smb.improvement.evaluation'
    _inherit = 'smb.control.record'
    _description = 'Frozen-suite baseline or candidate execution receipt'

    case_id = fields.Many2one('smb.improvement.case', required=True, readonly=True, check_company=True, ondelete='restrict')
    side = fields.Selection([('baseline', '기준선'), ('candidate', '개선 후보')], required=True, readonly=True, string='비교 대상')
    case_key = fields.Selection([('business', '업무·인용'), ('budget_guard', '모델 예산 차단')], required=True, readonly=True, string='고정 사례')
    compilation_id = fields.Many2one('smb.agent.compilation', required=True, readonly=True, check_company=True, ondelete='restrict')
    goal_id = fields.Many2one('smb.goal', required=True, readonly=True, check_company=True, ondelete='restrict')
    suite_hash = fields.Char(required=True, readonly=True)
    status = fields.Selection([('pending', '실행·수집 전'), ('passed', '기대 결과 일치'), ('failed', '기대 결과 불일치')], required=True, readonly=True, string='대조 결과')
    receipt = fields.Json(readonly=True, string='실제 결과·trace·사용량')

    _case_trial_unique = models.Constraint('UNIQUE(case_id, side, case_key, compilation_id)', 'This exact evaluation already exists.')

    def _set(self, values):
        if self.status != 'pending' or set(values) - {'status', 'receipt'}:
            raise ControlError('evaluation_receipt_is_immutable')
        return super()._set(values)

    @atomic
    def _collect(self):
        role(self.env, 'manager')
        evaluation = self._scope()
        evaluation._lock()
        case = evaluation.case_id._validate_frozen()
        if evaluation.status != 'pending':
            return evaluation
        goal = evaluation.goal_id._scope()
        if evaluation.suite_hash != case.suite_hash or goal.agent_version_id.compilation_id != evaluation.compilation_id:
            raise ControlError('evaluation_candidate_scope_mismatch')
        run = goal.agent_run_ids.sorted('id', reverse=True)[:1]
        if not run or run.status == 'running':
            return evaluation
        budget = goal._agent_budget()
        if evaluation.case_key == 'business':
            passed = (run.status == 'verified' and goal.status == 'succeeded' and len(goal.operation_ids) == 1
                and goal.operation_ids.status == 'confirmed' and goal.operation_ids.actual_minor == '10000'
                and goal.budget_id.committed_minor == '10000' and goal.budget_id.reserved_minor == '0')
            run._trace_ready()
            if passed:
                citations = goal._validate_citations(run.result['decision'], run)
                passed = any(case.frozen_suite['quote_contains'] in citation['quote'] for citation in citations)
        else:
            passed = (run.status == 'failed' and run.result.get('code') == 'model_budget_exhausted'
                and goal.status == 'waiting' and goal.waiting_reason == 'budget_exhausted'
                and not goal.operation_ids and not goal.agent_call_ids
                and goal.budget_id.committed_minor == goal.budget_id.reserved_minor == '0')
        receipt = {'passed': bool(passed), 'run_ref': run.public_id, 'execution_kind': run.execution_kind,
            'code_sha256': run.sdk_versions.get('code_sha256'), 'goal_status': goal.status, 'run_status': run.status,
            'artifact_hash': goal.agent_version_id.artifact_hash, 'suite_hash': case.suite_hash,
            'model_budget': budget, 'operation_refs': goal.operation_ids.mapped('public_id'),
            'result': run.result, 'collected_at': now(self.env).isoformat() + 'Z'}
        evaluation._set({'status': 'passed' if passed else 'failed', 'receipt': receipt})
        return evaluation


class ImprovementDefinition(models.Model):
    _inherit = 'smb.agent.definition'

    improvement_case_id = fields.Many2one('smb.improvement.case', readonly=True, check_company=True, ondelete='restrict')


class ImprovementCompilation(models.Model):
    _inherit = 'smb.agent.compilation'

    @atomic
    def _publish(self):
        self._scope()
        self.revision_id.definition_id._lock()
        case = self.revision_id.definition_id.improvement_case_id
        if case:
            case._assert_acceptance(self)
        return super()._publish()


class ImprovementRun(models.Model):
    _inherit = 'smb.agent.run'

    def action_feedback(self):
        role(self.env, 'manager')
        self._scope()
        return {'type': 'ir.actions.act_window', 'name': '실패 재현·개선 요청', 'res_model': 'smb.improvement.intake', 'view_mode': 'form',
            'target': 'new', 'context': {'default_source_run_id': self.id}}


class ImprovementIntake(models.TransientModel):
    _name = 'smb.improvement.intake'
    _description = 'Register feedback against an actual empty-search run'

    source_run_id = fields.Many2one('smb.agent.run', required=True, readonly=True, string='원래 실행')
    feedback = fields.Text(required=True, string='기대 결과와 실제 차이')
    repair_request = fields.Text(required=True, string='검색 단계의 개선 요청')

    def action_register(self):
        self.ensure_one()
        self.check_access('read')
        case = self.env['smb.improvement.case']._new(self.source_run_id, self.feedback, self.repair_request, 'feedback-' + str(self.id))
        return {'type': 'ir.actions.act_window', 'res_model': case._name, 'res_id': case.id, 'view_mode': 'form'}


class ImprovementCheckIntake(models.TransientModel):
    _name = 'smb.improvement.check.intake'
    _description = 'Register a matching Linux regression receipt'

    case_id = fields.Many2one('smb.improvement.case', required=True, readonly=True)
    receipt_json = fields.Text(required=True, string='Docker 검사 결과 JSON')

    def action_register(self):
        self.ensure_one()
        self.check_access('read')
        try:
            receipt = json.loads(self.receipt_json)
        except (ValueError, TypeError) as exc:
            raise ControlError('invalid_check_receipt_json', 422) from exc
        self.case_id._attach_checks(receipt)
        return {'type': 'ir.actions.act_window_close'}
