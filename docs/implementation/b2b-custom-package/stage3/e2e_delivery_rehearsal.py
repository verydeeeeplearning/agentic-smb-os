"""Stage 3 rehearsal: one example customer from the request list to an accepted customer environment.

What runs: the control plane through its COMMAND LINE on a scratch control database (bundles, package-draft, package-validate,
provision, connector-register, acceptance, acceptances) with the encrypted secret store (a key file made for this run), one
customer database created from the drafted package, a real Odoo server, the model
gateway with the REAL provider, a mock Toss Place store, and the people of the customer played by the shell scripts of stage 2
and 3 (they do what the store manager does on the screens). No real store, payment or message is involved.

The delivery steps and what the acceptance command says after each of them:
  1. the request list of the customer (rehearsal/mapping.json) is mapped to bundles; one request has no bundle and is left out;
  2. `package-draft` adds the bundles the asked ones need; `package-validate` says what the package installs;
  3. `provision --package` creates the customer environment; `acceptance` is REJECTED: the control plane's part (modules, tool
     packs, setup) passes, everything people still have to do fails;
  4. the manager creates the store with the service accounts and the operator registers the provider connection with the
     keys of the mock store (`connector-register`, since stage 4): five more checks pass;
  5. the service accounts are taken out of the store: exactly their two checks fail, by name; they are put back;
  6. the products are mapped and one business day is collected: the collection checks pass;
  7. the trial run with the real model is verified and the manager publishes: only the schedule check is left;
  8. an Odoo that cannot be started leaves the acceptance INCOMPLETE (nothing fails, nothing it could not read passes);
  9. the manager switches the schedule on and the schedule service serves the customer; `acceptance` exits 0 with ACCEPTED,
     and reading the facts changed nothing in the
     customer database (same fingerprint before and after; the Odoo server is stopped for that comparison);
 10. `acceptances` lists every run, oldest first.

Usage (repo root): .venv-smb-agent/Scripts/python.exe docs/implementation/b2b-custom-package/stage3/e2e_delivery_rehearsal.py [--keep]
Needs: local PostgreSQL (54329), the template smb_os_tpl_core with the current addon code, free ports 8071, 8191 and 18877,
the model key file. It makes one real model call. Everything it creates has a scratch name and is removed at the end; with
--keep the customer database and its control database stay for a look in the browser, and `--drop-kept` removes them later.
"""

import contextlib
import json
import os
import secrets as random_text
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).parent
ROOT = HERE.parents[3]
sys.path[:0] = [str(HERE.parent / 'stage2'), str(ROOT)]

import e2e_delivered_workflow as s2  # noqa: E402  (the helpers and the scratch names of the stage 2 check)
from saas.application.dtos import AcceptanceRequest  # noqa: E402
from saas.infrastructure.composition import KEY_FILE_VARIABLE, ControlPlane  # noqa: E402

TENANT, DATABASE, WORK = s2.TENANT, s2.DATABASE, s2.WORK
OUT = HERE / 'result-e2e-delivery-rehearsal.json'
MAPPING = HERE / 'rehearsal' / 'mapping.json'
WORKFLOW = 'pos.daily_close'
CONTROL_PART = ['platform.core:modules_installed', 'platform.core:setup_done', 'sales.orders:modules_installed', 'inventory.stock:modules_installed',
                'inventory.stock:setup_done', 'pos.toss_sales:modules_installed', 'pos.toss_sales:tool_packs_enabled',
                'pos.toss_sales:setup_done']
STORE_PART = ['platform.core:store_ready', 'platform.core:run_account_joined', 'pos.toss_sales:collect_account_joined',
              'pos.toss_sales:connection_registered', f'pos.toss_sales:workflow_installed:{WORKFLOW}']
ACCOUNTS = ['platform.core:run_account_joined', 'pos.toss_sales:collect_account_joined']
COLLECTED = ['pos.toss_sales:catalog_collected', 'pos.toss_sales:orders_collected', 'pos.toss_sales:day_reconciled']
PUBLISHED, SCHEDULED = f'pos.toss_sales:workflow_published:{WORKFLOW}', f'pos.toss_sales:schedule_enabled:{WORKFLOW}'
EVERYTHING = sorted([*CONTROL_PART, *STORE_PART, *COLLECTED, PUBLISHED, SCHEDULED])
check, timed, results, timings, numbers = s2.check, s2.timed, s2.results, s2.timings, s2.numbers
calls = []  # the command lines that ran, in order


