"""Read-only actual expression/nested-loop trace, checkpoint, ERP and GUI comparison."""
import argparse
import ast
from collections import Counter
from datetime import datetime, timezone
import json
import math
import hashlib
from pathlib import Path
import re
import sys

from i4a_worker import source_versions as authoring_versions
from inventory_authoring import InventoryGraphProposal
from replenishment_schema import ReplenishmentDecision, recorded_choice
from replenishment_worker import SERIALIZER, source_versions
from verify_replenishment import BOUNDARY, ROOT, database, digest, evidence, read, tool_content
from verify_studio_control import (native_control, received_trace, verify_model, checkpoint_state,
    normalized_graph as normalized_control, verify_native_state)
sys.path.insert(0,str(ROOT/'custom_addons/agentic_smb_replenishment'))
from inventory_expression_contract import (evaluate_condition, expression_tree, projected_definition,
    role_map, route_to_agent, template)
from inventory_control_contract import wait_port
DIRECTORY=ROOT/'.local/smb-os/studio-expression'


def authoring_history_versions(fixture):
    before = DIRECTORY / 'authoring-before-edge-guidance.py'
    after = ROOT / 'dev/smb_os/inventory_authoring.py'
    old_tree, new_tree = ast.parse(before.read_text(encoding='utf-8')), ast.parse(after.read_text(encoding='utf-8'))
    assert len(new_tree.body) == len(old_tree.body) + 1
    assert isinstance(new_tree.body[-1], ast.AugAssign) and new_tree.body[-1].target.id == 'SYSTEM'
    assert ast.dump(ast.Module(body=new_tree.body[:-1], type_ignores=[])) == ast.dump(old_tree)
    sources = [ROOT / 'dev/smb_os' / name for name in ('i4a_worker.py', 'agent_trace.py', 'i2_worker.py', 'inventory_authoring.py')]
    for addon in ('agentic_smb', 'agentic_smb_replenishment'):
        sources += sorted((ROOT / 'custom_addons' / addon / 'models').glob('*.py'))
        sources += sorted((ROOT / 'custom_addons' / addon / 'controllers').glob('*.py'))
    sources += [ROOT / 'custom_addons/agentic_smb_replenishment' / name for name in ('inventory_control_contract.py', 'inventory_expression_contract.py')]
    versions = authoring_versions()
    versions['code_sha256'] = hashlib.sha256(b''.join(before.read_bytes() if path == after else path.read_bytes() for path in sources)).hexdigest()
    assert versions['code_sha256'] == fixture['authoring_before_guidance_sha256']
    return versions


def normalized_graph(graph):
    assert graph['schema_version']==5
    roles=role_map(graph)
    base=normalized_control(projected_definition(graph))
    nodes={node['id']:node for node in graph['nodes']}
    refs=roles['loop_refs']
    assert 1<=len(refs)<=3 and len(nodes)==13+len(refs)
    capacity=math.prod(nodes[ref]['config']['max_iterations'] for ref in refs)
    assert capacity<=24 and nodes[roles['wait']]['config']['max_rechecks']==capacity
    for node in nodes.values():
        if node['kind']=='condition':
            expression_tree(node['config']['expression'])
    expected={(edge['from'],edge['port']):edge['to'] for edge in base['edges']}
    expected[roles['start'],'next']=refs[0]
    expected[roles['wait'],'recheck']=refs[-1]
    for index,ref in enumerate(refs):
        expected[ref,'body']=refs[index+1] if index+1<len(refs) else roles['first_read']
        expected[ref,'exhausted']=refs[index-1] if index else roles['end']
    assert len(graph['edges'])==len(expected)
    assert {(edge['from'],edge['port']):edge['to'] for edge in graph['edges']}==expected
    order=[roles['start'],*refs,*[node['id'] for node in base['nodes'] if node['id']!=roles['start']]]
    return dict(graph,nodes=[nodes[ref] for ref in order],
        edges=[{'from':source,'port':port,'to':target} for (source,port),target in expected.items()],
        layout={ref:graph['layout'][ref] for ref in sorted(nodes)})

