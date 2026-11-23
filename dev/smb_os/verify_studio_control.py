"""Read-only evidence for typed inventory branches and durable bounded deferred waits.

No credentials are loaded and no model, mutation, arrival or native effect is invoked.
Only actually visited graph nodes are compared; timer-only observations are not Runs.
"""

import argparse
import ast
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from langgraph.checkpoint.postgres import PostgresSaver
import psycopg
from psycopg.rows import dict_row

from i3_worker import RUNTIME_DSN
from i4a_worker import source_versions as authoring_versions
from inventory_authoring import InventoryGraphProposal
from replenishment_schema import ReplenishmentDecision, recorded_choice
from replenishment_worker import SERIALIZER, source_versions
from verify_replenishment import BOUNDARY, ROOT, database, digest, evidence, read, tool_content
from verify_studio_authoring import native_authoring

sys.path.insert(0, str(ROOT / 'custom_addons/agentic_smb_replenishment'))
from inventory_control_contract import evaluate_predicate, role_map, route_to_agent, wait_port

DIRECTORY = ROOT / '.local/smb-os/studio-control'
PHASES = ('gui-created', 'nl-created', 'gui-edited', 'nl-edited', 'trial-ordered', 'exhausted',
          'partial', 'final', 'sufficient', 'budget', 'published', 'consumed', 'published-ordered', 'published-final')
CASE_KINDS = {'replenishment', 'sufficient', 'over_budget'}
DIAGNOSTIC_GUI_RUN = 'fb89e2f6-e9b1-42b8-818e-3517613e4368'


def native_control(db, definition_ref, fixture):
    result = native_authoring(db, definition_ref, fixture)
    result['workflow_events'] = db.execute('SELECT e.* FROM smb_control_event e JOIN smb_replenishment_task t '
        'ON t.id=e.workflow_task_id WHERE t.studio_definition_id=%s ORDER BY e.id', [result['definition']['id']]).fetchall()
    result['published_evaluations'] = db.execute('SELECT rel.* FROM smb_control_version_evaluation_rel rel '
        'JOIN smb_agent_version v ON v.id=rel.version_id JOIN smb_agent_compilation c ON c.id=v.compilation_id '
        'JOIN smb_agent_draft_revision r ON r.id=c.revision_id WHERE r.definition_id=%s ORDER BY rel.task_id',
        [result['definition']['id']]).fetchall()
    return result


def capture(phase, definition_ref, fixture):
    assert phase in PHASES + ('gui-complete',)
    with database() as db:
        native = native_control(db, definition_ref, fixture)
    path = DIRECTORY / (phase + '-snapshot.json')
    packet = {'phase': phase, 'captured_at': datetime.now(timezone.utc).isoformat(), 'native': native}
    path.write_text(json.dumps(packet, ensure_ascii=False, indent=2, default=str) + '\n', encoding='utf-8')
    print(json.dumps({'captured': phase, 'definition_ref': definition_ref, **evidence(path)}))


def normalized_graph(graph):
    """Project raw complete proposals by semantic roles, independently of the ORM compiler."""
    assert graph['schema_version'] == 4 and graph['workflow_type'] == 'inventory_replenishment'
    assert len(graph['nodes']) == 13 and len(graph['edges']) == 17
    nodes = {node['id']: node for node in graph['nodes']}
    assert len(nodes) == 13 and set(graph['layout']) == set(nodes)
    roles = role_map(graph)
    order = ['start', 'first_read', 'second_read', 'stock_condition', 'budget_condition', 'delivery_condition',
             'execute_agent', 'complete_agent', 'budget_fail_agent', 'action', 'verify', 'wait', 'end']
    wanted = [(roles['start'], 'next', roles['first_read']), (roles['first_read'], 'success', roles['second_read']),
        (roles['second_read'], 'success', roles['stock_condition']),
        (roles['stock_condition'], 'shortage', roles['budget_condition']),
        (roles['stock_condition'], 'sufficient', roles['complete_agent']),
        (roles['budget_condition'], 'within', roles['delivery_condition']),
        (roles['budget_condition'], 'exceeded', roles['budget_fail_agent']),
        (roles['delivery_condition'], 'waiting', roles['wait']), (roles['delivery_condition'], 'ready', roles['execute_agent']),
        *[(roles[agent], 'proposed', roles['action']) for agent in ('execute_agent', 'complete_agent', 'budget_fail_agent')],
        (roles['action'], 'result', roles['verify']), (roles['verify'], 'checked', roles['wait']),
        (roles['wait'], 'done', roles['end']), (roles['wait'], 'recheck', roles['first_read']),
        (roles['wait'], 'exhausted', roles['end'])]
    assert {(edge['from'], edge['port'], edge['to']) for edge in graph['edges']} == set(wanted)
    result = dict(graph, nodes=[nodes[roles[key]] for key in order],
        edges=[{'from': source, 'port': port, 'to': target} for source, port, target in wanted],
        layout={key: graph['layout'][key] for key in sorted(nodes)})
    wait = nodes[roles['wait']]['config']
    assert type(wait['interval_seconds']) is int and 5 <= wait['interval_seconds'] <= 3600
    assert type(wait['max_rechecks']) is int and 1 <= wait['max_rechecks'] <= 12
    return result