def cli(*arguments, expect=0, stdin=None):
    """One command of the control plane, started the way an operator starts it. Returns what it printed as JSON."""
    command = [s2.PY_AGENT, '-X', 'utf8', '-m', 'saas.infrastructure.cli', '--control-database', s2.CONTROL, '--runtime-database', s2.RUNTIME,
               '--backup-dir', str(WORK / 'backups'), *arguments]
    started = time.monotonic()
    done = subprocess.run(command, cwd=ROOT, input=stdin, capture_output=True, text=True, encoding='utf-8', timeout=1800,
                          env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8'))
    name = f'cli-{len(calls) + 1:02d}-{arguments[0]}'
    calls.append({'command': arguments[0], 'exit': done.returncode, 'seconds': round(time.monotonic() - started, 1)})
    (WORK / f'{name}.log').write_text(done.stdout + '\n--- stderr\n' + done.stderr, encoding='utf-8')
    if done.returncode != expect:
        raise SystemExit(f'{arguments[0]} ended with exit {done.returncode}, expected {expect}; see {WORK / name}.log')
    return json.loads(done.stdout) if done.stdout.strip() else None


def shell3(action, payload, name=None):
    """Run shell_rehearsal.py inside `odoo-bin shell` of the customer database."""
    name = name or action
    source = (f'PAYLOAD = {json.dumps(json.dumps(dict(payload, action=action)))}\n' + s2.PRELUDE.read_text(encoding='utf-8') + '\n'
              + (HERE / 'shell_rehearsal.py').read_text(encoding='utf-8'))
    command = [s2.PY_ODOO, '-X', 'utf8', str(ROOT / 'odoo-bin'), 'shell', '-c', str(ROOT / '.local' / 'smb-os' / 'odoo.conf'), '-d', DATABASE,
               '--db-filter', f'^{DATABASE}$', '--no-http', '--logfile', str(WORK / f'shell-{name}.log')]
    with open(WORK / f'shell-{name}.stderr.log', 'ab') as stderr:
        done = subprocess.run(command, input=source, text=True, encoding='utf-8', stdout=subprocess.PIPE, stderr=stderr, cwd=ROOT, timeout=1800)
    lines = [line for line in done.stdout.splitlines() if line.startswith(s2.MARKER)]
    if done.returncode or not lines:
        raise SystemExit(f'odoo shell {name} failed (exit {done.returncode}); see {WORK / f"shell-{name}.stderr.log"}')
    return json.loads(lines[-1][len(s2.MARKER):])['result']


def key_of(item):
    return f"{item['owner']}:{item['check']}" + (f":{item['subject']}" if item['subject'] else '')


def accept(step, expect):
    """Run the acceptance command and return {check: verdict}, the report, and the checks that did not pass."""
    report = timed(f'acceptance {step}', lambda: cli('acceptance', '--tenant', TENANT, expect=expect))
    verdicts = {key_of(item): item['verdict'] for item in report['items']}
    numbers.setdefault('acceptance runs', []).append({
        'step': step, 'outcome': report['outcome'], 'passed': report['passed'], 'failed': report['failed'], 'unknown': report['unknown'],
        'not passed': {key_of(item): item['detail'] for item in report['items'] if item['verdict'] != 'passed'}})
    return verdicts, report, sorted(key for key, verdict in verdicts.items() if verdict != 'passed')


def main():
    if '--drop-kept' in sys.argv:
        return s2.drop_kept()
    keep, began = '--keep' in sys.argv, time.monotonic()
    os.environ['LANGSMITH_TRACING'] = 'false'
    os.environ['LANGCHAIN_TRACING_V2'] = 'false'
    s2.tenant_runtime.resolve_localhost_names()
    WORK.mkdir(parents=True)
    # Provider keys are kept in the encrypted secret store only, so the rehearsal makes a key file and names it for this
    # process and for every command it starts.
    ControlPlane.new_secret_key(WORK / 'keys' / 'secret-store.key')
    os.environ[KEY_FILE_VARIABLE] = str(WORK / 'keys' / 'secret-store.key')
    plane = s2.plane_for(s2.CONTROL, s2.RUNTIME, WORK)
    traces, store_server, source, owner_password, passed = [], None, None, random_text.token_urlsafe(18), False
    try:
        timed('init-control', lambda: cli('init-control'))

        # ---- 1. the request list and the mapping to bundles
        mapping = json.loads(MAPPING.read_text(encoding='utf-8'))
        sold = {bundle['bundle_id']: bundle for bundle in cli('bundles')}
        asked = sorted({bundle for request in mapping['requests'] for bundle in request['bundles']})
        unmapped = [request for request in mapping['requests'] if not request['bundles']]
        check('every bundle the mapping names is one that is sold, and a request without a bundle carries the decision made about it',
              asked == ['inventory.stock', 'pos.toss_sales', 'sales.orders'] and set(asked) <= set(sold)
              and [request['id'] for request in unmapped] == ['Q5'] and all(request.get('decision') for request in unmapped), asked)

        # ---- 2. the package: drafted from the mapping, then checked
        package_file = WORK / f'{TENANT}-r1.json'
        draft = cli('package-draft', '--tenant', TENANT, '--bundles', ','.join(asked), '--model-budget-micro-usd',
                    str(mapping['limits']['model_budget_micro_usd']), '--out', str(package_file))
        check('the draft adds the Agent platform nobody asked for, keeps the catalog order and takes the delivered workflow of the POS bundle',
              draft['added_bundles'] == ['platform.core']
              and draft['package']['bundles'] == ['platform.core', 'sales.orders', 'inventory.stock', 'pos.toss_sales']
              and draft['package']['workflows'] == [WORKFLOW] and json.loads(package_file.read_text(encoding='utf-8')) == draft['package'],
              draft['added_bundles'])
        cli('package-draft', '--tenant', TENANT, '--bundles', ','.join(asked), '--out', str(package_file), expect=2)
        check('drafting again never replaces the package file', json.loads(package_file.read_text(encoding='utf-8')) == draft['package'])
        closure = cli('package-validate', '--file', str(package_file))
        check('the package file validates: the POS tool pack, setup steps and the workflow',
              (closure['tool_packs'], closure['setup'], closure['workflows']) ==
              (['pos.sales'], ['company_currency_krw', 'warehouse', 'korean_language', 'owner_role'], [WORKFLOW])
              and closure['module_count'] > 20, closure['module_count'])
        numbers['package'] = {'bundles': draft['package']['bundles'], 'module_count': closure['module_count']}

        # ---- 3. the customer environment, and the first acceptance
        created = timed('provision the package', lambda: cli('provision', '--package', str(package_file), '--request-key', f'rehearsal-{TENANT}'))
        check('the customer environment is active on revision 1 of the drafted package',
              created['created'] and (created['tenant']['status'], created['tenant']['package_revision']) == ('active', 1), created['tenant'])
        verdicts, report, open_checks = accept('right after creation', 4)
        check('right after creation the acceptance is rejected: what the control plane did passes, what people still have to do fails',
              report['outcome'] == 'rejected' and sorted(verdicts) == EVERYTHING and report['unknown'] == 0
              and sorted(key for key, verdict in verdicts.items() if verdict == 'passed') == sorted(CONTROL_PART), open_checks)
        check('each failed check says that the customer has no store yet',
              all('no active store' in item['detail'] for item in report['items'] if item['verdict'] == 'failed'))

        # ---- the services: the model gateway with the real provider, one Odoo server, the mock store
        gateway = s2.start('gateway', [s2.PY_AGENT, '-m', 'saas.infrastructure.cli', '--control-database', s2.CONTROL, '--runtime-database',
                                       s2.RUNTIME, 'gateway', '--port', str(s2.GATEWAY_PORT)])
        s2.start('odoo', [s2.PY_ODOO, str(ROOT / 'odoo-bin'), '-c', str(ROOT / '.local' / 'smb-os' / 'odoo.conf'), '-d', DATABASE,
                          '--db-filter', '^smb_os_t_%d$', '--http-port', str(s2.ODOO_PORT), '--without-demo=true',
                          '--logfile', str(WORK / 'odoo-server.log')])
        s2.mock_toss_place.rows_for = s2.dated_rows
        store_server = s2.DatedStore(('127.0.0.1', s2.MOCK_PORT))
        threading.Thread(target=lambda: store_server.serve_forever(poll_interval=0.05), daemon=True).start()
        source = s2.TossPlaceClient(s2.mock_toss_place.ACCESS_KEY, s2.mock_toss_place.SECRET_KEY, s2.mock_toss_place.MERCHANT_REF,
                                    mode='mock_contract', base_url=f'http://127.0.0.1:{s2.MOCK_PORT}', allowed_mock_ports=(s2.MOCK_PORT,),
                                    raw_directory=WORK / 'raw')

        # ---- 4. the manager creates the store with the service accounts; the operator registers the connection
        setup = s2.shell('setup', {'owner_password': owner_password, 'merchant': s2.mock_toss_place.MERCHANT_REF, 'catalog': s2.CATALOG,
                                   'connect': False})
        registered = cli('connector-register', '--tenant', TENANT, '--store', setup['store_ref'], '--provider', 'toss_place',
                         '--merchant-ref', s2.mock_toss_place.MERCHANT_REF, '--name', 'Toss POS (mock store)', '--mode', 'mock_contract',
                         stdin=json.dumps({'access_key': s2.mock_toss_place.ACCESS_KEY, 'secret_key': s2.mock_toss_place.SECRET_KEY}))
        definition, connection = setup['definitions'][0]['definition_ref'], registered['connection_ref']
        verdicts, report, open_checks = accept('after the store and the connection', 4)
        check('with the store, its members and the connection, five more checks pass and the collection and publication checks are left',
              open_checks == sorted([*COLLECTED, PUBLISHED, SCHEDULED]) and report['unknown'] == 0, open_checks)

        # ---- 5. service accounts that are not members of the store
        left = shell3('members', {'store_ref': setup['store_ref'], 'joined': False}, 'members-out')
        verdicts, report, open_checks = accept('service accounts taken out of the store', 4)
        details = {key_of(item): item['detail'] for item in report['items']}
        check('taking the service accounts out of the store fails exactly their two checks, and each names the account and the store',
              left['members'] == ['e2e_store_manager'] and open_checks == sorted([*ACCOUNTS, *COLLECTED, PUBLISHED, SCHEDULED])
              and 'svc_control_worker' in details[ACCOUNTS[0]] and 'svc_operations_worker' in details[ACCOUNTS[1]]
              and all(left['name'] in details[key] for key in ACCOUNTS), {key: details[key] for key in ACCOUNTS})
        back = shell3('members', {'store_ref': setup['store_ref'], 'joined': True}, 'members-in')
        check('the manager puts the service accounts back', back['members'] == ['e2e_store_manager', 'svc_control_worker', 'svc_operations_worker'])

        # ---- 6. the products are mapped and one business day is collected
        s2.days['first'], s2.days['second'] = s2.business_days(setup['timezone'])
        timed('wait for the Odoo server', lambda: s2.wait_until(lambda: s2.answers(s2.URL + '/web/login'), 300, 'the Odoo server'))
        s2.wait_until(lambda: gateway.poll() is None and s2.answers(s2.GATEWAY + '/healthz'), 60, 'the gateway')
        keys = {role: plane.secrets.get(TENANT, f'service/{role}').reveal() for role in ('control_worker', 'operations_worker')}
        operator = s2.PosSalesClient({'url': s2.URL, 'operations_worker_key': keys['operations_worker']})
        operator.log = lambda event, **values: None
        s2.shell('map', {'connection_ref': connection, 'products': setup['products']})
        first_sync = timed('collect one business day', lambda: s2.sync_day(operator, source, connection, s2.days['first']))
        verdicts, report, open_checks = accept('after the first collection', 4)
        check('after the first collection the catalog, order and reconciliation checks pass; publication and the schedule are left',
              first_sync['outcome'] in ('matched', 'needs_review') and open_checks == sorted([PUBLISHED, SCHEDULED]), open_checks)

        # ---- 7. the trial run with the real model, and publication
        trial = s2.shell('trial', {'definition_ref': definition, 'connection_ref': connection, 'business_date': s2.days['first']})
        traces.append(trial['run_ref'])

        def acceptance_run():
            with s2.tenant_runtime.serving({'assignment': {'tenant_id': TENANT}}, address_message='', workload='pack:' + trial['run_ref'].lower(),
                                           roles=('control_worker',), plane=plane) as served, \
                    (WORK / 'acceptance-worker.log').open('w', encoding='utf-8') as output, contextlib.redirect_stdout(output):
                s2.pack_worker.run_pack(SimpleNamespace(run=trial['run_ref']), served.settings)

        timed('trial run (real model through the gateway)', acceptance_run)
        row, model_calls, _drafts = s2.run_row(trial['run_ref'])
        published = s2.shell('publish', {'definition_ref': definition, 'store_ref': setup['store_ref']})
        check('the trial run was verified with the real model and the manager published the workflow',
              row[1:3] == ('verified', 'real') and s2.settled(model_calls) and published['ok'], (row[1:3], published.get('code')))
        numbers['trial run'] = [{'input_tokens': call[1], 'output_tokens': call[2], 'micro_usd': call[3]} for call in model_calls]
        verdicts, report, open_checks = accept('after publication', 4)
        last = report['items'][-1]['detail']
        check('after publication only the schedule check is left, and it names the store by its name', open_checks == [SCHEDULED]
              and 'switched on' in last and last.endswith(left['name']) and setup['store_ref'] not in last, last)

        # ---- 8. an Odoo that cannot be asked
        broken = ControlPlane(replace(plane.settings, odoo_python=WORK / 'no-such-python.exe'))
        unread = broken.run_acceptance.execute(AcceptanceRequest(TENANT))
        by_verdict = {verdict: sorted(key_of({'owner': item.owner, 'check': item.check, 'subject': item.subject}) for item in unread.items
                                      if item.verdict == verdict) for verdict in ('passed', 'failed', 'unknown')}
        check('when Odoo cannot be started the acceptance is incomplete: the modules read from the database pass, nothing fails, '
              'and nothing that could not be read passes',
              unread.outcome == 'incomplete' and by_verdict['failed'] == [] and 'could not be started' in (unread.facts_error or '')
              and by_verdict['passed'] == sorted(key for key in EVERYTHING if key.endswith(':modules_installed'))
              and len(by_verdict['unknown']) == len(EVERYTHING) - 4, (unread.outcome, unread.facts_error))

        # ---- 9. the schedule is switched on: the schedule service serves the customer, and the acceptance passes
        schedule = published['schedules'][0]['schedule_ref']
        s2.shell('enable', {'schedule_ref': schedule})
        config = WORK / 'schedule-service.json'
        config.write_text(json.dumps({'cell': {'control_plane': {'control_database': s2.CONTROL, 'gateway_url': s2.GATEWAY,
                                                                 'odoo_url_template': f'http://{{tenant_id}}.localhost:{s2.ODOO_PORT}'}},
                                      'mock_providers': {'toss_place': {'port': s2.MOCK_PORT}}}), encoding='utf-8')
        served = timed('service pass once the schedule is on', lambda: s2.service_pass('schedule-on', config))
        check('the schedule service serves the customer; nothing is due on the day the schedule was switched on',
              (served['status'], served['outcomes']) == ('served', []), served)
        # The Odoo server and the gateway stop here, so that nothing but the acceptance command touches the customer database
        # between the two fingerprints. The acceptance command starts its own Odoo process and needs neither of them.
        for process in s2.processes:
            process.terminate()
        for process in s2.processes:
            process.wait(timeout=60)
        before = timed('fingerprint before', lambda: plane.databases.fingerprint(DATABASE).to_dict())
        verdicts, report, open_checks = accept('after the schedule was switched on', 0)
        after = timed('fingerprint after', lambda: plane.databases.fingerprint(DATABASE).to_dict())
        check('with the schedule on, all acceptance checks pass and the environment is accepted',
              (report['outcome'], report['passed'], report['failed'], report['unknown'], open_checks)
              == ('accepted', len(EVERYTHING), 0, 0, []), report)
        differing = sorted(table for table in after['table_counts'] if after['table_counts'][table] != before['table_counts'].get(table))
        check('reading the facts changed nothing in the customer database: every table has the same rows, the checked tables the same content',
              after == before and len(before['table_counts']) > 300 and len(before['checksums']) > 20,
              f"{len(before['table_counts'])} tables, {len(before['checksums'])} checksums, differing {differing}")
        numbers['final report'] = report
        numbers['fingerprint'] = {'tables': len(before['table_counts']), 'checksummed tables': len(before['checksums'])}

        # ---- 10. the history
        history = cli('acceptances', '--tenant', TENANT)
        shown = cli('package-show', '--tenant', TENANT)
        check('every run was kept, oldest first, each for revision 1 of the package that was applied',
              [(item['outcome'], item['failed'], item['unknown']) for item in history]
              == [('rejected', 10, 0), ('rejected', 5, 0), ('rejected', 7, 0), ('rejected', 2, 0), ('rejected', 1, 0),
                  ('incomplete', 0, len(EVERYTHING) - 4),
                  ('accepted', 0, 0)]
              and {(item['revision'], item['digest']) for item in history} == {(1, shown['revisions'][0]['digest'])}
              and [item['checked_at'] for item in history] == sorted(item['checked_at'] for item in history),
              [(item['outcome'], item['failed'], item['unknown']) for item in history])

        # ---- secrets
        for handle in s2.files:
            handle.close()
        provider_key = (ROOT / '.local' / 'smb-os' / 'i3' / 'model.env').read_text(encoding='utf-8').split('=', 1)[1].strip()
        needles = [*keys.values(), plane.secrets.get(TENANT, 'gateway_token').reveal(), plane.secrets.get(TENANT, 'admin_password').reveal(),
                   provider_key, owner_password]
        written = [path for path in WORK.rglob('*') if path.is_file() and path.suffix in ('.log', '.jsonl', '.json')]
        written += [s2.pack_worker.DIRECTORY / 'traces' / (reference + '.jsonl') for reference in traces]
        written += sorted((ROOT / '.local' / 'smb-os' / 'tenants').glob(f'{DATABASE}*'))
        leaked = [path.name for path in written if path.exists() and any(needle in path.read_text(encoding='utf-8', errors='replace') for needle in needles)]
        check('no service key, gateway token, administrator password, provider key or manager password is in a command output, a log or a trace',
              len(written) > 20 and not leaked, f'{len(written)} files, found {leaked}')
        for name, database in (('customer', DATABASE), ('control', s2.CONTROL), ('runtime', s2.RUNTIME)):
            found, table_count = timed(f'scan the {name} database', lambda database=database: s2.tables_holding(database, needles))
            check(f'none of them is in any table of the {name} database', table_count > 0 and not found, f'{table_count} tables, found {found}')
        numbers['commands'] = calls
        passed = True
    finally:
        if source is not None:
            s2.quietly(source.close)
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
        for reference in traces:
            (s2.pack_worker.DIRECTORY / 'traces' / (reference + '.jsonl')).unlink(missing_ok=True)
        timings['whole run'] = round(time.monotonic() - began, 1)
        if keep and passed:
            (WORK / 'owner-password.txt').write_text(owner_password, encoding='utf-8')
            s2.KEPT.write_text(json.dumps({'tenant': TENANT, 'database': DATABASE, 'control': s2.CONTROL, 'runtime': s2.RUNTIME, 'work': str(WORK),
                                           'login': 'e2e_store_manager', 'password_file': str(WORK / 'owner-password.txt')}, indent=2),
                               encoding='utf-8')
            print(f'kept {DATABASE}; sign-in data in {s2.KEPT}', flush=True)
        else:  # when a check failed the logs say what happened, so the work folder stays; the databases go
            s2.drop_everything(plane, TENANT, DATABASE, s2.CONTROL, s2.RUNTIME, WORK if passed else WORK / 'nothing')
        OUT.write_text(json.dumps({'checks': results, 'timings_seconds': timings, 'numbers': numbers, 'tenant': TENANT},
                                  indent=2, default=str, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'ALL {len(results)} CHECKS PASSED' if passed and all(results.values()) else 'SOME CHECKS FAILED')


if __name__ == '__main__':
    main()