def verify_request(db, native, request_ref, fixture):
    request, = [row for row in native['authoring_requests'] if row['public_id'] == request_ref]
    base, = [row for row in native['revisions'] if row['id'] == request['base_revision_id']]
    assert request['status'] == 'succeeded' and request['finished_at'] and request['execution_kind'] == 'real'
    assert request['mode'] == 'apply_within_scope' and request['proposal_kind'] == 'inventory_graph'
    assert request['owner_id'] == fixture['operator_uid'] and request['worker_id'] == request['designated_worker_id'] == fixture['worker_uid']
    assert request['studio_environment_id'] == fixture['environment_id']
    assert request['profile']['version'] == 'inventory-authoring-luna-3'
    expected_versions = authoring_history_versions(fixture) if request_ref == fixture['create_request_ref'] else authoring_versions()
    assert request['sdk_versions'] == expected_versions
    assert (request['profile']['max_input_tokens'], request['profile']['max_output_tokens']) == (16000, 5000)
    assert digest(base['definition']) == base['definition_hash']
    calls = [row for row in native['authoring_calls'] if row['request_id'] == request['id']]
    enriched = dict(request, _definition_ref=native['definition']['public_id'], _base_ref=base['public_id'])
    items, events, trace_evidence = received_trace(db, request_ref, request['thread_ref'], request=enriched)
    assert not any(row['kind'] in ('failure', 'model.error', 'tool.error') for row in items)
    inputs, outputs = verify_model(calls, items, request['profile'], authoring=True)
    assert all({tool['function']['name'] for tool in inp['tools']} == {
        'read_draft', 'read_authoring_rules', 'InventoryGraphProposal'} for inp in inputs)
    assert any(message['content'] == request['request_text'] for inp in inputs for batch in inp['messages']
               for message in batch if message['role'] in ('human', 'user'))
    starts = {row['payload']['sdk_run_id']: row['payload'] for row in items if row['kind'] == 'tool.start'}
    tools = [row['payload'] for row in items if row['kind'] == 'tool.end']
    assert len(starts) == len(tools) and {row['name'] for row in starts.values()} == {'read_draft', 'read_authoring_rules'}
    observed = {}
    for end in tools:
        start, message = starts[end['sdk_run_id']], end['result']
        assert message['name'] == start['name'] and message['tool_call_id'] and ast.literal_eval(start['arguments']) == {}
        assert any(any(tool['id'] == message['tool_call_id'] and tool['name'] == message['name'] and tool['args'] == {}
            for tool in out['message']['tool_calls']) for out in outputs)
        content = json.loads(message['content'])
        if message['name'] == 'read_draft':
            assert content == {'base_ref': base['public_id'], 'base_hash': base['definition_hash'], 'definition': base['definition']}
        else:
            assert content['proposal_kind'] == 'inventory_graph' and content['effect_scope'] == 'draft_only'
            assert not content['publication_allowed'] and content['max_input_bytes'] == request['profile']['max_input_bytes'] == 44000
            assert content['allowed_schema_versions'] == [3, 4, 5]
            assert content['expression_registry_version'] == 'inventory-expressions@1'
            assert content['compiler_versions']['5'] == 'native-inventory-3'
            assert content['expression_template']['schema_version'] == 5
        observed[message['name']] = content
    proposal, = [tool['args'] for out in outputs for tool in out['message']['tool_calls'] if tool['name'] == 'InventoryGraphProposal']
    assert InventoryGraphProposal.model_validate(proposal).model_dump(by_alias=True) == proposal
    assert proposal['outcome'] == 'ready' and proposal['definition']['schema_version'] == 5
    assert any(row['kind'] == 'decision' and row['payload'] == proposal for row in items)
    patch, = [row for row in native['authoring_patches'] if row['request_id'] == request['id']]
    assert patch['proposal_kind'] == 'inventory_graph' and not patch['operations']
    assert patch['proposal_outcome'] == 'ready' and patch['proposed_definition'] == proposal['definition']
    normalized = normalized_graph(proposal['definition'])
    assert patch['candidate'] == normalized and patch['candidate_hash'] == digest(normalized)
    validation = patch['validation']
    assert validation['passed'] and validation['compiler_version'] == 'native-inventory-3'
    assert validation['proposed_definition_hash'] == digest(proposal['definition'])
    assert validation['candidate_hash'] == patch['candidate_hash'] and validation['base_hash'] == base['definition_hash']
    assert validation['scope'] == 'registered_inventory_graph' and validation['runtime_evaluation'] == 'not_run'
    assert patch['status'] == 'applied' and patch['applied_revision_id'] and patch['diff_text']
    applied, = [row for row in native['revisions'] if row['id'] == patch['applied_revision_id']]
    assert applied['parent_id'] == base['id'] and applied['definition'] == normalized and applied['definition_hash'] == patch['candidate_hash']
    assert applied['origin'] == 'authoring' and applied['authoring_patch_id'] == patch['id']
    assert any(row['kind'] == 'authoring.applied' and row['payload']['revision_ref'] == applied['public_id'] for row in events)
    saved, checkpoint_id = checkpoint_state(request['thread_ref'])
    assert saved['structured_response'] == proposal and saved['result'] == request['execution_result']
    assert any(row['kind'] == 'result' and row['payload'] == request['execution_result'] for row in items)
    finished = [row['payload'] for row in items if row['kind'] == 'checkpoint' and row['payload'].get('phase') in ('finished', 'recovered_finished')]
    assert finished and finished[-1]['checkpoint_id'] == checkpoint_id
    return {'request_ref': request_ref, 'intent': request['intent'], 'base_revision': base['revision'],
        'applied_revision': applied['revision'], 'raw_proposal': proposal, 'normalized_candidate': normalized,
        'candidate_hash': patch['candidate_hash'], 'model_calls': len(calls), 'calls': calls,
        'checkpoint_id': checkpoint_id, 'profile': request['profile'], 'sdk_versions': request['sdk_versions'],
        'received_events': len(items), 'trace_evidence': trace_evidence,
        'calculated_micro_usd': sum(row['actual_micro_usd'] for row in calls)}


