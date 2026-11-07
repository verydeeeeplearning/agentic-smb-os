"""Read-only evidence for natural-language inventory creation, GUI editing and native execution.

Never load credentials, call a model or repeat a business effect.
"""

import argparse
import ast
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

from langgraph.checkpoint.postgres import PostgresSaver
import psycopg
from psycopg.rows import dict_row

from i3_worker import RUNTIME_DSN
from i4a_worker import source_versions as authoring_versions
from inventory_authoring import InventoryGraphProposal
from replenishment_worker import source_versions as runtime_versions
from verify_replenishment import ROOT, database, digest, evidence, read, sha
from verify_studio import native_studio, verify_native_task, verify_run

DIRECTORY = ROOT / '.local/smb-os/studio-authoring'
PHASES = ('created', 'gui-edited', 'nl-edited', 'trial-ordered', 'trial-received',
          'published', 'consumed', 'published-ordered', 'final')


def native_authoring(db, definition_ref, fixture):
    result = native_studio(db, definition_ref)
    definition = result['definition']
    assert definition['company_id'] == fixture['company_id'] != 1 and definition['store_id'] == fixture['store_id']
    requests = db.execute('SELECT * FROM smb_authoring_request WHERE definition_id=%s ORDER BY id',
                          [definition['id']]).fetchall()
    assert all(row['proposal_kind'] == 'inventory_graph' for row in requests)
    result.update(authoring_requests=requests,
        authoring_patches=db.execute('SELECT p.* FROM smb_workflow_patch p JOIN smb_authoring_request r ON r.id=p.request_id '
            'WHERE r.definition_id=%s ORDER BY p.id', [definition['id']]).fetchall(),
        authoring_calls=db.execute('SELECT c.* FROM smb_authoring_call c JOIN smb_authoring_request r ON r.id=c.request_id '
            'WHERE r.definition_id=%s ORDER BY c.id', [definition['id']]).fetchall(),
        authoring_events=db.execute('SELECT e.* FROM smb_control_event e JOIN smb_authoring_request r ON r.id=e.authoring_request_id '
            'WHERE r.definition_id=%s ORDER BY e.id', [definition['id']]).fetchall())
    environment = db.execute('SELECT * FROM smb_replenishment_environment WHERE public_id=%s',
                             [fixture['environment_ref']]).fetchone()
    assert environment['company_id'] == fixture['company_id'] and environment['product_id'] == fixture['product_id']
    stock = db.execute('SELECT l.parent_path FROM stock_warehouse w JOIN stock_location l ON l.id=w.lot_stock_id '
                       'WHERE w.id=%s', [environment['warehouse_id']]).fetchone()
    quants = db.execute('SELECT q.* FROM stock_quant q JOIN stock_location l ON l.id=q.location_id '
        "WHERE q.company_id=%s AND q.product_id=%s AND l.usage='internal' AND l.parent_path LIKE %s ORDER BY q.id",
        [fixture['company_id'], fixture['product_id'], stock['parent_path'] + '%']).fetchall()
    result.update(environment=environment, quants=quants,
                  onhand=sum(float(row['quantity']) for row in quants),
                  free=sum(float(row['quantity'] - row['reserved_quantity']) for row in quants))
    return result


def capture(phase, definition_ref):
    assert phase in PHASES
    fixture = read(DIRECTORY / 'fixture.json')
    with database() as db:
        native = native_authoring(db, definition_ref, fixture)
    path = DIRECTORY / (phase + '-snapshot.json')
    packet = {'phase': phase, 'captured_at': datetime.now(timezone.utc).isoformat(), 'native': native}
    path.write_text(json.dumps(packet, ensure_ascii=False, indent=2, default=str) + '\n', encoding='utf-8')
    print(json.dumps({'captured': phase, 'definition_ref': definition_ref, **evidence(path)}))


def normalized_graph(graph):
    """Independently project the submitted complete graph into its actual connected order."""
    by_id = {node['id']: node for node in graph['nodes']}
    assert len(by_id) == len(graph['nodes']) == 7
    outgoing = {edge['from']: edge for edge in graph['edges']}
    assert len(outgoing) == len(graph['edges']) == 6
    start, = [node['id'] for node in graph['nodes'] if node['kind'] == 'start']
    order, cursor = [], start
    while cursor not in order:
        order.append(cursor)
        if cursor not in outgoing:
            break
        cursor = outgoing[cursor]['to']
    assert len(order) == 7 and by_id[order[-1]]['kind'] == 'end'
    assert [by_id[key]['kind'] for key in order] == ['start', 'read', 'read', 'agent', 'action', 'verify', 'end']
    assert {by_id[key]['config']['tool_key'] for key in order if by_id[key]['kind'] == 'read'} == {
        'read_replenishment_inventory', 'read_replenishment_policy'}
    assert set(graph['layout']) == set(by_id)
    result = dict(graph, nodes=[by_id[key] for key in order],
        edges=[outgoing[key] for key in order[:-1]], layout={key: graph['layout'][key] for key in sorted(by_id)})
    return result


