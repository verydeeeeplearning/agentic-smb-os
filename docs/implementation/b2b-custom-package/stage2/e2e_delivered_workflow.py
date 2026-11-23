"""Stage 2 end-to-end check: a delivered workflow from the package file to a scheduled run nobody started.

What runs: the control plane on a scratch control database, one customer database created from the package file
`packages/pos-shop-workflow-r1.json`, a real Odoo server that finds the customer by its host name, the model gateway as its
own process with the REAL provider (the key in .local/smb-os/i3/model.env), a mock Toss Place store that serves two business
days of orders, and the schedule service of this repository started from its command line (`dev/smb_os/schedule_service.py
--once`, cell mode). No real store, payment or message is involved.

What it shows:
  1. a customer whose package delivers no workflow gets none and is not served by a schedule service; when the next revision
     of the package names the workflow, the control plane writes the list into the customer database and lists the customer
     as one a schedule service has to serve;
  2. that package change installs the workflow for the store that already exists, in the name of its manager, as an Agent
     definition with a trial candidate, unpublished; sending the revision again adds nothing; a store created afterwards
     gets its own definition at that moment;
  3. publishing is refused until that candidate was verified with the real model;
  4. the acceptance: the operator collects one business day by hand, the manager asks for one trial run, a worker executes
     it with the real model through the gateway, and the manager publishes; the schedule of the template appears, off;
  5. the service does nothing while the schedule is off, and nothing on the day the schedule was switched on;
  6. once the next business day is over, ONE service pass collects that day, turns its orders into sales orders, reconciles
     it, starts the run and lets the real model write the close note, and the server accepts the note;
  7. another pass adds nothing: no order, no document, no run and no model call;
  8. the manager sees both runs in the run records, the schedule with its next time, the business menus and no trial menu.

The check does not wait for midnight. After the manager switched the schedule on it moves the activation time back to the
business day under test with one SQL statement, because a schedule runs no day that ended before it was switched on.
Everything else happens through the routes, the shell scripts of the control plane and the command line a customer
environment uses.

Usage (repo root): .venv-smb-agent/Scripts/python.exe docs/implementation/b2b-custom-package/stage2/e2e_delivered_workflow.py [--keep]
Needs: local PostgreSQL (54329), the template smb_os_tpl_core with the current addon code, free ports 8071, 8191 and 18877,
the model key file. It makes real model calls (2 runs). Everything it creates has a scratch name and is removed at the end;
with --keep the customer database stays for a look in the browser and `--drop-kept` removes it later.
"""

import contextlib
import json
import os
import secrets as random_text
import shutil
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

import psycopg
import requests

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / 'dev' / 'smb_os'), str(ROOT / 'custom_addons' / 'agentic_smb'), str(ROOT)]

import mock_toss_place  # noqa: E402
import pack_worker  # noqa: E402
import schedule_rules  # noqa: E402  (the pure rule the server uses, to pick the business day that is over)
import tenant_runtime  # noqa: E402
from saas.application.dtos import (ChangePackageRequest, ModelUsageRequest, PackageClosureRequest, ProvisionPackageRequest,  # noqa: E402
                                   RequestTrialRunRequest)
from saas.application.errors import TrialRunRefusedError  # noqa: E402
from saas.domain.package import PackageSpec  # noqa: E402
from saas.domain.trial_run import InvalidTrialRunError  # noqa: E402
from saas.infrastructure.composition import ControlPlane, ControlPlaneSettings  # noqa: E402
from sync_pos_sales import MOCK_PORT, PosSalesClient, sync_day  # noqa: E402
from toss_place import TossPlaceClient  # noqa: E402

