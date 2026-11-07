"""Independently reconcile an authoring request's received trace, proposal, revisions and checkpoint."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

import jsonpatch
import psycopg
from psycopg.rows import dict_row
from langgraph.checkpoint.postgres import PostgresSaver

from i3_worker import RUNTIME_DSN, load_model_key

ROOT = Path(__file__).resolve().parents[2]


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def verify(reference, label):
    if not re.fullmatch('[a-z0-9_-]{1,48}', label):
        raise ValueError('Invalid evidence label')
    with psycopg.connect('postgresql://smb_os@127.0.0.1:54329/smb_os_dev', row_factory=dict_row) as db:
        assert Path(db.execute('SHOW data_directory').fetchone()['data_directory']).resolve() == (ROOT / '.local/smb-os/pgdata').resolve()
        request = db.execute('SELECT * FROM smb_authoring_request WHERE public_id=%s', [reference]).fetchone()
        assert request and request['finished_at']
        calls = db.execute('SELECT * FROM smb_authoring_call WHERE request_id=%s ORDER BY id', [request['id']]).fetchall()
        events = db.execute('SELECT * FROM smb_control_event WHERE authoring_request_id=%s ORDER BY id', [request['id']]).fetchall()
        patches = db.execute('SELECT * FROM smb_workflow_patch WHERE request_id=%s', [request['id']]).fetchall()
        draft = db.execute('SELECT * FROM smb_agent_definition WHERE id=%s', [request['definition_id']]).fetchone()
        base = db.execute('SELECT * FROM smb_agent_draft_revision WHERE id=%s', [request['base_revision_id']]).fetchone()
        current = db.execute('SELECT * FROM smb_agent_draft_revision WHERE id=%s', [draft['current_revision_id']]).fetchone()
        revisions = db.execute('SELECT * FROM smb_agent_draft_revision WHERE definition_id=%s ORDER BY revision', [draft['id']]).fetchall()
    assert digest(base['definition']) == base['definition_hash']
    path = ROOT / '.local/smb-os/i4a/traces' / (reference + '.jsonl')
    local = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
    items = [line for line in local if 'kind' in line]
    acknowledgements = {line['ack']: line['event_ref'] for line in local if 'ack' in line}
    assert set(acknowledgements) == {item['event_key'] for item in items}
    received = {event['public_id']: event for event in events}
    for item in items:
        event = received[acknowledgements[item['event_key']]]
        assert event['kind'] == 'authoring.' + item['kind']
        assert event['payload']['authoring_ref'] == reference and event['payload']['thread_ref'] == request['thread_ref']
        assert event['payload']['base_ref'] == base['public_id']
        assert all(event['payload'][key] == value for key, value in item['payload'].items())
    inputs = [e['payload'] for e in items if e['kind'] == 'model.input']
    outputs = [e['payload'] for e in items if e['kind'] == 'model.output']
    assert len(inputs) == len(calls)
    for call in calls:
        if call['status'] != 'settled':
            assert request['status'] == 'cancelled' and not patches
            continue
        output = next(out for out in outputs if out['call_ref'] == call['public_id'])
        assert (output['response_id'], output['input_tokens'], output['output_tokens']) == (
            call['provider_response_id'], call['input_tokens'], call['output_tokens'])
        assert not call['overrun'] and call['actual_micro_usd'] == (call['input_tokens'] + call['output_tokens'] * 5 + 9) // 10
        if request['execution_kind'] == 'real':
            assert output['response_id'].startswith('resp_') and output['model'] == 'gpt-6-luna'
    tools = [e['payload']['result'] for e in items if e['kind'] == 'tool.end']
    for tool in tools:
        assert tool['name'] in ('read_draft', 'read_authoring_rules')
        # Cancellation can stop before the next model consumes a completed read.
        if request['status'] != 'cancelled':
            assert any(any(m['tool_call_id'] == tool['tool_call_id'] and m['content'] == tool['content']
                for batch in inp['messages'] for m in batch) for inp in inputs)
        content = json.loads(tool['content'])
        if tool['name'] == 'read_draft':
            assert content['definition'] == base['definition'] and content['base_hash'] == base['definition_hash']
        else:
            assert content['allowed_node_ids'] == request['allowed_nodes'] and content['publication_allowed'] is False
    with PostgresSaver.from_conn_string(RUNTIME_DSN) as saver:
        checkpoint = saver.get_tuple({'configurable': {'thread_id': request['thread_ref']}})
        assert checkpoint
        checkpoint_id = checkpoint.config['configurable']['checkpoint_id']
        state = checkpoint.checkpoint['channel_values']
    patch_report = []
    for patch in patches:
        proposal = next(call['args'] for out in outputs for call in out['message']['tool_calls'] if call['name'] == 'DraftPatchProposal')
        assert proposal == {'operations': patch['operations'], 'explanation': patch['explanation']}
        assert state['structured_response'] == proposal
        assert state['result'] == request['execution_result']
        if patch['candidate']:
            candidate = jsonpatch.apply_patch(base['definition'], patch['operations'], in_place=False)
            assert candidate == patch['candidate'] and digest(candidate) == patch['candidate_hash']
            assert patch['validation']['operations_hash'] == digest(patch['operations'])
        if patch['applied_revision_id']:
            applied = next(r for r in revisions if r['id'] == patch['applied_revision_id'])
            assert applied['parent_id'] == base['id'] and applied['origin'] == 'authoring' and applied['authoring_patch_id'] == patch['id']
            assert applied['definition'] == patch['candidate'] and applied['definition_hash'] == patch['candidate_hash']
            assert any(e['kind'] == 'authoring.applied' and e['payload']['revision_ref'] == applied['public_id'] for e in events)
        if patch['reverted_revision_id']:
            reverted = next(r for r in revisions if r['id'] == patch['reverted_revision_id'])
            assert reverted['parent_id'] == patch['applied_revision_id'] and reverted['origin'] == 'authoring_revert'
            assert reverted['definition'] == base['definition'] and reverted['definition_hash'] == base['definition_hash']
            assert reverted['revision'] > applied['revision']
            assert any(e['kind'] == 'authoring.reverted' and e['payload']['revision_ref'] == reverted['public_id'] for e in events)
        patch_report.append({key: patch[key] for key in ('public_id', 'status', 'operations', 'explanation', 'candidate_hash', 'diff_text', 'validation', 'notice')})
    if request['status'] == 'cancelled':
        assert request['cancelled_at'] and not any(p['applied_revision_id'] for p in patches)
        assert state['result'] == request['execution_result']
        assert request['finished_at'] >= request['cancelled_at']
        assert all(e['observed_at'] <= request['cancelled_at'] for e in events if e['kind'] == 'authoring.model.reserved')
    report = {'passed': True, 'verified_at': datetime.now(timezone.utc).isoformat(), 'request_ref': reference,
        'status': request['status'], 'mode': request['mode'], 'request_text': request['request_text'],
        'execution_kind': request['execution_kind'], 'sdk_versions': request['sdk_versions'], 'profile': request['profile'],
        'cancelled_at': request['cancelled_at'].isoformat() + 'Z' if request['cancelled_at'] else None,
        'worker_finished_at': request['finished_at'].isoformat() + 'Z',
        'base_ref': base['public_id'], 'base_hash': base['definition_hash'], 'thread_ref': request['thread_ref'],
        'checkpoint_id': checkpoint_id, 'result': request['execution_result'], 'patches': patch_report,
        'current_head_ref': current['public_id'], 'current_head_revision': current['revision'], 'current_head_hash': current['definition_hash'],
        'revisions': [{k: r[k] for k in ('public_id', 'revision', 'definition_hash', 'origin')} for r in revisions],
        'calls': [{k: c[k] for k in ('public_id', 'status', 'input_tokens', 'output_tokens', 'actual_micro_usd', 'provider_response_id')} for c in calls],
        'calculated_micro_usd': sum(c['actual_micro_usd'] or 0 for c in calls), 'trace_events_received_and_compared': len(items),
        'trace_path': path.relative_to(ROOT).as_posix(), 'trace_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
        'trace': items, 'server_events': [dict({k: e[k] for k in ('public_id', 'kind', 'payload', 'request_id')},
            observed_at=e['observed_at'].isoformat() + 'Z') for e in events],
        'external_auto_tracing': False, 'provider_invoice_checked': False, 'business_effect_tools_exposed': False}
    encoded = json.dumps(report, ensure_ascii=False, indent=2)
    settings = json.loads((ROOT / '.local/smb-os/i2/worker-config.json').read_text(encoding='utf-8'))
    assert not any(s in encoded for s in (load_model_key(), settings['worker_key'], settings['executor_key'], settings['provider_secret']))
    destination = ROOT / '.local/smb-os/i4a' / ('verified-' + label + '-' + reference + '.json')
    destination.write_text(encoded + '\n', encoding='utf-8')
    print(json.dumps({'passed': True, 'file': destination.relative_to(ROOT).as_posix(), 'calls': len(calls),
        'received_events': len(items), 'micro_usd': report['calculated_micro_usd'], 'patch_status': [p['status'] for p in patches]}))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request', required=True)
    parser.add_argument('--label', required=True)
    args = parser.parse_args()
    verify(args.request, args.label)
