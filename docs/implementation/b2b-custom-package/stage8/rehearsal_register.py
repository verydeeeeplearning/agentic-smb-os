"""Task 8.2 rehearsal: the real adapter and the real shell scripts of the replenishment registration, against a clone of the test database.

What runs: a clone of `smb_os_test` (the database the Odoo tests use, with the current code of `agentic_smb_replenishment`) is made;
`rehearsal_prepare.py` makes in it a customer company with a store, two products without a company, a replenishment manager, the monitor
worker account `svc_replenishment_worker` as a member of the store, and one worker account that is not a member. Then
`OdooShellTenantAdmin.register_replenishment` (the adapter of the command `replenishment-register`) runs its real Odoo shell script
against the clone. The control database, the registry and the tenant commands are not involved: the clone is not a provisioned tenant,
because the template databases are not updated for the columns of task 8.1 yet.

What it shows: the first registration makes the supplier, the environment and a monitor that is on; the same registration again makes
nothing; other terms, a missing product or warehouse, an unknown store or manager and a worker account that is missing or not a member
are refused with their codes and leave the tables as they were; the acceptance reading of the store (`read_acceptance_facts`) reports
0 and 0 before and 1 and 1 after, and the three acceptance checks of the bundle go from failed to passed.

Usage (repo root): .venv-smb-agent/Scripts/python.exe docs/implementation/b2b-custom-package/stage8/rehearsal_register.py [--keep]
Needs: local PostgreSQL (54329) and the database smb_os_test. Nothing here touches a real customer: the clone is dropped at the end
unless --keep is given. The shell logs are written to .local/smb-os/stage8/."""
import configparser
import json
from dataclasses import replace
import subprocess
import sys
from pathlib import Path

import psycopg

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT))
LOGS = ROOT / '.local' / 'smb-os' / 'stage8'
LOGS.mkdir(parents=True, exist_ok=True)
DATABASE = 'smb_os_t_rh82'
SOURCE = 'smb_os_test'
CONFIG = ROOT / '.local' / 'smb-os' / 'odoo.conf'
PYTHON = ROOT / '.venv-smb' / 'Scripts' / 'python.exe'

from saas.application.errors import ReplenishmentRefusedError  # noqa: E402
from saas.domain.acceptance import acceptance_items, judge  # noqa: E402
from saas.domain.replenishment import check_terms  # noqa: E402
from saas.domain.service_role import ServiceRole  # noqa: E402
from saas.infrastructure.bundle_catalog_json import JsonBundleCatalogReader  # noqa: E402
from saas.infrastructure.odoo_shell_admin import OdooShellTenantAdmin  # noqa: E402

options = configparser.ConfigParser()
options.read(CONFIG, encoding='utf-8')
db = options['options']


def connect(name='postgres'):
    return psycopg.connect(host=db['db_host'], port=int(db['db_port']), user=db['db_user'], password=db['db_password'], dbname=name, autocommit=True)


def clone():
    with connect() as conn:
        conn.execute(f'DROP DATABASE IF EXISTS {DATABASE}')
        conn.execute(f'CREATE DATABASE {DATABASE} TEMPLATE {SOURCE}')


def drop():
    with connect() as conn:
        conn.execute(f'DROP DATABASE IF EXISTS {DATABASE}')


def prepare():
    command = [str(PYTHON), str(ROOT / 'odoo-bin'), 'shell', '-c', str(CONFIG), '-d', DATABASE, '--db-filter', f'^{DATABASE}$', '--no-http',
               '--logfile', str(LOGS / 'rehearsal-prepare.log')]
    completed = subprocess.run(command, input=(HERE / 'rehearsal_prepare.py').read_text(encoding='utf-8'), text=True, encoding='utf-8',
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=ROOT, timeout=600)
    lines = [line for line in completed.stdout.splitlines() if line.startswith('REHEARSAL:')]
    if completed.returncode or not lines:
        raise SystemExit('prepare failed: ' + completed.stderr[-1500:])
    return json.loads(lines[-1][len('REHEARSAL:'):])


def count(sql, *args):
    with connect(DATABASE) as conn:
        return conn.execute(sql, args).fetchone()[0]