PY_AGENT = str(ROOT / '.venv-smb-agent' / 'Scripts' / 'python.exe')
PY_ODOO = str(ROOT / '.venv-smb' / 'Scripts' / 'python.exe')
CONNECTION = dict(host='127.0.0.1', port=54329, user='smb_os')
SUFFIX = uuid4().hex[:6]
CONTROL, RUNTIME = f'smb_os_ctl_wf_{SUFFIX}', f'smb_os_rt_wf_{SUFFIX}'
TENANT = f'wf{SUFFIX}'
DATABASE = f'smb_os_t_{TENANT}'
ODOO_PORT, GATEWAY_PORT = 8071, 8191
URL = f'http://{TENANT}.localhost:{ODOO_PORT}'
GATEWAY = f'http://127.0.0.1:{GATEWAY_PORT}'
WORK = ROOT / '.local' / 'smb-os' / 'e2e-workflow' / SUFFIX
KEPT = ROOT / '.local' / 'smb-os' / 'e2e-workflow' / 'kept.json'
HERE = Path(__file__).parent
OUT = HERE / 'result-e2e-delivered-workflow.json'
PRELUDE = ROOT / 'saas' / 'infrastructure' / 'odoo_scripts' / '_prelude.py'
MARKER = 'SAAS_RESULT:'
WORKFLOW, PACK = 'pos.daily_close', 'pos.sales'
CATALOG = [[code, title, price] for _item, code, title, price, _barcode in mock_toss_place.CATALOG if code]
MOCK_DAY, FIRST_IDS, SECOND_IDS = '2026-11-06', 'MOCK-RETAIL-', 'MOCK-NEXT-'
DOCUMENTS = ['account\\_%', 'sale\\_%', 'purchase\\_%', 'stock\\_%', 'payment\\_%']
RECORDS = ('smb_pack_run', 'smb_pack_call', 'smb_tool_draft', 'smb_pos_sales_order', 'smb_pos_sales_receipt', 'smb_pos_sales_reconcile',
           'smb_pos_sales_sync', 'smb_pack_effect')
results, timings, numbers = {}, {}, {}
processes, files = [], []
window = threading.local()
days = {}  # the two business days the mock store has orders for: {'first': 'YYYY-MM-DD', 'second': 'YYYY-MM-DD'}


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
    """The four retail orders on each of the two business days, of which only those inside the asked window are returned."""
    text = json.dumps(original_rows(scenario))
    rows = (json.loads(text.replace(MOCK_DAY, days['first']))
            + json.loads(text.replace(MOCK_DAY, days['second']).replace(FIRST_IDS, SECOND_IDS)))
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


def shell(action, payload, name=None, database=DATABASE):
    """Run shell_e2e.py inside `odoo-bin shell` of the customer database and return what it emitted."""
    name = name or action
    source = (f'PAYLOAD = {json.dumps(json.dumps(dict(payload, action=action)))}\n' + PRELUDE.read_text(encoding='utf-8') + '\n'
              + (HERE / 'shell_e2e.py').read_text(encoding='utf-8'))
    source = source.encode('ascii', 'backslashreplace').decode('ascii')  # the shell reads stdin in the console encoding of Windows
    command = [PY_ODOO, str(ROOT / 'odoo-bin'), 'shell', '-c', str(ROOT / '.local' / 'smb-os' / 'odoo.conf'), '-d', database,
               '--db-filter', f'^{database}$', '--no-http', '--logfile', str(WORK / f'shell-{name}.log')]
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
    process = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, text=True)
    processes.append(process)
    return process


def wait_until(condition, seconds, what):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.5)
    raise SystemExit(f'timed out waiting for {what}')


def answers(url):
    try:
        return requests.get(url, timeout=5).status_code == 200
    except requests.RequestException:
        return False


def service_pass(name, config):
    """One pass of the schedule service, started the way an operator starts it. Returns what it printed for this customer."""
    log = WORK / f'service-{name}.log'
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8')
    with log.open('w', encoding='utf-8') as output:
        done = subprocess.run([PY_AGENT, '-X', 'utf8', str(ROOT / 'dev' / 'smb_os' / 'schedule_service.py'), '--config', str(config), '--once'],
                              cwd=ROOT, stdout=output, stderr=subprocess.STDOUT, env=environment, timeout=900)
    reports = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines() if line.startswith('{"status"') and '"tenants"' in line]
    if done.returncode or len(reports) != 1:
        raise SystemExit(f'the schedule service ended with exit {done.returncode} and {len(reports)} reports; see {log}')
    mine = [item for item in reports[0]['tenants'] if item['tenant_id'] == TENANT]
    if len(mine) != 1:
        raise SystemExit(f'the schedule service did not report this customer; see {log}')
    return mine[0]


def counts():
    tables = [row[0] for row in sql(DATABASE, "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND (tablename LIKE ANY (%s) "
                                              'OR tablename = ANY (%s))', DOCUMENTS, list(RECORDS))]
    return {table: sql(DATABASE, f'SELECT count(*) FROM "{table}"')[0][0] for table in sorted(tables)}


