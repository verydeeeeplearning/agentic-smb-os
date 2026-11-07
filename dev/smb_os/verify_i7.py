"""Compare received diagnostic traces, provider HTTP fixtures, storage, alerts and restored data."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from langgraph.checkpoint.postgres import PostgresSaver

from i3_worker import RUNTIME_DSN, load_model_key
from toss_place import canonical, stamp

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / '.local/smb-os/i7'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_run(run_ref):
    with psycopg.connect('postgresql://smb_os@127.0.0.1:54329/smb_os_dev', row_factory=dict_row) as db:
        run = db.execute('SELECT * FROM smb_operations_run WHERE public_id=%s', [run_ref]).fetchone()
        calls = db.execute('SELECT * FROM smb_operations_call WHERE run_id=%s ORDER BY id', [run['id']]).fetchall()
        events = db.execute('SELECT * FROM smb_control_event WHERE operations_run_id=%s ORDER BY id', [run['id']]).fetchall()
        window = db.execute('SELECT * FROM smb_provider_sync WHERE id=%s', [run['sync_id']]).fetchone()
        connection = db.execute('SELECT public_id FROM smb_provider_connection WHERE id=%s', [run['connection_id']]).fetchone()
    actual = {'status': run['status'], 'result': run['result'], 'connection_ref': connection['public_id']}
    assert actual['status'] == run['status'] == 'verified' and run['execution_kind'] == 'real'
    assert actual['result'] == run['result'] and len(calls) <= 4
    assert run['result']['approved_amount_minor'] == window['aggregate']['approved_amount_minor']
    assert run['result']['cancelled_amount_minor'] == window['aggregate']['cancelled_amount_minor']
    assert '가상' in run['result']['summary'] and set(run['result']['evidence_refs']) == {actual['connection_ref'], window['public_id']}
    trace_path = DIRECTORY / 'traces' / (run_ref + '.jsonl')
    local = [json.loads(line) for line in trace_path.read_text(encoding='utf-8').splitlines()]
    acknowledged = {item['ack']: item['event_ref'] for item in local if 'ack' in item}
    items = [item for item in local if 'kind' in item]
    received = {event['public_id']: event for event in events}
    assert {item['event_key'] for item in items} == set(acknowledged)
    for item in items:
        event = received[acknowledged[item['event_key']]]
        assert event['kind'] == 'operations.agent.' + item['kind'] and not event['goal_id'] and not event['operation_id']
        assert event['payload']['run_ref'] == run_ref and event['payload']['thread_ref'] == run['thread_ref']
        assert event['payload']['window_ref'] == window['public_id'] and event['payload']['connection_ref'] == actual['connection_ref']
        assert all(event['payload'][key] == value for key, value in item['payload'].items())
    inputs = [item['payload'] for item in items if item['kind'] == 'model.input']
    outputs = [item['payload'] for item in items if item['kind'] == 'model.output']
    assert len(inputs) == len(outputs) == len(calls) and calls
    for call in calls:
        matching = [out for out in outputs if out['call_ref'] == call['public_id']]
        assert len(matching) == 1 and call['status'] == 'settled' and not call['overrun']
        out = matching[0]
        assert (out['response_id'], out['input_tokens'], out['output_tokens']) == (call['response_id'], call['input_tokens'], call['output_tokens'])
        assert out['response_id'].startswith('resp_') and out['model'] == run['profile']['model'] == 'gpt-6-luna'
        assert call['actual_micro_usd'] == (call['input_tokens'] + call['output_tokens'] * 5 + 9) // 10
    decisions = [call['args'] for out in outputs for call in out['message']['tool_calls'] if call['name'] == 'OperationsDecision']
    assert decisions == [run['result']]
    tools = [item['payload']['result'] for item in items if item['kind'] == 'tool.end']
    assert {tool['name'] for tool in tools} == {'read_connection_window', 'read_alert_status'}
    for tool in tools:
        assert any(any(message['tool_call_id'] == tool['tool_call_id'] and message['content'] == tool['content']
                       for batch in model_input['messages'] for message in batch) for model_input in inputs)
    data = {tool['name']: json.loads(tool['content']) for tool in tools}
    observed = data['read_connection_window']
    assert observed['window_ref'] == window['public_id'] and observed['window']['source_mode'] == 'mock_contract'
    assert observed['window']['approved_amount_minor'] == run['result']['approved_amount_minor']
    assert observed['window']['cancelled_amount_minor'] == run['result']['cancelled_amount_minor']
    expected_healthy = observed['state'] == 'ready' and observed['latest_window_ref'] == window['public_id'] and not data['read_alert_status']['alerts']
    assert (run['result']['health'] == 'healthy') == expected_healthy
    with PostgresSaver.from_conn_string(RUNTIME_DSN) as checkpointer:
        checkpoint = checkpointer.get_tuple({'configurable': {'thread_id': run['thread_ref']}})
        decision = checkpoint.checkpoint['channel_values']['structured_response']
        if hasattr(decision, 'model_dump'):
            decision = decision.model_dump()
        assert decision == run['result']
        checkpoint_id = checkpoint.config['configurable']['checkpoint_id']
    return {'run_ref': run_ref, 'thread_ref': run['thread_ref'], 'window_ref': window['public_id'], 'result': run['result'],
        'model_calls': len(calls), 'calls': [{k: call[k] for k in ['public_id', 'input_tokens', 'output_tokens', 'actual_micro_usd', 'response_id']} for call in calls],
        'calculated_micro_usd': sum(call['actual_micro_usd'] for call in calls), 'received_events': len(items),
        'code_sha256': run['sdk_versions']['code_sha256'], 'sdk_versions': run['sdk_versions'], 'profile': run['profile'],
        'checkpoint_id': checkpoint_id, 'trace': items, 'tool_evidence': data,
        'trace_path': trace_path.relative_to(ROOT).as_posix(), 'trace_sha256': sha(trace_path)}


def verify(connection_ref, restore_path):
    settings = json.loads((DIRECTORY / 'worker-config.json').read_text(encoding='utf-8'))
    with psycopg.connect('postgresql://smb_os@127.0.0.1:54329/smb_os_dev', row_factory=dict_row) as db:
        assert Path(db.execute('SHOW data_directory').fetchone()['data_directory']).resolve() == (ROOT / '.local/smb-os/pgdata').resolve()
        current = db.execute('SELECT * FROM smb_provider_connection WHERE public_id=%s', [connection_ref]).fetchone()
        windows = db.execute('SELECT * FROM smb_provider_sync WHERE connection_id=%s ORDER BY id', [current['id']]).fetchall()
        payments = db.execute('SELECT * FROM smb_provider_payment WHERE connection_id=%s ORDER BY payment_ref', [current['id']]).fetchall()
        incidents = db.execute('SELECT * FROM smb_operations_incident WHERE connection_id=%s ORDER BY id', [current['id']]).fetchall()
        runs = db.execute('SELECT public_id FROM smb_operations_run WHERE connection_id=%s ORDER BY id', [current['id']]).fetchall()
        counts = {name: db.execute('SELECT count(*) AS n FROM ' + name).fetchone()['n'] for name in ['smb_goal', 'smb_operation']}
    assert current['mode'] == 'mock_contract'
    effective_state = current['status']
    if not current['last_success_at'] or (datetime.now(timezone.utc).replace(tzinfo=None) - current['last_success_at']).total_seconds() > current['stale_after_seconds']:
        effective_state = 'data_stale'
    assert len(payments) == 2 and all(p['snapshot']['status'] == 'CANCELLED' for p in payments)
    assert all(p['snapshot']['payment_id'] == p['payment_ref'] for p in payments)
    assert all(p['source_hash'] == p['snapshot']['raw_hash'] for p in payments)
    latest_window = next(window for window in windows if window['id'] == current['latest_sync_id'])
    assert {p['payment_ref']: p['snapshot'] for p in payments} == {p['payment_id']: p for p in latest_window['payments']}
    assert sum(int(p['snapshot']['amount_minor']) for p in payments) == 12500
    assert {i['kind'] for i in incidents} == {'auth_failure', 'data_stale'}
    assert sum(i['kind'] == 'auth_failure' for i in incidents) == 1
    assert all(i['status'] == 'resolved' and i['acknowledged_by_id'] == i['owner_id']
        and i['acknowledged_at'] and i['resolved_at'] and i['recovery_sync_id'] for i in incidents)
    before = json.loads((DIRECTORY / 'before-recovery.json').read_text(encoding='utf-8'))
    assert counts['smb_goal'] == before['business_goals'] and counts['smb_operation'] == before['business_operations']
    polls = [json.loads(path.read_text(encoding='utf-8')) for path in DIRECTORY.glob('poll-*.json')]
    polls = [poll for poll in polls if poll['connection_ref'] == connection_ref]
    failures = [poll for poll in polls if poll['outcome'] == 'failed']
    assert len(failures) == 2 and all(p['provider_error']['http_status'] == 401 and p['before']['cursor_at'] == p['after']['cursor_at'] for p in failures)
    completed = [poll for poll in polls if poll['outcome'] == 'completed']
    source_proofs = []
    for poll in completed:
        envelope = poll['envelope']
        assert envelope['complete_window'] and not envelope['quarantines'] and envelope['mode'] == 'mock_contract'
        pages = envelope['pages']
        assert [page['page_index'] for page in pages] == list(range(1, len(pages) + 1))
        assert pages[-1]['terminal'] and pages[-1]['item_count'] == 0
        selected = {}
        for page in pages:
            raw = ROOT / page['raw_ref']
            assert raw.resolve().is_relative_to(DIRECTORY / 'raw') and sha(raw) == page['raw_hash']
            packet = json.loads(raw.read_text(encoding='utf-8'))
            assert packet['resultType'] == 'SUCCESS' and len(packet['success']) == page['item_count']
            for order in packet['success']:
                assert str(order['merchantId']) == current['merchant_ref']
                for payment in order['payments']:
                    assert str(payment['merchantId']) == current['merchant_ref'] and payment['orderId'] == order['id']
                    previous = selected.get(payment['id'])
                    if previous is None or stamp(payment['updatedAt']) > stamp(previous['updatedAt']):
                        selected[payment['id']] = payment
        assert set(selected) == {payment['payment_id'] for payment in envelope['payments']}
        for payment in envelope['payments']:
            raw = selected[payment['payment_id']]
            assert hashlib.sha256(canonical(raw).encode()).hexdigest() == payment['raw_hash']
            assert str(raw['amount']) == payment['amount_minor'] and raw['state'] == payment['status']
            assert stamp(raw['updatedAt']) == payment['updated_at']
        window = next(window for window in windows if window['sync_ref'] == envelope['sync_ref'])
        assert hashlib.sha256(canonical(envelope).encode()).hexdigest() == window['envelope_hash']
        assert window['payments'] == envelope['payments'] and window['status'] == 'complete'
        source_proofs.append({'sync_ref': envelope['sync_ref'], 'window_ref': window['public_id'], 'pages': len(pages),
            'approved_amount_minor': window['aggregate']['approved_amount_minor'], 'cancelled_amount_minor': window['aggregate']['cancelled_amount_minor'],
            'envelope_hash': window['envelope_hash']})
    runtime = [verify_run(run['public_id']) for run in runs]
    assert [r['result']['health'] for r in runtime] == ['healthy', 'blocked', 'blocked', 'healthy']
    assert {r['code_sha256'] for r in runtime[2:]} == {runtime[-1]['code_sha256']}
    sources = [ROOT / 'dev/smb_os' / name for name in ('i7_worker.py', 'agent_trace.py', 'i3_worker.py', 'i2_worker.py',
               'toss_place.py', 'sync_operations.py', 'mock_toss_place.py')]
    sources += sorted((ROOT / 'custom_addons/agentic_smb/models').glob('*.py'))
    sources += sorted((ROOT / 'custom_addons/agentic_smb/controllers').glob('*.py'))
    assert hashlib.sha256(b''.join(p.read_bytes() for p in sources)).hexdigest() == runtime[-1]['code_sha256']
    audit = [json.loads(line) for line in (DIRECTORY / 'mock-http.jsonl').read_text(encoding='utf-8').splitlines()]
    assert audit and all(item['method'] == 'GET' for item in audit) and sum(item['status'] == 401 for item in audit) == 2
    restore = json.loads(restore_path.read_text(encoding='utf-8'))
    assert restore['passed'] and restore['source_cohort_unchanged_at_before_after_checks'] and not restore['application_or_workers_started_on_restored_databases']
    report = {'passed': True, 'verified_at': datetime.now(timezone.utc).isoformat(), 'connection_ref': connection_ref,
        'source_mode': 'mock_contract', 'actual_merchant_called': False, 'source_windows': source_proofs,
        'stored_connection_state': current['status'], 'effective_state_at_verification': effective_state,
        'runtime': runtime, 'model_calls': sum(r['model_calls'] for r in runtime),
        'received_events': sum(r['received_events'] for r in runtime), 'calculated_micro_usd': sum(r['calculated_micro_usd'] for r in runtime),
        'incidents': [{k: i[k] for k in ['public_id', 'kind', 'owner_id', 'delivered_at', 'acknowledged_by_id', 'acknowledged_at', 'resolved_at', 'recovery_sync_id']} for i in incidents],
        'payment_count': len(payments), 'current_approved_amount_minor': '0', 'current_cancelled_amount_minor': '12500',
        'business_counts_unchanged': counts, 'mock_http_requests': len(audit), 'mock_http_sha256': sha(DIRECTORY / 'mock-http.jsonl'),
        'restore_evidence': restore_path.relative_to(ROOT).as_posix(), 'restore_evidence_sha256': sha(restore_path),
        'boundary': {'llm': 'real gpt-6-luna', 'provider': 'public-spec local HTTP fixture', 'alerts': 'local designated-owner app inbox',
            'actual_store_accepted': False, 'operational_monitoring_active': False, 'financial_effects_executed': False,
            'cross_database_atomic_restore_or_production_rpo_rto_claimed': False}}
    encoded = json.dumps(report, ensure_ascii=False, indent=2, default=str)
    assert not any(secret in encoded for secret in [load_model_key(), settings['operations_worker_key']])
    path = DIRECTORY / ('verified-' + connection_ref + '.json')
    path.write_text(encoded + '\n', encoding='utf-8')
    print(json.dumps({'passed': True, 'file': path.relative_to(ROOT).as_posix(), 'model_calls': report['model_calls'],
        'received_events': report['received_events'], 'micro_usd': report['calculated_micro_usd'], 'local_alerts': len(incidents)}))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--connection', required=True)
    parser.add_argument('--restore', type=Path, required=True)
    args = parser.parse_args()
    verify(args.connection, args.restore.resolve())
