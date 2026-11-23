"""Phase 4 end-to-end check: the tool packs of a plan, on a real tenant database and a real Odoo server.

What runs: the control plane on a scratch control database, one tenant cloned from smb_os_tpl_growth, the Odoo server of that
tenant, and the generic pack worker (dev/smb_os/pack_worker.py) in this process, talking to the real Odoo routes with the
tenant's service key and keeping its checkpoints in the tenant's own runtime schema. The model is an explicit fixture that
writes the note a correct model would write; no provider is called, so this proves the structure and not model quality.

What it shows: provisioning writes the pack list of the plan into the tenant database; a sales and settlement agent compiles and
runs on the generic runtime and ends with one draft and nothing else; a worker killed after its reads resumes from its
checkpoint without reading again; switching a pack off makes new compiles and new runs refuse while the finished run and its
draft stay; a plan change writes the pack list again, also when it was altered by hand.

Usage (repo root): .venv-smb-agent/Scripts/python.exe docs/implementation/saas-agent-platform/phase4/e2e_tool_packs.py
Needs: local PostgreSQL (54329), the upgraded template smb_os_tpl_growth, free port 8071. Everything it creates has a scratch
name and is removed at the end.
"""

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import psycopg
import requests
from langgraph.checkpoint.postgres import PostgresSaver

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / 'dev' / 'smb_os'), str(ROOT)]

import pack_worker  # noqa: E402
import tenant_runtime  # noqa: E402
from i2_worker import ControlClient  # noqa: E402
from saas.application.dtos import ChangeTenantPlanRequest, PlanToolPacksRequest, ProvisionTenantRequest  # noqa: E402
from saas.infrastructure.composition import ControlPlane, ControlPlaneSettings  # noqa: E402
from saas.infrastructure.postgres_tenant_database import PostgresTenantDatabase  # noqa: E402
from smb_runtime.tests.test_pack_worker import make_model, settlement_summary  # noqa: E402  (the explicit fixture model)

PY_AGENT = str(ROOT / '.venv-smb-agent' / 'Scripts' / 'python.exe')
PY_ODOO = str(ROOT / '.venv-smb' / 'Scripts' / 'python.exe')
CONNECTION = dict(host='127.0.0.1', port=54329, user='smb_os')
FILESTORE = ROOT / '.local' / 'smb-os' / 'odoo-data' / 'filestore'
SUFFIX = uuid4().hex[:6]
CONTROL, RUNTIME = f'smb_os_ctl_e2e4_{SUFFIX}', f'smb_os_rt_e2e4_{SUFFIX}'
TENANT = f'tpk{SUFFIX}'
DATABASE = f'smb_os_t_{TENANT}'
ODOO_PORT = 8071
WORK = ROOT / '.local' / 'smb-os' / 'e2e4' / SUFFIX
OUT = Path(__file__).with_name('result-e2e-tool-packs.json')
HERE = Path(__file__).parent
PRELUDE = ROOT / 'saas' / 'infrastructure' / 'odoo_scripts' / '_prelude.py'
MARKER = 'SAAS_RESULT:'
BOTH = ['inventory.replenishment', 'sales.settlement']
PLAN_PACKS = ['inventory.replenishment']
SETTING = 'agentic_smb.tool_packs'
# Tables that may grow when a pack run happens: the run, its model calls, its draft, its trace and the request records.
ALLOWED_TO_GROW = {'smb_pack_call', 'smb_tool_draft', 'smb_control_event', 'smb_control_request', 'smb_idempotency_record'}
results, timings, numbers = {}, {}, {}
processes = []


class Killed(BaseException):
    """The worker process dies at this point; nothing in the worker catches it."""


class RecordingClient(ControlClient):
    """The real client of the worker. It notes every route it calls and can die right before one."""

    def __init__(self, settings, die_before=None):
        super().__init__(settings)
        self.sent, self.die_before, self.lines = [], die_before, []

    def log(self, event, **values):
        self.lines.append((event, values))

    def request(self, namespace, reference, action, body=None, key=None, role='worker'):
        if self.die_before == (namespace, action):
            self.die_before = None
            raise Killed()
        self.sent.append((namespace, action))
        return super().request(namespace, reference, action, body, key, role)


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
    try:
        action(*arguments)
    except Exception as error:
        print(f'clean-up step {getattr(action, "__name__", action)} failed: {type(error).__name__}: {error}', flush=True)


