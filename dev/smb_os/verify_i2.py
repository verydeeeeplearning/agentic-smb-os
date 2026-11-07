"""Exercise real local worker crashes against committed Odoo and provider state."""

from datetime import datetime, timezone
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from uuid import uuid4

import psycopg2
from psycopg2.extras import RealDictCursor

from synthetic_provider import SyntheticProvider

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / '.local/smb-os/i2'


def state_of(connection, goal_ref, provider_db):
    with connection.cursor(cursor_factory=RealDictCursor) as cr:
        cr.execute('''SELECT g.public_id AS goal_ref,g.status,g.revision,g.runtime_thread_id,
            g.lease_epoch,g.waiting_reason,s.public_id AS snapshot_ref,s.snapshot_hash,
            b.reserved_minor,b.committed_minor,o.public_id AS operation_ref,o.status AS operation_status,
            o.dispatch_ref,o.payload_hash,r.state AS reservation_state,r.settled_minor,
            (SELECT count(*) FROM smb_operation_evidence e WHERE e.operation_id=o.id) AS evidence_count
            FROM smb_goal g JOIN smb_agent_deployment_snapshot s ON s.id=g.deployment_snapshot_id
            JOIN smb_budget_account b ON b.id=g.budget_id
            LEFT JOIN smb_operation o ON o.goal_id=g.id
            LEFT JOIN smb_operation_reservation r ON r.operation_id=o.id WHERE g.public_id=%s''', [goal_ref])
        rows = cr.fetchall()
        assert len(rows) == 1, 'Expected exactly one Goal/Operation/reservation chain'
        result = dict(rows[0])
        cr.execute('''SELECT e.kind,e.request_id,e.payload,e.module_version
            FROM smb_control_event e JOIN smb_goal g ON g.id=e.goal_id
            WHERE g.public_id=%s ORDER BY e.id''', [goal_ref])
        result['events'] = [dict(row) for row in cr.fetchall()]
    with closing(sqlite3.connect(provider_db)) as db:
        effects = db.execute('SELECT receipt,attempts FROM effects WHERE operation_ref=?', (result['operation_ref'],)).fetchall()
    result['provider_effects'] = len(effects)
    result['provider_attempts'] = effects[0][1] if effects else 0
    result['provider_receipt'] = json.loads(effects[0][0]) if effects else None
    return result


