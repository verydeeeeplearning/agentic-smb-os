from unittest.mock import patch
from uuid import uuid4

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user

from odoo.addons.agentic_smb_flow.models import flow_handlers


class FlowPurchaseTest(TransactionCase):
    def test_trial_is_preview_and_the_native_order_requires_the_scoped_decision(self):
        env = self.env(context={**self.env.context, 'no_reset_password': True})
        self.env.company.currency_id = env.ref('base.KRW')
        owner = new_test_user(env, login='fictional_flow_purchase_owner', groups='agentic_smb.group_smb_manager,purchase.group_purchase_manager')
        roles = env['smb.role.assignment'].sudo()
        roles._assignment(env.company, owner, roles._owner_template(env.company), env['smb.store'])
        store = env['smb.store'].with_user(owner).create({'name': '가상 발주 사업장'})
        actor = env['smb.agent.definition'].with_user(owner).env
        vendor = env['res.partner'].create({'name': '가상 거래처'})
        item = env['product.product'].create({'name': '가상 발주 물품'})
        def start(ref, kind, successor, **configuration):
            return {'id': ref, 'kind': kind, 'config': configuration, 'next': successor}
        cards = [start('read', 'read', 'make', source='products'), start('make', 'draft', 'review', source='read', document='purchase_order'),
                 start('review', 'decision', 'confirm', role='R1', scope='per_order', limit_minor=9000),
                 start('confirm', 'purchase_confirm', None, source='make', scope='per_order', amount_minor=9000)]
        graph = {'schema_version': 7, 'catalog': 'flow-steps@1', 'owner_function': 'R1', 'trigger': {'kind': 'button'}, 'steps': cards}
        values = {'rows': [{'partner_id': vendor.id, 'product_id': item.id, 'qty': 3, 'price_minor': 1000},
                           {'partner_id': vendor.id, 'product_id': item.id, 'qty': 2, 'price_minor': 1000}]}
        with patch.dict(flow_handlers._READERS, {'products': ('agentic_smb_flow', lambda *_: values)}):
            draft = actor['smb.agent.definition']._new(store, '가상 발주 확인', graph, str(uuid4()))
            report = draft._compile()
            trial = actor['smb.flow.run']._new(report._candidate(), 'trial', {'kind': 'button'}, str(uuid4()))._advance()
            self.assertEqual(trial.status, 'verified')
            self.assertFalse(env['purchase.order'].search([('flow_run_id', '=', trial.id)]))
            trial._owner_review()
            version = report._publish()
            trigger = actor['smb.flow.trigger'].search([('version_id', '=', version.id)])._enable(True)
            active = trigger._run_target('synthetic-order-1')._advance()
            order = env['purchase.order'].search([('flow_run_id', '=', active.id)])
            self.assertEqual((active.wait_for, order.state, len(order.order_line)), ('decision', 'draft', 2))
            with self.assertRaises(UserError):
                order.with_user(owner).write({'state': 'purchase'})
            with self.assertRaises(UserError):
                order.with_user(owner).button_confirm()
            decision = actor['smb.flow.decision'].search([('run_id', '=', active.id)])
            decision._approve()
            self.assertEqual((active.status, decision.status, order.state), ('verified', 'executed', 'purchase'))
