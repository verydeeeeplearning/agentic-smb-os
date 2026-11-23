"""Stage 1 end-to-end check: a customer package on real Odoo, from the package file to a changed package.

What runs: the control plane on a scratch control database with its own secret and backup folders, one customer database
created from the package file `packages/pos-shop-r1.json` (the Agent platform, sales orders, stock and the Toss POS sales
bundle), real `odoo-bin` processes for every install and setup step, and real pg_dump and pg_restore for the backup that a
package change takes before it installs anything.

What it shows:
  1. a package without the Agent platform, or with an unknown bundle, is refused and registers nothing;
  2. the package becomes a customer database with exactly the modules the control plane computed, a KRW company with a
     warehouse, the tool packs of its bundles and the model budget of the file, and the POS sales definition compiles there
     (the definition template of the pack, compiled with the packs that are on; no agent is run);
  3. a package change whose install fails is put back from the dump taken a moment before, and the customer stays out of
     service until an operator resumes it;
  4. the same change then installs the two added bundles, issues the key of the role that arrived with them, and both
     packs are on;
  5. taking the two bundles out again locks their modules and switches their pack off, and removes nothing;
  6. the Odoo tests of the Agent platform and of the POS sales module pass on a database with the same modules, built the
     same way (the same template, the same install) but without the accounts, keys and pack list of the customer, because
     the tests sign in as the administrator of a fresh database and expect every installed pack to be on.

Usage (repo root): .venv-smb-agent/Scripts/python.exe docs/implementation/b2b-custom-package/stage1/e2e_package.py [--skip-odoo-tests]
Needs: local PostgreSQL (54329), the template smb_os_tpl_core (build-template --bundles platform.core), free port 8070.
Everything it creates has a scratch name and is removed at the end. It calls no model and no outside service.
"""

import json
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

from saas.application.dtos import ChangePackageRequest, PackageClosureRequest, ProvisionPackageRequest, TenantRequest  # noqa: E402
from saas.application.errors import OdooCommandError, PackageChangeFailedError  # noqa: E402
from saas.domain.errors import RequiredBundleNotIncludedError, UnknownBundleError  # noqa: E402
from saas.domain.fingerprint import loss_differences  # noqa: E402
from saas.domain.package import PackageSpec, choose_template  # noqa: E402
from saas.infrastructure.composition import ControlPlane, ControlPlaneSettings  # noqa: E402

PY_ODOO = str(ROOT / '.venv-smb' / 'Scripts' / 'python.exe')
CONNECTION = dict(host='127.0.0.1', port=54329, user='smb_os')
SUFFIX = uuid4().hex[:6]
CONTROL, RUNTIME = f'smb_os_ctl_pkg_{SUFFIX}', f'smb_os_rt_pkg_{SUFFIX}'
TENANT = f'pk{SUFFIX}'
DATABASE, TEST_COPY = f'smb_os_t_{TENANT}', f'smb_os_bk_pkgtest_{SUFFIX}'
WORK = ROOT / '.local' / 'smb-os' / 'e2e-package' / SUFFIX
HERE = Path(__file__).parent
OUT = HERE / 'result-e2e-package.json'
PRELUDE = ROOT / 'saas' / 'infrastructure' / 'odoo_scripts' / '_prelude.py'
MARKER = 'SAAS_RESULT:'
SETTING, LOCKS = 'agentic_smb.tool_packs', 'saas.locked_menus'
TEST_MODULES = ('agentic_smb', 'agentic_smb_pos_sales')
POS, BOTH = ['pos.sales'], ['inventory.replenishment', 'pos.sales']
results, timings, numbers = {}, {}, {}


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
        print(f'     {name}: {timings[name]} s', flush=True)


def sql(database, statement, *params):
    with psycopg.connect(dbname=database, autocommit=True, connect_timeout=15, **CONNECTION) as connection:
        cursor = connection.execute(statement, params or None)  # without parameters a percent sign is plain text
        return cursor.fetchall() if cursor.description else []


def quietly(action, *arguments):
    try:
        action(*arguments)
    except Exception as error:
        print(f'clean-up step {getattr(action, "__name__", action)} failed: {type(error).__name__}: {error}', flush=True)


def package(revision, extra_bundles=()):
    """The package file of the example customer, for this run's scratch tenant and the given revision."""
    record = json.loads((HERE / 'packages' / 'pos-shop-r1.json').read_text(encoding='utf-8'))
    record.update(tenant_id=TENANT, revision=revision, bundles=[*record['bundles'], *extra_bundles])
    return PackageSpec.from_record(record)


def setting(key):
    rows = sql(DATABASE, 'SELECT value FROM ir_config_parameter WHERE key = %s', key)
    return json.loads(rows[0][0]) if rows and rows[0][0] else None


