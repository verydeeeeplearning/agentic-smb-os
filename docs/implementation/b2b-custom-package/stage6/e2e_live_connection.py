"""Stage 6 preparation, task 6.2: the acceptance check 'a connection to the real provider is registered', against a real
customer database.

What runs: the control plane through its COMMAND LINE on a scratch control database with the ENCRYPTED secret store (a key file
made for this run), one customer database created from a drafted package that carries the connector `toss_place`, and the
store manager played by shell_live.py. Where a check needs a provider that a real account has verified, the check says so:
the control plane is started with a scratch copy of the registry entry whose orders and catalog are `available`, and the
Odoo process that registers the connection marks the provider the same way in its own memory. The entry file of the product
is never changed. The provider keys are the public keys of the mock store. No real store, payment, message or model call is
involved.

What it shows:
  1. the drafted package carries the connector the bundle offers, and the customer environment is created from it;
  2. with the registry entry as it ships (orders, catalog and payments still `unverified`, the webhook `unsupported`) the
     acceptance check has no item for a real connection, whatever the customer database holds;
  3. with a provider verified for orders and catalog the item appears; a store without a connection fails it, and a store
     whose only connection is the operator's connection to the mock store fails it too, while the old check 'a connection
     registered by the operator' passes: the new item is the one that tells the mock store from the real one;
  4. the counts come from the customer database, for each provider that was asked about, in a transaction that cannot write:
     a provider nobody asked about is not counted, and no table of the database differs after the reads;
  5. once a connection that reads the real store is registered, the item passes; the same database judged by the entry as it
     ships has no item again, so the item follows the registry and never the data;
  6. no provider key is in a report.

Usage (repo root): .venv-smb-agent/Scripts/python.exe docs/implementation/b2b-custom-package/stage6/e2e_live_connection.py
Needs: local PostgreSQL (54329) and the template smb_os_tpl_core with the current addon code. Everything it creates has a
scratch name and is removed at the end (when a check fails the work folder stays and holds the logs).
"""

import json
import os
import secrets as random_text
import subprocess
import sys
import time
from dataclasses import asdict, replace
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parents[3]
sys.path[:0] = [str(HERE.parent / 'stage4'), str(HERE.parent / 'stage2'), str(ROOT)]

import e2e_connector as s4  # noqa: E402  (the command-line helper of stage 4)
import e2e_delivered_workflow as s2  # noqa: E402  (the scratch names and helpers of the stage 2 check)
from saas.application.dtos import AcceptanceRequest  # noqa: E402
from saas.infrastructure.composition import KEY_FILE_VARIABLE, ControlPlane  # noqa: E402

TENANT, DATABASE, WORK = s2.TENANT, s2.DATABASE, s2.WORK
OUT = HERE / 'result-e2e-live-connection.json'
KEY_FILE = WORK / 'keys' / 'secret-store.key'
LIVE = 'pos.toss_sales:live_connection_registered:toss_place'
OLD = 'pos.toss_sales:connection_registered'
MOCK_STORE, REAL_STORE = '420000000001', '420000000002'
check, timed, results, timings, numbers = s2.check, s2.timed, s2.results, s2.timings, s2.numbers
shells = []  # the shell actions that ran, in order
reports = []  # the reports of the control planes started in this process, as text


def shell6(action, payload):
    """Run shell_live.py inside `odoo-bin shell` of the customer database, as the store manager."""
    shells.append(action)
    name = f'{len(shells):02d}-{action}'
    source = (f'PAYLOAD = {json.dumps(json.dumps(dict(payload, action=action)))}\n' + s2.PRELUDE.read_text(encoding='utf-8') + '\n'
              + (HERE / 'shell_live.py').read_text(encoding='utf-8'))
    command = [s2.PY_ODOO, str(ROOT / 'odoo-bin'), 'shell', '-c', str(ROOT / '.local' / 'smb-os' / 'odoo.conf'), '-d', DATABASE,
               '--db-filter', f'^{DATABASE}$', '--no-http', '--logfile', str(WORK / f'shell-{name}.log')]
    with open(WORK / f'shell-{name}.stderr.log', 'ab') as stderr:
        done = subprocess.run(command, input=source, text=True, encoding='ascii', stdout=subprocess.PIPE, stderr=stderr, cwd=ROOT, timeout=1800)
    lines = [line for line in done.stdout.splitlines() if line.startswith(s2.MARKER)]
    if done.returncode or not lines:
        raise SystemExit(f'odoo shell {name} failed (exit {done.returncode}); see {WORK / f"shell-{name}.stderr.log"}')
    return json.loads(lines[-1][len(s2.MARKER):])['result']


