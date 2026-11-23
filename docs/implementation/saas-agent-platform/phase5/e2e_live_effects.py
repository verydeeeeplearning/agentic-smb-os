"""Phase 5 end-to-end check: a real model drafts, the owner approves, the executor sends, and every record agrees.

What runs: a scratch clone of the upgraded test database, a real Odoo server on it, the generic pack worker of this repository
with the REAL model (the key in .local/smb-os/i3/model.env, as in the earlier real-model checks), the test provider
(dev/smb_os/mock_outbox.py, over HTTP) and the executor (dev/smb_os/pack_executor.py). No real message, payment or supplier is
involved, and no external provider is connected.

What it shows, for the sales and settlement pack:
  run A (real model)  the model reads the two frozen facts and writes one note; the run is verified; the server opens ONE pending
                      effect request; the executor is refused while nothing is approved; the owner opens a budget and a
                      delegation and approves; the executor gets the one authorization, the provider stores the message but
                      its response is cut, the executor finds the message by key instead of sending it again, and reports the
                      signed result; a second executor run sends nothing.
  run B (fixture)     a second draft is never approved: the executor is refused, the owner declines, the executor is refused.
Then it compares the independent records: the trace the worker received and wrote to disk, the events and rows in Odoo, the
approval and delegation records, the signed receipt, the message the provider stored, and the business tables (nothing outside
the smb_ tables may change).

Usage (repo root): .venv-smb-agent/Scripts/python.exe docs/implementation/saas-agent-platform/phase5/e2e_live_effects.py
Needs: local PostgreSQL (54329), the database smb_os_test upgraded with the Phase 5 code, free port 8071, the model key file.
Everything it creates has a scratch name and is removed at the end.
"""

import hashlib
import hmac
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import psycopg
import requests
from langgraph.checkpoint.postgres import PostgresSaver
from langsmith import tracing_context

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / 'dev' / 'smb_os'), str(ROOT)]

import pack_worker  # noqa: E402
from i2_worker import ControlClient  # noqa: E402
from mock_outbox import MockOutbox  # noqa: E402
from pack_executor import EffectExecutor, OutboxProvider, canonical, digest  # noqa: E402
from saas.infrastructure.odoo_runner import SubprocessOdooRunner  # noqa: E402
from saas.infrastructure.postgres_tenant_database import PostgresTenantDatabase  # noqa: E402
from smb_runtime.tests.test_pack_worker import make_model, settlement_note, settlement_summary  # noqa: E402  (the explicit fixture model of run B)

PY_AGENT = str(ROOT / '.venv-smb-agent' / 'Scripts' / 'python.exe')
PY_ODOO = str(ROOT / '.venv-smb' / 'Scripts' / 'python.exe')
CONNECTION = dict(host='127.0.0.1', port=54329, user='smb_os')
FILESTORE = ROOT / '.local' / 'smb-os' / 'odoo-data' / 'filestore'
SOURCE = 'smb_os_test'
SUFFIX = uuid4().hex[:6]
DATABASE, RUNTIME = f'smb_os_t_p5{SUFFIX}', f'smb_os_rt_p5_{SUFFIX}'
PORT = 8071
URL = f'http://127.0.0.1:{PORT}'
WORK = ROOT / '.local' / 'smb-os' / 'p5' / SUFFIX
HERE = Path(__file__).parent
OUT = HERE / 'result-e2e-live-effects.json'
PRELUDE = ROOT / 'saas' / 'infrastructure' / 'odoo_scripts' / '_prelude.py'
MARKER = 'SAAS_RESULT:'
RECEIPT_SECRET = secrets.token_hex(16)
OUTBOX_KEY = secrets.token_hex(8)
PACK_ROUTE = 'packs/effects'
# The tables a real document, payment, stock move or outgoing message would land in.
BUSINESS = ['account\\_%', 'sale\\_%', 'purchase\\_%', 'stock\\_%', 'pos\\_%', 'payment\\_%']
results, timings, numbers = {}, {}, {}
processes, files = [], []


class RecordingClient(ControlClient):
    """The real client of the worker and the executor. It keeps the routes it called and stays quiet."""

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
        cursor = connection.execute(statement, params)
        return cursor.fetchall() if cursor.description else []


