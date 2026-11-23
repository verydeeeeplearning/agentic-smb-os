"""Phase 6 end-to-end check: backup and restore, upgrade rehearsal and rollback, usage export, alerts, and a recovery drill, on real databases.

What runs: the control plane on a scratch control database, three tenants (A, B, C) provisioned from smb_os_tpl_starter (that
template was built before Phase 5, so it lacks the two Phase 5 tables and a real module update has something to change), the model
gateway as a thread with a stand-in for the provider (no real provider is called), real `odoo-bin shell` and `odoo-bin -u` processes,
and the real pg_dump and pg_restore of this repository. The real command line is used for the commands an operator would type.

What it shows:
  backup    a pg_dump of a tenant in service gives a folder with dump, file store and manifest; the restore into a new database passes
            the exact comparison with the manifest AND Odoo itself reads the copy (partners, the bytes of a stored file, modules);
            a damaged dump is refused before any database is created; the schedule backs up and verifies the tenants that need it
  usage     the export equals the ledger, row for row, and the CSV of the command line says the same
  alerts    an unreachable gateway, an expired worker lease, a budget near its limit, an exhausted budget and a missing tenant
            database are each reported as the alert of that name, in JSON and in Prometheus text, with the exit code 4 when critical
  upgrade   a rehearsal changes nothing real; a real rollout in which the update of tenant B loses rows rolls B back from its own
            dump (B equals that dump again, suspended), while A and C are upgraded and lose nothing; the command line then upgrades B
  prune     the retention policy removes the older dumps, the folders on disk and the records agree afterwards
  drill     the database of tenant C is dropped, the monitor reports it, `restore` brings it back under its own name from the newest
            dump, Odoo reads it, and the time from the alert to a readable tenant is measured

Usage (repo root): .venv-smb-agent/Scripts/python.exe docs/implementation/saas-agent-platform/phase6/e2e_operations.py
Needs: local PostgreSQL (54329), the templates smb_os_tpl_*, pg_dump and pg_restore in .local/smb-os/pg-client, free port 8192.
Everything it creates has a scratch name and is removed at the end. The real templates are never changed (the rehearsal updates copies).
"""

import csv
import io
import json
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import psycopg
import requests

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT)]

from saas.application.dtos import (AcquireLeaseRequest, CellHealthRequest, ChangeModelBudgetRequest, ExportUsageRequest,  # noqa: E402
                                   ProvisionTenantRequest, RestoreBackupRequest, ScheduledBackupRequest, TenantRequest, UpgradeCellRequest)
from saas.application.errors import BackupRestoreError  # noqa: E402
from saas.domain.backup import PG_DUMP, BackupRecord  # noqa: E402
from saas.domain.fingerprint import loss_differences, restore_differences  # noqa: E402
from saas.domain.monitoring import MonitorThresholds  # noqa: E402
from saas.infrastructure.composition import ControlPlane, ControlPlaneSettings  # noqa: E402
from saas.infrastructure.postgres_tenant_database import PostgresTenantDatabase  # noqa: E402
from saas.tests.fake_upstream import FakeUpstream  # noqa: E402

PY_AGENT = str(ROOT / '.venv-smb-agent' / 'Scripts' / 'python.exe')
PY_ODOO = str(ROOT / '.venv-smb' / 'Scripts' / 'python.exe')
CONNECTION = dict(host='127.0.0.1', port=54329, user='smb_os')
FILESTORE = ROOT / '.local' / 'smb-os' / 'odoo-data' / 'filestore'
SUFFIX = uuid4().hex[:6]
CONTROL, RUNTIME = f'smb_os_ctl_e2e6_{SUFFIX}', f'smb_os_rt_e2e6_{SUFFIX}'
A, B, C = f'tpa{SUFFIX}', f'tpb{SUFFIX}', f'tpc{SUFFIX}'
TENANTS = (A, B, C)
DB = {tenant: f'smb_os_t_{tenant}' for tenant in TENANTS}
GATEWAY_PORT, DOWN_PORT, ODOO_PORT = 8192, 8193, 8072
WORK = ROOT / '.local' / 'smb-os' / 'e2e6' / SUFFIX
BACKUPS = WORK / 'backups'
HERE = Path(__file__).parent
OUT = HERE / 'result-e2e-operations.json'
PRELUDE = ROOT / 'saas' / 'infrastructure' / 'odoo_scripts' / '_prelude.py'
MARKER = 'SAAS_RESULT:'
MODULES = ('agentic_smb', 'agentic_smb_replenishment')
SEED = {A: (5, 4000), B: (8, 9000), C: (3, 2500)}  # partners, repeats of the stored line
CALLS = {A: 3, B: 5, C: 0}
results, timings, numbers = {}, {}, {}
captured = []  # everything the command line printed, scanned for secrets at the end


