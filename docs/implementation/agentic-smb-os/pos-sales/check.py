"""Scratch database for looking at the POS sales screens in a real browser.

    prepare    clone smb_os_test, create a KRW company, an owner who can sign in, a store, a connection, three products
               with ten units in stock, the mock catalog and four orders
    act NAME   do what happens outside the screen: `map` (the owner maps every code), `project` (the worker's batch projection), `cancel` (the provider
               reports order 001 as cancelled) or `reconcile` (the worker compares the business day of the orders with their sales orders)
    serve      print the command that starts Odoo on the scratch database (port 8071)
    login      print the owner login (the password stays in state.json and is never printed)
    state      print what the database holds now (orders, mappings, receipts, sales orders, stock)
    cleanup    drop the scratch database and its file store

Run it with the agent interpreter from the repository root:
    .venv-smb-agent/Scripts/python.exe -I docs/implementation/agentic-smb-os/pos-sales/check.py prepare

smb_os_test must have agentic_smb_pos_sales installed. Nothing here calls a provider, a store or a model.
"""

import json
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
from uuid import uuid4

import psycopg

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from saas.infrastructure.postgres_tenant_database import PostgresTenantDatabase  # noqa: E402

PY_ODOO = str(ROOT / '.venv-smb' / 'Scripts' / 'python.exe')
CONNECTION = dict(host='127.0.0.1', port=54329, user='smb_os')
FILESTORE = ROOT / '.local' / 'smb-os' / 'odoo-data' / 'filestore'
WORK = ROOT / '.local' / 'smb-os' / 'pos-sales-check'
STATE = WORK / 'state.json'
PRELUDE = ROOT / 'saas' / 'infrastructure' / 'odoo_scripts' / '_prelude.py'
HERE = Path(__file__).parent
MARKER = 'SAAS_RESULT:'
SOURCE, PORT = 'smb_os_test', 8071


def sql(database, statement, *params):
    with psycopg.connect(dbname=database, autocommit=True, **CONNECTION) as connection:
        cursor = connection.execute(statement, params or None)
        return cursor.fetchall() if cursor.description else []


def state():
    return json.loads(STATE.read_text(encoding='utf-8'))


def shell(script, payload, name):
    database = payload['database']
    source = f'PAYLOAD = {json.dumps(json.dumps(payload))}\n' + PRELUDE.read_text(encoding='utf-8') + '\n' + (HERE / script).read_text(encoding='utf-8')
    command = [PY_ODOO, str(ROOT / 'odoo-bin'), 'shell', '-c', str(ROOT / '.local' / 'smb-os' / 'odoo.conf'), '-d', database,
               '--db-filter', f'^{database}$', '--no-http', '--logfile', str(WORK / f'shell-{name}.log')]
    # The shell reads its script from stdin in the console encoding of Windows, so non-ASCII text is sent as \uXXXX escapes.
    source = source.encode('ascii', 'backslashreplace').decode('ascii')
    with open(WORK / f'shell-{name}.stderr.log', 'ab') as stderr:
        done = subprocess.run(command, input=source, text=True, encoding='ascii', stdout=subprocess.PIPE, stderr=stderr, cwd=ROOT, timeout=900)
    lines = [line for line in done.stdout.splitlines() if line.startswith(MARKER)]
    if done.returncode or not lines:
        raise SystemExit(f'odoo shell {name} failed (exit {done.returncode}); see {WORK / f"shell-{name}.stderr.log"}')
    return json.loads(lines[-1][len(MARKER):])


def prepare():
    if STATE.exists():
        raise SystemExit('a scratch database exists already; run cleanup first')
    WORK.mkdir(parents=True, exist_ok=True)
    database = 'smb_os_t_possales' + uuid4().hex[:6]
    data = {'database': database, 'owner_login': 'pos_sales_check_owner', 'owner_password': secrets.token_urlsafe(18)}
    PostgresTenantDatabase(filestore_root=FILESTORE).clone(SOURCE, database, disconnect_source=True)
    STATE.write_text(json.dumps(data), encoding='utf-8')
    try:
        made = shell('shell_setup.py', data, 'setup')
    except BaseException:
        cleanup()
        raise
    STATE.write_text(json.dumps({**data, **made}), encoding='utf-8')
    print(json.dumps({'database': database, 'port': PORT, 'login': data['owner_login'], **made}, indent=1))


def serve():
    database = state()['database']
    print(' '.join([PY_ODOO, 'odoo-bin', '-c', '.local/smb-os/odoo.conf', '-d', database, '--db-filter', f"'^{database}$'",
                    '--http-port', str(PORT), '--without-demo=true', '--logfile', str(WORK / 'server.log')]))


def show():
    database = state()['database']
    print('database', database)
    for row in sql(database, 'SELECT order_ref, state, readiness, projection_state, total_minor, projection_error FROM smb_pos_sales_order ORDER BY order_ref'):
        print('order', row)
    for row in sql(database, """SELECT m.code, m.status, m.revision, t.name->>'en_US' FROM smb_pos_sales_mapping m
                                JOIN product_product p ON p.id = m.product_id JOIN product_template t ON t.id = p.product_tmpl_id
                                ORDER BY m.code, m.revision"""):
        print('mapping', row)
    for row in sql(database, 'SELECT kind, status, received_count, applied_count FROM smb_pos_sales_sync ORDER BY id'):
        print('sync', row)
    for row in sql(database, 'SELECT sale_order_name, status, review_reason, total_minor, picking_names FROM smb_pos_sales_receipt ORDER BY id'):
        print('receipt', row)
    data = state()
    for row in sql(database, 'SELECT name, state, amount_total, amount_tax, invoice_status FROM sale_order WHERE company_id = %s ORDER BY id', data['company']):
        print('sale order', row)
    for row in sql(database, "SELECT t.name->>'en_US', q.quantity FROM stock_quant q JOIN product_product p ON p.id = q.product_id "
                             'JOIN product_template t ON t.id = p.product_tmpl_id WHERE q.location_id = %s ORDER BY p.id', data['location']):
        print('stock', row)
    for row in sql(database, 'SELECT kind, status, detail FROM smb_operations_incident ORDER BY id'):
        print('incident', row)
    for row in sql(database, 'SELECT business_date, verdict, difference_count, order_count, completed_minor, sale_minor, unprojected_minor, '
                             'source_complete FROM smb_pos_sales_reconcile ORDER BY id'):
        print('reconcile', row)


def act(name):
    data = state()
    print(json.dumps(shell('shell_act.py', {'database': data['database'], 'connection_ref': data['connection_ref'], 'owner_login': data['owner_login'], 'business_date': data.get('business_date'), 'action': name}, 'act-' + name)))


def cleanup():
    if not STATE.exists():
        return
    database = state()['database']
    sql('postgres', f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
    shutil.rmtree(FILESTORE / database, ignore_errors=True)
    STATE.unlink()


def main():
    actions = {'prepare': prepare, 'serve': serve, 'state': show, 'cleanup': cleanup,
               'login': lambda: print(json.dumps({'login': state()['owner_login'], 'password_file': str(STATE)}))}
    if sys.argv[1:2] == ['act'] and len(sys.argv) == 3:
        return act(sys.argv[2])
    if len(sys.argv) != 2 or sys.argv[1] not in actions:
        raise SystemExit(__doc__)
    actions[sys.argv[1]]()


if __name__ == '__main__':
    main()
