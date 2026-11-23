"""Stage 4 end-to-end check: provider credentials kept by the control plane, the collection of the running business day
with provider failures, and a second provider that needs no change in the Odoo sales module.

What runs: the control plane through its COMMAND LINE on a scratch control database with the ENCRYPTED secret store (a key
file made for this run), one customer database created from a drafted package, a real Odoo server, a mock Toss Place store
that can be told to fail, the schedule service of this repository started from its command line, and the store manager
played by shell_connector.py. The second provider is the made-up `sample_pos`: its registry entry lives in a test-only
Odoo module outside `custom_addons`, its adapter in `dev/smb_os/sample_pos.py`. No real store, payment, message or model
call is involved.

What it shows:
  1. the key file is made once and never replaced; without it the registration of provider keys is refused;
  2. every secret of the customer is written encrypted: no value is readable in the file of the secret store;
  3. a connection the manager made with the keys of the public mock store does not count as delivered, and the operator
     cannot register the same provider store beside it;
  4. the operator registers the provider keys through standard input: the customer database gets the name of the secret
     and nothing else, the acceptance check passes, a real store and an unknown provider are still refused;
  5. keys the provider refuses: the operator's first collection fails, the owner is alerted, nothing is posted; the
     operator registers the right keys for the same connection and the same command collects the day. Before the manager
     said which product each code means, the day is collected and no sales order is made; after it, the same command
     makes them;
  6. the running business day, every 5 minutes: a page that fails, keys that are refused and an answer that comes too late
     each end one slot as failed without posting anything, and a slot is attempted once; the next slot reads the day from
     its start again, turns the orders into sales orders and closes the alerts; the slot after it reads only what is new;
  7. the second provider: unknown until its module is installed; then registered by the operator with its own key, read
     through its own adapter by the same service pass, booked with the "goods leave later" policy; no file of the product
     addons mentions it; a second store of the customer cannot take a provider store that is connected;
  8. no key, token or password is in a command output, a log, the worker settings or a table of the three databases.

The check does not wait 5 minutes between two provider failures: twice it clears the attempted slot of the connection with
one SQL statement, as if the next slot had come. The first failure, the recovery and the slot after the recovery use the
real clock, so the check waits for two slot boundaries (10 minutes at most). Everything else happens through the command
line, the routes and the shell scripts a customer environment uses.

Usage (repo root): .venv-smb-agent/Scripts/python.exe docs/implementation/b2b-custom-package/stage4/e2e_connector.py [--keep]
Needs: local PostgreSQL (54329), the template smb_os_tpl_core with the current addon code, free ports 8071 and 18877, and a
store clock later than 01:10 (the orders of the running day are created in the last hour). Everything it creates has a
scratch name and is removed at the end; with --keep the customer database stays and `--drop-kept` removes it later.
"""

import base64
import json
import os
import secrets as random_text
import subprocess
import sys
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).parent
ROOT = HERE.parents[3]
sys.path[:0] = [str(HERE.parent / 'stage2'), str(ROOT)]

import e2e_delivered_workflow as s2  # noqa: E402  (the helpers and the scratch names of the stage 2 check)
import sample_pos  # noqa: E402
from saas.application.dtos import RegisterConnectorRequest  # noqa: E402
from saas.application.errors import ConnectorRefusedError  # noqa: E402
from saas.domain.secret import Secret  # noqa: E402
from saas.infrastructure.composition import KEY_FILE_VARIABLE, ControlPlane  # noqa: E402
from saas.infrastructure.file_secret_store import FileSecretStore  # noqa: E402

TENANT, DATABASE, WORK = s2.TENANT, s2.DATABASE, s2.WORK
OUT = HERE / 'result-e2e-connector.json'
CONF = WORK / 'odoo-e2e.conf'  # the development configuration plus the folder of the test-only provider module
KEY_FILE = WORK / 'keys' / 'secret-store.key'
MERCHANT = s2.mock_toss_place.MERCHANT_REF
TOSS_NAME = f'connector/toss_place/r_{MERCHANT}'
SLOT_MINUTES = 5
REGISTERED = 'pos.toss_sales:connection_registered'
COLLECTED = ['pos.toss_sales:catalog_collected', 'pos.toss_sales:orders_collected', 'pos.toss_sales:day_reconciled']
check, timed, results, timings, numbers, sql = s2.check, s2.timed, s2.results, s2.timings, s2.numbers, s2.sql
calls, book = [], []  # the command lines that ran; the raw orders the mock store holds


def moment(text):
    return datetime.fromisoformat(text.replace('Z', '+00:00'))


def stamp(value):
    return value.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def store_rows(_scenario):
    """The orders of the mock store that were created inside the window it is asked about, as the real provider answers."""
    start, end = (moment(text) for text in s2.window.value)
    return [row for row in book if start <= moment(row['createdAt']) < end]


