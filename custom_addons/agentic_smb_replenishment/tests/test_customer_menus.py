"""Customer menus omit the synthetic supplier screens without changing model access."""

from odoo import Command

from .common import ReplenishmentCommon


LAB = 'agentic_smb.group_smb_lab'
TRIALS = ('supplier_option_intake_menu', 'supplier_option_menu', 'supply_notice_intake_menu', 'supply_notice_menu')


class TestCustomerMenus(ReplenishmentCommon):
    def test_replenishment_groups_keep_their_xml_ids_and_use_korean_names(self):
        self.assertEqual(self.env.ref('agentic_smb_replenishment.group_replenishment_manager').name, '재고 보충 관리')
        worker = self.env.ref('agentic_smb_replenishment.group_replenishment_worker')
        self.assertEqual(worker.name, '자동 실행 계정: 재고 보충')
        self.assertEqual(worker.privilege_id, self.env.ref('agentic_smb.privilege_smb_service'))

    def test_trial_menus_are_hidden_but_model_access_stays_the_same(self):
        model = self.owner_env()['ir.ui.menu']
        trial_ids = {self.env.ref('agentic_smb_replenishment.' + name).id for name in TRIALS}
        visible = model._visible_menu_ids()
        self.assertFalse(trial_ids & visible)
        self.assertFalse(model.sudo().browse(visible).filtered(lambda menu: '가상' in menu.name))
        for name in ('smb.replenishment.supplier.option', 'smb.replenishment.supply.notice'):
            self.assertEqual(self.owner_env()[name].search_count([('id', '=', 0)]), 0)
        lab = self.env.ref(LAB)
        self.owner.sudo().write({'group_ids': [Command.link(lab.id)]})
        self.assertLessEqual(trial_ids, model._visible_menu_ids())
        self.assertFalse(self.env['ir.access'].sudo().search([('group_id', '=', lab.id)]))