def verify_run(db, native, run, fixture):
    task, = [row for row in native['tasks'] if row['id'] == run['task_id']]
    state = native['task_states'][task['public_id']]
    environment = state['environment']
    version, = [row for row in native['versions'] if row['id'] == task['studio_version_id']]
    compilation, = [row for row in native['compilations'] if row['id'] == version['compilation_id']]
    revision, = [row for row in native['revisions'] if row['id'] == compilation['revision_id']]
    assert run['status'] == 'verified' and run['execution_kind'] == 'real'
    facts, decision, manifest, control = run['facts'], run['result'], compilation['manifest'], run['workflow_control']
    choice_name, choice = recorded_choice(run)
    graph, roles = manifest['definition'], role_map(manifest['definition'])
    assert compilation['compiler_version'] == 'native-inventory-3' and graph == normalized_graph(graph)
    assert manifest['condition_registry_version'] == 'inventory-expressions@1'
    assert ReplenishmentDecision.model_validate(decision).model_dump() == decision
    assert decision['task_ref'] == task['public_id'] and decision['facts_hash'] == run['facts_hash'] == digest(facts)
    assert set(decision['evidence_refs']) == {task['public_id'], environment['public_id']}
    assert facts['goal_thread_ref'] == task['goal_thread_ref'] and facts['boundary'] == BOUNDARY
    asset = facts['workflow_asset']
    for key, value in {'version_ref': version['public_id'], 'compilation_ref': compilation['public_id'],
        'definition_ref': native['definition']['public_id'], 'draft_revision': revision['revision'],
        'definition_hash': manifest['definition_hash'], 'definition': graph,
        'compiler_version': 'native-inventory-3', 'publication_kind': version['publication_kind'],
        'ordered_node_ids': manifest['ordered_node_ids'], 'node_roles': roles}.items():
        assert asset[key] == value
    assert run['profile'] == manifest['model_profile'] and run['profile']['version'] == 'replenishment-nested-luna-1'
    assert control['cursor'] == control['entry_node_ref'] and control['case_kind'] == task['studio_case_kind']
    route = route_to_agent(graph, facts, control['cursor'], control['loop_context'])
    assert control['route'] == route and route['agent_ref']
    wait = next(node['config'] for node in graph['nodes'] if node['id'] == roles['wait'])
    assert type(control['timer_count']) is int and 0 <= control['timer_count'] <= wait['max_rechecks']
    park = run['park_receipt']
    assert park['run_ref'] == run['public_id'] and park['task_ref'] == task['public_id']
    assert park['node_ref'] == roles['wait'] and park['epoch'] == control['epoch'] + 1
    assert park['port'] == wait_port(park['goal_status'], park['timer_count'], wait['max_rechecks'])
    assert park['timer_count'] == control['timer_count'] and park['max_rechecks'] == wait['max_rechecks']
    selected = route['node_refs'] + [roles['action'], roles['verify'], roles['wait']]
    if park['port'] in ('done', 'exhausted'):
        selected.append(roles['end'])
    items, events, trace_evidence = received_trace(db, run['public_id'], run['thread_ref'], run=run, task=task)
    failures = [row['payload'] for row in items if row['kind'] in ('failure', 'model.error', 'tool.error')]
    assert all(row.get('code') == 'intentional_process_exit_after_native_commit' for row in failures), failures
    nodes = {node['id']: node for node in graph['nodes']}
    checkpoints = [row['payload'] for row in items if row['kind'] == 'checkpoint' and row['payload'].get('phase', '').startswith('workflow.node.')]
    assert [(row['node_ref'], row['phase']) for row in checkpoints] == [
        (ref, 'workflow.node.' + phase) for ref in selected for phase in ('start', 'end')]
    assert all(row['workflow_control'] == control and row['node_kind'] == nodes[row['node_ref']]['kind'] for row in checkpoints)
    ended = {row['node_ref']: row['output'] for row in checkpoints if row['phase'] == 'workflow.node.end'}
    branches = {choice['node_ref']: evaluate_condition(nodes[choice['node_ref']], facts) for choice in route['branches']}
    for ref, output in branches.items():
        assert ended[ref] == output
    assert ended[route['agent_ref']] == choice and ended[roles['wait']] == park
    calls = [row for row in native['calls'] if row['run_id'] == run['id']]
    inputs, outputs = verify_model(calls, items, run['profile'])
    inp, out = inputs[0], outputs[0]
    assert {tool['function']['name'] for tool in inp['tools']} == {choice_name}
    assert out['message']['tool_calls'] == [next(tool for tool in out['message']['tool_calls'] if tool['name'] == choice_name)]
    assert out['message']['tool_calls'][0]['args'] == choice
    starts = {row['payload']['sdk_run_id']: row['payload'] for row in items if row['kind'] == 'tool.start'}
    tool_ends = [row['payload'] for row in items if row['kind'] == 'tool.end']
    read_order = [nodes[ref]['config']['tool_key'] for ref in route['node_refs'] if nodes[ref]['kind'] == 'read']
    tool_start_names = [row['payload']['name'] for row in items if row['kind'] == 'tool.start']
    ended_ids = {row['sdk_run_id'] for row in tool_ends}
    orphaned = [row for ref, row in starts.items() if ref not in ended_ids]
    if failures:
        assert tool_start_names == read_order + ['apply_replenishment_decision', 'apply_replenishment_decision']
        assert len(orphaned) == 1 and orphaned[0]['name'] == 'apply_replenishment_decision'
        assert ast.literal_eval(orphaned[0]['arguments']) == {'decision': decision}
        assert len(tool_ends) == 3 and len(starts) == 4
    else:
        assert tool_start_names == read_order + ['apply_replenishment_decision']
        assert not orphaned and len(tool_ends) == len(starts) == 3
    observed = {}
    for end in tool_ends:
        start = starts[end['sdk_run_id']]
        content, args, name = tool_content(end), ast.literal_eval(start['arguments']), start['name']
        assert end['result']['name'] == name and end['result']['tool_call_id']
        if name.startswith('read_'):
            assert args == {}
            observed[name] = content
            ref, = [ref for ref in route['node_refs'] if nodes[ref]['kind'] == 'read' and nodes[ref]['config']['tool_key'] == name]
            assert ended[ref] == content
        else:
            assert args == {'decision': decision} and content == run['effect_receipt']
    assert observed == {
        'read_replenishment_inventory': {key: facts[key] for key in ('task_ref', 'environment_ref', 'inventory', 'purchase', 'arrivals', 'boundary')} | {'facts_hash': run['facts_hash']},
        'read_replenishment_policy': {'task_ref': task['public_id'], 'facts_hash': run['facts_hash'], 'policy': facts['policy'],
            'evidence_refs': [task['public_id'], environment['public_id']]}}
    loop_routes = {step['node_ref']: step for step in route['loop_steps']}
    selected_routes = dict(loop_routes, **branches)
    instruction = nodes[route['agent_ref']]['config']['instruction']
    user_inputs = [json.loads(message['content']) for batch in inp['messages'] for message in batch if message['role'] in ('human', 'user')]
    assert user_inputs == [{'business_instruction': instruction, 'evidence': observed,
        'selected_branches': selected_routes, 'workflow_control': control}]
    assert any(row['kind'] == 'decision' and row['payload'] == choice for row in items)
    receipt = run['effect_receipt']
    assert ended[roles['action']] == receipt and receipt['action'] == decision['action']
    assert receipt['facts_before_hash'] == run['facts_hash'] and receipt['facts_after_hash'] == digest(receipt['facts_after'])
    assert receipt['facts_after']['workflow_asset'] == asset and receipt['boundary'] == BOUNDARY
    assert any(row['kind'] == 'result' and row['payload'] == receipt for row in items)
    native_event, = [row for row in events if row['kind'] == 'replenishment.native_effect_recorded']
    assert native_event['payload']['receipt_hash'] == digest(receipt)
    verification = ended[roles['verify']]
    assert verification['goal_status'] == receipt['goal_status'] and verification['inventory'] == receipt['facts_after']['inventory']
    assert verification['stock_target_met'] == (receipt['facts_after']['inventory']['free'] >= int(task['target_qty'])
        and receipt['facts_after']['purchase']['outstanding_qty'] == 0)
    if roles['end'] in ended:
        assert ended[roles['end']] == verification
    if decision['action'] == 'order':
        assert int(decision['quantity']) == facts['inventory']['new_order_qty'] and decision['arrival_ref'] is None
        assert not facts['purchase']['id'] and int(decision['quantity']) * int(environment['unit_price_minor']) <= int(task['budget_minor'])
    elif decision['action'] == 'receive':
        arrival, = [row for row in facts['arrivals'] if row['arrival_ref'] == decision['arrival_ref']]
        assert arrival['status'] == 'pending' and arrival['quantity'] == decision['quantity']
        assert int(decision['quantity']) <= facts['purchase']['outstanding_qty']
    elif decision['action'] == 'complete':
        assert route['agent_ref'] == roles['complete_agent'] and facts['inventory']['free'] >= int(task['target_qty'])
        assert not facts['purchase']['outstanding_qty'] and not state['purchases']
    else:
        assert decision['action'] == 'fail' and route['agent_ref'] == roles['budget_fail_agent']
        assert evaluate_condition(nodes[roles['budget_condition']], facts)['port'] == 'exceeded' and not state['purchases']
    saved, checkpoint_id = checkpoint_state(run['thread_ref'], serializer=SERIALIZER)
    assert saved['structured_response'] == choice and saved['evidence'] == observed and saved['receipt'] == receipt
    assert saved['verification'] == verification and saved['control'] == park and saved['routes'] == dict(selected_routes, **{roles['wait']: park})
    completed, = [row['payload'] for row in items if row['kind'] == 'checkpoint' and row['payload'].get('phase') == 'workflow.completed']
    assert completed['checkpoint_id'] == checkpoint_id
    assert run['sdk_versions'] == source_versions()
    assert saved['loop_context'] == route['loop_context_after']
    assert saved['visits'] == dict(Counter(selected))
    loop_outputs = [row['output'] for row in checkpoints if row['phase'] == 'workflow.node.end' and row['node_kind'] == 'loop']
    assert loop_outputs == route['loop_steps']
    visited = Counter()
    for row in checkpoints:
        if row['phase'] == 'workflow.node.start':
            visited[row['node_ref']] += 1
        assert row['visit'] == visited[row['node_ref']]
    assert park['loop_frames'] == route['loop_context_after']['frames']

    if failures:
        assert completed['checkpoint_resumed'] and completed['model_calls_during_execution'] == 0
    return {'run_ref': run['public_id'], 'task_ref': task['public_id'], 'case_kind': task['studio_case_kind'],
        'version_ref': asset['version_ref'], 'draft_revision': asset['draft_revision'], 'definition_hash': asset['definition_hash'],
        'actual_node_order': selected, 'selected_branches': branches, 'business_instruction': instruction,
        'workflow_control': control, 'park_receipt': park, 'decision': decision, 'effect_receipt': receipt,
        'checkpoint_id': checkpoint_id, 'checkpoint_resumed': completed['checkpoint_resumed'],
        'model_calls': len(calls), 'calls': calls, 'sdk_versions': run['sdk_versions'], 'profile': run['profile'],
        'received_events': len(items), 'trace_evidence': trace_evidence, 'intentional_failures': failures,
        'interrupted_tool_callbacks': orphaned,
        'calculated_micro_usd': sum(row['actual_micro_usd'] for row in calls)}