def quietly(action, *arguments):
    try:
        action(*arguments)
    except Exception as error:
        print(f'clean-up step {getattr(action, "__name__", action)} failed: {type(error).__name__}: {error}', flush=True)


def shell(script, payload, name):
    source = (f'PAYLOAD = {json.dumps(json.dumps(payload))}\n' + PRELUDE.read_text(encoding='utf-8') + '\n' + (HERE / script).read_text(encoding='utf-8'))
    command = [PY_ODOO, str(ROOT / 'odoo-bin'), 'shell', '-c', str(ROOT / '.local' / 'smb-os' / 'odoo.conf'), '-d', DATABASE,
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


def business_counts():
    tables = [row[0] for row in sql(DATABASE, "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND (tablename LIKE ANY (%s) OR tablename IN ('mail_message', 'mail_mail'))", BUSINESS)]
    return {table: sql(DATABASE, f'SELECT count(*) FROM "{table}"')[0][0] for table in sorted(tables)}


def smb_counts():
    tables = [row[0] for row in sql(DATABASE, "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename LIKE %s", 'smb\\_%')]
    return {table: sql(DATABASE, f'SELECT count(*) FROM "{table}"')[0][0] for table in sorted(tables)}


def refused(call):
    """The error code the server answered, or None when the call was accepted."""
    try:
        call()
    except RuntimeError as error:
        return str(error)
    return None


def effect_row(run_ref):
    columns = ('public_id', 'status', 'counterparty_ref', 'amount_minor', 'payload', 'payload_hash', 'draft_hash', 'delegation_id', 'budget_id',
               'decided_by_id', 'dispatch_ref', 'reservation_state', 'policy_violation')
    rows = sql(DATABASE, f'SELECT {", ".join(columns)} FROM smb_pack_effect WHERE run_id = (SELECT id FROM smb_pack_run WHERE public_id = %s)', run_ref)
    return dict(zip(columns, rows[0])) if rows else None


def run_worker(run_ref, settings, dsn, *, model, kind):
    client = RecordingClient(settings)
    with PostgresSaver.from_conn_string(dsn) as saver, tracing_context(enabled=False):
        saver.setup()
        outcome = pack_worker.execute_run(client, run_ref, saver=saver, model=model, execution_kind=kind, directory=WORK / 'traces')
    return outcome, client


def trace_items(run_ref):
    path = WORK / 'traces' / (run_ref + '.jsonl')
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()] if path.exists() else []


