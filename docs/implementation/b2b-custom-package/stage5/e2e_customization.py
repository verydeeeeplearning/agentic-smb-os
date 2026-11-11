"""Stage 5 end-to-end check: modules made for one customer, a dedicated cell for that customer, and an upgrade that
changes that customer only.

What runs: the control plane through its COMMAND LINE on a scratch control database, two customer databases that are created
from package files, a real Odoo (`odoo-bin`) for every install, upgrade and test step, and real pg_dump and pg_restore for
the dump an upgrade takes first. The customer module is a small module written by this script into a scratch folder; the
dedicated cell is a second Odoo configuration (the development one plus that folder) listed in a scratch cells file. No model,
store, payment or message is involved.

What it shows:
  1. two cells are listed, and the module folder rules pass for the customer module in the dedicated cell;
  2. the shared cell refuses a package with modules of its own, and a package that names another cell, and registers nothing;
  3. the customer with the module is created in the dedicated cell and the other one in the shared cell: the module and its
     field exist in the first database only, a cell lists its own customers only, and a command given a customer of
     another cell is refused with the name of the cell to run it in;
  4. a package revision that adds a second module (one that needs the first) installs it, behind a dump;
  5. the tests of the modules pass on a copy of the customer database;
  6. the code of both modules changes and the dedicated cell upgrades: the customer gets the new fields, the other customer
     and its data are untouched; an upgrade of the shared cell does not reach the customer with the modules; a rehearsal in
     the dedicated cell changes nothing; the dedicated cell refuses to upgrade the templates;
  7. a module that cannot be imported stops the upgrade at its first Odoo step, with nothing changed; a module whose update
     fails rolls its customer back from the dump taken a moment before and leaves it out of service, and the other
     customer is untouched; after the module is repaired and the customer resumed, the upgrade works;
  8. a revision that adds a stored field to the partner makes every Odoo step before the update fail, because the code is
     ahead of the database (the upgrade and the suspend command both refuse and change nothing); the operator's way round
     it is to suspend the customer while the old code is still in place, put the new code, upgrade that customer (the
     suspended customer stays suspended) and resume it.

Usage (repo root): .venv-smb-agent/Scripts/python.exe docs/implementation/b2b-custom-package/stage5/e2e_customization.py
Needs: local PostgreSQL (54329), the template smb_os_tpl_core with the current addon code, free port 8072. Everything it
creates has a scratch name and is removed at the end.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import psycopg

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from saas.domain.fingerprint import loss_differences  # noqa: E402
from saas.infrastructure.composition import ControlPlane, ControlPlaneSettings  # noqa: E402

PY_AGENT = str(ROOT / '.venv-smb-agent' / 'Scripts' / 'python.exe')
PY_ODOO = str(ROOT / '.venv-smb' / 'Scripts' / 'python.exe')
CONNECTION = dict(host='127.0.0.1', port=54329, user='smb_os')
SUFFIX = uuid4().hex[:6]
CONTROL, RUNTIME = f'smb_os_ctl_cz_{SUFFIX}', f'smb_os_rt_cz_{SUFFIX}'
OWN, OTHER = f'czx{SUFFIX}', f'czy{SUFFIX}'  # the customer with modules of its own, and the one without
OWN_DB, OTHER_DB = f'smb_os_t_{OWN}', f'smb_os_t_{OTHER}'
CELL = f'cz{SUFFIX}'
LOYALTY, BOOKING = f'customer_{OWN}_loyalty', f'customer_{OWN}_booking'
WORK = ROOT / '.local' / 'smb-os' / 'e2e-customization' / SUFFIX
ADDONS = WORK / 'cell-addons'
CELLS_FILE, CELL_CONF = WORK / 'cells.json', WORK / 'cell.conf'
COPY = f'smb_os_bk_cz_{SUFFIX}'
HERE = Path(__file__).parent
OUT = HERE / 'result-e2e-customization.json'
results, timings, numbers, calls = {}, {}, {}, []


def check(name, condition, detail=''):
    results[name] = bool(condition)
    print(('PASS ' if condition else 'FAIL ') + name + (f'  [{detail}]' if detail != '' else ''), flush=True)
    if not condition:
        raise SystemExit(f'check failed: {name} {detail}')


def timed(name, action):
    started = time.monotonic()
    try:
        return action()
    finally:
        timings[name] = round(time.monotonic() - started, 1)


def sql(database, statement, *params):
    with psycopg.connect(dbname=database, autocommit=True, connect_timeout=15, **CONNECTION) as connection:
        cursor = connection.execute(statement, params or None)
        return cursor.fetchall() if cursor.description else []


def quietly(action, *arguments):
    try:
        action(*arguments)
    except Exception as error:  # cleaning up must not hide the result
        print('cleanup:', type(error).__name__, str(error)[:120])


def cli(*arguments, cell=None, expect=0):
    """One command of the control plane as an operator starts it. Returns what it printed (standard output, or standard
    error when it refused) as JSON."""
    command = [PY_AGENT, '-X', 'utf8', '-m', 'saas.infrastructure.cli', '--control-database', CONTROL, '--runtime-database', RUNTIME,
               '--backup-dir', str(WORK / 'backups'), '--cells-file', str(CELLS_FILE), *(['--cell', cell] if cell else []), *arguments]
    started = time.monotonic()
    done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding='utf-8', timeout=3000,
                          env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8'))
    name = f'cli-{len(calls) + 1:02d}-{arguments[0]}'
    calls.append({'command': arguments[0], 'cell': cell or 'shared', 'exit': done.returncode, 'seconds': round(time.monotonic() - started, 1)})
    (WORK / f'{name}.log').write_text(done.stdout + '\n--- stderr\n' + done.stderr, encoding='utf-8')
    if done.returncode != expect:
        shown = (done.stderr or done.stdout)[-2500:]
        for log in re.findall(r'see ([^"\s]+\.log)', shown):  # the Odoo log a refusal points at, shown before the cleanup removes it
            path = Path(log.replace('\\\\', '\\'))
            if path.exists():
                shown += f'\n--- {path}\n' + path.read_text(encoding='utf-8', errors='replace')[-9000:]
        raise SystemExit(f'{arguments[0]} ended with exit {done.returncode}, expected {expect}: {shown}')
    text = done.stdout if done.stdout.strip() else done.stderr
    return json.loads(text) if text.strip() else None


def model_of(name):
    return name.replace('_', '.') + '.note'  # the model the module has of its own, once it has fields for one


def table_of(name):
    return model_of(name).replace('.', '_')


def write_module(name, version, partner_fields, note_fields=(), depends=('base',), broken_import=False, broken_data=False):
    """A small module. It adds text fields to partners and, when `note_fields` is given, has a model of its own with those fields.
    `broken_import` makes the Python code fail when Odoo imports it. `broken_data` adds a data file that fails only when the module
    is updated: the registry still loads, so the control plane's own Odoo steps still start."""
    folder = ADDONS / name
    for sub in ('models', 'tests', 'data'):
        (folder / sub).mkdir(parents=True, exist_ok=True)
    manifest = {'name': name, 'version': version, 'depends': list(depends), 'installable': True, 'license': 'LGPL-3'}
    if broken_data:
        manifest['data'] = ['data/broken.xml']
        (folder / 'data' / 'broken.xml').write_text('<odoo><record id="broken" model="res.partner"><field name="no_such_field">1</field></record></odoo>',
                                                    encoding='utf-8')
    elif (folder / 'data' / 'broken.xml').exists():
        (folder / 'data' / 'broken.xml').unlink()
    (folder / '__manifest__.py').write_text(repr(manifest), encoding='utf-8')
    (folder / '__init__.py').write_text('from . import models\n', encoding='utf-8')
    imports = ['partner'] + (['note'] if note_fields else []) + (['broken'] if broken_import else [])
    (folder / 'models' / '__init__.py').write_text(''.join(f'from . import {item}\n' for item in imports), encoding='utf-8')
    (folder / 'models' / 'partner.py').write_text('from odoo import fields, models\n\n\nclass ResPartner(models.Model):\n    _inherit = "res.partner"\n\n'
                                                  + ''.join(f'    {field} = fields.Char()\n' for field in partner_fields), encoding='utf-8')
    if note_fields:
        (folder / 'models' / 'note.py').write_text(f'from odoo import fields, models\n\n\nclass Note(models.Model):\n    _name = "{model_of(name)}"\n'
                                                   '    _description = "Note"\n\n    name = fields.Char()\n'
                                                   + ''.join(f'    {field} = fields.Char()\n' for field in note_fields), encoding='utf-8')
    for stale, wanted in (('note.py', bool(note_fields)), ('broken.py', broken_import)):
        if not wanted and (folder / 'models' / stale).exists():
            (folder / 'models' / stale).unlink()
    if broken_import:
        (folder / 'models' / 'broken.py').write_text('raise ImportError("the module breaks on load, on purpose")\n', encoding='utf-8')
    (folder / 'tests' / '__init__.py').write_text('from . import test_fields\n', encoding='utf-8')
    body = ''.join(f'    def test_{field}(self):\n        partner = self.env["res.partner"].create({{"name": "x", "{field}": "v"}})\n'
                   f'        self.assertEqual(partner.{field}, "v")\n\n' for field in partner_fields)
    body += ''.join(f'    def test_note_{field}(self):\n        note = self.env["{model_of(name)}"].create({{"name": "x", "{field}": "v"}})\n'
                    f'        self.assertEqual(note.{field}, "v")\n\n' for field in note_fields)
    (folder / 'tests' / 'test_fields.py').write_text('from odoo.tests.common import TransactionCase\n\n\nclass FieldsTest(TransactionCase):\n' + body,
                                                     encoding='utf-8')


