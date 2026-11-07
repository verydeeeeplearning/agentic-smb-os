"""Read-only comparison of the bounded I6 release ledger, target and actual run proofs."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3

import psycopg
from psycopg.rows import dict_row

from i3_worker import load_model_key
from release_control import digest, reference

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / '.local/smb-os/i6'


def verify(release_ref):
    reference(release_ref)
    fixture = json.loads((DIRECTORY / 'fixture.json').read_text(encoding='utf-8'))
    with closing(sqlite3.connect((DIRECTORY / 'release-control.sqlite').as_uri() + '?mode=ro', uri=True)) as ledger:
        ledger.row_factory = sqlite3.Row
        record = dict(ledger.execute('SELECT * FROM releases WHERE release_ref=?', [release_ref]).fetchone())
        manifest = json.loads(record['manifest'])
        assert digest(manifest) == record['manifest_hash'] and record['state'] == 'rolled_back'
        operations = [dict(r) for r in ledger.execute('SELECT * FROM operations WHERE release_ref=? ORDER BY rowid', [release_ref])]
        events = [dict(r) for r in ledger.execute('SELECT * FROM events WHERE release_ref=? ORDER BY ordinal', [release_ref])]
    assert [op['action'] for op in operations] == ['apply', 'rollback']
    assert [op['lease_epoch'] for op in operations] == [1, 2]
    assert all(op['status'] == 'confirmed' for op in operations)
    assert 'accepted' in [event['event'] for event in events]
    assert events[-1]['event'] == 'rolled_back'
    runtime = []
    with psycopg.connect('postgresql://smb_os@127.0.0.1:54329/smb_os_dev', row_factory=dict_row) as db:
        assert Path(db.execute('SHOW data_directory').fetchone()['data_directory']).resolve() == (ROOT / '.local/smb-os/pgdata').resolve()
        request = db.execute('SELECT * FROM smb_release_target_request WHERE public_id=%s', [record['request_ref']]).fetchone()
        target = db.execute('SELECT * FROM smb_agent_deployment WHERE id=%s', [request['deployment_id']]).fetchone()
        snapshots = db.execute('SELECT * FROM smb_agent_deployment_snapshot WHERE deployment_id=%s ORDER BY activation_revision', [target['id']]).fetchall()
        assert target['public_id'] == fixture['target_ref'] == manifest['deployment_ref']
        assert len(snapshots) == 3 and target['status'] == 'active' and target['revision'] == 4
        assert request['manifest'] == manifest['manifest'] and request['candidate_bundle_hash'] == manifest['candidate_bundle_hash']
        assert snapshots[0]['public_id'] == fixture['initial_snapshot_ref'] == manifest['previous_snapshot_ref']
        assert target['active_snapshot_id'] == snapshots[-1]['id']
        assert snapshots[0]['agent_version_id'] == snapshots[-1]['agent_version_id'] != snapshots[1]['agent_version_id']
        assert snapshots[0]['normalized_settings'] == request['manifest']['previous']['settings']
        draft = db.execute('SELECT * FROM smb_agent_definition WHERE public_id=%s', [fixture['draft_ref']]).fetchone()
        head = db.execute('SELECT * FROM smb_agent_draft_revision WHERE id=%s', [draft['current_revision_id']]).fetchone()
        assert head['public_id'] == fixture['draft_revision_ref'] and draft['revision'] == 1
        goal_refs = [fixture['evaluation_goal_ref'], fixture['pinned_goal_ref']]
        for op, snapshot in zip(operations, snapshots[1:]):
            payload, receipt, evidence = (json.loads(op[key]) for key in ('payload', 'receipt', 'verification'))
            assert digest(payload) == op['payload_hash']
            assert receipt['request_hash'] == digest(dict(payload, action=op['action'], request_ref=record['request_ref']))
            assert receipt['snapshot_ref'] == snapshot['public_id'] and receipt['snapshot_hash'] == snapshot['snapshot_hash']
            assert digest(snapshot['normalized_settings']) == snapshot['snapshot_hash']
            assert receipt['target_bundle_hash'] == snapshot['candidate_bundle_hash'] == snapshot['release_bundle_hash']
            assert snapshot['release_ref'] == release_ref and snapshot['release_operation_ref'] == op['operation_ref']
            assert snapshot['release_request_id'] == request['id']
            projection = db.execute('SELECT * FROM smb_release_target_receipt WHERE operation_ref=%s', [op['operation_ref']]).fetchone()
            assert projection['request_id'] == request['id'] and projection['snapshot_id'] == snapshot['id']
            assert projection['request_hash'] == receipt['request_hash']
            assert evidence == request[op['action'] + '_evidence'] and evidence['verified'] and evidence['execution_kind'] == 'real'
            assert evidence['snapshot_ref'] == snapshot['public_id'] and evidence['operation_ref'] == op['operation_ref']
            assert db.execute('SELECT count(*) AS n FROM smb_operation WHERE public_id=%s', [op['operation_ref']]).fetchone()['n'] == 0
            goal_refs.append(evidence['goal_ref'])
            op.update(payload=payload, receipt=receipt, verification=evidence)
        assert len(set(goal_refs)) == 4
        for goal_ref in goal_refs:
            goal = db.execute('SELECT * FROM smb_goal WHERE public_id=%s', [goal_ref]).fetchone()
            run = db.execute('SELECT * FROM smb_agent_run WHERE goal_id=%s ORDER BY id DESC LIMIT 1', [goal['id']]).fetchone()
            assert goal['status'] == 'succeeded' and run['status'] == 'verified' and run['execution_kind'] == 'real'
            if goal_ref == fixture['pinned_goal_ref']:
                assert goal['deployment_snapshot_id'] == snapshots[0]['id'] and goal['runtime_thread_id'] == fixture['pinned_thread_ref']
            path = ROOT / '.local/smb-os/i4' / ('verified-' + run['public_id'] + '.json')
            proof = json.loads(path.read_text(encoding='utf-8'))
            assert proof['passed'] and proof['i4_passed'] and proof['goal_ref'] == goal_ref
            assert proof['result'] == run['result'] and proof['sdk_versions'] == run['sdk_versions']
            assert proof['trace_sha256'] == hashlib.sha256((ROOT / proof['trace_path']).read_bytes()).hexdigest()
            assert proof['received_events'] == len(proof['trace']) and proof['received_events'] > 0
            assert len(proof['result']['operation_refs']) == 1 and proof['provider_receipt']['actual_amount_minor'] == '10000'
            assert proof['result']['business_budget']['committed_minor'] == '10000' and proof['result']['business_budget']['reserved_minor'] == '0'
            assert any('10,000' in citation['quote'] for citation in proof['result']['citations'])
            inputs = [e['payload'] for e in proof['trace'] if e['kind'] == 'model.input']
            instruction = proof['asset']['manifest']['definition']['nodes'][2]['config']['instruction']
            assert all(any(m['role'] == 'system' and instruction in m['content'] for b in item['messages'] for m in b) for item in inputs)
            runtime.append({'goal_ref': goal_ref, 'run_ref': run['public_id'], 'version_ref': proof['asset']['version_ref'],
                'snapshot_ref': proof['result']['snapshot_ref'], 'artifact_hash': proof['asset']['artifact_hash'],
                'thread_ref': goal['runtime_thread_id'], 'code_sha256': run['sdk_versions']['code_sha256'],
                'model_calls': len(proof['calls']), 'micro_usd': proof['total_micro_usd'], 'trace_events': proof['received_events'],
                'evidence': path.relative_to(ROOT).as_posix(), 'evidence_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                'trace_path': proof['trace_path'], 'trace_sha256': proof['trace_sha256'], 'business_operation_ref': proof['result']['operation_refs'][0]})
        sources = [ROOT / 'dev/smb_os' / name for name in ('i3_worker.py', 'agent_trace.py', 'i2_worker.py')]
        sources += sorted((ROOT / 'custom_addons/agentic_smb/models').glob('*.py'))
        sources += sorted((ROOT / 'custom_addons/agentic_smb/controllers').glob('*.py'))
        current_code = hashlib.sha256(b''.join(path.read_bytes() for path in sources)).hexdigest()
        assert {row['code_sha256'] for row in runtime[1:]} == {current_code}
        assert runtime[0]['artifact_hash'] == runtime[2]['artifact_hash'] == fixture['candidate_asset_hash']
        assert runtime[1]['artifact_hash'] == runtime[3]['artifact_hash'] == fixture['old_asset_hash']
    crashed = json.loads((DIRECTORY / 'after-crash.json').read_text(encoding='utf-8'))
    before_rollback = json.loads((DIRECTORY / 'before-rollback.json').read_text(encoding='utf-8'))
    replay = json.loads((DIRECTORY / 'apply-replay.json').read_text(encoding='utf-8'))
    assert crashed['operations'][0]['status'] == 'dispatched' and crashed['operations'][0]['receipt'] is None
    assert crashed['target_request']['apply_receipt_id'] and crashed['snapshots'] == before_rollback['snapshots'] == 2
    assert crashed['operations'][0]['operation_ref'] == operations[0]['operation_ref']
    assert replay['same_receipt'] and replay['receipt'] == operations[0]['receipt']
    pinned_before = next(g for g in before_rollback['goals'] if g['public_id'] == fixture['pinned_goal_ref'])
    assert before_rollback['deployment']['agent_version_id'] != pinned_before['agent_version_id']
    report = {'passed': True, 'verified_at': datetime.now(timezone.utc).isoformat(), 'release_ref': release_ref,
        'request_ref': record['request_ref'], 'release_state': record['state'], 'release_revision': record['revision'],
        'manifest': manifest, 'operations': operations, 'release_events': events, 'runtime': runtime,
        'snapshot_refs': [s['public_id'] for s in snapshots], 'snapshot_hashes': [s['snapshot_hash'] for s in snapshots],
        'model_calls': sum(r['model_calls'] for r in runtime), 'received_events': sum(r['trace_events'] for r in runtime),
        'calculated_micro_usd': sum(r['micro_usd'] for r in runtime), 'dev_revision_preserved': head['public_id'],
        'current_execution_code_sha256': current_code, 'prepublication_execution_code_sha256': runtime[0]['code_sha256'],
        'crash_recovery_same_operation': True, 'duplicate_activation_prevented': True, 'business_effects_preserved': True,
        'boundary': {'release_ledger': 'separate local SQLite file/process', 'target': 'local-synthetic Odoo on Windows',
            'model': 'real gpt-6-luna', 'business_effect': 'synthetic SQLite', 'production_deployed': False, 'i7_accepted': False}}
    encoded = json.dumps(report, ensure_ascii=False, indent=2)
    secrets = [load_model_key()]
    worker = json.loads((ROOT / '.local/smb-os/i2/worker-config.json').read_text(encoding='utf-8'))
    secrets.extend(worker[k] for k in ('worker_key', 'executor_key', 'provider_secret'))
    secrets.append(json.loads((DIRECTORY / 'release-config.json').read_text(encoding='utf-8'))['release_executor_key'])
    assert not any(secret in encoded for secret in secrets)
    path = DIRECTORY / ('verified-' + release_ref + '.json')
    path.write_text(encoded + '\n', encoding='utf-8')
    print(json.dumps({'passed': True, 'file': path.relative_to(ROOT).as_posix(), 'state': record['state'],
        'model_calls': report['model_calls'], 'received_events': report['received_events'], 'micro_usd': report['calculated_micro_usd']}))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--release', required=True)
    verify(parser.parse_args().release)
