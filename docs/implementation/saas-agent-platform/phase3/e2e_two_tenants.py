"""Phase 3 end-to-end check: two tenants served at the same time by separate worker processes, on real databases.

What runs: the control plane on a scratch control database, two tenants cloned from smb_os_tpl_starter, ONE Odoo server that
tells the tenants apart by their host name (<tenant>.localhost, database filter ^smb_os_t_%d$), the model gateway as its own
process with a stand-in for the provider (no real provider is called), and two probe workers, one per tenant, that run
together. Midway the control plane suspends the first tenant.

What it shows: both workers hold a lease at the same time and work; neither can use its key on the other tenant's Odoo or
its runtime login on the other tenant's schema; a tenant over its model budget is refused while the other keeps going; the
gateway ledger counts each tenant's calls separately; the provider key reaches only the provider and no secret is found in
any tenant database, log or recorded provider request; the suspended tenant's worker stops, the other one does not.

Usage (repo root): .venv-smb-agent/Scripts/python.exe docs/implementation/saas-agent-platform/phase3/e2e_two_tenants.py
Needs: local PostgreSQL (54329), the template smb_os_tpl_starter, free ports 8070, 8071 and 8191. About 10 minutes.
Everything it creates has a scratch name and is removed at the end.
"""

import json
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
import requests

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / 'dev' / 'smb_os'), str(ROOT)]

import tenant_runtime  # noqa: E402
from saas.application.dtos import ChangeModelBudgetRequest, ModelUsageRequest, ProvisionTenantRequest, TenantRequest  # noqa: E402
from saas.infrastructure.composition import ControlPlane, ControlPlaneSettings  # noqa: E402
from saas.infrastructure.postgres_tenant_database import PostgresTenantDatabase  # noqa: E402
from saas.tests.fake_upstream import FakeUpstream  # noqa: E402

PY_AGENT = str(ROOT / '.venv-smb-agent' / 'Scripts' / 'python.exe')
PY_ODOO = str(ROOT / '.venv-smb' / 'Scripts' / 'python.exe')
CONNECTION = dict(host='127.0.0.1', port=54329, user='smb_os')
FILESTORE = ROOT / '.local' / 'smb-os' / 'odoo-data' / 'filestore'
SUFFIX = uuid4().hex[:6]
CONTROL, RUNTIME = f'smb_os_ctl_e2e3_{SUFFIX}', f'smb_os_rt_e2e3_{SUFFIX}'
A, B = f'tna{SUFFIX}', f'tnb{SUFFIX}'
ODOO_PORT, GATEWAY_PORT = 8071, 8191
PROVIDER_KEY = f'sk-E2E-PROVIDER-CANARY-{uuid4().hex}'
WORK = ROOT / '.local' / 'smb-os' / 'e2e3' / SUFFIX
OUT = Path(__file__).with_name('result-e2e-two-tenants.json')
SECONDS, TTL, B_BUDGET = 60, 6, 100
results, timings, numbers = {}, {}, {}
processes = []


def check(name, condition, detail=''):
    results[name] = bool(condition)
    print(('PASS ' if condition else 'FAIL ') + name + (f'  [{detail}]' if detail != '' else ''), flush=True)
    if not condition:
        raise SystemExit(f'check failed: {name} {detail}')


def sql(database, statement, *params):
    with psycopg.connect(dbname=database, autocommit=True, **CONNECTION) as connection:
        cursor = connection.execute(statement, params)
        return cursor.fetchall() if cursor.description else []


def quietly(action, *arguments):
    """Clean-up must not hide the failure that made it necessary."""
    try:
        action(*arguments)
    except Exception as error:
        print(f'clean-up step {getattr(action, "__name__", action)} failed: {type(error).__name__}: {error}', flush=True)


def start(name, command, **options):
    log = (WORK / f'{name}.log').open('w', encoding='utf-8')
    process = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, text=True, **options)
    processes.append(process)
    return process


def wait_until(condition, seconds, what):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.5)
    raise SystemExit(f'timed out waiting for {what}')


def odoo_call(host, key):
    """One read of a goal that does not exist: ('authenticated', '') when Odoo accepted the key, else ('refused', how)."""
    try:
        response = requests.post(f'http://{host}.localhost:{ODOO_PORT}/smb/v1/runtime/goals/{uuid4()}/read', timeout=30,
                                 json={'jsonrpc': '2.0', 'method': 'call', 'params': {}, 'id': '1'},
                                 headers={'Authorization': 'Bearer ' + key, 'Idempotency-Key': str(uuid4())})
        packet = response.json()
    except requests.RequestException as error:
        return 'refused', 'transport:' + type(error).__name__
    except ValueError:
        return 'refused', f'http:{response.status_code} without JSON'
    result = packet.get('result') or {}
    if (result.get('error') or {}).get('code') == 'not_found':
        return 'authenticated', ''
    return 'refused', f'http:{response.status_code}' + (' rpc-error' if 'error' in packet else '')


