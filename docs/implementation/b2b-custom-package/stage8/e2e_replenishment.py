"""Task 8.7 end-to-end check: from a POS sale to a purchase the owner approved, in one customer environment.

What runs: the control plane on a scratch control database, one customer database created from a package that carries the POS and
the replenishment bundles, a real Odoo server that finds the customer by its host name, the model gateway as its own process with
the REAL provider (the key in .local/smb-os/i3/model.env), a mock Toss Place store with the orders of one business day, and the
monitor service of this repository started from its command line (`dev/smb_os/monitor_service.py`, cell mode, runs until it is
stopped). No real store, payment or supplier is involved: the supplier is only a name, nothing is sent to it.

What it shows (the three products SKU-WATER-500, SKU-RAMEN-01 and SKU-UMBRELLA each have a monitor line, 10 pieces in stock, a
reorder point of 10 and a target of 12):
  1. the package makes the customer; the acceptance is not reached before the replenishment is registered;
  2. the operator collects the business day: the POS orders become confirmed sales orders, the deliveries are done and the stock
     falls (on hand and free together) to 8, 9 and 9;
  3. the monitor service starts one goal for each line and the real model decides each: a draft purchase for target minus free
     stock (4, 3, 3 pieces) and one open request for the owner. Nothing is confirmed;
  4. before the owner decides, the employee and the owner cannot confirm or approve the draft by hand;
  5. the screen: the owner sees the menu and the three requests and can open the three decisions, the employee sees nothing;
  6. path A: the owner approves the water: the purchase is confirmed; the employees receive it; the real model closes the goal;
  7. path B: the owner declines the ramen: the draft is cancelled, the goal fails and nothing starts it again;
  8. path C: the umbrella request waits past its time (the clock is moved): approving is refused, the expiry job ends the request,
     cancels the draft and fails the goal;
  9. the acceptance of the package is reached (the three checks that tie the POS to the replenishment included);
 10. negative stock is read as 0 with a warning; the model usage is settled; no secret is in a log, a trace or a table.

Usage (repo root): .venv-smb-agent/Scripts/python.exe docs/implementation/b2b-custom-package/stage8/e2e_replenishment.py [--keep]
Needs: local PostgreSQL (54329), the template smb_os_tpl_core, free ports 8071, 8191 and 18877, the model key file. It makes
4 decisions of the real model (12 calls). Everything it creates has a scratch name and is removed at the end (with --keep the
customer database stays, `--drop-kept` removes it later, and `kept.json` names the owner login and password for a browser check).
"""

import json
import os
import secrets as random_text
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

import psycopg
import requests

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / 'dev' / 'smb_os'), str(ROOT / 'custom_addons' / 'agentic_smb'), str(ROOT)]

import mock_toss_place  # noqa: E402
import monitor_service  # noqa: E402
import schedule_rules  # noqa: E402  (the pure rule the server uses, to pick the business day that is over)
import tenant_runtime  # noqa: E402
from saas.application.dtos import (AcceptanceRequest, ModelUsageRequest, ProvisionPackageRequest, RegisterConnectorRequest,  # noqa: E402
                                   RegisterReplenishmentRequest)
from saas.domain.package import PackageSpec  # noqa: E402
from saas.domain.secret import Secret  # noqa: E402
from saas.infrastructure.composition import KEY_FILE_VARIABLE, ControlPlane, ControlPlaneSettings  # noqa: E402
from sync_pos_sales import MOCK_PORT, PosSalesClient, sync_day  # noqa: E402
from toss_place import TossPlaceClient  # noqa: E402

PY_AGENT = str(ROOT / '.venv-smb-agent' / 'Scripts' / 'python.exe')
PY_ODOO = str(ROOT / '.venv-smb' / 'Scripts' / 'python.exe')
CONNECTION = dict(host='127.0.0.1', port=54329, user='smb_os')
SUFFIX = uuid4().hex[:6]
CONTROL, RUNTIME = f'smb_os_ctl_rp_{SUFFIX}', f'smb_os_rt_rp_{SUFFIX}'
TENANT = f'rp{SUFFIX}'
DATABASE = f'smb_os_t_{TENANT}'
ODOO_PORT, GATEWAY_PORT = 8071, 8191
URL = f'http://{TENANT}.localhost:{ODOO_PORT}'
GATEWAY = f'http://127.0.0.1:{GATEWAY_PORT}'
WORK = ROOT / '.local' / 'smb-os' / 'e2e-replenishment' / SUFFIX
KEPT = ROOT / '.local' / 'smb-os' / 'e2e-replenishment' / 'kept.json'
KEY_FILE = WORK / 'keys' / 'secret-store.key'
HERE = Path(__file__).parent
OUT = HERE / 'result-e2e-replenishment.json'
PRELUDE = ROOT / 'saas' / 'infrastructure' / 'odoo_scripts' / '_prelude.py'
MARKER = 'SAAS_RESULT:'
BUNDLES = ('platform.core', 'sales.orders', 'inventory.stock', 'purchase.orders', 'pos.toss_sales', 'inventory.replenishment')
WATER, RAMEN, UMBRELLA = 'SKU-WATER-500', 'SKU-RAMEN-01', 'SKU-UMBRELLA'
# product: (unit price in KRW, pieces on hand after the sale of the day, pieces the draft has to order: target 12 minus free stock)
TERMS = {WATER: (700, 8, 4), RAMEN: (1200, 9, 3), UMBRELLA: (5000, 9, 3)}
REORDER_POINT, TARGET, BUDGET = 10, 12, 100000
CATALOG = [[code, title, price] for _item, code, title, price, _barcode in mock_toss_place.CATALOG if code]
MOCK_DAY, ORDER_IDS = '2026-11-06', 'MOCK-RETAIL-'
WAIT_FOR_MODEL = 600
results, timings, numbers = {}, {}, {}
processes, files = [], []
window = threading.local()
days = {}