def verify_authoring_request(native, request_ref, fixture):
    request, = [row for row in native['authoring_requests'] if row['public_id'] == request_ref]
    definition = native['definition']
    assert request['status'] == 'succeeded' and request['finished_at'] and request['execution_kind'] == 'real'
    assert request['proposal_kind'] == 'inventory_graph' and request['mode'] == 'apply_within_scope'
    assert request['company_id'] == fixture['company_id'] and request['store_id'] == fixture['store_id']
    assert request['owner_id'] == fixture['operator_uid'] and request['worker_id'] == request['designated_worker_id'] == fixture['worker_uid']
    assert request['studio_environment_id'] == fixture['environment_id']
    assert request['profile']['version'] == 'inventory-authoring-luna-1'
    assert (request['profile']['max_input_tokens'], request['profile']['max_output_tokens']) == (10000, 3000)
    base, = [row for row in native['revisions'] if row['id'] == request['base_revision_id']]
    assert digest(base['definition']) == base['definition_hash']
    calls = [row for row in native['authoring_calls'] if row['request_id'] == request['id']]
    events = [row for row in native['authoring_events'] if row['authoring_request_id'] == request['id']]
    path = DIRECTORY / 'traces' / (request_ref + '.jsonl')
    local = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
    items = [row for row in local if 'kind' in row]
    acknowledgements = [row for row in local if 'ack' in row]
    acknowledged = {row['ack']: row['event_ref'] for row in acknowledgements}
    assert len(items) == len({row['event_key'] for row in items})
    assert {row['event_key'] for row in items} == set(acknowledged)
    assert all(len({row['event_ref'] for row in acknowledgements if row['ack'] == key}) == 1 for key in acknowledged)
    received = {row['public_id']: row for row in events}
    trace_kinds = {'model.input', 'model.output', 'model.error', 'tool.start', 'tool.end', 'tool.error',
                   'decision', 'result', 'failure', 'checkpoint'}
    for item in items:
        event = received[acknowledged[item['event_key']]]
        expected = dict(item['payload'], run_ref=request_ref, authoring_ref=request_ref,
            thread_ref=request['thread_ref'], definition_ref=definition['public_id'], base_ref=base['public_id'])
        assert item['run_ref'] == request_ref and event['kind'] == 'authoring.' + item['kind']
        assert event['payload'] == expected and event['request_id'], 'Received authoring payload differs from acknowledged local trace'
    assert {row['public_id'] for row in events if row['kind'] in {'authoring.' + kind for kind in trace_kinds}} == set(acknowledged.values())
    assert not any(row['kind'] in ('failure', 'model.error', 'tool.error') for row in items)
    inputs = [(index, row['payload']) for index, row in enumerate(items) if row['kind'] == 'model.input']
    outputs = [row['payload'] for row in items if row['kind'] == 'model.output']
    assert 1 <= len(calls) == len(inputs) == len(outputs) <= 4
    assert sum(row['input_tokens'] + row['output_tokens'] for row in calls) <= 52000
    assert sum(row['actual_micro_usd'] for row in calls) <= 10000
    for call in calls:
        inp, = [row for _index, row in inputs if row['call_ref'] == call['public_id']]
        out, = [row for row in outputs if row['call_ref'] == call['public_id']]
        assert call['status'] == 'settled' and not call['overrun']
        assert inp['sdk_run_id'] == out['sdk_run_id'] and inp['model'] == out['model'] == request['profile']['model'] == 'gpt-6-luna'
        assert (out['response_id'], out['input_tokens'], out['output_tokens']) == (
            call['provider_response_id'], call['input_tokens'], call['output_tokens'])
        assert out['response_id'].startswith('resp_') and not out['response_id'].startswith('resp_unit_')
        assert call['input_tokens'] <= 10000 and call['output_tokens'] <= 3000 and out['elapsed_ms'] >= 0
        price = request['profile']
        calculated = (call['input_tokens'] * price['input_micro_usd_per_10_tokens'] + call['output_tokens'] * price['output_micro_usd_per_10_tokens'] + 9) // 10
        assert call['actual_micro_usd'] == calculated <= call['reserved_micro_usd'] == 2500
        assert call['reserved_tokens'] == 13000
        names = {tool['function']['name'] for tool in inp['tools']}
        assert names == {'read_draft', 'read_authoring_rules', 'InventoryGraphProposal'}
    assert any(message['content'] == request['request_text'] for _index, inp in inputs for batch in inp['messages']
               for message in batch if message['role'] in ('human', 'user'))
    starts = {row['payload']['sdk_run_id']: row['payload'] for row in items if row['kind'] == 'tool.start'}
    tools = [(index, row['payload']) for index, row in enumerate(items) if row['kind'] == 'tool.end']
    assert len(starts) == len(tools) and {row['name'] for row in starts.values()} == {'read_draft', 'read_authoring_rules'}
    observed = {}
    for tool_index, end in tools:
        start, message = starts[end['sdk_run_id']], end['result']
        assert message['name'] == start['name'] and message['tool_call_id'] and ast.literal_eval(start['arguments']) == {}
        assert any(any(tool['id'] == message['tool_call_id'] and tool['name'] == message['name'] and tool['args'] == {}
            for tool in out['message']['tool_calls']) for out in outputs)
        assert any(index > tool_index and any(any(message['tool_call_id'] == row['tool_call_id'] and message['content'] == row['content']
            and message['name'] == row['name'] for row in batch) for batch in inp['messages']) for index, inp in inputs)
        content = json.loads(message['content'])
        if message['name'] == 'read_draft':
            assert content == {'base_ref': base['public_id'], 'base_hash': base['definition_hash'], 'definition': base['definition']}
        else:
            assert content['proposal_kind'] == 'inventory_graph' and content['schema_version'] == 3
            assert content['compiler_version'] == 'native-inventory-1' and content['effect_scope'] == 'draft_only'
            assert content['publication_allowed'] is False and content['max_input_bytes'] == 32000
        observed[message['name']] = content
    proposals = [tool['args'] for out in outputs for tool in out['message']['tool_calls'] if tool['name'] == 'InventoryGraphProposal']
    proposal, = proposals
    assert InventoryGraphProposal.model_validate(proposal).model_dump(by_alias=True) == proposal
    assert any(row['kind'] == 'decision' and row['payload'] == proposal for row in items)
    patch, = [row for row in native['authoring_patches'] if row['request_id'] == request['id']]
    assert patch['proposal_kind'] == 'inventory_graph' and not patch['operations']
    assert patch['proposal_outcome'] == proposal['outcome'] and patch['explanation'] == proposal['explanation']
    assert patch['proposed_definition'] == proposal['definition']
    applied = None
    if proposal['outcome'] == 'ready':
        normalized = normalized_graph(proposal['definition'])
        assert patch['candidate'] == normalized and patch['candidate_hash'] == digest(normalized)
        validation = patch['validation']
        assert validation['passed'] and validation['compiler_version'] == 'native-inventory-1'
        assert validation['base_hash'] == base['definition_hash'] and validation['candidate_hash'] == patch['candidate_hash']
        assert validation['proposed_definition_hash'] == digest(proposal['definition'])
        assert validation['operations_hash'] == digest(False) and 'knowledge_indices' not in validation
        assert validation['scope'] == 'registered_inventory_graph' and validation['runtime_evaluation'] == 'not_run'
        assert patch['status'] == 'applied' and patch['applied_revision_id'] and patch['diff_text']
        applied, = [row for row in native['revisions'] if row['id'] == patch['applied_revision_id']]
        assert applied['definition_id'] == definition['id'] and applied['parent_id'] == base['id']
        assert applied['origin'] == 'authoring' and applied['authoring_patch_id'] == patch['id']
        assert applied['definition'] == normalized and applied['definition_hash'] == patch['candidate_hash']
        assert any(row['kind'] == 'authoring.applied' and row['payload']['revision_ref'] == applied['public_id'] for row in events)
    else:
        assert not patch['candidate'] and not patch['applied_revision_id'] and patch['status'] == 'invalid'
    with psycopg.connect(RUNTIME_DSN, autocommit=True, prepare_threshold=0, row_factory=dict_row) as runtime:
        runtime.execute('SET default_transaction_read_only=on')
        checkpoint = PostgresSaver(runtime).get_tuple({'configurable': {'thread_id': request['thread_ref']}})
        assert checkpoint and not checkpoint.checkpoint.get('pending_sends')
        state = checkpoint.checkpoint['channel_values']
        assert state['structured_response'] == proposal and state['result'] == request['execution_result']
    assert any(row['kind'] == 'result' and row['payload'] == request['execution_result'] for row in items)
    finished = [row['payload'] for row in items if row['kind'] == 'checkpoint' and row['payload'].get('phase') in ('finished', 'recovered_finished')]
    assert finished and finished[-1]['checkpoint_id'] == checkpoint.config['configurable']['checkpoint_id']
    return {'request_ref': request_ref, 'intent': request['intent'], 'thread_ref': request['thread_ref'],
        'base_revision_ref': base['public_id'], 'base_revision': base['revision'], 'base_hash': base['definition_hash'],
        'applied_revision_ref': applied['public_id'] if applied else None,
        'applied_revision': applied['revision'] if applied else None, 'proposal': proposal,
        'raw_proposal_hash': digest(proposal), 'normalized_candidate_hash': patch['candidate_hash'],
        'patch': patch, 'model_calls': len(calls), 'calls': calls, 'profile': request['profile'], 'sdk_versions': request['sdk_versions'],
        'checkpoint_id': checkpoint.config['configurable']['checkpoint_id'], 'received_events': len(items),
        'calculated_micro_usd': sum(row['actual_micro_usd'] for row in calls), 'read_tool_evidence': observed,
        'trace': items, 'trace_evidence': evidence(path)}


