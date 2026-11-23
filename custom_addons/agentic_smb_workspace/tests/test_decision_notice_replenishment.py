from datetime import timedelta
from unittest import SkipTest

from odoo.addons.agentic_smb.api.records import now
from odoo.addons.agentic_smb_replenishment.tests.common import ReplenishmentCommon
from odoo.addons.agentic_smb_replenishment.tests.test_replenishment import EnvironmentRuleHelpers
from odoo.orm.registry import Registry
from odoo.tests import tagged
from odoo.tests.common import get_db_name


@tagged('-at_install', 'post_install')
class TestDecisionNoticeReplenishment(EnvironmentRuleHelpers, ReplenishmentCommon):
    @classmethod
    def setUpClass(cls):
        if 'smb.replenishment.task' not in Registry(get_db_name()):
            raise SkipTest('재고 보충 모듈을 함께 설치했을 때 실행합니다.')
        super().setUpClass()

    def opened(self):
        parts = self.switch_environment(self.customer())
        self.set_stock(parts, 2)
        task = self.task()
        self.step(task, 'order', '10')
        return task

    def test_native_approval_creates_then_removes_the_owners_activity(self):
        before = self.env['mail.mail'].sudo().search_count([])
        task = self.opened()
        approval = task.approval_ids
        notices = self.env['smb.decision.notice'].sudo()
        notices._reconcile()
        notice = notices.search([('source_kind', '=', 'replenishment.purchase'), ('source_ref', '=', approval.public_id)])
        self.assertEqual((notice.user_id, len(notice.activity_ids)), (self.owner, 1))
        messages = notice.message_ids
        approval.with_env(self.owner_env())._approve()
        notices._reconcile()
        self.assertFalse(notice.activity_ids)
        self.assertEqual(notice.message_ids, messages)
        self.assertEqual((approval.status, self.env['mail.mail'].sudo().search_count([])), ('confirmed', before))

    def test_native_expiry_executes_first_and_never_causes_a_second_goal_alert(self):
        before = self.env['mail.mail'].sudo().search_count([])
        task = self.opened()
        approval = task.approval_ids
        notices = self.env['smb.decision.notice'].sudo()
        notices._reconcile()
        self.env.cr.execute('UPDATE smb_replenishment_approval SET expires_at = %s WHERE id = %s',
                            [now(self.env) - timedelta(seconds=1), approval.id])
        approval.invalidate_recordset()
        notices._reconcile()
        self.assertEqual((approval.status, task.purchase_id.state, task.reason), ('expired', 'cancel', 'approval_expired'))
        notice = notices.search([('source_kind', '=', 'replenishment.purchase'), ('source_ref', '=', approval.public_id)])
        self.assertEqual((notice.user_id, len(notice.activity_ids)), (self.owner, 1))
        self.assertTrue(notice.expiry_notified_at)
        self.assertFalse(notices.search([('source_kind', '=', 'replenishment.goal_failed'), ('source_ref', '=', task.public_id)]))

        other = self.task()
        other.sudo()._set({'status': 'failed', 'reason': 'deadline_passed'})
        notices._reconcile()
        failed = notices.search([('source_kind', '=', 'replenishment.goal_failed'), ('source_ref', '=', other.public_id)])
        self.assertEqual((failed.user_id, len(failed.activity_ids)), (self.owner, 1))
        self.assertEqual(self.env['mail.mail'].sudo().search_count([]), before)
