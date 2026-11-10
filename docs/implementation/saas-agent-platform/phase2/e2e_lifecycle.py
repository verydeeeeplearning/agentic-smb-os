"""Phase 2 end-to-end check: the whole tenant lifecycle through the real command line, on real databases.

It provisions a tenant from smb_os_tpl_starter, repeats the request, upgrades to Growth, downgrades to Starter,
suspends, refuses deletions that lack a backup or the confirmation, backs up, deletes, and restores the backup
into a scratch database to compare data. Everything it creates has a scratch name and is removed at the end
(the control database, the tenant, the snapshot and the restored copy).

Usage (repo root): .venv-smb-agent/Scripts/python.exe docs/implementation/saas-agent-platform/phase2/e2e_lifecycle.py
Needs: local PostgreSQL (54329) and the template database smb_os_tpl_starter (Growth is installed into the tenant
by the plan change), about 10 minutes.
"""

import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import psycopg

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from saas.infrastructure.composition import ControlPlane, ControlPlaneSettings  # noqa: E402
from saas.infrastructure.postgres_tenant_database import PostgresTenantDatabase  # noqa: E402

PY = str(ROOT / '.venv-smb-agent' / 'Scripts' / 'python.exe')
CONNECTION = dict(host='127.0.0.1', port=54329, user='smb_os')
FILESTORE = ROOT / '.local' / 'smb-os' / 'odoo-data' / 'filestore'
SUFFIX = uuid4().hex[:6]
CONTROL = f'smb_os_ctl_e2e_{SUFFIX}'
TENANT = f'e2e{SUFFIX}'
OUT = Path(__file__).with_name('result-e2e-lifecycle.json')
results, timings = {}, {}


def cli(*args, expect=0):
    started = time.monotonic()
    done = subprocess.run([PY, '-m', 'saas.infrastructure.cli', '--control-database', CONTROL, *args], cwd=ROOT,
                          capture_output=True, text=True, encoding='utf-8')
    timings[f'{len(timings) + 1:02d} {args[0]}' + (f' {args[args.index("--plan") + 1]}' if '--plan' in args else '')] = round(time.monotonic() - started, 1)
    if done.returncode != expect:
        raise SystemExit(f'cli {args} exited {done.returncode}, expected {expect}\nstdout: {done.stdout[:400]}\nstderr: {done.stderr[:400]}')
    return done


def js(done):
    return json.loads(done.stdout if done.returncode == 0 else done.stderr)


def sql(database, statement, *params):
    with psycopg.connect(dbname=database, autocommit=True, **CONNECTION) as connection:
        cursor = connection.execute(statement, params)
        return cursor.fetchall() if cursor.description else []


def exists(database):
    return bool(sql('postgres', 'SELECT 1 FROM pg_database WHERE datname = %s', database))


def check(name, condition, detail=''):
    results[name] = bool(condition)
    print(('PASS ' if condition else 'FAIL ') + name + (f'  [{detail}]' if detail else ''))
    if not condition:
        raise SystemExit(f'check failed: {name} {detail}')


