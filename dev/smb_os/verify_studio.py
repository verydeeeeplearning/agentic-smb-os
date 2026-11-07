"""Read-only comparison of Studio's authored graph, received model traces and native ERP.

This verifier never loads model credentials, invokes a model or repeats an effect.
"""

import argparse
import ast
from datetime import datetime, timezone
import json
from pathlib import Path
import re

from langgraph.checkpoint.postgres import PostgresSaver
import psycopg
from psycopg.rows import dict_row

from i3_worker import RUNTIME_DSN
from replenishment_schema import ReplenishmentDecision
from replenishment_worker import SERIALIZER, source_versions
from verify_replenishment import BOUNDARY, ROOT, database, digest, evidence, native_state, read, sha, tool_content

DIRECTORY = ROOT / '.local/smb-os/studio'
PHASES = ('trial-ordered', 'trial-received', 'published', 'draft-changed', 'consumed', 'published-ordered', 'final')


def native_studio(db, definition_ref):
    definition = db.execute('SELECT * FROM smb_agent_definition WHERE public_id=%s', [definition_ref]).fetchone()
    assert definition, 'Studio definition missing'
    revisions = db.execute('SELECT * FROM smb_agent_draft_revision WHERE definition_id=%s ORDER BY revision',
                           [definition['id']]).fetchall()
    compilations = db.execute('SELECT c.* FROM smb_agent_compilation c JOIN smb_agent_draft_revision r '
        'ON r.id=c.revision_id WHERE r.definition_id=%s ORDER BY c.id', [definition['id']]).fetchall()
    versions = db.execute('SELECT v.* FROM smb_agent_version v JOIN smb_agent_compilation c ON c.id=v.compilation_id '
        'JOIN smb_agent_draft_revision r ON r.id=c.revision_id WHERE r.definition_id=%s ORDER BY v.id',
        [definition['id']]).fetchall()
    tasks = db.execute('SELECT * FROM smb_replenishment_task WHERE studio_definition_id=%s ORDER BY id',
                       [definition['id']]).fetchall()
    states = {task['public_id']: native_state(db, task['public_id']) for task in tasks}
    runs = db.execute('SELECT r.* FROM smb_replenishment_run r JOIN smb_replenishment_task t ON t.id=r.task_id '
        'WHERE t.studio_definition_id=%s ORDER BY r.id', [definition['id']]).fetchall()
    calls = db.execute('SELECT c.* FROM smb_replenishment_call c JOIN smb_replenishment_run r ON r.id=c.run_id '
        'JOIN smb_replenishment_task t ON t.id=r.task_id WHERE t.studio_definition_id=%s ORDER BY c.id',
        [definition['id']]).fetchall()
    return {'definition': definition, 'revisions': revisions, 'compilations': compilations, 'versions': versions,
            'tasks': tasks, 'task_states': states, 'runs': runs, 'calls': calls}


def capture(phase, definition_ref):
    fixture = read(DIRECTORY / 'fixture.json')
    with database() as db:
        native = native_studio(db, definition_ref)
        assert native['definition']['store_id'] == fixture['store_id']
        assert native['definition']['company_id'] == fixture['company_id'] != 1
    path = DIRECTORY / (phase + '-snapshot.json')
    packet = {'phase': phase, 'captured_at': datetime.now(timezone.utc).isoformat(), 'native': native}
    path.write_text(json.dumps(packet, ensure_ascii=False, indent=2, default=str) + '\n', encoding='utf-8')
    print(json.dumps({'captured': phase, 'definition_ref': definition_ref, **evidence(path)}))