STORE_REF = []


def snapshot():
    """What the registration may create in the rehearsal store, counted straight from the tables. The clone holds other stores too."""
    ref = STORE_REF[0]
    where = '(SELECT id FROM smb_store WHERE public_id = %s)'
    return {
        'suppliers': count("SELECT count(*) FROM res_partner WHERE supplier_rank > 0 AND name IN ('Rehearsal Bean Supplier', 'Rehearsal Another Supplier')"),
        'environments': count(f'SELECT count(*) FROM smb_replenishment_environment WHERE store_id = {where}', ref),
        'monitors': count(f'SELECT count(*) FROM smb_replenishment_monitor WHERE store_id = {where}', ref),
        'monitor_lines': count(f'SELECT count(*) FROM smb_replenishment_monitor_line l JOIN smb_replenishment_monitor m ON m.id = l.monitor_id WHERE m.store_id = {where}', ref),
    }


results = []


def check(name, condition, detail=''):
    results.append((name, bool(condition), detail))
    print(('PASS ' if condition else 'FAIL ') + name + (f'  [{detail}]' if detail and not condition else ''))


def main(keep):
    clone()
    try:
        world = prepare()
        store, warehouse = world['store_ref'], world['warehouse_code']
        STORE_REF.append(store)
        check('the store has the worker as its member and the owner who made it', set(world['members']) >= {'svc_replenishment_worker', 'rehearse_owner@cafe1'},
              str(world['members']))
        admin = OdooShellTenantAdmin(root=ROOT, python=PYTHON, config=CONFIG, log_dir=LOGS / 'shell', timeout=900)
        worker = ServiceRole('replenishment_worker', ('agentic_smb_replenishment.group_replenishment_worker',), 'smb_replenishment')

        def terms(**changes):
            values = dict(warehouse_code=warehouse, product_code='COFFEE-1KG', supplier_name='Rehearsal Bean Supplier',
                          supplier_email='order@bean.example.invalid', unit_price_minor=15000, reorder_point=3, target_qty=12, budget_minor=200000,
                          interval_seconds=60, max_tasks=100, name=None, deadline_hours=168)
            values.update(changes)
            return check_terms(**values)

        def register(owner_login=None, store_ref=store, worker_login=worker.login, **changes):
            return admin.register_replenishment(DATABASE, store_ref=store_ref, terms=terms(**changes), owner_login=owner_login, worker_login=worker_login)

        def refused(code, **kwargs):
            before = snapshot()
            try:
                register(**kwargs)
            except ReplenishmentRefusedError as error:
                check(f'refused {code}', error.code == code, error.code)
            else:
                check(f'refused {code}', False, 'it was accepted')
            check(f'  nothing changed after {code}', snapshot() == before, f'{before} -> {snapshot()}')

        catalog = JsonBundleCatalogReader(ROOT / 'saas' / 'config' / 'bundles.json').load()
        items = acceptance_items(catalog, catalog.draft('cafe1', ['inventory.replenishment']))
        logins = {'control_worker': 'svc_control_worker', 'replenishment_worker': worker.login}

        def acceptance():
            facts = admin.read_acceptance_facts(DATABASE, (), ())
            facts = replace(facts, stores=tuple(item for item in facts.stores if item.store_ref == store))  # the clone holds other stores too
            judged = judge([item for item in items if 'replenishment' in item.check], facts, logins)
            return facts, {result.check: result.verdict for result in judged}

        facts, verdicts = acceptance()
        store_facts = next(item for item in facts.stores if item.store_ref == store)
        check('before: the store reports 0 environments and 0 monitors', (store_facts.replenishment_environments, store_facts.replenishment_monitors) == (0, 0),
              str((store_facts.replenishment_environments, store_facts.replenishment_monitors)))
        check('before: the acceptance checks fail for the environment and the monitor and pass for the account',
              verdicts == {'replenishment_account_joined': 'passed', 'replenishment_environment_registered': 'failed',
                           'replenishment_monitor_enabled': 'failed'}, str(verdicts))

        first = register(owner_login='rehearse_owner@cafe1')
        check('first registration creates the environment, the monitor and the supplier',
              (first.environment_created, first.monitor_created, first.supplier_created, first.owner_login, first.environments, first.monitors)
              == (True, True, True, 'rehearse_owner@cafe1', 1, 1), str(first))
        after_first = snapshot()
        check('the tables hold 1 supplier, 1 environment, 1 monitor, 1 line', after_first == {'suppliers': 1, 'environments': 1, 'monitors': 1, 'monitor_lines': 1},
              str(after_first))
        with connect(DATABASE) as conn:
            row = conn.execute("SELECT email FROM res_partner WHERE name = 'Rehearsal Bean Supplier'").fetchone()
            mode = conn.execute('SELECT e.mode, e.approval_required, e.unit_price_minor, e.deadline_hours FROM smb_replenishment_environment e JOIN smb_store s ON s.id = e.store_id '
                                'WHERE s.public_id = %s', (store,)).fetchone()
            monitor = conn.execute('SELECT m.enabled, m.interval_seconds, m.max_tasks FROM smb_replenishment_monitor m JOIN smb_store s ON s.id = m.store_id '
                                   'WHERE s.public_id = %s', (store,)).fetchone()
        check('the supplier got the email, the environment is a customer one with approval and a week as the deadline, the monitor is on',
              row[0] == 'order@bean.example.invalid' and tuple(mode) == ('customer_erp', True, '15000', 168) and tuple(monitor) == (True, 60, 100),
              f'{row} {mode} {monitor}')

        again = register(owner_login='rehearse_owner@cafe1')
        check('running it again finds everything and creates nothing',
              (again.environment_created, again.monitor_created, again.supplier_created, again.environment_ref, again.monitor_ref)
              == (False, False, False, first.environment_ref, first.monitor_ref), str(again))
        check('  the tables are as they were', snapshot() == after_first)

        facts, verdicts = acceptance()
        store_facts = next(item for item in facts.stores if item.store_ref == store)
        check('after: the store reports 1 environment and 1 monitor', (store_facts.replenishment_environments, store_facts.replenishment_monitors) == (1, 1))
        check('after: the three acceptance checks pass', set(verdicts.values()) == {'passed'}, str(verdicts))

        refused('environment_exists_with_other_terms', unit_price_minor=16000)
        refused('monitor_exists_with_other_policy', reorder_point=4)
        refused('monitor_exists_with_other_policy', max_tasks=50)
        refused('environment_exists_with_other_terms', deadline_hours=200)
        refused('product_not_found', product_code='NO-SUCH-CODE')
        refused('warehouse_not_found', warehouse_code='NOPE')
        refused('owner_not_manager', owner_login='someone@else', product_code='COFFEE-2KG')
        refused('store_not_found', store_ref='store-9999', product_code='COFFEE-2KG')
        refused('monitor_worker_not_found', worker_login='svc_nobody', product_code='COFFEE-2KG')
        refused('monitor_worker_required', worker_login='svc_unjoined_worker', product_code='COFFEE-2KG')
        refused('environment_exists_with_other_terms', supplier_name='Rehearsal Another Supplier')

        # the second product registers when the worker is the right one: two environments and two monitors in one store
        second = register(product_code='COFFEE-2KG', supplier_email=None, deadline_hours=200)
        check('a second product registers; its supplier already exists',
              (second.environment_created, second.monitor_created, second.supplier_created, second.environments, second.monitors) == (True, True, False, 2, 2),
              str(second))
        with connect(DATABASE) as conn:
            hours = conn.execute('SELECT p.default_code, e.deadline_hours FROM smb_replenishment_environment e JOIN smb_store s ON s.id = e.store_id '
                                 'JOIN product_product p ON p.id = e.product_id WHERE s.public_id = %s ORDER BY p.default_code', (store,)).fetchall()
        check('each environment keeps the deadline it was registered with', [tuple(row) for row in hours] == [('COFFEE-1KG', 168), ('COFFEE-2KG', 200)], str(hours))
    finally:
        if not keep:
            drop()
    failed = [name for name, ok, _detail in results if not ok]
    print(f'{len(results) - len(failed)} of {len(results)} checks passed' + (f'; failed: {failed}' if failed else ''))
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main('--keep' in sys.argv))