def write_package(path, tenant, revision, custom_modules=(), cell=None):
    spec = {'tenant_id': tenant, 'revision': revision, 'bundles': ['platform.core']}
    if custom_modules:
        spec['custom_modules'] = list(custom_modules)
    if cell:
        spec['cell'] = cell
    path.write_text(json.dumps(spec), encoding='utf-8')
    return path


def columns(database, table, *names):
    rows = sql(database, 'SELECT column_name FROM information_schema.columns WHERE table_name = %s AND column_name = ANY(%s)', table, list(names))
    return sorted(row[0] for row in rows)


def version_of(database, module):
    rows = sql(database, 'SELECT latest_version FROM ir_module_module WHERE name = %s AND state = %s', module, 'installed')
    return rows[0][0] if rows else None


def untouched(plane, database, before):
    return loss_differences(before, plane.databases.fingerprint(database)) == () and loss_differences(plane.databases.fingerprint(database), before) == ()


def run_module_tests(database, modules):
    log = WORK / 'odoo-tests.log'
    tags = ','.join('/' + module for module in modules)
    command = [PY_ODOO, str(ROOT / 'odoo-bin'), '-c', str(CELL_CONF), '--http-port', '8072', '--without-demo=true', '-d', database,
               '--db-filter', f'^{database}$', '-u', ','.join(modules), '--test-tags', tags, '--stop-after-init', '--logfile', str(log)]
    completed = subprocess.run(command, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3000)
    found = re.findall(r'(\d+) failed, (\d+) error\(s\) of (\d+) tests', log.read_text(encoding='utf-8', errors='replace'))
    if not found:
        raise SystemExit(f'the Odoo test run printed no summary (exit {completed.returncode}); see {log}')
    return tuple(int(value) for value in found[-1])