def verify_run(db, run, task, environment, version, compilation, revision):
    assert run['status'] == 'verified' and run['execution_kind'] == 'real'
    facts, decision, manifest = run['facts'], run['result'], compilation['manifest']
    assert ReplenishmentDecision.model_validate(decision).model_dump() == decision
    assert decision['task_ref'] == task['public_id'] and decision['facts_hash'] == run['facts_hash'] == digest(facts)
    assert set(decision['evidence_refs']) == {task['public_id'], environment['public_id']} and '가상' in decision['summary']
    assert facts['goal_thread_ref'] == task['goal_thread_ref'] and facts['boundary'] == BOUNDARY
    assert facts['environment_ref'] == environment['public_id']
    asset = facts['workflow_asset']
    assert asset == {'version_ref': version['public_id'], 'compilation_ref': compilation['public_id'],
        'definition_ref': revision['_definition_ref'], 'draft_revision': revision['revision'],
        'definition_hash': manifest['definition_hash'], 'definition': manifest['definition'],
        'compiler_version': compilation['compiler_version'], 'publication_kind': version['publication_kind'],
        'ordered_node_ids': manifest['ordered_node_ids'], 'node_roles': manifest['node_roles']}
    assert run['profile'] == manifest['model_profile']
    path = DIRECTORY / 'traces' / (run['public_id'] + '.jsonl')
    local = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
    items = [row for row in local if 'kind' in row]
    acknowledgements = [row for row in local if 'ack' in row]
    acknowledged = {row['ack']: row['event_ref'] for row in acknowledgements}
    assert len(items) == len({item['event_key'] for item in items})
    assert {item['event_key'] for item in items} == set(acknowledged)
    assert all(len({row['event_ref'] for row in acknowledgements if row['ack'] == key}) == 1 for key in acknowledged)
    events = db.execute('SELECT public_id,kind,payload,request_id FROM smb_control_event '
                       'WHERE replenishment_run_id=%s ORDER BY id', [run['id']]).fetchall()
    received = {event['public_id']: event for event in events}
    for item in items:
        event = received[acknowledged[item['event_key']]]
        expected = dict(item['payload'], task_ref=task['public_id'], goal_thread_ref=task['goal_thread_ref'],
            facts_hash=run['facts_hash'], run_ref=run['public_id'], thread_ref=run['thread_ref'],
            workflow_version_ref=asset['version_ref'], workflow_compilation_ref=asset['compilation_ref'],
            workflow_definition_ref=asset['definition_ref'], workflow_definition_hash=asset['definition_hash'],
            workflow_draft_revision=asset['draft_revision'])
        assert item['run_ref'] == run['public_id'] and event['kind'] == 'replenishment.agent.' + item['kind']
        assert event['request_id'] and event['payload'] == expected, 'Received Studio trace differs from local acknowledged payload'
    assert {event['public_id'] for event in events if event['kind'].startswith('replenishment.agent.')} == set(acknowledged.values())
    assert not any(item['kind'] in ('failure', 'model.error', 'tool.error') for item in items)

    nodes = manifest['definition']['nodes']
    ordered = manifest['ordered_node_ids']
    for phase in ('start', 'end'):
        node_events = [item['payload'] for item in items if item['kind'] == 'checkpoint'
                       and item['payload'].get('phase') == 'workflow.node.' + phase]
        assert [(item['node_ref'], item['node_kind']) for item in node_events] == [(node['id'], node['kind']) for node in nodes]
        assert [item['node_ref'] for item in node_events] == ordered
    workflow_events = [item['payload'] for item in items if item['kind'] == 'checkpoint'
                       and item['payload'].get('phase', '').startswith('workflow.node.')]
    assert [(item['node_ref'], item['phase']) for item in workflow_events] == [
        (node['id'], 'workflow.node.' + phase) for node in nodes for phase in ('start', 'end')]
    ended = {item['payload']['node_ref']: item['payload']['output'] for item in items
             if item['kind'] == 'checkpoint' and item['payload'].get('phase') == 'workflow.node.end'}
    assert any(item['kind'] == 'checkpoint' and item['payload'].get('name') == 'LangGraph' for item in items)

    calls = db.execute('SELECT * FROM smb_replenishment_call WHERE run_id=%s ORDER BY id', [run['id']]).fetchall()
    inputs = [item['payload'] for item in items if item['kind'] == 'model.input']
    outputs = [item['payload'] for item in items if item['kind'] == 'model.output']
    assert len(calls) == len(inputs) == len(outputs) == 1
    call, inp, out = calls[0], inputs[0], outputs[0]
    assert call['status'] == 'settled' and not call['overrun']
    assert inp['call_ref'] == out['call_ref'] == call['public_id'] and inp['sdk_run_id'] == out['sdk_run_id']
    assert inp['model'] == out['model'] == run['profile']['model'] == 'gpt-6-luna' and out['elapsed_ms'] >= 0
    assert (out['response_id'], out['input_tokens'], out['output_tokens']) == (call['response_id'], call['input_tokens'], call['output_tokens'])
    assert out['response_id'].startswith('resp_') and not out['response_id'].startswith('resp_unit_')
    assert call['input_tokens'] <= run['profile']['max_input_tokens'] and call['output_tokens'] <= run['profile']['max_output_tokens']
    price = run['profile']
    cost = (call['input_tokens'] * price['input_micro_usd_per_10_tokens'] + call['output_tokens'] * price['output_micro_usd_per_10_tokens'] + 9) // 10
    assert call['actual_micro_usd'] == cost <= call['reserved_micro_usd']
    assert all(tool['function']['name'] == 'ReplenishmentDecision' for tool in inp['tools']) and len(inp['tools']) == 1

    starts = {item['payload']['sdk_run_id']: item['payload'] for item in items if item['kind'] == 'tool.start'}
    ends = [item['payload'] for item in items if item['kind'] == 'tool.end']
    expected_tools = [node['config']['tool_key'] for node in nodes if node['kind'] in ('read', 'action')]
    assert [item['payload']['name'] for item in items if item['kind'] == 'tool.start'] == expected_tools
    assert len(ends) == len(starts) == 3
    observed = {}
    for end in ends:
        start = starts[end['sdk_run_id']]
        name, result = start['name'], tool_content(end)
        assert end['result']['name'] == name and end['result']['tool_call_id']
        arguments = ast.literal_eval(start['arguments'])
        if name.startswith('read_'):
            assert arguments == {}
            observed[name] = result
            node, = [node for node in nodes if node['kind'] == 'read' and node['config']['tool_key'] == name]
            assert ended[node['id']] == result
        else:
            assert arguments == {'decision': decision} and result == run['effect_receipt']
    assert observed == {
        'read_replenishment_inventory': {key: facts[key] for key in
            ('task_ref', 'environment_ref', 'inventory', 'purchase', 'arrivals', 'boundary')} | {'facts_hash': run['facts_hash']},
        'read_replenishment_policy': {'task_ref': task['public_id'], 'facts_hash': run['facts_hash'],
            'policy': facts['policy'], 'evidence_refs': [task['public_id'], environment['public_id']]}}
    instruction = next(node['config']['instruction'] for node in nodes if node['kind'] == 'agent')
    business_inputs = [json.loads(message['content']) for batch in inp['messages'] for message in batch
                       if message['role'] in ('human', 'user')]
    assert business_inputs == [{'business_instruction': instruction, 'evidence': observed}], 'GUI instruction or read evidence did not reach the model'
    assert [tool['args'] for tool in out['message']['tool_calls'] if tool['name'] == 'ReplenishmentDecision'] == [decision]
    assert len(out['message']['tool_calls']) == 1
    assert any(item['kind'] == 'decision' and item['payload'] == decision for item in items)
    assert facts['policy']['authorized'] and not facts['policy']['deadline_passed'] and facts['policy']['currency'] == 'KRW'
    assert facts['policy']['max_purchase_minor'] == task['budget_minor'] and facts['policy']['unit_price_minor'] == environment['unit_price_minor']
    if decision['action'] == 'order':
        assert decision['arrival_ref'] is None and not facts['purchase']['id']
        assert int(decision['quantity']) == facts['inventory']['new_order_qty'] == 10
        assert facts['inventory']['free'] == 2 and not facts['inventory']['incoming']
        assert int(decision['quantity']) * int(facts['policy']['unit_price_minor']) <= int(task['budget_minor'])
    else:
        assert decision['action'] == 'receive' and facts['purchase']['outstanding_qty'] == 10
        arrival, = [row for row in facts['arrivals'] if row['arrival_ref'] == decision['arrival_ref']]
        assert arrival['status'] == 'pending' and arrival['quantity'] == decision['quantity'] == '10'
        assert facts['purchase']['terms_match']
    receipt = run['effect_receipt']
    assert receipt['run_ref'] == run['public_id'] and receipt['task_ref'] == task['public_id'] and receipt['action'] == decision['action']
    assert receipt['facts_before_hash'] == run['facts_hash'] and receipt['facts_after_hash'] == digest(receipt['facts_after'])
    assert receipt['boundary'] == BOUNDARY and receipt['facts_after']['workflow_asset'] == asset
    assert any(item['kind'] == 'result' and item['payload'] == receipt for item in items)
    native_event, = [event for event in events if event['kind'] == 'replenishment.native_effect_recorded']
    assert native_event['payload']['receipt_hash'] == digest(receipt) and native_event['payload']['effect'] == receipt['effect']
    verification = ended[manifest['node_roles']['verify']]
    assert ended[manifest['node_roles']['agent']] == decision and ended[manifest['node_roles']['action']] == receipt
    assert verification == ended[manifest['node_roles']['end']]
    assert verification['goal_status'] == receipt['goal_status'] == ('waiting' if decision['action'] == 'order' else 'succeeded')
    assert verification['stock_target_met'] == (decision['action'] == 'receive')
    assert verification['inventory'] == receipt['facts_after']['inventory'] and verification['boundary'] == BOUNDARY
    with psycopg.connect(RUNTIME_DSN, autocommit=True, prepare_threshold=0, row_factory=dict_row) as runtime:
        runtime.execute('SET default_transaction_read_only=on')
        checkpoint = PostgresSaver(runtime, serde=SERIALIZER).get_tuple({'configurable': {'thread_id': run['thread_ref']}})
        assert checkpoint and not checkpoint.checkpoint.get('pending_sends')
        saved = checkpoint.checkpoint['channel_values']
        assert saved['structured_response'] == decision and saved['evidence'] == observed
        assert saved['receipt'] == receipt and saved['verification'] == verification
    completed, = [item['payload'] for item in items if item['kind'] == 'checkpoint' and item['payload'].get('phase') == 'workflow.completed']
    assert completed['checkpoint_id'] == checkpoint.config['configurable']['checkpoint_id']
    return {'run_ref': run['public_id'], 'task_ref': task['public_id'], 'goal_thread_ref': task['goal_thread_ref'],
        'thread_ref': run['thread_ref'], 'version_ref': asset['version_ref'], 'draft_revision': asset['draft_revision'],
        'definition_hash': asset['definition_hash'], 'ordered_node_ids': ordered, 'business_instruction': instruction,
        'checkpoint_id': completed['checkpoint_id'], 'result': decision, 'effect_receipt': receipt,
        'profile': run['profile'], 'sdk_versions': run['sdk_versions'], 'model_calls': 1, 'calls': calls,
        'calculated_micro_usd': cost, 'received_events': len(items), 'trace': items,
        'trace_evidence': evidence(path), 'read_tool_evidence': observed, 'verification': verification}