def inspect_request(definition_ref, request_ref):
    fixture = read(DIRECTORY / 'fixture.json')
    with database() as db:
        native = native_authoring(db, definition_ref, fixture)
    report = verify_authoring_request(native, request_ref, fixture)
    path = DIRECTORY / ('verified-authoring-' + request_ref + '.json')
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + '\n', encoding='utf-8')
    print(json.dumps({'passed': True, 'request_ref': request_ref, 'model_calls': report['model_calls'],
                      'received_events': report['received_events'], **evidence(path)}))


def inspect_native_run(definition_ref, run_ref):
    fixture = read(DIRECTORY / 'fixture.json')
    with database() as db:
        native = native_authoring(db, definition_ref, fixture)
        run, = [row for row in native['runs'] if row['public_id'] == run_ref]
        task, = [row for row in native['tasks'] if row['id'] == run['task_id']]
        version, = [row for row in native['versions'] if row['id'] == task['studio_version_id']]
        compilation, = [row for row in native['compilations'] if row['id'] == version['compilation_id']]
        revision, = [row for row in native['revisions'] if row['id'] == compilation['revision_id']]
        result = verify_run(db, run, task, native['task_states'][task['public_id']]['environment'], version,
                            compilation, dict(revision, _definition_ref=definition_ref))
    path = DIRECTORY / ('verified-run-' + run_ref + '.json')
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str) + '\n', encoding='utf-8')
    print(json.dumps({'passed': True, 'run_ref': run_ref, 'model_calls': result['model_calls'],
                      'received_events': result['received_events'], **evidence(path)}))


