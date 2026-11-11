"""Stage 5 isolation experiment (task 5.2): what a customer module does to the other customers of a shared Odoo process.

What runs: the control plane on a scratch control database makes two customer databases (`smb_os_t_isoone`,
`smb_os_t_isotwo`) from a package that holds the bundle `platform.core` only. Then ONE real Odoo server process serves both
(`--db-filter '^smb_os_t_iso(one|two)$'`, port 8073) and the example customer modules of `stage5/modules` are installed in
the database of `isoone` only. Everything is observed through the routes of the server (`/jsonrpc`, `/isoone/ping`); the
database of the server is chosen with the request header `X-Odoo-Database` (odoo/http/router.py, `_set_session_and_dbname`:
without a session cookie and with more than one database that matches the filter, the header picks it). No real store,
payment, message or model call is involved.

Two modules, two questions:
  customer_isoone_extras  extends only: a model, a field of res.partner, a menu, a route, tests. Is it visible to `isotwo`?
  customer_isoone_patch   replaces `odoo.tools.float_round` for the whole process when it is imported. Does `isotwo` notice?
The patch is observed through `res.currency.round`, which looks the function up as `tools.float_round` on each call. The same
value is read in a server that serves `isotwo` alone (the effect must come from sharing the process), and in a server that
starts with `isotwo` only and meets `isoone` later (when does the effect begin).

What it records: `checks` are about the experiment itself (a positive control must show the module where it is installed,
the baseline must be the plain Odoo result, and so on) and every one of them must pass. `findings` are the answers: for each
observation whether the other customer can see the effect. A finding that confirms the hypothesis (the patch reaches the
other customer) is a confirmed fact, not a failure.

Usage (repo root): .venv-smb-agent/Scripts/python.exe docs/implementation/b2b-custom-package/stage5/e2e_isolation.py
       [--setup-only] (make the control databases and the two customers, keep them, stop)  [--drop-kept] (remove what was kept)
Needs: local PostgreSQL (54329), the template smb_os_tpl_core with the current addon code, a free port 8073. Everything it
creates has a scratch name and is removed at the end. The Odoo settings file it uses is made inside the scratch folder (it
holds the database password of the development settings, so it is not kept in the repository) and is removed at the end.
"""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from uuid import uuid4

import psycopg
import requests

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path[:0] = [str(ROOT)]

from saas.application.dtos import ProvisionPackageRequest  # noqa: E402
from saas.domain.fingerprint import DataFingerprint  # noqa: E402
from saas.domain.package import PackageSpec  # noqa: E402
from saas.infrastructure.composition import KEY_FILE_VARIABLE, ControlPlane, ControlPlaneSettings  # noqa: E402

PY_AGENT = str(ROOT / '.venv-smb-agent' / 'Scripts' / 'python.exe')
PY_ODOO = str(ROOT / '.venv-smb' / 'Scripts' / 'python.exe')
CONNECTION = dict(host='127.0.0.1', port=54329, user='smb_os')
KEPT = ROOT / '.local' / 'smb-os' / 'e2e-isolation' / 'kept.json'


def _suffix():
    if os.environ.get('ISO_SUFFIX'):
        return os.environ['ISO_SUFFIX']
    if '--drop-kept' in sys.argv and KEPT.exists():
        return json.loads(KEPT.read_text(encoding='utf-8'))['suffix']
    return uuid4().hex[:6]