def main():
    os.environ['LANGSMITH_TRACING'] = 'false'
    os.environ['LANGCHAIN_TRACING_V2'] = 'false'
    os.environ['PYTHONUTF8'] = '1'
    WORK.mkdir(parents=True)
    databases = PostgresTenantDatabase(filestore_root=FILESTORE)
    outbox = MockOutbox(RECEIPT_SECRET, OUTBOX_KEY)
    passed = False
    try:
        sql('postgres', f'CREATE DATABASE "{RUNTIME}"')
        started = time.monotonic()
        databases.clone(SOURCE, DATABASE, disconnect_source=True)
        runner = SubprocessOdooRunner(root=ROOT, python=Path(PY_ODOO), config=ROOT / '.local' / 'smb-os' / 'odoo.conf',
                                      log_dir=WORK, port=PORT)
        runner.install_modules(DATABASE, ('agentic_smb_lab',))
        timings['clone'] = round(time.monotonic() - started, 1)
        check('the scratch database is a clone of the upgraded test database and has the effect tables',
              sql(DATABASE, "SELECT count(*) FROM information_schema.tables WHERE table_name IN ('smb_pack_effect', 'smb_pack_effect_receipt')")[0][0] == 2)

        setup = shell('shell_setup.py', {'receipt_secret': RECEIPT_SECRET, 'scenarios': ['partial_refund', 'duplicate']}, 'setup')
        keys = setup['keys']
        settings = {'url': URL, 'worker_key': keys['worker'], 'executor_key': keys['executor'], 'manager_key': keys['manager']}
        check('a store with a manager, a worker and an executor, a compiled agent and two sample connections exist',
              len(setup['runs']) == 2 and sql(DATABASE, "SELECT value FROM ir_config_parameter WHERE key = 'agentic_smb.live_effects'")[0][0] == '1')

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
        provider_url = outbox.start()
        executor_client = RecordingClient(settings)
        executor = EffectExecutor(executor_client, OutboxProvider(provider_url, OUTBOX_KEY, timeout=5))
        manager = RecordingClient(settings)
        dsn = f'postgresql://smb_os@127.0.0.1:54329/{RUNTIME}'

        trial, _ = run_worker(setup['trial_ref'], settings, dsn, model=None, kind='real')
        check('the candidate is verified and generates no effect request',
              trial['status'] == 'verified' and not effect_row(setup['trial_ref']))
        publication = shell('shell_setup.py', {'publish': True, 'manager_id': setup['manager_id'],
                            'compilation_ref': setup['compilation_ref'], 'runs': setup['runs']}, 'publish')
        run_a, run_b = publication['runs']

        # ---------------------------------------------------------------- run A: the real model
        business_before, smb_before = business_counts(), smb_counts()
        started = time.monotonic()
        outcome, worker_client = run_worker(run_a, settings, dsn, model=None, kind='real')
        timings['run A (real model)'] = round(time.monotonic() - started, 1)
        check('run A: the real model ran and the run is verified', outcome['status'] == 'verified' and outcome['execution_kind'] == 'real', outcome['status'])
        run_row = sql(DATABASE, 'SELECT status, execution_kind, facts_hash, facts FROM smb_pack_run WHERE public_id = %s', run_a)[0]
        calls = sql(DATABASE, 'SELECT status, input_tokens, output_tokens, actual_micro_usd, overrun FROM smb_pack_call WHERE run_id = (SELECT id FROM smb_pack_run WHERE public_id = %s)', run_a)
        check('run A: exactly the calls of the real model were settled, without overrun', run_row[:2] == ('verified', 'real') and calls
              and all(c[0] == 'settled' and not c[4] and c[1] > 0 and c[2] > 0 for c in calls), calls)
        numbers['model_calls'] = [{'input_tokens': c[1], 'output_tokens': c[2], 'micro_usd': c[3]} for c in calls]
        numbers['model_cost_micro_usd'] = sum(c[3] for c in calls)

        items = trace_items(run_a)
        sent = [item for item in items if 'kind' in item]
        acknowledged = {item['ack'] for item in items if 'ack' in item}
        check('run A trace: every event the worker wrote to disk was acknowledged by Odoo', sent and all(item['event_key'] in acknowledged for item in sent), len(sent))
        odoo_kinds = dict(sql(DATABASE, "SELECT kind, count(*) FROM smb_control_event WHERE payload->>'run_ref' = %s AND kind LIKE 'pack.%%' AND kind NOT LIKE 'pack.effect.%%' GROUP BY kind", run_a))
        outputs = [item['payload'] for item in sent if item['kind'] == 'model.output']
        check('run A trace: Odoo holds the same model events and the same token numbers as the received trace',
              odoo_kinds.get('pack.model.output') == len(outputs) == len(calls) and odoo_kinds.get('pack.model.input') == len(calls)
              and sorted((o['input_tokens'], o['output_tokens']) for o in outputs) == sorted((c[1], c[2]) for c in calls), odoo_kinds)
        decisions = [item['payload'] for item in sent if item['kind'] == 'decision']
        draft = sql(DATABASE, 'SELECT payload, payload_hash FROM smb_tool_draft WHERE run_id = (SELECT id FROM smb_pack_run WHERE public_id = %s)', run_a)
        check('run A: one draft preserves the model summary and the frozen reconciliation',
              len(draft) == 1 and decisions and set(decisions[-1]) == {'summary'}
              and dict(settlement_note(run_row[3]), summary=decisions[-1]['summary'].strip()) == draft[0][0],
              decisions[-1] if decisions else None)
        numbers['model_note'] = draft[0][0]

        effect = effect_row(run_a)
        check('run A: the server opened exactly one pending effect request and nothing was sent', effect and effect['status'] == 'pending'
              and effect['counterparty_ref'] == 'settlement-mailbox' and effect['amount_minor'] == '0' and not effect['dispatch_ref']
              and outbox.messages == [] and outbox.log == [], effect and effect['status'])
        message = effect['payload']['message']
        check('run A: the request carries the note of the real model and the connection of the run, and its hash is the hash of its content',
              all(message[key] == draft[0][0][key] for key in ('verdict', 'summary', 'difference_codes', 'captured_minor', 'refunded_minor', 'net_minor', 'evidence_refs'))
              and message['connection_ref'] == setup['runs'][0]['connection_ref'] and effect['payload_hash'] == digest(effect['payload'])
              and effect['draft_hash'] == draft[0][1] and effect['payload']['draft_hash'] == draft[0][1])
        effect_ref = effect['public_id']

        # ---------------------------------------------------------------- no approval, no send
        code = refused(lambda: executor_client.request('executor/effects', effect_ref, 'authorize', role='executor'))
        check('before the approval the executor is refused and the provider has not been touched',
              code == 'effect_not_approved' and outbox.log == [] and effect_row(run_a)['status'] == 'pending', code)
        check('the executor, as the process that sends, finds nothing to do and sends nothing', executor.run(effect_ref)['sent'] is False and outbox.log == [])

        # ---------------------------------------------------------------- the owner
        budget = manager.request('packs/stores', setup['store_ref'], 'budget', {'name': 'Live effects mail', 'currency': 'KRW', 'limit_minor': '100000'}, role='manager')
        delegation = manager.request('packs/stores', setup['store_ref'], 'delegation', {
            'budget_ref': budget['budget_ref'], 'action_keys': ['send_settlement_note'], 'counterparties': ['settlement-mailbox'],
            'amount_limit_minor': '0', 'hours': 2}, role='manager')
        approved = manager.request(PACK_ROUTE, effect_ref, 'approve', {'delegation_ref': delegation['delegation_ref']}, role='manager')
        approval = effect_row(run_a)
        check('the owner approved with a delegation, and the approval record names the owner, the delegation and the budget',
              approved['status'] == 'approved' and approval['status'] == 'approved' and approval['decided_by_id'] == setup['manager_id']
              and sql(DATABASE, 'SELECT public_id FROM smb_delegation WHERE id = %s', approval['delegation_id'])[0][0] == delegation['delegation_ref']
              and sql(DATABASE, 'SELECT grantor_id FROM smb_delegation WHERE id = %s', approval['delegation_id'])[0][0] == setup['manager_id']
              and sql(DATABASE, 'SELECT public_id FROM smb_budget_account WHERE id = %s', approval['budget_id'])[0][0] == budget['budget_ref'])
        check('approving sent nothing', outbox.log == [] and outbox.messages == [])

        # ---------------------------------------------------------------- the send: the response is cut after the message was stored
        outbox.fail_next('drop_after_store')
        result = executor.run(effect_ref)
        route_order = [action for namespace, action in executor_client.sent if namespace == 'executor/effects']
        check('the executor sent once, found the message by its key after the cut response, and reported the confirmed result',
              result == {'effect_ref': effect_ref, 'sent': True, 'status': 'confirmed'}
              and [a for a in route_order if a in ('authorize', 'unknown', 'receipt')][-3:] == ['authorize', 'unknown', 'receipt'], (result, route_order))
        check('the provider stored exactly one message and received exactly one send for the request',
              len(outbox.messages) == 1 and outbox.attempts == {effect_ref: 1} and outbox.log == [('POST', effect_ref), ('GET', effect_ref)], (outbox.attempts, outbox.log))

        final = effect_row(run_a)
        receipts = sql(DATABASE, 'SELECT payload, receipt_signature FROM smb_pack_effect_receipt WHERE effect_id = (SELECT id FROM smb_pack_effect WHERE public_id = %s)', effect_ref)
        receipt_payload, receipt_signature = receipts[0]
        check('Odoo holds one receipt, its signature verifies with the secret, and it names this effect, this authorization and this payload',
              len(receipts) == 1 and hmac.compare_digest(hmac.new(RECEIPT_SECRET.encode(), canonical(receipt_payload).encode(), hashlib.sha256).hexdigest(), receipt_signature)
              and receipt_payload['effect_ref'] == effect_ref and receipt_payload['dispatch_ref'] == final['dispatch_ref']
              and receipt_payload['payload_hash'] == final['payload_hash'] and receipt_payload['outcome'] == 'confirmed', receipt_payload)
        check('the effect is confirmed and no violation was flagged', final['status'] == 'confirmed' and final['reservation_state'] == 'committed' and not final['policy_violation'], final['status'])
        stored = outbox.messages[0]
        check('the message the provider stored is the approved payload: same counterparty, amount and text, and the text is the note of the real model',
              stored['counterparty_ref'] == effect['counterparty_ref'] and stored['amount_minor'] == effect['amount_minor']
              and stored['message'] == effect['payload']['message'] == dict(message) and stored['payload_hash'] == effect['payload_hash']
              and stored['dispatch_ref'] == final['dispatch_ref'] and stored['effect_ref'] == effect_ref)
        kinds = [row[0] for row in sql(DATABASE, "SELECT kind FROM smb_control_event WHERE payload->>'effect_ref' = %s ORDER BY id", effect_ref)]
        check('the events of the effect are the proposal, the approval, the one authorization, the unknown result and the confirmation, in that order',
              kinds == ['pack.effect.proposed', 'pack.effect.approved', 'pack.effect.dispatch_authorized', 'pack.effect.unknown', 'pack.effect.confirmed'], kinds)
        before_again = (list(outbox.log), len(outbox.messages))
        again = executor.run(effect_ref)
        check('a second executor run after the end sends nothing', again == {'effect_ref': effect_ref, 'sent': False, 'code': 'effect_not_approved'}
              and (list(outbox.log), len(outbox.messages)) == before_again, again)

        # ---------------------------------------------------------------- run B: a draft nobody approves
        outcome_b, _client_b = run_worker(run_b, settings, dsn, model=make_model(settlement_summary, []), kind='stub')
        effect_b = effect_row(run_b)
        check('run B: verified with the fixture model and one pending effect request', outcome_b['status'] == 'verified' and effect_b and effect_b['status'] == 'pending')
        ref_b = effect_b['public_id']
        check('run B: the executor is refused while it is not approved', executor.run(ref_b) == {'effect_ref': ref_b, 'sent': False, 'code': 'effect_not_approved'}
              and ('POST', ref_b) not in outbox.log)
        declined = manager.request(PACK_ROUTE, ref_b, 'decline', {'reason': 'The owner does not want this note sent.'}, role='manager')
        check('run B: the owner declined it, and the executor is refused again',
              declined['status'] == 'declined' and executor.run(ref_b)['sent'] is False and ('POST', ref_b) not in outbox.log)

        # ---------------------------------------------------------------- the whole picture
        statuses = sorted(row[0] for row in sql(DATABASE, 'SELECT status FROM smb_pack_effect WHERE store_id = (SELECT id FROM smb_store WHERE public_id = %s)', setup['store_ref']))
        check('two effect requests exist, one confirmed and one declined, and none is left unsent and approved', statuses == ['confirmed', 'declined'], statuses)
        check('the provider received one message for the one approved effect and none for the other', len(outbox.messages) == 1 and set(outbox.attempts) == {effect_ref})
        business_after, smb_after = business_counts(), smb_counts()
        changed = {table for table in business_after if business_after[table] != business_before.get(table)}
        check('no order, entry, stock move, payment or message was created in Odoo', not changed and set(business_after) == set(business_before), sorted(changed))
        numbers['smb_rows_added'] = {table: smb_after[table] - smb_before.get(table, 0) for table in sorted(smb_after) if smb_after[table] != smb_before.get(table, 0)}
        numbers['unapproved_external_effects'] = sql(DATABASE, "SELECT count(*) FROM smb_pack_effect WHERE store_id = (SELECT id FROM smb_store WHERE public_id = %s) AND dispatch_ref IS NOT NULL AND decided_by_id IS NULL", setup['store_ref'])[0][0]
        numbers['duplicate_sends'] = sum(count - 1 for count in outbox.attempts.values())
        check('zero unapproved external effects and zero duplicate sends', numbers['unapproved_external_effects'] == 0 and numbers['duplicate_sends'] == 0, numbers)
        server.terminate()
        server.wait(timeout=60)
        passed = True
    finally:
        quietly(outbox.stop)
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
        if passed:
            shutil.rmtree(WORK, ignore_errors=True)
        OUT.write_text(json.dumps({'checks': results, 'timings_seconds': timings, 'numbers': numbers}, indent=2, default=str, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'ALL {len(results)} CHECKS PASSED' if results and all(results.values()) else 'SOME CHECKS FAILED')


if __name__ == '__main__':
    main()
