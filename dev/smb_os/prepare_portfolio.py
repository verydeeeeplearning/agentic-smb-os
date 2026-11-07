"""Prepare a disposable virtual store for the shared-budget portfolio, in a throwaway database copy.

Every model decision made here is a fixed 'stub' (execution_kind=stub); no model, supplier or real ERP is called.
The databases are limited to names starting with smb_os_ui, so the development and test databases are never touched.
"""

import argparse
from datetime import timedelta
import json
from pathlib import Path
import re
import secrets
import shutil
import sys
from uuid import uuid4

import psycopg2
from psycopg2 import sql

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / '.local/smb-os/portfolio'
sys.path.insert(0, str(ROOT))
TEMPLATE = 'smb_os_test'
PORT = 54329
NAME = re.compile(r'^smb_os_ui[a-z0-9_]{0,30}$')
STUB = {'fixture': 'Disposable UI fixture; no actual model called'}
SHARED_BUDGET, MODEL_LIMIT = '12000', 60000
# code, name, initial stock, reorder point, target, primary price, per-goal ceiling, alternative prices
PRODUCTS = (
    ('beans', '가상 원두', 2, '3', '12', '1000', '20000', ('800',)),
    ('milk', '가상 우유', 1, '2', '6', '500', '10000', ('450',)),
    ('cups', '가상 컵', 8, '3', '8', '100', '5000', ()),
)
DISPOSABLE = {'company': '포트폴리오 화면 검증 가상 회사', 'store': '포트폴리오 가상 매장', 'monitor': '포트폴리오 화면 검증 감시',
              'budget': SHARED_BUDGET, 'model_limit': MODEL_LIMIT, 'products': PRODUCTS, 'api_key': False}


def database_name(value):
    if not NAME.match(value):
        raise SystemExit('Only disposable databases named smb_os_ui* are allowed')
    return value


def cluster():
    connection = psycopg2.connect(host='127.0.0.1', port=PORT, user='smb_os', dbname='postgres', connect_timeout=5)
    connection.autocommit = True
    with connection.cursor() as cursor:
        cursor.execute('SHOW data_directory')
        if Path(cursor.fetchone()[0]).resolve() != (ROOT / '.local/smb-os/pgdata').resolve():
            raise SystemExit('Not the isolated cluster')
    return connection


FILESTORE = ROOT / '.local/smb-os/odoo-data/filestore'


def clone(name):
    """Copy the test database. Its file store is left behind, so built web assets are forgotten and rebuilt on first use."""
    connection = cluster()
    try:
        cursor = connection.cursor()
        cursor.execute('SELECT 1 FROM pg_database WHERE datname = %s', [name])
        if cursor.fetchone():
            raise SystemExit('The database already exists')
        cursor.execute(sql.SQL("CREATE DATABASE {} OWNER smb_os ENCODING 'UTF8' TEMPLATE {}").format(
            sql.Identifier(name), sql.Identifier(TEMPLATE)))
    finally:
        connection.close()
    copy = psycopg2.connect(host='127.0.0.1', port=PORT, user='smb_os', dbname=name, connect_timeout=5)
    try:
        copy.cursor().execute("DELETE FROM ir_attachment WHERE url LIKE '/web/assets/%'")
        copy.commit()
    finally:
        copy.close()
    return {'database': name, 'template': TEMPLATE}


def drop(name):
    connection = cluster()
    try:
        connection.cursor().execute(sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(name)))
    finally:
        connection.close()
    failures = []
    shutil.rmtree(FILESTORE / name, onexc=lambda function, path, error: failures.append(path))
    for suffix in ('.json', '.credentials.json'):
        path = DIRECTORY / (name + suffix)
        if path.exists():
            path.unlink()
    # A file store that could not be removed is reported, never ignored, so nothing is left behind unnoticed.
    return {'database': name, 'dropped': True, 'filestore_left': (FILESTORE / name).exists(), 'undeleted_files': len(failures)}