def capture(phase, reference, fixture):
    assert re.fullmatch('[a-z-]{1,40}', phase)
    with database() as db:
        native = native_control(db, reference, fixture)
    path = DIRECTORY / (phase + '-snapshot.json')
    path.write_text(json.dumps({'phase': phase, 'captured_at': datetime.now(timezone.utc).isoformat(),
        'native': native}, ensure_ascii=False, indent=2, default=str) + '\n', encoding='utf-8')
    print(json.dumps({'captured': phase, **evidence(path)}))


def verify_observations(native):
    result = []
    for event in native['workflow_events']:
        if event['kind'] != 'replenishment.workflow.observation':
            continue
        payload = event['payload']
        task, = [row for row in native['tasks'] if row['public_id'] == payload['task_ref']]
        version, = [row for row in native['versions'] if row['id'] == task['studio_version_id']]
        graph = version['definition']['definition']
        route = route_to_agent(graph, payload['facts'], payload['route']['entry_node_ref'], payload['workflow_control']['loop_context'])
        assert route == payload['route'] and not route['agent_ref']
        assert payload['facts_hash'] == digest(payload['facts'])
        assert payload['loop_frames'] == route['loop_context_after']['frames']
        assert payload['model_calls_delta'] == 0
        assert payload['timer_count'] == payload['timer_count_before'] + int(payload['timer_accepted'])
        assert payload['port'] == wait_port('waiting', payload['timer_count'], payload['max_rechecks'])
        if payload['port'] == 'exhausted':
            assert payload['next_check_at'] is None and payload['state'] == 'exhausted'
        result.append({'event_ref': event['public_id'], 'task_ref': task['public_id'], 'payload': payload})
    return result