def received_trace(db, reference, thread_ref, *, request=None, run=None, task=None):
    directory = ROOT / '.local/smb-os/studio-authoring/traces' if request else ROOT / '.local/smb-os/studio/traces'
    path = directory / (reference + '.jsonl')
    local = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
    raw_items = [row for row in local if 'kind' in row]
    canonical = {}
    replayed = []
    for item in raw_items:
        previous = canonical.get(item['event_key'])
        if previous is not None:
            assert previous == item, 'An event key was replayed with changed trace content'
            replayed.append(item['event_key'])
        else:
            canonical[item['event_key']] = item
    items = list(canonical.values())
    acks = [row for row in local if 'ack' in row]
    acknowledged = {row['ack']: row['event_ref'] for row in acks}
    assert len(items) == len({item['event_key'] for item in items})
    assert set(acknowledged) == {item['event_key'] for item in items}
    assert all(len({row['event_ref'] for row in acks if row['ack'] == key}) == 1 for key in acknowledged)
    field, record = ('authoring_request_id', request) if request else ('replenishment_run_id', run)
    events = db.execute('SELECT * FROM smb_control_event WHERE ' + field + '=%s ORDER BY id', [record['id']]).fetchall()
    received = {row['public_id']: row for row in events}
    for item in items:
        event = received[acknowledged[item['event_key']]]
        expected = dict(item['payload'], run_ref=reference, thread_ref=thread_ref)
        if request:
            expected.update(authoring_ref=reference, definition_ref=request['_definition_ref'], base_ref=request['_base_ref'])
            prefix = 'authoring.'
        else:
            asset, control = run['facts']['workflow_asset'], run['workflow_control']
            expected.update(task_ref=task['public_id'], goal_thread_ref=task['goal_thread_ref'], facts_hash=run['facts_hash'],
                workflow_version_ref=asset['version_ref'], workflow_compilation_ref=asset['compilation_ref'],
                workflow_definition_ref=asset['definition_ref'], workflow_definition_hash=asset['definition_hash'],
                workflow_draft_revision=asset['draft_revision'], workflow_cursor=control['cursor'],
                workflow_epoch=control['epoch'], workflow_timer_count=control['timer_count'])
            prefix = 'replenishment.agent.'
        assert item['run_ref'] == reference and event['kind'] == prefix + item['kind']
        assert event['request_id'] and event['payload'] == expected, 'Received payload differs from acknowledged local event'
    trace_kinds = {'model.input', 'model.output', 'model.error', 'tool.start', 'tool.end', 'tool.error',
                   'decision', 'result', 'failure', 'checkpoint'}
    assert {row['public_id'] for row in events if row['kind'] in {prefix + kind for kind in trace_kinds}} == set(acknowledged.values())
    return items, events, dict(evidence(path), raw_item_count=len(raw_items),
        unique_received_event_count=len(items), identical_idempotent_replays=replayed)


def verify_model(calls, items, profile, *, authoring=False):
    inputs = [row['payload'] for row in items if row['kind'] == 'model.input']
    outputs = [row['payload'] for row in items if row['kind'] == 'model.output']
    assert 1 <= len(calls) == len(inputs) == len(outputs) <= (4 if authoring else 1)
    for call in calls:
        inp, = [row for row in inputs if row['call_ref'] == call['public_id']]
        out, = [row for row in outputs if row['call_ref'] == call['public_id']]
        assert call['status'] == 'settled' and not call['overrun']
        assert inp['sdk_run_id'] == out['sdk_run_id'] and inp['model'] == out['model'] == profile['model']
        response = call['provider_response_id'] if authoring else call['response_id']
        assert (out['response_id'], out['input_tokens'], out['output_tokens']) == (response, call['input_tokens'], call['output_tokens'])
        assert response.startswith('resp_') and 'unit' not in response and 'stub' not in response
        assert call['input_tokens'] <= profile['max_input_tokens'] and call['output_tokens'] <= profile['max_output_tokens']
        cost = (call['input_tokens'] * profile['input_micro_usd_per_10_tokens'] + call['output_tokens'] * profile['output_micro_usd_per_10_tokens'] + 9) // 10
        assert call['actual_micro_usd'] == cost <= call['reserved_micro_usd'] and out['elapsed_ms'] >= 0
    if authoring:
        assert sum(row['input_tokens'] + row['output_tokens'] for row in calls) <= 84000
        assert sum(row['actual_micro_usd'] for row in calls) <= 16400
        assert all((row['reserved_tokens'], row['reserved_micro_usd']) == (21000, 4100) for row in calls)
    return inputs, outputs