def trace(run, tools, decision_name, decision):
    """Record the explicit stand-in for one model call, so the guarded service sees a complete trace."""
    for tool in tools:
        run._log('tool.end', {'result': {'name': tool, 'content': json.dumps(run.facts), 'tool_call_id': 'fixture-' + tool}}, str(uuid4()))
    call = run._reserve(str(uuid4()))
    call._settle(100, 20, 'fixture-' + uuid4().hex)
    run._log('model.input', {'call_ref': call.public_id, 'messages': [[{
        'role': 'human', 'content': 'Explicit fixture, not a model execution.'}]]}, str(uuid4()))
    run._log('model.output', {'call_ref': call.public_id, 'response_id': call.response_id, 'input_tokens': 100,
        'output_tokens': 20, 'message': {'tool_calls': [{'name': decision_name, 'args': decision}]}}, str(uuid4()))


PORTFOLIO_TOOLS = ('read_portfolio_shortages', 'read_portfolio_suppliers')
TASK_TOOLS = ('read_replenishment_inventory', 'read_replenishment_policy')


def line_of(facts, environment_ref):
    return next(item['line_ref'] for item in facts['lines'] if item['environment_ref'] == environment_ref)


def order(ref, supplier, priority, action='order', quantity='10'):
    return {'line_ref': ref, 'action': action, 'quantity': quantity, 'supplier_id': supplier,
            'priority': priority, 'hold_reason': None}


def hold(ref, reason):
    return {'line_ref': ref, 'action': 'hold', 'quantity': '0', 'supplier_id': None, 'priority': None, 'hold_reason': reason}


class Scenario:
    def __init__(self, root, state):
        self.root, self.state = root, state
        company = root['res.company'].browse(state['company_id'])
        self.owner = self.env_for(state['owner_uid'], company)
        self.worker = self.env_for(state['worker_uid'], company)

    def env_for(self, uid, company):
        return self.root['smb.store'].with_user(uid).with_context(
            allowed_company_ids=[company.id]).with_company(company).env

    def monitor(self, env):
        return env['smb.replenishment.monitor'].search([('public_id', '=', self.state['monitor_ref'])], limit=1)

    def scan(self):
        from odoo.addons.agentic_smb.models.control_record import now
        monitor = self.monitor(self.worker)
        monitor._set({'next_scan_at': now(self.worker) - timedelta(seconds=1)})
        return monitor._scan()

    def portfolio_decision(self, build, summary):
        monitor = self.monitor(self.worker)
        run = monitor._portfolio_start(STUB, str(uuid4()), execution_kind='stub')
        decision = {'monitor_ref': monitor.public_id, 'facts_hash': run.facts_hash, 'lines': build(run.facts),
                    'summary': summary, 'evidence_refs': [monitor.public_id]}
        trace(run, PORTFOLIO_TOOLS, 'PortfolioDecision', decision)
        run._apply(decision)
        run._finish('verified', decision)
        return run

    def environment(self, code):
        return self.state['products'][code]['environment_ref']

    def decide(self):
        """Budget 12000 cannot pay both shortages (10000 + 2500), so beans are ordered and milk is held."""
        self.scan()
        supplier = self.state['supplier_id']
        run = self.portfolio_decision(lambda facts: [
            order(line_of(facts, self.environment('beans')), supplier, 1),
            hold(line_of(facts, self.environment('milk')), 'budget_limited')],
            '가상 매장의 공동 예산 12,000원으로 원두와 우유를 모두 사지 못하므로 원두를 먼저 발주하고 우유는 보류합니다.')
        return {'run_ref': run.public_id}

    def order_beans(self):
        env = self.worker
        line = self.monitor(env).line_ids.filtered(lambda item: item.environment_id.public_id == self.environment('beans'))
        task = line.current_task_id
        run = task._start_run(STUB, str(uuid4()), execution_kind='stub')
        decision = {'task_ref': task.public_id, 'facts_hash': run.facts_hash, 'action': 'order', 'quantity': '10',
                    'arrival_ref': None, 'summary': '가상 매장의 원두 부족분 10개를 발주합니다.',
                    'evidence_refs': [task.public_id, task.environment_id.public_id]}
        trace(run, TASK_TOOLS, 'ReplenishmentDecision', decision)
        run._apply(decision)
        run._finish('verified', decision)
        return {'task_ref': task.public_id, 'purchase': task.purchase_id.name}

    def notice(self):
        environment = self.owner['smb.replenishment.environment'].search(
            [('public_id', '=', self.environment('beans'))], limit=1)
        supplier = self.owner['res.partner'].browse(self.state['supplier_id'])
        recorded = self.owner['smb.replenishment.supply.notice']._record(
            environment, supplier, 'out_of_stock', None, 'virtual-supply-' + uuid4().hex, str(uuid4()))
        self.scan()
        return {'notice_ref': recorded.public_id}

    def replan(self):
        """Replace the beans purchase with the alternative supplier; the released budget also pays for the milk."""
        alternative = self.state['alternative_supplier_id']
        primary = self.state['supplier_id']
        run = self.portfolio_decision(lambda facts: [
            order(line_of(facts, self.environment('beans')), alternative, 1, action='replan'),
            order(line_of(facts, self.environment('milk')), primary, 2, quantity='5')],
            '가상 매장의 원두 공급자가 품절이라 대체 공급자로 교체하고, 해제된 예산으로 우유도 함께 발주합니다.')
        return {'run_ref': run.public_id}


