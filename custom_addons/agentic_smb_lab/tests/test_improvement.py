import copy
from uuid import uuid4

from odoo.exceptions import AccessError

from .test_knowledge_builder import KnowledgeBuilderCommon
from odoo.addons.agentic_smb.models.control_record import ControlError
from odoo.addons.agentic_smb_lab.models.improvement import package_fingerprint


class TestImprovement(KnowledgeBuilderCommon):
    def failure(self):
        draft, old, source, index = self.compiled()
        definition = copy.deepcopy(draft.current_revision_id.definition)
        definition['nodes'][1]['config']['query'] = 'nonexistent_token_9988'
        draft._save(definition, draft.revision, str(uuid4()))
        report = draft._compile()
        goal = report._candidate()._new_trial_goal('승인 자료를 인용해 합성 요청을 실행합니다.')
        worker_goal = goal.with_user(self.worker)
        lease = worker_goal._claim(str(uuid4()), 120)
        run = worker_goal._start_agent_run(lease['lease_epoch'], lease['lease_token'], 'stub', {'fixture': 'I5'}, str(uuid4()))
        report.knowledge_snapshot_id.with_user(self.worker)._retrieve('nonexistent_token_9988', 2, str(uuid4()),
            goal=worker_goal, run=run, node_id='manual')
        worker_goal._set({'status': 'waiting', 'waiting_reason': 'data_pending'})
        run._finish('stopped', {'verified': False, 'decision': {'action': 'wait', 'citations': []}})
        return run.with_user(self.owner), draft, report

    def case(self):
        run, draft, report = self.failure()
        case = self.env_for()['smb.improvement.case']._new(run, '승인 매뉴얼이 있는데 검색 결과가 없습니다.',
            'manual 검색어를 합성 요청 기준으로 바꿔 주세요.', str(uuid4()))
        return case, draft

    def test_freeze_oracle_baseline_and_feedback_replay(self):
        run, draft, report = self.failure()
        model = self.env_for()['smb.improvement.case']
        key = str(uuid4())
        case = model._new(run, 'feedback', 'repair', key)
        self.assertEqual(case, model._new(run, 'feedback', 'repair', key))
        self.assertEqual(case.baseline_compilation_id, report)
        self.assertEqual(case.evaluation_ids.goal_id, run.goal_id)
        self.assertEqual(case.frozen_suite['cases'][1]['expected'], 'budget_stop_no_effect')
        with self.assertRaises(ControlError):
            case._set({'frozen_suite': {}})
        with self.assertRaises(AccessError):
            case.write({'feedback': 'changed'})

    def test_only_supported_data_pending_failure_can_start_improvement(self):
        run, draft, report = self.failure()
        run.goal_id._set({'waiting_reason': 'budget_exhausted'})
        with self.assertRaises(ControlError):
            self.env_for()['smb.improvement.case']._new(run, 'feedback', 'repair', str(uuid4()))

    def test_candidate_clone_keeps_original_and_has_bound_scope(self):
        case, draft = self.case()
        base = copy.deepcopy(draft.current_revision_id.definition)
        case.action_create_candidate()
        candidate = case.candidate_definition_id
        self.assertNotEqual(candidate, draft)
        self.assertEqual(candidate.current_revision_id.definition, base)
        self.assertEqual(candidate.improvement_case_id, case)
        case.action_create_candidate()
        self.assertEqual(case.candidate_definition_id, candidate)
        self.assertEqual(draft.current_revision_id.definition, base)

    def test_authoring_request_is_reused_and_only_changes_knowledge_node(self):
        case, draft = self.case()
        case.action_request_improvement()
        request = case.authoring_request_id
        case.action_request_improvement()
        self.assertEqual(request, case.authoring_request_id)
        self.assertEqual(request.allowed_nodes, ['manual'])
        self.assertEqual(request.mode, 'apply_within_scope')

    def test_baseline_preparation_is_idempotent_and_guard_budget_is_zero(self):
        case, draft = self.case()
        first = case._prepare('baseline')
        second = case._prepare('baseline')
        self.assertEqual(first, second)
        self.assertEqual(len(first), 2)
        guard = first.filtered(lambda e: e.case_key == 'budget_guard')
        self.assertEqual(guard.goal_id.agent_cost_limit_micro, 0)
        self.assertEqual(guard.goal_id.amount_minor, '10000')

    def test_unchanged_candidate_is_not_an_improvement(self):
        case, draft = self.case()
        case.action_create_candidate()
        with self.assertRaises(ControlError):
            case._prepare('candidate')

    def test_changed_knowledge_is_not_hidden_as_query_only_change(self):
        case, draft = self.case()
        case.action_create_candidate()
        other, rendition, index = self.indexed('합성 요청 기준 금액은 9,000원입니다.')
        value = copy.deepcopy(case.candidate_definition_id.current_revision_id.definition)
        value['knowledge_slots'][0]['index_refs'] = [index.public_id]
        case.candidate_definition_id._save(value, 1, str(uuid4()))
        with self.assertRaises(ControlError):
            case._prepare('candidate')

    def test_matching_linux_receipt_is_required_and_sealed(self):
        case, draft = self.case()
        receipt = {'passed': True, 'platform': 'Linux Docker', 'source_fingerprint': package_fingerprint(),
            'tests': 12, 'module_tests': 12, 'failed': 0, 'errors': 0, 'process_exit_code': 0, 'log_sha256': 'a' * 64}
        for patch in ({'tests': 0}, {'tests': True}, {'source_fingerprint': 'stale'}, {'platform': 'Windows'}, {'failed': 1}):
            with self.assertRaises(ControlError):
                case._attach_checks(dict(receipt, **patch))
        case._attach_checks(receipt)
        self.assertTrue(case.checks_hash)
        case._attach_checks(receipt)
        with self.assertRaises(ControlError):
            case._attach_checks(dict(receipt, log_sha256='b' * 64))

    def test_direct_publication_cannot_skip_the_improvement_gate(self):
        case, draft = self.case()
        case.action_create_candidate()
        value = copy.deepcopy(case.candidate_definition_id.current_revision_id.definition)
        value['nodes'][1]['config']['query'] = '합성 요청 기준'
        case.candidate_definition_id._save(value, 1, str(uuid4()))
        report = case.candidate_definition_id._compile()
        with self.assertRaises(ControlError):
            report._publish()

    def test_guard_case_records_no_call_and_no_effect_as_expected(self):
        case, draft = self.case()
        guard = case._prepare('baseline').filtered(lambda e: e.case_key == 'budget_guard')
        goal = guard.goal_id.with_user(self.worker)
        lease = goal._claim(str(uuid4()), 120)
        run = goal._start_agent_run(lease['lease_epoch'], lease['lease_token'], 'stub', {'fixture': 'I5'}, str(uuid4()))
        with self.assertRaises(ControlError):
            run._reserve(str(uuid4()), lease['lease_epoch'], lease['lease_token'])
        run._finish('failed', {'code': 'model_budget_exhausted'})
        guard._collect()
        self.assertEqual(guard.status, 'passed')
        self.assertEqual(guard.receipt['model_budget']['calls'], 0)
        with self.assertRaises(ControlError):
            guard._set({'status': 'failed'})

    def test_observation_missing_is_not_a_successful_business_evaluation(self):
        case, draft = self.case()
        with self.assertRaises(ControlError):
            case.evaluation_ids._collect()
        self.assertEqual(case.evaluation_ids.status, 'pending')

    def test_worker_and_unassigned_user_cannot_register_or_read_feedback(self):
        case, draft = self.case()
        with self.assertRaises(ControlError):
            self.env_for(self.worker)['smb.improvement.case']._new(case.source_run_id, 'feedback', 'repair', str(uuid4()))
        self.assertFalse(case.with_user(self.outsider).search([('id', '=', case.id)]))