def checkpoint_state(thread_ref, *, serializer=None):
    with psycopg.connect(RUNTIME_DSN, autocommit=True, prepare_threshold=0, row_factory=dict_row) as runtime:
        runtime.execute('SET default_transaction_read_only=on')
        saver = PostgresSaver(runtime, serde=serializer) if serializer else PostgresSaver(runtime)
        checkpoint = saver.get_tuple({'configurable': {'thread_id': thread_ref}})
    assert checkpoint and not checkpoint.checkpoint.get('pending_sends')
    assert not checkpoint.checkpoint['channel_values'].get('__pregel_tasks')
    return checkpoint.checkpoint['channel_values'], checkpoint.config['configurable']['checkpoint_id']


def verify_request(db, native, request_ref, fixture):
    request, = [row for row in native['authoring_requests'] if row['public_id'] == request_ref]
    base, = [row for row in native['revisions'] if row['id'] == request['base_revision_id']]
    assert request['status'] == 'succeeded' and request['finished_at'] and request['execution_kind'] == 'real'
    assert request['mode'] == 'apply_within_scope' and request['proposal_kind'] == 'inventory_graph'
    assert request['owner_id'] == fixture['operator_uid'] and request['worker_id'] == request['designated_worker_id'] == fixture['worker_uid']
    assert request['studio_environment_id'] == fixture['environment_id']
    assert request['profile']['version'] == 'inventory-authoring-luna-2'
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
            assert not content['publication_allowed'] and content['max_input_bytes'] == 40000
            assert content['allowed_schema_versions'] == [3, 4] and content['compiler_versions']['4'] == 'native-inventory-2'
            assert content['control_template']['schema_version'] == 4
        observed[message['name']] = content
    proposal, = [tool['args'] for out in outputs for tool in out['message']['tool_calls'] if tool['name'] == 'InventoryGraphProposal']
    assert InventoryGraphProposal.model_validate(proposal).model_dump(by_alias=True) == proposal
    assert proposal['outcome'] == 'ready' and proposal['definition']['schema_version'] == 4
    assert any(row['kind'] == 'decision' and row['payload'] == proposal for row in items)
    patch, = [row for row in native['authoring_patches'] if row['request_id'] == request['id']]
    assert patch['proposal_kind'] == 'inventory_graph' and not patch['operations']
    assert patch['proposal_outcome'] == 'ready' and patch['proposed_definition'] == proposal['definition']
    normalized = normalized_graph(proposal['definition'])
    assert patch['candidate'] == normalized and patch['candidate_hash'] == digest(normalized)
    validation = patch['validation']
    assert validation['passed'] and validation['compiler_version'] == 'native-inventory-2'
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
    assert compilation['compiler_version'] == 'native-inventory-2' and graph == normalized_graph(graph)
    assert manifest['condition_registry_version'] == 'inventory-conditions@1'
    assert ReplenishmentDecision.model_validate(decision).model_dump() == decision
    assert decision['task_ref'] == task['public_id'] and decision['facts_hash'] == run['facts_hash'] == digest(facts)
    assert set(decision['evidence_refs']) == {task['public_id'], environment['public_id']}
    assert facts['goal_thread_ref'] == task['goal_thread_ref'] and facts['boundary'] == BOUNDARY
    asset = facts['workflow_asset']
    for key, value in {'version_ref': version['public_id'], 'compilation_ref': compilation['public_id'],
        'definition_ref': native['definition']['public_id'], 'draft_revision': revision['revision'],
        'definition_hash': manifest['definition_hash'], 'definition': graph,
        'compiler_version': 'native-inventory-2', 'publication_kind': version['publication_kind'],
        'ordered_node_ids': manifest['ordered_node_ids'], 'node_roles': roles}.items():
        assert asset[key] == value
    assert run['profile'] == manifest['model_profile'] and run['profile']['version'] == 'replenishment-conditional-luna-1'
    assert control['cursor'] == control['entry_node_ref'] and control['case_kind'] == task['studio_case_kind']
    route = route_to_agent(graph, facts, control['cursor'])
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
    branches = {choice['node_ref']: evaluate_predicate(choice['predicate'], facts) for choice in route['branches']}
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
    instruction = nodes[route['agent_ref']]['config']['instruction']
    user_inputs = [json.loads(message['content']) for batch in inp['messages'] for message in batch if message['role'] in ('human', 'user')]
    assert user_inputs == [{'business_instruction': instruction, 'evidence': observed,
        'selected_branches': branches, 'workflow_control': control}]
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
        assert evaluate_predicate('purchase_budget', facts)['port'] == 'exceeded' and not state['purchases']
    saved, checkpoint_id = checkpoint_state(run['thread_ref'], serializer=SERIALIZER)
    assert saved['structured_response'] == choice and saved['evidence'] == observed and saved['receipt'] == receipt
    assert saved['verification'] == verification and saved['control'] == park and saved['routes'] == dict(branches, **{roles['wait']: park})
    completed, = [row['payload'] for row in items if row['kind'] == 'checkpoint' and row['payload'].get('phase') == 'workflow.completed']
    assert completed['checkpoint_id'] == checkpoint_id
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