class DatedHandler(mock_toss_place.MockHandler):
    """The mock store, answering for the window it is asked about, as the real provider does."""

    def do_GET(self):
        query = parse_qs(urlsplit(self.path).query)
        window.value = (query.get('from', [''])[0], query.get('to', [''])[0])
        super().do_GET()

    def log_message(self, *arguments):
        pass


class DatedStore(mock_toss_place.MockTossServer):
    def __init__(self, address):
        super().__init__(address, scenario='retail')
        self.RequestHandlerClass = DatedHandler


def dated_rows(scenario):
    """The four retail orders, put on the business day under test, of which only those inside the asked window are returned."""
    rows = json.loads(json.dumps(original_rows(scenario)).replace(MOCK_DAY, days['day']))
    start, end = getattr(window, 'value', ('', ''))
    return [row for row in rows if start <= row['createdAt'] < end]


original_rows = mock_toss_place.rows_for


def check(name, condition, detail=''):
    results[name] = bool(condition)
    print(('PASS ' if condition else 'FAIL ') + name + (f'  [{detail}]' if detail != '' else ''), flush=True)
    if not condition:
        raise SystemExit(f'check failed: {name} {detail}')


def timed(name, action):
    started = time.monotonic()
    try:
        return action()
    finally:
        timings[name] = round(time.monotonic() - started, 1)
        print(f'     {name}: {timings[name]} s', flush=True)


def sql(database, statement, *params):
    with psycopg.connect(dbname=database, autocommit=True, connect_timeout=15, **CONNECTION) as connection:
        cursor = connection.execute(statement, params or None)
        return cursor.fetchall() if cursor.description else []


def quietly(action, *arguments):
    try:
        action(*arguments)
    except Exception as error:
        print(f'clean-up step {getattr(action, "__name__", action)} failed: {type(error).__name__}: {error}', flush=True)


def shell(action, payload=None, name=None):
    """Run shell_replenishment.py inside `odoo-bin shell` of the customer database and return what it emitted."""
    name = name or action
    source = (f'PAYLOAD = {json.dumps(json.dumps(dict(payload or {}, action=action)))}\n' + PRELUDE.read_text(encoding='utf-8') + '\n'
              + (HERE / 'shell_replenishment.py').read_text(encoding='utf-8'))
    source = source.encode('ascii', 'backslashreplace').decode('ascii')  # the shell reads stdin in the console encoding of Windows
    command = [PY_ODOO, str(ROOT / 'odoo-bin'), 'shell', '-c', str(ROOT / '.local' / 'smb-os' / 'odoo.conf'), '-d', DATABASE,
               '--db-filter', f'^{DATABASE}$', '--no-http', '--logfile', str(WORK / f'shell-{name}.log')]
    started = time.monotonic()
    with open(WORK / f'shell-{name}.stderr.log', 'ab') as stderr:
        done = subprocess.run(command, input=source, text=True, encoding='ascii', stdout=subprocess.PIPE, stderr=stderr, cwd=ROOT, timeout=1800)
    timings[f'shell {name}'] = round(time.monotonic() - started, 1)
    lines = [line for line in done.stdout.splitlines() if line.startswith(MARKER)]
    if done.returncode or not lines:
        raise SystemExit(f'odoo shell {name} failed (exit {done.returncode}); see {WORK / f"shell-{name}.stderr.log"}')
    return json.loads(lines[-1][len(MARKER):])['result']


def start(name, command):
    log = (WORK / f'{name}.log').open('w', encoding='utf-8')
    files.append(log)
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8')
    process = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, text=True, env=environment)
    processes.append(process)
    return process


def wait_until(condition, seconds, what):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = condition()
        if value:
            return value
        time.sleep(0.5)
    raise SystemExit(f'timed out waiting for {what}')


def answers(url):
    try:
        return requests.get(url, timeout=5).status_code == 200
    except requests.RequestException:
        return False


def passes(name):
    """What a running service printed so far: one report per pass, for this customer only."""
    reports = []
    for line in (WORK / f'{name}.log').read_text(encoding='utf-8', errors='replace').splitlines():
        if line.startswith('{"status"') and '"tenants"' in line:
            mine = [item for item in json.loads(line)['tenants'] if item['tenant_id'] == TENANT]
            reports.append(mine[0] if mine else None)
    return reports