def orders_at(prefix, created, picks):
    """Retail orders of the mock store under another id prefix, all created (and completed) at one moment."""
    text = json.dumps(s2.original_rows('retail')).replace(s2.FIRST_IDS, prefix)
    for old in ('09:00:00Z', '10:00:00Z', '10:30:00Z', '11:00:00Z', '11:30:00Z'):
        text = text.replace(s2.MOCK_DAY + 'T' + old, stamp(created))
    rows = json.loads(text)
    return [rows[index] for index in picks]


def cli(*arguments, expect=0, stdin=None, key=True):
    """One command of the control plane, started the way an operator starts it. Returns what it printed (standard output,
    or standard error when it refused) as JSON."""
    command = [s2.PY_AGENT, '-X', 'utf8', '-m', 'saas.infrastructure.cli', '--control-database', s2.CONTROL, '--runtime-database', s2.RUNTIME,
               '--backup-dir', str(WORK / 'backups'), *arguments]
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8')
    if not key:
        environment.pop(KEY_FILE_VARIABLE, None)
    started = time.monotonic()
    done = subprocess.run(command, cwd=ROOT, input=stdin, capture_output=True, text=True, encoding='utf-8', timeout=1800, env=environment)
    name = f'cli-{len(calls) + 1:02d}-{arguments[0]}'
    calls.append({'command': arguments[0], 'exit': done.returncode, 'seconds': round(time.monotonic() - started, 1)})
    (WORK / f'{name}.log').write_text(done.stdout + '\n--- stderr\n' + done.stderr, encoding='utf-8')
    if done.returncode != expect:
        raise SystemExit(f'{arguments[0]} ended with exit {done.returncode}, expected {expect}; see {WORK / name}.log')
    text = done.stdout if done.stdout.strip() else done.stderr
    return json.loads(text) if text.strip() else None


def shell4(action, payload, name=None):
    """Run shell_connector.py inside `odoo-bin shell` of the customer database, as the store manager."""
    name = name or action
    source = (f'PAYLOAD = {json.dumps(json.dumps(dict(payload, action=action)))}\n' + s2.PRELUDE.read_text(encoding='utf-8') + '\n'
              + (HERE / 'shell_connector.py').read_text(encoding='utf-8'))
    command = [s2.PY_ODOO, '-X', 'utf8', str(ROOT / 'odoo-bin'), 'shell', '-c', str(CONF), '-d', DATABASE, '--db-filter', f'^{DATABASE}$', '--no-http',
               '--logfile', str(WORK / f'shell-{name}.log')]
    with open(WORK / f'shell-{name}.stderr.log', 'ab') as stderr:
        done = subprocess.run(command, input=source, text=True, encoding='utf-8', stdout=subprocess.PIPE, stderr=stderr, cwd=ROOT, timeout=1800)
    lines = [line for line in done.stdout.splitlines() if line.startswith(s2.MARKER)]
    if done.returncode or not lines:
        raise SystemExit(f'odoo shell {name} failed (exit {done.returncode}); see {WORK / f"shell-{name}.stderr.log"}')
    return json.loads(lines[-1][len(s2.MARKER):])['result']


def register(store_ref, keys, *, merchant=MERCHANT, provider='toss_place', name='Toss POS', mode='mock_contract', expect=0, key=True):
    return cli('connector-register', '--tenant', TENANT, '--store', store_ref, '--provider', provider, '--merchant-ref', merchant,
               '--name', name, '--mode', mode, expect=expect, stdin=json.dumps(keys), key=key)


def collect_day(name, config, connection, day, expect):
    """The operator's collection of one whole business day, started from the command line of the schedule service."""
    log = WORK / f'collect-day-{name}.log'
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8')
    with log.open('w', encoding='utf-8') as output:
        done = subprocess.run([s2.PY_AGENT, '-X', 'utf8', str(ROOT / 'dev' / 'smb_os' / 'schedule_service.py'), '--config', str(config),
                               '--tenant', TENANT, '--connection', connection, '--collect-day', day],
                              cwd=ROOT, stdout=output, stderr=subprocess.STDOUT, env=environment, timeout=900)
    reports = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines() if line.startswith('{"status"')]
    if done.returncode != expect or len(reports) != 1:
        raise SystemExit(f'the day collection ended with exit {done.returncode} and {len(reports)} reports, expected exit {expect}; see {log}')
    return reports[0]


def key_of(item):
    return f"{item['owner']}:{item['check']}" + (f":{item['subject']}" if item['subject'] else '')


def accept(step):
    """Run the acceptance command (it is not accepted in this check: the workflow is never published) and return the verdicts."""
    report = timed(f'acceptance {step}', lambda: cli('acceptance', '--tenant', TENANT, expect=4))
    return {key_of(item): item['verdict'] for item in report['items']}, {key_of(item): item['detail'] for item in report['items']}