def verify_observations(native):
    observations = [row for row in native['workflow_events'] if row['kind'] == 'replenishment.workflow.observation']
    result = []
    by_task = {}
    for event in observations:
        task, = [row for row in native['tasks'] if row['id'] == event['workflow_task_id']]
        version, = [row for row in native['versions'] if row['id'] == task['studio_version_id']]
        graph = version['definition']['definition']
        roles = role_map(graph)
        wait = next(node['config'] for node in graph['nodes'] if node['id'] == roles['wait'])
        payload = event['payload']
        assert payload['task_ref'] == task['public_id'] and payload['version_ref'] == version['public_id']
        assert payload['goal_thread_ref'] == task['goal_thread_ref'] and payload['definition_ref'] == native['definition']['public_id']
        assert payload['facts_hash'] == digest(payload['facts']) and payload['model_calls_delta'] == 0
        expected = route_to_agent(graph, payload['facts'], payload['route']['entry_node_ref'])
        assert expected == payload['route'] and expected['agent_ref'] is None and expected['wait_node_ref'] == roles['wait']
        before = by_task.get(task['id'], 0)
        assert payload['timer_count_before'] == before
        assert payload['timer_count'] == before + int(payload['timer_accepted']) <= wait['max_rechecks']
        assert payload['max_rechecks'] == wait['max_rechecks']
        assert payload['port'] == wait_port('waiting', payload['timer_count'], wait['max_rechecks'])
        if payload['port'] == 'exhausted':
            assert payload['state'] == 'exhausted' and payload['next_check_at'] is None
        prior_runs = [run for run in native['runs'] if run['task_id'] == task['id'] and run['started_at'] <= event['observed_at']]
        assert payload['run_count'] == len(prior_runs)
        prior_ids = {run['id'] for run in prior_runs}
        assert payload['call_count'] == len([call for call in native['calls'] if call['run_id'] in prior_ids])
        by_task[task['id']] = payload['timer_count']
        result.append({'event_ref': event['public_id'], 'task_ref': task['public_id'], 'payload': payload})
    return result


def diagnose_initial_gui_run(db, native, fixture):
    """Preserve the specific observed failure; it never counts as accepted control execution."""
    run, = [row for row in native['runs'] if row['public_id'] == DIAGNOSTIC_GUI_RUN]
    task, = [row for row in native['tasks'] if row['id'] == run['task_id']]
    assert task['studio_case_kind'] == 'sufficient' and task['status'] == 'succeeded'
    assert run['status'] == 'verified' and run['execution_kind'] == 'real' and run['result']['action'] == 'complete'
    assert not native['task_states'][task['public_id']]['purchases']
    items, _events, trace_evidence = received_trace(db, run['public_id'], run['thread_ref'], run=run, task=task)
    calls = [row for row in native['calls'] if row['run_id'] == run['id']]
    inputs, _outputs = verify_model(calls, items, run['profile'])
    human, = [json.loads(message['content']) for batch in inputs[0]['messages'] for message in batch if message['role'] in ('human', 'user')]
    assert human['selected_branches'] == {} and human['workflow_control'] == run['workflow_control']
    assert run['workflow_control']['route']['branches'][0]['port'] == 'sufficient'
    branch_end, = [row['payload'] for row in items if row['kind'] == 'checkpoint'
        and row['payload'].get('phase') == 'workflow.node.end' and row['payload'].get('node_kind') == 'condition']
    assert branch_end['output'] == evaluate_predicate('stock_shortage', run['facts'])
    saved, checkpoint_id = checkpoint_state(run['thread_ref'], serializer=SERIALIZER)
    roles = role_map(run['facts']['workflow_asset']['definition'])
    assert saved['routes'] == {roles['wait']: run['park_receipt']}
    assert saved['structured_response'] == recorded_choice(run)[1] and saved['receipt'] == run['effect_receipt']
    return {'run_ref': run['public_id'], 'task_ref': task['public_id'], 'classification': 'diagnostic_failed_branch_input_contract',
        'accepted_for_control_verification': False, 'business_result': 'native stock12 verified; no purchase',
        'cause': 'LangGraph node input inferred the base InventoryWorkflowState and omitted routes/control; explicit ControlledInventoryState input_schema fixes projection',
        'actual_model_selected_branches': human['selected_branches'], 'actual_checkpoint_routes': saved['routes'],
        'selected_branch_end_output': branch_end['output'], 'sdk_versions': run['sdk_versions'],
        'checkpoint_id': checkpoint_id, 'trace_evidence': trace_evidence, 'model_calls': len(calls),
        'received_events': len(items), 'calculated_micro_usd': sum(row['actual_micro_usd'] for row in calls)}