def company_facts():
    return sql(DATABASE, 'SELECT cur.name, (SELECT count(*) FROM stock_warehouse w WHERE w.company_id = co.id) '
                         'FROM res_company co JOIN res_currency cur ON cur.id = co.currency_id ORDER BY co.id')


def service_accounts():
    return dict(sql(DATABASE, "SELECT login, active FROM res_users WHERE login LIKE 'svc\\_%' ORDER BY login"))


def visible_menus(modules):
    """How many menus the modules define that a user can still see."""
    return sql(DATABASE, "SELECT count(*) FROM ir_ui_menu m JOIN ir_model_data d ON d.model = 'ir.ui.menu' AND d.res_id = m.id "
                         'WHERE d.module = ANY(%s) AND m.active', list(modules))[0][0]


def ask_packs(name):
    """Ask the customer database itself (one `odoo-bin shell`) which of the two packs are on and whether the POS sales
    definition template compiles. The replenishment pack has its own runtime and no such template."""
    source = (f'PAYLOAD = {json.dumps(json.dumps({"packs": BOTH, "compile": POS}))}\n' + PRELUDE.read_text(encoding='utf-8') + '\n'
              + (HERE / 'shell_check.py').read_text(encoding='utf-8'))
    command = [PY_ODOO, '-X', 'utf8', str(ROOT / 'odoo-bin'), 'shell', '-c', str(ROOT / '.local' / 'smb-os' / 'odoo.conf'), '-d', DATABASE,
               '--db-filter', f'^{DATABASE}$', '--no-http', '--logfile', str(WORK / f'shell-{name}.log')]
    with open(WORK / f'shell-{name}.stderr.log', 'ab') as stderr:
        completed = subprocess.run(command, input=source, text=True, encoding='utf-8', stdout=subprocess.PIPE, stderr=stderr, cwd=ROOT,
                                   timeout=900)
    lines = [line for line in completed.stdout.splitlines() if line.startswith(MARKER)]
    if completed.returncode or not lines:
        raise SystemExit(f'odoo shell {name} failed (exit {completed.returncode}); see {WORK / f"shell-{name}.stderr.log"}')
    return json.loads(lines[-1][len(MARKER):])


def run_odoo_tests(database):
    """The module tests on a copy of the customer database. Returns (failed, errors, tests) from the summary line of the log."""
    log = WORK / 'odoo-tests.log'
    tags = ','.join('/' + module for module in TEST_MODULES)
    command = [PY_ODOO, str(ROOT / 'odoo-bin'), '-c', str(ROOT / '.local' / 'smb-os' / 'odoo.conf'), '--http-port', '8070',
               '--without-demo=true', '-d', database, '--db-filter', f'^{database}$', '-u', ','.join(TEST_MODULES), '--test-tags', tags,
               '--stop-after-init', '--logfile', str(log)]
    completed = subprocess.run(command, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3000)
    found = re.findall(r'(\d+) failed, (\d+) error\(s\) of (\d+) tests', log.read_text(encoding='utf-8', errors='replace'))
    if not found:
        raise SystemExit(f'the Odoo test run printed no summary (exit {completed.returncode}); see {log}')
    return tuple(int(value) for value in found[-1])