def check(name, condition, detail=''):
    results[name] = bool(condition)
    print(('PASS ' if condition else 'FAIL ') + name + (f'  [{detail}]' if detail != '' else ''), flush=True)
    if not condition:
        raise SystemExit(f'check failed: {name} {detail}')


def sql(database, statement, *params):
    with psycopg.connect(dbname=database, autocommit=True, **CONNECTION) as connection:
        cursor = connection.execute(statement, params or None)  # without parameters a literal % in the statement is not a placeholder
        return cursor.fetchall() if cursor.description else []


def quietly(action, *arguments):
    """Clean-up must not hide the failure that made it necessary."""
    try:
        action(*arguments)
    except Exception as error:
        print(f'clean-up step {getattr(action, "__name__", action)} failed: {type(error).__name__}: {error}', flush=True)


def timed(name, action, *arguments):
    started = time.monotonic()
    value = action(*arguments)
    timings[name] = round(time.monotonic() - started, 1)
    return value


def shell(database, script, payload, name):
    source = f'PAYLOAD = {json.dumps(json.dumps(payload))}\n' + PRELUDE.read_text(encoding='utf-8') + '\n' + (HERE / script).read_text(encoding='utf-8')
    command = [PY_ODOO, '-X', 'utf8', str(ROOT / 'odoo-bin'), 'shell', '-c', str(ROOT / '.local' / 'smb-os' / 'odoo.conf'), '-d', database,
               '--db-filter', f'^{database}$', '--no-http', '--logfile', str(WORK / f'shell-{name}.log')]
    started = time.monotonic()
    with open(WORK / f'shell-{name}.stderr.log', 'ab') as stderr:
        completed = subprocess.run(command, input=source, text=True, encoding='utf-8', stdout=subprocess.PIPE, stderr=stderr, cwd=ROOT, timeout=900)
    timings[f'odoo shell {name}'] = round(time.monotonic() - started, 1)
    lines = [line for line in completed.stdout.splitlines() if line.startswith(MARKER)]
    if completed.returncode or not lines:
        raise SystemExit(f'odoo shell {name} failed (exit {completed.returncode}); see {WORK / f"shell-{name}.stderr.log"}')
    return json.loads(lines[-1][len(MARKER):])


def cli(*arguments):
    """The real command line of this repository against the scratch databases: (exit code, stdout, stderr)."""
    command = [PY_AGENT, '-X', 'utf8', '-m', 'saas.infrastructure.cli', '--control-database', CONTROL, '--runtime-database', RUNTIME,
               '--backup-dir', str(BACKUPS), *arguments]
    completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding='utf-8', timeout=3600)
    captured.extend([completed.stdout, completed.stderr])
    return completed.returncode, completed.stdout, completed.stderr


def has_table(database, table):
    return sql(database, 'SELECT to_regclass(%s) IS NOT NULL', f'public.{table}')[0][0]