def verify_screens():
    result = []
    for path in sorted(DIRECTORY.glob('ui-*.json')):
        packet = read(path)
        phase = packet.get('phase')
        snapshot_path = DIRECTORY / (str(phase) + '-snapshot.json')
        if not snapshot_path.exists():
            continue
        snapshot = read(snapshot_path)['native']
        definition = snapshot['definition']
        head, = [row for row in snapshot['revisions'] if row['id'] == definition['current_revision_id']]
        assert packet['definition_ref'] == definition['public_id']
        assert packet['node_count'] == len(head['definition']['nodes']) == 15
        assert packet['url'].startswith('http://127.0.0.1:8069/') and 'Workflow Studio' in packet['text']
        if phase == 'nl-edit-rejected':
            assert '구조 검증 실패' in packet['text']
            assert any(patch['status'] == 'invalid' and patch['validation']['code'] == 'inventory_nested_cardinality'
                       for patch in snapshot['authoring_patches'])
        elif phase == 'published':
            assert packet.get('alerts', []) in ([], ['시험한 재고 Agent를 불변 버전으로 게시했습니다.'])
        else:
            assert not packet.get('alerts'), (phase, packet['alerts'])
        png = path.with_suffix('.png')
        assert png.read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
        text = packet['text']
        if phase in ('gui-complete', 'final', 'sufficient', 'published-final'):
            assert '목표 재고 확인 완료' in text and re.search(r'현재 재고\s*12개', text)
            task = max(snapshot['tasks'], key=lambda row: row['id'])
            assert task['status'] == 'succeeded'
            latest = max([run for run in snapshot['runs'] if run['task_id'] == task['id']], key=lambda row: row['id'])
            if latest['status'] == 'verified':
                roles = role_map(head['definition'])
                wanted = latest['workflow_control']['route']['node_refs'] + [roles['action'], roles['verify'], roles['wait'], roles['end']]
                visits = Counter(wanted)
                for node in packet['nodes']:
                    if node['ref'] in visits:
                        assert '실행됨' in node['status'], (phase, node)
                        if visits[node['ref']] > 1:
                            assert f"{visits[node['ref']]}회" in node['status']
                    else:
                        assert '미실행' in node['status'], (phase, node)
        elif phase == 'budget':
            assert '업무 목표 미달' in text and '허용액을 넘어 실행하지 않았습니다' in text
            task = max(snapshot['tasks'], key=lambda row: row['id'])
            assert task['reason'] == 'budget_exhausted' and not task['purchase_id']
        elif phase == 'exhausted':
            assert '상한에 도달' in text and re.search(r'4\s*/\s*4회', text) and '예약 없음' in text
            normal, = [task for task in snapshot['tasks'] if task['studio_trial'] and task['studio_case_kind'] == 'replenishment']
            assert normal['status'] == 'waiting' and normal['workflow_timer_count'] == 4
        elif phase == 'rollover-committed':
            inner = next(node for node in packet['nodes'] if node['ref'] == 'inner_loop')
            assert '2회' in inner['status']
        result.append({'phase': phase, 'json': evidence(path), 'png': evidence(png), 'snapshot': evidence(snapshot_path)})
    return result


