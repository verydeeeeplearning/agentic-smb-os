# Runs inside `odoo-bin shell` on the clone of the test database: a customer company with a warehouse, two products without a
# company, a replenishment manager, the monitor worker account, one account that is not a member of the store, and a store.
# It makes no supplier: the registration has to make it.
import json

from odoo import Command

company = env.ref('base.main_company')
krw = env.ref('base.KRW')
krw.active = True
company.currency_id = krw
company.stock_move_email_validation = False

users = env['res.users'].with_context(no_reset_password=True)


def make_user(login, groups):
    return users.create({'name': 'Rehearsal ' + login, 'login': login, 'company_id': company.id, 'company_ids': [Command.set(company.ids)],
                         'group_ids': [Command.set([env.ref(group).id for group in groups])]})


manager = make_user('rehearse_owner@cafe1', ['agentic_smb_replenishment.group_replenishment_manager'])
worker = make_user('svc_replenishment_worker', ['agentic_smb_replenishment.group_replenishment_worker'])
unjoined = make_user('svc_unjoined_worker', ['agentic_smb_replenishment.group_replenishment_worker'])

warehouse = env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
warehouse.reception_steps = 'one_step'
warehouse.in_type_id.create_backorder = 'always'
category = env['product.category'].create({'name': 'Rehearsal periodic inventory', 'property_valuation': 'periodic',
                                           'property_cost_method': 'standard'})
for code in ('COFFEE-1KG', 'COFFEE-2KG'):
    env['product.product'].create({
        'name': 'Rehearsal goods ' + code, 'type': 'consu', 'is_storable': True, 'tracking': False, 'company_id': False,
        'categ_id': category.id, 'default_code': code, 'uom_id': env.ref('uom.product_uom_unit').id, 'standard_price': 1000,
        'taxes_id': [Command.clear()], 'supplier_taxes_id': [Command.clear()]})
store = env['smb.store'].with_user(manager).with_context(allowed_company_ids=[company.id]).create({
    'name': 'Rehearsal store', 'company_id': company.id, 'member_ids': [Command.link(worker.id)]})
env.cr.commit()
print('REHEARSAL:' + json.dumps({'store_ref': store.sudo().public_id, 'warehouse_code': warehouse.code,
                                 'members': sorted(store.sudo().member_ids.mapped('login'))}))