def main():
    WORK.mkdir(parents=True)
    shared_conf = ROOT / '.local' / 'smb-os' / 'odoo.conf'
    text = shared_conf.read_text(encoding='utf-8')
    line = next(item for item in text.splitlines() if item.startswith('addons_path'))
    CELL_CONF.write_text(text.replace(line, f'{line},{ADDONS}'), encoding='utf-8')
    base = {'name': 'shared', 'title': 'Shared cell', 'odoo_config': '.local/smb-os/odoo.conf', 'odoo_url_template': 'http://{tenant_id}.localhost:8069',
            'code_version': 'main', 'custom_modules_allowed': False}
    CELLS_FILE.write_text(json.dumps({'cells': [base, {'name': CELL, 'title': 'Cell of one customer', 'odoo_config': str(CELL_CONF),
                                                      'odoo_url_template': 'http://{tenant_id}.localhost:8079', 'code_version': 'main+e2e',
                                                      'custom_modules_allowed': True}]}), encoding='utf-8')
    plane_settings = dict(control_database=CONTROL, runtime_database=RUNTIME, backup_dir=WORK / 'backups', log_dir=WORK / 'logs', cells_file=CELLS_FILE)
    shared = ControlPlane(ControlPlaneSettings(**plane_settings))
    dedicated = ControlPlane(ControlPlaneSettings(cell=CELL, **plane_settings))
    try:
        cli('init-control')
        write_module(LOYALTY, '1.0', ['loyalty_code'])
        own_r1 = write_package(WORK / 'own-r1.json', OWN, 1, [LOYALTY], CELL)
        other_r1 = write_package(WORK / 'other-r1.json', OTHER, 1)

        # ---- 1. the cells, and the rules for the module
        cells = cli('cells')
        check('two cells are listed and neither has a customer yet', [(item['name'], item['tenants']) for item in cells] == [('shared', []), (CELL, [])], cells)
        report = cli('custom-module-check', '--tenant', OWN, '--path', str(ADDONS / LOYALTY), cell=CELL)
        check('the module follows the rules of the folder in the dedicated cell', report['passed'] and report['violations'] == [], report)
        report = cli('custom-module-check', '--tenant', OTHER, '--path', str(ADDONS / LOYALTY), cell=CELL, expect=4)
        check('the same module is refused for another customer by its name', [item['rule'] for item in report['violations']] == ['name'], report)

        # ---- 2. what the shared cell refuses
        error = cli('provision', '--package', str(own_r1), '--request-key', f'refused-1-{SUFFIX}', expect=2)
        check('the shared cell refuses a package that names the dedicated cell', error['error'] == 'CellMismatchError', error)
        no_cell = write_package(WORK / 'own-nocell.json', OWN, 1, [LOYALTY])
        error = cli('provision', '--package', str(no_cell), '--request-key', f'refused-2-{SUFFIX}', expect=2)
        check('the shared cell refuses a package with modules of its own', error['error'] == 'CellRefusesCustomModulesError', error)
        check('nothing was registered and no database was made', shared.registry.list_all() == () and not shared.databases.exists(OWN_DB))

        # ---- 3. the two customers
        made = timed('provision the customer without modules', lambda: cli('provision', '--package', str(other_r1), '--request-key', f'k-{OTHER}'))
        check('the customer without modules is active in the shared cell', (made['tenant']['status'], made['tenant']['cell']) == ('active', 'shared'), made['tenant'])
        made = timed('provision the customer with modules', lambda: cli('provision', '--package', str(own_r1), '--request-key', f'k-{OWN}', cell=CELL))
        check('the customer with modules is active in the dedicated cell', (made['tenant']['status'], made['tenant']['cell']) == ('active', CELL), made['tenant'])
        check('its database holds the module, and the other database does not', LOYALTY in dedicated.databases.installed_modules(OWN_DB)
              and LOYALTY not in shared.databases.installed_modules(OTHER_DB))
        check('the field of the module is a column in its database only', columns(OWN_DB, 'res_partner', 'loyalty_code') == ['loyalty_code']
              and columns(OTHER_DB, 'res_partner', 'loyalty_code') == [])
        check('a cell lists its own customers only', [item['tenant_id'] for item in cli('list')] == [OTHER]
              and [item['tenant_id'] for item in cli('list', cell=CELL)] == [OWN])
        error = cli('show', '--tenant', OWN, expect=2)
        check('a customer of another cell is refused with the cell to run the command in', error['error'] == 'TenantInOtherCellError'
              and f'--cell {CELL}' in error['message'], error)
        listing = cli('cells')
        check('the cells command shows every cell with its customers', [(item['name'], item['tenants']) for item in listing] == [('shared', [OTHER]), (CELL, [OWN])], listing)

        # ---- 4. a second module, needing the first
        write_module(BOOKING, '1.0', ['booking_ref'], depends=(LOYALTY,))
        own_r2 = write_package(WORK / 'own-r2.json', OWN, 2, [LOYALTY, BOOKING], CELL)
        report = cli('custom-module-check', '--tenant', OWN, '--path', str(ADDONS / BOOKING), cell=CELL)
        check('a module that needs another module of the same customer follows the rules', report['passed'], report)
        applied = timed('package revision 2', lambda: cli('package-apply', '--file', str(own_r2), cell=CELL))
        check('revision 2 installs the second module behind a dump', applied['installed'] == [BOOKING] and applied['backup'] is not None, applied['installed'])
        check('both modules are installed and the other customer has neither', {LOYALTY, BOOKING} <= dedicated.databases.installed_modules(OWN_DB)
              and not ({LOYALTY, BOOKING} & shared.databases.installed_modules(OTHER_DB)))

        # ---- 5. the tests of the modules, on a copy
        dedicated.databases.clone(OWN_DB, COPY)
        try:
            failed, errors, ran = timed('Odoo tests of the modules on a copy', lambda: run_module_tests(COPY, [LOYALTY, BOOKING]))
        finally:
            quietly(dedicated.databases.drop, COPY)
        numbers['tests of the modules'] = ran
        check('the tests of both modules ran and passed on the copy', (failed, errors) == (0, 0) and ran >= 2, (failed, errors, ran))

        # ---- 6. a change of the code, and who it reaches
        loyalty_table, booking_table = table_of(LOYALTY), table_of(BOOKING)
        write_module(LOYALTY, '1.1', ['loyalty_code'], ['tier'])
        write_module(BOOKING, '1.1', ['booking_ref'], ['slot'], depends=(LOYALTY,))
        own_before = dedicated.databases.fingerprint(OWN_DB)
        old_versions = (version_of(OWN_DB, LOYALTY), version_of(OWN_DB, BOOKING))
        refused = cli('upgrade-cell', '--module', 'agentic_smb', cell=CELL, expect=2)
        check('the dedicated cell refuses to upgrade the templates, before anything is changed', refused['error'] == 'CellDoesNotOwnTemplatesError'
              and untouched(dedicated, OWN_DB, own_before), refused)
        rehearsal = timed('rehearsal in the dedicated cell', lambda: cli('upgrade-cell', '--module', 'agentic_smb', '--no-templates', '--rehearse', cell=CELL))
        check('the rehearsal passes on a copy and changes nothing', [item['outcome'] for item in rehearsal['tenants']] == ['rehearsal_passed']
              and columns(OWN_DB, loyalty_table, 'tier') == [] and untouched(dedicated, OWN_DB, own_before), rehearsal['tenants'])
        reached = timed('upgrade of the shared cell', lambda: cli('upgrade-cell', '--module', 'agentic_smb', '--no-templates'))
        check('the upgrade of the shared cell reaches its customer only', [item['tenant_id'] for item in reached['tenants']] == [OTHER], reached['tenants'])
        other_before = shared.databases.fingerprint(OTHER_DB)  # after the upgrade of its own cell: what no later upgrade may change
        check('the customer with modules still has the old versions and no new column',
              (version_of(OWN_DB, LOYALTY), version_of(OWN_DB, BOOKING)) == old_versions and columns(OWN_DB, loyalty_table, 'tier') == []
              and untouched(dedicated, OWN_DB, own_before))
        upgraded = timed('upgrade of the dedicated cell', lambda: cli('upgrade-cell', '--module', 'agentic_smb', '--no-templates', cell=CELL))
        check('the upgrade of the dedicated cell upgrades its customer', [(item['tenant_id'], item['outcome']) for item in upgraded['tenants']] == [(OWN, 'upgraded')], upgraded['tenants'])
        check('the customer got the new fields through the modules its package lists', columns(OWN_DB, loyalty_table, 'tier') == ['tier']
              and columns(OWN_DB, booking_table, 'slot') == ['slot'] and (version_of(OWN_DB, LOYALTY), version_of(OWN_DB, BOOKING)) != old_versions,
              (version_of(OWN_DB, LOYALTY), version_of(OWN_DB, BOOKING)))
        check('the other customer has no module of its own and its data is the same as before the upgrade of the dedicated cell',
              untouched(shared, OTHER_DB, other_before) and columns(OTHER_DB, loyalty_table, 'tier') == [] and columns(OTHER_DB, 'res_partner', 'loyalty_code') == [])

        # ---- 7. a module that breaks, in two ways
        own_before, good_version = dedicated.databases.fingerprint(OWN_DB), version_of(OWN_DB, LOYALTY)
        write_module(LOYALTY, '1.2', ['loyalty_code'], ['tier', 'memo'], broken_import=True)
        stopped = cli('upgrade-cell', '--module', 'agentic_smb', '--no-templates', cell=CELL, expect=4)
        item = stopped['tenants'][0]
        check('code that cannot be imported stops the upgrade at the first step: nothing was changed and the customer stays in service',
              item['outcome'] == 'failed' and 'nothing was changed' in item['detail'] and dedicated.registry.get(OWN).status.value == 'active'
              and untouched(dedicated, OWN_DB, own_before) and version_of(OWN_DB, LOYALTY) == good_version, item)
        write_module(LOYALTY, '1.2', ['loyalty_code'], ['tier', 'memo'], broken_data=True)
        broken = timed('upgrade with a data file that fails', lambda: cli('upgrade-cell', '--module', 'agentic_smb', '--no-templates', cell=CELL, expect=4))
        item = broken['tenants'][0]
        check('a failing update restores the customer from the dump taken a moment before and the rollout reports it', item['outcome'] == 'rolled_back' and item['backup'], item)
        check('the database is what it was before the upgrade and the customer is out of service',
              untouched(dedicated, OWN_DB, own_before) and version_of(OWN_DB, LOYALTY) == good_version and columns(OWN_DB, loyalty_table, 'memo') == []
              and dedicated.registry.get(OWN).status.value == 'suspended')
        check('the other customer is untouched and still in service', untouched(shared, OTHER_DB, other_before) and shared.registry.get(OTHER).status.value == 'active')
        cli('resume', '--tenant', OWN, cell=CELL)
        write_module(LOYALTY, '1.2', ['loyalty_code'], ['tier', 'memo'])  # the repaired module
        again = timed('upgrade with the repaired module', lambda: cli('upgrade-cell', '--module', 'agentic_smb', '--no-templates', cell=CELL))
        check('the repaired module upgrades, and the customer is back in service', [item['outcome'] for item in again['tenants']] == ['upgraded']
              and columns(OWN_DB, loyalty_table, 'memo') == ['memo'] and dedicated.registry.get(OWN).status.value == 'active')

        # ---- 8. a new stored field on the partner: the code is ahead of the database for every Odoo step before the update
        own_before = dedicated.databases.fingerprint(OWN_DB)
        write_module(LOYALTY, '1.3', ['loyalty_code', 'loyalty_since'], ['tier', 'memo'])
        ahead = cli('upgrade-cell', '--module', 'agentic_smb', '--no-templates', cell=CELL, expect=4)['tenants'][0]
        check('with the new field in the code, the first Odoo step cannot start and the upgrade stops with nothing changed',
              ahead['outcome'] == 'failed' and 'nothing was changed' in ahead['detail'] and untouched(dedicated, OWN_DB, own_before), ahead)
        check('the suspend command cannot start Odoo either', cli('suspend', '--tenant', OWN, cell=CELL, expect=1)['error'] == 'OdooCommandError')
        write_module(LOYALTY, '1.2', ['loyalty_code'], ['tier', 'memo'])  # the procedure: suspend while the code is still the old one
        cli('suspend', '--tenant', OWN, cell=CELL)
        write_module(LOYALTY, '1.3', ['loyalty_code', 'loyalty_since'], ['tier', 'memo'])
        done = timed('upgrade of a customer suspended on purpose', lambda: cli('upgrade-cell', '--module', 'agentic_smb', '--no-templates', '--tenants', OWN, cell=CELL))
        check('a customer that is suspended first is upgraded: the update makes the column, and the customer stays suspended',
              [item['outcome'] for item in done['tenants']] == ['upgraded'] and columns(OWN_DB, 'res_partner', 'loyalty_since') == ['loyalty_since']
              and dedicated.registry.get(OWN).status.value == 'suspended')
        cli('resume', '--tenant', OWN, cell=CELL)
        check('the operator resumes it and it is in service', dedicated.registry.get(OWN).status.value == 'active')
        check('after all of it the other customer is still the same', untouched(shared, OTHER_DB, other_before))
    finally:
        OUT.write_text(json.dumps({'checks': results, 'numbers': numbers, 'timings_seconds': timings, 'commands': calls}, indent=2, ensure_ascii=False),
                       encoding='utf-8')
        for tenant, database in ((OWN, OWN_DB), (OTHER, OTHER_DB)):
            quietly(shared.runtime_store.drop, tenant)
            quietly(shared.gateway_accounts.close, tenant)
            quietly(shared.secrets.delete_all, tenant)
            quietly(shared.databases.drop, database)
            for pattern in (f'{database}*', f'smb_os_bk_*_{tenant}_*'):  # the logs of the tenant and of the copies a rehearsal made
                for path in (ROOT / '.local' / 'smb-os' / 'tenants').glob(pattern):
                    path.unlink(missing_ok=True)
        quietly(shared.databases.drop, COPY)
        for name in (CONTROL, RUNTIME):
            quietly(sql, 'postgres', f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        shutil.rmtree(WORK, ignore_errors=True)
    print(f'ALL {len(results)} CHECKS PASSED')


if __name__ == '__main__':
    main()