def main():
    plane = ControlPlane(ControlPlaneSettings(control_database=CONTROL))
    databases = PostgresTenantDatabase(filestore_root=FILESTORE)
    tenant_db, snapshot, restored = f'smb_os_t_{TENANT}', None, f'smb_os_t_{TENANT}r'
    try:
        cli('init-control')
        started = time.monotonic()
        first = js(cli('provision', '--tenant', TENANT, '--plan', 'starter', '--request-key', f'e2e-{SUFFIX}'))
        timings['provision_total'] = round(time.monotonic() - started, 1)
        check('provision creates an active tenant', first['created'] and first['tenant']['status'] == 'active', first['tenant']['service_roles'])
        again = js(cli('provision', '--tenant', TENANT, '--plan', 'starter', '--request-key', f'e2e-{SUFFIX}'))
        check('the same request key creates nothing new', not again['created'] and again['tenant'] == first['tenant'])
        check('the tenant database exists with 107 modules', exists(tenant_db) and len(databases.installed_modules(tenant_db)) == 107)
        roles = [role for role in plane._roles if role.name in first['tenant']['service_roles']]
        keys = {role.name: plane.secrets.get(TENANT, f'service/{role.name}') for role in roles}
        report = plane._admin.inspect(tenant_db, roles, keys, plane.secrets.get(TENANT, 'admin_password'))
        check('stored admin password and every stored key work in the tenant', report['admin_password_accepted']
              and all(report['keys'].get(role.name) == role.login for role in roles), sorted(report['keys']))
        template_secret = sql('smb_os_tpl_starter', "SELECT value FROM ir_config_parameter WHERE key = 'database.secret'")[0][0]
        check('the tenant has its own database.secret', report['identity']['database.secret'] != template_secret)
        # A marker row written after provisioning: it must survive the plan changes and be found in the backup.
        sql(tenant_db, "INSERT INTO ir_config_parameter (key, value, create_date, write_date) VALUES ('saas.e2e_marker', 'kept', now(), now())")

        def marker():
            return sql(tenant_db, "SELECT value FROM ir_config_parameter WHERE key = 'saas.e2e_marker'")

        def partners():
            return sql(tenant_db, 'SELECT count(*) FROM res_partner')[0][0]

        grown = js(cli('change-plan', '--tenant', TENANT, '--plan', 'growth'))
        closure_growth = js(cli('plan-closure', '--plan', 'growth', '--country', 'KR'))
        check('upgrade installs exactly the Growth modules', grown['plan_name'] == 'growth' and grown['locked_modules'] == []
              and databases.installed_modules(tenant_db) == frozenset(closure_growth['modules']), closure_growth['module_count'])
        check('upgrade keeps the data written before it', marker() == [('kept',)])
        partners_before_downgrade = partners()  # installing apps adds contacts of its own, so the baseline is taken after the upgrade
        shrunk = js(cli('change-plan', '--tenant', TENANT, '--plan', 'starter'))
        check('downgrade locks the extra modules and removes none', shrunk['plan_name'] == 'starter' and len(shrunk['locked_modules']) == 77
              and databases.installed_modules(tenant_db) == frozenset(closure_growth['modules']), len(shrunk['locked_modules']))
        check('downgrade keeps the data', partners() == partners_before_downgrade and marker() == [('kept',)], partners())
        report = plane._admin.inspect(tenant_db)
        check('locked modules have hidden menus', len(report['locked_menus']) == 77 and sum(map(len, report['locked_menus'].values())) > 0,
              sum(map(len, report['locked_menus'].values())))

        refused = js(cli('delete', '--tenant', TENANT, '--confirm', TENANT, expect=2))
        check('deleting an active tenant is refused', refused['error'] == 'DeletionNotAllowedError' and exists(tenant_db))
        cli('suspend', '--tenant', TENANT)
        report = plane._admin.inspect(tenant_db, roles, keys)
        check('suspension stops the service keys', all(value is None for value in report['keys'].values()))
        refused = js(cli('delete', '--tenant', TENANT, '--confirm', TENANT, expect=2))
        check('deleting without a backup is refused', refused['error'] == 'BackupRequiredError' and exists(tenant_db))
        partners_at_backup = partners()
        backup = js(cli('backup', '--tenant', TENANT))
        snapshot = backup['location']
        check('backup is a database in the cluster', backup['kind'] == 'cluster_snapshot' and exists(snapshot), backup['size_bytes'])
        refused = js(cli('delete', '--tenant', TENANT, '--confirm', 'wrong', expect=2))
        check('deleting with a wrong confirmation is refused', refused['error'] == 'ConfirmationMismatchError' and exists(tenant_db))
        deleted = js(cli('delete', '--tenant', TENANT, '--confirm', TENANT))
        check('deletion removes the database, the file store and the secrets', deleted['status'] == 'deleted' and not exists(tenant_db)
              and not (FILESTORE / tenant_db).exists() and plane.secrets.get(TENANT, 'admin_password') is None)
        check('the backup survives the deletion', exists(snapshot))

        databases.clone(snapshot, restored)
        check('the backup restores into a database with the same data', sql(restored, 'SELECT count(*) FROM res_partner')[0][0] == partners_at_backup
              and sql(restored, "SELECT value FROM ir_config_parameter WHERE key = 'saas.e2e_marker'") == [('kept',)]
              and len(databases.installed_modules(restored)) == 184)
        check('the control plane keeps the deleted tenant and its backup', js(cli('show', '--tenant', TENANT))['status'] == 'deleted')
    finally:
        for name in (restored, snapshot):
            if name:
                databases.drop(name)
        databases.drop(tenant_db)  # only reached with a database when a check failed half way
        plane.secrets.delete_all(TENANT)
        with psycopg.connect(dbname='postgres', autocommit=True, **CONNECTION) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{CONTROL}" WITH (FORCE)')
        OUT.write_text(json.dumps({'finished_at': datetime.now(timezone.utc).isoformat(), 'checks': results, 'seconds': timings},
                                  indent=1, ensure_ascii=False), encoding='utf-8')
    print(json.dumps({'checks': len(results), 'passed': sum(results.values()), 'seconds': timings}))


if __name__ == '__main__':
    main()
