"""Task 8.6 end-to-end check: the monitor service watches a customer's replenishment and nobody starts a worker.

What runs: the control plane on a scratch control database, one customer database created from a package that carries the
replenishment bundle, a real Odoo server that finds the customer by its host name, the model gateway as its own process with the
REAL provider (the key in .local/smb-os/i3/model.env), and the monitor service of this repository started from its command line
(`dev/smb_os/monitor_service.py`, cell mode, runs until it is stopped). No POS, no supplier and no message is involved: the
sales are stock adjustments made through the same stock model a POS order uses.

What it shows:
  1. the control plane lists the customer for a monitor service once its package carries the bundle and the account of the monitor;
  2. the service, started once, reads the monitor of the customer from the customer database and looks at it every pass;
  3. a shortage makes the monitor start a goal and the service lets the real model decide: a draft purchase and one owner request,
     nothing is confirmed (decision 1 of 2 real model calls);
  4. sales while the owner has not decided open no new decision and no new model run (D58);
  5. the owner declines: the goal fails, the line stays failed and the service starts nothing again by itself (D27);
  6. the owner reopens the line: the next pass starts the next goal and the real model decides again (decision 2 of 2);
  7. the owner approves, the purchase is confirmed, and a stock change afterwards opens no third decision (D58);
  8. the service ends and starts again: the lease is given back, a second service for the same customer is refused while
     another holder has the lease, the new service goes on without a new decision;
  9. a customer that is suspended is no longer listed and not served, and served again after it is resumed;
 10. no service key, gateway token, provider key or password is in a log, a trace or a table.

Usage (repo root): .venv-smb-agent/Scripts/python.exe docs/implementation/b2b-custom-package/stage8/e2e_monitor_service.py [--keep]
Needs: local PostgreSQL (54329), the template smb_os_tpl_core with the current addon code, free ports 8071 and 8191, the model key
file. It makes 2 real model calls. Everything it creates has a scratch name and is removed at the end (with --keep the customer
database stays and `--drop-kept` removes it later).
"""

import json
import os
import secrets as random_text
import shutil
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import psycopg
import requests

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / 'dev' / 'smb_os'), str(ROOT / 'custom_addons' / 'agentic_smb'), str(ROOT)]

import monitor_service  # noqa: E402
import tenant_runtime  # noqa: E402
from saas.application.dtos import (AcquireLeaseRequest, ModelUsageRequest, ProvisionPackageRequest, RegisterReplenishmentRequest,  # noqa: E402
                                   ReleaseLeaseRequest, TenantRequest)
from saas.domain.package import PackageSpec  # noqa: E402
from saas.infrastructure.composition import ControlPlane, ControlPlaneSettings  # noqa: E402

PY_AGENT = str(ROOT / '.venv-smb-agent' / 'Scripts' / 'python.exe')
PY_ODOO = str(ROOT / '.venv-smb' / 'Scripts' / 'python.exe')
CONNECTION = dict(host='127.0.0.1', port=54329, user='smb_os')
SUFFIX = uuid4().hex[:6]
CONTROL, RUNTIME = f'smb_os_ctl_ms_{SUFFIX}', f'smb_os_rt_ms_{SUFFIX}'
TENANT = f'ms{SUFFIX}'
DATABASE = f'smb_os_t_{TENANT}'
ODOO_PORT, GATEWAY_PORT = 8071, 8191
URL = f'http://{TENANT}.localhost:{ODOO_PORT}'
GATEWAY = f'http://127.0.0.1:{GATEWAY_PORT}'
WORK = ROOT / '.local' / 'smb-os' / 'e2e-monitor-service' / SUFFIX
KEPT = ROOT / '.local' / 'smb-os' / 'e2e-monitor-service' / 'kept.json'
HERE = Path(__file__).parent
OUT = HERE / 'result-e2e-monitor-service.json'
PRELUDE = ROOT / 'saas' / 'infrastructure' / 'odoo_scripts' / '_prelude.py'
MARKER = 'SAAS_RESULT:'
BUNDLES = ('platform.core', 'sales.orders', 'inventory.stock', 'purchase.orders', 'inventory.replenishment')
CODE = 'COFFEE-1KG'
WAIT_FOR_MODEL = 300
results, timings, numbers = {}, {}, {}
processes, files = [], []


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


