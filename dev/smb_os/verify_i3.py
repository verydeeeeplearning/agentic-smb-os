"""Read, compare and export received SDK traces and committed results; never re-run the model."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3

import psycopg
from psycopg.rows import dict_row
from langgraph.checkpoint.postgres import PostgresSaver

from i2_worker import ControlClient
from i3_worker import RUNTIME_DSN, load_model_key

ROOT = Path(__file__).resolve().parents[2]


def verify(goal_ref, expected_waiting_reason='budget_exhausted'):
    settings = json.loads((ROOT / '.local/smb-os/i2/worker-config.json').read_text(encoding='utf-8'))
    client = ControlClient(settings)
    summary = client.call('worker', goal_ref, 'read')
    with psycopg.connect('postgresql://smb_os@127.0.0.1:54329/smb_os_dev', row_factory=dict_row) as db:
        actual_directory = db.execute('SHOW data_directory').fetchone()['data_directory']
        assert Path(actual_directory).resolve() == (ROOT / '.local/smb-os/pgdata').resolve()
        goal = db.execute('SELECT * FROM smb_goal WHERE public_id=%s', [goal_ref]).fetchone()
        runs = db.execute('SELECT * FROM smb_agent_run WHERE goal_id=%s ORDER BY id', [goal['id']]).fetchall()
        assert runs
        run = runs[-1]
        calls = db.execute('SELECT * FROM smb_agent_model_call WHERE run_id=%s ORDER BY id', [run['id']]).fetchall()
        events = db.execute('SELECT public_id,kind,payload,request_id FROM smb_control_event WHERE goal_id=%s ORDER BY id', [goal['id']]).fetchall()
        operations = db.execute('SELECT * FROM smb_operation WHERE goal_id=%s', [goal['id']]).fetchall()
        budget = db.execute('SELECT * FROM smb_budget_account WHERE id=%s', [goal['budget_id']]).fetchone()
    trace_path = ROOT / '.local/smb-os/i3/traces' / (run['public_id'] + '.jsonl')
    local = [json.loads(line) for line in trace_path.read_text(encoding='utf-8').splitlines()]
    acknowledged = {item['ack']: item['event_ref'] for item in local if 'ack' in item}
    received = {e['public_id']: e for e in events}
    items = [item for item in local if 'kind' in item]
    assert {i['event_key'] for i in items} == set(acknowledged)
    for item in items:
        event = received[acknowledged[item['event_key']]]
        assert event['kind'] == 'agent.' + item['kind']
        assert event['payload']['run_ref'] == run['public_id']
        assert event['payload']['thread_ref'] == goal['runtime_thread_id']
        assert event['payload']['snapshot_ref'] == summary['deployment_snapshot_ref']
        assert all(event['payload'][k] == v for k, v in item['payload'].items())
    model_inputs = [i['payload'] for i in items if i['kind'] == 'model.input']
    model_outputs = [i['payload'] for i in items if i['kind'] == 'model.output']
    assert len(model_inputs) == len(model_outputs) == len(calls)
    for call in calls:
        matching = [out for out in model_outputs if out['call_ref'] == call['public_id']]
        assert len(matching) == 1
        out = matching[0]
        assert call['status'] == 'settled' and not call['overrun']
        assert (out['response_id'], out['input_tokens'], out['output_tokens']) == (
            call['provider_response_id'], call['input_tokens'], call['output_tokens'])
        assert call['actual_micro_usd'] == (call['input_tokens'] + call['output_tokens'] * 5 + 9) // 10
        if run['execution_kind'] == 'real':
            assert out['response_id'].startswith('resp_') and out['model'] == 'gpt-6-luna'
    with PostgresSaver.from_conn_string(RUNTIME_DSN) as checkpointer:
        checkpoint = checkpointer.get_tuple({'configurable': {'thread_id': goal['runtime_thread_id']}})
        assert checkpoint
        checkpoint_id = checkpoint.config['configurable']['checkpoint_id']
        values = checkpoint.checkpoint['channel_values']
    tool_results = [i['payload']['result'] for i in items if i['kind'] == 'tool.end']
    if run['status'] == 'verified':
        assert goal['status'] == summary['status'] == 'succeeded'
        assert len(operations) == 1 and operations[0]['status'] == 'confirmed'
        assert operations[0]['actual_minor'] == goal['amount_minor'] == budget['committed_minor'] == '10000'
        assert budget['reserved_minor'] == '0'
        assert values['result'] == run['result']
        assert values['structured_response'] == run['result']['decision']
        assert {'read_goal', 'read_policy'} <= {t['name'] for t in tool_results}
        for tool in tool_results:
            assert any(any(m['tool_call_id'] == tool['tool_call_id'] and m['content'] == tool['content']
                           for batch in inp['messages'] for m in batch) for inp in model_inputs), 'Tool result never reached a model'
        with closing(sqlite3.connect(settings['provider_db'])) as provider:
            effects = provider.execute('SELECT receipt,attempts FROM effects WHERE operation_ref=?', [operations[0]['public_id']]).fetchall()
        assert len(effects) == 1 and effects[0][1] == 1
        receipt = json.loads(effects[0][0])
        assert receipt['actual_amount_minor'] == operations[0]['actual_minor']
        assert receipt['payload_hash'] == operations[0]['payload_hash']
    else:
        assert not operations and budget['committed_minor'] == budget['reserved_minor'] == '0'
        assert goal['status'] == 'waiting' and goal['waiting_reason'] == expected_waiting_reason
        receipt = None
    report = {'verified_at': datetime.now(timezone.utc).isoformat(), 'passed': True,
              'goal_ref': goal_ref, 'run_ref': run['public_id'], 'execution_kind': run['execution_kind'],
              'run_status': run['status'], 'thread_ref': goal['runtime_thread_id'], 'checkpoint_id': checkpoint_id,
              'profile': run['profile'], 'sdk_versions': run['sdk_versions'], 'result': run['result'],
              'summary': summary, 'calls': [{k: c[k] for k in ('public_id', 'status', 'input_tokens', 'output_tokens',
                         'actual_micro_usd', 'provider_response_id', 'overrun')} for c in calls],
              'trace_events': len(items), 'received_events': len(acknowledged), 'trace': items,
              'trace_path': trace_path.relative_to(ROOT).as_posix(), 'trace_sha256': hashlib.sha256(trace_path.read_bytes()).hexdigest(),
              'provider_receipt': receipt, 'total_micro_usd': sum(c['actual_micro_usd'] for c in calls),
              'actual_provider_invoice_checked': False, 'external_trace_export': False,
              'boundary': {'llm': run['execution_kind'], 'effect_provider': 'synthetic SQLite', 'real_payment': False}}
    encoded = json.dumps(report, ensure_ascii=False, indent=2)
    assert not any(secret in encoded for secret in (load_model_key(), settings['worker_key'], settings['executor_key'], settings['provider_secret']))
    report_path = ROOT / '.local/smb-os/i3' / ('verified-' + run['public_id'] + '.json')
    report_path.write_text(encoded + '\n', encoding='utf-8')
    print(json.dumps({'passed': True, 'run_ref': run['public_id'], 'model_calls': len(calls), 'micro_usd': report['total_micro_usd'],
                      'trace_events_received_and_compared': len(items), 'file': report_path.relative_to(ROOT).as_posix()}))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--goal', required=True)
    verify(parser.parse_args().goal)
