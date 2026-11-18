# Runs inside `odoo-bin shell` of the customer database (e2e_monitor_service.py puts PAYLOAD and the shell prelude in front).
# It does what the people of the customer do, in the name of the store owner or of the employees:
#   setup     the owner and the store are made with the monitor account as a member; one product with 10 pieces in stock
#   stock     the stock of one product changes by `delta` pieces (a sale is negative), as a POS order that was shipped does
#   decide    the owner approves or declines the open purchase request of one goal
#   reopen    the owner reopens the monitor line of one product
#   receive   the employees receive a part of the purchase of one goal
from odoo.addons.agentic_smb.models.control_record import ControlError

ACTION = DATA['action']
OWNER = 'e2e_store_owner'
WORKER = 'svc_replenishment_worker'
CODE = DATA.get('product_code', 'COFFEE-1KG')


def user(login):
    return env['res.users'].search([('login', '=', login)])


def as_owner(model):
    owner = user(OWNER)
    return env[model].with_user(owner).with_context(allowed_company_ids=owner.company_ids.ids)


def product():
    return env['product.product'].search([('default_code', '=', CODE)], limit=1)


def location():
    company = env.ref('base.main_company')
    return env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1).lot_stock_id


def onhand():
    return env['stock.quant']._get_available_quantity(product(), location())


if ACTION == 'setup':
    company = env.ref('base.main_company')
    krw = env.ref('base.KRW')
    krw.active = True
    company.currency_id = krw
    company.stock_move_email_validation = False
    worker = user(WORKER)
    if not worker:
        raise RuntimeError('the monitor account of the package is missing')
    warehouse = env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
    warehouse.reception_steps = 'one_step'
    warehouse.in_type_id.create_backorder = 'always'
    category = env['product.category'].create({'name': 'E2E periodic inventory', 'property_valuation': 'periodic', 'property_cost_method': 'standard'})
    for code in DATA['products']:
        item = env['product.product'].create({
            'name': 'E2E goods ' + code, 'type': 'consu', 'is_storable': True, 'tracking': False, 'company_id': False, 'categ_id': category.id,
            'default_code': code, 'uom_id': env.ref('uom.product_uom_unit').id, 'standard_price': 1000,
            'taxes_id': [Command.clear()], 'supplier_taxes_id': [Command.clear()]})
        env['stock.quant']._update_available_quantity(item, warehouse.lot_stock_id, 10)
    env['res.users'].with_context(no_reset_password=True).create({
        'name': 'E2E store owner', 'login': OWNER, 'password': DATA['owner_password'], 'company_id': company.id,
        'company_ids': [Command.set(company.ids)],
        'group_ids': [Command.set([env.ref('base.group_user').id, env.ref('agentic_smb.group_smb_manager').id,
                                   env.ref('agentic_smb_replenishment.group_replenishment_manager').id])]})
    store = as_owner('smb.store').create({'name': 'E2E 감시 매장', 'member_ids': [Command.link(worker.id)]})
    result = {'store_ref': store.public_id, 'warehouse_code': warehouse.code, 'members': sorted(store.sudo().member_ids.mapped('login')),
              'onhand': onhand()}
elif ACTION == 'stock':
    if DATA['delta']:  # a change of 0 pieces is a plain reading; Odoo refuses it as a change
        env['stock.quant']._update_available_quantity(product(), location(), DATA['delta'])
    result = {'onhand': onhand()}
elif ACTION == 'decide':
    approval = as_owner('smb.replenishment.approval').search([('public_id', '=', DATA['approval_ref'])])
    try:
        if DATA['decision'] == 'approve':
            approval._approve()
        else:
            approval._decline('E2E: the owner does not want this purchase')
        result = {'ok': True, 'status': approval.status, 'purchase_state': approval.purchase_id.sudo().state}
    except ControlError as error:
        env.cr.rollback()
        result = {'ok': False, 'code': error.code}
elif ACTION == 'reopen':
    line = as_owner('smb.replenishment.monitor.line').search([('public_id', '=', DATA['line_ref'])])
    try:
        line.action_reopen()
        result = {'ok': True, 'current_task': line.current_task_id.public_id or None}
    except ControlError as error:
        env.cr.rollback()
        result = {'ok': False, 'code': error.code}
else:
    raise RuntimeError('unknown action')
env.cr.commit()
emit({'action': ACTION, 'result': result})