def shell(action, payload, name=None):
    """Run shell_monitor_service.py inside `odoo-bin shell` of the customer database and return what it emitted."""
    name = name or action
    source = (f'PAYLOAD = {json.dumps(json.dumps(dict(payload, action=action)))}\n' + PRELUDE.read_text(encoding='utf-8') + '\n'
              + (HERE / 'shell_monitor_service.py').read_text(encoding='utf-8'))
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
    log = WORK / f'{name}.log'
    reports = []
    for line in log.read_text(encoding='utf-8', errors='replace').splitlines():
        if line.startswith('{"status"') and '"tenants"' in line:
            mine = [item for item in json.loads(line)['tenants'] if item['tenant_id'] == TENANT]
            reports.append(mine[0] if mine else None)  # None: a pass that did not list this customer
    return reports


def more_passes(name, count, what):
    """Wait until the service made `count` more passes; returns them."""
    before = len(passes(name))
    wait_until(lambda: len(passes(name)) >= before + count, 120, what)
    return passes(name)[before:before + count]


def tasks():
    return sql(DATABASE, 'SELECT public_id, status, reason, monitor_generation FROM smb_replenishment_task ORDER BY id')


def runs():
    return sql(DATABASE, 'SELECT public_id, status, execution_kind FROM smb_replenishment_run ORDER BY id')


def decided(count):
    """True once there are `count` runs and the last one is verified. A failed run ends the wait at once: the same facts start no new run."""
    rows = runs()
    if any(row[1] == 'failed' for row in rows):
        raise SystemExit(f'a run of the real model failed: {rows}')
    return len(rows) == count and rows[-1][1] == 'verified'


def approvals():
    return sql(DATABASE, 'SELECT public_id, status FROM smb_replenishment_approval ORDER BY id')


def purchases():
    return sql(DATABASE, 'SELECT name, state FROM purchase_order ORDER BY id')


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