SUFFIX = _suffix()
CONTROL, RUNTIME = f'smb_os_ctl_iso_{SUFFIX}', f'smb_os_rt_iso_{SUFFIX}'
ONE, TWO = 'isoone', 'isotwo'
DATABASE = {ONE: f'smb_os_t_{ONE}', TWO: f'smb_os_t_{TWO}'}
PORT = 8073
BASE = f'http://127.0.0.1:{PORT}'
BOTH_FILTER = '^smb_os_t_iso(one|two)$'
ADDONS = Path(__file__).parent / 'modules'  # outside every addons path of the deployment: the patch module changes the whole process
EXTRAS, PATCH = 'customer_isoone_extras', 'customer_isoone_patch'
MENU_NAME = 'Isoone notes'
WORK = ROOT / '.local' / 'smb-os' / 'e2e-isolation' / SUFFIX
CONF = WORK / 'odoo-isolation.conf'
OUT = HERE / 'result-e2e-isolation.json'
SAMPLES = {'USD': [1.234, 2.675, 1234.5678], 'KRW': [1234.5]}
OFFSET = 1.0  # what customer_isoone_patch adds to every rounded value
LOGIN_TABLES = ('res_users_log',)  # what a sign-in writes; the only change a read-only observation may leave in a database
results, timings, numbers, findings = {}, {}, {}, []
servers = []


def check(name, condition, detail=''):
    results[name] = bool(condition)
    print(('PASS ' if condition else 'FAIL ') + name + (f'  [{detail}]' if detail != '' else ''), flush=True)
    if not condition:
        raise SystemExit(f'check failed: {name} {detail}')


def finding(name, seen, meaning, detail=None):
    """An answer of the experiment: whether the other customer can see an effect. It never fails the run."""
    findings.append({'finding': name, 'visible_to_other_customer': bool(seen), 'meaning': meaning, 'detail': detail})
    print(f'FOUND {name}: {"visible" if seen else "not visible"}  [{detail}]', flush=True)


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


def plane_for(work):
    # The secrets, backups and logs of this run stay inside its scratch folder; the plain development store is used on purpose.
    os.environ.pop(KEY_FILE_VARIABLE, None)
    return ControlPlane(ControlPlaneSettings(
        control_database=CONTROL, runtime_database=RUNTIME, backup_dir=work / 'backups', log_dir=work / 'logs', secrets_dir=work / 'secrets',
        secret_key_file=None, http_port=PORT, odoo_url_template=f'http://{{tenant_id}}.localhost:{PORT}'))


def port_open():
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(('127.0.0.1', PORT)) == 0


# ---- the Odoo processes

def write_settings():
    """The development settings with the folder of the example modules added. The databases are named on each command line."""
    lines = (ROOT / '.local' / 'smb-os' / 'odoo.conf').read_text(encoding='utf-8').splitlines()
    kept = []
    for line in lines:
        key = line.split('=', 1)[0].strip()
        if key in ('db_name', 'dbfilter'):
            continue
        kept.append(line + ',' + str(ADDONS) if key == 'addons_path' else line)
    CONF.write_text('\n'.join(kept) + '\n', encoding='utf-8')


def install(module, tenant, name):
    """Install a module in the database of one customer, with the tests of that module, in a process that serves nobody."""
    database, log = DATABASE[tenant], WORK / f'install-{name}.log'
    command = [PY_ODOO, str(ROOT / 'odoo-bin'), '-c', str(CONF), '-d', database, '--db-filter', f'^{database}$', '-i', module, '--stop-after-init',
               '--without-demo=true', '--no-http', '--http-port', str(PORT), '--test-enable', '--test-tags', f'/{module}', '--logfile', str(log)]
    done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=1800)
    text = log.read_text(encoding='utf-8', errors='replace')
    summary = re.findall(r'(\d+) failed, (\d+) error\(s\) of (\d+) tests', text)
    problems = len(re.findall(r' (?:ERROR|CRITICAL) ', text))
    return {'exit': done.returncode, 'tests': dict(zip(('failed', 'errors', 'ran'), map(int, summary[-1]))) if summary else None, 'error_lines': problems}