def shell(script, payload, name):
    """Run one script inside `odoo-bin shell` of the tenant database and return the result line it printed."""
    source = (f'PAYLOAD = {json.dumps(json.dumps(payload))}\n' + PRELUDE.read_text(encoding='utf-8') + '\n'
              + (HERE / script).read_text(encoding='utf-8'))
    command = [PY_ODOO, '-X', 'utf8', str(ROOT / 'odoo-bin'), 'shell', '-c', str(ROOT / '.local' / 'smb-os' / 'odoo.conf'), '-d', DATABASE,
               '--db-filter', f'^{DATABASE}$', '--no-http', '--logfile', str(WORK / f'shell-{name}.log')]
    started = time.monotonic()
    with open(WORK / f'shell-{name}.stderr.log', 'ab') as stderr:
        completed = subprocess.run(command, input=source, text=True, encoding='utf-8', stdout=subprocess.PIPE, stderr=stderr, cwd=ROOT, timeout=900)
    timings[f'shell {name}'] = round(time.monotonic() - started, 1)
    lines = [line for line in completed.stdout.splitlines() if line.startswith(MARKER)]
    if completed.returncode or not lines:
        raise SystemExit(f'odoo shell {name} failed (exit {completed.returncode}); see {WORK / f"shell-{name}.stderr.log"}')
    return json.loads(lines[-1][len(MARKER):])


def wait_until(condition, seconds, what):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.5)
    raise SystemExit(f'timed out waiting for {what}')


def pack_setting():
    rows = sql(DATABASE, 'SELECT value FROM ir_config_parameter WHERE key = %s', SETTING)
    return json.loads(rows[0][0]) if rows else None


def counts():
    """Rows per table for the tables a business document or an outgoing message would land in, and for every smb_ table."""
    tables = [row[0] for row in sql(
        DATABASE, "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND (tablename LIKE ANY (%s) OR tablename IN ('mail_message', 'mail_mail'))",
        ['account\\_%', 'sale\\_%', 'purchase\\_%', 'stock\\_%', 'pos\\_%', 'payment\\_%', 'smb\\_%'])]
    return {table: sql(DATABASE, f'SELECT count(*) FROM "{table}"')[0][0] for table in sorted(tables)}


def run_pack_worker(run_ref, key, dsn, die_before=None):
    settings = {'url': f'http://{TENANT}.localhost:{ODOO_PORT}', 'worker_key': key}
    client = RecordingClient(settings, die_before)
    seen = []
    model = make_model(settlement_summary, seen)
    (WORK / 'traces').mkdir(exist_ok=True)
    with PostgresSaver.from_conn_string(dsn) as saver:
        saver.setup()
        outcome = pack_worker.execute_run(client, run_ref, saver=saver, model=model, execution_kind='stub', directory=WORK / 'traces')
    return outcome, client, seen


