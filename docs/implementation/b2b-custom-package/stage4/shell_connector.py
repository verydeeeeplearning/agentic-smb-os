# Runs inside `odoo-bin shell` of the customer database (e2e_connector.py puts PAYLOAD and the shell prelude in front).
# It does what the store manager does on the screens, in the manager's name:
#   setup            the first manager signs up, creates the store with the two service accounts as members and puts three
#                    products with ten units in stock. No provider connection: registering one is the operator's step.
#   second_store     the manager creates another store
#   mock_connection  the manager registers a connection of the public mock store on the screen
#   map              the manager says which Odoo product each provider product code means
#   collect_every    the manager starts the collection of the running business day
from uuid import uuid4

ACTION = DATA['action']
OWNER = 'e2e_store_manager'
SERVICES = ('svc_control_worker', 'svc_operations_worker')


def as_owner(model):
    owner = env['res.users'].search([('login', '=', OWNER)])
    return env[model].with_user(owner).with_context(allowed_company_ids=owner.company_ids.ids)


def connection_of():
    return as_owner('smb.provider.connection').search([('public_id', '=', DATA['connection_ref'])])


if ACTION == 'setup':
    company = env.ref('base.main_company')
    warehouse = env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
    if company.currency_id.name != 'KRW' or not warehouse:
        raise RuntimeError('the package setup did not leave a KRW company with a warehouse')
    services = env['res.users'].search([('login', 'in', SERVICES)])
    if len(services) != len(SERVICES):
        raise RuntimeError('the service accounts of the package are missing: %s' % services.mapped('login'))
    owner = env['res.users'].with_context(no_reset_password=True).create({
        'name': 'Store manager', 'login': OWNER, 'password': DATA['owner_password'], 'company_id': company.id,
        'company_ids': [Command.set([company.id])],
        'group_ids': [Command.set([env.ref('base.group_user').id, env.ref('agentic_smb.group_smb_manager').id])]})
    store = as_owner('smb.store').create({'name': DATA['store_name'], 'member_ids': [Command.link(user.id) for user in services]})
    products = {}
    for code, title, price in DATA['catalog']:
        product = env['product.product'].create({'name': title, 'type': 'consu', 'is_storable': True, 'sale_ok': True, 'list_price': price,
                                                 'company_id': False})
        env['stock.quant']._update_available_quantity(product, warehouse.lot_stock_id, 10)
        products[code] = product.id
    result = {'store_ref': store.public_id, 'store_name': store.name, 'timezone': store.timezone, 'location': warehouse.lot_stock_id.id,
              'products': products, 'members': sorted(store.sudo().member_ids.mapped('login'))}
elif ACTION == 'second_store':
    services = env['res.users'].search([('login', 'in', SERVICES)])
    store = as_owner('smb.store').create({'name': DATA['store_name'], 'member_ids': [Command.link(user.id) for user in services]})
    result = {'store_ref': store.public_id}
elif ACTION == 'mock_connection':
    store = as_owner('smb.store').search([('public_id', '=', DATA['store_ref'])])
    connection = as_owner('smb.provider.connection')._new(store, DATA['name'], DATA['merchant'], 'mock_contract', 'local:mock-contract',
                                                          str(uuid4()))
    result = {'connection_ref': connection.public_id}
elif ACTION == 'map':
    owner = env['res.users'].search([('login', '=', OWNER)])
    result = [connection_of()._map_product(code, env['product.product'].browse(product).with_user(owner), str(uuid4())).raw_term
              for code, product in sorted(DATA['products'].items())]
elif ACTION == 'collect_every':
    connection = connection_of()
    connection._set_pos_collection(DATA['minutes'], str(uuid4()))
    result = {'minutes': connection.sudo().pos_collect_minutes, 'text': connection.sudo().pos_collect_text}
else:
    raise RuntimeError('unknown action')
env.cr.commit()
emit({'action': ACTION, 'result': result})
