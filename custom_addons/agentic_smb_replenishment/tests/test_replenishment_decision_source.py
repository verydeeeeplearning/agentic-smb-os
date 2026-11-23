from datetime import timedelta

from odoo.addons.agentic_smb.api.records import now
from odoo.exceptions import AccessError

from .common import ReplenishmentCommon
from .test_replenishment import EnvironmentRuleHelpers


class TestReplenishmentDecisionSource(EnvironmentRuleHelpers, ReplenishmentCommon):
    def test_purchase_card_and_expiry_use_the_native_draft(self):
        from odoo.addons.agentic_smb.api.registries import get_decision_source

        parts = self.switch_environment(self.customer())
        self.set_stock(parts, 2)
        task = self.task(target='12', budget='20000')
        self.step(task, 'order', '10')
        approval = task.approval_ids
        source = get_decision_source(self.owner_env(), 'replenishment.purchase')
        card, = source._decision_cards([('id', '=', approval.id)])
        self.assertEqual((card.source_ref, card.store_id, card.amount_minor, card.status),
                         (approval.public_id, task.store_id.id, '10000', 'pending'))
        self.assertEqual(card.expires_at.replace(tzinfo=None), approval.expires_at)
        self.assertIn(approval.product_name, card.question)
        self.assertIn('10,000원', card.question)
        self.assertEqual(source._decision_recipients(approval), {task.owner_id.id: 'decider'})
        with self.assertRaises(AccessError):
            source._decision_expire()

        self.env.cr.execute('UPDATE smb_replenishment_approval SET expires_at = %s WHERE id = %s',
                            [now(self.env) - timedelta(seconds=1), approval.id])
        approval.invalidate_recordset()
        get_decision_source(self.env(su=True), 'replenishment.purchase')._decision_expire()
        self.assertEqual((approval.status, task.purchase_id.state, task.reason), ('expired', 'cancel', 'approval_expired'))
        failed = get_decision_source(self.owner_env(), 'replenishment.goal_failed')
        self.assertEqual(list(failed._decision_cards([('id', '=', task.id)])), [])

    def test_other_failed_goals_are_reported_to_the_owner(self):
        from odoo.addons.agentic_smb.api.registries import get_decision_source

        task = self.task()
        task.sudo()._set({'status': 'failed', 'reason': 'deadline_passed'})
        source = get_decision_source(self.owner_env(), 'replenishment.goal_failed')
        card, = source._decision_cards([('id', '=', task.id)])
        self.assertEqual((card.source_ref, card.expires_at, card.actions), (task.public_id, None, ('open', 'acknowledge')))
        self.assertEqual(source._decision_recipients(task), {task.owner_id.id: 'owner'})
