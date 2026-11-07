"""Read and compare a fixed I5 matrix, actual traces, Linux receipt and published asset."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

import jsonpatch
import psycopg
from psycopg.rows import dict_row

from i3_worker import load_model_key

ROOT = Path(__file__).resolve().parents[2]


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def verify(reference):
    with psycopg.connect('postgresql://smb_os@127.0.0.1:54329/smb_os_dev', row_factory=dict_row) as db:
        assert Path(db.execute('SHOW data_directory').fetchone()['data_directory']).resolve() == (ROOT / '.local/smb-os/pgdata').resolve()
        case = db.execute('SELECT * FROM smb_improvement_case WHERE public_id=%s', [reference]).fetchone()
        assert case and case['published_version_id']
        evaluations = db.execute('SELECT * FROM smb_improvement_evaluation WHERE case_id=%s ORDER BY id', [case['id']]).fetchall()
        version = db.execute('SELECT * FROM smb_agent_version WHERE id=%s', [case['published_version_id']]).fetchone()
        compilation = db.execute('SELECT * FROM smb_agent_compilation WHERE id=%s', [version['compilation_id']]).fetchone()
        baseline = db.execute('SELECT * FROM smb_agent_compilation WHERE id=%s', [case['baseline_compilation_id']]).fetchone()
        request = db.execute('SELECT * FROM smb_authoring_request WHERE id=%s', [case['authoring_request_id']]).fetchone()
        patch = db.execute('SELECT * FROM smb_workflow_patch WHERE request_id=%s', [request['id']]).fetchone()
        matrix = []
        for evaluation in evaluations:
            goal = db.execute('SELECT * FROM smb_goal WHERE id=%s', [evaluation['goal_id']]).fetchone()
            run = db.execute('SELECT * FROM smb_agent_run WHERE goal_id=%s ORDER BY id DESC LIMIT 1', [goal['id']]).fetchone()
            folder = 'i4' if evaluation['case_key'] == 'business' else 'i3'
            path = ROOT / '.local/smb-os' / folder / ('verified-' + run['public_id'] + '.json')
            evidence = json.loads(path.read_text(encoding='utf-8'))
            assert evidence['passed'] and evidence['run_ref'] == evaluation['receipt']['run_ref'] == run['public_id']
            assert evidence['result'] == evaluation['receipt']['result'] == run['result']
            trace = ROOT / evidence['trace_path']
            assert hashlib.sha256(trace.read_bytes()).hexdigest() == evidence['trace_sha256']
            assert evaluation['suite_hash'] == case['suite_hash'] and run['execution_kind'] == 'real'
            assert goal['agent_instruction'] == case['frozen_suite']['cases'][0]['instruction']
            receipt = evaluation['receipt']
            assert receipt['code_sha256'] == run['sdk_versions']['code_sha256']
            if evaluation['case_key'] == 'budget_guard':
                assert evaluation['status'] == 'passed' and not evidence['calls'] and evidence['provider_receipt'] is None
                assert goal['agent_cost_limit_micro'] == 0 and goal['waiting_reason'] == 'budget_exhausted'
            elif evaluation['side'] == 'baseline':
                assert evaluation['status'] == 'failed' and goal['waiting_reason'] == 'data_pending'
                assert run['result']['decision']['action'] == 'wait' and not run['result']['operation_refs']
                assert all(not r['hits'] for r in evidence['retrievals'])
            else:
                assert evaluation['status'] == 'passed' and run['status'] == 'verified'
                assert len(run['result']['operation_refs']) == 1 and run['result']['business_budget']['committed_minor'] == '10000'
                assert any('10,000' in c['quote'] for c in run['result']['citations'])
                assert evidence['provider_receipt']['actual_amount_minor'] == '10000'
            matrix.append({'side': evaluation['side'], 'case_key': evaluation['case_key'], 'status': evaluation['status'],
                'goal_ref': goal['public_id'], 'run_ref': run['public_id'], 'artifact_hash': receipt['artifact_hash'],
                'runtime_code_sha256': receipt['code_sha256'], 'model_calls': len(evidence['calls']),
                'calculated_micro_usd': evidence['total_micro_usd'], 'received_events': evidence['received_events'],
                'trace_path': evidence['trace_path'], 'trace_sha256': evidence['trace_sha256'],
                'evidence': path.relative_to(ROOT).as_posix(), 'evidence_sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
    assert digest(case['frozen_suite']) == case['suite_hash']
    assert {(m['side'], m['case_key']) for m in matrix} == {(s, k) for s in ('baseline', 'candidate') for k in ('business', 'budget_guard')}
    assert len({m['runtime_code_sha256'] for m in matrix}) == 1
    changes = jsonpatch.make_patch(baseline['manifest']['definition'], compilation['manifest']['definition']).patch
    assert changes == [{'op': 'replace', 'path': '/nodes/1/config/query', 'value': '합성 요청 기준'}]
    assert compilation['manifest']['knowledge_fingerprint'] == baseline['manifest']['knowledge_fingerprint']
    assert compilation['manifest']['model_profile'] == baseline['manifest']['model_profile']
    assert patch['status'] == 'applied' and request['status'] == 'succeeded'
    assert compilation['revision_id'] == patch['applied_revision_id'] and version['artifact_hash'] == compilation['artifact_hash']
    assert version['definition'] == compilation['manifest'] and version['publication_kind'] == 'published_asset'
    receipt = case['checks_receipt']
    assert digest(receipt) == case['checks_hash'] and receipt['passed'] and receipt['platform'] == 'Linux Docker'
    assert receipt['source_fingerprint'] == case['source_fingerprint']
    assert re.fullmatch(r'[A-Za-z0-9T_.-]{1,80}', receipt['log'])
    log = ROOT / '.local/smb-os/i5/docker-output' / receipt['log']
    assert hashlib.sha256(log.read_bytes()).hexdigest() == receipt['log_sha256']
    authoring_path = ROOT / '.local/smb-os/i4a' / ('verified-i5-improvement-' + request['public_id'] + '.json')
    authoring = json.loads(authoring_path.read_text(encoding='utf-8'))
    assert authoring['passed'] and authoring['patches'][0]['public_id'] == patch['public_id']
    report = {'passed': True, 'verified_at': datetime.now(timezone.utc).isoformat(), 'case_ref': reference,
        'feedback': case['feedback'], 'classification': case['classification'], 'frozen_suite': case['frozen_suite'],
        'suite_hash': case['suite_hash'], 'source_fingerprint': case['source_fingerprint'], 'checks_receipt': receipt,
        'matrix': matrix, 'exact_definition_changes': changes, 'authoring_request_ref': request['public_id'],
        'authoring_evidence': authoring_path.relative_to(ROOT).as_posix(),
        'authoring_evidence_sha256': hashlib.sha256(authoring_path.read_bytes()).hexdigest(),
        'published_version_ref': version['public_id'], 'published_artifact_hash': version['artifact_hash'],
        'published_evaluation_run_id': version['evaluation_run_id'],
        'model_calls': sum(m['model_calls'] for m in matrix) + len(authoring['calls']),
        'calculated_micro_usd': sum(m['calculated_micro_usd'] for m in matrix) + authoring['calculated_micro_usd'],
        'received_events': sum(m['received_events'] for m in matrix) + authoring['trace_events_received_and_compared'],
        'boundary': {'business_effect': 'synthetic SQLite', 'actual_llm_host': 'Windows native SDK / Odoo',
                     'regression_host': 'Linux Docker', 'factory_daemon_started': False, 'production_applied': False}}
    encoded = json.dumps(report, ensure_ascii=False, indent=2)
    settings = json.loads((ROOT / '.local/smb-os/i2/worker-config.json').read_text(encoding='utf-8'))
    assert not any(s in encoded for s in (load_model_key(), settings['worker_key'], settings['executor_key'], settings['provider_secret']))
    path = ROOT / '.local/smb-os/i5' / ('verified-' + reference + '.json')
    path.write_text(encoded + '\n', encoding='utf-8')
    print(json.dumps({'passed': True, 'file': path.relative_to(ROOT).as_posix(), 'matrix': len(matrix),
        'model_calls': report['model_calls'], 'received_events': report['received_events'], 'micro_usd': report['calculated_micro_usd']}))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', required=True)
    verify(parser.parse_args().case)