def summary_of(name):
    for line in (WORK / f'{name}.log').read_text(encoding='utf-8').splitlines():
        if line.startswith('{') and '"probe.summary"' in line:
            return json.loads(line)
    return None


def like_literal(text):
    """The text with the LIKE wildcards escaped, so a secret containing '_' or '%' matches only itself."""
    backslash = chr(92)
    return text.replace(backslash, backslash * 2).replace('%', backslash + '%').replace('_', backslash + '_')


def scan_database(database, needles):
    """Names of tables in which any row, written as text, contains one of the needles."""
    found = []
    patterns = ['%' + like_literal(needle) + '%' for needle in needles]
    with psycopg.connect(dbname=database, autocommit=True, **CONNECTION) as connection:
        tables = [row[0] for row in connection.execute(
            "SELECT quote_ident(schemaname) || '.' || quote_ident(tablename) FROM pg_tables "
            "WHERE schemaname NOT IN ('pg_catalog', 'information_schema')").fetchall()]
        for table in tables:
            if connection.execute(f'SELECT 1 FROM {table} AS t WHERE t::text LIKE ANY (%s) LIMIT 1', [patterns]).fetchone():
                found.append(table)
    return found, len(tables)


def scan_files(paths, needles):
    hits = []
    for path in paths:
        text = path.read_text(encoding='utf-8', errors='replace')
        hits += [path.name for needle in needles if needle in text]
    return hits


