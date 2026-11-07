"""Restore the isolated synthetic cohort into new internal Docker databases, without starting workers."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import time
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[2]


def run(arguments):
    result = subprocess.run([str(a) for a in arguments], capture_output=True, check=False)
    if result.returncode:
        (ROOT / '.local/smb-os/i7/restore-command-error.log').write_bytes(result.stderr)
        raise RuntimeError('restore_command_failed:' + Path(str(arguments[0])).name)
    return result.stdout.decode('utf-8').strip()


def identifier(name):
    return '"' + name.replace('"', '""') + '"'


def table_check_query(table):
    return ("SELECT json_build_object('rows',count(*),'content_checksum',"
            "md5(COALESCE(string_agg(md5(row_to_json(t)::text),'' ORDER BY md5(row_to_json(t)::text)),'')))::text "
            'FROM public.' + identifier(table) + ' t')


def file_manifest(source):
    records = []
    if not source.exists():
        raise RuntimeError('restore_source_files_missing')
    for path in sorted(p for p in source.rglob('*') if p.is_file()):
        if not path.resolve().is_relative_to(ROOT):
            raise RuntimeError('restore_source_path_outside_workspace')
        content_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        records.append([path.relative_to(source).as_posix(), content_hash])
    if not records:
        raise RuntimeError('restore_source_files_empty')
    return {'files': len(records), 'manifest_sha256': hashlib.sha256(json.dumps(records, separators=(',', ':')).encode()).hexdigest()}


def archive_files(source, target):
    expected = file_manifest(source)
    for path in sorted(p for p in source.rglob('*') if p.is_file()):
        destination = target / path.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
    if file_manifest(target) != expected or file_manifest(source) != expected:
        raise RuntimeError('restore_file_content_mismatch')
    return expected


def sqlite_contents(db):
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {name: hashlib.sha256(json.dumps(db.execute('SELECT * FROM ' + identifier(name) + ' ORDER BY rowid').fetchall(),
                separators=(',', ':'), default=str).encode()).hexdigest() for name in tables}


def sqlite_snapshot(source, destination):
    with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as original, closing(sqlite3.connect(destination)) as backup:
        original.backup(backup)
        if backup.execute('PRAGMA integrity_check').fetchone()[0] != 'ok' or sqlite_contents(original) != sqlite_contents(backup):
            raise RuntimeError('restore_sqlite_mismatch')
        logical = sqlite_contents(backup)
        return {'tables': len(logical), 'logical_sha256': hashlib.sha256(json.dumps(logical, sort_keys=True).encode()).hexdigest(),
                'file_sha256': hashlib.sha256(destination.read_bytes()).hexdigest()}


def verify(pg_dump=None):
    settings = json.loads((ROOT / '.local/smb-os/settings.json').read_text(encoding='utf-8-sig'))
    pg_bin = Path(settings['pg_bin'])
    pg_dump = pg_dump or pg_bin / 'pg_dump.exe'
    if not pg_dump.is_file():
        raise SystemExit('Pass --pg-dump with an existing PostgreSQL 18 client binary')
    dump_version = run([pg_dump, '--version'])
    if not re.search(r'\(PostgreSQL\) 18\.', dump_version):
        raise RuntimeError('restore_dump_client_major_version_mismatch')
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid4().hex[:8]
    directory = ROOT / '.local/smb-os/i7/restore' / stamp
    if not directory.resolve().is_relative_to(ROOT / '.local/smb-os/i7/restore'):
        raise RuntimeError('restore_target_path_invalid')
    directory.mkdir(parents=True)
    compose = ['docker', 'compose', '-f', str(ROOT / 'dev/smb_os/docker/compose.yaml')]
    container = run(compose + ['ps', '-q', 'db'])
    details = json.loads(run(['docker', 'inspect', container]))[0]
    if details['Config']['Labels'].get('com.docker.compose.project') != 'agentic-smb-i5' or details['HostConfig']['PortBindings']:
        raise RuntimeError('restore_database_isolation_invalid')
    networks = list(details['NetworkSettings']['Networks'])
    if not networks or not all(json.loads(run(['docker', 'network', 'inspect', network]))[0]['Internal'] for network in networks):
        raise RuntimeError('restore_network_is_not_internal')
    started = time.monotonic()
    report = {'passed': False, 'started_at': datetime.now(timezone.utc).isoformat(),
        'scope': 'Isolated synthetic cohort only; no production RPO/RTO or restored application acceptance',
        'target_container': details['Name'].lstrip('/'), 'network_internal': True,
        'pg_dump_version': dump_version,
        'host_database_ports_published': False, 'application_or_workers_started_on_restored_databases': False,
        'outbound_provider_writes_executed': False, 'databases': [], 'files': {}, 'sqlite': {}}
    for source_database, label in [('smb_os_dev', 'dev'), ('smb_os_runtime_dev', 'runtime')]:
        target_database = 'smb_os_i7_restore_' + label + '_' + uuid4().hex[:12]
        if not re.fullmatch(r'smb_os_i7_restore_(dev|runtime)_[0-9a-f]{12}', target_database):
            raise RuntimeError('restore_database_name_invalid')
        dump = directory / (label + '.dump')
        with psycopg.connect(host='127.0.0.1', port=settings['pg_port'], user='smb_os', dbname=source_database, row_factory=dict_row) as db:
            if Path(db.execute('SHOW data_directory').fetchone()['data_directory']).resolve() != (ROOT / '.local/smb-os/pgdata').resolve():
                raise RuntimeError('restore_source_cluster_invalid')
            names = [r['tablename'] for r in db.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")
                     if label == 'runtime' or r['tablename'].startswith('smb_') or r['tablename'] in ['ir_attachment', 'ir_module_module']]
            expected = {name: json.loads(db.execute(table_check_query(name)).fetchone()['json_build_object']) for name in names}
        run([pg_dump, '-h', '127.0.0.1', '-p', settings['pg_port'], '-U', 'smb_os', '-Fc', '-f', dump, source_database])
        run(['docker', 'exec', container, 'psql', '-U', 'smb_os', '-d', 'postgres', '-v', 'ON_ERROR_STOP=1', '-c', 'CREATE DATABASE ' + identifier(target_database)])
        remote = '/tmp/i7-' + uuid4().hex + '.dump'
        run(['docker', 'cp', dump, container + ':' + remote])
        restore_started = time.monotonic()
        run(['docker', 'exec', container, 'pg_restore', '-U', 'smb_os', '-d', target_database, '--no-owner', '--no-privileges', remote])
        actual = {name: json.loads(run(['docker', 'exec', container, 'psql', '-U', 'smb_os', '-d', target_database,
                                      '-A', '-t', '-v', 'ON_ERROR_STOP=1', '-c', table_check_query(name)])) for name in names}
        if actual != expected:
            raise RuntimeError('restore_database_content_mismatch')
        report['databases'].append({'source': source_database, 'target': target_database, 'tables_compared': len(names),
            'rows_compared': sum(v['rows'] for v in actual.values()), 'table_checksums': actual,
            'dump_sha256': hashlib.sha256(dump.read_bytes()).hexdigest(), 'restore_seconds': round(time.monotonic() - restore_started, 3)})
    report['files']['filestore'] = archive_files(ROOT / '.local/smb-os/odoo-data/filestore/smb_os_dev', directory / 'filestore')
    report['files']['provider_raw'] = archive_files(ROOT / '.local/smb-os/i7/raw', directory / 'provider_raw')
    sqlite_sources = [('release_control', ROOT / '.local/smb-os/i6/release-control.sqlite'), ('synthetic_effects', ROOT / '.local/smb-os/i2/provider.sqlite')]
    for name, source in sqlite_sources:
        report['sqlite'][name] = sqlite_snapshot(source, directory / (name + '.sqlite'))
    for database in report['databases']:
        with psycopg.connect(host='127.0.0.1', port=settings['pg_port'], user='smb_os', dbname=database['source'], row_factory=dict_row) as db:
            current = {name: json.loads(db.execute(table_check_query(name)).fetchone()['json_build_object']) for name in database['table_checksums']}
        if current != database['table_checksums']:
            raise RuntimeError('restore_source_changed_during_copy')
    if (file_manifest(ROOT / '.local/smb-os/odoo-data/filestore/smb_os_dev') != report['files']['filestore']
            or file_manifest(ROOT / '.local/smb-os/i7/raw') != report['files']['provider_raw']):
        raise RuntimeError('restore_source_files_changed_during_copy')
    for name, source in sqlite_sources:
        with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as db:
            logical_hash = hashlib.sha256(json.dumps(sqlite_contents(db), sort_keys=True).encode()).hexdigest()
        if logical_hash != report['sqlite'][name]['logical_sha256']:
            raise RuntimeError('restore_source_sqlite_changed_during_copy')
    report.update(passed=True, completed_at=datetime.now(timezone.utc).isoformat(), elapsed_seconds=round(time.monotonic() - started, 3),
        tested_cohort_content_difference=0, external_transactions_after_backup_reconciled=False,
        source_cohort_unchanged_at_before_after_checks=True, cross_database_atomic_backup_claimed=False,
        latest_acl_and_credentials_restored_for_service_use=False)
    output = directory / 'verification.json'
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'passed': True, 'file': output.relative_to(ROOT).as_posix(), 'databases': len(report['databases']),
        'tables': sum(d['tables_compared'] for d in report['databases']), 'seconds': report['elapsed_seconds']}))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pg-dump', type=Path)
    verify(parser.parse_args().pg_dump)