def panel_environment_delta():
    """Prove the one recorded metadata-only backend change across the actual execution cohorts."""
    before_path = DIRECTORY / 'source-before-panel-environment-ref.py'
    current_path = ROOT / 'custom_addons/agentic_smb_replenishment/models/studio.py'
    before, after = ast.parse(before_path.read_text(encoding='utf-8')), ast.parse(current_path.read_text(encoding='utf-8'))
    old_function, = [node for node in ast.walk(before) if isinstance(node, ast.FunctionDef) and node.name == '_studio_panel']
    new_function, = [node for node in ast.walk(after) if isinstance(node, ast.FunctionDef) and node.name == '_studio_panel']
    old_return, = [node.value for node in ast.walk(old_function) if isinstance(node, ast.Return)]
    new_return, = [node.value for node in ast.walk(new_function) if isinstance(node, ast.Return)]
    assert isinstance(old_return, ast.Dict) and isinstance(new_return, ast.Dict)
    assert not any(isinstance(key, ast.Constant) and key.value == 'environment_ref' for key in old_return.keys)
    index, = [index for index, key in enumerate(new_return.keys) if isinstance(key, ast.Constant) and key.value == 'environment_ref']
    assert ast.unparse(new_return.values[index]) == 'task.environment_id.public_id'
    del new_return.keys[index]
    del new_return.values[index]
    assert ast.dump(before, include_attributes=False) == ast.dump(after, include_attributes=False), 'More than the authorized read-only panel field changed'
    common = []
    for addon in ('agentic_smb', 'agentic_smb_replenishment'):
        common += sorted((ROOT / 'custom_addons' / addon / 'models').glob('*.py'))
        common += sorted((ROOT / 'custom_addons' / addon / 'controllers').glob('*.py'))
    authoring_files = [ROOT / 'dev/smb_os' / name for name in ('i4a_worker.py', 'agent_trace.py', 'i2_worker.py', 'inventory_authoring.py')] + common
    runtime_files = [ROOT / 'dev/smb_os' / name for name in ('replenishment_worker.py', 'monitor_worker.py', 'inventory_graph_worker.py',
        'studio_worker.py', 'replenishment_schema.py', 'agent_trace.py', 'i3_worker.py', 'i2_worker.py')] + common
    def fingerprint(files, historic=False):
        return hashlib.sha256(b''.join(before_path.read_bytes() if historic and path == current_path else path.read_bytes() for path in files)).hexdigest()
    result = {'change': 'read-only native Task panel environment_ref', 'expression': 'task.environment_id.public_id',
        'whole_file_ast_equal_after_removing_this_field': True, 'before_file': evidence(before_path),
        'after_file': evidence(current_path), 'authoring_before': fingerprint(authoring_files, True),
        'authoring_after': fingerprint(authoring_files), 'runtime_before': fingerprint(runtime_files, True),
        'runtime_after': fingerprint(runtime_files), 'agent_graph_policy_tools_or_effect_guards_changed': False}
    assert result['authoring_after'] == authoring_versions()['code_sha256']
    assert result['runtime_after'] == runtime_versions()['code_sha256']
    return result


