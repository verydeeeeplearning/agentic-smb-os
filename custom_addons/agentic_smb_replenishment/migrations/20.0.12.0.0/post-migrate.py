from odoo import SUPERUSER_ID, api


def migrate(cr, _version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    for binding in env['smb.replenishment.environment'].with_context(active_test=False).search(
        [('mode', '=', 'customer_erp'), ('supplierinfo_id', '=', False)]
    ):
        binding._ensure_supplier_terms()
