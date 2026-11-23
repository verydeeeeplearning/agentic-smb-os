"""The run record screens of tool packs and the menus a customer sees.

The screens only show what a run stored. They change nothing: a run is created by a manager or a schedule and driven by a
worker through the server methods. The trial menus stay in the module and are shown to the lab group only."""

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import new_test_user

from odoo.addons.agentic_smb import pack_run_view as view
from odoo.addons.agentic_smb import tool_pack_contract as contract
from .test_pack_runtime import PACK, POLICY, RECONCILIATION, PackFixture

MENU = 'agentic_smb.smb_pack_run_menu'
ROOT_MENU = 'agentic_smb.agentic_smb_menu_root'
LAB = 'agentic_smb.group_smb_lab'
TEXTS = ('pack_title', 'status_text', 'kind_text', 'subject_text', 'subject_line', 'facts_text', 'draft_text', 'evaluation_text', 'headline', 'cost_text')
LAB_MENUS = tuple('agentic_smb_lab.' + name for name in (
    'smb_foundation_check_menu', 'smb_connector_connection_menu', 'smb_external_order_menu', 'smb_source_event_menu',
    'smb_reconcile_job_menu', 'smb_control_start_menu', 'smb_goal_menu', 'smb_deployment_menu', 'smb_agent_scenario_menu',
    'smb_improvement_case_menu', 'smb_release_target_menu', 'smb_operations_menu', 'smb_operations_intake_menu'))
BUSINESS_MENUS = tuple('agentic_smb.' + name for name in (
    'agentic_smb_menu_root', 'smb_store_menu', 'smb_pack_effect_menu', 'smb_pack_run_menu', 'smb_agent_builder_menu',
    'smb_agent_definitions_menu', 'smb_knowledge_menu', 'smb_connections_menu',
    'smb_provider_connection_menu', 'smb_operations_incident_menu'))