def graph_head(native):
    head, = [row for row in native['revisions'] if row['id'] == native['definition']['current_revision_id']]
    return head


def instruction(graph):
    return next(node['config']['instruction'] for node in graph['nodes'] if node['kind'] == 'agent')


def verify_gui_instruction_preserved(created, gui, edited):
    original, manual, final = instruction(created), instruction(gui), instruction(edited)
    assert manual.startswith(original) and manual != original
    addition = manual[len(original):].strip()
    assert addition and addition in final, 'NL edit lost the GUI-added instruction'
    return addition


def graph_policy(graph):
    start, = [node for node in graph['nodes'] if node['kind'] == 'start']
    return start['config']['target_qty'], start['config']['budget_minor'], [
        node['config']['tool_key'] for node in normalized_graph(graph)['nodes'] if node['kind'] == 'read']


def verify_snapshots(definition_ref):
    snapshots = {phase: read(DIRECTORY / (phase + '-snapshot.json')) for phase in PHASES}
    expected = {'created': (0, 0, 2), 'gui-edited': (0, 0, 2), 'nl-edited': (0, 0, 2),
                'trial-ordered': (1, 1, 2), 'trial-received': (1, 2, 12), 'published': (1, 2, 12),
                'consumed': (1, 2, 2), 'published-ordered': (2, 3, 2), 'final': (2, 4, 12)}
    for phase, (tasks, calls, stock) in expected.items():
        packet, native = snapshots[phase], snapshots[phase]['native']
        assert packet['phase'] == phase and native['definition']['public_id'] == definition_ref
        assert len(native['tasks']) == tasks and len(native['calls']) == calls
        assert native['onhand'] == native['free'] == stock
        if phase in ('trial-ordered', 'published-ordered'):
            assert native['tasks'][-1]['status'] == 'waiting'
        elif tasks:
            assert all(task['status'] == 'succeeded' for task in native['tasks'])
    created = graph_head(snapshots['created']['native'])
    gui = graph_head(snapshots['gui-edited']['native'])
    edited = graph_head(snapshots['nl-edited']['native'])
    assert graph_policy(created['definition']) == ('14', '18000', ['read_replenishment_policy', 'read_replenishment_inventory'])
    assert graph_policy(gui['definition']) == graph_policy(created['definition'])
    assert graph_policy(edited['definition']) == ('12', '20000', ['read_replenishment_inventory', 'read_replenishment_policy'])
    assert gui['origin'] == 'manual' and gui['parent_id'] == created['id']
    assert edited['origin'] == 'authoring' and edited['parent_id'] == gui['id']
    verify_gui_instruction_preserved(created['definition'], gui['definition'], edited['definition'])
    return snapshots