def facts(tenant):
    """What the tenant holds, counted straight in PostgreSQL and in the file store, not with the code under test."""
    database = DB[tenant]
    store = FILESTORE / database
    files = [path for path in store.rglob('*') if path.is_file()] if store.is_dir() else []
    return {'partners': sql(database, 'SELECT count(*) FROM res_partner WHERE name LIKE %s', f'p6 {tenant} %')[0][0],
            'attachments': sql(database, 'SELECT count(*) FROM ir_attachment WHERE name = %s', f'p6 file {tenant}')[0][0],
            'users': sql(database, 'SELECT count(*) FROM res_users')[0][0], 'files': len(files), 'file_bytes': sum(path.stat().st_size for path in files),
            'modules': sql(database, "SELECT count(*) FROM ir_module_module WHERE state = 'installed'")[0][0],
            'tables': sql(database, "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")[0][0],
            'phase5_tables': has_table(database, 'smb_pack_effect') and has_table(database, 'smb_pack_effect_receipt')}


def ours():
    """The databases of this run that exist now."""
    return sorted(row[0] for row in sql('postgres', 'SELECT datname FROM pg_database WHERE datname LIKE %s', f'%{SUFFIX}%'))


def codes(report):
    return {(alert.code, alert.subject) for alert in report.alerts}


class LosingRunner:
    """The real runner, plus a fault: after the real update of one database, two of its partners are gone (a migration that loses data)."""

    def __init__(self, inner, database):
        self._inner, self._database = inner, database

    def upgrade_modules(self, name, modules):
        self._inner.upgrade_modules(name, modules)
        if name == self._database:
            sql(name, 'DELETE FROM res_partner WHERE id IN (SELECT id FROM res_partner WHERE name LIKE %s ORDER BY id LIMIT 2)', f'p6 {B} %')
            sql(name, "UPDATE smb_config_item SET source_id = 0 WHERE kind = 'role_assignment'")

    def __getattr__(self, attribute):
        return getattr(self._inner, attribute)