def setup(root, name, spec=DISPOSABLE):
    """Create one virtual store with a shared-budget monitor. The spec chooses names, budget, products and alternative suppliers."""
    from datetime import datetime
    from odoo import Command
    path = DIRECTORY / (name + '.json')
    if path.exists():
        raise SystemExit('Already set up; drop the database to start again')
    currency = root.ref('base.KRW')
    currency.active = True
    company = root['res.company'].create({'name': spec['company'], 'currency_id': currency.id,
        'country_id': root.ref('base.kr').id, 'stock_move_email_validation': False, 'po_double_validation': 'one_step'})
    users, passwords = {}, {}
    for role, groups in (('owner', ['base.group_user', 'agentic_smb_replenishment.group_replenishment_manager']),
                         ('worker', ['agentic_smb_replenishment.group_replenishment_worker'])):
        passwords[role] = secrets.token_urlsafe(18)
        users[role] = root['res.users'].with_context(no_reset_password=True).create({
            'name': '포트폴리오 화면 검증 ' + role, 'login': 'portfolio_%s_%s' % (role, uuid4().hex[:6]),
            'password': passwords[role], 'company_id': company.id, 'company_ids': [Command.set([company.id])],
            'group_ids': [Command.set([root.ref(group).id for group in groups])]})
    env = root['smb.store'].with_user(users['owner']).with_context(
        allowed_company_ids=[company.id]).with_company(company).env
    # Native Odoo documents (products, partners, stock) are prepared as the database owner would, not as the shop owner.
    native = root['res.company'].with_context(allowed_company_ids=[company.id]).with_company(company).env
    store = env['smb.store'].create({'name': spec['store'], 'company_id': company.id,
        'member_ids': [Command.link(users['worker'].id), Command.link(users['owner'].id)]})
    warehouse = native['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
    if not warehouse:
        warehouse = native['stock.warehouse'].create({'name': '포트폴리오 가상 창고', 'code': 'P' + str(company.id),
            'company_id': company.id, 'reception_steps': 'one_step'})
    warehouse.reception_steps = 'one_step'
    warehouse.in_type_id.create_backorder = 'always'
    category = native['product.category'].create({'name': '포트폴리오 검증 상품', 'property_valuation': 'periodic',
        'property_cost_method': 'standard'})
    supplier = native['res.partner'].create({'name': '가상 주 공급자', 'supplier_rank': 1, 'company_id': company.id,
        'email': False, 'phone': False})
    width = max(len(item[7]) for item in spec['products'])
    alternatives = [native['res.partner'].create({'name': '가상 대체 공급자' + (' %d' % (index + 1) if width > 1 else ''),
        'supplier_rank': 1, 'company_id': company.id, 'email': False, 'phone': False}) for index in range(width)]
    alternative = alternatives[0] if alternatives else None
    products, lines = {}, []
    for code, label, initial, reorder, target, price, cap, alternative_prices in spec['products']:
        product = native['product.product'].create({'name': label, 'type': 'consu', 'is_storable': True,
            'tracking': False, 'company_id': company.id, 'uom_id': root.ref('uom.product_uom_unit').id,
            'categ_id': category.id, 'standard_price': int(price),
            'taxes_id': [Command.clear()], 'supplier_taxes_id': [Command.clear()]})
        quant = native['stock.quant'].with_context(inventory_mode=True).create({
            'product_id': product.id, 'location_id': warehouse.lot_stock_id.id, 'inventory_quantity': initial})
        if isinstance(quant.action_apply_inventory(), dict):
            raise RuntimeError('Native initial inventory requires unresolved review')
        environment = env['smb.replenishment.environment']._make(store, {'name': label + ' 자동 보충',
            'warehouse_id': warehouse.id, 'product_id': product.id, 'supplier_id': supplier.id,
            'owner_id': users['owner'].id, 'unit_price_minor': price, 'mode': 'virtual_erp'})
        environment._validate()
        for partner, alternative_price in zip(alternatives, alternative_prices):
            env['smb.replenishment.supplier.option']._add_candidate(environment, partner, alternative_price, 3, str(uuid4()))
        lines.append({'environment_ref': environment.public_id, 'reorder_point': reorder, 'target_qty': target, 'budget_minor': cap})
        products[code] = {'product_id': product.id, 'environment_ref': environment.public_id}
    monitor = env['smb.replenishment.monitor']._create_monitor(spec['monitor'], lines, 5, 10, users['worker'],
        str(uuid4()), shared_budget_minor=spec['budget'], portfolio_cost_limit_micro=spec['model_limit'])
    monitor._enable()
    state = {'database': spec.get('database', name), 'company_id': company.id, 'owner_uid': users['owner'].id,
             'worker_uid': users['worker'].id, 'store_ref': store.public_id, 'monitor_ref': monitor.public_id,
             'supplier_id': supplier.id, 'alternative_supplier_id': alternative.id if alternative else None,
             'alternative_supplier_ids': [partner.id for partner in alternatives], 'products': products,
             'owner_login': users['owner'].login, 'shared_budget_minor': spec['budget']}
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    (DIRECTORY / (name + '.credentials.json')).write_text(json.dumps(
        {'login': users['owner'].login, 'password': passwords['owner']}, indent=2) + '\n', encoding='utf-8')
    if spec['api_key']:
        # The real-model service signs in as the worker with a short-lived key; it never receives the owner's password.
        key = root['res.users.apikeys'].with_user(users['worker'])._generate(
            'smb_replenishment', 'Portfolio real-model check', datetime.now() + timedelta(days=1))
        (DIRECTORY / (name + '.worker-config.json')).write_text(json.dumps(
            {'url': 'http://127.0.0.1:8069', 'replenishment_worker_key': key, 'worker_uid': users['worker'].id,
             'monitor_ref': monitor.public_id}, indent=2) + '\n', encoding='utf-8')
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return {key: state[key] for key in ('database', 'monitor_ref', 'owner_login', 'shared_budget_minor')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['clone', 'drop', 'setup', 'decide', 'order-beans', 'notice', 'replan', 'scan', 'status'])
    parser.add_argument('--database', required=True, type=database_name)
    args = parser.parse_args()
    if args.action in ('clone', 'drop'):
        print(json.dumps((clone if args.action == 'clone' else drop)(args.database)))
        return
    from odoo import SUPERUSER_ID, api
    from odoo.modules.registry import Registry
    from odoo.tools import config
    config.parse_config(['-c', str(ROOT / '.local/smb-os/odoo.conf'), '-d', args.database, '--no-http'], setup_logging=True)
    with Registry(args.database).cursor() as cr:
        root = api.Environment(cr, SUPERUSER_ID, {})
        if args.action == 'setup':
            result = setup(root, args.database)
        else:
            state = json.loads((DIRECTORY / (args.database + '.json')).read_text(encoding='utf-8'))
            scenario = Scenario(root, state)
            result = {'decide': scenario.decide, 'order-beans': scenario.order_beans, 'notice': scenario.notice,
                      'replan': scenario.replan, 'scan': scenario.scan,
                      'status': lambda: scenario.monitor(scenario.worker)._as_payload()}[args.action]()
    print(json.dumps(result, ensure_ascii=False, default=str))


if __name__ == '__main__':
    main()
