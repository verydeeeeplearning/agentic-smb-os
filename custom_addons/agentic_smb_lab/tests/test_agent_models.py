from datetime import timedelta
from uuid import uuid4

from odoo import Command
from odoo.addons.base.tests.common import BaseCommon
from odoo.exceptions import AccessError
from odoo.tests import Form, new_test_user

from odoo.addons.agentic_smb.models.agent_profile import PROFILE, PROFILE_KEY, cost_micro
from odoo.addons.agentic_smb.models.control_record import ControlError, now


class TestAgentModels(BaseCommon):
    _test_user_groups = ('agentic_smb.group_smb_manager',)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = new_test_user(cls.env, login='i3_owner', groups='agentic_smb.group_smb_manager', company_id=cls.company.id)
        cls.worker = new_test_user(cls.env, login='i3_worker', groups='agentic_smb.group_smb_worker', company_id=cls.company.id)
        cls.store = cls.env['smb.store'].with_user(cls.owner).create({'name': 'I3 synthetic', 'member_ids': [Command.link(cls.worker.id)]})

    def goal(self, **budget):
        env = self.env['smb.goal'].with_user(self.owner).env
        setup = env['smb.agent.deployment']._setup(self.store, 'I3', '50000', str(uuid4()))
        deployment = env['smb.agent.deployment'].search([('public_id', '=', setup['deployment_ref'])])
        delegation = env['smb.delegation'].search([('public_id', '=', setup['delegation_ref'])])
        deployment._activate({'profile': PROFILE_KEY}, deployment.revision)
        goal = env['smb.goal']._start(deployment, delegation, uuid4().hex, '10000', now(env) + timedelta(hours=1), str(uuid4()))
        goal._configure_agent('시험 목표를 조회하고 합성 실행한 뒤 저장 결과를 확인합니다.', **budget)
        return goal.with_user(self.worker)

    def start_run(self, goal):
        lease = goal._claim(str(uuid4()), 120)
        run = goal._start_agent_run(lease['lease_epoch'], lease['lease_token'], 'stub', {'langchain': 'fixture'}, str(uuid4()))
        return run, lease

    def reserve(self, run, lease, key=None):
        return run._reserve(key or str(uuid4()), lease['lease_epoch'], lease['lease_token'])

    def test_snapshot_profile_and_configuration_are_sealed(self):
        goal = self.goal()
        self.assertEqual(goal.deployment_snapshot_id.normalized_settings['model_profile'], PROFILE)
        with self.assertRaises(ControlError):
            goal.with_user(self.owner)._configure_agent('changed')
        self.assertEqual(goal._as_payload()['agent']['profile'], PROFILE)

    def test_model_reservation_and_usage_are_idempotent(self):
        goal = self.goal()
        run, lease = self.start_run(goal)
        key = str(uuid4())
        call = self.reserve(run, lease, key)
        self.assertEqual(self.reserve(run, lease, key), call)
        self.assertEqual(goal._agent_budget()['used_or_held_tokens'], 11000)
        call._settle(100, 200, 'fixture-response')
        call._settle(100, 200, 'fixture-response')
        self.assertEqual(goal._agent_budget()['used_or_held_micro_usd'], 110)
        self.assertEqual(goal._agent_budget()['calls'], 1)
        with self.assertRaises(ControlError):
            call._settle(101, 200, 'fixture-response')

    def test_call_count_limit_is_durable_across_runs(self):
        goal = self.goal(max_calls=1)
        run, lease = self.start_run(goal)
        self.reserve(run, lease)._settle(10, 10, 'fixture-one')
        run._finish('failed', {'reason': 'fixture-end'})
        run = goal._start_agent_run(lease['lease_epoch'], lease['lease_token'], 'stub', {'langchain': 'fixture'}, str(uuid4()))
        with self.assertRaises(ControlError):
            self.reserve(run, lease)
        self.assertEqual(goal._agent_budget()['calls'], 1)

    def test_cost_and_token_budgets_block_before_reservation(self):
        for budget in ({'cost_usd': '0'}, {'token_limit': 0}):
            goal = self.goal(**budget)
            run, lease = self.start_run(goal)
            with self.assertRaises(ControlError):
                self.reserve(run, lease)
            self.assertFalse(goal.agent_call_ids)

    def test_unknown_usage_keeps_reservation_and_blocks_new_call(self):
        goal = self.goal()
        run, lease = self.start_run(goal)
        call = self.reserve(run, lease)
        call._unknown()
        self.assertEqual(goal._agent_budget()['used_or_held_micro_usd'], 1500)
        with self.assertRaises(ControlError):
            self.reserve(run, lease)
        call._settle(10, 10, 'fixture-late')
        self.assertEqual(goal._agent_budget()['unresolved_calls'], 0)

    def test_reported_overrun_is_saved_and_blocks_new_call(self):
        goal = self.goal()
        run, lease = self.start_run(goal)
        call = self.reserve(run, lease)
        call._settle(20000, 1000, 'fixture-overrun')
        self.assertTrue(call.overrun)
        self.assertEqual(call.actual_micro_usd, cost_micro(20000, 1000))
        with self.assertRaises(ControlError):
            self.reserve(run, lease)

    def test_trace_receipt_is_idempotent_and_rejects_capabilities(self):
        goal = self.goal()
        run, lease = self.start_run(goal)
        key = str(uuid4())
        first = run._log('model.input', {'messages': ['synthetic']}, key)
        self.assertEqual(run._log('model.input', {'messages': ['synthetic']}, key), first)
        with self.assertRaises(ControlError):
            run._log('model.input', {'lease_token': lease['lease_token']}, str(uuid4()))
        with self.assertRaises(ControlError):
            run._log('model.output', {'messages': []}, key)

    def test_success_requires_received_trace_usage_and_actual_goal(self):
        goal = self.goal()
        run, lease = self.start_run(goal)
        with self.assertRaises(ControlError):
            run._finish('verified', {'verified': True})
        self.assertEqual(run.status, 'running')
        run._finish('failed', {'reason': 'fixture'})
        with self.assertRaises(AccessError):
            run.sudo().write({'status': 'verified'})

    def test_lease_fences_new_call_but_allows_late_usage(self):
        goal = self.goal()
        run, lease = self.start_run(goal)
        call = self.reserve(run, lease)
        goal._set({'lease_expires_at': now(goal.env) - timedelta(seconds=1)})
        call._settle(100, 100, 'fixture-late')
        with self.assertRaises(ControlError):
            self.reserve(run, lease)

    def test_native_sdk_wizard_provides_the_normal_creation_path(self):
        model = self.env['smb.control.scenario'].with_user(self.owner)
        with Form(model, view='agentic_smb_lab.smb_control_scenario_view_form') as form:
            form.store_id = self.store.with_user(self.owner)
            form.use_agent_sdk = True
        action = form.record.action_start()
        goal = self.env['smb.goal'].with_user(self.owner).browse(action['res_id'])
        self.assertTrue(goal.agent_instruction)
        self.assertEqual(goal.agent_max_calls, 4)
        self.assertEqual(goal.deployment_snapshot_id.normalized_settings['model_profile']['version'], PROFILE_KEY)

    def test_sdk_goal_cannot_dispatch_without_received_model_tool_decision(self):
        goal = self.goal()
        run, lease = self.start_run(goal)
        operation = goal._prepare(lease['lease_epoch'], lease['lease_token'], goal.revision, str(uuid4()))
        with self.assertRaises(ControlError):
            goal._authorize(operation, lease['lease_epoch'], lease['lease_token'], goal.revision, str(uuid4()))
        self.assertEqual(operation.status, 'prepared')

    def test_budget_stop_preserves_usage_and_waiting_reason(self):
        goal = self.goal(max_calls=1)
        run, lease = self.start_run(goal)
        self.reserve(run, lease)._settle(100, 100, 'fixture-stopped')
        run._finish('failed', {'code': 'model_budget_exhausted'})
        self.assertEqual((goal.status, goal.waiting_reason), ('waiting', 'budget_exhausted'))
        self.assertEqual(goal._agent_budget()['calls'], 1)