class Server:
    """One Odoo server process serving the databases named, with a db filter. Started and stopped by this script only."""

    def __init__(self, name, tenants, db_filter):
        if port_open():
            raise SystemExit(f'port {PORT} is already in use; this run needs it free')
        self.name, self.tenants, self.log = name, tenants, WORK / f'server-{name}.log'
        command = [PY_ODOO, str(ROOT / 'odoo-bin'), '-c', str(CONF), '-d', ','.join(DATABASE[tenant] for tenant in tenants), '--db-filter', db_filter,
                   '--http-port', str(PORT), '--without-demo=true', '--logfile', str(self.log)]
        self.output = (WORK / f'server-{name}.out').open('w')
        self.process = subprocess.Popen(command, cwd=ROOT, stdout=self.output, stderr=subprocess.STDOUT)
        servers.append(self)

    def loaded(self):
        """The databases whose registry this process has loaded, as its own log says."""
        text = self.log.read_text(encoding='utf-8', errors='replace') if self.log.exists() else ''
        return sorted(set(re.findall(r' INFO (\S+) odoo\.(?:orm\.)?registry: Registry loaded', text)))

    def wait_ready(self, seconds=600):
        wanted = sorted(DATABASE[tenant] for tenant in self.tenants)
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise SystemExit(f'the Odoo server {self.name} ended with exit {self.process.returncode}; see {self.log}')
            if self.loaded() == wanted:
                try:
                    if requests.get(BASE + '/web/version', timeout=5).status_code == 200:
                        return
                except requests.RequestException:
                    pass
            time.sleep(1)
        raise SystemExit(f'the Odoo server {self.name} did not load {wanted} in time; see {self.log}')

    def stop(self):
        if self.process.poll() is None:
            subprocess.run(['taskkill', '/PID', str(self.process.pid), '/T', '/F'], capture_output=True)  # the process and any child
            try:
                self.process.wait(timeout=60)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.output.close()
        deadline = time.monotonic() + 30
        while port_open() and time.monotonic() < deadline:
            time.sleep(0.5)
        if self in servers:
            servers.remove(self)

    def __enter__(self):
        self.wait_ready()
        return self

    def __exit__(self, *_arguments):
        self.stop()


# ---- what is asked of a server

def rpc(service, method, *args):
    """One call of /jsonrpc. Returns (True, result) or (False, {'name': ..., 'message': ...}); the arguments are never echoed."""
    reply = requests.post(BASE + '/jsonrpc', json={'jsonrpc': '2.0', 'method': 'call', 'id': 1, 'params': {'service': service, 'method': method, 'args': list(args)}},
                          timeout=180)
    body = reply.json()
    if 'error' in body:
        data = body['error'].get('data') or {}
        return False, {'name': data.get('name'), 'message': data.get('message') or body['error'].get('message')}
    return True, body['result']


class Client:
    """The administrator of one customer database, signed in through /jsonrpc. The password never leaves this object."""

    def __init__(self, tenant, password):
        self.tenant, self.database, self._password, self.uid = tenant, DATABASE[tenant], password, None

    def login(self):
        ok, uid = rpc('common', 'authenticate', self.database, 'admin', self._password, {})
        if not ok or not uid:
            raise SystemExit(f'cannot sign in to {self.database} as admin: {uid if not ok else "refused"}')
        self.uid = uid

    def call(self, model, method, *args, **kwargs):
        return rpc('object', 'execute_kw', self.database, self.uid, self._password, model, method, list(args), kwargs)

    def rows(self, model, domain, fields):
        ok, rows = self.call(model, 'search_read', domain, fields, context={'active_test': False, 'ir.ui.menu.full_list': True})
        if not ok:
            raise SystemExit(f'{model} cannot be read in {self.database}: {rows}')
        return rows


def ping(database):
    reply = requests.get(BASE + '/isoone/ping', headers={'X-Odoo-Database': database} if database else {}, timeout=60)
    body = None
    if reply.headers.get('Content-Type', '').startswith('application/json'):
        body = reply.json()
    return {'status': reply.status_code, 'body': body}


def static_file(database):
    """The static file of the clean module, asked with the header of one database (or with none)."""
    headers = {'X-Odoo-Database': database} if database else {}
    reply = requests.get(BASE + f'/{EXTRAS}/static/src/isoone_banner.txt', headers=headers, timeout=60)
    return {'status': reply.status_code, 'text': reply.text.strip()[:60] if reply.status_code == 200 else None}