def verify_native_task(state, fixture):
    task, environment = state['task'], state['environment']
    assert task['status'] == 'succeeded' and task['reason'] == 'stock_target_verified' and not task['active_run_id']
    assert task['company_id'] == environment['company_id'] == fixture['company_id'] != 1
    assert task['store_id'] == environment['store_id'] == fixture['store_id']
    assert task['owner_id'] == environment['owner_id'] == fixture['operator_uid']
    assert environment['public_id'] == fixture['environment_ref'] and environment['studio_worker_id'] == fixture['worker_uid']
    assert task['target_qty'] == fixture['target_qty'] == '12' and task['budget_minor'] == fixture['budget_minor'] == '20000'
    assert not task['monitor_line_id'] and not state['invoice_line_count'] and not state['outgoing_or_email_message_count']
    assert len(state['purchases']) == len(state['lines']) == len(state['pickings']) == len(state['moves']) == 1
    purchase, line, picking, move = state['purchases'][0], state['lines'][0], state['pickings'][0], state['moves'][0]
    assert purchase['replenishment_task_id'] == task['id'] and purchase['state'] == 'purchase'
    assert purchase['company_id'] == line['company_id'] == picking['company_id'] == move['company_id'] == fixture['company_id']
    assert purchase['partner_id'] == fixture['supplier_id'] and purchase['picking_type_id'] == state['warehouse']['in_type_id']
    assert line['product_id'] == move['product_id'] == fixture['product_id']
    assert float(line['product_qty']) == float(line['qty_received']) == float(move['quantity']) == 10
    assert int(line['price_unit']) == int(fixture['unit_price_minor']) == 1000
    assert int(purchase['amount_total']) == 10000 <= int(task['budget_minor'])
    assert move['purchase_line_id'] == line['id'] and move['picking_id'] == picking['id']
    assert move['uom_id'] == line['uom_id']
    assert move['location_dest_id'] == picking['location_dest_id'] == fixture['stock_location_id']
    assert picking['state'] == move['state'] == 'done' and not picking['backorder_id']
    arrival, = state['arrivals']
    assert arrival['status'] == 'received' and arrival['quantity'] == '10' and arrival['picking_id'] == picking['id']
    assert sum(float(row['quantity']) for row in state['quants']) == 12
    assert sum(float(row['quantity'] - row['reserved_quantity']) for row in state['quants']) == 12
    assert task['completion_evidence']['inventory']['onhand'] == task['completion_evidence']['inventory']['free'] == 12
    assert task['completion_evidence']['purchase']['outstanding_qty'] == 0