def verify_native_state(state, fixture, *, published=False):
    task, environment = state['task'], state['environment']
    case = fixture['cases'][task['studio_case_kind']]
    assert task['company_id'] == environment['company_id'] == fixture['company_id'] != 1
    assert task['store_id'] == environment['store_id'] == fixture['store_id']
    assert task['owner_id'] == environment['owner_id'] == fixture['operator_uid']
    assert environment['public_id'] == case['environment_ref'] and environment['studio_worker_id'] == fixture['worker_uid']
    assert task['target_qty'] == '12' and task['budget_minor'] == '20000' and not task['active_run_id']
    assert not state['invoice_line_count'] and not state['outgoing_or_email_message_count']
    expected = 'failed' if task['studio_case_kind'] == 'over_budget' else 'succeeded'
    assert task['status'] == expected
    if expected == 'failed':
        assert task['reason'] == 'budget_exhausted' and not task['purchase_id'] and not state['purchases']
    else:
        assert task['reason'] == 'stock_target_verified'
        evidence_facts = task['completion_evidence']
        assert evidence_facts['inventory']['free'] == 12 and evidence_facts['purchase']['outstanding_qty'] == 0
    if task['studio_case_kind'] == 'sufficient':
        assert not state['purchases'] and not state['arrivals'] and not state['moves']
    elif task['studio_case_kind'] == 'replenishment':
        assert len(state['purchases']) == len(state['lines']) == 1
        purchase, line = state['purchases'][0], state['lines'][0]
        assert purchase['state'] == 'purchase' and purchase['partner_id'] == fixture['supplier_id']
        assert int(purchase['amount_total']) == 10000 <= int(task['budget_minor'])
        assert line['product_id'] == case['product_id'] and int(line['product_qty']) == int(line['qty_received']) == 10
        assert int(line['price_unit']) == int(case['unit_price_minor']) == 1000
        expected_arrivals = [10] if published else [6, 4]
        assert [int(row['quantity']) for row in state['arrivals']] == expected_arrivals
        assert all(row['status'] == 'received' and row['received_at'] for row in state['arrivals'])
        assert all(row['state'] == 'done' and row['date_done'] for row in state['pickings'])
        assert all(row['state'] == 'done' and row['company_id'] == fixture['company_id']
            and row['product_id'] == case['product_id'] and row['location_dest_id'] == fixture['stock_location_id'] for row in state['moves'])
        assert sum(int(row['quantity']) for row in state['moves']) == 10
    return {'task_ref': task['public_id'], 'case_kind': task['studio_case_kind'], 'status': task['status'],
        'reason': task['reason'], 'environment_ref': environment['public_id'], 'timer_count': task['workflow_timer_count'],
        'wait_state': task['workflow_wait_state'], 'purchases': state['purchases'], 'arrivals': state['arrivals'],
        'native_moves': state['moves'], 'completion_evidence': task['completion_evidence']}


def verify_terminal_node_badges(text, snapshot, phase):
    """Read the actual visible node footers and compare them with the final selected Run."""
    if phase not in ('gui-complete', 'sufficient', 'budget', 'final', 'published-final'):
        return None
    wanted_case = {'sufficient': 'sufficient', 'budget': 'over_budget'}.get(phase, 'replenishment')
    if phase == 'gui-complete':
        wanted_case = 'sufficient'
    tasks = [task for task in snapshot['tasks'] if task['studio_case_kind'] == wanted_case
        and task['studio_trial'] == (phase != 'published-final')]
    task = tasks[-1]
    assert task['status'] in ('succeeded', 'failed')
    run = [row for row in snapshot['runs'] if row['task_id'] == task['id']][-1]
    graph = run['facts']['workflow_asset']['definition']
    roles = role_map(graph)
    selected = run['workflow_control']['route']['node_refs'] + [roles['action'], roles['verify'], roles['wait'], roles['end']]
    labels = {roles['start']: '시작', roles['read_inventory']: '재고 조회', roles['read_policy']: '운영 기준 조회',
        roles['stock_condition']: '재고 조건', roles['budget_condition']: '발주 예산 조건', roles['delivery_condition']: '도착 조건',
        roles['execute_agent']: '발주·입고 판단', roles['complete_agent']: '목표 달성 판단', roles['budget_fail_agent']: '예산 초과 판단',
        roles['action']: '재고 처리', roles['verify']: '결과 확인', roles['wait']: '대기·재확인', roles['end']: '종료'}
    canvas = text.split('13개 노드\n연결 검사', 1)[1].split('빈 공간을 끌어 이동', 1)[0]
    locations = sorted((canvas.index(label + '\n\n'), ref) for ref, label in labels.items())
    states = {}
    for index, (start, ref) in enumerate(locations):
        stop = locations[index + 1][0] if index + 1 < len(locations) else len(canvas)
        block = canvas[start:stop].splitlines()
        badges = [line for line in block if line in ('실행됨', '미실행', '서버 확인', '재확인·도착 대기', '실행 중')]
        assert len(badges) == 1, 'Missing or ambiguous actual canvas state for ' + ref
        expected = '실행됨' if ref in selected else '미실행'
        assert badges[0] == expected, 'Canvas badge differs from actual selected branch for ' + ref
        states[ref] = badges[0]
    assert len(states) == 13 and len(selected) < 13
    return {'task_ref': task['public_id'], 'run_ref': run['public_id'], 'visible_node_states': states,
        'actual_selected_nodes': selected}


