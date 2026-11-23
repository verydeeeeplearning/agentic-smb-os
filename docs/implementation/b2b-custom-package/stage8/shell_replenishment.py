# Runs inside `odoo-bin shell` of the customer database (e2e_replenishment.py puts PAYLOAD and the shell prelude in front).
# It does what the people of the customer do, in the name of the store owner or of an employee:
#   setup     the owner and one employee are made, the store is made with the service accounts as members and the products of the
#             store are put in stock (10 pieces each); the warehouse takes receipts in one step. The connection to the provider is not
#             made here: the operator registers it with the control plane, the way a delivery does, so that its keys are kept there
#   map       the owner says which Odoo product each provider product code means
#   stock     the stock of the products as Odoo reports it (on hand, free, incoming), after an optional change of one product
#   lines     the state of every monitor line, with the state of its goal
#   confirm   the employee and the owner try to confirm or approve a draft purchase of the Agent by hand
#   decide    the owner approves or declines the request of one goal, on the screen (wizard) or through the server method
#   receive   the employee receives the goods of one purchase
#   expire    the job that ends requests that waited past their time
#   negative  the stock of one product is made negative and read the way the Agent reads it
#   screen    what the owner sees: the menu, the requests and the buttons; and what an employee is refused
from uuid import uuid4

from odoo.exceptions import AccessError
from odoo.addons.agentic_smb.models.control_record import ControlError
from odoo.addons.agentic_smb_replenishment.models.replenishment import read_stock

ACTION = DATA['action']
OWNER, STAFF = 'e2e_store_owner', 'e2e_staff'
SERVICES = ('svc_control_worker', 'svc_operations_worker', 'svc_replenishment_worker')
APPROVAL, DECISION = 'smb.replenishment.approval', 'smb.replenishment.approval.decision'
NOTICE = 'smb.decision.notice'


def user(login):
    return env['res.users'].search([('login', '=', login)])


def as_user(login, model):
    person = user(login)
    return env[model].with_user(person).with_context(allowed_company_ids=person.company_ids.ids)


def warehouse():
    return env['stock.warehouse'].search([('company_id', '=', env.ref('base.main_company').id)], limit=1)


def product(code):
    return env['product.product'].search([('default_code', '=', code)], limit=1).with_context(warehouse_id=warehouse().id)


def reading(code):
    item = product(code)
    item.invalidate_recordset(['qty_available', 'free_qty', 'incoming_qty'])
    return {'qty_available': item.qty_available, 'free_qty': item.free_qty, 'incoming_qty': item.incoming_qty}


def refused(action):
    """Run one attempt of a person; a refusal of the server comes back as its code and leaves nothing behind."""
    try:
        action()
        return {'ok': True}
    except ControlError as error:
        env.cr.rollback()
        return {'ok': False, 'code': error.code}


if ACTION == 'setup':
    company = env.ref('base.main_company')
    if company.currency_id.name != 'KRW' or not warehouse():
        raise RuntimeError('the package setup did not leave a KRW company with a warehouse')
    services = env['res.users'].search([('login', 'in', SERVICES)])
    if len(services) != len(SERVICES):
        raise RuntimeError('the service accounts of the package are missing: %s' % services.mapped('login'))
    company.stock_move_email_validation = False
    place = warehouse()
    place.reception_steps = 'one_step'
    place.in_type_id.create_backorder = 'always'
    category = env['product.category'].create({'name': 'E2E periodic inventory', 'property_valuation': 'periodic', 'property_cost_method': 'standard'})
    products = {}
    for code, title, price in DATA['catalog']:
        item = env['product.product'].create({
            'name': title, 'default_code': code, 'type': 'consu', 'is_storable': True, 'tracking': False, 'sale_ok': True, 'purchase_ok': True,
            'list_price': price, 'company_id': False, 'categ_id': category.id, 'uom_id': env.ref('uom.product_uom_unit').id,
            'standard_price': 500, 'taxes_id': [Command.clear()], 'supplier_taxes_id': [Command.clear()]})
        env['stock.quant']._update_available_quantity(item, place.lot_stock_id, 10)
        products[code] = item.id
    owner = env['res.users'].with_context(no_reset_password=True).create({
        'name': 'E2E store owner', 'login': OWNER, 'password': DATA['owner_password'], 'company_id': company.id,
        'lang': 'ko_KR', 'tz': 'Asia/Seoul',
        'company_ids': [Command.set(company.ids)], 'group_ids': [Command.set(env.ref('base.group_user').ids)]})
    assignments = env['smb.role.assignment']
    template = env.ref('agentic_smb.role_template_owner')
    assignments._grant(owner, template, env['smb.store'], 'replenishment-fixture-owner')
    for seeded in assignments._active_roles(company, env.ref('base.user_admin')).filtered(lambda role: role.template_id == template):
        seeded._revoke()
    env['res.users'].with_context(no_reset_password=True).create({
        'name': 'E2E employee', 'login': STAFF, 'password': DATA['staff_password'], 'company_id': company.id,
        'company_ids': [Command.set(company.ids)],
        'group_ids': [Command.set([env.ref('base.group_user').id, env.ref('purchase.group_purchase_user').id, env.ref('stock.group_stock_user').id])]})
    store = as_user(OWNER, 'smb.store').create({'name': 'E2E 성수 매장', 'member_ids': [Command.link(person.id) for person in services]})
    result = {'store_ref': store.public_id, 'timezone': store.timezone, 'warehouse_code': place.code,
              'location': place.lot_stock_id.id, 'products': products, 'members': sorted(store.sudo().member_ids.mapped('login')),
              'stock': {code: reading(code) for code in products}}
