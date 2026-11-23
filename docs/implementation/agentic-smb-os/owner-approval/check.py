"""Scratch database and helpers for checking the owner's approval screens in a real browser.

The screens are tested in Odoo, but how they look and how the dialogs follow each other is only seen in a browser. This script
prepares a scratch copy of the upgraded test database with an owner, a clerk and four pending effect requests, runs the things
that other people do while the owner has a screen open, and prints what the database holds, so the screen and the records can
be compared. It never touches smb_os_dev or smb_os_test themselves.

    prepare              clone smb_os_test, create the users, the store and four pending requests, write state.json
    serve                print the command that starts Odoo on the scratch database (port 8071)
    act NAME REQUEST     send (authorize and report a signed receipt), decline, or expire one request
    state                print the requests, delegations, budgets and events of the scratch database
    login                print the two logins (the passwords stay in state.json and are never printed)
    cleanup              drop the scratch database and its filestore and delete state.json

Needs: the local PostgreSQL (54329), the database smb_os_test upgraded with the code under check, and nobody connected to it.
"""

import argparse
import json
import secrets
import shutil
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import psycopg

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from saas.infrastructure.odoo_runner import SubprocessOdooRunner  # noqa: E402
from saas.infrastructure.postgres_tenant_database import PostgresTenantDatabase  # noqa: E402

PY_ODOO = str(ROOT / '.venv-smb' / 'Scripts' / 'python.exe')
CONNECTION = dict(host='127.0.0.1', port=54329, user='smb_os')
FILESTORE = ROOT / '.local' / 'smb-os' / 'odoo-data' / 'filestore'
WORK = ROOT / '.local' / 'smb-os' / 'owner-approval'
STATE = WORK / 'state.json'
PRELUDE = ROOT / 'saas' / 'infrastructure' / 'odoo_scripts' / '_prelude.py'
HERE = Path(__file__).parent
MARKER = 'SAAS_RESULT:'
SOURCE, PORT = 'smb_os_test', 8071
# What each request is for. The name says which screen action it is meant for.
EFFECTS = {'approve': 'partial_refund', 'decline': 'duplicate', 'stale': 'full_refund', 'expire': 'refund_first'}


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
    # The shell reads its script from stdin with the console encoding of Windows, so Korean text is sent as \uXXXX escapes of string literals.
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
    database = 'smb_os_t_owner' + uuid4().hex[:6]
    names = {'owner_login': 'owner_check', 'clerk_login': 'clerk_check', 'executor_login': 'executor_check'}
    secrets_ = {'owner_password': secrets.token_urlsafe(18), 'clerk_password': secrets.token_urlsafe(18)}
    PostgresTenantDatabase(filestore_root=FILESTORE).clone(SOURCE, database, disconnect_source=True)
    STATE.write_text(json.dumps({'database': database, **names, **secrets_}), encoding='utf-8')
    try:
        runner = SubprocessOdooRunner(root=ROOT, python=Path(PY_ODOO), config=ROOT / '.local' / 'smb-os' / 'odoo.conf',
                                      log_dir=WORK, port=PORT)
        runner.install_modules(database, ('agentic_smb_lab',))
        made = shell('shell_setup.py', {'database': database, 'receipt_secret': secrets.token_hex(16), 'effects': EFFECTS, **names, **secrets_}, 'setup')
    except BaseException:
        cleanup()
        raise
    STATE.write_text(json.dumps({'database': database, **names, **secrets_, **made}), encoding='utf-8')
    print(json.dumps({'database': database, 'port': PORT, 'refs': made['refs'], 'logins': names}, indent=1))


def serve():
    database = state()['database']
    print(' '.join([PY_ODOO, 'odoo-bin', '-c', '.local/smb-os/odoo.conf', '-d', database, '--db-filter', f"'^{database}$'",
                    '--http-port', str(PORT), '--without-demo=true', '--logfile', str(WORK / 'server.log')]))


def act(name, ref):
    data = state()
    print(json.dumps(shell('shell_act.py', {'database': data['database'], 'action': name, 'ref': ref, 'executor_login': data['executor_login'],
                                            'owner_login': data['owner_login']}, 'act-' + name)))


def show():
    database = state()['database']
    print('database', database)
    for row in sql(database, """SELECT e.public_id, e.status, e.revision, e.amount_minor, d.public_id, b.public_id, u.login, e.decision_reason,
                                       e.reservation_state, (SELECT count(*) FROM smb_pack_effect_receipt r WHERE r.effect_id = e.id)
                                FROM smb_pack_effect e LEFT JOIN smb_delegation d ON d.id = e.delegation_id
                                LEFT JOIN smb_budget_account b ON b.id = e.budget_id LEFT JOIN res_users u ON u.id = e.decided_by_id ORDER BY e.id"""):
        print('effect', dict(zip(('ref', 'status', 'revision', 'amount', 'delegation', 'budget', 'decided_by', 'reason', 'reservation', 'receipts'), row)))
        events = sql(database, "SELECT kind, count(*) FROM smb_control_event WHERE payload->>'effect_ref' = %s GROUP BY kind ORDER BY kind", row[0])
        print('  events', dict(events))
    for row in sql(database, """SELECT public_id, permitted_action_keys, allowed_counterparty_refs, amount_limit_minor, status, valid_until - valid_from, g.login
                                FROM smb_delegation d JOIN res_users g ON g.id = d.grantor_id ORDER BY d.id"""):
        print('delegation', row)
    for row in sql(database, 'SELECT public_id, name, limit_minor, reserved_minor, committed_minor, currency FROM smb_budget_account ORDER BY id'):
        print('budget', row)


def cleanup():
    if not STATE.exists():
        return
    database = state()['database']
    sql('postgres', f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
    shutil.rmtree(FILESTORE / database, ignore_errors=True)
    STATE.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', choices=['prepare', 'serve', 'act', 'state', 'login', 'cleanup'])
    parser.add_argument('arguments', nargs='*')
    arguments = parser.parse_args()
    if arguments.command == 'act':
        act(*arguments.arguments)
    elif arguments.command == 'login':
        data = state()
        print(json.dumps({'owner': data['owner_login'], 'clerk': data['clerk_login']}))
    else:
        {'prepare': prepare, 'serve': serve, 'state': show, 'cleanup': cleanup}[arguments.command]()


if __name__ == '__main__':
    main()