def verify_screens(paths, snapshots, authoring):
    result, seen = [], set()
    for path in paths:
        screen = read(path)
        text = screen.get('text', screen.get('body', ''))
        assert screen['url'].startswith('http://127.0.0.1:8069/') and isinstance(text, str) and text
        image = path.with_suffix('.png')
        assert image.read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
        phase = path.stem.removeprefix('ui-')
        assert phase in snapshots, 'Screen needs a matching contemporaneous snapshot: ' + phase
        native = snapshots[phase]['native']
        identity = {}
        if phase in ('created', 'gui-edited', 'nl-edited'):
            assert native['definition']['name'] in text
            head = graph_head(native)
            target, budget, _order = graph_policy(head['definition'])
            assert 'Agent에게 제작 맡기기' in text and '제작 보조' in text
            policy_lines = re.findall(r'(?:^|\n)목표\s*(\d+)개\s*·\s*한도\s*([0-9,]+)원(?=\n|$)', text)
            assert policy_lines and policy_lines[-1] == (target, f'{int(budget):,}'), 'Visible canvas policy differs from the saved graph'
            assert re.search(r'(?:^|\n)초안\s+' + str(head['revision']) + r'\s+저장됨(?:\n|$)', text)
            if 'node_count' in screen:
                assert screen['node_count'] == 7
            else:
                assert re.search(r'\b7개\s+노드\b', text)
            prefixes = ['NL-CREATE'] + (['GUI-CONTINUE'] if phase != 'created' else []) + (['NL-EDIT'] if phase == 'nl-edited' else [])
            markers = []
            for prefix in prefixes:
                found = set(re.findall(re.escape(prefix) + r'-[0-9]{8}', instruction(head['definition'])))
                assert found and all(marker in text for marker in found), 'Visible workflow instruction marker missing'
                markers.extend(sorted(found))
            proof = authoring[1 if phase == 'nl-edited' else 0]
            reference = proof['request_ref']
            identity = {'request_ref': reference, 'request_ref_visible': reference in text,
                'saved_revision': head['revision'], 'markers': markers, 'node_count': screen.get('node_count', 7),
                'identity_basis': 'visible_request_ref' if reference in text else 'name_saved_revision_unique_instruction_markers_canvas_policy'}
            if phase != 'gui-edited':
                assert head['revision'] == proof['applied_revision']
                assert '구조 검증 통과 · 업무 시험과 게시 별도' in text
                assert re.search(r'(?:^|\n)검증한 초안을 적용했습니다(?:\n|$)', text)
                if reference not in text:
                    assert re.search(r'기준\s+초안\s+' + str(proof['base_revision'])
                        + r'\s*·\s*현재\s+저장된\s+초안\s+' + str(head['revision']) + r'(?=\s|$)', text)
                    identity['identity_basis'] = 'name_exact_base_current_saved_revision_unique_instruction_markers_canvas_policy'
                identity.update(base_revision=proof['base_revision'], applied_revision=proof['applied_revision'])
        elif native['tasks']:
            task = native['tasks'][-1]
            state = native['task_states'][task['public_id']]
            quantities = re.search(r'현재 재고\s+(\d+)개\s+예정 입고\s+(\d+)개\s+목표 재고\s+(\d+)개', text)
            assert quantities and tuple(map(int, quantities.groups())) == (
                native['onhand'], sum(float(row['product_qty']) - float(row['qty_received']) for row in state['lines']), int(task['target_qty']))
            assert task['public_id'] in text
            identity = {'task_ref': task['public_id'], 'task_ref_visible': True,
                'definition_name_visible': native['definition']['name'] in text,
                'identity_basis': 'visible_task_ref_exact_inventory_and_native_purchase'}
            if task['status'] == 'waiting':
                assert re.search(r'(?:^|\n)입고·결과 확인 대기(?:\n|$)', text)
            else:
                assert re.search(r'(?:^|\n)목표 재고 확인 완료(?:\n|$)', text)
            assert all(row['name'] in text for row in state['purchases'])
            assert ('초안 ' if task['studio_trial'] else '게시본 ') in text
        seen.add(phase)
        result.append({'phase': phase, 'text': evidence(path), 'image': evidence(image), 'identity': identity,
                       'snapshot': evidence(DIRECTORY / (phase + '-snapshot.json'))})
    assert {'created', 'nl-edited', 'trial-ordered', 'final'} <= seen
    return result


