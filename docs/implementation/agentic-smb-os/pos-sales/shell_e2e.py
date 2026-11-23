# Runs inside `odoo-bin shell` of the scratch database (e2e_pos_sales.py puts PAYLOAD and the shell prelude in front of this file).
# It does what people and operators do outside the service routes:
#   setup        an operator prepares a store: a company that keeps KRW with a warehouse, the owner, the two service accounts with
#                their keys, a store, a public-contract connection and three products with ten units in stock
#   map          the owner says which Odoo product each provider product code means
#   runs         the owner compiles the POS sales agent once and creates pending runs for one business day
#   cancel_sale  a manager cancels the sales order of one provider order in Odoo
#   timing       measures ingesting, projecting and reconciling many orders of another day (no HTTP, one process)
import time
from datetime import datetime, time as clock, timedelta, timezone
from uuid import uuid4

import pytz
from odoo import Command
from odoo.addons.agentic_smb.models import pack_compiler
from odoo.addons.agentic_smb_pos_sales.tests.common import CATALOG, MERCHANT, iso, order, orders_envelope

ACTION = DATA['action']
OWNER, OPERATIONS, AGENT = 'pos_e2e_owner', 'pos_e2e_operations_worker', 'pos_e2e_agent_worker'


def put(key, value):
    parameters = env['ir.config_parameter'].sudo()
    record = parameters.search([('key', '=', key)])
    record.write({'value': value}) if record else parameters.create({'key': key, 'value': value})


def member(login):
    return env['res.users'].search([('login', '=', login)])


def connection_of():
    return env['smb.provider.connection'].search([('public_id', '=', DATA['connection_ref'])])


if ACTION == 'setup':
    put('agentic_smb.tool_packs', '')              # local mode: every pack whose modules are installed is on
    put('agentic_smb.live_effects', '1')           # on, to show that a pack without a send tool still asks for no approval
    krw = env.ref('base.KRW')
    krw.active = True
    company = env['res.company'].create({'name': 'POS sales e2e shop', 'currency_id': krw.id, 'country_id': env.ref('base.kr').id})
    if DATA.get('kr_books'):
        env['account.chart.template'].with_company(company).try_loading('kr', company, install_demo=False)

    def user(login, group):
        return env['res.users'].with_context(no_reset_password=True).create({
            'name': 'POS sales e2e ' + login, 'login': login, 'company_id': company.id, 'company_ids': [Command.set([company.id])],
            'group_ids': [Command.set([env.ref('base.group_user').id, env.ref(group).id])]})

    owner = user(OWNER, 'agentic_smb.group_smb_manager')
    env['smb.role.assignment'].sudo()._ensure_owner(owner)
    operations = user(OPERATIONS, 'agentic_smb.group_smb_operations_worker')
    agent = user(AGENT, 'agentic_smb.group_smb_worker')
    store = env['smb.store'].with_user(owner).with_context(allowed_company_ids=[company.id]).create(
        {'name': 'POS sales e2e store', 'member_ids': [Command.link(operations.id), Command.link(agent.id)]})
    connection = env['smb.provider.connection'].with_user(owner)._new(
        store, 'POS sales e2e connection', MERCHANT, 'mock_contract', 'local:mock-contract', str(uuid4()))
    # Outside tests Odoo creates no warehouse for a new company; a store that sells from stock needs one.
    warehouse = (env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
                 or env['stock.warehouse'].create({'name': 'POS sales e2e shop', 'code': 'PE2', 'company_id': company.id}))
    products = {}
    for _item, code, title, price in CATALOG:
        if code:
            product = env['product.product'].create({'name': title, 'default_code': code, 'type': 'consu', 'is_storable': True, 'sale_ok': True,
                                                     'list_price': price, 'company_id': False})
            env['stock.quant']._update_available_quantity(product, warehouse.lot_stock_id, 10)
            products[code] = product.id
    expiry = datetime.now() + timedelta(days=1)
    keys = {'operations_worker': env['res.users.apikeys'].with_user(operations)._generate('smb_operations', 'POS sales e2e', expiry),
            'worker': env['res.users.apikeys'].with_user(agent)._generate('smb_control', 'POS sales e2e', expiry)}
    result = {'connection_ref': connection.public_id, 'store_ref': store.public_id, 'company': company.id,
              'location': warehouse.lot_stock_id.id, 'products': products, 'keys': keys, 'timezone': store.timezone,
              'chart': company.chart_template if DATA.get('kr_books') else None}
elif ACTION == 'map':
    connection, owner = connection_of(), member(OWNER)
    result = [connection.with_user(owner)._map_product(code, env['product.product'].browse(product).with_user(owner), str(uuid4())).raw_term
              for code, product in sorted(DATA['products'].items())]