def verify_screens():
    results = []
    for path in sorted(DIRECTORY.glob('ui-*.json')):
        if path.stem in ('ui-functional-confirm', 'ui-gui-created', 'ui-gui-first-complete'):
            continue
        packet = read(path)
        phase = packet['phase']
        if phase not in PHASES and phase != 'gui-complete':
            continue
        png = path.with_suffix('.png')
        assert png.exists() and png.read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
        snapshot_path = DIRECTORY / (phase + '-snapshot.json')
        assert snapshot_path.exists(), 'Missing contemporaneous DB snapshot for ' + phase
        snapshot = read(snapshot_path)['native']
        definition = snapshot['definition']
        head, = [row for row in snapshot['revisions'] if row['id'] == definition['current_revision_id']]
        graph = head['definition']
        text = packet['text']
        assert packet['url'].startswith('http://127.0.0.1:8069/') and 'Workflow Studio' in text
        assert packet['definition_ref'] == definition['public_id'] and packet['node_count'] == len(graph['nodes']) == 13
        if 'current_revision' in packet:
            assert packet['current_revision'] == head['revision']
        assert definition['name'] in text and ('13개 노드' in text or '13' in text)
        assert '재고' in text and '허용액' in text and '도착' in text and '재확인' in text
        inputs = {row['label']: row['value'] for row in packet.get('inputs', [])}
        assert inputs.get('저장한 워크플로', definition['public_id']) == definition['public_id']
        start = next(node['config'] for node in graph['nodes'] if node['kind'] == 'start')
        wait = next(node['config'] for node in graph['nodes'] if node['kind'] == 'wait')
        assert f"목표 {start['target_qty']}개 · 한도 {int(start['budget_minor']):,}원" in text
        assert f"{wait['interval_seconds']}초 간격 · 자동 재확인 최대 {wait['max_rechecks']}회" in text
        for node in graph['nodes']:
            if node['kind'] == 'agent':
                assert node['config']['instruction'] in text, 'Saved Agent instruction missing from canvas screen'
        if phase == 'exhausted':
            assert '3 / 3회' in text and ('상한' in text or '대기' in text)
            normal, = [task for task in snapshot['tasks'] if task['studio_trial'] and task['studio_case_kind'] == 'replenishment']
            assert normal['status'] == 'waiting' and normal['workflow_wait_state'] == 'exhausted'
            assert not normal['completed_at']
        elif phase == 'partial':
            assert '8개' in text and ('대기' in text or '진행' in text)
        elif phase in ('final', 'published-final', 'sufficient', 'gui-complete'):
            assert '목표 재고 확인 완료' in text and '12개' in text
        elif phase == 'budget':
            assert '업무 목표 미달' in text and '필요한 발주가 허용액을 넘어 실행하지 않았습니다.' in text
            assert '2개' in text and '0개' in text
        badges = verify_terminal_node_badges(text, snapshot, phase)
        results.append({'phase': phase, 'definition_ref': definition['public_id'], 'revision': head['revision'],
            'identity_basis': 'browser definition/revision capture plus contemporaneous saved graph, visible name, exact Agent instructions, target, budget and bounded wait',
            'terminal_branch_badges': badges,
            'json': evidence(path), 'png': evidence(png), 'snapshot': evidence(snapshot_path)})
    return results


def verify_authoring_continuity(native, requests):
    created = read(DIRECTORY / 'nl-created-snapshot.json')['native']
    gui = read(DIRECTORY / 'gui-edited-snapshot.json')['native']
    edited = read(DIRECTORY / 'nl-edited-snapshot.json')['native']
    heads = []
    for snapshot in (created, gui, edited):
        assert snapshot['definition']['public_id'] == native['definition']['public_id']
        heads.append(next(row for row in snapshot['revisions'] if row['id'] == snapshot['definition']['current_revision_id']))
    first, manual, last = heads
    assert [row['revision'] for row in heads] == [2, 3, 4]
    assert first['definition'] == requests[0]['normalized_candidate'] and first['definition_hash'] == requests[0]['candidate_hash']
    assert last['definition'] == requests[1]['normalized_candidate'] and last['definition_hash'] == requests[1]['candidate_hash']
    assert manual['parent_id'] == first['id'] and last['parent_id'] == manual['id']
    edit_request, = [row for row in native['authoring_requests'] if row['intent'] == 'edit']
    assert edit_request['base_revision_id'] == manual['id']
    first_roles, last_roles = role_map(first['definition']), role_map(last['definition'])
    first_tool = next(node['config']['tool_key'] for node in first['definition']['nodes'] if node['id'] == first_roles['first_read'])
    last_tool = next(node['config']['tool_key'] for node in last['definition']['nodes'] if node['id'] == last_roles['first_read'])
    assert {first_tool, last_tool} == {'read_replenishment_inventory', 'read_replenishment_policy'}
    assert first_tool != last_tool
    assert manual['definition']['layout'] == last['definition']['layout'], 'NL modification discarded GUI layout'
    instructions = [node['config']['instruction'] for node in last['definition']['nodes'] if node['kind'] == 'agent']
    assert all('NL-CONTROL-CREATE-20261107' in text and 'NL-CONTROL-EDIT-20261107' in text for text in instructions)
    assert any('GUI-CONTROL-CONTINUE-20261107' in text for text in instructions)
    return {'definition_ref': native['definition']['public_id'], 'create_revision': 2, 'gui_revision': 3,
        'edit_revision': 4, 'same_revision_history': True, 'gui_layout_preserved': True,
        'created_first_read': first_tool, 'edited_first_read': last_tool,
        'edit_instruction': edit_request['request_text']}


