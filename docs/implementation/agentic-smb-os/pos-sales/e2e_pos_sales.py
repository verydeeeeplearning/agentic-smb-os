"""End-to-end check of POS sales: the mock store, the collection worker, real Odoo documents, and a real model writing the close note.

What runs: a scratch clone of the upgraded test database, a real Odoo server on it, the mock Toss Place store over HTTP
(dev/smb_os/mock_toss_place.py, scenario `retail`), the collection worker of this repository (dev/smb_os/sync_pos_sales.py)
with the service key of the store, and the generic pack worker (dev/smb_os/pack_worker.py) with the REAL model (the key in
.local/smb-os/i3/model.env, as in the earlier real-model checks). No real store, payment or message is involved.

What it shows:
  day sync 1   before any product mapping: the orders and the catalog are stored, nothing becomes a sales order, and the
               reconciliation says so order by order
  day sync 2   after the owner mapped the product codes: the two ready orders become two confirmed sales orders with the
               provider's totals, their deliveries reduce the stock, and no invoice or accounting entry is created
  day sync 3   the same day again: no document is added
  run A        the real model reads the frozen reconciliation and writes the close note; the server accepts it only because it
               repeats the reconciliation; the run is verified and nothing but the draft is created
  run B        a manager cancels a sales order in Odoo; the reconciliation is now older than the documents and the run is
               refused before a model is called
  run C        after the day is reconciled again, a fixture model writes the note and the run is verified
  timing       100 orders of another day are ingested, projected and reconciled in one Odoo process

Usage (repo root): .venv-smb-agent/Scripts/python.exe docs/implementation/agentic-smb-os/pos-sales/e2e_pos_sales.py
Needs: local PostgreSQL (54329), the database smb_os_test with agentic_smb_pos_sales installed and upgraded, free port 8071,
the model key file. Everything it creates has a scratch name and is removed at the end.
"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from uuid import uuid4

import psycopg
import requests
from langgraph.checkpoint.postgres import PostgresSaver
from langsmith import tracing_context

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / 'dev' / 'smb_os'), str(ROOT / 'custom_addons' / 'agentic_smb_pos_sales'), str(ROOT)]

import pack_worker  # noqa: E402
from mock_toss_place import ACCESS_KEY, MERCHANT_REF, SECRET_KEY, MockTossServer  # noqa: E402
from saas.infrastructure.postgres_tenant_database import PostgresTenantDatabase  # noqa: E402
from sync_pos_sales import PosSalesClient, sync_day  # noqa: E402
from smb_runtime.tests.test_pack_worker import make_model  # noqa: E402  (the explicit fixture model)
from toss_place import TossPlaceClient  # noqa: E402

PY_ODOO = str(ROOT / '.venv-smb' / 'Scripts' / 'python.exe')
CONNECTION = dict(host='127.0.0.1', port=54329, user='smb_os')
FILESTORE = ROOT / '.local' / 'smb-os' / 'odoo-data' / 'filestore'
SOURCE = 'smb_os_test'
KR_BOOKS = '--kr-books' in sys.argv
P7_REPEAT = '--p7-repeat' in sys.argv
P7_RECOVERY = '--p7-recover' in sys.argv
SCOPED_READS = P7_REPEAT or '--scoped-reads' in sys.argv
SUFFIX = uuid4().hex[:6]
DATABASE, RUNTIME = f'smb_os_t_pose2e{SUFFIX}', f'smb_os_rt_pose2e_{SUFFIX}'
PORT = 8083 if KR_BOOKS or SCOPED_READS else 8071
URL = f'http://127.0.0.1:{PORT}'
WORK = ROOT / '.local' / 'smb-os' / 'pos-sales-e2e' / SUFFIX
HERE = Path(__file__).parent
OUT = (WORK.parent / f'{SUFFIX}-result-scoped-reads.json' if SCOPED_READS else
       WORK.parent / f'{SUFFIX}-result-kr-books.json' if KR_BOOKS else HERE / 'result-e2e-pos-sales.json')
PRELUDE = ROOT / 'saas' / 'infrastructure' / 'odoo_scripts' / '_prelude.py'
MARKER = 'SAAS_RESULT:'
DAY = '2026-11-06'            # the mock orders were created at 09:00 UTC on this day, which is 18:00 in Seoul
POLICY, RECONCILIATION = 'read_pos_sales_policy', 'read_pos_sales_reconciliation'
# The tables a document, a payment, a stock move or an outgoing message would land in.
BUSINESS = ['account\\_%', 'sale\\_%', 'purchase\\_%', 'stock\\_%', 'pos\\_%', 'payment\\_%']
# Tables that may grow while a pack run happens: its model calls, its draft, its trace and the request records.
RUN_TABLES = {'smb_pack_call', 'smb_tool_draft', 'smb_control_event', 'smb_control_request', 'smb_idempotency_record'}
results, timings, numbers = {}, {}, {}
processes, files = [], []


class QuietClient(PosSalesClient):
    """The real client of both workers. It keeps the routes it called and prints nothing."""

    def __init__(self, settings):
        super().__init__(settings)
        self.sent = []

    def log(self, event, **values):
        pass

    def request(self, namespace, reference, action, body=None, key=None, role='worker'):
        self.sent.append((namespace, action))
        return super().request(namespace, reference, action, body, key, role)


def check(name, condition, detail=''):
    results[name] = bool(condition)
    print(('PASS ' if condition else 'FAIL ') + name + (f'  [{detail}]' if detail != '' else ''), flush=True)
    if not condition:
        raise SystemExit(f'check failed: {name} {detail}')


def sql(database, statement, *params):
    with psycopg.connect(dbname=database, autocommit=True, **CONNECTION) as connection:
        cursor = connection.execute(statement, params or None)
        return cursor.fetchall() if cursor.description else []


def quietly(action, *arguments):
    try:
        action(*arguments)
    except Exception as error:
        print(f'clean-up step {getattr(action, "__name__", action)} failed: {type(error).__name__}: {error}', flush=True)


def shell(action, payload, name=None):
    """Run shell_e2e.py inside `odoo-bin shell` of the scratch database and return what it emitted."""
    name = name or action
    data = dict(payload, action=action)
    source = f'PAYLOAD = {json.dumps(json.dumps(data))}\n' + PRELUDE.read_text(encoding='utf-8') + '\n' + (HERE / 'shell_e2e.py').read_text(encoding='utf-8')
    # The shell reads its script from stdin in the console encoding of Windows, so non-ASCII text is sent as \uXXXX escapes.
    source = source.encode('ascii', 'backslashreplace').decode('ascii')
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


def wait_until(condition, seconds, what):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.5)
    raise SystemExit(f'timed out waiting for {what}')


def counts(patterns):
    tables = [row[0] for row in sql(DATABASE, "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND (tablename LIKE ANY (%s) OR tablename IN ('mail_message', 'mail_mail'))", patterns)]
    return {table: sql(DATABASE, f'SELECT count(*) FROM "{table}"')[0][0] for table in sorted(tables)}


def grown(before, after):
    return {table: after[table] - before.get(table, 0) for table in sorted(after) if after[table] != before.get(table, 0)}


def orders():
    return {row[0]: row[1:] for row in sql(DATABASE, 'SELECT order_ref, state, readiness, projection_state, total_minor FROM smb_pos_sales_order ORDER BY order_ref')}


def sales(company):
    return sql(DATABASE, 'SELECT client_order_ref, state, amount_total, amount_tax, invoice_status FROM sale_order WHERE company_id = %s ORDER BY id', company)


def stock(setup):
    rows = dict(sql(DATABASE, 'SELECT product_id, quantity FROM stock_quant WHERE location_id = %s', setup['location']))
    return {code: rows.get(product) for code, product in sorted(setup['products'].items())}


def reconciliations():
    columns = ('public_id', 'verdict', 'difference_count', 'order_count', 'completed_minor', 'sale_minor', 'unprojected_minor', 'source_complete',
               'scope_manifest_hash', 'result')
    return [dict(zip(columns, row)) for row in sql(DATABASE, f'SELECT {", ".join(columns)} FROM smb_pos_sales_reconcile ORDER BY id')]


def run_row(run_ref):
    row = sql(DATABASE, 'SELECT status, execution_kind, result FROM smb_pack_run WHERE public_id = %s', run_ref)[0]
    calls = sql(DATABASE, 'SELECT status, input_tokens, output_tokens, actual_micro_usd, overrun FROM smb_pack_call WHERE run_id = (SELECT id FROM smb_pack_run WHERE public_id = %s) ORDER BY id', run_ref)
    drafts = sql(DATABASE, 'SELECT payload FROM smb_tool_draft WHERE run_id = (SELECT id FROM smb_pack_run WHERE public_id = %s)', run_ref)
    return row, calls, [draft[0] for draft in drafts]


def run_pack(run_ref, settings, dsn, *, model, kind):
    client = QuietClient(settings)
    with PostgresSaver.from_conn_string(dsn) as saver, tracing_context(enabled=False):
        saver.setup()
        outcome = pack_worker.execute_run(client, run_ref, saver=saver, model=model, execution_kind=kind, directory=WORK / 'traces')
    return outcome, client


def trace_items(run_ref):
    path = WORK / 'traces' / (run_ref + '.jsonl')
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()] if path.exists() else []


def scoped_read_proof(run_ref, facts, items, *, required=True):
    tool_calls = [call for item in items if item.get('kind') == 'model.output'
                  for call in item['payload']['message'].get('tool_calls', ()) if call['name'] == 'read_stock_levels']
    frozen = [value for key, value in facts.items() if key.startswith('read_stock_levels#')]
    assert len(tool_calls) == len(frozen) and int(required) <= len(frozen) <= 1, tool_calls
    if frozen:
        assert tool_calls[0]['args'] == {'products': ['SKU-WATER-500']}, tool_calls
        assert {item['product']['data_text']: (item['quantity'], item['available']) for item in frozen[0]['rows']} == {
            'SKU-WATER-500': (8.0, 8.0)}, frozen[0]
    sent = {item['event_key']: item for item in items if 'event_key' in item}
    ack = {item['ack']: item['event_ref'] for item in items if 'ack' in item}
    observed = {ref: (kind, payload) for ref, kind, payload in sql(
        DATABASE, 'SELECT public_id, kind, payload FROM smb_control_event WHERE public_id = ANY(%s)', list(ack.values()))}
    assert sent and sent.keys() == ack.keys()
    for key, item in sent.items():
        assert observed[ack[key]] == ('pack.' + item['kind'], dict(item['payload'], run_ref=run_ref))
    return (frozen[0] if frozen else None), len(ack)


def fixture_note(_evidence):
    """Protocol 2 asks the model to write the summary. The server fills the facts."""
    return {'summary': 'Fixture note, no model called.'}


def main():
    os.environ['LANGSMITH_TRACING'] = 'false'
    os.environ['LANGCHAIN_TRACING_V2'] = 'false'
    WORK.mkdir(parents=True)
    databases = PostgresTenantDatabase(filestore_root=FILESTORE)
    store_server = MockTossServer(('127.0.0.1', 0), scenario='retail')
    threading.Thread(target=lambda: store_server.serve_forever(poll_interval=0.05), daemon=True).start()
    source = TossPlaceClient(ACCESS_KEY, SECRET_KEY, MERCHANT_REF, mode='mock_contract', base_url=f'http://127.0.0.1:{store_server.server_port}',
                             allowed_mock_ports=(store_server.server_port,), raw_directory=WORK / 'raw')
    try:
        sql('postgres', f'CREATE DATABASE "{RUNTIME}"')
        started = time.monotonic()
        databases.clone(SOURCE, DATABASE, disconnect_source=True)
        timings['clone'] = round(time.monotonic() - started, 1)
        check('the scratch database is a clone of the upgraded test database and has the POS sales tables',
              sql(DATABASE, "SELECT count(*) FROM information_schema.tables WHERE table_name IN ('smb_pos_sales_order', 'smb_pos_sales_receipt', 'smb_pos_sales_reconcile')")[0][0] == 3)
        if KR_BOOKS or SCOPED_READS:
            with (WORK / 'scratch-upgrade.log').open('w', encoding='utf-8') as log:
                flags = ['-i', 'l10n_kr'] if KR_BOOKS else []
                subprocess.run([PY_ODOO, str(ROOT / 'odoo-bin'), '-c', str(ROOT / '.local/smb-os/odoo.conf'),
                                '-d', DATABASE, '--no-http', '--stop-after-init', *flags,
                                '-u', 'agentic_smb,agentic_smb_pos_sales', '--without-demo=true'],
                               cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=600)

        setup = shell('setup', {'kr_books': KR_BOOKS})
        reference, company = setup['connection_ref'], setup['company']
        if KR_BOOKS:
            check('the fictional POS company uses the Korean chart', setup['chart'] == 'kr', setup['chart'])
        settings = {'url': URL, 'operations_worker_key': setup['keys']['operations_worker'], 'worker_key': setup['keys']['worker']}
        check('a store with an owner, a collection account, an Agent account, a connection and three stocked products exists',
              len(setup['products']) == 3 and stock(setup) == {'SKU-RAMEN-01': 10.0, 'SKU-UMBRELLA': 10.0, 'SKU-WATER-500': 10.0}, stock(setup))

        log = (WORK / 'odoo-server.stdout.log').open('w', encoding='utf-8')
        files.append(log)
        server = subprocess.Popen([PY_ODOO, str(ROOT / 'odoo-bin'), '-c', str(ROOT / '.local' / 'smb-os' / 'odoo.conf'), '-d', DATABASE,
                                   '--db-filter', f'^{DATABASE}$', '--http-port', str(PORT), '--without-demo=true',
                                   '--logfile', str(WORK / 'odoo-server.log')], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, text=True)
        processes.append(server)

        def odoo_ready():
            try:
                return requests.get(URL + '/web/login', timeout=5).status_code == 200
            except requests.RequestException:
                return False
        started = time.monotonic()
        wait_until(odoo_ready, 300, 'the Odoo server')
        timings['odoo start'] = round(time.monotonic() - started, 1)
        service = QuietClient(settings)
        dsn = f'postgresql://smb_os@127.0.0.1:54329/{RUNTIME}'

        def day_sync(name):
            started = time.monotonic()
            result = sync_day(service, source, reference, DAY, page_size=3)
            timings[name] = round(time.monotonic() - started, 1)
            return result

        # ---------------------------------------------------------------- day sync 1: nothing is mapped yet
        first = day_sync('day sync 1')
        check('sync 1: the catalog and the four orders of the business day were collected completely and stored',
              first['catalog']['complete'] and first['orders']['complete'] and first['orders']['applied'] == 4
              and sql(DATABASE, 'SELECT count(*) FROM smb_pos_sales_item WHERE listed')[0][0] == 4, first['window'])
        check('sync 1: every order says why it is not ready, and nothing became a sales order',
              {key: value[1] for key, value in orders().items()} == {'MOCK-RETAIL-001': 'mapping_required', 'MOCK-RETAIL-002': 'mapping_required',
                                                                      'MOCK-RETAIL-003': 'cancelled', 'MOCK-RETAIL-004': 'code_missing'}
              and first['projection']['projected'] == [] and sales(company) == [], orders())
        job = reconciliations()[-1]
        check('sync 1: the reconciliation lists the three completed orders that are not sales orders, with their amount',
              first['outcome'] == 'needs_review' and (job['verdict'], job['difference_count'], job['order_count'], job['source_complete']) == ('needs_review', 3, 4, True)
              and (job['completed_minor'], job['sale_minor'], job['unprojected_minor']) == ('11800', '0', '11800')
              and [row['order_id'] for row in job['result']['differences']] == ['MOCK-RETAIL-001', 'MOCK-RETAIL-002', 'MOCK-RETAIL-004'], job['result']['differences'])

        # ---------------------------------------------------------------- the owner maps the codes; day sync 2
        mapped = shell('map', {'connection_ref': reference, 'products': setup['products']})
        check('the owner mapped the three product codes', mapped == ['SKU-RAMEN-01', 'SKU-UMBRELLA', 'SKU-WATER-500'], mapped)
        moves_before = sql(DATABASE, 'SELECT count(*) FROM account_move')[0][0]
        second = day_sync('day sync 2')
        check('sync 2: the same orders were not stored again and the two ready orders were projected',
              second['orders']['applied'] == 0 and second['projection'] == {'projected': ['MOCK-RETAIL-001', 'MOCK-RETAIL-002'], 'failed': [], 'remaining_ready': 0},
              second['projection'])
        documents = sales(company)
        check('sync 2: two confirmed sales orders carry the provider totals without tax lines, and no invoice exists',
              [(row[0], row[1], int(row[2]), int(row[3])) for row in documents] == [('MOCK-RETAIL-001', 'sale', 3500, 0), ('MOCK-RETAIL-002', 'sale', 6300, 0)]
              and sql(DATABASE, 'SELECT count(*) FROM account_move')[0][0] == moves_before, documents)
        deliveries = sql(DATABASE, "SELECT state, count(*) FROM stock_picking WHERE company_id = %s GROUP BY state", company)
        check('sync 2: both deliveries are done and the stock went down by the ordered quantities',
              deliveries == [('done', 2)] and stock(setup) == {'SKU-RAMEN-01': 9.0, 'SKU-UMBRELLA': 9.0, 'SKU-WATER-500': 8.0}, stock(setup))
        job = reconciliations()[-1]
        check('sync 2: the reconciliation now differs only by the order whose item has no product code',
              (job['difference_count'], job['completed_minor'], job['sale_minor'], job['unprojected_minor']) == (1, '11800', '9800', '2000')
              and job['result']['differences'] == [{'order_id': 'MOCK-RETAIL-004', 'code': 'not_projected', 'readiness': 'code_missing'}], job['result']['differences'])

        # ---------------------------------------------------------------- day sync 3: the same day again
        business_before = counts(BUSINESS)
        third = day_sync('day sync 3')
        added = grown(business_before, counts(BUSINESS))
        check('sync 3: collecting and projecting the same day again adds no order, sales order, delivery, stock move or message',
              third['projection']['projected'] == [] and not added and len(sales(company)) == 2
              and sql(DATABASE, 'SELECT count(*) FROM smb_pos_sales_order')[0][0] == 4 and sql(DATABASE, 'SELECT count(*) FROM smb_pos_sales_receipt')[0][0] == 2, added)
        jobs = reconciliations()
        check('sync 3: the repeated reconciliation compared the same documents', jobs[-1]['scope_manifest_hash'] == jobs[-2]['scope_manifest_hash']
              and jobs[-1]['public_id'] != jobs[-2]['public_id'])

        # ---------------------------------------------------------------- run A: the real model writes the close note
        made = shell('runs', {'connection_ref': reference, 'business_date': DAY, 'count': 3, 'scoped_reads': SCOPED_READS})
        run_a, run_b, run_c = made['runs']
        compiler = 'smb-pack-2' if SCOPED_READS else 'smb-pack-1'
        check('the POS sales agent compiled with the pack compiler and three runs are pending', made['compiler_version'] == compiler and len(made['runs']) == 3)
        business_before, smb_before = counts(BUSINESS), counts(['smb\\_%'])
        started = time.monotonic()
        outcome, worker_client = run_pack(run_a, settings, dsn, model=None, kind='real')
        timings['run A (real model)'] = round(time.monotonic() - started, 1)
        row, calls, drafts = run_row(run_a)
        check('run A: the real model ran and the run is verified', outcome['status'] == 'verified' and row[:2] == ('verified', 'real'), outcome['status'])
        check('run A: the calls of the real model were settled at the reported usage, without overrun',
              calls and all(call[0] == 'settled' and not call[4] and call[1] > 0 and call[2] > 0 for call in calls), calls)
        numbers['model_calls'] = [{'input_tokens': call[1], 'output_tokens': call[2], 'micro_usd': call[3]} for call in calls]
        numbers['model_cost_micro_usd'] = sum(call[3] for call in calls)
        latest = reconciliations()[-1]
        note = drafts[0] if drafts else {}
        check('run A: one draft, and its verdict, amounts, difference codes and evidence are those of the latest reconciliation',
              len(drafts) == 1 and {key: note[key] for key in note if key != 'summary'} == {
                  'verdict': 'needs_review', 'difference_codes': ['not_projected'], 'completed_minor': '11800', 'sale_minor': '9800',
                  'unprojected_minor': '2000', 'evidence_refs': ['pos-sales-policy@1', latest['public_id']]}, note)
        check('run A: the summary is the text of the model, between 1 and 600 characters', isinstance(note.get('summary'), str) and 1 <= len(note['summary']) <= 600,
              len(note.get('summary', '')))
        numbers['model_note'] = note
        items = trace_items(run_a)
        if SCOPED_READS:
            numbers['scoped_read_run'] = run_a
            stock_evidence, event_count = scoped_read_proof(run_a, outcome['facts'], items)
            numbers['scoped_stock'] = stock_evidence
            numbers['trace_events'] = event_count
            check('the selected tool, native stock and all Odoo trace receipts matched', True, event_count)
        decisions = [item['payload'] for item in items if item.get('kind') == 'decision']
        check('run A: the model returned the summary and the server attached the verified facts',
              decisions and set(decisions[-1]) == {'summary'} and decisions[-1]['summary'].strip() == note['summary'])
        route_order = [(namespace.split('/')[1], action) for namespace, action in worker_client.sent if action != 'event']
        check('run A: the worker called the routes in the order of the compiled graph',
              route_order[:3] == [('runs', 'begin'), ('runs', 'tool'), ('runs', 'tool')] and route_order[-4:] == [('runs', 'draft'), ('runs', 'evaluate'), ('runs', 'read'), ('runs', 'finish')],
              route_order)
        smb_added = grown(smb_before, counts(['smb\\_%']))
        check('run A: only the tables of a pack run grew; no document, stock move, message or approval request was created',
              not grown(business_before, counts(BUSINESS)) and set(smb_added) <= RUN_TABLES
              and sql(DATABASE, 'SELECT count(*) FROM smb_pack_effect')[0][0] == 0, smb_added)
        numbers['run_a_rows_added'] = smb_added

        if P7_REPEAT:
            live = shell('publish_pos', {'version_ref': made['version_ref'], 'evaluation': run_a,
                         'connection_ref': reference, 'business_date': DAY, 'count': 1 if P7_RECOVERY else 2})
            numbers['published_version'] = live['version_ref']
            numbers['published_runs'] = []
            for repeat_ref in live['runs']:
                started = time.monotonic()
                repeated, _ = run_pack(repeat_ref, settings, dsn, model=None, kind='real')
                row, usage, notes = run_row(repeat_ref)
                stock_evidence, event_count = scoped_read_proof(repeat_ref, repeated['facts'], trace_items(repeat_ref), required=False)
                check(f'published run {repeat_ref} used real model and returned the same frozen data',
                      repeated['status'] == 'verified' and row[:2] == ('verified', 'real') and len(notes) == 1
                      and {key: value for key, value in notes[0].items() if key != 'summary'}
                      == {key: value for key, value in note.items() if key != 'summary'}
                      and 1 <= len(usage) <= 4 and all(call[0] == 'settled' and not call[4] for call in usage), notes)
                numbers['published_runs'].append({'run_ref': repeat_ref, 'trace_events': event_count,
                    'stock_available': stock_evidence['rows'][0]['available'] if stock_evidence else None, 'note': notes[0],
                    'model_calls': [{'input_tokens': call[1], 'output_tokens': call[2], 'micro_usd': call[3]} for call in usage],
                    'seconds': round(time.monotonic() - started, 2)})
            check('trial and published POS runs created drafts only', not grown(business_before, counts(BUSINESS))
                  and sql(DATABASE, 'SELECT count(*) FROM smb_pack_effect')[0][0] == 0)

        # ---------------------------------------------------------------- run B: a document changed after the reconciliation
        cancelled = shell('cancel_sale', {'connection_ref': reference, 'order_id': 'MOCK-RETAIL-002'})
        check('a manager cancelled the sales order of order 002 in Odoo', cancelled['state'] == 'cancel', cancelled)
        seen, refusal = [], None
        try:
            run_pack(run_b, settings, dsn, model=make_model(fixture_note, seen), kind='stub')
        except Exception as error:  # noqa: BLE001 - the worker reports the refusal of the server as its failure
            refusal = str(error)
        row, calls, drafts = run_row(run_b)
        check('run B: the reconciliation is older than the documents, so the read is refused before any model call and the run failed',
              refusal is not None and 'reconciliation_stale' in refusal and row[0] == 'failed' and not seen and not calls and not drafts, (refusal, row[0]))

        # ---------------------------------------------------------------- day sync 4 and run C
        fourth = day_sync('day sync 4')
        job = reconciliations()[-1]
        check('sync 4: the new reconciliation names the cancelled sales order and counts only the confirmed one',
              fourth['projection']['projected'] == [] and job['result']['difference_codes'] == ['not_projected', 'sale_order_not_confirmed']
              and (job['sale_minor'], job['result']['odoo']['sale_order_count']) == ('3500', 1) and len(sales(company)) == 2, job['result']['differences'])
        outcome_c, _client = run_pack(run_c, settings, dsn, model=make_model(fixture_note, []), kind='stub')
        row, calls, drafts = run_row(run_c)
        check('run C: with the fixture model the run is verified and its note carries the two difference codes',
              outcome_c['status'] == 'verified' and len(drafts) == 1 and drafts[0]['difference_codes'] == ['not_projected', 'sale_order_not_confirmed']
              and drafts[0]['evidence_refs'][1] == job['public_id'], drafts)
        check('no approval request exists, because the pack sends nothing', sql(DATABASE, 'SELECT count(*) FROM smb_pack_effect')[0][0] == 0)

        # ---------------------------------------------------------------- no key in what was written
        server.terminate()
        server.wait(timeout=60)
        written = [path for path in WORK.rglob('*') if path.is_file() and path.suffix in ('.log', '.jsonl', '.json')]
        leaked = [path.name for path in written if any(key in path.read_text(encoding='utf-8', errors='replace') for key in setup['keys'].values())]
        check('no service key is in a log, a trace or a provider file', written and not leaked, f'{len(written)} files, found {leaked}')

        # ---------------------------------------------------------------- timing: 100 orders of another day
        timing = shell('timing', {'connection_ref': reference, 'products': setup['products'], 'location': setup['location'], 'count': 100})
        check('timing: 100 orders were ingested, all became sales orders, and their day reconciles as matched',
              timing['sync'] == 'complete' and timing['projected'] == 100 and timing['failed'] == [] and (timing['verdict'], timing['order_count'], timing['sale_minor']) == ('matched', 100, '100000'),
              timing['seconds'])
        numbers['timing_100_orders'] = timing
    finally:
        quietly(source.close)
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
        quietly(databases.drop, DATABASE)
        quietly(sql, 'postgres', f'DROP DATABASE IF EXISTS "{RUNTIME}" WITH (FORCE)')
        for handle in files:
            handle.close()
        if SCOPED_READS and 'scoped_read_run' in numbers:
            trace_dir = OUT.with_suffix('')
            trace_dir.mkdir(exist_ok=True)
            for item in (WORK / 'traces').glob('*.jsonl'):
                shutil.copyfile(item, trace_dir / item.name)
        if not SCOPED_READS or (results and all(results.values())):
            if WORK.resolve().parent == WORK.parent.resolve() and WORK.name == SUFFIX:
                shutil.rmtree(WORK, ignore_errors=True)
        OUT.write_text(json.dumps({'checks': results, 'timings_seconds': timings, 'numbers': numbers}, indent=2, default=str, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'ALL {len(results)} CHECKS PASSED' if results and all(results.values()) else 'SOME CHECKS FAILED')


if __name__ == '__main__':
    main()