elif ACTION == 'runs':
    connection, owner = connection_of(), member(OWNER)
    owner_env = env['smb.agent.definition'].with_user(owner).env
    draft = owner_env['smb.agent.definition']._new(connection.store_id, 'POS daily close', pack_compiler.template('pos.sales'), str(uuid4()))
    report = draft._compile()
    if not report.valid:
        raise RuntimeError('the POS sales definition did not compile: %s' % report.errors)
    version = report._candidate()
    subject = {'connection_ref': connection.public_id, 'business_date': DATA['business_date']}
    first = version
    if DATA.get('scoped_reads'):
        graph = pack_compiler.template('pos.sales',
            instruction='초안을 만들기 전에 read_stock_levels를 상품 코드 SKU-WATER-500으로 한 번 호출하세요. '
                        '그 뒤 고정된 POS 대조 자료로 한국어 마감 초안을 작성하세요. '
                        '상품 코드가 없는 미반영 주문은 확인된 차이 사유입니다. '
                        '상품 연결 여부를 묻지 말고 해당 차이와 금액을 초안에 남겨 주세요.')
        graph['schema_version'] = 8
        next(node for node in graph['nodes'] if node['kind'] == 'agent')['config']['tools'] = ['read_stock_levels']
        candidate = owner_env['smb.agent.definition']._new(connection.store_id, 'POS scoped stock', graph, str(uuid4()))._compile()
        if not candidate.valid:
            raise RuntimeError('the scoped read definition did not compile: %s' % candidate.errors)
        first = candidate._candidate()
    result = {'version_ref': first.public_id, 'compiler_version': first.compilation_id.compiler_version,
              'runs': [owner_env['smb.pack.run']._new(first if index == 0 else version, subject, str(uuid4())).public_id
                       for index in range(DATA['count'])]}
elif ACTION == 'publish_pos':
    connection, owner = connection_of(), member(OWNER)
    owner_env = env['smb.agent.definition'].with_user(owner).env
    candidate = owner_env['smb.agent.version'].search([('public_id', '=', DATA['version_ref']),
        ('store_id', '=', connection.store_id.id), ('publication_kind', '=', 'evaluation_candidate')]).ensure_one()
    published = candidate.compilation_id._publish()
    if published.pack_evaluation_run_id.public_id != DATA['evaluation']:
        raise RuntimeError('publication did not use the verified POS candidate')
    subject = {'connection_ref': connection.public_id, 'business_date': DATA['business_date']}
    result = {'version_ref': published.public_id, 'runs': [owner_env['smb.pack.run']._new(published, subject, str(uuid4())).public_id
                                                         for _ in range(DATA['count'])]}
elif ACTION == 'cancel_sale':
    receipt = env['smb.pos.sales.receipt'].search([('connection_id', '=', connection_of().id), ('order_id.order_ref', '=', DATA['order_id'])])
    receipt.sale_order_id._action_cancel()
    result = {'sale_order': receipt.sale_order_name, 'state': receipt.sale_order_id.state}
elif ACTION == 'timing':
    connection, count = connection_of(), DATA['count']
    worker = member(OPERATIONS)
    water = env['product.product'].browse(DATA['products']['SKU-WATER-500'])
    env['stock.quant']._update_available_quantity(water, env['stock.location'].browse(DATA['location']), count)
    snapshots = [order('T%03d' % index, [(0, 1)], days=3) for index in range(count)]
    zone = pytz.timezone(connection.store_id.timezone)
    day = datetime.fromisoformat(snapshots[0]['created_at'].replace('Z', '+00:00')).astimezone(zone).date()
    start = zone.localize(datetime.combine(day, clock.min)).astimezone(timezone.utc)
    envelope = orders_envelope(snapshots, window={'from': iso(start), 'to': iso(start + timedelta(hours=24))})
    as_worker = connection.with_user(worker)
    seconds = {}

    def timed(name, call):
        started = time.monotonic()
        value = call()
        env.cr.commit()
        seconds[name] = round(time.monotonic() - started, 2)
        return value

    sync = timed('ingest', lambda: as_worker._ingest_orders(envelope, str(uuid4())))
    projection = timed('project', lambda: as_worker._project_ready(str(uuid4()), count))
    job = timed('reconcile', lambda: as_worker._reconcile_pos_sales(day.isoformat(), str(uuid4())))
    result = {'orders': count, 'sync': sync.status, 'projected': len(projection['projected']), 'failed': projection['failed'],
              'verdict': job.verdict, 'order_count': job.order_count, 'sale_minor': job.sale_minor, 'seconds': seconds,
              'business_date': day.isoformat()}
else:
    raise RuntimeError('unknown action')
env.cr.commit()
emit({'action': ACTION, 'result': result})
