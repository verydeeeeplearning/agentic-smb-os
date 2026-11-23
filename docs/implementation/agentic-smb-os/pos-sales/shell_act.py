# Runs inside `odoo-bin shell` of the scratch database. Does what happens between two looks at the screen:
# `map` lets the owner map every catalog code to the product of the same name, `project` runs the worker's batch projection,
# `cancel` delivers a newer, cancelled snapshot of order 001 as the provider would report it, `reconcile` lets the worker
# compare the business day of the orders with the sales orders they became.
from uuid import uuid4

from odoo.addons.agentic_smb_pos_sales.tests.common import CATALOG, order, orders_envelope

connection = env['smb.provider.connection'].search([('public_id', '=', DATA['connection_ref'])])
worker = env['res.users'].search([('login', '=', 'pos_sales_check_worker')])
owner = env['res.users'].search([('login', '=', DATA['owner_login'])])
if DATA['action'] == 'map':
    result = []
    for _item, code, title, _price in CATALOG:
        if code:
            product = env['product.product'].search([('name', '=', title)], order='id desc', limit=1)
            result.append(connection.with_user(owner)._map_product(code, product.with_user(owner), str(uuid4())).raw_term)
elif DATA['action'] == 'cancel':
    snapshot = order('001', [(0, 2), (1, 1)], state='CANCELLED', minutes=30, days=1)
    result = connection.with_user(worker)._ingest_orders(orders_envelope([snapshot]), str(uuid4())).status
elif DATA['action'] == 'project':
    result = connection.with_user(worker)._project_ready(str(uuid4()))
elif DATA['action'] == 'reconcile':
    result = connection.with_user(worker)._reconcile_pos_sales(DATA['business_date'], str(uuid4()))._as_payload()
else:
    raise RuntimeError('unknown action')
env.cr.commit()
emit({'action': DATA['action'], 'result': result})