def grown(before, after):
    return {table: after[table] - before.get(table, 0) for table in sorted(after) if after[table] != before.get(table, 0)}


def orders(prefix):
    rows = sql(DATABASE, 'SELECT order_ref, readiness FROM smb_pos_sales_order WHERE order_ref LIKE %s ORDER BY order_ref', prefix + '%')
    return {reference[len(prefix):]: readiness for reference, readiness in rows}


def sales(prefix):
    return [(reference[len(prefix):], state, int(total)) for reference, state, total in sql(
        DATABASE, 'SELECT client_order_ref, state, amount_total FROM sale_order WHERE client_order_ref LIKE %s ORDER BY client_order_ref', prefix + '%')]


def stock(setup):
    rows = dict(sql(DATABASE, 'SELECT product_id, quantity FROM stock_quant WHERE location_id = %s', setup['location']))
    return {code: rows.get(product) for code, product in sorted(setup['products'].items())}


def reconciliation(day):
    rows = sql(DATABASE, 'SELECT public_id, verdict, difference_count, completed_minor, sale_minor, unprojected_minor FROM smb_pos_sales_reconcile '
                         'WHERE business_date = %s ORDER BY id DESC LIMIT 1', day)
    return rows[0] if rows else None


def run_row(run_ref):
    row = sql(DATABASE, 'SELECT id, status, execution_kind, schedule_target, schedule_attempt, subject FROM smb_pack_run WHERE public_id = %s', run_ref)[0]
    calls = sql(DATABASE, 'SELECT status, input_tokens, output_tokens, actual_micro_usd, overrun FROM smb_pack_call WHERE run_id = %s ORDER BY id', row[0])
    drafts = [draft[0] for draft in sql(DATABASE, 'SELECT payload FROM smb_tool_draft WHERE run_id = %s', row[0])]
    return row, calls, drafts


def ledger():
    return dict(sql(CONTROL, 'SELECT status, count(*) FROM model_calls WHERE tenant_id = %s GROUP BY status', TENANT))


def settled(calls):
    return bool(calls) and all(call[0] == 'settled' and not call[4] and call[1] > 0 and call[2] > 0 for call in calls)


def note_of(drafts, day):
    """The fields of the close note that the server derives from the reconciliation, and whether they are those of this day."""
    note = drafts[0] if len(drafts) == 1 else {}
    latest = reconciliation(day)
    expected = {'verdict': 'needs_review', 'difference_codes': ['not_projected'], 'completed_minor': '11800', 'sale_minor': '9800',
                'unprojected_minor': '2000', 'evidence_refs': ['pos-sales-policy@1', latest[0] if latest else None]}
    return note, {key: note.get(key) for key in expected} == expected and isinstance(note.get('summary'), str) and 1 <= len(note['summary']) <= 600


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