def verify(definition_ref, test_summaries, screen_paths):
    fixture = read(DIRECTORY / 'fixture.json')
    if fixture.get('definition_ref'):
        assert fixture['definition_ref'] == definition_ref
    with database() as db:
        native = native_authoring(db, definition_ref, fixture)
        applied_requests = [request for request in native['authoring_requests'] if any(
            patch['request_id'] == request['id'] and patch['applied_revision_id'] for patch in native['authoring_patches'])]
        created, = [request for request in applied_requests if request['intent'] == 'create']
        edited, = [request for request in applied_requests if request['intent'] == 'edit']
        if fixture.get('create_request_ref'):
            assert fixture['create_request_ref'] == created['public_id']
        if fixture.get('edit_request_ref'):
            assert fixture['edit_request_ref'] == edited['public_id']
        selected = {created['id'], edited['id']}
        assert all(call['request_id'] in selected for call in native['authoring_calls']), 'Additional model-bearing requests need their own explicit verification'
        authoring = [verify_authoring_request(native, request['public_id'], fixture) for request in (created, edited)]
        assert authoring[0]['proposal']['outcome'] == authoring[1]['proposal']['outcome'] == 'ready'
        create_base, = [row for row in native['revisions'] if row['id'] == created['base_revision_id']]
        assert not create_base['definition']['nodes'] and create_base['definition']['schema_version'] == 3
        edit_base, = [row for row in native['revisions'] if row['id'] == edited['base_revision_id']]
        create_applied, = [row for row in native['revisions'] if row['public_id'] == authoring[0]['applied_revision_ref']]
        edit_applied, = [row for row in native['revisions'] if row['public_id'] == authoring[1]['applied_revision_ref']]
        assert edit_base['parent_id'] == create_applied['id'] and edit_base['origin'] == 'manual'
        gui_addition = verify_gui_instruction_preserved(create_applied['definition'], edit_base['definition'], edit_applied['definition'])
        before_nodes = {node['id']: node for node in edit_base['definition']['nodes']}
        after_nodes = {node['id']: node for node in edit_applied['definition']['nodes']}
        assert set(before_nodes) == set(after_nodes) and edit_base['definition']['layout'] == edit_applied['definition']['layout']
        for key, node in before_nodes.items():
            assert node['kind'] == after_nodes[key]['kind']
            if node['kind'] not in ('start', 'agent'):
                assert node['config'] == after_nodes[key]['config']
        markers = set(re.findall(r'(?:NL-CREATE|GUI-CONTINUE|NL-EDIT)-[0-9]{8}',
            instruction(edit_base['definition']) + edited['request_text']))
        assert len(markers) == 3 and all(marker in instruction(edit_applied['definition']) for marker in markers)
        assert len(native['tasks']) == 2 and len(native['runs']) == len(native['calls']) == 4
        trial, = [task for task in native['tasks'] if task['studio_trial']]
        executed, = [task for task in native['tasks'] if not task['studio_trial']]
        versions = {row['id']: row for row in native['versions']}
        compilations = {row['id']: row for row in native['compilations']}
        candidate, published = versions[trial['studio_version_id']], versions[executed['studio_version_id']]
        assert candidate['publication_kind'] == 'evaluation_candidate' and published['publication_kind'] == 'published_asset'
        assert published['native_evaluation_task_id'] == trial['id'] and not published['evaluation_run_id']
        assert native['definition']['published_version_id'] == published['id']
        assert published['compilation_id'] == candidate['compilation_id']
        report = compilations[published['compilation_id']]
        assert report['revision_id'] == edit_applied['id']
        assert report['valid'] and report['compiler_version'] == 'native-inventory-1' and not report['knowledge_snapshot_id']
        manifest = report['manifest']
        assert manifest == candidate['definition'] == published['definition']
        assert manifest['definition'] == edit_applied['definition']
        assert digest(manifest['definition']) == manifest['definition_hash']
        assert digest({key: value for key, value in manifest.items() if key != 'artifact_hash'}) == manifest['artifact_hash'] == report['artifact_hash']
        assert graph_policy(manifest['definition']) == (fixture['target_qty'], fixture['budget_minor'], fixture['expected_read_order'])
        runtime = []
        for task in native['tasks']:
            state = native['task_states'][task['public_id']]
            verify_native_task(state, fixture)
            runs = [row for row in native['runs'] if row['task_id'] == task['id']]
            assert [row['result']['action'] for row in runs] == ['order', 'receive']
            assert all(row['actor_id'] == fixture['worker_uid'] for row in runs)
            for run in runs:
                runtime.append(verify_run(db, run, task, state['environment'], versions[task['studio_version_id']], report,
                    dict(edit_applied, _definition_ref=definition_ref)))
        assert len({row['thread_ref'] for row in runtime} | {row['thread_ref'] for row in authoring}) == 6
        assert native['onhand'] == native['free'] == 12
        supplier = db.execute('SELECT company_id,email,phone FROM res_partner WHERE id=%s', [fixture['supplier_id']]).fetchone()
        assert supplier['company_id'] == fixture['company_id'] and not supplier['email'] and not supplier['phone']
        consumption_moves = db.execute('SELECT m.id,m.company_id,m.product_id,m.state,m.product_uom_qty,m.quantity,'
            'm.location_id,m.location_dest_id,m.purchase_line_id FROM stock_move m '
            'JOIN stock_location target ON target.id=m.location_dest_id '
            "WHERE m.company_id=%s AND m.product_id=%s AND m.location_id=%s AND target.usage='inventory' "
            "AND m.state='done' AND m.purchase_line_id IS NULL ORDER BY m.id",
            [fixture['company_id'], fixture['product_id'], fixture['stock_location_id']]).fetchall()
        assert len(consumption_moves) == 1
        assert float(consumption_moves[0]['quantity']) == float(consumption_moves[0]['product_uom_qty']) == 10
    snapshots = verify_snapshots(definition_ref)
    assert graph_head(snapshots['created']['native'])['public_id'] == authoring[0]['applied_revision_ref']
    assert graph_head(snapshots['gui-edited']['native'])['id'] == edit_base['id']
    assert graph_head(snapshots['nl-edited']['native'])['public_id'] == authoring[1]['applied_revision_ref']
    screens = verify_screens(screen_paths, snapshots, authoring)
    consume_path = DIRECTORY / 'consume.json'
    assert consume_path.is_file(), 'The canonical once-guarded stock-consumption receipt is required'
    consumed = read(consume_path)
    assert consumed['environment_ref'] == fixture['environment_ref'] and consumed['product_id'] == fixture['product_id']
    assert (consumed['before'], consumed['consumed'], consumed['after']) == (12, 10, 2)
    assert consumed['candidate_task_ref'] == trial['public_id']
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
    authoring_source, runtime_source = authoring_versions(), runtime_versions()
    source_delta = panel_environment_delta()
    assert all(row['sdk_versions']['code_sha256'] == source_delta['authoring_before'] for row in authoring)
    assert [row['sdk_versions']['code_sha256'] for row in runtime] == [source_delta['runtime_before']] * 2 + [source_delta['runtime_after']] * 2
    result = {'passed': True, 'verified_at': datetime.now(timezone.utc).isoformat(), 'fixture': fixture,
        'definition_ref': definition_ref, 'authoring': authoring, 'runtime': runtime, 'native_final': native,
        'phase_evidence': [dict(phase=phase, **evidence(DIRECTORY / (phase + '-snapshot.json'))) for phase in PHASES],
        'screen_evidence': screens, 'consumption': consumed, 'native_consumption_moves': consumption_moves,
        'consumption_evidence': evidence(consume_path),
        'authoring_model_calls': sum(row['model_calls'] for row in authoring), 'runtime_model_calls': 4,
        'model_calls': sum(row['model_calls'] for row in authoring + runtime),
        'received_events': sum(row['received_events'] for row in authoring + runtime),
        'calculated_micro_usd': sum(row['calculated_micro_usd'] for row in authoring + runtime),
        'test_evidence': checks, 'published_revision': edit_applied['revision'],
        'preserved_gui_instruction': gui_addition,
        'current_draft_revision': native['definition']['revision'],
        'final_authoring_versions': authoring_source, 'final_runtime_versions': runtime_source,
        'source_delta_review': source_delta,
        'per_request_code_sha256': {row['request_ref']: row['sdk_versions']['code_sha256'] for row in authoring},
        'per_run_code_sha256': {row['run_ref']: row['sdk_versions']['code_sha256'] for row in runtime},
        'all_authoring_sources_match_final': all(row['sdk_versions']['code_sha256'] == authoring_source['code_sha256'] for row in authoring),
        'all_runtime_sources_match_final': all(row['sdk_versions']['code_sha256'] == runtime_source['code_sha256'] for row in runtime),
        'boundary': dict(fixture['boundary'], real_model=True, external_trace_export=False, operational_monitoring_accepted=False),
        'verification_scope': {'same_definition_nl_create_gui_edit_nl_edit': True, 'raw_proposal_and_normalized_revision_distinct': True,
            'received_full_trace_and_official_checkpoints': True, 'gui_added_instruction_preserved_in_nl_edit': True,
            'existing_node_ids_and_positions_preserved': True,
            'native_trial_and_published_execution': True, 'authoring_static_validation_does_not_publish': True,
            'physical_receipt_observation': False, 'external_supplier_connection': False}}
    encoded = json.dumps(result, ensure_ascii=False, indent=2, default=str) + '\n'
    assert not re.search(r'sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}', encoded)
    outputs = [DIRECTORY / 'verification.json', ROOT / 'docs/implementation/agentic-smb-os/verification-studio-authoring.json']
    for path in outputs:
        path.write_text(encoded, encoding='utf-8')
    print(json.dumps({'passed': True, 'authoring_model_calls': result['authoring_model_calls'], 'runtime_model_calls': 4,
                      'received_events': result['received_events'], 'calculated_micro_usd': result['calculated_micro_usd'],
                      'files': [evidence(path) for path in outputs]}))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--definition', required=True)
    parser.add_argument('--capture', choices=PHASES)
    parser.add_argument('--request')
    parser.add_argument('--run')
    parser.add_argument('--test-summary', action='append', type=Path, default=[])
    parser.add_argument('--screen', action='append', type=Path, default=[])
    args = parser.parse_args()
    if args.capture:
        capture(args.capture, args.definition)
    elif args.request:
        inspect_request(args.definition, args.request)
    elif args.run:
        inspect_native_run(args.definition, args.run)
    else:
        verify(args.definition, args.test_summary, args.screen)


if __name__ == '__main__':
    main()
