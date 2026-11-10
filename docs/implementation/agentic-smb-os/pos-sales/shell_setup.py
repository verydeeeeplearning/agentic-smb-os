# Runs inside `odoo-bin shell` of the scratch database (check.py puts PAYLOAD and the shell prelude in front of this file).
# Creates what a store would have before any mapping: a company that keeps KRW, an owner who can sign in, a worker account,
# a store, a public-contract connection, three Odoo products with ten units in stock, and the mock catalog and four orders
# received through the same methods a worker calls. The orders were created yesterday and the collection window is the whole
# business day of the store, so that day can be reconciled as a finished day.
from datetime import datetime, time, timedelta, timezone
from uuid import uuid4

import pytz
from odoo import Command
from odoo.addons.agentic_smb_pos_sales.tests.common import CATALOG, MERCHANT, catalog_envelope, iso, order, orders_envelope

krw = env.ref('base.KRW')
krw.active = True
company = env['res.company'].create({'name': 'POS sales screen shop', 'currency_id': krw.id, 'country_id': env.ref('base.kr').id})


def user(login, group, password=None):
    values = {'name': 'POS sales screen check ' + login, 'login': login, 'company_id': company.id, 'company_ids': [Command.set([company.id])],
              'group_ids': [Command.set([env.ref('base.group_user').id, env.ref(group).id])]}
    if password:
        values['password'] = password
    return env['res.users'].with_context(no_reset_password=True).create(values)


owner = user(DATA['owner_login'], 'agentic_smb.group_smb_manager', DATA['owner_password'])
worker = user('pos_sales_check_worker', 'agentic_smb.group_smb_operations_worker')
store = env['smb.store'].with_user(owner).with_context(allowed_company_ids=[company.id]).create(
    {'name': 'POS sales screen store', 'member_ids': [Command.link(worker.id)]})
connection = env['smb.provider.connection'].with_user(owner)._new(
    store, 'POS sales screen connection', MERCHANT, 'mock_contract', 'local:mock-contract', str(uuid4()))
# Outside tests Odoo creates no warehouse for a new company; a store that sells from stock needs one.
warehouse = (env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
             or env['stock.warehouse'].create({'name': 'POS sales screen shop', 'code': 'PSS', 'company_id': company.id}))
products = []
for _item, code, title, price in CATALOG:
    if code:
        product = env['product.product'].create({'name': title, 'type': 'consu', 'is_storable': True, 'sale_ok': True,
                                                 'list_price': price, 'company_id': False})
        env['stock.quant']._update_available_quantity(product, warehouse.lot_stock_id, 10)
        products.append(product.id)
catalog = connection.with_user(worker)._ingest_catalog(catalog_envelope(), str(uuid4()))
snapshots = [order('001', [(0, 2), (1, 1)], days=1), order('002', [(2, 1)], discount=700, days=1),
             order('003', [(1, 2)], state='CANCELLED', days=1), order('004', [(3, 1)], days=1)]
zone = pytz.timezone(store.timezone)
day = datetime.fromisoformat(snapshots[0]['created_at'].replace('Z', '+00:00')).astimezone(zone).date()
start = zone.localize(datetime.combine(day, time.min)).astimezone(timezone.utc)
window = {'from': iso(start), 'to': iso(start + timedelta(hours=24))}
orders = connection.with_user(worker)._ingest_orders(orders_envelope(snapshots, window=window), str(uuid4()))
env.cr.commit()
emit({'connection_ref': connection.public_id, 'products': len(products), 'catalog': catalog.status, 'orders': orders.status,
      'company': company.id, 'location': warehouse.lot_stock_id.id, 'business_date': day.isoformat()})