def inspect_run(definition_ref, run_ref):
    """Validate one completed stage while the overall inventory goal is still in progress."""
    with database() as db:
        native = native_studio(db, definition_ref)
        run, = [row for row in native['runs'] if row['public_id'] == run_ref]
        task, = [row for row in native['tasks'] if row['id'] == run['task_id']]
        version, = [row for row in native['versions'] if row['id'] == task['studio_version_id']]
        compilation, = [row for row in native['compilations'] if row['id'] == version['compilation_id']]
        revision, = [row for row in native['revisions'] if row['id'] == compilation['revision_id']]
        report = verify_run(db, run, task, native['task_states'][task['public_id']]['environment'], version, compilation,
                            dict(revision, _definition_ref=definition_ref))
    path = DIRECTORY / ('verified-run-' + run_ref + '.json')
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + '\n', encoding='utf-8')
    print(json.dumps({'passed': True, 'run_ref': run_ref, 'model_calls': report['model_calls'],
                      'received_events': report['received_events'], **evidence(path)}))


def verify(definition_ref, test_summaries, screen_paths):
    fixture = read(DIRECTORY / 'fixture.json')
    with database() as db:
        final = native_studio(db, definition_ref)
        definition = final['definition']
        assert definition['company_id'] == fixture['company_id'] and definition['store_id'] == fixture['store_id']
        assert len(final['tasks']) == 2 and len(final['runs']) == len(final['calls']) == 4
        trial, = [task for task in final['tasks'] if task['studio_trial']]
        executed, = [task for task in final['tasks'] if not task['studio_trial']]
        versions = {version['id']: version for version in final['versions']}
        candidate, published = versions[trial['studio_version_id']], versions[executed['studio_version_id']]
        assert candidate['publication_kind'] == 'evaluation_candidate' and published['publication_kind'] == 'published_asset'
        assert published['native_evaluation_task_id'] == trial['id'] and not published['evaluation_run_id']
        assert published['id'] == definition['published_version_id'] and published['compilation_id'] == candidate['compilation_id']
        assert published['definition'] == candidate['definition'] and published['artifact_hash'] == candidate['artifact_hash']
        compilations = {row['id']: row for row in final['compilations']}
        revisions = {row['id']: row for row in final['revisions']}
        report = compilations[published['compilation_id']]
        revision = revisions[report['revision_id']]
        manifest = report['manifest']
        assert report['valid'] and not report['knowledge_snapshot_id'] and report['compiler_version'] == 'native-inventory-1'
        assert digest({key: value for key, value in manifest.items() if key != 'artifact_hash'}) == report['artifact_hash'] == manifest['artifact_hash']
        assert digest(manifest['definition']) == manifest['definition_hash'] and candidate['definition'] == manifest
        assert digest(revision['definition']) == revision['definition_hash']
        assert manifest['definition']['schema_version'] == 3 and manifest['execution_mode'] == 'virtual_erp'
        assert [node['kind'] for node in manifest['definition']['nodes']] == ['start', 'read', 'read', 'agent', 'action', 'verify', 'end']
        assert [node['config']['tool_key'] for node in manifest['definition']['nodes'] if node['kind'] == 'read'] == [
            'read_replenishment_policy', 'read_replenishment_inventory']
        assert [node['id'] for node in manifest['definition']['nodes']] == manifest['ordered_node_ids']
        head = revisions[definition['current_revision_id']]
        assert head['revision'] == definition['revision'] > revision['revision']
        assert head['definition_hash'] != revision['definition_hash']
        instruction = next(node['config']['instruction'] for node in manifest['definition']['nodes'] if node['kind'] == 'agent')
        assert instruction != next(node['config']['instruction'] for node in head['definition']['nodes'] if node['kind'] == 'agent')
        runtime = []
        for task in final['tasks']:
            state = final['task_states'][task['public_id']]
            verify_native_task(state, fixture)
            rows = [row for row in final['runs'] if row['task_id'] == task['id']]
            assert [row['result']['action'] for row in rows] == ['order', 'receive']
            assert sum(call['actual_micro_usd'] for call in final['calls'] if call['run_id'] in {row['id'] for row in rows}) <= task['inference_cost_limit_micro']
            for run in rows:
                assert run['actor_id'] == fixture['worker_uid']
                runtime.append(verify_run(db, run, task, state['environment'], versions[task['studio_version_id']], report,
                                          dict(revision, _definition_ref=definition_ref)))
        assert len({row['thread_ref'] for row in runtime}) == 4 and len({task['goal_thread_ref'] for task in final['tasks']}) == 2
        assert all(row['draft_revision'] == revision['revision'] for row in runtime)
        company = db.execute('SELECT r.name AS currency FROM res_company c JOIN res_currency r ON r.id=c.currency_id WHERE c.id=%s',
                             [fixture['company_id']]).fetchone()
        supplier = db.execute('SELECT email,phone,company_id FROM res_partner WHERE id=%s', [fixture['supplier_id']]).fetchone()
        assert company['currency'] == 'KRW' and supplier['company_id'] == fixture['company_id'] and not supplier['email'] and not supplier['phone']
    snapshots = verify_snapshots(definition_ref, final)
    screens = verify_screens(screen_paths, final, runtime)
    consume_paths = list(DIRECTORY.glob('consume-*.json'))
    assert len(consume_paths) == 1, 'Exactly one independent stock-consumption record is required'
    consumption = read(consume_paths[0])
    assert consumption['before'] == 12 and consumption['consumed'] == 10 and consumption['after'] == 2
    assert consumption['candidate_task_ref'] == trial['public_id'] and consumption['native_move_ids']
    checks = []
    for path in test_summaries:
        summary = read(path)
        assert summary['passed'] and summary.get('process_exit_code', 0) == 0
        assert summary.get('failed', 0) == summary.get('errors', 0) == 0
        if 'log' in summary:
            log = Path(summary['log'])
            if not log.is_absolute():
                log = (path.parent if len(log.parts) == 1 else ROOT) / log
            assert sha(log) == summary['log_sha256']
        checks.append({'summary': summary, **evidence(path)})
    final_sources = source_versions()
    report = {'passed': True, 'verified_at': datetime.now(timezone.utc).isoformat(), 'fixture': fixture,
        'definition_ref': definition_ref, 'runtime': runtime, 'native_final': final, 'phase_evidence': snapshots,
        'screen_evidence': screens, 'consumption': consumption, 'consumption_evidence': evidence(consume_paths[0]),
        'model_calls': 4, 'received_events': sum(row['received_events'] for row in runtime),
        'calculated_micro_usd': sum(row['calculated_micro_usd'] for row in runtime),
        'test_evidence': checks, 'final_source_versions': final_sources,
        'per_run_code_sha256': {row['run_ref']: row['sdk_versions']['code_sha256'] for row in runtime},
        'all_run_sources_match_final': all(row['sdk_versions']['code_sha256'] == final_sources['code_sha256'] for row in runtime),
        'published_revision': revision['revision'], 'current_draft_revision': head['revision'],
        'boundary': dict(BOUNDARY, real_model=True, external_trace_export=False, operational_monitoring_accepted=False),
        'verification_scope': {'full_received_trace_payload': True, 'gui_instruction_in_actual_model_input': True,
            'authored_read_order_executed': True, 'official_graph_checkpoints': True,
            'native_purchase_and_receipt': True, 'published_version_pinned_after_draft_edit': True,
            'physical_receipt_observation': False, 'external_supplier_connection': False}}
    encoded = json.dumps(report, ensure_ascii=False, indent=2, default=str) + '\n'
    assert not re.search(r'sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}', encoded)
    outputs = [DIRECTORY / 'verification.json', ROOT / 'docs/implementation/agentic-smb-os/verification-studio.json']
    for path in outputs:
        path.write_text(encoded, encoding='utf-8')
    print(json.dumps({'passed': True, 'model_calls': 4, 'received_events': report['received_events'],
                      'calculated_micro_usd': report['calculated_micro_usd'], 'files': [evidence(path) for path in outputs]}))
    return report