def connection_row(reference):
    row = sql(DATABASE, 'SELECT id, provider, mode, credential_ref, status, pos_fulfilment, pos_collect_minutes, pos_collect_slot '
                        'FROM smb_provider_connection WHERE public_id = %s', reference)[0]
    return dict(zip(('id', 'provider', 'mode', 'credential_ref', 'status', 'fulfilment', 'minutes', 'slot'), row))


def incidents(reference):
    return sorted(sql(DATABASE, 'SELECT kind, status FROM smb_operations_incident WHERE connection_id = %s', connection_row(reference)['id']))


def syncs(reference, kind):
    return [(status, received) for status, received in sql(
        DATABASE, 'SELECT status, received_count FROM smb_pos_sales_sync WHERE connection_id = %s AND kind = %s ORDER BY id',
        connection_row(reference)['id'], kind)]


def deliveries(prefix):
    """(order reference, state of its sales order, states of its deliveries) of the POS orders with this prefix."""
    return [(reference, state, sorted(sql(DATABASE, 'SELECT state FROM stock_picking WHERE sale_id = %s', sale)))
            for sale, reference, state in sql(DATABASE, 'SELECT id, client_order_ref, state FROM sale_order WHERE client_order_ref LIKE %s '
                                                        'ORDER BY client_order_ref', prefix + '%')]


def policies(reference):
    return dict(sql(DATABASE, 'SELECT fulfilment, count(*) FROM smb_pos_sales_receipt WHERE connection_id = %s GROUP BY fulfilment',
                    connection_row(reference)['id']))


def seconds_left():
    return SLOT_MINUTES * 60 - time.time() % (SLOT_MINUTES * 60)


def next_slot(name):
    wait = seconds_left() + 5
    timed(f'wait for the next 5-minute slot ({name})', lambda: time.sleep(wait))


def clear_slot(reference):
    """As if the next slot had come: the connection has no attempted slot any more."""
    sql(DATABASE, 'UPDATE smb_provider_connection SET pos_collect_slot = NULL WHERE public_id = %s', reference)


def of(report, reference):
    found = [item for item in report['collections'] if item.get('connection_ref') == reference]
    return found[0] if len(found) == 1 else None