def main():
    WORK.mkdir(parents=True)
    key_file = WORK / 'model.env'
    key_file.write_text(f'OPENAI_API_KEY=sk-E2E6-PROVIDER-CANARY-{uuid4().hex}\n', encoding='utf-8')
    upstream = FakeUpstream()
    upstream.__enter__()
    settings = ControlPlaneSettings(control_database=CONTROL, runtime_database=RUNTIME, backup_dir=BACKUPS, http_port=ODOO_PORT,
                                    gateway_url=f'http://127.0.0.1:{GATEWAY_PORT}', model_provider_url=upstream.base_url, model_key_file=key_file)
    plane = ControlPlane(settings)
    databases = PostgresTenantDatabase(filestore_root=FILESTORE)
    gateway_url, down_url = f'http://127.0.0.1:{GATEWAY_PORT}', f'http://127.0.0.1:{DOWN_PORT}'
    server, completed = None, False
    try:
        plane.registry.ensure_schema()
        plane.runtime_store.ensure_database()

        # ---- three real tenants, each with data of its own
        for tenant in TENANTS:
            created = timed(f'provision {tenant}', plane.provision_tenant.execute, ProvisionTenantRequest(f'e2e6-{tenant}', tenant, 'starter'))
            check(f'{tenant} is active', created.created and created.tenant.status == 'active')
            snapshot = plane.registry.latest_delivery_snapshot(tenant)
            check(f'{tenant} has a readable provision snapshot', snapshot and snapshot.event == 'provision' and not snapshot.error)
        seeded = {tenant: shell(DB[tenant], 'shell_seed.py', {'tag': tenant, 'partners': SEED[tenant][0], 'file_repeat': SEED[tenant][1]}, f'seed-{tenant}')
                  for tenant in TENANTS}
        base = {tenant: facts(tenant) for tenant in TENANTS}
        numbers['base'] = base
        check('every tenant holds its own seeded partners and a stored file', all(
            base[t]['partners'] == SEED[t][0] and base[t]['attachments'] == 1 and base[t]['files'] >= 1 and seeded[t]['stored_in_file_store'] for t in TENANTS), base)
        before_fingerprint = {tenant: databases.fingerprint(DB[tenant]) for tenant in TENANTS}

        # ---- a backup of a tenant in service, restored and read by Odoo
        backup = timed('pg_dump backup of A (in service)', plane.backup_dump.execute, TenantRequest(A))
        folder = BACKUPS / backup.location
        manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
        numbers['backup A'] = {'bytes': backup.size_bytes, 'files': sorted(path.name for path in folder.iterdir())}
        check('the backup is a folder with the dump, the file store and the manifest', numbers['backup A']['files'] == ['database.dump', 'files.zip', 'manifest.json'])
        check('the manifest records the row counts, the checksums, the modules and the file store of the very snapshot',
              manifest['fingerprint']['table_counts']['res_partner'] == sql(DB[A], 'SELECT count(*) FROM res_partner')[0][0]
              and manifest['fingerprint']['file_count'] == base[A]['files'] and len(manifest['fingerprint']['modules']) == base[A]['modules'])
        check('the tenant stays in service while it is backed up', plane.registry.get(A).status.value == 'active')

        copy = f'smb_os_bk_rs_{SUFFIX}'
        report = plane.restore_backup.execute(RestoreBackupRequest(A, location=backup.location, kind=PG_DUMP, target_database=copy, keep=True))
        timings['restore of A (create, pg_restore, files, exact comparison)'] = round(report.seconds, 1)
        check('the restore equals the manifest exactly and the copy is kept', report.kept and databases.exists(copy) and report.database == copy)
        stored_check = plane.registry.latest_restore_check(A)
        check('the restore test is recorded as passed', stored_check is not None and stored_check.ok and not stored_check.differences)
        read = shell(copy, 'shell_read.py', {'tag': A}, 'read-copy')
        check('Odoo reads the copy: the partners, the bytes of the stored file, the modules and the stores',
              read['partners'] == base[A]['partners'] and read['sha256'] == seeded[A]['sha256'] and read['modules'] == base[A]['modules'] and read['users'] == base[A]['users'],
              read)
        check('the copy differs from the live tenant only by its name', facts_of_database(copy, A) == {k: base[A][k] for k in ('partners', 'attachments', 'users', 'files', 'file_bytes', 'modules')})
        databases.drop(copy)
        check('the restored copy and its file store are removed afterwards', not databases.exists(copy) and not (FILESTORE / copy).exists())

        damaged = BACKUPS / A / 'damaged'
        shutil.copytree(folder, damaged)
        with open(damaged / 'database.dump', 'r+b') as dump:
            dump.seek(2000)
            byte = dump.read(1)
            dump.seek(2000)
            dump.write(bytes([byte[0] ^ 0xFF]))
        target = f'smb_os_bk_bad_{SUFFIX}'
        try:
            plane._dump_backup.restore(BackupRecord(kind=PG_DUMP, location=f'{A}/damaged', taken_at=datetime.now(timezone.utc), size_bytes=0), target)
            refusal = None
        except BackupRestoreError as error:
            refusal = str(error)
        check('a dump with one changed byte is refused before any database is created', refusal and 'does not match its manifest' in refusal and not databases.exists(target), refusal)
        shutil.rmtree(damaged)

        # ---- the schedule: A has a fresh dump, B and C need one; each new dump is restored into a scratch database and compared
        items = {item.tenant_id: item for item in timed('scheduled backups (2 dumps, 2 verified restores)', plane.scheduled_backups.execute, ScheduledBackupRequest(24, True))}
        check('the schedule skips the tenant with a fresh dump and backs up and verifies the others',
              items[A].action == 'fresh' and items[B].action == items[C].action == 'backed_up' and items[B].verified and items[C].verified, {k: v.action for k, v in items.items()})
        check('the restore tests of all three tenants are recorded as passed', all(plane.registry.latest_restore_check(t) and plane.registry.latest_restore_check(t).ok for t in TENANTS))
        check('no scratch database of the verification is left', ours() == sorted([*DB.values(), CONTROL, RUNTIME]), ours())

        # ---- usage: real calls through the real gateway, then the export against the ledger
        server = plane.model_gateway_server('127.0.0.1', GATEWAY_PORT)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        tokens = {tenant: plane.secrets.get(tenant, 'gateway_token').reveal() for tenant in TENANTS}

        def call(tenant):
            return requests.post(f'{gateway_url}/v1/responses', json={'model': 'gpt-6-luna', 'input': 'x'}, headers={'Authorization': 'Bearer ' + tokens[tenant]}, timeout=30)

        for tenant, count in CALLS.items():
            for _ in range(count):
                check(f'a model call of {tenant} is relayed', call(tenant).status_code == 200)
        export = plane.export_usage.execute(ExportUsageRequest(None))
        rows = {row.tenant_id: row for row in export.rows}
        ledger = {row[0]: row[1:] for row in sql(CONTROL, "SELECT tenant_id, count(*), COALESCE(SUM(actual_micro_usd) FILTER (WHERE status = 'settled'), 0)::bigint, "
                                                 "COALESCE(SUM(reserved_micro_usd) FILTER (WHERE status IN ('held', 'unknown')), 0)::bigint, "
                                                 "count(*) FILTER (WHERE status = 'rejected') FROM model_calls GROUP BY tenant_id")}
        zero = (0, 0, 0, 0)
        numbers['usage'] = {t: vars(rows[t]) for t in TENANTS}
        check('the export equals the ledger for every tenant', all(
            (rows[t].calls, rows[t].settled_micro_usd, rows[t].held_micro_usd, rows[t].rejected_calls) == tuple(ledger.get(t, zero)) for t in TENANTS), ledger)
        check('the calls counted are the calls made, and the provider received exactly them', [rows[t].calls for t in TENANTS] == [CALLS[t] for t in TENANTS] and len(upstream.requests) == sum(CALLS.values()))
        check('the totals are the sums of the rows', export.totals.calls == sum(CALLS.values()) and export.totals.settled_micro_usd == sum(r.settled_micro_usd for r in export.rows))
        code, out, _ = cli('export-usage', '--format', 'csv')
        table = {line['tenant_id']: line for line in csv.DictReader(io.StringIO(out))}
        check('the CSV of the command line says the same', code == 0 and all(int(table[t]['calls']) == CALLS[t] and int(table[t]['settled_micro_usd']) == rows[t].settled_micro_usd for t in TENANTS), list(table))

        # ---- the monitor: each situation is reported as the alert of its name
        def health(url=None, grace=60):
            return ControlPlane(replace(settings, thresholds=MonitorThresholds(lease_grace_seconds=grace))).cell_health.execute(CellHealthRequest(gateway_url=url))

        steady = health(gateway_url)
        check('with the gateway up and every tenant backed up there is nothing above info', {a.severity for a in steady.alerts} <= {'info'}, sorted(codes(steady)))
        check('an unreachable gateway is critical', any(a.code == 'gateway_unreachable' and a.severity == 'critical' for a in health(down_url).alerts))
        code, out, _ = cli('monitor', '--gateway-url', down_url, '--format', 'prometheus')
        lines = out.splitlines()
        check('the Prometheus text says it, and the exit code is 4', code == 4 and 'smb_os_alerts{severity="critical"} 1' in lines and 'smb_os_tenants{status="active"} 3' in lines
              and f'smb_os_tenant_database_up{{tenant="{A}"}} 1' in lines and f'smb_os_restore_check_ok{{tenant="{B}"}} 1' in lines, code)
        code, out, _ = cli('monitor', '--gateway-url', gateway_url)
        check('with the gateway up the exit code is 0', code == 0 and json.loads(out)['status_counts'] == {'active': 3}, code)

        plane.acquire_lease.execute(AcquireLeaseRequest(A, 'worker', 'e2e-holder', 5))
        time.sleep(8)
        lagging = health(grace=1)
        check('a worker lease that expired and was not taken over raises worker_lease_expired', ('worker_lease_expired', f'{A}/worker') in codes(lagging)
              and {t.tenant_id: t.max_lease_lag_seconds for t in lagging.tenants}[A] > 1)

        used = rows[B].settled_micro_usd + rows[B].held_micro_usd
        numbers['budget used by B (micro USD)'] = used
        check('the calls of B cost something, so a budget can be set at their cost', used > 0, used)
        plane.change_model_budget.execute(ChangeModelBudgetRequest(B, used + 1))
        check('a budget at 80 percent or more raises model_budget_near_limit', ('model_budget_near_limit', B) in codes(health()))
        plane.change_model_budget.execute(ChangeModelBudgetRequest(B, used))
        check('a budget that is used up raises model_budget_exhausted (critical)', ('model_budget_exhausted', B) in codes(health()))
        refused = call(B)
        check('the gateway refuses the next call of that tenant and the provider is not asked', refused.status_code >= 400 and len(upstream.requests) == sum(CALLS.values()), refused.status_code)
        check('the refusal is counted as a rejected call in the export', {r.tenant_id: r for r in plane.export_usage.execute(ExportUsageRequest(None)).rows}[B].rejected_calls == 1)
        plane.change_model_budget.execute(ChangeModelBudgetRequest(B, ControlPlaneSettings().model_budget_micro_usd))
        server.close()
        server = None

        # ---- upgrade: a rehearsal first, which changes nothing real
        stamp = {tenant: (facts(tenant), sql(DB[tenant], "SELECT latest_version FROM ir_module_module WHERE name = 'agentic_smb'")[0][0]) for tenant in TENANTS}
        templates = ('smb_os_tpl_starter', 'smb_os_tpl_growth', 'smb_os_tpl_full', settings.core_template)
        template_before = {name: databases.fingerprint(name) for name in templates}
        scratch_before = {name for name, in sql('postgres', "SELECT datname FROM pg_database WHERE datname LIKE 'smb\\_os\\_bk\\_tpl\\_%'")}
        rehearsal = timed('rehearsal of templates and tenants', plane.upgrade_cell.execute,
                          UpgradeCellRequest(modules=MODULES, rehearse=True, max_failures=3))
        numbers['rehearsal'] = {'templates': [(item.database, item.outcome) for item in rehearsal.templates], 'tenants': [(item.tenant_id, item.outcome, round(item.seconds, 1)) for item in rehearsal.tenants]}
        check('the rehearsal passed for every template copy and every tenant copy', rehearsal.rehearsal and [item.outcome for item in rehearsal.templates] == ['rehearsal_passed'] * len(templates)
              and [item.outcome for item in rehearsal.tenants] == ['rehearsal_passed'] * 3 and not rehearsal.stopped, numbers['rehearsal'])
        check('it changed no real tenant (data, tables, version, status)', all((facts(t), sql(DB[t], "SELECT latest_version FROM ir_module_module WHERE name = 'agentic_smb'")[0][0]) == stamp[t] for t in TENANTS)
              and {plane.registry.get(t).status.value for t in TENANTS} == {'active'})
        check('it changed no template', all(databases.fingerprint(name) == before for name, before in template_before.items()))
        scratch_after = {name for name, in sql('postgres', "SELECT datname FROM pg_database WHERE datname LIKE 'smb\\_os\\_bk\\_tpl\\_%'")}
        check('it left no scratch copy', ours() == sorted([*DB.values(), CONTROL, RUNTIME]) and scratch_before == scratch_after, ours())
        check('each rehearsal stored a readable before and after summary', all(
            [(row.event, row.error) for row in plane.registry.list_delivery_snapshots(t)[-2:]]
            == [('rehearsal_before', None), ('rehearsal_after', None)] for t in TENANTS))

        # ---- upgrade: a rollout in which the update of B loses rows
        faulty = ControlPlane(settings)
        faulty.__dict__['_runner'] = LosingRunner(faulty._runner, DB[B])
        rollout = timed('rollout of 3 tenants (B fails and is restored)', faulty.upgrade_cell.execute, UpgradeCellRequest(modules=MODULES, include_templates=False, max_failures=2))
        outcomes = {item.tenant_id: item for item in rollout.tenants}
        numbers['rollout'] = {t: (item.outcome, round(item.seconds, 1), item.differences) for t, item in outcomes.items()}
        check('A and C are upgraded, B is rolled back, and the rollout was not stopped', [outcomes[t].outcome for t in TENANTS] == ['upgraded', 'rolled_back', 'upgraded'] and not rollout.stopped, numbers['rollout'])
        check('the loss was found by name', any('res_partner' in difference for difference in outcomes[B].differences), outcomes[B].differences)
        failed_snapshot = plane.registry.latest_delivery_snapshot(B)
        check('the invalid role was recorded with the failed upgrade', 'config: role_assignment invalid 0 -> 1' in outcomes[B].differences
              and failed_snapshot.event == 'upgrade_after' and failed_snapshot.error == 'DataLost'
              and any(issue.code == 'role_source_missing' for issue in failed_snapshot.summary.invalid), outcomes[B].differences)
        after = {tenant: facts(tenant) for tenant in TENANTS}
        check('A and C now have the Phase 5 tables, their data is complete and they are in service again', all(after[t]['phase5_tables'] for t in (A, C))
              and all(after[t]['partners'] == base[t]['partners'] and after[t]['attachments'] == 1 and after[t]['files'] >= base[t]['files'] for t in (A, C))
              and plane.registry.get(A).status.value == plane.registry.get(C).status.value == 'active')
        check('A and C lost no row and no module', all(not loss_differences(before_fingerprint[t], databases.fingerprint(DB[t])) for t in (A, C)))
        record = next(item for item in plane.registry.list_backups(B) if item.location == outcomes[B].backup)
        check('B is exactly what its dump says and it stays suspended', not restore_differences(plane._dump_backup.expected_fingerprint(record), databases.fingerprint(DB[B]))
              and after[B]['phase5_tables'] == base[B]['phase5_tables']
              and after[B]['partners'] == base[B]['partners'] and plane.registry.get(B).status.value == 'suspended')
        read = shell(DB[B], 'shell_read.py', {'tag': B}, 'read-b-after-rollback')
        check('Odoo reads B after the rollback: all partners and the stored file', read['partners'] == base[B]['partners'] and read['sha256'] == seeded[B]['sha256'], read)
        code, out, _ = cli('upgrade-cell', '--tenants', B, '--no-templates')
        recovery = json.loads(out)
        check('the command line upgrades B once the fault is gone (exit 0, B stays suspended for the operator)', code == 0 and recovery['tenants'][0]['outcome'] == 'upgraded' and facts(B)['phase5_tables'], code)
        code, _, _ = cli('resume', '--tenant', B)
        check('the operator resumes B', code == 0 and plane.registry.get(B).status.value == 'active' and facts(B)['partners'] == base[B]['partners'])

        # ---- retention
        records = {tenant: plane.registry.list_backups(tenant) for tenant in TENANTS}
        expected_removed = sum(max(0, len(items) - 1) for items in records.values())
        numbers['dump records before the prune'] = {t: len(items) for t, items in records.items()}
        code, out, _ = cli('prune-backups', '--dry-run', '--keep-last', '1', '--keep-days', '0')
        dry = json.loads(out)
        check('the dry run lists what would go and removes nothing', code == 0 and len(dry) == expected_removed > 0 and not any(item['removed'] for item in dry)
              and all((BACKUPS / item['location']).is_dir() for item in dry))
        code, out, _ = cli('prune-backups', '--keep-last', '1', '--keep-days', '0')
        done = json.loads(out)
        check('the real run removes exactly those', code == 0 and [item['location'] for item in done] == [item['location'] for item in dry] and all(item['removed'] for item in done))
        on_disk = {f'{path.parent.name}/{path.name}' for path in BACKUPS.glob('*/*') if path.is_dir()}
        in_registry = {item.location for tenant in TENANTS for item in plane.registry.list_backups(tenant) if item.kind == PG_DUMP}
        check('the folders on disk and the records agree, and every tenant keeps its newest dump', on_disk == in_registry and all(len(plane.registry.list_backups(t)) == 1 for t in TENANTS), len(on_disk))

        # ---- recovery drill: the database of C is gone
        timed('fresh dump of C before the drill', plane.backup_dump.execute, TenantRequest(C))
        drill = time.monotonic()
        databases.drop(DB[C])
        missing = health(gateway_url)
        check('the monitor reports the missing database as critical', ('tenant_database_missing', C) in codes(missing))
        code, out, _ = cli('monitor')
        check('and the command line exits with 4', code == 4 and any(a['code'] == 'tenant_database_missing' for a in json.loads(out)['alerts']), code)
        code, out, err = cli('restore', '--tenant', C)
        restored = json.loads(out)
        timings['restore of C by the command line (process start included)'] = round(time.monotonic() - drill, 1)
        check('`restore` brings C back under its own name and the comparison with the dump passes', code == 0 and restored['database'] == DB[C] and restored['kept'], err or out)
        read = shell(DB[C], 'shell_read.py', {'tag': C}, 'read-c-after-drill')
        timings['recovery drill: from the alert to a tenant Odoo can read'] = round(time.monotonic() - drill, 1)
        check('Odoo reads C again: all partners and the stored file', read['partners'] == base[C]['partners'] and read['sha256'] == seeded[C]['sha256'] and read['modules'] == base[C]['modules'], read)
        check('the monitor no longer reports it', ('tenant_database_missing', C) not in codes(health(gateway_url)))

        # ---- no secret in anything the commands printed or wrote beside the data
        needles = {}
        for tenant in TENANTS:
            needles[f'gateway token {tenant}'] = tokens[tenant]
            needles[f'admin password {tenant}'] = plane.secrets.get(tenant, 'admin_password').reveal()
            needles[f'service key {tenant}'] = plane.secrets.get(tenant, 'service/control_worker').reveal()
        text = ''.join(captured) + ''.join(path.read_text(encoding='utf-8', errors='replace') for path in [*sorted(BACKUPS.glob('*/*/manifest.json')), *sorted(WORK.glob('shell-*.log'))])
        leaked = [name for name, secret in needles.items() if secret and secret in text]
        check('no token, password or key appears in command output, manifests or shell logs', not leaked, leaked)
        completed = True
    finally:
        if server is not None:
            quietly(server.close)
        upstream.__exit__()
        for tenant in TENANTS:
            quietly(plane.runtime_store.drop, tenant)
            quietly(databases.drop, DB[tenant])
            quietly(plane.secrets.delete_all, tenant)
        for name in ours():
            quietly(sql, 'postgres', f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            quietly(shutil.rmtree, FILESTORE / name, True)
        shutil.rmtree(WORK, ignore_errors=True)
        numbers['left after clean-up'] = ours()
        results['nothing of this run is left'] = numbers['left after clean-up'] == [] and not WORK.exists()
        OUT.write_text(json.dumps({'completed': completed, 'all_passed': completed and all(results.values()), 'results': results, 'timings': timings,
                                   'numbers': numbers}, indent=2, default=str), encoding='utf-8')
        print(('PASS ' if results['nothing of this run is left'] else 'FAIL ') + 'nothing of this run is left', flush=True)


def facts_of_database(database, tenant):
    """The facts of a copy, counted in PostgreSQL and in the file store like `facts` does for a tenant."""
    store = FILESTORE / database
    files = [path for path in store.rglob('*') if path.is_file()] if store.is_dir() else []
    return {'partners': sql(database, 'SELECT count(*) FROM res_partner WHERE name LIKE %s', f'p6 {tenant} %')[0][0],
            'attachments': sql(database, 'SELECT count(*) FROM ir_attachment WHERE name = %s', f'p6 file {tenant}')[0][0],
            'users': sql(database, 'SELECT count(*) FROM res_users')[0][0], 'files': len(files), 'file_bytes': sum(path.stat().st_size for path in files),
            'modules': sql(database, "SELECT count(*) FROM ir_module_module WHERE state = 'installed'")[0][0]}


if __name__ == '__main__':
    main()