def verify(fixture, reference, output):
    with database() as db:
        native = native_control(db, reference, fixture)
        assert native['definition']['create_uid'] == fixture['operator_uid']
        requests = [verify_request(db, native, row['public_id'], fixture) for row in native['authoring_requests']
                    if row['public_id'] != fixture['rejected_request_ref']]
        assert len(requests) == 2
        rejected = read(DIRECTORY / 'rejected-edit-verified.json')
        assert rejected['request_ref'] == fixture['rejected_request_ref'] and rejected['draft_changed'] is False
        assert rejected['sdk_versions'] == authoring_history_versions(fixture)
        assert rejected['validation']['code'] == 'inventory_nested_cardinality'
        runs = [verify_run(db, native, row, fixture) for row in native['runs']]
        observations = verify_observations(native)
        states = []
        for task in native['tasks']:
            state = native['task_states'][task['public_id']]
            if not task['studio_trial'] and int(task['initial_onhand']) >= int(task['target_qty']):
                assert task['status'] == 'succeeded' and task['reason'] == 'stock_target_verified'
                assert not state['purchases'] and not state['arrivals'] and not state['moves']
                assert task['completion_evidence']['inventory']['free'] == 12
                states.append({'task_ref': task['public_id'], 'case_kind': 'published_sufficient',
                    'status': 'succeeded', 'purchases': [], 'arrivals': [], 'native_moves': []})
            else:
                states.append(verify_native_state(state, fixture, published=not task['studio_trial']))
        trials = [task for task in native['tasks'] if task['studio_trial']]
        assert len(trials) == 3 and {task['studio_case_kind'] for task in trials} == {'replenishment', 'sufficient', 'over_budget'}
        assert len({task['environment_id'] for task in trials}) == 3
        published, = [version for version in native['versions'] if version['publication_kind'] == 'published_asset']
        assert {row['task_id'] for row in native['published_evaluations']} == {task['id'] for task in trials}
        compilation, = [row for row in native['compilations'] if row['id'] == published['compilation_id']]
        assert len({task['studio_version_id'] for task in trials}) == 1
        assert all(row['definition_hash'] == compilation['manifest']['definition_hash'] for row in runs)
        normal, = [task for task in trials if task['studio_case_kind'] == 'replenishment']
        normal_runs = [row for row in runs if row['task_ref'] == normal['public_id']]
        assert [row['decision']['action'] for row in normal_runs] == ['order', 'receive', 'receive']
        assert [row['decision']['quantity'] for row in normal_runs] == ['10', '6', '4']
        rollover, = [row for row in runs if row['workflow_control']['loop_context']['advance']]
        assert rollover['workflow_control']['timer_count'] == 3 and rollover['checkpoint_resumed']
        assert rollover['intentional_failures']
        assert normal_runs[1]['checkpoint_resumed'] and normal_runs[1]['intentional_failures']
        loops = role_map(published['definition']['definition'])['loop_refs']
        assert rollover['actual_node_order'][:3] == [loops[-1], loops[0], loops[-1]]
        assert normal['workflow_timer_count'] == 4 and normal['workflow_loop_frames'] == {ref: 2 for ref in loops}
        timers = [row['payload']['timer_count'] for row in observations if row['task_ref'] == normal['public_id'] and row['payload']['timer_accepted']]
        timers += [row['workflow_control']['timer_count'] for row in normal_runs if row['workflow_control']['loop_context']['advance']]
        assert sorted(timers) == [1, 2, 3, 4]
        assert native['free'] == 12
        gui_native = native_control(db, fixture['gui_definition_ref'], fixture)
        gui_runs = [verify_run(db, gui_native, row, fixture) for row in gui_native['runs']]
        assert len(gui_runs) == 1 and gui_runs[0]['decision']['action'] == 'complete'
        gui_states = [verify_native_state(gui_native['task_states'][task['public_id']], fixture) for task in gui_native['tasks']]
        assert len(gui_states) == 1
        revisions = {row['revision']: row['definition'] for row in native['revisions']}
        assert set(revisions) == {1, 2, 3, 4}
        created, gui, edited = revisions[2], revisions[3], revisions[4]
        assert created['layout'] == gui['layout'] == edited['layout']
        assert {node['id'] for node in created['nodes']} == {node['id'] for node in edited['nodes']}
        assert 'GUI-EXPRESSION-CONTINUE' in json.dumps(gui) and 'GUI-EXPRESSION-CONTINUE' in json.dumps(edited)
        assert 'NL-EXPRESSION-EDIT' in json.dumps(edited)
        assert role_map(created)['first_read'] != role_map(edited)['first_read']
    screens = verify_screens()
    assert {'gui-created', 'gui-complete', 'nl-created', 'gui-edited', 'nl-edited', 'ordered', 'rollover-committed',
            'partial', 'exhausted', 'final', 'sufficient', 'budget', 'published', 'published-ordered', 'published-final'} <= {row['phase'] for row in screens}
    all_runs = runs + gui_runs
    consume = read(DIRECTORY / 'consume.json')
    assert (consume['before'], consume['consumed'], consume['after']) == (12, 10, 2)
    result = {'passed': True, 'verified_at': datetime.now(timezone.utc).isoformat(), 'definition_ref': reference,
        'published_version_ref': published['public_id'], 'source_versions': source_versions(),
        'authoring_versions': authoring_versions(), 'authoring': requests, 'runs': all_runs,
        'states': states + gui_states, 'observations': observations, 'screens': screens,
        'consume': evidence(DIRECTORY / 'consume.json'), 'fixture': evidence(DIRECTORY / 'fixture.json'),
        'rejected_authoring': rejected,
        'authoring_source_history': {'before': authoring_history_versions(fixture), 'after': authoring_versions(),
            'before_file': evidence(DIRECTORY / 'authoring-before-edge-guidance.py'),
            'after_file': evidence(ROOT / 'dev/smb_os/inventory_authoring.py'),
            'only_system_edge_guidance_added': True},
        'model_calls': sum(row['model_calls'] for row in requests + all_runs) + len(rejected['calls']),
        'received_events': sum(row['received_events'] for row in requests + all_runs) + rejected['events'],
        'calculated_micro_usd': sum(row['calculated_micro_usd'] for row in requests + all_runs)
            + sum(call['actual_micro_usd'] for call in rejected['calls']), 'boundary': BOUNDARY}
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str) + '\n', encoding='utf-8')
    print(json.dumps({key: result[key] for key in ('passed', 'model_calls', 'received_events', 'calculated_micro_usd')} | evidence(output)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture')
    parser.add_argument('--definition-ref')
    parser.add_argument('--inspect-run')
    parser.add_argument('--inspect-request')
    parser.add_argument('--self-check', action='store_true')
    parser.add_argument('--output', type=Path, default=DIRECTORY / 'verification.json')
    args = parser.parse_args()
    if args.self_check:
        graph = normalized_graph(template())
        assert len(graph['nodes']) == 15 and len(graph['edges']) == 21
        graph['edges'][0]['to'] = 'end'
        try:
            normalized_graph(graph)
        except (AssertionError, KeyError, StopIteration):
            print('Verifier self-check passed; no DB or model call.')
            return
        raise AssertionError('Verifier accepted a bypassed loop')
    fixture = read(DIRECTORY / 'fixture.json')
    reference = args.definition_ref or fixture['definition_ref']
    if args.capture:
        capture(args.capture, reference, fixture)
    elif args.inspect_run or args.inspect_request:
        with database() as db:
            native = native_control(db, reference, fixture)
            if args.inspect_run:
                run, = [row for row in native['runs'] if row['public_id'] == args.inspect_run]
                result = verify_run(db, native, run, fixture)
            else:
                result = verify_request(db, native, args.inspect_request, fixture)
        path = DIRECTORY / ('verified-' + (args.inspect_run or args.inspect_request) + '.json')
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str) + '\n', encoding='utf-8')
        print(json.dumps({'passed': True, **evidence(path)}))
    else:
        verify(fixture, reference, args.output)


if __name__ == '__main__':
    main()