def observe_extras(client):
    """What the example extension module looks like from the database of one customer."""
    models = client.rows('ir.model', [['model', '=', 'customer.isoone.note']], ['model'])
    ok, fields = client.call('res.partner', 'fields_get', ['isoone_loyalty_code'], ['string'])
    menus = client.rows('ir.ui.menu', [['name', '=', MENU_NAME]], ['name'])
    records = client.call('ir.model.data', 'search_count', [['module', '=', EXTRAS]])[1]
    modules = client.rows('ir.module.module', [['name', 'in', [EXTRAS, PATCH]]], ['name', 'state'])
    called, answer = client.call('customer.isoone.note', 'search_count', [])
    return {'model_in_ir_model': bool(models), 'partner_field': sorted(fields) if ok else fields, 'menu': bool(menus), 'xml_ids_of_the_module': records,
            'module_rows': {row['name']: row['state'] for row in modules},
            'model_call': {'accepted': called, 'result' if called else 'rejected_with': answer},
            'http_ping': ping(client.database), 'static_file': static_file(client.database)}


def rounded(client):
    """res.currency.round of the sample amounts, with the rounding step of each currency."""
    found = {}
    for row in client.rows('res.currency', [['name', 'in', sorted(SAMPLES)]], ['name', 'rounding']):
        values = []
        for amount in SAMPLES[row['name']]:
            ok, value = client.call('res.currency', 'round', [row['id']], amount)
            if not ok:
                raise SystemExit(f'res.currency.round failed in {client.database}: {value}')
            values.append(value)
        found[row['name']] = {'rounding': row['rounding'], 'values': values}
    return found


def plain_round(table):
    """What the unchanged Odoo rounding (half up) gives for the same amounts, computed without Odoo."""
    def to_step(amount, step):
        return float((Decimal(str(amount)) / step).quantize(Decimal(1), ROUND_HALF_UP) * step)

    return {name: {'rounding': item['rounding'], 'values': [to_step(amount, Decimal(str(item['rounding']))) for amount in SAMPLES[name]]}
            for name, item in table.items()}


def shifted(table):
    return {name: {'rounding': item['rounding'], 'values': [value + OFFSET for value in item['values']]} for name, item in table.items()}


# ---- data fingerprints

def changes(before: DataFingerprint, after: DataFingerprint):
    """Every difference between two fingerprints of one database, by table."""
    a, b = before.to_dict(), after.to_dict()
    found = {}
    for table in sorted(set(a['table_counts']) | set(b['table_counts'])):
        if a['table_counts'].get(table) != b['table_counts'].get(table):
            found[table] = f"{a['table_counts'].get(table)} -> {b['table_counts'].get(table)} rows"
    for table in sorted(set(a['checksums']) | set(b['checksums'])):
        if a['checksums'].get(table) != b['checksums'].get(table):
            found[f'{table} (content)'] = 'changed'
    if a['modules'] != b['modules']:
        found['installed modules'] = {'added': sorted(set(b['modules']) - set(a['modules'])), 'removed': sorted(set(a['modules']) - set(b['modules']))}
    for key in ('file_count', 'file_bytes'):
        if a[key] != b[key]:
            found[key] = f'{a[key]} -> {b[key]}'
    return found


def beyond_sign_in(difference):
    return {key: value for key, value in difference.items() if key not in LOGIN_TABLES}


# ---- the run