def run_worker(settings, fixture, name, crash=None):
    path = STATE / (name + '-' + uuid4().hex[:12] + '.jsonl')
    args = [sys.executable, '-X', 'utf8', str(ROOT / 'dev/smb_os/i2_worker.py'),
            '--config', str(STATE / 'worker-config.json'), '--goal', fixture['goal_ref'], '--ttl', '3']
    if crash:
        args += ['--crash-at', crash]
    with path.open('w', encoding='utf-8') as log:
        process = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, cwd=ROOT)
        try:
            code = process.wait(timeout=45)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise AssertionError('Bounded local worker timed out') from None
    lines = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
    assert lines and all('run_ref' in line for line in lines)
    assert not any(value in path.read_text(encoding='utf-8') for value in (
        settings['worker_key'], settings['executor_key'], settings['provider_secret']))
    return {'pid': process.pid, 'exit_code': code, 'log': str(path.relative_to(ROOT)),
            'log_sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'events': lines}


def main():
    report = {'started_at': datetime.now(timezone.utc).isoformat(), 'cases': [],
              'boundary': {'model': 'not_run', 'provider': 'local SQLite synthetic fixture',
                           'real_provider_called': False, 'accounting_posted': False, 'stock_moved': False}}
    with psycopg2.connect(host='127.0.0.1', port=54329, user='smb_os', dbname='smb_os_dev') as connection:
        connection.autocommit = True
        with connection.cursor() as cr:
            cr.execute('SHOW data_directory')
            assert Path(cr.fetchone()[0]).resolve() == (ROOT / '.local/smb-os/pgdata').resolve()
        for stage in (None, 'after-prepare', 'after-authorize', 'after-provider'):
            case = stage or 'normal'
            prepared = subprocess.run([sys.executable, '-X', 'utf8', str(ROOT / 'dev/smb_os/prepare_i2.py'),
                                       '--case', case], cwd=ROOT, capture_output=True, text=True, encoding='utf-8', timeout=30)
            assert prepared.returncode == 0, 'Local fixture provisioning failed'
            fixture = json.loads((STATE / ('fixture-' + case + '.json')).read_text(encoding='utf-8'))
            settings = json.loads((STATE / 'worker-config.json').read_text(encoding='utf-8'))
            provider = SyntheticProvider(settings['provider_db'], settings['provider_secret'])
            first = run_worker(settings, fixture, case + '-first', stage)
            assert first['exit_code'] == (86 if stage else 0), (case, first)
            middle = state_of(connection, fixture['goal_ref'], settings['provider_db'])
            if stage:
                assert middle['status'] == 'active' and middle['reserved_minor'] == '10000'
                assert middle['committed_minor'] == '0' and middle['evidence_count'] == 0
                assert middle['reservation_state'] == 'held'
                assert middle['operation_status'] == ('prepared' if stage == 'after-prepare' else 'dispatched')
                assert middle['provider_effects'] == int(stage == 'after-provider')
                if stage == 'after-prepare':
                    time.sleep(3.2)
                recovered = run_worker(settings, fixture, case + '-restarted')
                assert recovered['exit_code'] == 0, recovered
                assert recovered['pid'] != first['pid']
            else:
                recovered = None
            final = state_of(connection, fixture['goal_ref'], settings['provider_db'])
            replay = run_worker(settings, fixture, case + '-replayed')
            assert replay['exit_code'] == 0
            assert final == state_of(connection, fixture['goal_ref'], settings['provider_db']), 'Terminal replay changed durable state'
            assert final['status'] == 'succeeded' and final['operation_status'] == 'confirmed'
            assert (final['reserved_minor'], final['committed_minor'], final['settled_minor']) == ('0', '10000', '10000')
            assert final['reservation_state'] == 'committed' and final['evidence_count'] == 1
            assert final['provider_effects'] == final['provider_attempts'] == 1
            for field in ('operation_ref', 'snapshot_ref', 'runtime_thread_id'):
                assert final[field] == middle[field]
            assert final['snapshot_ref'] == fixture['snapshot_ref'] and final['runtime_thread_id'] == fixture['runtime_thread_id']
            assert final['lease_epoch'] == (2 if stage == 'after-prepare' else 1)
            assert final['provider_receipt']['dispatch_ref'] == final['dispatch_ref']
            assert final['provider_receipt']['payload_hash'] == final['payload_hash']
            assert final['provider_receipt']['actual_amount_minor'] == final['committed_minor']
            assert final['events'][0]['kind'] == 'goal.created' and final['events'][-1]['kind'] == 'operation.confirmed'
            for event in final['events']:
                assert event['request_id'] and event['module_version'] == '20.0.10.0.0'
                assert event['payload']['thread_ref'] == fixture['runtime_thread_id']
                assert event['payload']['snapshot_ref'] == fixture['snapshot_ref']
            api_ids = {event['request_id'] for run in (first, recovered, replay) if run
                       for event in run['events'] if event['event'].startswith('api.')}
            assert all(event['request_id'] in api_ids for event in final['events'][1:])
            report['cases'].append({'case': case, 'fixture': fixture, 'first': first, 'restarted': recovered,
                                    'replayed': replay, 'after_first_process': middle, 'final': final})
            assert provider.lookup(final['operation_ref'])['payload'] == final['provider_receipt']
            print(json.dumps({'case': case, 'passed': True, 'operation_ref': final['operation_ref'],
                              'provider_effects': final['provider_effects'], 'committed_minor': final['committed_minor']}), flush=True)
    report['passed'] = True
    report['finished_at'] = datetime.now(timezone.utc).isoformat()
    serialized = json.dumps(report, ensure_ascii=False, indent=2)
    archive = STATE / ('process-verification-' + uuid4().hex + '.json')
    archive.write_text(serialized, encoding='utf-8')
    (STATE / 'process-verification.json').write_text(serialized, encoding='utf-8')


if __name__ == '__main__':
    main()