def main():
    tenant_runtime.resolve_localhost_names()
    WORK.mkdir(parents=True)
    key_file = WORK / 'model.env'
    key_file.write_text(f'OPENAI_API_KEY={PROVIDER_KEY}\n', encoding='utf-8')
    upstream = FakeUpstream()
    upstream.__enter__()
    settings = ControlPlaneSettings(
        control_database=CONTROL, runtime_database=RUNTIME, odoo_url_template=f'http://{{tenant_id}}.localhost:{ODOO_PORT}',
        gateway_url=f'http://127.0.0.1:{GATEWAY_PORT}', model_provider_url=upstream.base_url, model_key_file=key_file)
    plane = ControlPlane(settings)
    databases = PostgresTenantDatabase(filestore_root=FILESTORE)
    db = {A: f'smb_os_t_{A}', B: f'smb_os_t_{B}'}
    try:
        plane.registry.ensure_schema()
        plane.runtime_store.ensure_database()
        for tenant in (A, B):
            started = time.monotonic()
            created = plane.provision_tenant.execute(ProvisionTenantRequest(f'e2e3-{tenant}', tenant, 'starter'))
            timings[f'provision {tenant}'] = round(time.monotonic() - started, 1)
            check(f'{tenant} is active with a runtime store and a gateway account', created.created and created.tenant.status == 'active'
                  and plane.secrets.get(tenant, 'runtime_dsn') is not None and plane.secrets.get(tenant, 'gateway_token') is not None,
                  sorted(plane.secrets.get(tenant, name) is not None and name for name in ('runtime_dsn', 'gateway_token')))
        plane.change_model_budget.execute(ChangeModelBudgetRequest(B, B_BUDGET))

        # ---- the shared services: one Odoo server for both tenants, the gateway as its own process
        start('gateway', [PY_AGENT, '-m', 'saas.infrastructure.cli', '--control-database', CONTROL, '--runtime-database', RUNTIME,
                          'gateway', '--port', str(GATEWAY_PORT), '--provider-url', upstream.base_url, '--key-file', str(key_file)])
        started = time.monotonic()
        start('odoo', [PY_ODOO, str(ROOT / 'odoo-bin'), '-c', str(ROOT / '.local' / 'smb-os' / 'odoo.conf'), '-d', ','.join(db.values()),
                       '--db-filter', '^smb_os_t_%d$', '--http-port', str(ODOO_PORT), '--without-demo=true',
                       '--logfile', str(WORK / 'odoo-server.log')])

        def odoo_ready():
            try:
                return requests.get(f'http://{A}.localhost:{ODOO_PORT}/web/login', timeout=5).status_code == 200
            except requests.RequestException:
                return False

        wait_until(odoo_ready, 240, 'the Odoo server')
        timings['odoo start'] = round(time.monotonic() - started, 1)
        def gateway_ready():
            try:
                return processes[0].poll() is None and requests.get(f'http://127.0.0.1:{GATEWAY_PORT}/healthz', timeout=3).ok
            except requests.RequestException:
                return False

        wait_until(gateway_ready, 60, 'the gateway')

        # ---- one Odoo server, two tenants: a key opens only its own tenant
        keys = {tenant: plane.secrets.get(tenant, 'service/control_worker').reveal() for tenant in (A, B)}
        answers = {(key_of, host): odoo_call(host, keys[key_of]) for key_of in (A, B) for host in (A, B)}
        matrix = {pair: answer[0] for pair, answer in answers.items()}
        letter = {A: 'A', B: 'B'}
        numbers['refusal_kinds_seen_by_a_client'] = {f'key of {letter[pair[0]]} on tenant {letter[pair[1]]}': answer[1]
                                                     for pair, answer in answers.items() if answer[0] == 'refused'}
        check('each key opens its own tenant on the shared server', matrix[(A, A)] == matrix[(B, B)] == 'authenticated', matrix)
        check('neither key opens the other tenant', matrix[(A, B)] == matrix[(B, A)] == 'refused', matrix)

        # ---- two workers at the same time
        probes = {}
        for tenant, other in ((A, B), (B, A)):
            probes[tenant] = start(f'probe-{tenant}', [PY_AGENT, str(Path(__file__).with_name('probe_worker.py')), '--tenant', tenant,
                                   '--other', other, '--control-database', CONTROL, '--seconds', str(SECONDS), '--ttl', str(TTL),
                                   '--odoo-port', str(ODOO_PORT), '--gateway-port', str(GATEWAY_PORT)])
        for tenant in (A, B):
            wait_until(lambda t=tenant: '"probe.started"' in (WORK / f'probe-{t}.log').read_text(encoding='utf-8'), 120, f'the worker of {tenant}')
        time.sleep(10)
        leases = {lease.tenant_id: lease for lease in plane.leases.list_all()}
        check('both workers hold a lease at the same moment', set(leases) == {A, B} and leases[A].holder != leases[B].holder
              and all(lease.is_active(datetime.now(timezone.utc)) for lease in leases.values()),
              {tenant: (lease.holder, lease.epoch) for tenant, lease in leases.items()})
        check('both workers are still running', all(process.poll() is None for process in probes.values()))

        # ---- the control plane takes the first tenant out of service while both work
        suspended_at = time.monotonic()
        plane.suspend_tenant.execute(TenantRequest(A))
        timings['suspend A'] = round(time.monotonic() - suspended_at, 1)
        wait_until(lambda: probes[A].poll() is not None, 60, 'the worker of the suspended tenant to stop')
        stopped_after = round(time.monotonic() - suspended_at, 1)
        check('the suspended tenant\'s worker stops by itself', probes[A].poll() == 0 and (summary_of(f'probe-{A}') or {}).get('lease_lost') is True,
              f'{stopped_after}s after the suspension was requested')
        check('the other tenant\'s worker keeps running', probes[B].poll() is None)
        wait_until(lambda: probes[B].poll() is not None, SECONDS + 60, 'the worker of the second tenant to finish')
        a, b = summary_of(f'probe-{A}'), summary_of(f'probe-{B}')
        numbers.update(summary_a=a, summary_b=b, stopped_after_seconds=stopped_after)
        check('the second tenant\'s worker ran to the end without losing its lease', b and b['lease_lost'] is False and b['seconds'] >= SECONDS - 1,
              b and b['seconds'])

        # ---- isolation seen by the workers themselves
        check('neither worker could use its key on the other tenant', a.get('cross_odoo_authenticated', 0) == 0 == b.get('cross_odoo_authenticated', 0)
              and a.get('cross_odoo_refused', 0) >= 2 and b.get('cross_odoo_refused', 0) >= 2,
              (a.get('cross_odoo_refused'), b.get('cross_odoo_refused')))
        check('neither worker could read the other tenant\'s runtime schema', a.get('runtime_cross_read', 0) == 0 == b.get('runtime_cross_read', 0)
              and a.get('runtime_cross_denied', 0) >= 1 and b.get('runtime_cross_denied', 0) >= 1,
              (a.get('runtime_cross_denied'), b.get('runtime_cross_denied')))
        check('both workers did real work in their own tenant', a.get('odoo_authenticated', 0) >= 2 and b.get('odoo_authenticated', 0) >= 10
              and a.get('runtime_written', 0) >= 2 and b.get('runtime_written', 0) >= 10, (a.get('odoo_authenticated'), b.get('odoo_authenticated')))

        # ---- the model budget
        model_ok_b, over_budget_b = b.get('model_ok', 0), b.get('model_budget', 0)
        check('the tenant over its budget was refused while the other tenant was not', over_budget_b >= 1 and model_ok_b >= 1 and a.get('model_budget', 0) == 0
              and a.get('model_ok', 0) >= 2, {'A ok': a.get('model_ok'), 'B ok': model_ok_b, 'B refused': over_budget_b})
        usage = {tenant: plane.report_model_usage.execute(ModelUsageRequest(tenant)) for tenant in (A, B)}
        numbers['usage'] = {tenant: vars(view) for tenant, view in usage.items()}
        check('the over-budget tenant never went past its limit', usage[B].used_micro_usd + usage[B].held_micro_usd <= B_BUDGET
              and usage[B].rejected_calls == over_budget_b, (usage[B].used_micro_usd, usage[B].held_micro_usd, B_BUDGET))
        ledger = {tenant: dict(sql(CONTROL, 'SELECT status, count(*) FROM model_calls WHERE tenant_id = %s GROUP BY status', tenant)) for tenant in (A, B)}
        numbers['ledger'] = ledger
        check('the ledger counts each tenant\'s calls separately and they match what the workers saw',
              ledger[A].get('settled', 0) == a.get('model_ok', 0) and ledger[B].get('settled', 0) == model_ok_b, ledger)
        check('the provider received exactly the calls the ledger settled', len(upstream.requests) == sum(row.get('settled', 0) for row in ledger.values()),
              len(upstream.requests))
        tokens = {tenant: plane.secrets.get(tenant, 'gateway_token').reveal() for tenant in (A, B)}
        check('every provider request carried the gateway\'s own key and none a tenant token',
              all(headers.get('Authorization') == f'Bearer {PROVIDER_KEY}' for _, headers, _ in upstream.requests)
              and not any(token in repr(upstream.requests) for token in tokens.values()), len(upstream.requests))
        refused = requests.post(f'http://127.0.0.1:{GATEWAY_PORT}/v1/responses', json={'model': 'gpt-6-luna', 'input': 'x'}, timeout=10,
                                headers={'Authorization': 'Bearer ' + tokens[A]})
        check('the suspended tenant\'s token is refused by the gateway', refused.status_code == 403, refused.status_code)

        # ---- the runtime stores, seen from outside
        rows = {tenant: sql(RUNTIME, f'SELECT DISTINCT tenant FROM rt_{tenant}.probe') for tenant in (A, B)}
        check('each runtime schema holds rows of its own tenant only', rows[A] == [(A,)] and rows[B] == [(B,)], rows)
        with psycopg.connect(plane.secrets.get(A, 'runtime_dsn').reveal(), connect_timeout=5) as own:
            try:
                own.execute(f'SELECT 1 FROM rt_{B}.probe')
                denied = False
            except psycopg.errors.InsufficientPrivilege:
                denied = True
        check('a runtime login cannot read the other tenant\'s schema', denied)

        # ---- no secret anywhere it does not belong
        needles = {'provider key': PROVIDER_KEY, 'token A': tokens[A], 'token B': tokens[B], 'service key A': keys[A], 'service key B': keys[B]}
        for tenant in (A, B):
            dsn = plane.secrets.get(tenant, 'runtime_dsn').reveal()
            needles[f'runtime password {tenant}'] = urlsplit(dsn).password
            needles[f'admin password {tenant}'] = plane.secrets.get(tenant, 'admin_password').reveal()
        scanned = {}
        for name, database in {'tenant A': db[A], 'tenant B': db[B], 'control': CONTROL, 'runtime': RUNTIME}.items():
            found, table_count = scan_database(database, list(needles.values()))
            scanned[name] = table_count
            check(f'no secret in any table of the {name} database', not found, f'{table_count} tables, found {found}')
        files = sorted(WORK.glob('*.log')) + sorted((ROOT / '.local' / 'smb-os' / 'tenants').glob(f'smb_os_t_*{SUFFIX}*'))
        hits = scan_files(files, list(needles.values()))
        check('no secret in any log of the gateway, the Odoo server, the workers or the provisioning', not hits, f'{len(files)} files, found {hits}')
        numbers['scanned_tables'] = scanned
        numbers['scanned_files'] = len(files)
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
        upstream.__exit__()
        for tenant in (A, B):
            quietly(plane.runtime_store.drop, tenant)
            quietly(databases.drop, db[tenant])
            quietly(plane.secrets.delete_all, tenant)
        for database in (CONTROL, RUNTIME):
            quietly(sql, 'postgres', f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
        shutil.rmtree(WORK, ignore_errors=True)
        for path in (ROOT / '.local' / 'smb-os' / 'tenants').glob(f'smb_os_t_*{SUFFIX}*'):
            path.unlink(missing_ok=True)
        OUT.write_text(json.dumps({'checks': results, 'timings_seconds': timings, 'numbers': numbers, 'tenants': [A, B],
                                   'probe_seconds': SECONDS, 'lease_ttl_seconds': TTL, 'budget_of_second_tenant_micro_usd': B_BUDGET},
                                  indent=2, default=str, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'ALL {len(results)} CHECKS PASSED' if all(results.values()) else 'SOME CHECKS FAILED')


if __name__ == '__main__':
    main()