def business_days(zone_name):
    """The latest business day whose schedule time has passed, and the day before it."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    second = datetime.now(ZoneInfo(zone_name)).date() - timedelta(days=1)
    while schedule_rules.business_day_due_at(second.isoformat(), zone_name, 30) > now:
        second -= timedelta(days=1)
    return (second - timedelta(days=1)).isoformat(), second.isoformat()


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
    if key_file.exists():  # a run with the encrypted secret store: removing its secrets needs their key
        from saas.infrastructure.composition import KEY_FILE_VARIABLE
        os.environ[KEY_FILE_VARIABLE] = str(key_file)
    drop_everything(plane_for(kept['control'], kept['runtime'], Path(kept['work'])), kept['tenant'], kept['database'], kept['control'],
                    kept['runtime'], Path(kept['work']))
    KEPT.unlink()
    print('dropped', kept['database'])


def main():
    if '--drop-kept' in sys.argv:
        return drop_kept()
    keep = '--keep' in sys.argv
    os.environ['LANGSMITH_TRACING'] = 'false'
    os.environ['LANGCHAIN_TRACING_V2'] = 'false'
    tenant_runtime.resolve_localhost_names()
    WORK.mkdir(parents=True)
    plane = plane_for(CONTROL, RUNTIME, WORK)
    registry = plane.registry
    record = json.loads((HERE / 'packages' / 'pos-shop-workflow-r1.json').read_text(encoding='utf-8'))
    without = PackageSpec.from_record(dict(record, tenant_id=TENANT, workflows=[]))  # revision 1: the same bundles, no delivered workflow yet
    spec = PackageSpec.from_record(dict(record, tenant_id=TENANT, revision=2))  # revision 2: the package file as it is
    config = WORK / 'schedule-service.json'
    config.write_text(json.dumps({'cell': {'control_plane': {'control_database': CONTROL, 'gateway_url': GATEWAY,
                                                             'odoo_url_template': f'http://{{tenant_id}}.localhost:{ODOO_PORT}'}}}), encoding='utf-8')
    traces, store_server, source, owner_password, passed = [], None, None, random_text.token_urlsafe(18), False
    try:
        registry.ensure_schema()
        plane.runtime_store.ensure_database()

        # ---- 1. the package and the customer database
        closure = plane.compute_package_closure.execute(PackageClosureRequest(spec, frozenset({'KR'})))
        check('the package file names the delivered workflow next to the tool pack of its bundle',
              list(closure.workflows) == [WORKFLOW] and list(closure.tool_packs) == [PACK], (closure.workflows, closure.tool_packs))
        created = timed('provision the package', lambda: plane.provision_tenant.execute_package(ProvisionPackageRequest(f'e2e-{TENANT}', without)))
        view = created.tenant
        check('the customer is active on revision 1 with the accounts of the two roles the schedule service uses',
              created.created and (view.status, view.package_revision) == ('active', 1)
              and {'control_worker', 'operations_worker'} <= set(view.service_roles), view.service_roles)

        def workflow_setting():
            rows = sql(DATABASE, "SELECT value FROM ir_config_parameter WHERE key = 'agentic_smb.workflows'")
            return json.loads(rows[0][0]) if rows else None

        check('a package without a delivered workflow writes an empty list, and the schedule service has no such customer to serve',
              workflow_setting() == [] and plane.schedule_assignments.execute() == (), workflow_setting())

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

        # ---- 2. the first manager creates the store; then the package gets the workflow; then a second store is created
        setup = shell('setup', {'owner_password': owner_password, 'merchant': mock_toss_place.MERCHANT_REF, 'catalog': CATALOG})
        check('the store has its manager and the assigned service accounts as members, and no definition because nothing was delivered',
              setup['members'] == ['e2e_store_manager', 'svc_build_worker', 'svc_control_worker', 'svc_operations_worker'] and setup['definitions'] == [],
              (setup['members'], setup['definitions']))

        def installed_as_delivered(rows):
            return len(rows) == 1 and (rows[0]['workflow_ref'], rows[0]['workflow_version'], rows[0]['workflow_state'], rows[0]['compiled'],
                                       len(rows[0]['candidates']), rows[0]['published_version_ref']) == (WORKFLOW, 1, 'template', True, 1, None)

        changed = timed('add the workflow to the package', lambda: plane.change_package.execute(ChangePackageRequest(spec)))
        definitions = shell('definitions', {'store_ref': setup['store_ref']})
        check('the package change installed the delivered workflow for the store that already existed: a compiled definition with one trial '
              'candidate, unpublished', (changed.tenant.package_revision, changed.installed, changed.backup) == (2, (), None)
              and workflow_setting() == [WORKFLOW] and installed_as_delivered(definitions), definitions)
        assignments = plane.schedule_assignments.execute()
        check('the control plane now lists the customer as one a schedule service has to serve',
              [(item.tenant_id, item.workload, item.roles, item.workflows) for item in assignments]
              == [(TENANT, 'pack-schedules', ('control_worker', 'operations_worker'), (WORKFLOW,))], assignments)
        plane.change_package.execute(ChangePackageRequest(spec))
        check('sending the same revision again makes no second definition',
              shell('definitions', {'store_ref': setup['store_ref']}, 'definitions-again') == definitions)
        second_store = shell('second_store', {})
        check('a store created afterwards gets its own definition of the workflow at that moment, and no schedule exists yet',
              installed_as_delivered(second_store['definitions'])
              and second_store['definitions'][0]['definition_ref'] != definitions[0]['definition_ref']
              and sql(DATABASE, 'SELECT count(*) FROM smb_agent_definition')[0][0] == 2
              and sql(DATABASE, 'SELECT count(*) FROM smb_pack_schedule')[0][0] == 0, second_store['definitions'])
        definition, connection = definitions[0]['definition_ref'], setup['connection_ref']
        days['first'], days['second'] = business_days(setup['timezone'])
        numbers['business days'] = dict(days, timezone=setup['timezone'])
        timed('wait for the Odoo server', lambda: wait_until(lambda: answers(URL + '/web/login'), 300, 'the Odoo server'))
        wait_until(lambda: gateway.poll() is None and answers(GATEWAY + '/healthz'), 60, 'the gateway')

        # ---- 3. no publication without a verified real-model run
        refused = shell('publish', {'definition_ref': definition, 'store_ref': setup['store_ref']}, 'publish-refused')
        check('publishing the delivered workflow before its acceptance run is refused and makes no schedule',
              refused == {'ok': False, 'code': 'exact_candidate_real_evaluation_required', 'schedules': []}, refused)

        # ---- 4. the acceptance: one day collected by hand, one trial run with the real model, publication
        keys = {role: plane.secrets.get(TENANT, f'service/{role}').reveal() for role in ('control_worker', 'operations_worker')}
        operator = PosSalesClient({'url': URL, 'operations_worker_key': keys['operations_worker']})
        operator.log = lambda event, **values: None
        mapped = shell('map', {'connection_ref': connection, 'products': setup['products']})
        first_sync = timed('collect the first day by hand', lambda: sync_day(operator, source, connection, days['first']))
        check('the first business day was collected completely: two orders became sales orders and one item has no product code',
              mapped == sorted(setup['products']) and first_sync['outcome'] == 'needs_review'
              and first_sync['projection']['projected'] == [FIRST_IDS + '001', FIRST_IDS + '002']
              and orders(FIRST_IDS) == {'001': 'ready', '002': 'ready', '003': 'cancelled', '004': 'code_missing'} and orders(SECOND_IDS) == {},
              (first_sync['outcome'], orders(FIRST_IDS)))
        # The operator asks for the trial run with the command of the control plane (no Odoo shell): refusals first, none makes a run.
        asked = dict(tenant_id=TENANT, store_ref=setup['store_ref'], workflow='pos.daily_close', connection_ref=connection,
                     business_date=days['first'])
        runs_before = sql(DATABASE, 'SELECT count(*) FROM smb_pack_run')[0][0]
        refusals = {}
        for label, changes in (('workflow not in the package', dict(workflow='pos.other')), ('unknown store', dict(store_ref='store-9999')),
                               ('login that is no manager', dict(owner_login='nobody@nowhere')), ('unknown connection', dict(connection_ref='nope')),
                               ('day that is no day', dict(business_date='2026-02-30'))):
            try:
                plane.request_trial_run.execute(RequestTrialRunRequest(**{**asked, **changes}))
            except (TrialRunRefusedError, InvalidTrialRunError) as error:
                refusals[label] = getattr(error, 'code', 'invalid_business_date')
        check('the command of the control plane refuses what the control plane or the customer database cannot accept, and makes no run',
              refusals == {'workflow not in the package': 'workflow_not_in_package', 'unknown store': 'store_not_found',
                           'login that is no manager': 'owner_not_manager', 'unknown connection': 'connection_not_found',
                           'day that is no day': 'invalid_business_date'}
              and sql(DATABASE, 'SELECT count(*) FROM smb_pack_run')[0][0] == runs_before, (refusals, runs_before))
        requested = plane.request_trial_run.execute(RequestTrialRunRequest(**asked))
        trial = {'run_ref': requested.run_ref, 'version_ref': requested.version_ref}
        check('the command made one run of the candidate of the delivered workflow in the name of the manager of the store',
              sql(DATABASE, 'SELECT count(*) FROM smb_pack_run')[0][0] == runs_before + 1 and requested.owner_login == 'e2e_store_manager'
              and requested.remaining_micro_usd == requested.monthly_limit_micro_usd, requested)
        traces.append(trial['run_ref'])

        def acceptance_run():
            with tenant_runtime.serving({'assignment': {'tenant_id': TENANT}}, address_message='', workload='pack:' + trial['run_ref'].lower(),
                                        roles=('control_worker',), plane=plane) as served, \
                    (WORK / 'acceptance-worker.log').open('w', encoding='utf-8') as output, contextlib.redirect_stdout(output):
                pack_worker.run_pack(SimpleNamespace(run=trial['run_ref']), served.settings)

        timed('acceptance run (real model through the gateway)', acceptance_run)
        row, calls, drafts = run_row(trial['run_ref'])
        note, same = note_of(drafts, days['first'])
        check('the acceptance run was executed with the real model and verified, and its note repeats the reconciliation of that day',
              row[1:3] == ('verified', 'real') and settled(calls) and same, (row[1:3], note))
        numbers['acceptance run'] = {'calls': [{'input_tokens': call[1], 'output_tokens': call[2], 'micro_usd': call[3]} for call in calls], 'note': note}
        check('the gateway settled exactly the model calls of that run for this customer', ledger() == {'settled': len(calls)}, ledger())
        published = shell('publish', {'definition_ref': definition, 'store_ref': setup['store_ref']})
        schedules = published.get('schedules', [])
        check('after the verified real-model run the manager publishes, and the publication names that run as its evidence',
              published['ok'] and (published['publication_kind'], published['evaluation_run_ref']) == ('published_asset', trial['run_ref'])
              and published['definitions'][0]['published_version_ref'] == published['version_ref'], published.get('code'))
        check('publishing created the schedule of the template for the accepted connection, switched off',
              len(schedules) == 1 and (schedules[0]['enabled'], schedules[0]['kind'], schedules[0]['minutes'], schedules[0]['prepare'],
                                       schedules[0]['subject'], schedules[0]['version_ref'], schedules[0]['rule_text'])
              == (False, 'business_day_close', 30, 'pos_sales_day', {'connection_ref': connection}, published['version_ref'],
                  '영업일이 끝나고 30분 뒤'), schedules)
        schedule = schedules[0]['schedule_ref']

        # ---- 5. off, and on but not due
        before = counts()
        off = timed('service pass while the schedule is off', lambda: service_pass('off', config))
        check('while the schedule is off a service pass does nothing', (off['status'], off['outcomes']) == ('served', []) and not grown(before, counts()),
              off)
        enabled = shell('enable', {'schedule_ref': schedule})
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        check('the manager switched the schedule on, and its next run is after the end of the business day of today',
              enabled[0]['enabled'] and datetime.fromisoformat(enabled[0]['next_due_at']) > now, enabled[0]['next_due_at'])
        waiting = timed('service pass on the day of activation', lambda: service_pass('not-due', config))
        check('on the day the schedule was switched on a service pass does nothing: that day is not over',
              (waiting['status'], waiting['outcomes']) == ('served', []) and not grown(before, counts()), waiting)

        # ---- 6. the next business day is over: one pass does everything
        activated = datetime.combine(date.fromisoformat(days['second']), datetime.min.time(), ZoneInfo(setup['timezone'])) + timedelta(hours=12)
        sql(DATABASE, 'UPDATE smb_pack_schedule SET enabled_at = %s WHERE public_id = %s',
            activated.astimezone(timezone.utc).replace(tzinfo=None), schedule)
        numbers['activation moved back to (UTC)'] = activated.astimezone(timezone.utc).isoformat()
        moves_before = sql(DATABASE, 'SELECT count(*) FROM account_move')[0][0]
        ledger_before = ledger()
        done = timed('service pass that runs the business day', lambda: service_pass('run', config))
        outcomes = done['outcomes']
        check('one service pass ran exactly the business day that is over, as attempt 1, and the run ended verified',
              done['status'] == 'served' and [(item['target'], item['attempt'], item['prepare'], item['status']) for item in outcomes]
              == [(days['second'], 1, 'needs_review', 'verified')], outcomes)
        scheduled_run = outcomes[0]['run_ref']
        traces.append(scheduled_run)
        check('the service collected the four orders of that day and turned the two ready ones into confirmed sales orders with the provider totals',
              orders(SECOND_IDS) == {'001': 'ready', '002': 'ready', '003': 'cancelled', '004': 'code_missing'}
              and sales(SECOND_IDS) == [('001', 'sale', 3500), ('002', 'sale', 6300)], (orders(SECOND_IDS), sales(SECOND_IDS)))
        deliveries = sql(DATABASE, 'SELECT state, count(*) FROM stock_picking GROUP BY state')
        check('the deliveries of both days are done, the stock went down by the ordered quantities, and no invoice or accounting entry was created',
              deliveries == [('done', 4)] and stock(setup) == {'SKU-RAMEN-01': 8.0, 'SKU-UMBRELLA': 8.0, 'SKU-WATER-500': 6.0}
              and sql(DATABASE, 'SELECT count(*) FROM account_move')[0][0] == moves_before, (deliveries, stock(setup)))
        job = reconciliation(days['second'])
        check('the service had that day reconciled: one completed order is not a sales order, with its amount',
              job is not None and job[1:] == ('needs_review', 1, '11800', '9800', '2000'), job)
        row, calls, drafts = run_row(scheduled_run)
        note, same = note_of(drafts, days['second'])
        check('the run belongs to the schedule and that business day, and nobody but the service started it',
              row[1:5] == ('verified', 'real', days['second'], 1) and row[5] == {'connection_ref': connection, 'business_date': days['second']}
              and sql(DATABASE, 'SELECT s.public_id FROM smb_pack_run r JOIN smb_pack_schedule s ON s.id = r.schedule_id WHERE r.public_id = %s',
                      scheduled_run) == [(schedule,)], row[1:])
        check('the real model wrote the close note of that day, and the server accepted it because it repeats the reconciliation',
              settled(calls) and same, note)
        numbers['scheduled run'] = {'calls': [{'input_tokens': call[1], 'output_tokens': call[2], 'micro_usd': call[3]} for call in calls], 'note': note}
        check('the gateway settled the calls of the scheduled run on top of those of the acceptance run',
              ledger() == {'settled': ledger_before['settled'] + len(calls)}, ledger())
        check('the workflow asked for no approval: it writes a note and sends nothing', sql(DATABASE, 'SELECT count(*) FROM smb_pack_effect')[0][0] == 0)
        moment = datetime.now(timezone.utc)
        held = [lease.workload for lease in plane.leases.list_all() if lease.tenant_id == TENANT and lease.is_active(moment)]
        check('the service gave the customer back when its pass ended', held == [], held)

        # ---- 7. another pass adds nothing
        before, ledger_before = counts(), ledger()
        again = timed('service pass after the day was run', lambda: service_pass('again', config))
        check('another service pass adds no order, sales order, delivery, reconciliation, run or model call',
              (again['status'], again['outcomes']) == ('served', []) and not grown(before, counts()) and ledger() == ledger_before,
              (again['outcomes'], grown(before, counts())))

        # ---- 8. what the manager sees
        screen = shell('screen', {'store_ref': setup['store_ref']})
        shown = {run['run_ref']: run for run in screen['runs']}
        check('the run records show both runs with their status, kind, subject, cost and the text of the note',
              set(shown) == {trial['run_ref'], scheduled_run}
              and all(run['kind_text'] == '실제 모델' and all(run[name] for name in ('pack_title', 'status_text', 'subject_line', 'headline', 'cost_text',
                                                                                    'facts_text', 'draft_text', 'evaluation_text')) for run in shown.values())
              and (shown[scheduled_run]['schedule_target'], shown[trial['run_ref']]['schedule_ref']) == (days['second'], None),
              {reference: (run['status_text'], run['headline']) for reference, run in shown.items()})
        record = shown[scheduled_run]
        check('the run record names the workflow, the business day and the connection in words, and writes the difference code in words',
              (record['workflow_name'], record['display_name'], record['subject_line'])
              == ('POS 일 매출 마감', f"POS 일 매출 마감 · {days['second']}", f"영업일: {days['second']} · 연결: 토스 POS (가상 매장)")
              and '차이 코드: 판매 주문으로 반영되지 않음 (not_projected)' in record['draft_text'].splitlines()
              and connection not in record['subject_line'], (record['display_name'], record['subject_line']))
        numbers['run record of the scheduled run'] = {name: record[name] for name in (
            'display_name', 'workflow_name', 'pack_title', 'status_text', 'kind_text', 'subject_line', 'headline', 'cost_text', 'draft_text',
            'evaluation_text')}
        numbers['summaries that use a word the screens do not use'] = [
            run['run_ref'] for run in shown.values() if '미투영' in run['draft_text']]  # the wording is the model's; this is recorded, not checked
        check('the schedule screen shows the rule and a next time after the end of today',
              screen['schedules'][0]['enabled'] and screen['schedules'][0]['rule_text'] == '영업일이 끝나고 30분 뒤'
              and screen['schedules'][0]['subject_text'] == '연결: 토스 POS (가상 매장)'
              and datetime.fromisoformat(screen['schedules'][0]['next_due_at']) > datetime.now(timezone.utc).replace(tzinfo=None),
              screen['schedules'][0]['next_due_at'])
        check('the manager sees every business menu, with the run records and the schedules, and no trial menu',
              len(screen['business_menus_visible']) == screen['business_menu_count'] and screen['lab_menus_visible'] == [],
              (len(screen['business_menus_visible']), screen['lab_menus_visible']))

        # ---- usage and secrets
        usage = plane.report_model_usage.execute(ModelUsageRequest(TENANT))
        numbers['model usage'] = {'calls': usage.calls, 'used_micro_usd': usage.used_micro_usd, 'held_micro_usd': usage.held_micro_usd,
                                  'limit_micro_usd': usage.monthly_limit_micro_usd}
        check('the model usage of the customer is inside the budget of its package, with nothing left on hold',
              0 < usage.used_micro_usd <= usage.monthly_limit_micro_usd == 3_000_000 and usage.held_micro_usd == 0 and usage.rejected_calls == 0,
              numbers['model usage'])
        for process in processes:
            process.terminate()
        for process in processes:
            process.wait(timeout=60)
        for handle in files:
            handle.close()
        provider_key = (ROOT / '.local' / 'smb-os' / 'i3' / 'model.env').read_text(encoding='utf-8').split('=', 1)[1].strip()
        needles = [*keys.values(), plane.secrets.get(TENANT, 'gateway_token').reveal(), plane.secrets.get(TENANT, 'build_gateway_token').reveal(),
                   plane.secrets.get(TENANT, 'service/build_worker').reveal(), provider_key, owner_password]
        written = [path for path in WORK.rglob('*') if path.is_file() and path.suffix in ('.log', '.jsonl', '.json')]
        written += [pack_worker.DIRECTORY / 'traces' / (reference + '.jsonl') for reference in traces]
        written += sorted((ROOT / '.local' / 'smb-os' / 'schedules' / 'raw' / TENANT).glob('*'))
        leaked = [path.name for path in written if path.exists() and any(needle in path.read_text(encoding='utf-8', errors='replace') for needle in needles)]
        check('no service key, gateway token, provider key or password is in a log, a trace or a provider file',
              len(written) > 10 and not leaked, f'{len(written)} files, found {leaked}')
        for name, database in (('customer', DATABASE), ('control', CONTROL), ('runtime', RUNTIME)):
            found, table_count = timed(f'scan the {name} database', lambda database=database: tables_holding(database, needles))
            check(f'none of them is in any table of the {name} database', table_count > 0 and not found, f'{table_count} tables, found {found}')
        passed = True
    finally:
        if source is not None:
            quietly(source.close)
        if store_server is not None:
            quietly(store_server.shutdown)
            quietly(store_server.server_close)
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
        for reference in traces:
            (pack_worker.DIRECTORY / 'traces' / (reference + '.jsonl')).unlink(missing_ok=True)
        if keep and passed:
            (WORK / 'owner-password.txt').write_text(owner_password, encoding='utf-8')
            KEPT.write_text(json.dumps({'tenant': TENANT, 'database': DATABASE, 'control': CONTROL, 'runtime': RUNTIME, 'work': str(WORK),
                                        'login': 'e2e_store_manager', 'password_file': str(WORK / 'owner-password.txt')}, indent=2), encoding='utf-8')
            print(f'kept {DATABASE}; sign-in data in {KEPT}', flush=True)
        elif passed:
            drop_everything(plane, TENANT, DATABASE, CONTROL, RUNTIME, WORK)
        else:  # the logs say what happened, so the work folder stays; the databases go
            drop_everything(plane, TENANT, DATABASE, CONTROL, RUNTIME, WORK / 'nothing')
        OUT.write_text(json.dumps({'checks': results, 'timings_seconds': timings, 'numbers': numbers, 'tenant': TENANT},
                                  indent=2, default=str, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'ALL {len(results)} CHECKS PASSED' if passed and all(results.values()) else 'SOME CHECKS FAILED')


if __name__ == '__main__':
    main()
