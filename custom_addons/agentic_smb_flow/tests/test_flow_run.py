from datetime import timedelta
from uuid import uuid4

from odoo import Command
from odoo.tests import TransactionCase, new_test_user

from odoo.addons.agentic_smb.api.records import ControlError, now
from odoo.addons.agentic_smb.api.registries import emit_flow_event


class FlowRuntimeTest(TransactionCase):
    def test_only_a_human_in_scope_answers_and_the_same_run_resumes(self):
        owner = new_test_user(self.env, login='fictional_question_owner', groups='agentic_smb.group_smb_manager')
        worker = new_test_user(self.env, login='fictional_question_worker', groups='agentic_smb.group_smb_worker')
        store = self.env['smb.store'].with_user(owner).create({'name': '가상 질문 사업장'})
        roles = self.env['smb.role.assignment'].sudo()
        roles._assignment(store.company_id, owner, roles._owner_template(store.company_id), self.env['smb.store'])
        store.sudo().member_ids = [(4, worker.id)]
        env = self.env['smb.flow.run'].with_user(owner).env
        definition = {'schema_version': 7, 'catalog': 'flow-steps@1', 'owner_function': 'R1', 'trigger': {'kind': 'button'},
            'steps': [{'id': 'ask', 'kind': 'question', 'next': None, 'config': {'role': 'R1', 'text': '어느 자료를 쓸까요?'}}]}
        report = env['smb.agent.definition']._new(store, '가상 질문', definition, str(uuid4()))._compile()
        candidate = report._candidate()
        stopped = env['smb.flow.run']._new(candidate, 'trial', {'kind': 'button'}, str(uuid4()))._advance()
        self.assertEqual((stopped.status, stopped.evidence['code'], bool(stopped.question_id)), ('stopped', 'answer_needed', False))
        trial = env['smb.flow.run']._new(candidate, 'trial', {'kind': 'button', 'answers': {'ask': '가상 자료'}}, str(uuid4()))._advance()
        self.assertEqual(trial.status, 'verified')
        source = env['smb.flow.trigger'].search([('version_id', '=', report._publish().id)])._enable(True)
        run = source._run_target(str(uuid4()))._advance()
        question = run.question_id
        self.assertEqual((run.status, question.state), ('waiting_answer', 'open'))
        with self.assertRaisesRegex(ControlError, 'question_answer_forbidden'):
            question.with_user(worker)._answer('가상 자료')
        question._answer('일별 마감 자료')
        run._advance()
        self.assertEqual((run.status, question.state), ('verified', 'consumed'))
        self.assertEqual(run.facts['ask']['answer'], '일별 마감 자료')

    def test_only_a_verified_candidate_can_be_published_and_run_once_per_event(self):
        env = self.env(context={**self.env.context, 'no_reset_password': True})
        owner = new_test_user(env, login='fictional_flow_manager', groups='agentic_smb.group_smb_manager')
        store = env['smb.store'].with_user(owner).create({'name': '가상 워크플로 사업장'})
        roles = env['smb.role.assignment'].sudo()
        roles._assignment(store.company_id, owner, roles._owner_template(store.company_id), env['smb.store'])
        e = env['smb.agent.definition'].with_user(owner).env
        item = env['product.product'].create({'name': '가상 레시피 상품', 'default_code': 'FIXTURE-RECIPE'})
        ingredient = env['product.product'].create({'name': '가상 재료'})
        draft_rule = e['smb.rule.draft.wizard'].create({'kind': 'recipe', 'store_id': store.id, 'product_id': item.id,
            'recipe_yield': '2', 'recipe_line_ids': [Command.create({'product_id': ingredient.id,
                'uom_id': ingredient.uom_id.id, 'quantity': '0.5'})]})
        recipe = e['smb.rule.value'].browse(draft_rule.action_propose()['res_id'])
        with self.assertRaisesRegex(ControlError, 'rule_recipe_unavailable'):
            e['smb.rule.service'].explode(store, item.id, '1')
        recipe._confirm()
        definition = {'schema_version': 7, 'catalog': 'flow-steps@1', 'owner_function': 'R1',
            'trigger': {'kind': 'upload', 'event': 'data_format.batch_imported'},
            'steps': [{'id': 'read', 'kind': 'read', 'next': 'recipe', 'config': {'source': 'products', 'filter': 'FIXTURE-RECIPE'}},
                      {'id': 'recipe', 'kind': 'compute', 'next': 'pause', 'config': {'operation': 'explode_recipe', 'source': 'read'}},
                      {'id': 'pause', 'kind': 'wait', 'next': None, 'config': {'kind': 'time', 'minutes': 1}}]}
        draft = e['smb.agent.definition']._new(store, '가상 상품 확인', definition, str(uuid4()))
        report = draft._compile()
        self.assertEqual((report.compiler_version, report.valid), ('smb-flow-1', True))
        with self.assertRaisesRegex(ControlError, 'exact_candidate_real_evaluation_required'):
            report._publish()
        candidate = report._candidate()
        runs = e['smb.flow.run']
        key = str(uuid4())
        run = runs._new(candidate, 'trial', {'kind': 'button'}, key)
        self.assertEqual(runs._new(candidate, 'trial', {'kind': 'button'}, key), run)
        run._advance()
        self.assertEqual(run.status, 'verified')
        self.assertEqual(run.facts['recipe'], {'rows': [{'product_id': ingredient.id, 'uom_id': ingredient.uom_id.id, 'quantity': '0.25'}],
                                              'rule_ref': recipe.public_id, 'revision': 1})
        self.assertEqual(run.facts['pause'], {'status': 'simulated'})
        version = report._publish()
        source = e['smb.flow.trigger'].search([('version_id', '=', version.id)])
        self.assertFalse(source.enabled)
        source._enable(True)
        for _ in range(2):
            emit_flow_event(e, store, 'data_format.batch_imported', 'sample-import-1')
        started = runs.search([('trigger_id', '=', source.id)])
        self.assertEqual((len(started), started.mode, started.requested_by_id), (1, 'live', owner))
        started._advance()
        self.assertEqual((started.status, started.wait_for, started.facts['read']['count']), ('waiting', 'time', 1))
        self.assertEqual(started.facts['recipe'], run.facts['recipe'])
        started._set({'wait_until': now(env) - timedelta(seconds=1)})
        self.assertEqual(started._advance().status, 'verified')