def judged(plane):
    """The acceptance of the customer by a control plane in this process: (verdicts, details) by item key."""
    report = asdict(plane.run_acceptance.execute(AcceptanceRequest(TENANT)))
    reports.append(json.dumps(report, default=str, ensure_ascii=False))
    return ({s4.key_of(item): item['verdict'] for item in report['items']}, {s4.key_of(item): item['detail'] for item in report['items']})


def live_counts(plane, providers):
    stores = plane._admin.read_acceptance_facts(DATABASE, (), (), providers).stores
    return [store.live_connections for store in stores]


def rows_by_mode():
    return dict(s2.sql(DATABASE, 'SELECT mode, count(*) FROM smb_provider_connection GROUP BY mode'))


def main():
    began = time.monotonic()
    os.environ['LANGSMITH_TRACING'] = 'false'
    os.environ['LANGCHAIN_TRACING_V2'] = 'false'
    s2.tenant_runtime.resolve_localhost_names()
    WORK.mkdir(parents=True)
    owner_password = random_text.token_urlsafe(18)
    keys = {'access_key': s2.mock_toss_place.ACCESS_KEY, 'secret_key': s2.mock_toss_place.SECRET_KEY}
    plane, passed = None, False
    try:
        s4.cli('secret-key-new', '--out', str(KEY_FILE))
        os.environ[KEY_FILE_VARIABLE] = str(KEY_FILE)  # from here on this process and every process it starts use the encrypted store
        plane = s2.plane_for(s2.CONTROL, s2.RUNTIME, WORK)
        timed('init-control', lambda: s4.cli('init-control'))

        # ---- 1. the package and the customer environment
        package_file = WORK / f'{TENANT}-r1.json'
        s4.cli('package-draft', '--tenant', TENANT, '--bundles', 'inventory.stock,pos.toss_sales,sales.orders', '--out', str(package_file))
        spec = json.loads(package_file.read_text(encoding='utf-8'))
        created = timed('provision the package', lambda: s4.cli('provision', '--package', str(package_file), '--request-key', f'live-{TENANT}'))
        check('the drafted package carries the connector the bundle offers, and the customer environment is active',
              spec['connectors'] == ['toss_place'] and created['tenant']['status'] == 'active', spec['connectors'])
        setup = shell6('setup', {'owner_password': owner_password, 'store_name': 'Seongsu store 1'})
        store_ref = setup['store_ref']

        # ---- 2. the entry as it ships
        verdicts, details = timed('acceptance with the entry as it ships', lambda: s4.accept('as shipped, no connection'))
        check('the entry as it ships (orders, catalog, payments unverified; webhook unsupported) gives no item for a real connection, and the old check fails',
              LIVE not in verdicts and verdicts[OLD] == 'failed', sorted(key for key in verdicts if 'connection' in key))

        # ---- 3. a provider that a real account has verified
        folder = WORK / 'verified-addons' / 'agentic_smb_pos_sales' / 'providers'
        folder.mkdir(parents=True)
        entry = json.loads((ROOT / 'custom_addons' / 'agentic_smb_pos_sales' / 'providers' / 'toss_place.json').read_text(encoding='utf-8'))
        for capability in ('orders', 'catalog'):
            entry['capabilities'][capability]['state'] = 'available'
        (folder / 'toss_place.json').write_text(json.dumps(entry, ensure_ascii=False, indent=2), encoding='utf-8')
        verified = ControlPlane(replace(plane.settings, provider_addon_dirs=(WORK / 'verified-addons',)))

        verdicts, details = timed('acceptance, provider verified, no connection', lambda: judged(verified))
        check('a verified provider adds the item, and a store without a connection fails it by name',
              verdicts[LIVE] == 'failed' and setup['store_name'] in details[LIVE] and 'toss_place' in details[LIVE], details[LIVE])

        s4.register(store_ref, keys, merchant=MOCK_STORE, mode='mock_contract')
        verdicts, details = timed('acceptance, provider verified, mock connection', lambda: judged(verified))
        check('the operator\'s connection to the mock store passes the old check and fails the item for a real connection',
              verdicts[OLD] == 'passed' and verdicts[LIVE] == 'failed' and rows_by_mode() == {'mock_contract': 1}, rows_by_mode())

        # ---- 4. the counts
        before = plane.databases.fingerprint(DATABASE).to_dict()
        asked, nobody = live_counts(plane, ('toss_place', 'sample_pos')), live_counts(plane, ())
        after = plane.databases.fingerprint(DATABASE).to_dict()
        check('the counts are made for each provider that was asked about, the mock connection is not counted, and nothing was written',
              asked == [{'toss_place': 0, 'sample_pos': 0}] and nobody == [{}] and before == after, f'{asked} {nobody}')

        # ---- 5. a connection that reads the real store
        live = shell6('connect', {'store_ref': store_ref, 'provider': 'toss_place', 'name': 'Toss POS (real store)', 'merchant': REAL_STORE,
                                  'mode': 'live_readonly', 'credential_ref': 'control:connector/toss_place/r_' + REAL_STORE, 'verified': True})
        check('Odoo takes a connection that reads the real store once the provider is verified, and keeps the name of the keys only',
              live['mode'] == 'live_readonly' and live['credential_ref'] == 'control:connector/toss_place/r_' + REAL_STORE
              and rows_by_mode() == {'mock_contract': 1, 'live_readonly': 1}, rows_by_mode())
        counted = live_counts(plane, ('toss_place', 'sample_pos'))
        verdicts, details = timed('acceptance, provider verified, real connection', lambda: judged(verified))
        check('the real connection is counted for its provider only, and the item passes',
              counted == [{'toss_place': 1, 'sample_pos': 0}] and verdicts[LIVE] == 'passed' and verdicts[OLD] == 'passed', counted)

        verdicts, details = timed('acceptance with the entry as it ships, real connection present', lambda: s4.accept('as shipped, real connection'))
        check('judged by the entry as it ships, the same database has no item again: the item follows the registry and never the data',
              LIVE not in verdicts and verdicts[OLD] == 'passed', sorted(key for key in verdicts if 'connection' in key))

        # ---- 6. no key in a report or a log
        written = [path for path in WORK.rglob('*') if path.is_file() and 'keys' not in path.relative_to(WORK).parts]
        text = ''.join(reports) + ''.join(path.read_text(encoding='utf-8', errors='replace') for path in written)
        leaked = [name for name, value in keys.items() if value in text]
        check('no provider key is in a report, a command output or a log', not leaked and len(reports) == 3 and len(written) > 10,
              f'{len(reports)} reports, {len(written)} files')
        numbers['commands'] = s4.calls
        numbers['shells'] = shells
        passed = True
    finally:
        timings['whole run'] = round(time.monotonic() - began, 1)
        if plane is None:
            plane = s2.plane_for(s2.CONTROL, s2.RUNTIME, WORK)
        # when a check failed the logs say what happened, so the work folder stays; the databases go
        s2.drop_everything(plane, TENANT, DATABASE, s2.CONTROL, s2.RUNTIME, WORK if passed else WORK / 'nothing')
        OUT.write_text(json.dumps({'checks': results, 'timings_seconds': timings, 'numbers': numbers, 'tenant': TENANT},
                                  indent=2, default=str, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'ALL {len(results)} CHECKS PASSED' if passed and all(results.values()) else 'SOME CHECKS FAILED')


if __name__ == '__main__':
    main()