elif ACTION == 'map':
    connection = as_user(OWNER, 'smb.provider.connection').search([('public_id', '=', DATA['connection_ref'])])
    owner = user(OWNER)
    result = [connection._map_product(code, env['product.product'].browse(item).with_user(owner), str(uuid4())).raw_term
              for code, item in sorted(DATA['products'].items())]
elif ACTION == 'stock':
    if DATA.get('delta'):
        env['stock.quant']._update_available_quantity(product(DATA['code']), warehouse().lot_stock_id, DATA['delta'])
    result = {code: reading(code) for code in DATA['codes']}
elif ACTION == 'lines':
    result = {line.environment_id.sudo().product_id.default_code: {'state': line.state, 'task': line.current_task_id.status or None,
                                                                    'reason': line.current_task_id.reason or None, 'generation': line.generation}
              for line in env['smb.replenishment.monitor.line'].sudo().search([])}
elif ACTION == 'confirm':
    purchase = env['purchase.order'].sudo().search([('name', '=', DATA['purchase_name'])])
    result = {}
    for login in (STAFF, OWNER):
        person = user(login)
        result[login] = {method: refused(lambda method=method: getattr(purchase.with_user(person), method)()) for method in ('button_confirm', 'button_approve')}
    result['state'] = purchase.state
elif ACTION == 'decide':
    approval = as_user(OWNER, APPROVAL).search([('public_id', '=', DATA['approval_ref'])])
    if DATA.get('screen', True):
        def apply():
            wizard = as_user(OWNER, DECISION).create({'approval_id': approval.id, 'decision': DATA['decision'], 'reason': DATA.get('reason') or False})
            wizard.action_apply()
    else:
        def apply():
            approval._approve() if DATA['decision'] == 'approve' else approval._decline(DATA['reason'])
    outcome = refused(apply)
    approval.invalidate_recordset()
    result = dict(outcome, status=approval.status, purchase_state=approval.purchase_id.sudo().state, task_status=approval.task_id.status,
                  task_reason=approval.task_id.reason or None)
elif ACTION == 'receive':
    purchase = env['purchase.order'].sudo().search([('name', '=', DATA['purchase_name'])])
    picking = purchase.picking_ids.filtered(lambda item: item.state not in ('done', 'cancel')).sorted('id')[:1]
    picking.move_ids.write({'quantity': DATA['count'], 'picked': True})
    action = picking.with_user(user(STAFF)).button_validate()
    result = {'picking_state': picking.state, 'wizard': isinstance(action, dict), 'received': purchase.order_line.mapped('qty_received'),
              'stock': {DATA['code']: reading(DATA['code'])}}
elif ACTION == 'expire':
    result = {'ended': env[APPROVAL]._expire_due()}
elif ACTION == 'negative':
    item = product(DATA['code'])
    env['stock.quant']._update_available_quantity(item, warehouse().lot_stock_id, DATA['delta'])
    result = {'raw': reading(DATA['code']), 'agent_reading': read_stock(item, 'customer_erp')}
elif ACTION == 'screen':
    owner, staff = user(OWNER), user(STAFF)
    menu = env.ref('agentic_smb_replenishment.replenishment_approval_menu')
    rows = [{'product': row.product_name, 'status': row.status, 'quantity': row.quantity, 'amount': row.amount_minor}
            for row in as_user(OWNER, APPROVAL).search([], order='id')]
    pending = as_user(OWNER, APPROVAL).search([('status', '=', 'pending')], limit=1)
    opened = {name: pending._open_decision(name)['res_model'] if pending else None for name in ('approve', 'decline', 'withdraw')}
    try:
        employee_rows = env[APPROVAL].with_user(staff).search_count([])
    except Exception as error:  # noqa: BLE001 - the kind of refusal is the answer
        env.cr.rollback()
        employee_rows = type(error).__name__
    crons = env['ir.cron'].sudo().search([('cron_name', 'like', 'expire purchase approvals')])
    owner_menus = env['ir.ui.menu'].with_user(owner)
    visible = owner_menus._visible_menu_ids()
    result = {'owner_sees_menu': menu.id in visible,
              'employee_sees_menu': menu.id in env['ir.ui.menu'].with_user(staff)._visible_menu_ids(), 'owner_rows': rows,
              'owner_buttons': opened, 'employee_rows': employee_rows,
              'cron': [(cron.active, cron.interval_number, cron.interval_type) for cron in crons],
              'virtual_menus': sorted(name for name in owner_menus.browse(visible).mapped('name') if '가상' in name),
              'workspace_installed': NOTICE in env}
    if NOTICE in env:
        env[NOTICE]._reconcile()
        notices = as_user(OWNER, NOTICE).search([('source_kind', '=', 'replenishment.purchase')])
        activity_groups = as_user(OWNER, 'res.users')._get_activity_groups()
        try:
            with env.cr.savepoint():
                staff_records = as_user(STAFF, NOTICE).search_count([('user_id', '=', owner.id)])
        except AccessError:
            staff_records = 'AccessError'
        result.update(todo_count=next((group['total_count'] for group in activity_groups if group['model'] == NOTICE), 0),
                      approval_notices={notice.source_ref: {'todos': len(notice.activity_ids),
                                                          'expired': bool(notice.expiry_notified_at)} for notice in notices},
                      employee_owner_notices=staff_records)
else:
    raise RuntimeError('unknown action')
env.cr.commit()
emit({'action': ACTION, 'result': result})