def drop_everything(plane, tenant, database, control, runtime, work):
    quietly(plane.runtime_store.drop, tenant)
    quietly(plane.gateway_accounts.close, tenant)
    quietly(plane.secrets.delete_all, tenant)
    quietly(plane.databases.drop, database)
    for name in (control, runtime):
        quietly(sql, 'postgres', f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    shutil.rmtree(work, ignore_errors=True)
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
    spec = PackageSpec(TENANT, 1, BUNDLES)
    config = WORK / 'monitor-service.json'
    config.write_text(json.dumps({'cell': {'control_plane': {'control_database': CONTROL, 'gateway_url': GATEWAY,
                                                             'odoo_url_template': f'http://{{tenant_id}}.localhost:{ODOO_PORT}'}}}), encoding='utf-8')
    service_command = [PY_AGENT, '-X', 'utf8', str(ROOT / 'dev' / 'smb_os' / 'monitor_service.py'), '--config', str(config)]
    owner_password, passed = random_text.token_urlsafe(18), False
    try:
        registry.ensure_schema()
        plane.runtime_store.ensure_database()

        # ---- 1. the package, the customer database and the list of the control plane
        check('no customer is listed for a monitor service before one exists', plane.monitor_assignments.execute() == ())
        created = timed('provision the package', lambda: plane.provision_tenant.execute_package(ProvisionPackageRequest(f'e2e-{TENANT}', spec)))
        view = created.tenant
        check('the customer is active on revision 1 with the account of the monitor',
              created.created and (view.status, view.package_revision) == ('active', 1) and 'replenishment_worker' in view.service_roles, view.service_roles)
        check('the control plane lists the customer for a monitor service, with the lease name monitors and the monitor account only',
              [(item.tenant_id, item.workload, item.roles) for item in plane.monitor_assignments.execute()]
              == [(TENANT, 'monitors', ('replenishment_worker',))])

        # ---- the services: the model gateway with the real provider, one Odoo server
        gateway = start('gateway', [PY_AGENT, '-m', 'saas.infrastructure.cli', '--control-database', CONTROL, '--runtime-database', RUNTIME,
                                    'gateway', '--port', str(GATEWAY_PORT)])
        start('odoo', [PY_ODOO, str(ROOT / 'odoo-bin'), '-c', str(ROOT / '.local' / 'smb-os' / 'odoo.conf'), '-d', DATABASE,
                       '--db-filter', '^smb_os_t_%d$', '--http-port', str(ODOO_PORT), '--without-demo=true', '--logfile', str(WORK / 'odoo-server.log')])
        timed('wait for the Odoo server', lambda: wait_until(lambda: answers(URL + '/web/login'), 300, 'the Odoo server'))
        wait_until(lambda: gateway.poll() is None and answers(GATEWAY + '/healthz'), 60, 'the gateway')

        # ---- 2. the customer's people set up the store; the operator registers the product
        setup = shell('setup', {'owner_password': owner_password, 'products': [CODE]})
        check('the store has the account of the monitor as its member and the owner who made it, with 10 pieces of the product in stock',
              set(setup['members']) >= {'svc_replenishment_worker', 'e2e_store_owner'} and setup['onhand'] == 10, (setup['members'], setup['onhand']))
        registered = timed('register the replenishment', lambda: plane.register_replenishment.execute(RegisterReplenishmentRequest(
            tenant_id=TENANT, store_ref=setup['store_ref'], warehouse_code=setup['warehouse_code'], product_code=CODE, supplier_name='E2E 원두 납품',
            supplier_email='order@bean.example.invalid', unit_price_minor=15000, reorder_point=3, target_qty=12, budget_minor=200000,
            interval_seconds=5, max_tasks=100)))
        monitor_ref = registered.monitor_ref
        line_ref = sql(DATABASE, 'SELECT l.public_id FROM smb_replenishment_monitor_line l JOIN smb_replenishment_monitor m ON m.id = l.monitor_id '
                                 'WHERE m.public_id = %s', monitor_ref)[0][0]
        check('the registration made one monitor that is on, and there is no goal, run or purchase yet',
              registered.monitor_created and tasks() == [] and runs() == [] and purchases() == [], monitor_ref)

        # ---- 3. the service, started once, is all that runs
        service = start('service', [*service_command, '--interval', '5'])
        first = more_passes('service', 2, 'the first two passes')
        check('the first passes serve the customer and look at its monitor, and the stock is healthy so nothing starts',
              all(item and item['status'] == 'served' and item['monitors'] == [{'monitor_ref': monitor_ref, 'status': 'watched'}] for item in first)
              and tasks() == [] and runs() == [], first)
        scanned = sql(DATABASE, 'SELECT last_scan_at IS NOT NULL, epoch FROM smb_replenishment_monitor WHERE public_id = %s', monitor_ref)[0]
        check('the customer database records the looks of the monitor', scanned[0] and scanned[1] >= 2, scanned)
        holders = [lease.holder for lease in plane.leases.list_all() if lease.tenant_id == TENANT and lease.workload == 'monitors']
        # On Windows the program that is started is a launcher of the virtual environment, so the process of the service has another number.
        host = tenant_runtime.default_holder().rsplit('-', 1)[0]
        check('the lease of the monitors workload was taken by a process of this machine that is not this check',
              len(holders) == 1 and holders[0].rsplit('-', 1)[0] == host and holders[0] != tenant_runtime.default_holder(), (holders, host))

        # ---- 4. a shortage: the monitor starts a goal and the real model decides once
        shell('stock', {'delta': -8, 'product_code': CODE}, name='sale-1')
        wait_until(lambda: len(tasks()) == 1, 60, 'the goal of the monitor')
        wait_until(lambda: decided(1), WAIT_FOR_MODEL, 'the decision of the real model')
        first_run, first_task, first_approval = runs()[0], tasks()[0], approvals()
        check('the first goal was decided by the real model: one verified real run, one draft purchase and one open request, nothing confirmed',
              (first_run[2], first_task[1], first_task[2], first_task[3]) == ('real', 'waiting', 'approval_pending', 1)
              and len(runs()) == 1 and [item[1] for item in first_approval] == ['pending'] and [item[1] for item in purchases()] == ['draft'],
              (runs(), tasks(), approvals(), purchases()))
        check('the stock is the stock of the sale: nothing was received', shell('stock', {'delta': 0, 'product_code': CODE}, name='stock-read')['onhand'] == 2)

        # ---- 5. sales while the owner has not decided open no decision (D58)
        calls_before = model_calls()
        shell('stock', {'delta': -2, 'product_code': CODE}, name='sale-2')
        later = more_passes('service', 3, 'three passes after the sale')
        check('the passes after the sale look at the monitor, and no new model run and no model call was made while the owner had not decided',
              all(item and item['status'] == 'served' for item in later) and len(runs()) == 1 and model_calls() == calls_before,
              (runs(), calls_before, model_calls()))

        # ---- 6. the owner declines: the goal fails and nothing starts it again by itself (D27)
        declined = shell('decide', {'decision': 'decline', 'approval_ref': first_approval[0][0]}, name='decline')
        check('the owner declined: the request is declined and the draft purchase is cancelled',
              declined['ok'] and declined['status'] == 'declined' and declined['purchase_state'] == 'cancel', declined)
        more_passes('service', 3, 'three passes after the decline')
        check('the goal stays failed, no goal was started again by the service and no further run was made',
              [(item[1], item[3]) for item in tasks()] == [('failed', 1)] and len(runs()) == 1, tasks())

        # ---- 7. the owner reopens the line: the next goal starts and the real model decides again
        reopened = shell('reopen', {'line_ref': line_ref})
        check('the owner reopened the line', reopened['ok'] and reopened['current_task'] is None, reopened)
        wait_until(lambda: len(tasks()) == 2, 60, 'the next goal')
        wait_until(lambda: decided(2), WAIT_FOR_MODEL, 'the second decision of the real model')
        second_approval = approvals()[1]
        check('the next goal has generation 2, a real verified run, a new draft purchase and a new open request; the first goal stays failed',
              [(item[1], item[3]) for item in tasks()] == [('failed', 1), ('waiting', 2)] and runs()[1][2] == 'real' and second_approval[1] == 'pending'
              and [item[1] for item in purchases()] == ['cancel', 'draft'], (tasks(), runs(), approvals(), purchases()))

        # ---- 8. the owner approves; a stock change afterwards opens no third decision (D58)
        approved = shell('decide', {'decision': 'approve', 'approval_ref': second_approval[0]}, name='approve')
        check('the owner approved: the request is confirmed and the purchase is confirmed', approved['ok'] and approved['purchase_state'] == 'purchase', approved)
        calls_before = model_calls()
        shell('stock', {'delta': 1, 'product_code': CODE}, name='count')
        more_passes('service', 3, 'three passes after the approval')
        check('no third run and no model call followed the approval and the stock change', len(runs()) == 2 and model_calls() == calls_before,
              (runs(), calls_before, model_calls()))

        # ---- 9. the service ends and starts again
        service.terminate()  # on Windows this ends the process at once: a lease that was held at that moment is freed by its time, not by the service
        service.wait(timeout=60)

        def lease_is_free():
            mine = [lease for lease in plane.leases.list_all() if lease.tenant_id == TENANT and lease.workload == 'monitors']
            return mine and not any(lease.is_active(plane._clock.now()) for lease in mine)
        timed('wait until the lease of the ended service is free', lambda: wait_until(lease_is_free, 120, 'the lease of the ended service'))
        grant = plane.acquire_lease.execute(AcquireLeaseRequest(TENANT, 'monitors', 'another-service', 120))
        refused = subprocess.run([*service_command, '--once'], cwd=ROOT, capture_output=True, text=True, encoding='utf-8', timeout=300)
        reports = [json.loads(line) for line in refused.stdout.splitlines() if line.startswith('{"status"')]
        check('a second service for the customer is refused while another holder has the lease',
              refused.returncode == 0 and len(reports) == 1 and reports[0]['tenants'] == [{'tenant_id': TENANT, 'status': 'already_served', 'monitors': []}],
              (refused.returncode, refused.stdout[-400:]))
        plane.release_lease.execute(ReleaseLeaseRequest(TENANT, 'monitors', 'another-service', grant.epoch))
        service = start('service-again', [*service_command, '--interval', '5'])
        again = more_passes('service-again', 2, 'the first passes of the second service')
        check('the new service serves the customer again, looks at the same monitor and makes no new decision',
              all(item and item['status'] == 'served' and item['monitors'] == [{'monitor_ref': monitor_ref, 'status': 'watched'}] for item in again)
              and len(runs()) == 2 and len(tasks()) == 2, again)
        listed = subprocess.run([PY_AGENT, '-m', 'saas.infrastructure.cli', '--control-database', CONTROL, '--runtime-database', RUNTIME, 'monitor-assignments'],
                                cwd=ROOT, capture_output=True, text=True, encoding='utf-8', timeout=120)
        check('the command monitor-assignments prints the customer', listed.returncode == 0 and json.loads(listed.stdout)
              == [{'tenant_id': TENANT, 'workload': 'monitors', 'roles': ['replenishment_worker']}], listed.stdout[-300:] + listed.stderr[-300:])

        # ---- 10. a suspended customer is not served until it is resumed
        timed('suspend the customer', lambda: plane.suspend_tenant.execute(TenantRequest(TENANT)))
        check('a suspended customer is no longer listed', plane.monitor_assignments.execute() == ())
        left_out = more_passes('service-again', 3, 'three passes while the customer is suspended')
        check('the service passes without serving the suspended customer', left_out[-2:] == [None, None], left_out)
        timed('resume the customer', lambda: plane.resume_tenant.execute(TenantRequest(TENANT)))
        back = more_passes('service-again', 3, 'passes after the customer was resumed')
        check('the resumed customer is served again', any(item and item['status'] == 'served' and item['monitors'] for item in back), back)

        # ---- usage and secrets
        usage = plane.report_model_usage.execute(ModelUsageRequest(TENANT))
        numbers['model usage'] = {'calls': usage.calls, 'used_micro_usd': usage.used_micro_usd, 'held_micro_usd': usage.held_micro_usd,
                                  'limit_micro_usd': usage.monthly_limit_micro_usd}
        # A decision takes 3 turns of the model (read the stock, read the policy, decide), so two decisions are 6 calls.
        check('two decisions of the real model were used and nothing is on hold', 6 <= usage.calls <= 8 and 0 < usage.used_micro_usd <= usage.monthly_limit_micro_usd
              and usage.held_micro_usd == 0 and usage.rejected_calls == 0, numbers['model usage'])
        run_refs = [row[0] for row in runs()]
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            process.wait(timeout=60)
        for handle in files:
            handle.close()
        provider_key = (ROOT / '.local' / 'smb-os' / 'i3' / 'model.env').read_text(encoding='utf-8').split('=', 1)[1].strip()
        needles = [plane.secrets.get(TENANT, 'service/replenishment_worker').reveal(), plane.secrets.get(TENANT, 'gateway_token').reveal(), provider_key,
                   owner_password]
        written = [path for path in WORK.rglob('*') if path.is_file() and path.suffix in ('.log', '.jsonl', '.json')]
        written += sorted(monitor_service.DIRECTORY.glob('service.jsonl*'))
        written += [ROOT / '.local' / 'smb-os' / 'monitor' / 'traces' / (reference + '.jsonl') for reference in run_refs]
        leaked = [path.name for path in written if path.exists() and any(needle in path.read_text(encoding='utf-8', errors='replace') for needle in needles)]
        check('no service key, gateway token, provider key or password is in a log or a trace', len(written) > 6 and not leaked, f'{len(written)} files, found {leaked}')
        for name, database in (('customer', DATABASE), ('control', CONTROL), ('runtime', RUNTIME)):
            found, table_count = timed(f'scan the {name} database', lambda database=database: tables_holding(database, needles))
            check(f'none of them is in any table of the {name} database', table_count > 0 and not found, f'{table_count} tables, found {found}')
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
        if not passed:  # what the runs and their traces say is kept in the work folder before the databases and the traces go
            evidence = WORK / 'failure-evidence'
            evidence.mkdir(parents=True, exist_ok=True)
            try:
                rows = sql(DATABASE, "SELECT to_jsonb(r) - 'facts' FROM smb_replenishment_run r ORDER BY id")
                (evidence / 'runs.json').write_text(json.dumps([row[0] for row in rows], indent=2, default=str, ensure_ascii=False), encoding='utf-8')
            except Exception as error:
                (evidence / 'runs.json').write_text(f'not readable: {type(error).__name__}', encoding='utf-8')
            for reference in [row[0] for row in quietly_runs()]:
                trace = ROOT / '.local' / 'smb-os' / 'monitor' / 'traces' / (reference + '.jsonl')
                if trace.exists():
                    shutil.copyfile(trace, evidence / trace.name)
        for reference in [row[0] for row in quietly_runs()]:
            (ROOT / '.local' / 'smb-os' / 'monitor' / 'traces' / (reference + '.jsonl')).unlink(missing_ok=True)
        if keep and passed:
            KEPT.write_text(json.dumps({'tenant': TENANT, 'database': DATABASE, 'control': CONTROL, 'runtime': RUNTIME, 'work': str(WORK)}, indent=2), encoding='utf-8')
            print(f'kept {DATABASE}', flush=True)
        elif passed:
            drop_everything(plane, TENANT, DATABASE, CONTROL, RUNTIME, WORK)
        else:  # the logs say what happened, so the work folder stays; the databases go
            drop_everything(plane, TENANT, DATABASE, CONTROL, RUNTIME, WORK / 'nothing')
        OUT.write_text(json.dumps({'checks': results, 'timings_seconds': timings, 'numbers': numbers, 'tenant': TENANT},
                                  indent=2, default=str, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'ALL {len(results)} CHECKS PASSED' if passed and all(results.values()) else 'SOME CHECKS FAILED')


def quietly_runs():
    try:
        return runs()
    except Exception:
        return []


if __name__ == '__main__':
    main()