def main():
    tenant_runtime.resolve_localhost_names()
    WORK.mkdir(parents=True)
    plane = ControlPlane(ControlPlaneSettings(control_database=CONTROL, runtime_database=RUNTIME,
                                              odoo_url_template=f'http://{{tenant_id}}.localhost:{ODOO_PORT}'))
    databases = PostgresTenantDatabase(filestore_root=FILESTORE)
    passed = False
    try:
        plane.registry.ensure_schema()
        plane.runtime_store.ensure_database()

        # ---- the control plane
        shown = plane.show_plan_tool_packs.execute(PlanToolPacksRequest('growth', frozenset({'KR'})))
        check('the growth plan lists only product packs',
              list(shown.tool_packs) == PLAN_PACKS and not shown.always_on, (shown.tool_packs, shown.always_on))
        started = time.monotonic()
        created = plane.provision_tenant.execute(ProvisionTenantRequest(f'e2e4-{TENANT}', TENANT, 'growth'))
        timings['provision'] = round(time.monotonic() - started, 1)
        check('the tenant is active on the growth plan', created.created and created.tenant.status == 'active' and created.tenant.plan_name == 'growth')
        check('provisioning wrote the pack list of the plan into the tenant database', pack_setting() == PLAN_PACKS, pack_setting())
        plane._runner.install_modules(DATABASE, ('agentic_smb_lab',))
        sql(DATABASE, 'UPDATE ir_config_parameter SET value = %s WHERE key = %s', json.dumps(BOTH), SETTING)
        key = plane.secrets.get(TENANT, 'service/control_worker').reveal()
        dsn = plane.secrets.get(TENANT, 'runtime_dsn').reveal()

        # ---- a store, two POS connections, one compiled agent and two pending runs
        setup = shell('shell_setup.py', {'worker_login': 'svc_control_worker', 'scenarios': ['partial_refund', 'duplicate']}, 'setup')
        runs = [item['run_ref'] for item in setup['runs']]
        check('the sales and settlement agent compiled with the pack compiler and two runs are pending',
              setup['compiler_version'] == 'smb-pack-1' and [item['status'] for item in setup['runs']] == ['pending', 'pending'],
              {'compiler': setup['compiler_version'], 'hash': setup['artifact_hash'][:12]})

        # ---- the Odoo server of the tenant
        log = (WORK / 'odoo-server.stdout.log').open('w', encoding='utf-8')
        server = subprocess.Popen([PY_ODOO, str(ROOT / 'odoo-bin'), '-c', str(ROOT / '.local' / 'smb-os' / 'odoo.conf'), '-d', DATABASE,
                                   '--db-filter', f'^{DATABASE}$', '--http-port', str(ODOO_PORT), '--without-demo=true',
                                   '--logfile', str(WORK / 'odoo-server.log')], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, text=True)
        processes.append(server)

        def odoo_ready():
            try:
                return requests.get(f'http://{TENANT}.localhost:{ODOO_PORT}/web/login', timeout=5).status_code == 200
            except requests.RequestException:
                return False

        started = time.monotonic()
        wait_until(odoo_ready, 300, 'the Odoo server')
        timings['odoo start'] = round(time.monotonic() - started, 1)

        # ---- run A: the whole pack through the real routes
        before = counts()
        started = time.monotonic()
        outcome, client, seen = run_pack_worker(runs[0], key, dsn)
        timings['run A'] = round(time.monotonic() - started, 1)
        check('run A is verified through the generic pack worker', outcome['status'] == 'verified' and len(seen) == 1, outcome['status'])
        route_order = [(namespace.split('/')[1], action) for namespace, action in client.sent if action != 'event']
        check('the worker called the routes in the order of the compiled graph',
              route_order == [('runs', 'begin'), ('runs', 'tool'), ('runs', 'tool'), ('runs', 'reserve'), ('calls', 'settle'), ('runs', 'draft'),
                              ('runs', 'evaluate'), ('runs', 'read'), ('runs', 'finish')], route_order)

        # ---- run B: the worker dies right before the model call is reserved, then resumes from its checkpoint
        try:
            run_pack_worker(runs[1], key, dsn, die_before=('packs/runs', 'reserve'))
            check('the worker of run B was killed before reserving a model call', False, 'it was not killed')
        except Killed:
            pass
        status_after_kill = sql(DATABASE, 'SELECT status FROM smb_pack_run WHERE public_id = %s', runs[1])[0][0]
        check('the killed run is still running and holds no model call', status_after_kill == 'running'
              and sql(DATABASE, 'SELECT count(*) FROM smb_pack_call WHERE run_id = (SELECT id FROM smb_pack_run WHERE public_id = %s)', runs[1])[0][0] == 0,
              status_after_kill)
        outcome_b, client_b, seen_b = run_pack_worker(runs[1], key, dsn)
        reads_again = [action for _namespace, action in client_b.sent if action == 'tool']
        check('run B resumed from its checkpoint, read nothing again and is verified',
              outcome_b['status'] == 'verified' and not reads_again and len(seen_b) == 1, (outcome_b['status'], len(reads_again)))
        checkpoints = {ref: sql(RUNTIME, f'SELECT count(*) FROM rt_{TENANT}.checkpoints WHERE thread_id = %s', ref)[0][0] for ref in runs}
        check('both runs left checkpoints in the runtime schema of the tenant', all(count > 0 for count in checkpoints.values()), checkpoints)

        # ---- what the two runs left in the database
        after = counts()
        changed = {table for table in after if after[table] != before.get(table)}
        check('only pack tables grew, and no order, entry, stock move, payment or message was created',
              changed <= ALLOWED_TO_GROW and not [t for t in changed if not t.startswith('smb_')], sorted(changed))
        numbers['rows_added'] = {table: after[table] - before.get(table, 0) for table in sorted(changed)}
        for ref in runs:
            row = sql(DATABASE, 'SELECT status, facts_hash IS NOT NULL, draft_id IS NOT NULL FROM smb_pack_run WHERE public_id = %s', ref)[0]
            drafts = sql(DATABASE, 'SELECT status, count(*) FROM smb_tool_draft WHERE run_id = (SELECT id FROM smb_pack_run WHERE public_id = %s) GROUP BY status', ref)
            calls = sql(DATABASE, 'SELECT status, input_tokens, output_tokens FROM smb_pack_call WHERE run_id = (SELECT id FROM smb_pack_run WHERE public_id = %s)', ref)
            kinds = dict(sql(DATABASE, "SELECT kind, count(*) FROM smb_control_event WHERE payload->>'run_ref' = %s GROUP BY kind", ref))
            check(f'run {runs.index(ref) + 1}: verified, one draft in status draft, one settled model call, trace kept',
                  row == ('verified', True, True) and drafts == [('draft', 1)] and calls == [('settled', 200, 80)]
                  and kinds.get('pack.model.input') == 1 and kinds.get('pack.model.output') == 1 and kinds.get('pack.draft.created') == 1
                  and kinds.get('pack.finished') == 1, {'drafts': drafts, 'calls': calls, 'events': sum(kinds.values())})
        draft_payload = sql(DATABASE, 'SELECT payload FROM smb_tool_draft ORDER BY id LIMIT 1')[0][0]
        numbers['first_draft'] = draft_payload
        server.terminate()
        server.wait(timeout=60)

        # ---- switching packs off: new work is refused, finished work stays
        gate = shell('shell_pack_gate.py', {
            'version_ref': setup['version_ref'], 'connection_ref': setup['runs'][0]['connection_ref'], 'finished_run_ref': runs[0],
            'states': [{'label': 'both on', 'text': None}, {'label': 'only inventory', 'text': json.dumps(['inventory.replenishment'])},
                       {'label': 'only sales', 'text': json.dumps(['sales.settlement'])}, {'label': 'none listed', 'text': '[]'},
                       {'label': 'unreadable setting', 'text': '{not json'}]}, 'gate')
        states = gate['states']
        numbers['gate'] = states
        check('with both packs listed, the sales agent compiles and a run can start',
              states['both on']['enabled'] == ['core.synthetic', *BOTH] and states['both on']['compile'] == states['both on']['new_run'] == 'accepted', states['both on'])
        check('with only the inventory pack listed, the sales agent can neither compile nor start',
              states['only inventory']['compile'] == states['only inventory']['new_run'] == 'tool_pack_not_enabled'
              and states['only inventory']['require_inventory'] == 'accepted', states['only inventory'])
        check('with only the sales pack listed, the inventory pack is refused and the sales agent works',
              states['only sales']['require_inventory'] == 'tool_pack_not_enabled' and states['only sales']['compile'] == 'accepted', states['only sales'])
        check('with an empty list only the always-on pack stays, and the finished run and its version stay readable',
              states['none listed']['enabled'] == ['core.synthetic'] and states['none listed']['compile'] == 'tool_pack_not_enabled'
              and states['none listed']['require_core'] == 'accepted' and states['none listed']['finished_run_status'] == 'verified'
              and states['none listed']['version_still_there'] is True, states['none listed'])
        check('an unreadable setting stops new work with its own error instead of turning everything on',
              states['unreadable setting'].get('setting_error') == 'tool_pack_setting_invalid'
              and states['unreadable setting']['compile'] == 'tool_pack_setting_invalid', states['unreadable setting'])
        check('the check put the setting back', gate['setting_now'] == gate['original'] and pack_setting() == BOTH, gate['setting_now'])
        check('the drafts of the finished runs are still there after the packs were switched off',
              sql(DATABASE, "SELECT count(*) FROM smb_tool_draft WHERE status = 'draft'")[0][0] == 2)

        # ---- a plan change writes the list again, also when it was altered by hand
        sql(DATABASE, 'UPDATE ir_config_parameter SET value = %s WHERE key = %s', '[]', SETTING)
        check('the list was altered by hand', pack_setting() == [])
        started = time.monotonic()
        down = plane.change_plan.execute(ChangeTenantPlanRequest(TENANT, 'starter'))
        timings['change plan to starter'] = round(time.monotonic() - started, 1)
        check('moving down to starter locks modules and writes the pack list of starter', down.plan_name == 'starter' and len(down.locked_modules) > 0
              and pack_setting() == PLAN_PACKS, (len(down.locked_modules), pack_setting()))
        up = plane.change_plan.execute(ChangeTenantPlanRequest(TENANT, 'growth'))
        check('moving back to growth keeps the lab outside the plan', up.plan_name == 'growth'
              and set(up.locked_modules) <= {'agentic_smb_lab'}
              and pack_setting() == PLAN_PACKS, (up.locked_modules, pack_setting()))
        final = shell('shell_pack_gate.py', {
            'version_ref': setup['version_ref'], 'connection_ref': setup['runs'][0]['connection_ref'], 'finished_run_ref': runs[0],
            'states': [{'label': 'after the plan changes', 'text': None}]}, 'gate-final')['states']['after the plan changes']
        check('after the plan changes the lab settlement agent cannot start', final['compile'] == final['new_run'] == 'tool_pack_not_enabled', final)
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
        quietly(plane.runtime_store.drop, TENANT)
        quietly(databases.drop, DATABASE)
        quietly(plane.secrets.delete_all, TENANT)
        for database in (CONTROL, RUNTIME):
            quietly(sql, 'postgres', f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
        if passed:
            shutil.rmtree(WORK, ignore_errors=True)
        for path in (ROOT / '.local' / 'smb-os' / 'tenants').glob(f'smb_os_t_*{SUFFIX}*'):
            path.unlink(missing_ok=True)
        OUT.write_text(json.dumps({'checks': results, 'timings_seconds': timings, 'numbers': numbers, 'tenant': TENANT},
                                  indent=2, default=str, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'ALL {len(results)} CHECKS PASSED' if results and all(results.values()) else 'SOME CHECKS FAILED')


if __name__ == '__main__':
    main()