def more_passes(name, count, what):
    before = len(passes(name))
    wait_until(lambda: len(passes(name)) >= before + count, 120, what)
    return passes(name)[before:before + count]


GOALS = ('FROM smb_replenishment_task t JOIN smb_replenishment_environment e ON e.id = t.environment_id '
         'JOIN product_product p ON p.id = e.product_id')


def tasks():
    """{product code: (status, reason, generation)} of the goals."""
    return {row[0]: row[1:] for row in sql(DATABASE, f'SELECT p.default_code, t.status, t.reason, t.monitor_generation {GOALS} ORDER BY t.id')}


def runs():
    return sql(DATABASE, 'SELECT p.default_code, r.status, r.execution_kind FROM smb_replenishment_run r JOIN smb_replenishment_task t ON t.id = r.task_id '
                         'JOIN smb_replenishment_environment e ON e.id = t.environment_id JOIN product_product p ON p.id = e.product_id ORDER BY r.id')


def decided(count):
    """True once `count` runs are verified. A failed run ends the wait at once: the same facts start no new run."""
    rows = runs()
    if any(row[1] == 'failed' for row in rows):
        raise SystemExit(f'a run of the real model failed: {rows}')
    return len([row for row in rows if row[1] == 'verified']) >= count


def approvals():
    """{product code: (approval ref, status, quantity, amount, purchase name, purchase state)}"""
    return {row[0]: row[1:] for row in sql(
        DATABASE, f'SELECT p.default_code, a.public_id, a.status, a.quantity, a.amount_minor, o.name, o.state {GOALS.replace("FROM smb_replenishment_task t", "FROM smb_replenishment_approval a JOIN smb_replenishment_task t ON t.id = a.task_id")} '
                  'JOIN purchase_order o ON o.id = a.purchase_id ORDER BY a.id')}


def drafts():
    """{product code: (state of the purchase, pieces, price of a piece)}"""
    return {row[0]: row[1:] for row in sql(
        DATABASE, 'SELECT p.default_code, o.state, l.product_qty, l.price_unit FROM purchase_order o JOIN purchase_order_line l ON l.order_id = o.id '
                  'JOIN product_product p ON p.id = l.product_id ORDER BY o.id')}


def model_calls():
    return dict(sql(CONTROL, 'SELECT status, count(*) FROM model_calls WHERE tenant_id = %s GROUP BY status', TENANT))


def tables_holding(database, needles):
    """Names of the tables in which a row, written as text, contains one of the needles, and how many tables were read."""
    backslash = chr(92)
    patterns = ['%' + needle.replace(backslash, backslash * 2).replace('%', backslash + '%').replace('_', backslash + '_') + '%' for needle in needles]
    with psycopg.connect(dbname=database, autocommit=True, connect_timeout=15, **CONNECTION) as connection:
        tables = [row[0] for row in connection.execute(
            "SELECT quote_ident(schemaname) || '.' || quote_ident(tablename) FROM pg_tables "
            "WHERE schemaname NOT IN ('pg_catalog', 'information_schema')").fetchall()]
        return [table for table in tables
                if connection.execute(f'SELECT 1 FROM {table} AS t WHERE t::text LIKE ANY (%s) LIMIT 1', [patterns]).fetchone()], len(tables)


