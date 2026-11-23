from odoo import Command
from odoo.addons.base.tests.common import BaseCommon
from odoo.addons.agentic_smb.api.records import ControlError
from odoo.tests import new_test_user


class TestHome(BaseCommon):
    @classmethod
    def setup_independent_company(cls):
        return cls.env['res.company'].create({'name': '오늘 화면 가상 회사'})

    def test_home_uses_role_order_and_only_current_users_visible_data(self):
        company = self.company
        users = self.env(context={**self.env.context, 'no_reset_password': True})
        values = {'company_id': company.id, 'company_ids': [Command.set(company.ids)]}
        owner = new_test_user(users, login='today_test_owner', groups='base.group_user', **values)
        worker = new_test_user(users, login='today_test_worker', groups='base.group_user', **values)
        roles = self.env['smb.role.assignment'].sudo()
        roles._ensure_owner(owner=owner)
        store = self.env['smb.store'].with_user(owner).with_company(company).create({'name': '성수'})
        other = self.env['smb.store'].with_user(owner).with_company(company).create({
            'name': '다른 가상 사업장', 'member_ids': [Command.link(worker.id)]})
        floor = self.env['smb.role.template'].sudo().create({
            'name': '현장 직원', 'company_id': company.id, 'scope': 'sites',
            'function_ids': [Command.set(self.env.ref('agentic_smb.function_r8').ids)],
        })
        roles._grant(worker, floor, store, 'today-floor-assignment')
        activities = self.env['mail.activity'].sudo().with_context(mail_activity_quick_update=True)
        notices = self.env['smb.decision.notice'].sudo().with_context(mail_create_nosubscribe=True)
        todo = self.env.ref('mail.mail_activity_data_todo').id
        for site, summary in ((store, '입고 수량 확인'), (other, '다른 곳 할 일')):
            notice = notices.create({'user_id': worker.id, 'store_id': site.id, 'source_kind': 'operations.incident',
                                     'source_ref': f'fictional:{site.id}', 'source_res_id': -1, 'recipient_reason': 'manager'})
            activities.create({'res_model_id': self.env['ir.model']._get(notice._name).id, 'res_id': notice.id,
                               'summary': summary, 'user_id': worker.id, 'activity_type_id': todo})
        activities.create({'summary': '대표 할 일', 'user_id': owner.id, 'activity_type_id': todo})
        home = self.env['smb.home'].with_company(company)
        desk = home.with_user(owner)._for_user()
        self.assertEqual([row['key'] for row in desk['sections']], [
            'workspace.decisions', 'workspace.numbers', 'workspace.runs', 'workspace.tasks'])
        self.assertEqual((len(desk['sections'][1]['items']), desk['sections'][0]['count']), (3, 0))
        self.assertEqual([row['title'] for row in desk['sections'][3]['items']], ['대표 할 일'])

        floor_view = home.with_user(worker)._for_user()
        self.assertEqual([row['key'] for row in floor_view['sections']], ['workspace.tasks'])
        self.assertEqual([row['title'] for row in floor_view['sections'][0]['items']], ['입고 수량 확인'])
        with self.assertRaisesRegex(ControlError, 'widget_unavailable_for_role'):
            floor.with_user(owner)._set_home_layout(['workspace.runs'], [
                'pos.yesterday_sales', 'replenishment.planned_today', 'replenishment.short_items'])
        self.env['smb.display.term'].with_user(owner).with_company(company)._rename('site', '매장')
        self.assertIn('매장', home.with_user(owner)._for_user()['site_label'])