def verify_all(fixture, definition_ref, output):
    with database() as db:
        native = native_control(db, definition_ref, fixture)
        definition = native['definition']
        published, = [row for row in native['versions'] if row['id'] == definition['published_version_id']]
        assert published['publication_kind'] == 'published_asset'
        compilation, = [row for row in native['compilations'] if row['id'] == published['compilation_id']]
        assert compilation['compiler_version'] == 'native-inventory-2'
        assert published['definition']['definition'] == normalized_graph(published['definition']['definition'])
        selected = {row['task_id'] for row in native['published_evaluations'] if row['version_id'] == published['id']}
        trials = [task for task in native['tasks'] if task['id'] in selected]
        assert len(trials) == 3 and {task['studio_case_kind'] for task in trials} == CASE_KINDS
        assert len({task['studio_version_id'] for task in trials}) == 1 and len({task['environment_id'] for task in trials}) == 3
        assert all(task['studio_trial'] for task in trials)
        executions = [task for task in native['tasks'] if not task['studio_trial']]
        assert len(executions) == 1 and executions[0]['studio_version_id'] == published['id']
        assert len(native['tasks']) == 4 and len(native['runs']) == len(native['calls']) == 7
        requests = [verify_request(db, native, row['public_id'], fixture) for row in native['authoring_requests']]
        assert len(requests) == 2 and [row['intent'] for row in requests] == ['create', 'edit']
        continuity = verify_authoring_continuity(native, requests)
        runs = [verify_run(db, native, row, fixture) for row in native['runs']]
        observations = verify_observations(native)
        states = [verify_native_state(native['task_states'][task['public_id']], fixture, published=not task['studio_trial'])
                  for task in native['tasks']]
        normal, = [task for task in trials if task['studio_case_kind'] == 'replenishment']
        normal_runs = [row for row in runs if row['task_ref'] == normal['public_id']]
        assert [row['decision']['action'] for row in normal_runs] == ['order', 'receive', 'receive']
        assert [row['decision']['quantity'] for row in normal_runs] == ['10', '6', '4']
        normal_timers = [row for row in observations if row['task_ref'] == normal['public_id'] and row['payload']['timer_accepted']]
        assert [row['payload']['timer_count'] for row in normal_timers] == [1, 2, 3]
        assert normal_timers[-1]['payload']['port'] == 'exhausted'
        assert normal_runs[1]['workflow_control']['timer_count'] == 3
        assert any(row['intentional_failures'] and row['checkpoint_resumed'] for row in normal_runs)
        # Published execution must keep the tested normalized graph and fixed wait limits.
        pub_runs = [row for row in runs if row['task_ref'] == executions[0]['public_id']]
        assert [row['decision']['action'] for row in pub_runs] == ['order', 'receive']
        assert all(row['definition_hash'] == published['definition']['definition_hash'] for row in pub_runs)
        assert native['free'] == native['onhand'] == 12
        gui = None
        if fixture.get('gui_definition_ref'):
            gui_native = native_control(db, fixture['gui_definition_ref'], fixture)
            assert len(gui_native['tasks']) == len(gui_native['runs']) == len(gui_native['calls']) == 2
            task = gui_native['tasks'][-1]
            assert task['studio_case_kind'] == 'sufficient' and not gui_native['authoring_requests']
            gui = {'definition_ref': fixture['gui_definition_ref'],
                'diagnostic': diagnose_initial_gui_run(db, gui_native, fixture),
                'run': verify_run(db, gui_native, gui_native['runs'][-1], fixture),
                'task': verify_native_state(gui_native['task_states'][task['public_id']], fixture)}
    consume_path = DIRECTORY / 'consume.json'
    consume = read(consume_path)
    assert consume['before'] == 12 and consume['consumed'] == 10 and consume['after'] == 2
    assert consume['environment_ref'] == fixture['environment_ref'] and consume['product_id'] == fixture['product_id']
    assert consume['candidate_task_ref'] == normal['public_id'] and not consume['external_supplier_contacted'] and not consume['real_payment']
    assert consume['native_move_ids'] and len(consume['native_move_ids']) == len(set(consume['native_move_ids']))
    with database() as db:
        consume_moves = db.execute('SELECT m.id,m.company_id,m.product_id,m.state,m.quantity,m.location_id,m.location_dest_id,'
            'm.purchase_line_id,l.usage AS destination_usage FROM stock_move m JOIN stock_location l ON l.id=m.location_dest_id '
            'WHERE m.id=ANY(%s) ORDER BY m.id', [consume['native_move_ids']]).fetchall()
    assert len(consume_moves) == len(consume['native_move_ids']) and sum(int(row['quantity']) for row in consume_moves) == 10
    assert all(row['company_id'] == fixture['company_id'] and row['product_id'] == fixture['product_id']
        and row['state'] == 'done' and row['location_id'] == fixture['stock_location_id']
        and row['destination_usage'] == 'inventory' and not row['purchase_line_id'] for row in consume_moves)
    screens = verify_screens()
    assert {'gui-complete', 'nl-created', 'gui-edited', 'nl-edited', 'trial-ordered', 'exhausted', 'partial',
            'final', 'sufficient', 'budget', 'published', 'published-ordered', 'published-final'} <= {row['phase'] for row in screens}
    all_runtime = runs + ([gui['run']] if gui else [])
    billed = requests + all_runtime + ([gui['diagnostic']] if gui else [])
    runtime_version, authoring_version = source_versions(), authoring_versions()
    assert all(row['sdk_versions'] == runtime_version for row in all_runtime), 'Accepted runtime source or installed SDK versions differ from final code'
    assert all(row['sdk_versions'] == authoring_version for row in requests), 'Accepted authoring source or installed SDK versions differ from final code'
    assert not gui or gui['diagnostic']['sdk_versions']['code_sha256'] != runtime_version['code_sha256']
    result = {'passed': True, 'verified_at': datetime.now(timezone.utc).isoformat(),
        'definition_ref': definition_ref, 'published_version_ref': published['public_id'],
        'published_revision': next(row['revision'] for row in native['revisions'] if row['id'] == compilation['revision_id']),
        'current_revision': definition['revision'], 'authoring_continuity': continuity,
        'case_coverage': states, 'authoring': requests, 'runs': runs, 'observations': observations,
        'gui': gui, 'screens': screens, 'diagnostic_screens': [
            {'phase': 'gui-created', 'basis': 'original GUI13-node build screen only; no contemporaneous DB capture; final GUI completion supplies strict revision1 comparison',
             'json': evidence(DIRECTORY / 'ui-gui-created.json'), 'png': evidence(DIRECTORY / 'ui-gui-created.png')},
            {'phase': 'gui-first-complete', 'basis': 'initial branch-input-contract diagnostic attempt; excluded from accepted GUI proof',
             'json': evidence(DIRECTORY / 'ui-gui-first-complete.json'), 'png': evidence(DIRECTORY / 'ui-gui-first-complete.png'),
             'snapshot': evidence(DIRECTORY / 'gui-first-complete-snapshot.json')}],
        'consume': dict(evidence(consume_path), native_moves=consume_moves),
        'model_calls': sum(row['model_calls'] for row in billed),
        'accepted_model_calls': sum(row['model_calls'] for row in requests + all_runtime),
        'received_events': sum(row['received_events'] for row in billed),
        'calculated_micro_usd': sum(row['calculated_micro_usd'] for row in billed),
        'current_runtime_versions': runtime_version, 'current_authoring_versions': authoring_version,
        'accepted_source_and_installed_sdk_versions_match_final': True, 'fixture': evidence(DIRECTORY / 'fixture.json'),
        'boundary': BOUNDARY}
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str) + '\n', encoding='utf-8')
    print(json.dumps({key: result[key] for key in ('passed', 'model_calls', 'received_events', 'calculated_micro_usd')}
        | evidence(output)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixture', type=Path, default=DIRECTORY / 'fixture.json')
    parser.add_argument('--output', type=Path, default=DIRECTORY / 'verification.json')
    parser.add_argument('--definition-ref')
    parser.add_argument('--capture', choices=PHASES + ('gui-complete',))
    parser.add_argument('--inspect-run')
    parser.add_argument('--inspect-request')
    args = parser.parse_args()
    fixture = read(args.fixture)
    reference = args.definition_ref or fixture.get('definition_ref')
    assert reference, 'Pass --definition-ref or persist fixture.definition_ref'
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
        path = DIRECTORY / ('verified-' + ('run-' + args.inspect_run if args.inspect_run else 'request-' + args.inspect_request) + '.json')
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str) + '\n', encoding='utf-8')
        print(json.dumps({'passed': True, 'model_calls': result['model_calls'], 'received_events': result['received_events'], **evidence(path)}))
    else:
        verify_all(fixture, reference, args.output)


if __name__ == '__main__':
    main()