def custom_module_check(module):
    done = subprocess.run([PY_AGENT, '-X', 'utf8', '-m', 'saas.infrastructure.cli', 'custom-module-check', '--tenant', ONE, '--path', str(ADDONS / module)],
                          cwd=ROOT, capture_output=True, text=True, encoding='utf-8', env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8'))
    return done.returncode, json.loads(done.stdout or done.stderr)


def drop_everything(plane, work, drop_work=True):
    for tenant in (ONE, TWO):
        quietly(plane.runtime_store.drop, tenant)
        quietly(plane.gateway_accounts.close, tenant)
        quietly(plane.secrets.delete_all, tenant)
        quietly(plane.databases.drop, DATABASE[tenant])
        for path in (ROOT / '.local' / 'smb-os' / 'tenants').glob(f'{DATABASE[tenant]}*'):
            path.unlink(missing_ok=True)
    for name in (CONTROL, RUNTIME):
        quietly(sql, 'postgres', f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    CONF.unlink(missing_ok=True)
    shutil.rmtree(work / 'secrets', ignore_errors=True)
    if drop_work:
        shutil.rmtree(work, ignore_errors=True)


def leftovers():
    names = [*DATABASE.values(), CONTROL, RUNTIME]
    databases = [row[0] for row in sql('postgres', 'SELECT datname FROM pg_database WHERE datname = ANY (%s)', names)]
    filestores = [name for name in DATABASE.values() if (ROOT / '.local' / 'smb-os' / 'odoo-data' / 'filestore' / name).exists()]
    return {'databases': databases, 'filestores': filestores, 'port_8073_open': port_open()}


def drop_kept():
    kept = json.loads(KEPT.read_text(encoding='utf-8'))
    drop_everything(plane_for(Path(kept['work'])), Path(kept['work']))
    KEPT.unlink()
    print('dropped', kept['databases'])


def main():
    if '--drop-kept' in sys.argv:
        return drop_kept()
    setup_only, began = '--setup-only' in sys.argv, time.monotonic()
    os.environ['LANGSMITH_TRACING'] = 'false'
    os.environ['LANGCHAIN_TRACING_V2'] = 'false'
    if leftovers()['databases'] or port_open():
        raise SystemExit(f'a database named smb_os_t_iso*, or a server on port {PORT}, is there already: {leftovers()}')
    WORK.mkdir(parents=True)
    plane, passed, kept = plane_for(WORK), False, False
    try:
        # ---- 1. the example modules pass the rules of the control plane
        for module in (EXTRAS, PATCH):
            code, report = custom_module_check(module)
            check(f'custom-module-check passes for {module} (exit 0, no violation)', code == 0 and report['passed'] and report['violations'] == [], report)
            numbers.setdefault('custom_module_check', {})[module] = report

        # ---- 2. two customer databases made from the same package
        plane.registry.ensure_schema()
        plane.runtime_store.ensure_database()
        for tenant in (ONE, TWO):
            spec = PackageSpec.from_record({'tenant_id': tenant, 'revision': 1, 'bundles': ['platform.core']})
            created = timed(f'provision {tenant}', lambda: plane.provision_tenant.execute_package(ProvisionPackageRequest(f'iso-{tenant}-{SUFFIX}', spec)))
            check(f'customer {tenant} is active in its own database {DATABASE[tenant]}', created.created and created.tenant.status == 'active', created.tenant.status)
        passwords = {tenant: plane.secrets.get(tenant, 'admin_password').reveal() for tenant in (ONE, TWO)}
        before = {tenant: plane.databases.fingerprint(DATABASE[tenant]) for tenant in (ONE, TWO)}
        check('both databases start with the same installed modules and neither has a module of a customer',
              before[ONE].modules == before[TWO].modules and not any(name.startswith('customer_') for name in before[ONE].modules | before[TWO].modules),
              f'{len(before[ONE].modules)} modules, mail installed: {"mail" in before[ONE].modules}')
        numbers['modules_before'] = {'count': len(before[ONE].modules), 'mail_installed': 'mail' in before[ONE].modules}
        if setup_only:
            KEPT.write_text(json.dumps({'suffix': SUFFIX, 'work': str(WORK), 'databases': [*DATABASE.values(), CONTROL, RUNTIME]}, indent=2), encoding='utf-8')
            kept = passed = True
            print(f'kept; run with ISO_SUFFIX={SUFFIX} to use it, and --drop-kept to remove it', flush=True)
            return
        write_settings()

        # ---- 3. the clean module is installed in isoone, with its own tests, while no server runs
        installed = timed(f'install {EXTRAS} in {ONE}', lambda: install(EXTRAS, ONE, 'extras'))
        numbers['install_extras'] = installed
        check(f'{EXTRAS} installs in {ONE} and its own tests ran and passed',
              installed['exit'] == 0 and installed['tests'] and installed['tests']['failed'] == 0 and installed['tests']['errors'] == 0
              and installed['tests']['ran'] >= 2 and installed['error_lines'] == 0, installed)
        after_install = plane.databases.fingerprint(DATABASE[TWO])
        check(f'installing the module in {ONE} left the data fingerprint of {TWO} exactly as it was (no process had touched it)',
              not changes(before[TWO], after_install), changes(before[TWO], after_install))
        one_now = plane.databases.fingerprint(DATABASE[ONE])
        check(f'the fingerprint of {ONE} shows the module (positive control)', EXTRAS in one_now.modules and EXTRAS not in after_install.modules)

        # ---- 4. one server for both customers: the clean module, seen from both databases
        clients = {tenant: Client(tenant, passwords[tenant]) for tenant in (ONE, TWO)}
        with Server('a-shared-before-patch', (ONE, TWO), BOTH_FILTER) as shared:
            check('the log of the one shared server shows the registry of both customer databases loaded', shared.loaded() == sorted(DATABASE.values()), shared.loaded())
            for client in clients.values():
                client.login()
            seen = {tenant: observe_extras(client) for tenant, client in clients.items()}
            numbers['clean_module'] = seen
            one, two = seen[ONE], seen[TWO]
            check(f'positive control: {ONE} sees the model, the field, the menu, the records and the module, and the route answers',
                  one['model_in_ir_model'] and one['partner_field'] == ['isoone_loyalty_code'] and one['menu'] and one['xml_ids_of_the_module'] > 0
                  and one['module_rows'].get(EXTRAS) == 'installed' and one['model_call']['accepted'] and one['http_ping']['status'] == 200
                  and one['http_ping']['body'] == {'module': EXTRAS, 'database': DATABASE[ONE], 'notes': 0}
                  and one['static_file']['status'] == 200, one)
            wrote, note_id = clients[ONE].call('customer.isoone.note', 'create', {'name': 'kept in isoone', 'body': 'only isoone should ever see this'})
            check(f'a note written in {ONE} through the model is counted by the route of {ONE}',
                  wrote and ping(DATABASE[ONE])['body'] == {'module': EXTRAS, 'database': DATABASE[ONE], 'notes': 1}, note_id)
            two_after_write = observe_extras(clients[TWO])
            finding('clean module: the model exists in the other customer database', two['model_in_ir_model'], 'ir.model has customer.isoone.note', two['model_in_ir_model'])
            finding('clean module: the new field of res.partner exists in the other customer database', bool(two['partner_field']), 'res.partner.fields_get names it', two['partner_field'])
            finding('clean module: the menu exists in the other customer database', two['menu'], 'ir.ui.menu has the menu', two['menu'])
            finding('clean module: data records of the module exist in the other customer database', two['xml_ids_of_the_module'] > 0, 'ir.model.data rows of the module', two['xml_ids_of_the_module'])
            finding('clean module: the module is installed in the other customer database', two['module_rows'].get(EXTRAS) == 'installed', 'ir.module.module state', two['module_rows'])
            finding('clean module: the route answers for the other customer database', two['http_ping']['status'] == 200, 'GET /isoone/ping with X-Odoo-Database', two['http_ping'])
            finding('clean module: the other customer database accepts a call of the model', two['model_call']['accepted'], 'execute_kw customer.isoone.note.search_count', two['model_call'])
            anonymous = {'ping_without_database': ping(None), 'static_file_without_database': static_file(None)}
            numbers['clean_module_without_database_header'] = anonymous
            finding('clean module: a static file of the module is served in the request context of the other customer database', two['static_file']['status'] == 200,
                    'GET /customer_isoone_extras/static/src/isoone_banner.txt with X-Odoo-Database of the other customer', two['static_file'])
            finding('clean module: a static file of the module is served to a request that names no database at all', anonymous['static_file_without_database']['status'] == 200,
                    'the same GET without any database header', anonymous['static_file_without_database'])
            finding('clean module: the route answers to a request that names no database', anonymous['ping_without_database']['status'] == 200, 'GET /isoone/ping without header', anonymous['ping_without_database'])
            finding('clean module: the note written in the first customer reaches the other customer', two_after_write['http_ping']['status'] == 200, 'GET /isoone/ping after the write', two_after_write['http_ping'])
            check(f'the call of the model in {TWO} is rejected by the server, not answered', not two['model_call']['accepted'] and two['model_call']['rejected_with'].get('name'), two['model_call'])
            baseline = {tenant: rounded(client) for tenant, client in clients.items()}
            numbers['round_before_patch'] = baseline
            check('baseline: before the patch both customers get the plain Odoo result from res.currency.round', baseline[ONE] == baseline[TWO] == plain_round(baseline[ONE]), baseline[TWO])
        after_first = plane.databases.fingerprint(DATABASE[TWO])
        numbers['fingerprint_two_after_first_server'] = changes(after_install, after_first)
        check(f'a read-only visit of {TWO} left nothing in its database except the sign-in log', not beyond_sign_in(changes(after_install, after_first)), changes(after_install, after_first))

        # ---- 5. the patch module is installed in isoone only; isotwo is untouched by the installation
        installed = timed(f'install {PATCH} in {ONE}', lambda: install(PATCH, ONE, 'patch'))
        numbers['install_patch'] = installed
        check(f'{PATCH} installs in {ONE} and its own tests ran and passed',
              installed['exit'] == 0 and installed['tests'] and installed['tests']['failed'] == 0 and installed['tests']['errors'] == 0
              and installed['tests']['ran'] >= 2 and installed['error_lines'] == 0, installed)
        after_patch_install = plane.databases.fingerprint(DATABASE[TWO])
        check(f'installing the patch module in {ONE} left the data fingerprint of {TWO} exactly as it was', not changes(after_first, after_patch_install), changes(after_first, after_patch_install))

        # ---- 6. the same shared server design again: does isotwo notice the patch?
        with Server('b-shared-after-patch', (ONE, TWO), BOTH_FILTER) as shared:
            check('the shared server loaded both registries again', shared.loaded() == sorted(DATABASE.values()), shared.loaded())
            for client in clients.values():
                client.login()
            patched = {tenant: rounded(client) for tenant, client in clients.items()}
            numbers['round_after_patch_shared_process'] = patched
            check(f'positive control: {ONE}, where the patch module is installed, now rounds {OFFSET} higher than before', patched[ONE] == shifted(baseline[ONE]), patched[ONE])
            finding('patch module: res.currency.round of the other customer changed in the shared process', patched[TWO] != baseline[TWO],
                    f'the value read in {TWO} before and after {PATCH} was installed in {ONE}', {'before': baseline[TWO], 'after': patched[TWO]})
            check(f'the change seen in {TWO} is exactly the offset of the patch', patched[TWO] == shifted(baseline[TWO]), patched[TWO])
            still = observe_extras(clients[TWO])
            check(f'{TWO} still shows none of the clean module while the patch is active', not still['model_in_ir_model'] and not still['menu'] and still['http_ping']['status'] != 200, still['http_ping'])
        after_second = plane.databases.fingerprint(DATABASE[TWO])
        check(f'the visit of {TWO} in the patched shared process again left nothing except the sign-in log', not beyond_sign_in(changes(after_patch_install, after_second)), changes(after_patch_install, after_second))

        # ---- 7. a process that serves isotwo alone, with the patch module still installed in isoone
        with Server('c-isotwo-alone', (TWO,), f'^{DATABASE[TWO]}$') as alone:
            check('the separate server loaded the registry of isotwo only', alone.loaded() == [DATABASE[TWO]], alone.loaded())
            clients[TWO].login()
            separate = rounded(clients[TWO])
            numbers['round_after_patch_separate_process'] = separate
            finding('patch module: res.currency.round of the other customer changed in a process of its own', separate != baseline[TWO],
                    f'the value read in {TWO} from a server that serves only {TWO}', {'before': baseline[TWO], 'after': separate})
            check(f'in the process of its own, {TWO} gets the plain result: the change came from sharing the process', separate == baseline[TWO], separate)

        # ---- 8. when does the effect begin: a server that starts with isotwo only and meets isoone later
        with Server('d-meets-isoone-later', (TWO,), BOTH_FILTER) as lazy:
            clients[TWO].login()
            first = rounded(clients[TWO])
            loaded_before = lazy.loaded()
            clients[ONE].login()  # the first call that names isoone makes this process load its registry, and with it the patch module
            second = rounded(clients[TWO])
            loaded_after = lazy.loaded()
            numbers['lazy_load'] = {'registries_loaded_before_touching_isoone': loaded_before, 'registries_loaded_after': loaded_after,
                                    'round_in_isotwo_before_touching_isoone': first, 'round_in_isotwo_after': second}
            check('this process had loaded the registry of isotwo only until the first call that names isoone', loaded_before == [DATABASE[TWO]] and loaded_after == sorted(DATABASE.values()),
                  (loaded_before, loaded_after))
            finding('patch module: isotwo is changed before the process has loaded the registry of the customer that has the module', first != baseline[TWO],
                    'value read in isotwo while only its registry is loaded', first)
            finding('patch module: isotwo is changed once the process has loaded the registry of the customer that has the module', second != baseline[TWO],
                    'value read in isotwo after the first call to isoone, with isotwo loaded earlier', {'before': first, 'after': second})
            check('the effect began at that moment, in a registry that was loaded before the patch module was imported', first == baseline[TWO] and second == shifted(baseline[TWO]), (first, second))
        after_third = plane.databases.fingerprint(DATABASE[TWO])
        numbers['fingerprint_two_after_all_servers'] = changes(after_patch_install, after_third)
        check(f'after every server run, {TWO} holds nothing new except sign-in logs; no table of business data, no module', not beyond_sign_in(changes(after_patch_install, after_third)),
              changes(after_patch_install, after_third))
        finding('data fingerprint of the other customer changed by anything but sign-ins', bool(beyond_sign_in(changes(before[TWO], after_third))),
                'the fingerprint of isotwo at the start and at the end, apart from the sign-in log', changes(before[TWO], after_third))

        # ---- 9. nothing secret in the files of this run
        for process in list(servers):
            process.stop()
        needles = [value for value in passwords.values() if value]
        written = [path for path in WORK.rglob('*') if path.is_file() and path.suffix in ('.log', '.out', '.json') and 'secrets' not in path.parts]
        leaked = [path.name for path in written if any(needle in path.read_text(encoding='utf-8', errors='replace') for needle in needles)]
        check('no administrator password is in a log or a result file of this run', len(written) >= 8 and not leaked, f'{len(written)} files, found {leaked}')
        passed = True
    finally:
        for process in list(servers):
            quietly(process.stop)
        timings['whole run'] = round(time.monotonic() - began, 1)
        if kept:
            print(f'kept {sorted(DATABASE.values())}', flush=True)
        else:  # when a check failed the logs say what happened, so the scratch folder stays; the databases go
            drop_everything(plane, WORK, drop_work=passed)
            numbers['after_clean_up'] = leftovers()
            if passed:
                results['everything the run made is gone: databases, file stores, the port'] = not any(numbers['after_clean_up'].values())
                print(f"{'PASS' if results['everything the run made is gone: databases, file stores, the port'] else 'FAIL'} clean-up  [{numbers['after_clean_up']}]", flush=True)
        if not setup_only or not kept:
            OUT.write_text(json.dumps({'checks': results, 'findings': findings, 'numbers': numbers, 'timings_seconds': timings, 'tenants': [ONE, TWO],
                                       'offset_of_the_patch': OFFSET}, indent=2, default=str, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'ALL {len(results)} CHECKS PASSED, {len(findings)} FINDINGS RECORDED' if passed and all(results.values()) else 'SOME CHECKS FAILED')


if __name__ == '__main__':
    main()