def verify_snapshots(definition_ref, final):
    expected = {'trial-ordered': (1, 1, 'waiting', 2), 'trial-received': (1, 2, 'succeeded', 12),
                'consumed': (1, 2, 'succeeded', 2), 'published-ordered': (2, 3, 'waiting', 2),
                'final': (2, 4, 'succeeded', 12)}
    result = []
    for phase, (task_count, call_count, latest_status, onhand) in expected.items():
        path = DIRECTORY / (phase + '-snapshot.json')
        snapshot = read(path)
        native = snapshot['native']
        assert snapshot['phase'] == phase and native['definition']['public_id'] == definition_ref
        assert len(native['tasks']) == task_count and len(native['calls']) == call_count
        assert native['tasks'][-1]['status'] == latest_status
        assert all(sum(float(row['quantity']) for row in state['quants']) == onhand for state in native['task_states'].values())
        assert {task['public_id'] for task in native['tasks']} <= {task['public_id'] for task in final['tasks']}
        result.append({'phase': phase, 'tasks': task_count, 'model_calls': call_count, 'onhand': onhand, **evidence(path)})
    return result


def verify_screens(paths, final, runtime):
    assert paths, 'Browser evidence JSON paths are required'
    result = []
    texts = []
    phases = set()
    for path in paths:
        screen = read(path)
        text = screen.get('text', screen.get('body', ''))
        assert isinstance(text, str) and text and screen['url'].startswith('http://127.0.0.1:8069/')
        image = path.with_suffix('.png')
        assert image.read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
        phase = path.stem.removeprefix('ui-')
        snapshot_path = DIRECTORY / (phase + '-snapshot.json')
        assert snapshot_path.exists(), 'A contemporaneous database snapshot is required for each screen: ' + phase
        snapshot = read(snapshot_path)['native']
        task = snapshot['tasks'][-1]
        state = snapshot['task_states'][task['public_id']]
        quantities = re.search(r'현재 재고\s+(\d+)개\s+예정 입고\s+(\d+)개\s+목표 재고\s+(\d+)개', text)
        assert quantities, 'Screen inventory quantities missing: ' + phase
        onhand = sum(float(row['quantity']) for row in state['quants'])
        outstanding = sum(float(row['product_qty']) - float(row['qty_received']) for row in state['lines'])
        assert tuple(map(int, quantities.groups())) == (onhand, outstanding, int(task['target_qty']))
        assert task['public_id'] in text, 'Screen task reference differs from its stored snapshot'
        if task['status'] == 'waiting':
            assert re.search(r'(?:^|\n)입고·결과 확인 대기(?:\n|$)', text)
        elif task['status'] == 'succeeded':
            assert re.search(r'(?:^|\n)목표 재고 확인 완료(?:\n|$)', text)
        if state['purchases']:
            assert state['purchases'][0]['name'] in text
        assert ('초안 ' if task['studio_trial'] else '게시본 ') in text
        phases.add(phase)
        texts.append(text)
        result.append({'phase': phase, 'task_ref': task['public_id'], 'matched_inventory': quantities.groups(),
                       'snapshot': evidence(snapshot_path), 'text': evidence(path), 'image': evidence(image)})
    assert {'trial-ordered', 'final'} <= phases, 'Waiting trial and completed published execution screens are required'
    combined = '\n'.join(texts)
    assert final['definition']['name'] in combined and '12' in combined
    assert any(term in combined for term in ('목표 달성', '완료', 'succeeded'))
    assert any(term in combined for term in ('게시', 'published')) and any(term in combined for term in ('시험', '테스트'))
    assert all(any(row['run_ref'] in text or row['task_ref'] in text for text in texts) for row in runtime), 'Run/Task screen references were not captured'
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--definition', required=True)
    parser.add_argument('--capture', choices=PHASES)
    parser.add_argument('--run', help='Inspect a completed stage before the overall goal finishes.')
    parser.add_argument('--test-summary', action='append', type=Path, default=[])
    parser.add_argument('--screen', action='append', type=Path, default=[])
    args = parser.parse_args()
    if args.capture:
        capture(args.capture, args.definition)
    elif args.run:
        inspect_run(args.definition, args.run)
    else:
        verify(args.definition, args.test_summary, args.screen)


if __name__ == '__main__':
    main()