def main():
    skip_tests = '--skip-odoo-tests' in sys.argv
    WORK.mkdir(parents=True)
    plane = ControlPlane(ControlPlaneSettings(control_database=CONTROL, runtime_database=RUNTIME, secrets_dir=WORK / 'secrets',
                                              backup_dir=WORK / 'backups', log_dir=WORK / 'logs'))
    databases, registry = plane.databases, plane.registry
    try:
        registry.ensure_schema()
        plane.runtime_store.ensure_database()
        first, second, third = package(1), package(2, ('purchase.orders', 'inventory.replenishment')), package(3)

        # ---- 1. what the package means, before anything exists
        closure = plane.compute_package_closure.execute(PackageClosureRequest(first, frozenset({'KR'})))
        wanted = frozenset(closure.modules)
        numbers['modules of the POS package'] = closure.module_count
        check('the package file names the Agent platform, sales, stock and POS sales, and their tool pack and setup steps',
              list(closure.tool_packs) == POS and list(closure.setup) == ['company_currency_krw', 'warehouse', 'korean_language', 'owner_role']
              and {'agentic_smb', 'agentic_smb_pos_sales', 'sale_stock'} <= wanted and 'purchase' not in wanted,
              (closure.module_count, closure.tool_packs, closure.setup))
        templates = {name: databases.installed_modules(name) for name in plane._package_templates if databases.exists(name)}
        numbers['template the rule picks'] = choose_template(templates, wanted)
        numbers['modules of that template'] = len(templates.get(numbers['template the rule picks'], ()))
        check('the smallest template is the only one without a module the package lacks', numbers['template the rule picks'] == 'smb_os_tpl_core',
              {name: len(modules - wanted) for name, modules in templates.items()})
        for label, spec, error in (('without the Agent platform', PackageSpec(TENANT, 1, ('sales.orders', 'inventory.stock')), RequiredBundleNotIncludedError),
                                   ('with an unknown bundle', PackageSpec(TENANT, 1, ('platform.core', 'pos.unknown')), UnknownBundleError)):
            try:
                plane.provision_tenant.execute_package(ProvisionPackageRequest(f'e2e-refused-{SUFFIX}', spec))
                refused = False
            except error:
                refused = True
            check(f'a package {label} is refused and registers nothing', refused and registry.list_all() == () and not databases.exists(DATABASE))

        # ---- 2. the customer database
        created = timed('provision the POS package', lambda: plane.provision_tenant.execute_package(ProvisionPackageRequest(f'e2e-{TENANT}', first)))
        view = created.tenant
        check('the customer is active on revision 1 of its package',
              created.created and (view.status, view.plan_name, view.package_revision) == ('active', 'package', 1), view)
        installed = databases.installed_modules(DATABASE)
        check('the database holds exactly the modules the control plane computed', installed == wanted,
              (sorted(wanted - installed), sorted(installed - wanted)))
        numbers['modules installed into the copy'] = len(installed) - numbers['modules of that template']
        check('every company keeps KRW and has a warehouse', company_facts() == [('KRW', 1)], company_facts())
        check('the tool pack list of the database is the one of the bundles', setting(SETTING) == POS, setting(SETTING))
        account = plane.gateway_accounts.find_by_tenant(TENANT)
        check('the model budget is the limit written in the package file', account.active and account.monthly_limit_micro_usd == 3_000_000,
              account.monthly_limit_micro_usd)
        check('revision 1 is stored as it was sent', registry.list_package_specs(TENANT) == (first,))
        check('no role of a module the package lacks got an account', 'replenishment_worker' not in view.service_roles
              and plane.secrets.get(TENANT, 'service/replenishment_worker') is None and all(service_accounts().values()), view.service_roles)
        repeated = plane.provision_tenant.execute_package(ProvisionPackageRequest(f'e2e-{TENANT}', first))
        check('the same request key returns the same customer without creating anything', not repeated.created and repeated.tenant == view)
        snapshots = registry.list_delivery_snapshots(TENANT)
        check('the first provision stores one readable snapshot', len(snapshots) == 1 and snapshots[0].event == 'provision'
              and snapshots[0].summary.fingerprint and not snapshots[0].error)
        report = timed('pack check on revision 1', lambda: ask_packs('r1'))
        check('in the customer database the POS sales pack is on and its definition compiles, and the replenishment pack is off',
              report['entitled'] == POS and report['compiled']['pos.sales']['ok']
              and report['state'] == {'inventory.replenishment': 'tool_pack_not_enabled', 'pos.sales': 'on'}, report)

        # ---- 3. a change whose install fails
        before = databases.fingerprint(DATABASE)
        runner, real_install = plane._runner, plane._runner.install_modules

        def install_then_fail(name, modules):
            real_install(name, modules)  # the database really changes before the failure
            raise OdooCommandError('injected by the e2e check: the Odoo process ended after it installed the modules')

        runner.install_modules = install_then_fail
        try:
            timed('a failing change, with dump and restore', lambda: plane.change_package.execute(ChangePackageRequest(second)))
            failure = None
        except PackageChangeFailedError as error:
            failure = str(error)
        finally:
            runner.install_modules = real_install
        check('the failed change says that the database was restored', failure is not None and 'restored from' in failure, failure)
        after = databases.fingerprint(DATABASE)
        check('the restored database has the modules and the rows it had before the change',
              databases.installed_modules(DATABASE) == wanted and loss_differences(before, after) == ()
              and loss_differences(after, before) == (), (loss_differences(before, after), loss_differences(after, before)))
        stopped = registry.get(TENANT)
        check('the customer stays on revision 1 and out of service, and no second revision is stored',
              (stopped.status.value, stopped.package_revision) == ('suspended', 1) and len(registry.list_package_specs(TENANT)) == 1
              and not plane.gateway_accounts.find_by_tenant(TENANT).active and not any(service_accounts().values()), stopped.status.value)
        check('the restored package did not leave a delivery snapshot', registry.list_delivery_snapshots(TENANT) == snapshots)
        plane.resume_tenant.execute(TenantRequest(TENANT))
        check('an operator resumes the customer', registry.get(TENANT).status.value == 'active' and all(service_accounts().values()))

        # ---- 4. the same change, now working
        changed = timed('add two bundles', lambda: plane.change_package.execute(ChangePackageRequest(second)))
        wanted_second = frozenset(plane.compute_package_closure.execute(PackageClosureRequest(second, frozenset({'KR'}))).modules)
        numbers['modules after adding two bundles'] = len(wanted_second)
        check('the change installed the two modules the new bundles name, behind a dump',
              changed.installed == ('purchase', 'agentic_smb_replenishment') and changed.backup is not None
              and (WORK / 'backups').exists() and any((WORK / 'backups').rglob('*')), (changed.installed, changed.backup))
        check('the database holds exactly the modules of revision 2', databases.installed_modules(DATABASE) == wanted_second,
              sorted(wanted_second ^ databases.installed_modules(DATABASE)))
        check('the customer is back in service on revision 2 with both tool packs',
              (changed.tenant.status, changed.tenant.package_revision) == ('active', 2) and list(changed.tool_packs) == BOTH
              and setting(SETTING) == BOTH and plane.gateway_accounts.find_by_tenant(TENANT).active, changed.tool_packs)
        check('the role that came with the replenishment module has an account and a stored key',
              'replenishment_worker' in changed.tenant.service_roles and plane.secrets.get(TENANT, 'service/replenishment_worker') is not None
              and service_accounts().get('svc_replenishment_worker') is True, changed.tenant.service_roles)
        report = timed('pack check on revision 2', lambda: ask_packs('r2'))
        check('on revision 2 both packs are on and the POS sales definition still compiles',
              report['state'] == {'inventory.replenishment': 'on', 'pos.sales': 'on'} and report['compiled']['pos.sales']['ok'], report)

        # ---- 5. taking the two bundles out again
        before = databases.fingerprint(DATABASE)
        removed = timed('remove two bundles', lambda: plane.change_package.execute(ChangePackageRequest(third)))
        gone = wanted_second - wanted
        numbers['modules locked'] = len(removed.locked)
        check('nothing is installed or uninstalled and no dump is taken', removed.installed == () and removed.backup is None
              and databases.installed_modules(DATABASE) == wanted_second)
        check('the modules the package no longer has are locked and recorded on the customer',
              set(removed.locked) == gone and registry.get(TENANT).locked_modules == gone and set(setting(LOCKS)) == gone, removed.locked)
        check('no menu of a locked module is visible', visible_menus(gone) == 0, visible_menus(gone))
        check('no row of a data table was lost', loss_differences(before, databases.fingerprint(DATABASE)) == ())
        check('the replenishment pack is off and the POS pack stays on', list(removed.tool_packs) == POS and setting(SETTING) == POS)
        report = timed('pack check on revision 3', lambda: ask_packs('r3'))
        check('on revision 3 the replenishment pack is refused although its module is still installed, and the POS definition compiles',
              report['state'] == {'inventory.replenishment': 'tool_pack_not_enabled', 'pos.sales': 'on'} and report['compiled']['pos.sales']['ok'],
              report)
        again = plane.change_package.execute(ChangePackageRequest(third))
        check('sending revision 3 again changes nothing', again.locked == () and again.unlocked == () and again.installed == ()
              and [spec.revision for spec in registry.list_package_specs(TENANT)] == [1, 2, 3])
        check('each applied package revision has one readable summary', [
            (row.event, row.package_revision, row.error) for row in registry.list_delivery_snapshots(TENANT)]
            == [('provision', 1, None), ('package_apply', 2, None), ('package_apply', 3, None)])

        # ---- 6. the module tests on a database with the modules of the package
        if not skip_tests:
            databases.clone(numbers['template the rule picks'], TEST_COPY)
            present = databases.installed_modules(TEST_COPY)
            timed('install the package modules for the test database',
                  lambda: plane._runner.install_modules(TEST_COPY, [module for module in closure.selected_modules if module not in present]))
            check('the test database holds exactly the modules of the package', databases.installed_modules(TEST_COPY) == wanted)
            failed, errors, tests = timed('Odoo tests on the package modules', lambda: run_odoo_tests(TEST_COPY))
            numbers['Odoo tests on the package modules'] = tests
            check('the Agent platform and POS sales tests pass on a database with only the modules of the package',
                  (failed, errors) == (0, 0) and tests > 0, (failed, errors, tests))
    finally:
        quietly(plane.runtime_store.drop, TENANT)
        quietly(plane.gateway_accounts.close, TENANT)
        for database in (DATABASE, TEST_COPY):
            quietly(databases.drop, database)
        for database in (CONTROL, RUNTIME):
            quietly(sql, 'postgres', f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
        if results and all(results.values()):
            shutil.rmtree(WORK, ignore_errors=True)  # kept after a failure: the logs say what happened
        OUT.write_text(json.dumps({'checks': results, 'timings_seconds': timings, 'numbers': numbers, 'tenant': TENANT},
                                  indent=2, default=str, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'ALL {len(results)} CHECKS PASSED' if results and all(results.values()) else 'SOME CHECKS FAILED')


if __name__ == '__main__':
    main()