class PackRunScreenTest(PackFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.clerk = new_test_user(cls.env, login='pack_clerk', groups='agentic_smb.group_smb_user', company_id=cls.company.id)
        cls.store.sudo().write({'member_ids': [Command.link(cls.clerk.id)]})

    def views(self, user=None):
        return self.env['smb.pack.run'].with_user(user or self.manager).get_views([(False, 'list'), (False, 'form'), (False, 'search')])

    def test_the_views_open_for_a_manager_and_a_store_user_and_cannot_create_edit_or_delete(self):
        for user in (self.manager, self.clerk):
            views = self.views(user)
            for kind in ('list', 'form'):
                with self.subTest(user=user.login, view=kind):
                    defined = self.env.ref(f'agentic_smb.smb_pack_run_view_{kind}')  # the view of this module, not Odoo's default one
                    self.assertEqual(defined.model, 'smb.pack.run')
                    for attribute in ('create="0"', 'edit="0"', 'delete="0"'):
                        self.assertIn(attribute, defined.arch_db)
                    self.assertIn('create="0"', views['views'][kind]['arch'])
            for name in TEXTS:
                self.assertIn(name, views['models']['smb.pack.run']['fields'])
            self.assertIn('name="verified"', views['views']['search']['arch'])
            # A reader sees the name of the workflow. The version record, whose name is an identifier, is not a list column.
            self.assertIn('name="workflow_name"', views['views']['list']['arch'])
            self.assertNotIn('name="version_id"', views['views']['list']['arch'])

    def test_no_view_has_a_button_that_changes_a_run(self):
        for user in (self.manager, self.clerk):
            views = self.views(user)['views']
            for kind in ('list', 'form'):
                self.assertNotIn('<button', views[kind]['arch'])

    def test_the_detail_shows_what_the_run_read_drafted_and_how_it_was_checked(self):
        _connection, _run, _facts, draft, finished = self.finished()
        run = finished.with_user(self.clerk)
        pack = contract.REGISTRY.get(PACK)
        self.assertEqual((run.pack_title, run.status_text, run.kind_text), (pack.title, '검증 완료', '모델 대역'))
        self.assertEqual(run.subject_text, view.describe_subject(run.subject))
        self.assertEqual(run.subject_line, '연결: ' + run.subject['connection_ref'])  # this pack names no record of its subject
        self.assertEqual((run.workflow_name, run.display_name), (run.version_id.sudo().name, run.version_id.sudo().name))
        self.assertTrue(run.workflow_name)
        headings = [line for line in run.facts_text.splitlines() if line.startswith('[')]
        self.assertEqual(headings, [f'[{pack.tool(POLICY).summary}]', f'[{pack.tool(RECONCILIATION).summary}]'])
        self.assertEqual(run.draft_text, view.describe_draft(draft.payload))
        self.assertIn('요약: 합성 POS 대조 결과를 요약했습니다.', run.draft_text.splitlines())
        self.assertEqual(run.evaluation_text.splitlines()[0], '평가 결과: 통과')
        self.assertEqual(run.headline, view.headline(draft.payload))
        self.assertTrue(run.headline.endswith('합성 POS 대조 결과를 요약했습니다.'))

    def test_the_cost_is_the_sum_of_the_settled_model_calls(self):
        _connection, run = self.started()
        self.assertEqual(run.cost_text, '$0.000000')
        first = self.model_call(run, 200, 80)
        second = self.model_call(run, 300, 120)
        run.invalidate_recordset()
        self.assertTrue(first.actual_micro_usd > 0)
        self.assertEqual(run.with_user(self.clerk).cost_text, view.format_cost(first.actual_micro_usd + second.actual_micro_usd))

    def test_a_run_that_has_not_started_reads_as_sentences_not_as_empty_fields(self):
        run = self.new_run(self.connection('partial_refund')).with_user(self.clerk)
        self.assertEqual((run.status_text, run.kind_text, run.facts_text, run.draft_text, run.evaluation_text, run.headline),
                         ('대기', '', view.NO_FACTS, view.NO_DRAFT, view.NOT_EVALUATED, ''))

    def test_a_pack_this_database_no_longer_knows_is_shown_by_its_id(self):
        _connection, run = self.started()
        self.env.cr.execute('UPDATE smb_pack_run SET pack_ref = %s WHERE id = %s', ['gone.pack', run.id])
        run.invalidate_recordset()
        self.assertEqual(run.pack_title, 'gone.pack')
        self.assertEqual(run.with_user(self.clerk).facts_text, view.NO_FACTS)  # the tool titles are missing too; the screen still opens

    def test_the_texts_are_computed_from_the_run_and_are_not_stored(self):
        fields = self.env['smb.pack.run']._fields
        for name in TEXTS:
            self.assertTrue(fields[name].compute, name)
            self.assertFalse(fields[name].store, name)

    def test_only_members_of_the_store_see_its_runs(self):
        _connection, run = self.started()
        seen = lambda user: run in self.env['smb.pack.run'].with_user(user).search([])  # noqa: E731
        self.assertTrue(seen(self.manager) and seen(self.worker) and seen(self.clerk))
        self.assertFalse(seen(self.outsider))
        self.assertFalse(seen(self.other_manager))
        with self.assertRaises(AccessError):
            run.with_user(self.other_manager).read(['facts_text'])

    def test_nobody_changes_or_deletes_a_run_through_the_screen(self):
        _connection, run = self.started()
        for user in (self.manager, self.clerk):
            with self.subTest(user=user.login):
                with self.assertRaises(AccessError):
                    run.with_user(user).write({'status': 'verified'})
                with self.assertRaises(AccessError):
                    run.with_user(user).unlink()
                with self.assertRaises(AccessError):
                    self.env['smb.pack.run'].with_user(user).create({'pack_ref': PACK})

    def test_store_users_can_open_run_history_from_management(self):
        menu = self.env.ref(MENU).sudo()
        self.assertEqual(menu.parent_id, self.env.ref('agentic_smb.menu_admin').sudo())
        self.assertEqual(menu.name, 'Agent 실행 기록')
        action = menu.action
        self.assertEqual((action._name, action.res_model, action.view_mode), ('ir.actions.act_window', 'smb.pack.run', 'list,form'))
        self.assertIn('실행 기록이 없습니다', str(action.help))
        for user in (self.manager, self.worker, self.clerk):
            self.assertIn(menu.id, self.env['ir.ui.menu'].with_user(user)._visible_menu_ids())


class CustomerMenuTest(PackFixture):
    def test_people_and_service_roles_have_korean_names_in_separate_privileges(self):
        groups = ('agentic_smb.group_smb_user', 'agentic_smb.group_smb_manager', LAB)
        self.assertEqual([self.env.ref(group).name for group in groups], ['기본 사용', '사업장 관리', '시험·개발 메뉴'])
        service = self.env.ref('agentic_smb.privilege_smb_service')
        self.assertEqual(service.name, '서비스 계정')
        for name in ('group_smb_worker', 'group_smb_executor', 'group_smb_release_executor', 'group_smb_operations_worker'):
            group = self.env.ref('agentic_smb.' + name)
            self.assertEqual(group.privilege_id, service)
            self.assertTrue(group.name.startswith('자동 실행 계정: '))

    def visible(self, user):
        return self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()

    def ids(self, names):
        return {self.env.ref(name).id for name in names}

    def test_a_manager_without_the_lab_group_sees_the_business_menus_and_no_trial_menu(self):
        visible = self.visible(self.manager)
        self.assertLessEqual(self.ids(BUSINESS_MENUS), visible)
        self.assertFalse(self.ids(LAB_MENUS) & visible)
        connections = self.env.ref('agentic_smb.smb_connections_menu')
        self.assertEqual(connections.parent_id, self.env.ref('agentic_smb.menu_admin'))
        self.assertEqual(self.env.ref('agentic_smb.smb_provider_connection_menu').parent_id, connections)
        self.assertEqual(self.env.ref('agentic_smb.smb_operations_incident_menu').parent_id, self.env.ref('agentic_smb.menu_decisions'))
        trial = self.env.ref('agentic_smb_lab.smb_operations_menu')
        self.assertEqual(trial.child_id, self.env.ref('agentic_smb_lab.smb_operations_intake_menu'))

    def test_the_lab_group_shows_the_trial_menus_again(self):
        self.manager.sudo().write({'group_ids': [Command.link(self.env.ref(LAB).id)]})
        visible = self.visible(self.manager)
        self.assertLessEqual(self.ids(LAB_MENUS), visible)
        self.assertLessEqual(self.ids(BUSINESS_MENUS), visible)

    def test_the_lab_group_is_given_to_nobody_and_carries_no_access_right(self):
        lab = self.env.ref(LAB)
        self.assertFalse(lab.user_ids)
        roles = self.env['res.groups'].search([('privilege_id', '=', self.env.ref('agentic_smb.privilege_smb').id)])
        self.assertTrue(roles)
        self.assertFalse(lab.all_implied_ids & roles)  # it brings no role of this module with it
        self.assertFalse(self.env['res.groups'].search([('implied_ids', 'in', lab.ids)]))
        self.assertFalse(self.env['ir.access'].sudo().search([('group_id', '=', lab.id)]))  # this model holds rights and record rules

    def test_a_trial_screen_still_opens_for_whoever_knows_its_address(self):
        """Hiding a menu removes clutter; it is not a permission. The records keep their own access rules."""
        action = self.env.ref('agentic_smb_lab.smb_goal_menu').sudo().action
        self.assertEqual(self.env[action.res_model].with_user(self.manager).search_count([('id', '=', 0)]), 0)