def business_day(zone_name):
    """The latest business day whose schedule time has passed."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    day = datetime.now(ZoneInfo(zone_name)).date() - timedelta(days=1)
    while schedule_rules.business_day_due_at(day.isoformat(), zone_name, 30) > now:
        day -= timedelta(days=1)
    return day.isoformat()


def drop_everything(plane, tenant, database, control, runtime, work):
    quietly(plane.runtime_store.drop, tenant)
    quietly(plane.gateway_accounts.close, tenant)
    quietly(plane.secrets.delete_all, tenant)
    quietly(plane.databases.drop, database)
    for name in (control, runtime):
        quietly(sql, 'postgres', f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(ROOT / '.local' / 'smb-os' / 'schedules' / 'raw' / tenant, ignore_errors=True)
    for path in (ROOT / '.local' / 'smb-os' / 'tenants').glob(f'{database}*'):
        path.unlink(missing_ok=True)


def plane_for(control, runtime, work):
    return ControlPlane(ControlPlaneSettings(control_database=control, runtime_database=runtime, backup_dir=work / 'backups', log_dir=work / 'logs',
                                             odoo_url_template=f'http://{{tenant_id}}.localhost:{ODOO_PORT}', gateway_url=GATEWAY))


def drop_kept():
    kept = json.loads(KEPT.read_text(encoding='utf-8'))
    key_file = Path(kept.get('key_file') or Path(kept['work']) / 'keys' / 'secret-store.key')
    if key_file.exists():
        from saas.infrastructure.composition import KEY_FILE_VARIABLE
        os.environ[KEY_FILE_VARIABLE] = str(key_file)
    drop_everything(plane_for(kept['control'], kept['runtime'], Path(kept['work'])), kept['tenant'], kept['database'], kept['control'],
                    kept['runtime'], Path(kept['work']))
    KEPT.unlink()
    print('dropped', kept['database'])


def quietly_runs():
    try:
        return runs()
    except Exception:
        return []


def main():
    global OUT
    if '--drop-kept' in sys.argv:
        return drop_kept()
    keep = '--keep' in sys.argv
    with_books = '--with-books' in sys.argv
    if with_books:
        OUT = WORK.parent / f'{SUFFIX}-result-kr-books.json'
    os.environ['LANGSMITH_TRACING'] = 'false'
    os.environ['LANGCHAIN_TRACING_V2'] = 'false'
    tenant_runtime.resolve_localhost_names()
    WORK.mkdir(parents=True)
    # The keys of the provider are kept only in the encrypted secret store, so its key file is made before anything is stored.
    KEY_FILE.parent.mkdir(parents=True)
    ControlPlane.new_secret_key(KEY_FILE)
    os.environ[KEY_FILE_VARIABLE] = str(KEY_FILE)  # every process started below inherits it
    plane = plane_for(CONTROL, RUNTIME, WORK)
    spec = PackageSpec(TENANT, 1, (*BUNDLES, 'money.books') if with_books else BUNDLES)
    config = WORK / 'monitor-service.json'
    config.write_text(json.dumps({'cell': {'control_plane': {'control_database': CONTROL, 'gateway_url': GATEWAY,
                                                             'odoo_url_template': f'http://{{tenant_id}}.localhost:{ODOO_PORT}'}}}), encoding='utf-8')
    service_command = [PY_AGENT, '-X', 'utf8', str(ROOT / 'dev' / 'smb_os' / 'monitor_service.py'), '--config', str(config), '--interval', '5']
    owner_password, staff_password, passed, store_server = random_text.token_urlsafe(18), random_text.token_urlsafe(18), False, None
    try:
        plane.registry.ensure_schema()
        plane.runtime_store.ensure_database()

        # ---- 1. the package and the customer database
        check('no customer is listed for a monitor service before one exists', plane.monitor_assignments.execute() == ())
        created = timed('provision the package', lambda: plane.provision_tenant.execute_package(ProvisionPackageRequest(f'e2e-{TENANT}', spec)))
        view = created.tenant
        check('the customer is active on revision 1 with the accounts of the collection and of the monitor',
              created.created and (view.status, view.package_revision) == ('active', 1)
              and {'operations_worker', 'replenishment_worker'} <= set(view.service_roles), view.service_roles)
        if with_books:
            chart = sql(DATABASE, 'SELECT chart_template FROM res_company')
            check('the cloned customer keeps the Korean chart', chart == [('kr',)], chart)
        check('the control plane lists the customer for a monitor service and for no schedule service',
              [(item.tenant_id, item.workload) for item in plane.monitor_assignments.execute()] == [(TENANT, 'monitors')]
              and plane.schedule_assignments.execute() == ())

        # ---- the services: the model gateway with the real provider, one Odoo server, the mock store
        gateway = start('gateway', [PY_AGENT, '-m', 'saas.infrastructure.cli', '--control-database', CONTROL, '--runtime-database', RUNTIME,
                                    'gateway', '--port', str(GATEWAY_PORT)])
        start('odoo', [PY_ODOO, str(ROOT / 'odoo-bin'), '-c', str(ROOT / '.local' / 'smb-os' / 'odoo.conf'), '-d', DATABASE,
                       '--db-filter', '^smb_os_t_%d$', '--http-port', str(ODOO_PORT), '--without-demo=true', '--logfile', str(WORK / 'odoo-server.log')])
        mock_toss_place.rows_for = dated_rows
        store_server = DatedStore(('127.0.0.1', MOCK_PORT))
        threading.Thread(target=lambda: store_server.serve_forever(poll_interval=0.05), daemon=True).start()
        source = TossPlaceClient(mock_toss_place.ACCESS_KEY, mock_toss_place.SECRET_KEY, mock_toss_place.MERCHANT_REF, mode='mock_contract',
                                 base_url=f'http://127.0.0.1:{MOCK_PORT}', allowed_mock_ports=(MOCK_PORT,), raw_directory=WORK / 'raw')

        # ---- 2. the people of the customer set up the store; the acceptance is not reached yet
        setup = shell('setup', {'owner_password': owner_password, 'staff_password': staff_password, 'catalog': CATALOG})
        check('the store has the owner and the assigned service accounts as members, and each of the three products has 10 pieces on hand and free',
              setup['members'] == ['e2e_store_owner', 'svc_build_worker', 'svc_control_worker', 'svc_operations_worker', 'svc_replenishment_worker']
              and all(item['qty_available'] == item['free_qty'] == 10 and item['incoming_qty'] == 0 for item in setup['stock'].values())
              and sorted(setup['stock']) == sorted([WATER, RAMEN, UMBRELLA]), (setup['members'], setup['stock']))
        # The operator registers the connection of the store with the control plane, which keeps the keys of the provider (the mock one here).
        connector = timed('register the POS connector', lambda: plane.register_connector.execute(RegisterConnectorRequest(
            TENANT, setup['store_ref'], 'toss_place', mock_toss_place.MERCHANT_REF, 'Toss POS (mock)',
            {'access_key': Secret(mock_toss_place.ACCESS_KEY), 'secret_key': Secret(mock_toss_place.SECRET_KEY)}, mode='mock_contract')))
        connection = connector.connection_ref
        check('the operator registered the connection of the store at the provider: its keys are kept by the control plane under a name it printed',
              connector.created and connector.credential_ref.startswith('control:connector/toss_place/'), connector.credential_ref)
        mapped = shell('map', {'connection_ref': connection, 'products': setup['products']})
        check('the owner mapped the three provider product codes to the three products', mapped == sorted([WATER, RAMEN, UMBRELLA]), mapped)
        timed('wait for the Odoo server', lambda: wait_until(lambda: answers(URL + '/web/login'), 300, 'the Odoo server'))
        wait_until(lambda: gateway.poll() is None and answers(GATEWAY + '/healthz'), 60, 'the gateway')
        first = plane.run_acceptance.execute(AcceptanceRequest(TENANT))
        verdicts = {(item.owner, item.check): item.verdict for item in first.items}
        check('before the replenishment is registered the acceptance is not reached, and the checks of the registration fail',
              first.outcome != 'accepted' and verdicts[('inventory.replenishment', 'replenishment_environment_registered')] == 'failed'
              and verdicts[('inventory.replenishment', 'replenishment_monitor_enabled')] == 'failed', (first.outcome, first.passed, first.failed, first.unknown))

        # ---- 3. the operator registers the three replenishments; the monitor service is started and finds nothing to do
        registered = {}
        for code, (price, _, _) in TERMS.items():
            registered[code] = timed(f'register {code}', lambda code=code, price=price: plane.register_replenishment.execute(RegisterReplenishmentRequest(
                tenant_id=TENANT, store_ref=setup['store_ref'], warehouse_code=setup['warehouse_code'], product_code=code, supplier_name='E2E 도매',
                supplier_email='order@wholesale.example.invalid', unit_price_minor=price, reorder_point=REORDER_POINT, target_qty=TARGET,
                budget_minor=BUDGET, interval_seconds=5, max_tasks=100)))
        check('the registration made three environments and three monitors that are on, with one supplier, and no goal, run or purchase yet',
              all(item.environment_created and item.monitor_created for item in registered.values())
              and sum(1 for item in registered.values() if item.supplier_created) == 1 and tasks() == {} and runs() == [] and drafts() == {},
              [(code, item.supplier_created) for code, item in registered.items()])
        service = start('service', service_command)
        warm = more_passes('service', 2, 'the first two passes')
        check('the monitor service serves the customer and looks at the three monitors, and with 10 pieces everywhere nothing starts',
              all(item and item['status'] == 'served' and len(item['monitors']) == 3 for item in warm) and tasks() == {} and runs() == [], warm)
        before = shell('lines', {})
        check('every monitor line is healthy before the sale', {code: item['state'] for code, item in before.items()} == {WATER: 'healthy', RAMEN: 'healthy', UMBRELLA: 'healthy'}, before)

        # ---- 4. the POS day: orders collected, sales orders made, the stock falls
        days['day'] = business_day(setup['timezone'])
        numbers['business day'] = {'day': days['day'], 'timezone': setup['timezone']}
        keys = plane.secrets.get(TENANT, 'service/operations_worker').reveal()
        operator = PosSalesClient({'url': URL, 'operations_worker_key': keys})
        operator.log = lambda event, **values: None
        sync = timed('collect the business day', lambda: sync_day(operator, source, connection, days['day']))
        orders = dict(sql(DATABASE, 'SELECT order_ref, readiness FROM smb_pos_sales_order ORDER BY order_ref'))
        sales = sql(DATABASE, 'SELECT client_order_ref, state, amount_total FROM sale_order ORDER BY client_order_ref')
        check('the business day was collected: two orders became confirmed sales orders, one is cancelled and one item has no product code',
              sync['outcome'] == 'needs_review' and sync['projection']['projected'] == [ORDER_IDS + '001', ORDER_IDS + '002']
              and orders == {ORDER_IDS + '001': 'ready', ORDER_IDS + '002': 'ready', ORDER_IDS + '003': 'cancelled', ORDER_IDS + '004': 'code_missing'}
              and [(row[0], row[1]) for row in sales] == [(ORDER_IDS + '001', 'sale'), (ORDER_IDS + '002', 'sale')], (sync['outcome'], orders, sales))
        stocks = shell('stock', {'codes': [WATER, RAMEN, UMBRELLA]}, name='stock-after-sale')
        check('after the sale the stock on hand and the free stock fell together to 8, 9 and 9, and nothing is on its way',
              all(stocks[code]['qty_available'] == stocks[code]['free_qty'] == terms[1] and stocks[code]['incoming_qty'] == 0
                  for code, terms in TERMS.items()), stocks)
        numbers['stock before and after the sale'] = {'before': setup['stock'], 'after': stocks}

        # ---- 5. the monitor starts one goal per line and the real model decides each
        wait_until(lambda: len(tasks()) == 3, 60, 'the three goals of the monitors')
        wait_until(lambda: decided(3), WAIT_FOR_MODEL, 'the three decisions of the real model')
        found, requests_, purchases_ = tasks(), approvals(), drafts()
        check('each goal was decided by the real model: one verified real run each, and every goal waits for the owner',
              sorted(row[0] for row in runs()) == sorted([WATER, RAMEN, UMBRELLA]) and all(row[1:] == ('verified', 'real') for row in runs())
              and {code: item[:2] for code, item in found.items()} == {code: ('waiting', 'approval_pending') for code in TERMS}, (runs(), found))
        check('each draft purchase orders the target minus the free stock (4, 3 and 3 pieces) at the registered price, and nothing is confirmed',
              {code: purchases_[code] for code in TERMS} == {code: ('draft', float(terms[2]), float(terms[0])) for code, terms in TERMS.items()}
              and {code: (item[1], item[2]) for code, item in requests_.items()} == {code: ('pending', str(terms[2])) for code, terms in TERMS.items()}
              and {code: item[3] for code, item in requests_.items()} == {code: str(terms[0] * terms[2]) for code, terms in TERMS.items()},
              (purchases_, requests_))
        during = shell('lines', {})
        check('while the owner has not decided the three lines are no longer healthy', all(item['state'] != 'healthy' for item in during.values()), during)
        numbers['monitor lines'] = {'before': before, 'while waiting': during}

        # ---- 6. nobody can confirm a draft by hand; the screen of the owner
        attempts = {code: shell('confirm', {'purchase_name': requests_[code][4]}, name=f'confirm-{code}') for code in TERMS}
        check('the employee and the owner are refused when they confirm or approve a draft of the Agent by hand, and the drafts stay drafts',
              all(item[login][method] == {'ok': False, 'code': 'replenishment_approval_required'}
                  for item in attempts.values() for login in ('e2e_staff', 'e2e_store_owner') for method in ('button_confirm', 'button_approve'))
              and all(item['state'] == 'draft' for item in attempts.values()), attempts)
        screen = shell('screen', {})
        check('the owner sees the menu of the approvals with three open requests and can open the three decisions, the employee has no such menu',
              screen['owner_sees_menu'] and not screen['employee_sees_menu'] and [row['status'] for row in screen['owner_rows']] == ['pending'] * 3
              and set(screen['owner_buttons'].values()) == {'smb.replenishment.approval.decision'}
              and screen['employee_rows'] in (0, 'AccessError'), screen)
        check('the job that ends requests that waited too long is on, every 15 minutes', screen['cron'] == [[True, 15, 'minutes']], screen['cron'])
        check('the owner has one activity for each pending purchase approval',
              screen['workspace_installed'] and screen.get('todo_count') == len(requests_)
              and screen.get('approval_notices') == {item[0]: {'todos': 1, 'expired': False} for item in requests_.values()}, screen)
        check('the owner has no trial menus and the employee cannot read the owner notices',
              not screen['virtual_menus'] and screen.get('employee_owner_notices') in (0, 'AccessError'), screen)
        numbers['screen'] = screen

        # ---- 7. path A: the owner approves the water, the employees receive it, the real model closes the goal
        approved = shell('decide', {'approval_ref': requests_[WATER][0], 'decision': 'approve'}, name='approve-water')
        check('the owner approved the water on the screen: the request is confirmed and the purchase is confirmed',
              approved['ok'] and (approved['status'], approved['purchase_state'], approved['task_status']) == ('confirmed', 'purchase', 'waiting'), approved)
        check('the confirmed purchase brought no stock yet', shell('stock', {'codes': [WATER]}, name='stock-confirmed')[WATER]['qty_available'] == TERMS[WATER][1])
        received = shell('receive', {'purchase_name': requests_[WATER][4], 'count': TERMS[WATER][2], 'code': WATER})
        check('the employee received the 4 pieces in Odoo: on hand and free are 12',
              received['picking_state'] == 'done' and not received['wizard'] and received['stock'][WATER]['qty_available'] == received['stock'][WATER]['free_qty'] == TARGET, received)
        wait_until(lambda: decided(4), WAIT_FOR_MODEL, 'the fourth decision of the real model')
        wait_until(lambda: tasks()[WATER][0] == 'succeeded', 60, 'the goal of the water to succeed')
        check('the real model closed the goal after the receipt: the goal succeeded with the verified stock target, and no new purchase was made',
              tasks()[WATER][:2] == ('succeeded', 'stock_target_verified') and len(drafts()) == 3, (tasks(), drafts()))

        # ---- 8. path B: the owner declines the ramen
        declined = shell('decide', {'approval_ref': requests_[RAMEN][0], 'decision': 'decline', 'reason': 'E2E: the owner does not want this purchase'}, name='decline-ramen')
        check('the owner declined the ramen on the screen: the request is declined, the draft purchase is cancelled and the goal failed',
              declined['ok'] and (declined['status'], declined['purchase_state'], declined['task_status'], declined['task_reason'])
              == ('declined', 'cancel', 'failed', 'approval_declined'), declined)
        more_passes('service', 3, 'three passes after the decline')
        check('nothing started the ramen again: still one goal and no further run',
              tasks()[RAMEN] == ('failed', 'approval_declined', 1) and len(runs()) == 4 and len(approvals()) == 3, (tasks(), runs()))

        # ---- 9. path C: the request of the umbrella waits past its time
        # The clock cannot be moved, so the time limit of the request is written into the past. That limit is one of the facts the Agent reads,
        # and a change of it opens a decision (in real life it never changes after the request is made). The first run of this check showed it:
        # the service started a fifth decision that the expiry job then ended with the goal. So the service is stopped while the limit is moved
        # and the goal is ended, and it is started again afterwards to show that it starts nothing.
        service.terminate()
        service.wait(timeout=60)
        sql(DATABASE, "UPDATE smb_replenishment_approval SET expires_at = (now() at time zone 'utc') - interval '1 minute' WHERE public_id = %s", requests_[UMBRELLA][0])
        late = shell('decide', {'approval_ref': requests_[UMBRELLA][0], 'decision': 'approve', 'screen': False}, name='approve-umbrella-late')
        check('approving the request that waited past its time is refused and changes nothing',
              late['ok'] is False and late['code'] == 'approval_expired' and (late['status'], late['purchase_state']) == ('pending', 'draft'), late)
        ended = shell('expire', {})
        check('the expiry job ended exactly that request, cancelled the draft and failed the goal',
              ended['ended'] == 1 and approvals()[UMBRELLA][1] == 'expired' and approvals()[UMBRELLA][5] == 'cancel'
              and tasks()[UMBRELLA][:2] == ('failed', 'approval_expired'), (ended, approvals()[UMBRELLA], tasks()[UMBRELLA]))
        service = start('service-again', service_command)
        more_passes('service-again', 3, 'three passes after the expiry')
        final_lines = shell('lines', {})
        check('the three goals stay as they ended, and the lines show it: no new run, no new purchase, the water line healthy again',
              len(runs()) == 4 and len(approvals()) == 3 and {code: item[:2] for code, item in tasks().items()}
              == {WATER: ('succeeded', 'stock_target_verified'), RAMEN: ('failed', 'approval_declined'), UMBRELLA: ('failed', 'approval_expired')}
              and final_lines[WATER]['state'] == 'healthy' and final_lines[RAMEN]['state'] != 'healthy', (final_lines, tasks()))
        last_screen = shell('screen', {}, name='screen-after-decisions')
        final_notices = {
            requests_[WATER][0]: {'todos': 0, 'expired': False},
            requests_[RAMEN][0]: {'todos': 0, 'expired': False},
            requests_[UMBRELLA][0]: {'todos': 1, 'expired': True},
        }
        check('approval and decline clear their activities and expiry leaves one notice', last_screen.get('approval_notices') == final_notices,
              last_screen)
        bad_decisions = sql(DATABASE, """
            SELECT COUNT(*) FROM smb_control_event
             WHERE replenishment_run_id IS NOT NULL AND payload->>'code' = 'invalid_replenishment_decision'
        """)[0][0]
        check('the received traces contain no rejected replenishment decision identifiers', bad_decisions == 0, bad_decisions)
        numbers['screen after decisions'] = last_screen
        numbers['monitor lines'].update({'at the end': final_lines})

        # ---- 10. the acceptance, the negative stock, the usage, the secrets
        done = plane.run_acceptance.execute(AcceptanceRequest(TENANT))
        verdicts = {(item.owner, item.check, item.subject): item.verdict for item in done.items}
        cross = sorted((check_name, verdict) for (owner, check_name, _), verdict in verdicts.items() if owner == 'pos.toss_sales+inventory.replenishment')
        check('the acceptance of the package is reached, the three checks that tie the POS to the replenishment included',
              done.outcome == 'accepted' and done.failed == 0 and done.unknown == 0 and [name for name, _ in cross] == [
                  'pos_mapped_products_storable', 'pos_replenishment_same_store', 'pos_warehouse_matches_environment']
              and all(verdict == 'passed' for _, verdict in cross), (done.outcome, done.passed, done.failed, done.unknown, cross))
        numbers['acceptance'] = {'before': {'outcome': first.outcome, 'passed': first.passed, 'failed': first.failed, 'unknown': first.unknown},
                                 'after': {'outcome': done.outcome, 'passed': done.passed, 'failed': done.failed, 'unknown': done.unknown}}
        service.terminate()  # the service must not look at the stock while it is made negative below
        service.wait(timeout=60)
        negative = shell('negative', {'code': WATER, 'delta': -20})
        check('stock below zero is read by the Agent as 0 with a warning, while Odoo reports the negative number',
              negative['raw']['qty_available'] < 0 and negative['agent_reading']['onhand'] == 0 and negative['agent_reading']['free'] == 0
              and 'negative_onhand' in negative['agent_reading']['warnings'] and 'negative_free' in negative['agent_reading']['warnings'], negative)
        usage = plane.report_model_usage.execute(ModelUsageRequest(TENANT))
        numbers['model usage'] = {'calls': usage.calls, 'used_micro_usd': usage.used_micro_usd, 'held_micro_usd': usage.held_micro_usd,
                                  'limit_micro_usd': usage.monthly_limit_micro_usd}
        check('four decisions of the real model were used (3 calls each) and nothing is on hold', 8 <= usage.calls <= 20 and 0 < usage.used_micro_usd <= usage.monthly_limit_micro_usd
              and usage.held_micro_usd == 0 and usage.rejected_calls == 0, numbers['model usage'])
        run_refs = [row[0] for row in sql(DATABASE, 'SELECT public_id FROM smb_replenishment_run ORDER BY id')]
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            process.wait(timeout=60)
        for handle in files:
            handle.close()
        provider_key = (ROOT / '.local' / 'smb-os' / 'i3' / 'model.env').read_text(encoding='utf-8').split('=', 1)[1].strip()
        needles = [plane.secrets.get(TENANT, 'service/replenishment_worker').reveal(), plane.secrets.get(TENANT, 'service/operations_worker').reveal(),
                   plane.secrets.get(TENANT, 'service/build_worker').reveal(), plane.secrets.get(TENANT, 'build_gateway_token').reveal(),
                   plane.secrets.get(TENANT, 'gateway_token').reveal(), provider_key, owner_password, staff_password]
        written = [path for path in WORK.rglob('*') if path.is_file() and path.suffix in ('.log', '.jsonl', '.json')]
        written += sorted(monitor_service.DIRECTORY.glob('service.jsonl*'))
        written += [ROOT / '.local' / 'smb-os' / 'monitor' / 'traces' / (reference + '.jsonl') for reference in run_refs]
        leaked = [path.name for path in written if path.exists() and any(needle in path.read_text(encoding='utf-8', errors='replace') for needle in needles)]
        check('no service key, gateway token, provider key or password is in a log or a trace', len(written) > 8 and not leaked, f'{len(written)} files, found {leaked}')
        for name, database in (('customer', DATABASE), ('control', CONTROL), ('runtime', RUNTIME)):
            found_in, table_count = timed(f'scan the {name} database', lambda database=database: tables_holding(database, needles))
            check(f'none of them is in any table of the {name} database', table_count > 0 and not found_in, f'{table_count} tables, found {found_in}')
        passed = True
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            try:
                process.wait(timeout=60)
            except subprocess.TimeoutExpired:
                process.kill()
        for handle in files:
            handle.close()
        if store_server is not None:
            store_server.shutdown()
        if not passed:  # what the runs and their traces say is kept in the work folder before the databases and the traces go
            evidence = WORK / 'failure-evidence'
            evidence.mkdir(parents=True, exist_ok=True)
            try:
                rows = sql(DATABASE, "SELECT to_jsonb(r) - 'facts' FROM smb_replenishment_run r ORDER BY id")
                (evidence / 'runs.json').write_text(json.dumps([row[0] for row in rows], indent=2, default=str, ensure_ascii=False), encoding='utf-8')
            except Exception as error:
                (evidence / 'runs.json').write_text(f'not readable: {type(error).__name__}', encoding='utf-8')
            for reference in [row[0] for row in sql(DATABASE, 'SELECT public_id FROM smb_replenishment_run')] if quietly_runs() else []:
                trace = ROOT / '.local' / 'smb-os' / 'monitor' / 'traces' / (reference + '.jsonl')
                if trace.exists():
                    shutil.copyfile(trace, evidence / trace.name)
        for reference in [row[0] for row in sql(DATABASE, 'SELECT public_id FROM smb_replenishment_run')] if quietly_runs() else []:
            (ROOT / '.local' / 'smb-os' / 'monitor' / 'traces' / (reference + '.jsonl')).unlink(missing_ok=True)
        if keep and passed:
            KEPT.write_text(json.dumps({'tenant': TENANT, 'database': DATABASE, 'control': CONTROL, 'runtime': RUNTIME, 'work': str(WORK), 'key_file': str(KEY_FILE),
                                        'url': URL, 'owner_login': 'e2e_store_owner', 'owner_password': owner_password}, indent=2), encoding='utf-8')
            print(f'kept {DATABASE}', flush=True)
        elif passed:
            drop_everything(plane, TENANT, DATABASE, CONTROL, RUNTIME, WORK)
        else:  # the logs say what happened, so the work folder stays; the databases go
            drop_everything(plane, TENANT, DATABASE, CONTROL, RUNTIME, WORK / 'nothing')
        OUT.write_text(json.dumps({'checks': results, 'timings_seconds': timings, 'numbers': numbers, 'tenant': TENANT},
                                  indent=2, default=str, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'ALL {len(results)} CHECKS PASSED' if passed and all(results.values()) else 'SOME CHECKS FAILED')


if __name__ == '__main__':
    main()
