from odoo.tests import TransactionCase

from ..flow_contract import catalog


class FlowInstallTest(TransactionCase):
    def test_adapters_follow_the_apps_that_own_their_effects(self):
        installed = set(self.env['ir.module.module'].search([('state', '=', 'installed')]).mapped('name'))
        self.assertIn('agentic_smb_flow', installed)
        self.assertEqual(len(catalog()), 11)
        for app in ('purchase', 'sale'):
            self.assertEqual(app in installed, f'agentic_smb_flow_{app}' in installed)