def main():
    if '--drop-kept' in sys.argv:
        return s2.drop_kept()
    keep, began = '--keep' in sys.argv, time.monotonic()
    os.environ['LANGSMITH_TRACING'] = 'false'
    os.environ['LANGCHAIN_TRACING_V2'] = 'false'
    s2.tenant_runtime.resolve_localhost_names()
    WORK.mkdir(parents=True)
    owner_password, sample_token = random_text.token_urlsafe(18), 'SAMPLE-' + random_text.token_urlsafe(18)
    wrong = {'access_key': 'WRONG-' + random_text.token_urlsafe(12), 'secret_key': 'WRONG-' + random_text.token_urlsafe(12)}
    right = {'access_key': s2.mock_toss_place.ACCESS_KEY, 'secret_key': s2.mock_toss_place.SECRET_KEY}
    store_server, plane, passed = None, None, False
    try:
        # ---- 1. the key of the secret store
        refused = register('store-none', right, expect=2, key=False)
        check('without a key file the registration of provider keys is refused and says which setting is missing',
              KEY_FILE_VARIABLE in refused['message'] and right['secret_key'] not in json.dumps(refused), refused['error'])
        made = cli('secret-key-new', '--out', str(KEY_FILE))
        first_key = KEY_FILE.read_bytes()
        again = cli('secret-key-new', '--out', str(KEY_FILE), expect=1)
        check('the key file is written once, holds 256 bits and is never replaced',
              made == {'key_file': str(KEY_FILE)} and len(base64.b64decode(first_key)) == 32 and KEY_FILE.read_bytes() == first_key
              and again['error'] == 'SecretStoreError', again['error'])
        os.environ[KEY_FILE_VARIABLE] = str(KEY_FILE)  # from here on this process and every process it starts use the encrypted store
        plane = s2.plane_for(s2.CONTROL, s2.RUNTIME, WORK)
        secret_file = plane.settings.secrets_dir / f'{TENANT}.secrets.json'

        scratch = ControlPlane(replace(plane.settings, secrets_dir=WORK / 'moved-secrets'))
        FileSecretStore(WORK / 'moved-secrets').put('cafe1', 'admin_password', Secret('PLAIN-' + owner_password))
        moved = scratch.encrypt_secrets()
        check('secrets of the plain development store are moved into the encrypted store and their plain file is removed',
              moved == {'cafe1': {'moved': 1, 'already_encrypted': 0}}
              and sorted(path.name for path in (WORK / 'moved-secrets').iterdir()) == ['.lock', 'cafe1.secrets.json']
              and scratch.secrets.get('cafe1', 'admin_password').reveal() == 'PLAIN-' + owner_password
              and owner_password.encode() not in (WORK / 'moved-secrets' / 'cafe1.secrets.json').read_bytes(), moved)

        # ---- 2. the customer environment, with every secret encrypted
        timed('init-control', lambda: cli('init-control'))
        package_file = WORK / f'{TENANT}-r1.json'
        cli('package-draft', '--tenant', TENANT, '--bundles', 'inventory.stock,pos.toss_sales,sales.orders', '--out', str(package_file))
        created = timed('provision the package', lambda: cli('provision', '--package', str(package_file), '--request-key', f'connector-{TENANT}'))
        keys = {role: plane.secrets.get(TENANT, f'service/{role}').reveal() for role in ('control_worker', 'operations_worker')}
        needles = [*keys.values(), plane.secrets.get(TENANT, 'gateway_token').reveal(), plane.secrets.get(TENANT, 'admin_password').reveal()]
        stored = secret_file.read_bytes()
        check('the customer environment is active and its secrets are in the encrypted file only: the names are readable, no value is',
              created['tenant']['status'] == 'active' and not (plane.settings.secrets_dir / f'{TENANT}.json').exists()
              and b'service/operations_worker' in stored
              and not any(needle.encode() in stored or base64.b64encode(needle.encode()) in stored for needle in needles), len(stored))

        # ---- the services: one Odoo server that also sees the folder of the test-only provider module, and the mock store
        settings_text = (ROOT / '.local' / 'smb-os' / 'odoo.conf').read_text(encoding='utf-8')
        addons_line = next(line for line in settings_text.splitlines() if line.startswith('addons_path'))
        CONF.write_text(settings_text.replace(addons_line, addons_line + ',' + str(ROOT / 'dev' / 'smb_os' / 'addons')), encoding='utf-8')
        s2.start('odoo', [s2.PY_ODOO, str(ROOT / 'odoo-bin'), '-c', str(CONF), '-d', DATABASE, '--db-filter', '^smb_os_t_%d$',
                          '--http-port', str(s2.ODOO_PORT), '--without-demo=true', '--logfile', str(WORK / 'odoo-server.log')])
        s2.mock_toss_place.rows_for = store_rows
        store_server = s2.DatedStore(('127.0.0.1', s2.MOCK_PORT))
        threading.Thread(target=lambda: store_server.serve_forever(poll_interval=0.05), daemon=True).start()

        # ---- 3. the store, and a connection that does not count
        setup = shell4('setup', {'owner_password': owner_password, 'store_name': 'Seongsu store 1', 'catalog': s2.CATALOG})
        store_ref = setup['store_ref']
        zone = ZoneInfo(setup['timezone'])
        local_now = datetime.now(zone)
        day_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
        if local_now - day_start < timedelta(minutes=70):
            raise SystemExit('run this check later than 01:10 store time: the orders of the running day are created in the last hour')
        today, yesterday = day_start.date().isoformat(), (day_start - timedelta(days=1)).date().isoformat()
        book.extend(orders_at('MOCK-DAY1-', day_start - timedelta(hours=12), (0, 1, 2, 3)))
        book.extend(orders_at('MOCK-AM-', local_now - timedelta(minutes=20), (0, 1)))
        numbers['business days'] = {'collected by the operator': yesterday, 'running': today, 'timezone': setup['timezone']}

        elsewhere = shell4('mock_connection', {'store_ref': store_ref, 'name': 'Mock store of the manager', 'merchant': '420000000009'})
        verdicts, details = accept('with a connection the manager made')
        check('a connection the manager made with the keys of the public mock store does not count as registered',
              verdicts[REGISTERED] == 'failed' and 'registered by the operator' in details[REGISTERED] and setup['store_name'] in details[REGISTERED],
              details[REGISTERED])
        beside = register(store_ref, right, merchant='420000000009', expect=2)
        check('the operator cannot register the same provider store beside the connection that is there, and no key is kept for it',
              (beside['error'], 'connection_exists_with_other_reference' in beside['message']) == ('ConnectorRefusedError', True)
              and cli('connectors', '--tenant', TENANT)['credentials'] == [], beside['message'])

        # ---- 4. the operator registers the provider keys
        missing = register('store-does-not-exist', wrong, expect=2)
        unknown = register(store_ref, wrong, provider='naver_smartstore', expect=2)
        shaped = register(store_ref, wrong, merchant='SHOP-77', expect=2)
        partial = register(store_ref, {'access_key': wrong['access_key']}, expect=2)
        live = register(store_ref, wrong, merchant='420000000002', expect=2, mode='live_readonly')
        check('an unknown store, an unknown provider, a store reference of another shape, a missing key field and a real store are refused, '
              'and nothing is kept for any of them',
              ('store_not_found' in missing['message'], unknown['error'], shaped['error'], partial['error'],
               'actual_store_authorization_not_configured' in live['message'])
              == (True, 'UnknownProviderError', 'InvalidConnectorError', 'InvalidConnectorError', True)
              and cli('connectors', '--tenant', TENANT)['credentials'] == []
              and not any(value in json.dumps([missing, unknown, shaped, partial, live]) for value in wrong.values()), live['message'])

        first = register(store_ref, wrong)
        connection = first['connection_ref']
        row = connection_row(connection)
        check('the registration prints where the keys are kept and none of them; the customer database holds that name and the connection',
              (first['created'], first['credential_ref'], first['mode'], first['fulfilment']) == (True, 'control:' + TOSS_NAME, 'mock_contract', 'immediate')
              and (row['provider'], row['mode'], row['credential_ref'], row['fulfilment']) == ('toss_place', 'mock_contract', 'control:' + TOSS_NAME, 'immediate')
              and not any(value in json.dumps(first) for value in wrong.values())
              and cli('connectors', '--tenant', TENANT) == {'tenant_id': TENANT, 'credentials': [TOSS_NAME]}, first)
        stored = secret_file.read_bytes()
        check('the keys are in the encrypted file under that name, readable only with the key file',
              TOSS_NAME.encode() in stored and json.loads(plane.secrets.get(TENANT, TOSS_NAME).reveal()) == wrong
              and not any(value.encode() in stored or base64.b64encode(value.encode()) in stored for value in wrong.values()), len(stored))
        verdicts, details = accept('after the registration')
        check('with the connection the operator registered, the acceptance check of the connection passes', verdicts[REGISTERED] == 'passed',
              details[REGISTERED])

        # ---- 5. keys the provider refuses, then the right keys for the same connection
        timed('wait for the Odoo server', lambda: s2.wait_until(lambda: s2.answers(s2.URL + '/web/login'), 300, 'the Odoo server'))
        feed_file = WORK / 'sample-feed.json'
        feed_file.write_text(json.dumps(sample_pos.fixture(opened=(local_now - timedelta(minutes=60)).isoformat())), encoding='utf-8')
        config = WORK / 'schedule-service.json'
        config.write_text(json.dumps({
            'cell': {'control_plane': {'control_database': s2.CONTROL, 'gateway_url': s2.GATEWAY,
                                       'odoo_url_template': f'http://{{tenant_id}}.localhost:{s2.ODOO_PORT}'}},
            'mock_providers': {'toss_place': {'port': s2.MOCK_PORT}, 'sample_pos': {'fixture': str(feed_file)}}}), encoding='utf-8')
        failed = timed('day collection with refused keys', lambda: collect_day('refused-keys', config, connection, yesterday, 2))
        check('with keys the provider refuses, the day collection fails, nothing is posted and the owner is alerted',
              failed['collection']['outcome'] == 'failed'
              and failed['collection']['provider_error']['http_status'] == 401 and syncs(connection, 'orders') == []
              and (connection_row(connection)['status'], incidents(connection)) == ('auth_failed', [('auth_failure', 'open')]),
              (failed['collection'].get('provider_error'), incidents(connection)))
        second = register(store_ref, right)
        check('registering the right keys replaces the keys of the same connection',
              (second['created'], second['connection_ref'], second['credential_ref']) == (False, connection, 'control:' + TOSS_NAME)
              and json.loads(plane.secrets.get(TENANT, TOSS_NAME).reveal()) == right
              and sql(DATABASE, 'SELECT count(*) FROM smb_provider_connection')[0][0] == 2, second)
        unmapped = timed('day collection before the products are mapped',
                         lambda: collect_day('before-mapping', config, connection, yesterday, 0))['collection']
        check('the same command now collects the whole business day; while no product code is mapped no sales order is made and '
              'no stock moves, and the alert is closed because the provider answered',
              (unmapped['outcome'], unmapped['orders']['complete'], unmapped['projection']['projected']) == ('needs_review', True, 0)
              and syncs(connection, 'catalog') == [('complete', 4)] and deliveries('MOCK-DAY1-') == []
              and s2.stock(setup) == {'SKU-RAMEN-01': 10.0, 'SKU-UMBRELLA': 10.0, 'SKU-WATER-500': 10.0}
              and (connection_row(connection)['status'], incidents(connection)) == ('pending', [('auth_failure', 'resolved')]),
              (unmapped, incidents(connection)))
        mapped = shell4('map', {'connection_ref': connection, 'products': setup['products']})
        collected = timed('day collection with the right keys', lambda: collect_day('right-keys', config, connection, yesterday, 0))
        day = collected['collection']
        day_syncs = len(syncs(connection, 'orders'))
        day_reconciles = sql(DATABASE, 'SELECT count(*) FROM smb_pos_sales_reconcile WHERE business_date = %s', yesterday)[0][0]
        numbers['collections of the first business day'] = {'order collections': day_syncs, 'reconciliations': day_reconciles}
        check('after the manager mapped the product codes the same command, run again, turns two orders into sales orders: their '
              'goods leave the stock and the day is reconciled',
              mapped == sorted(setup['products'])
              and (day['outcome'], day['orders']['complete'], day['projection']['projected'], day['reconciliation']['difference_codes'])
              == ('needs_review', True, 2, ['not_projected'])
              and deliveries('MOCK-DAY1-') == [('MOCK-DAY1-001', 'sale', [('done',)]), ('MOCK-DAY1-002', 'sale', [('done',)])]
              and s2.stock(setup) == {'SKU-RAMEN-01': 9.0, 'SKU-UMBRELLA': 9.0, 'SKU-WATER-500': 8.0}
              and (connection_row(connection)['status'], incidents(connection)) == ('pending', [('auth_failure', 'resolved')]),
              (day, incidents(connection), connection_row(connection)['status']))
        verdicts, details = accept('after the first collection')
        check('after the operator\'s first collection the collection checks of the acceptance pass',
              [verdicts[name] for name in (REGISTERED, *COLLECTED)] == ['passed'] * 4, {name: verdicts[name] for name in COLLECTED})

        # ---- 6. the running business day, with provider failures
        if seconds_left() < 150:
            next_slot('room for two passes in one slot')
        every = shell4('collect_every', {'connection_ref': connection, 'minutes': SLOT_MINUTES})
        day_start_text = stamp(day_start)
        store_server.scenario = 'partial_page_failure'
        report = timed('pass: a page of the provider fails', lambda: s2.service_pass('page-failure', config))
        slot = of(report, connection)
        check('a page that fails ends the slot as failed: nothing is posted and the owner is alerted about the gap',
              every['minutes'] == SLOT_MINUTES and len(report['collections']) == 1
              and (slot['status'], slot['provider_error']['http_status'], slot['window']['from']) == ('failed', 503, day_start_text)
              and s2.orders('MOCK-AM-') == {} and len(syncs(connection, 'orders')) == day_syncs
              and (connection_row(connection)['status'], incidents(connection)) == ('recovering', [('auth_failure', 'resolved'), ('data_gap', 'open')]),
              (slot, incidents(connection)))
        store_server.scenario = 'retail'
        report = timed('pass: the same slot again', lambda: s2.service_pass('same-slot', config))
        check('a slot is attempted once: a second pass in the same slot reads nothing although the provider answers again',
              report['collections'] == [] and s2.orders('MOCK-AM-') == {} and connection_row(connection)['slot'] == slot['slot'],
              (report['collections'], connection_row(connection)['slot']))

        clear_slot(connection)
        store_server.scenario = 'auth_failure'
        report = timed('pass: the provider refuses the keys', lambda: s2.service_pass('auth-failure', config))
        refused_slot = of(report, connection)
        check('keys the provider refuses end the slot as failed and alert the owner',
              (refused_slot['status'], refused_slot['provider_error']['http_status']) == ('failed', 401) and s2.orders('MOCK-AM-') == {}
              and connection_row(connection)['status'] == 'auth_failed' and ('auth_failure', 'open') in incidents(connection),
              (refused_slot, incidents(connection)))

        clear_slot(connection)
        store_server.scenario, store_server.slow_seconds = 'slow', 12.0
        started = time.monotonic()
        report = timed('pass: the provider answers too late', lambda: s2.service_pass('slow', config))
        late_slot = of(report, connection)
        check('an answer that comes too late ends the slot as failed after the time limit of the client; the pass does not hang',
              (late_slot['status'], late_slot['provider_error']['code'], late_slot['provider_error']['http_status'])
              == ('failed', 'transport_unavailable', None) and time.monotonic() - started < 120 and s2.orders('MOCK-AM-') == {},
              (late_slot, round(time.monotonic() - started, 1)))
        store_server.scenario = 'retail'

        # ---- 7. the second provider: unknown until its module is installed
        plane4 = ControlPlane(replace(plane.settings, odoo_config=CONF,
                                      provider_addon_dirs=(ROOT / 'custom_addons', ROOT / 'dev' / 'smb_os' / 'addons')))
        asked = RegisterConnectorRequest(TENANT, store_ref, 'sample_pos', sample_pos.SHOP, 'Sample POS', {'token': Secret(sample_token)},
                                         mode='mock_contract', fulfilment='deferred')
        try:
            plane4.register_connector.execute(asked)
            early = 'accepted'
        except ConnectorRefusedError as error:
            early = error.code
        check('before its module is installed the customer database refuses the second provider, and its key is not kept',
              early == 'provider_unknown' and cli('connectors', '--tenant', TENANT)['credentials'] == [TOSS_NAME], early)
        mentions = sorted(str(path.relative_to(ROOT)) for path in (ROOT / 'custom_addons').rglob('*')
                          if path.is_file() and path.suffix in ('.py', '.xml', '.json', '.csv') and 'tests' not in path.parts
                          and 'sample_pos' in path.read_text(encoding='utf-8', errors='replace'))
        check('no file of the product addons mentions the second provider: it is an adapter and a registry entry outside them', mentions == [],
              mentions)
        timed('install the module of the second provider', lambda: plane4._runner.install_modules(DATABASE, ['agentic_smb_sample_pos']))
        sample = plane4.register_connector.execute(asked)
        sample_row = connection_row(sample.connection_ref)
        check('once the module is installed the operator registers the second provider with its own key and the "goods leave later" policy',
              sample.created and sample.credential_ref.startswith('control:connector/sample_pos/')
              and (sample_row['provider'], sample_row['credential_ref'], sample_row['fulfilment'])
              == ('sample_pos', sample.credential_ref, 'deferred')
              and sample_token not in repr(sample) + repr(asked)
              and json.loads(plane.secrets.get(TENANT, sample.credential_ref[len('control:'):]).reveal()) == {'token': sample_token}, sample)
        shell4('map', {'connection_ref': sample.connection_ref, 'products': setup['products']}, 'map-sample')
        shell4('collect_every', {'connection_ref': sample.connection_ref, 'minutes': SLOT_MINUTES}, 'collect-every-sample')

        # ---- 6 again: the recovery in the next real slot, for both providers in one pass
        next_slot('recovery')
        report = timed('pass: the provider answers again', lambda: s2.service_pass('recovery', config))
        recovered, sampled = of(report, connection), of(report, sample.connection_ref)
        check('the next slot reads the running day from its start again: the orders that were missed become sales orders, their goods '
              'leave the stock, and the alerts are closed',
              (recovered['status'], recovered['window']['from']) == ('collected', day_start_text)
              and s2.orders('MOCK-AM-') == {'001': 'ready', '002': 'ready'}
              and deliveries('MOCK-AM-') == [('MOCK-AM-001', 'sale', [('done',)]), ('MOCK-AM-002', 'sale', [('done',)])]
              and s2.stock(setup) == {'SKU-RAMEN-01': 8.0, 'SKU-UMBRELLA': 8.0, 'SKU-WATER-500': 6.0}
              and connection_row(connection)['status'] == 'pending'
              and incidents(connection) == [('auth_failure', 'resolved'), ('auth_failure', 'resolved'), ('data_gap', 'resolved')],
              (recovered, incidents(connection), s2.stock(setup)))
        check('the same pass reads the second provider through its own adapter: its paid sales become sales orders whose goods wait, '
              'and the stock does not move',
              sampled['status'] == 'collected' and sampled['provider'] == 'sample_pos'
              and s2.orders('S-') == {'1001': 'ready', '1002': 'ready', '1003': 'cancelled', '1004': 'open'}
              and [(reference, state) for reference, state, _moves in deliveries('S-')] == [('S-1001', 'sale'), ('S-1002', 'sale')]
              and all(moves and ('done',) not in moves for _reference, _state, moves in deliveries('S-'))
              and policies(sample.connection_ref) == {'deferred': 2} and policies(connection) == {'immediate': 4}
              and s2.stock(setup) == {'SKU-RAMEN-01': 8.0, 'SKU-UMBRELLA': 8.0, 'SKU-WATER-500': 6.0}
              and syncs(sample.connection_ref, 'catalog') == [('complete', 4)], (sampled, deliveries('S-'), policies(sample.connection_ref)))

        book.extend(orders_at('MOCK-PM-', datetime.now(zone), (0,)))
        next_slot('what is new')
        report = timed('pass: one new order', lambda: s2.service_pass('new-order', config))
        latest = of(report, connection)
        check('the slot after it reads only what is new: its window starts where the last complete collection ended, one order is added '
              'and none is booked twice',
              latest['status'] == 'collected'
              and abs((moment(latest['window']['from']) - moment(recovered['window']['to'])).total_seconds()) < 1
              and syncs(connection, 'orders')[-1] == ('complete', 1)
              and [reference for reference, _state, _moves in deliveries('MOCK-')] == ['MOCK-AM-001', 'MOCK-AM-002', 'MOCK-DAY1-001',
                                                                                     'MOCK-DAY1-002', 'MOCK-PM-001']
              and s2.stock(setup) == {'SKU-RAMEN-01': 7.0, 'SKU-UMBRELLA': 8.0, 'SKU-WATER-500': 4.0}
              and of(report, sample.connection_ref)['status'] == 'collected' and len(deliveries('S-')) == 2,
              (latest, syncs(connection, 'orders'), s2.stock(setup)))
        check('the running day is collected but not reconciled: reconciling belongs to its close',
              sql(DATABASE, 'SELECT count(*) FROM smb_pos_sales_reconcile WHERE business_date = %s', today)[0][0] == 0
              and sql(DATABASE, 'SELECT count(*) FROM smb_pos_sales_reconcile WHERE business_date = %s', yesterday)[0][0] == day_reconciles)
        other_store = shell4('second_store', {'store_name': 'Seongsu store 2'})
        shared = register(other_store['store_ref'], wrong, expect=2)
        check('a second store of the customer cannot take the same provider store: the keys of the first connection stay as they are',
              'credential_reference_in_use' in shared['message'] and json.loads(plane.secrets.get(TENANT, TOSS_NAME).reveal()) == right
              and sql(DATABASE, 'SELECT count(*) FROM smb_provider_connection')[0][0] == 3, shared['message'])
        numbers['slots'] = [{'pass': name, 'status': item['status'], 'window': item['window'], 'provider_error': item.get('provider_error')}
                            for name, item in (('page failure', slot), ('refused keys', refused_slot), ('late answer', late_slot),
                                               ('recovery', recovered), ('new order', latest))]

        # ---- 8. secrets
        for process in s2.processes:
            process.terminate()
        for process in s2.processes:
            process.wait(timeout=60)
        for handle in s2.files:
            handle.close()
        needles += [owner_password, sample_token, *wrong.values(), *right.values()]
        stored = secret_file.read_bytes()
        check('the file of the secret store holds no key, token or password in plain text or in base64',
              not any(needle.encode() in stored or base64.b64encode(needle.encode()) in stored for needle in needles), len(stored))
        written = [path for path in WORK.rglob('*') if path.is_file() and path.suffix in ('.log', '.jsonl', '.json', '.conf')]
        written += sorted((ROOT / '.local' / 'smb-os' / 'tenants').glob(f'{DATABASE}*'))
        written += [path for path in (ROOT / '.local' / 'smb-os' / 'schedules' / 'raw' / TENANT).rglob('*') if path.is_file()]
        leaked = [path.name for path in written if path.exists() and any(needle in path.read_text(encoding='utf-8', errors='replace') for needle in needles)]
        check('no service key, gateway token, password or provider key is in a command output, a log, a kept provider answer or the '
              'settings of the worker', len(written) > 20 and config in written and not leaked, f'{len(written)} files, found {leaked}')
        for name, database in (('customer', DATABASE), ('control', s2.CONTROL), ('runtime', s2.RUNTIME)):
            found, table_count = timed(f'scan the {name} database', lambda database=database: s2.tables_holding(database, needles))
            check(f'none of them is in any table of the {name} database', table_count > 0 and not found, f'{table_count} tables, found {found}')
        numbers['commands'] = calls
        numbers['connections'] = {'toss_place': {'credential_ref': 'control:' + TOSS_NAME, 'fulfilment': 'immediate'},
                                  'sample_pos': {'credential_ref': sample.credential_ref, 'fulfilment': 'deferred'},
                                  'made by the manager, not counted': elsewhere['connection_ref']}
        passed = True
    finally:
        if store_server is not None:
            s2.quietly(store_server.shutdown)
            s2.quietly(store_server.server_close)
        for process in s2.processes:
            if process.poll() is None:
                process.terminate()
        for process in s2.processes:
            try:
                process.wait(timeout=60)
            except subprocess.TimeoutExpired:
                process.kill()
        for handle in s2.files:
            handle.close()
        timings['whole run'] = round(time.monotonic() - began, 1)
        if plane is None:
            plane = s2.plane_for(s2.CONTROL, s2.RUNTIME, WORK)
        if keep and passed:
            (WORK / 'owner-password.txt').write_text(owner_password, encoding='utf-8')
            s2.KEPT.write_text(json.dumps({'tenant': TENANT, 'database': DATABASE, 'control': s2.CONTROL, 'runtime': s2.RUNTIME, 'work': str(WORK),
                                           'login': 'e2e_store_manager', 'password_file': str(WORK / 'owner-password.txt'),
                                           'key_file': str(KEY_FILE), 'odoo_config': str(CONF)}, indent=2), encoding='utf-8')
            print(f'kept {DATABASE}; sign-in data in {s2.KEPT}', flush=True)
        else:  # when a check failed the logs say what happened, so the work folder stays; the databases go
            s2.drop_everything(plane, TENANT, DATABASE, s2.CONTROL, s2.RUNTIME, WORK if passed else WORK / 'nothing')
        OUT.write_text(json.dumps({'checks': results, 'timings_seconds': timings, 'numbers': numbers, 'tenant': TENANT},
                                  indent=2, default=str, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'ALL {len(results)} CHECKS PASSED' if passed and all(results.values()) else 'SOME CHECKS FAILED')


if __name__ == '__main__':
    main()
