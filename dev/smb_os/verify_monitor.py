"""Read-only comparison of continuous inventory discovery, received Agent traces and native ERP."""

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
from replenishment_schema import ReplenishmentDecision, recorded_choice
from replenishment_worker import ReplenishmentClient, SERIALIZER, source_versions
from verify_replenishment import BOUNDARY, ROOT, database, digest, evidence, native_state, read, sha, tool_content

DIRECTORY = ROOT / '.local/smb-os/monitor'
PHASES = ('initial', 'discovery', 'commit', 'recovered', 'changed', 'received', 'repeat', 'paused')


def native_monitor(db, fixture):
    monitor = db.execute('SELECT * FROM smb_replenishment_monitor WHERE public_id=%s', [fixture['monitor_ref']]).fetchone()
    assert monitor and monitor['company_id'] == fixture['company_id'] != 1
    lines = db.execute('SELECT * FROM smb_replenishment_monitor_line WHERE monitor_id=%s ORDER BY id', [monitor['id']]).fetchall()
    tasks = db.execute('SELECT t.* FROM smb_replenishment_task t JOIN smb_replenishment_monitor_line l '
        'ON l.id=t.monitor_line_id WHERE l.monitor_id=%s ORDER BY t.id', [monitor['id']]).fetchall()
    states = {task['public_id']: native_state(db, task['public_id']) for task in tasks}
    products = {}
    for code, item in fixture['products'].items():
        environment = db.execute('SELECT * FROM smb_replenishment_environment WHERE public_id=%s', [item['environment_ref']]).fetchone()
        warehouse = db.execute('SELECT lot_stock_id FROM stock_warehouse WHERE id=%s', [environment['warehouse_id']]).fetchone()
        location = db.execute('SELECT parent_path FROM stock_location WHERE id=%s', [warehouse['lot_stock_id']]).fetchone()
        quants = db.execute('SELECT q.id,q.company_id,q.product_id,q.location_id,q.quantity,q.reserved_quantity '
            'FROM stock_quant q JOIN stock_location l ON l.id=q.location_id '
            "WHERE q.product_id=%s AND l.usage='internal' AND l.parent_path LIKE %s ORDER BY q.id",
            [item['product_id'], location['parent_path'] + '%']).fetchall()
        products[code] = {'environment': environment, 'quants': quants,
            'onhand': sum(float(quant['quantity']) for quant in quants),
            'free': sum(float(quant['quantity'] - quant['reserved_quantity']) for quant in quants)}
    runs = db.execute('SELECT r.* FROM smb_replenishment_run r JOIN smb_replenishment_task t ON t.id=r.task_id '
        'JOIN smb_replenishment_monitor_line l ON l.id=t.monitor_line_id WHERE l.monitor_id=%s ORDER BY r.id', [monitor['id']]).fetchall()
    calls = db.execute('SELECT c.* FROM smb_replenishment_call c JOIN smb_replenishment_run r ON r.id=c.run_id '
        'JOIN smb_replenishment_task t ON t.id=r.task_id JOIN smb_replenishment_monitor_line l ON l.id=t.monitor_line_id '
        'WHERE l.monitor_id=%s ORDER BY c.id', [monitor['id']]).fetchall()
    events = db.execute('SELECT public_id,kind,payload,request_id FROM smb_control_event WHERE store_id=%s '
        'AND kind LIKE %s ORDER BY id', [monitor['store_id'], 'replenishment.monitor%']).fetchall()
    return {'monitor': monitor, 'lines': lines, 'tasks': tasks, 'task_states': states, 'products': products,
            'runs': runs, 'calls': calls, 'monitor_events': events}


def capture(phase):
    fixture = read(DIRECTORY / 'fixture.json')
    settings = read(DIRECTORY / 'worker-config.json')
    assert fixture['url'] == settings['url'] == 'http://127.0.0.1:8069'
    client = ReplenishmentClient(settings)
    actual = client.api('monitors', fixture['monitor_ref'], 'read')
    with database() as db:
        native = native_monitor(db, fixture)
    path = DIRECTORY / (phase + '-snapshot.json')
    path.write_text(json.dumps({'phase': phase, 'captured_at': datetime.now(timezone.utc).isoformat(),
        'api': actual, 'native': native}, ensure_ascii=False, indent=2, default=str) + '\n', encoding='utf-8')
    print(json.dumps({'captured': phase, **evidence(path)}))


def verify_run(db, run, task, line, monitor, environment, *, previous_attempt=False):
    assert run['status'] == 'verified' and run['execution_kind'] == 'real'
    facts, decision = run['facts'], run['result']
    choice_name, choice = recorded_choice(run)
    assert ReplenishmentDecision.model_validate(decision).model_dump() == decision
    assert decision['task_ref'] == task['public_id'] and decision['facts_hash'] == run['facts_hash'] == digest(facts)
    assert set(decision['evidence_refs']) == {task['public_id'], environment['public_id']} and '가상' in decision['summary']
    parent = facts['monitor']
    expected_parent = {'monitor_ref': monitor['public_id'], 'monitor_thread_ref': monitor['monitor_thread_ref'],
        'line_ref': line['public_id'], 'generation': task['monitor_generation'], 'enabled': True}
    assert set(parent) == set(expected_parent) | (set() if previous_attempt else {'policy_revision'})
    assert {key: parent[key] for key in expected_parent} == expected_parent
    if not previous_attempt:
        assert type(parent['policy_revision']) is int and 0 < parent['policy_revision'] <= monitor['policy_revision']
    assert facts['goal_thread_ref'] == task['goal_thread_ref']
    assert facts['environment_ref'] == environment['public_id'] and facts['boundary'] == BOUNDARY
    calls = db.execute('SELECT * FROM smb_replenishment_call WHERE run_id=%s ORDER BY id', [run['id']]).fetchall()
    events = db.execute('SELECT public_id,kind,payload,request_id FROM smb_control_event WHERE replenishment_run_id=%s ORDER BY id', [run['id']]).fetchall()
    trace_directory = ROOT / '.local/smb-os/monitor-attempt-1/traces' if previous_attempt else DIRECTORY / 'traces'
    path = trace_directory / (run['public_id'] + '.jsonl')
    rows = [json.loads(row) for row in path.read_text(encoding='utf-8').splitlines()]
    items = [row for row in rows if 'kind' in row]
    acknowledgements = [row for row in rows if 'ack' in row]
    acknowledged = {row['ack']: row['event_ref'] for row in acknowledgements}
    assert len(items) == len({item['event_key'] for item in items}) and {item['event_key'] for item in items} == set(acknowledged)
    assert all(len({row['event_ref'] for row in acknowledgements if row['ack'] == key}) == 1 for key in acknowledged)
    received = {event['public_id']: event for event in events}
    for item in items:
        event = received[acknowledged[item['event_key']]]
        assert event['kind'] == 'replenishment.agent.' + item['kind'] and event['request_id']
        expected = dict(item['payload'], task_ref=task['public_id'], goal_thread_ref=task['goal_thread_ref'],
            facts_hash=run['facts_hash'], run_ref=run['public_id'], thread_ref=run['thread_ref'],
            monitor_ref=monitor['public_id'], monitor_thread_ref=monitor['monitor_thread_ref'],
            monitor_line_ref=line['public_id'], monitor_generation=task['monitor_generation'])
        if not previous_attempt:
            expected['monitor_policy_revision'] = parent['policy_revision']
        assert item['run_ref'] == run['public_id'] and event['payload'] == expected, 'Received trace payload mismatch'
    assert {event['public_id'] for event in events if event['kind'].startswith('replenishment.agent.')} == set(acknowledged.values())
    inputs = [item['payload'] for item in items if item['kind'] == 'model.input']
    outputs = [item['payload'] for item in items if item['kind'] == 'model.output']
    assert 1 <= len(calls) <= 4 and len(inputs) == len(outputs) == len(calls)
    for call in calls:
        inp, = [item for item in inputs if item['call_ref'] == call['public_id']]
        out, = [item for item in outputs if item['call_ref'] == call['public_id']]
        assert call['status'] == 'settled' and not call['overrun']
        assert inp['sdk_run_id'] == out['sdk_run_id'] and inp['messages'] and inp['tools'] and out['elapsed_ms'] >= 0
        assert inp['model'] == out['model'] == run['profile']['model'] == 'gpt-6-luna'
        assert (out['response_id'], out['input_tokens'], out['output_tokens']) == (call['response_id'], call['input_tokens'], call['output_tokens'])
        assert out['response_id'].startswith('resp_')
        assert call['input_tokens'] <= run['profile']['max_input_tokens'] and call['output_tokens'] <= run['profile']['max_output_tokens']
        price = run['profile']
        cost = (call['input_tokens'] * price['input_micro_usd_per_10_tokens'] + call['output_tokens'] * price['output_micro_usd_per_10_tokens'] + 9) // 10
        assert call['actual_micro_usd'] == cost <= call['reserved_micro_usd']
    starts = {item['payload']['sdk_run_id']: item['payload'] for item in items if item['kind'] == 'tool.start'}
    ends = [item['payload'] for item in items if item['kind'] == 'tool.end']
    observed = {}
    for end in ends:
        start = starts[end['sdk_run_id']]
        name = start['name']
        if name in ('read_replenishment_inventory', 'read_replenishment_policy'):
            message = end['result']
            assert message['name'] == name and message['tool_call_id'] and ast.literal_eval(start['arguments']) == {}
            assert any(any(m['tool_call_id'] == message['tool_call_id'] and m['content'] == message['content'] and m['name'] == name
                for batch in inp['messages'] for m in batch) for inp in inputs), 'Model did not receive read-tool evidence'
            assert any(any(tool['id'] == message['tool_call_id'] and tool['name'] == name and tool['args'] == {}
                for tool in out['message']['tool_calls']) for out in outputs)
            observed[name] = tool_content(end)
    assert set(observed) == {'read_replenishment_inventory', 'read_replenishment_policy'}
    assert observed['read_replenishment_inventory'] == {key: facts[key] for key in
        ('task_ref', 'environment_ref', 'inventory', 'purchase', 'arrivals', 'boundary')} | {'facts_hash': run['facts_hash']}
    assert observed['read_replenishment_policy'] == {'task_ref': task['public_id'], 'facts_hash': run['facts_hash'],
        'policy': facts['policy'], 'evidence_refs': [task['public_id'], environment['public_id']]}
    assert facts['policy']['authorized'] and not facts['policy']['deadline_passed'] and facts['policy']['currency'] == 'KRW'
    assert int(facts['policy']['max_purchase_minor']) == int(line['budget_minor'])
    assert facts['policy']['unit_price_minor'] == environment['unit_price_minor']
    assert decision['arrival_ref'] is None if decision['action'] == 'order' else bool(decision['arrival_ref'])
    if decision['action'] == 'order':
        assert not facts['purchase']['id'] and int(decision['quantity']) == facts['inventory']['new_order_qty'] > 0
        assert int(decision['quantity']) == max(int(task['target_qty']) - facts['inventory']['free'] - facts['inventory']['incoming'], 0)
        assert int(decision['quantity']) * int(facts['policy']['unit_price_minor']) <= int(facts['policy']['max_purchase_minor'])
    else:
        assert decision['action'] == 'receive'
        arrival, = [item for item in facts['arrivals'] if item['arrival_ref'] == decision['arrival_ref']]
        assert arrival['status'] == 'pending' and arrival['quantity'] == decision['quantity']
        assert 0 < int(decision['quantity']) <= facts['purchase']['outstanding_qty'] and facts['purchase']['terms_match']
    proposals = [tool['args'] for out in outputs for tool in out['message']['tool_calls'] if tool['name'] == choice_name]
    assert proposals == [choice] and any(item['kind'] == 'decision' and item['payload'] == choice for item in items)
    receipt = run['effect_receipt']
    assert receipt['run_ref'] == run['public_id'] and receipt['task_ref'] == task['public_id'] and receipt['action'] == decision['action']
    assert receipt['facts_before_hash'] == run['facts_hash'] and receipt['facts_after_hash'] == digest(receipt['facts_after'])
    assert receipt['boundary'] == BOUNDARY and receipt['facts_after']['monitor'] == parent
    assert any(item['kind'] == 'result' and item['payload'] == receipt for item in items)
    native_event, = [event for event in events if event['kind'] == 'replenishment.native_effect_recorded']
    assert native_event['payload']['receipt_hash'] == digest(receipt) and native_event['payload']['effect'] == receipt['effect']
    failures = [item for item in items if item['kind'] == 'failure']
    crash_after = any(item['payload'].get('code') == 'intentional_process_exit_after_native_commit' for item in failures)
    if crash_after:
        apply_ids = [sid for sid, start in starts.items() if start['name'] == 'apply_replenishment_decision']
        assert len(apply_ids) == 1 and not any(end['sdk_run_id'] in apply_ids for end in ends)
        recovered, = [end for end in ends if starts[end['sdk_run_id']]['name'] == 'reconcile_replenishment_effect']
        assert tool_content(recovered)['effect_receipt'] == receipt
        assert any(item['kind'] == 'checkpoint' and item['payload'].get('phase') == 'commit_recovered_without_model' for item in items)
        fault_index, = [index for index, item in enumerate(items) if item['kind'] == 'failure']
        assert not any(item['kind'] == 'model.input' for item in items[fault_index + 1:])
    else:
        assert not failures
        applied, = [end for end in ends if starts[end['sdk_run_id']]['name'] == 'apply_replenishment_decision']
        assert tool_content(applied) == receipt
    with psycopg.connect(RUNTIME_DSN, autocommit=True, prepare_threshold=0, row_factory=dict_row) as runtime:
        saver = PostgresSaver(runtime, serde=SERIALIZER)
        checkpoint = saver.get_tuple({'configurable': {'thread_id': run['thread_ref']}})
        assert checkpoint and not checkpoint.checkpoint.get('pending_sends')
        saved = checkpoint.checkpoint['channel_values']['structured_response']
        assert type(saved).__name__ == choice_name and saved.model_dump() == choice
    return {'run_ref': run['public_id'], 'task_ref': task['public_id'], 'goal_thread_ref': task['goal_thread_ref'],
        'monitor_ref': monitor['public_id'], 'monitor_thread_ref': monitor['monitor_thread_ref'],
        'line_ref': line['public_id'], 'generation': task['monitor_generation'], 'thread_ref': run['thread_ref'],
        'policy_revision': parent.get('policy_revision'),
        'checkpoint_id': checkpoint.config['configurable']['checkpoint_id'], 'result': decision, 'effect_receipt': receipt,
        'profile': run['profile'], 'sdk_versions': run['sdk_versions'], 'model_calls': len(calls), 'calls': calls,
        'calculated_micro_usd': sum(call['actual_micro_usd'] for call in calls), 'received_events': len(items),
        'trace': items, 'trace_evidence': evidence(path), 'read_tool_evidence': observed,
        'crash_after_native_commit': crash_after, 'recovery_additional_model_calls': 0}


def verify(test_summaries):
    fixture = read(DIRECTORY / 'fixture.json')
    snapshots = {phase: read(DIRECTORY / (phase + '-snapshot.json')) for phase in PHASES}
    with database() as db:
        final = native_monitor(db, fixture)
        monitor = final['monitor']
        company = db.execute('SELECT c.id,r.name AS currency FROM res_company c JOIN res_currency r ON r.id=c.currency_id WHERE c.id=%s',
            [fixture['company_id']]).fetchone()
        supplier = db.execute('SELECT id,company_id,email FROM res_partner WHERE id=%s', [fixture['supplier_id']]).fetchone()
        assert company['currency'] == 'KRW' and supplier['company_id'] == fixture['company_id'] and not supplier['email']
        assert monitor['public_id'] == fixture['monitor_ref'] and monitor['monitor_thread_ref'] == fixture['monitor_thread_ref']
        assert monitor['worker_id'] == fixture['worker_uid'] and monitor['owner_id'] == fixture['operator_uid']
        assert monitor['interval_seconds'] == fixture['interval_seconds'] == 2 and monitor['max_tasks'] == fixture['max_tasks'] == 4
        assert len(final['lines']) == 3 and len(final['tasks']) == 4 and len(final['runs']) == 5
        lines = {line['id']: line for line in final['lines']}
        product_codes = {item['environment_ref']: code for code, item in fixture['products'].items()}
        task_keys, runtime = {}, []
        for task in final['tasks']:
            state = final['task_states'][task['public_id']]
            line = lines[task['monitor_line_id']]
            environment = state['environment']
            code = product_codes[environment['public_id']]
            expected_product = fixture['products'][code]
            assert task['company_id'] == line['company_id'] == environment['company_id'] == fixture['company_id']
            assert task['store_id'] == line['store_id'] == environment['store_id'] == fixture['store_id']
            assert task['owner_id'] == environment['owner_id'] == fixture['operator_uid']
            assert line['monitor_id'] == monitor['id'] and line['environment_id'] == environment['id']
            assert (line['reorder_point'], line['target_qty'], line['budget_minor']) == tuple(expected_product[key] for key in
                ('reorder_point', 'target_qty', 'budget_minor'))
            assert task['target_qty'] == line['target_qty'] and task['budget_minor'] == line['budget_minor']
            key = (code, task['monitor_generation'])
            assert key not in task_keys and not task['active_run_id']
            task_keys[key] = task
            assert not state['invoice_line_count'] and not state['outgoing_or_email_message_count']
            assert len(state['purchases']) == len(state['lines']) == 1
            purchase, order_line = state['purchases'][0], state['lines'][0]
            count = {'beans': 10, 'milk': 5, 'cups': 7}[code]
            assert purchase['replenishment_task_id'] == task['id'] and purchase['state'] == 'purchase'
            assert purchase['company_id'] == order_line['company_id'] == fixture['company_id']
            assert purchase['partner_id'] == fixture['supplier_id'] and purchase['picking_type_id'] == state['warehouse']['in_type_id']
            assert order_line['product_id'] == expected_product['product_id'] and float(order_line['product_qty']) == count
            assert int(order_line['price_unit']) == int(expected_product['unit_price_minor'])
            assert int(purchase['amount_total']) == count * int(expected_product['unit_price_minor']) <= int(task['budget_minor'])
            assert len(state['pickings']) == len(state['moves']) == 1
            move, picking = state['moves'][0], state['pickings'][0]
            assert move['purchase_line_id'] == order_line['id'] and move['picking_id'] == picking['id']
            assert move['company_id'] == picking['company_id'] == fixture['company_id']
            assert move['product_id'] == expected_product['product_id'] and move['uom_id'] == order_line['uom_id']
            assert move['location_dest_id'] == picking['location_dest_id'] == fixture['stock_location_id']
            if key == ('beans', 1):
                assert task['status'] == 'succeeded' and task['reason'] == 'stock_target_verified'
                assert picking['state'] == move['state'] == 'done' and float(move['quantity']) == float(order_line['qty_received']) == 10
                assert task['completion_evidence']['inventory']['free'] == task['completion_evidence']['inventory']['onhand'] == 12
                assert task['completion_evidence']['purchase']['outstanding_qty'] == 0
                arrival, = state['arrivals']
                assert arrival['status'] == 'received' and arrival['quantity'] == '10' and arrival['picking_id'] == picking['id']
            else:
                assert task['status'] == 'waiting' and task['reason'] == 'delivery_pending' and not task['completion_evidence']
                assert move['state'] not in ('done', 'cancel') and picking['state'] not in ('done', 'cancel')
                assert float(order_line['qty_received']) == 0 and not state['arrivals']
            for run in final['runs']:
                if run['task_id'] == task['id']:
                    assert run['actor_id'] == fixture['worker_uid']
                    runtime.append(verify_run(db, run, task, line, monitor, environment))
        assert set(task_keys) == {('beans', 1), ('milk', 1), ('cups', 1), ('beans', 2)}
        assert len({run['thread_ref'] for run in runtime}) == 5 and len({task['goal_thread_ref'] for task in final['tasks']}) == 4
        assert sorted(run['result']['action'] for run in runtime) == ['order'] * 4 + ['receive']
        crashed, = [run for run in runtime if run['crash_after_native_commit']]
        assert crashed['task_ref'] == task_keys['beans', 1]['public_id'] and crashed['result']['action'] == 'order'
        assert sum(run['model_calls'] for run in runtime) == len(final['calls']) == 15

    phase_expectations = {
        'initial': (0, 0, 0, {'beans': 2, 'milk': 1, 'cups': 8}),
        'discovery': (2, 0, 0, {'beans': 2, 'milk': 1, 'cups': 8}),
        'commit': (2, 1, 3, {'beans': 2, 'milk': 1, 'cups': 8}),
        'recovered': (2, 2, 6, {'beans': 2, 'milk': 1, 'cups': 8}),
        'changed': (3, 3, 9, {'beans': 2, 'milk': 1, 'cups': 1}),
        'received': (3, 3, 12, {'beans': 12, 'milk': 1, 'cups': 1}),
        'repeat': (4, 4, 15, {'beans': 2, 'milk': 1, 'cups': 1}),
        'paused': (4, 4, 15, {'beans': 2, 'milk': 1, 'cups': 1}),
    }
    phase_evidence = []
    for phase, (task_count, purchase_count, calls, stock) in phase_expectations.items():
        snapshot = snapshots[phase]
        api, native = snapshot['api'], snapshot['native']
        assert snapshot['phase'] == phase and api['monitor_ref'] == native['monitor']['public_id'] == fixture['monitor_ref']
        assert api['monitor_thread_ref'] == fixture['monitor_thread_ref'] and api['boundary'] == BOUNDARY
        assert api['max_tasks'] == 4 and api['maximum_model_exposure_micro_usd'] == 96000
        assert api['enabled'] == (phase not in ('initial', 'paused'))
        assert api['created_tasks'] == len(native['tasks']) == task_count and len(native['calls']) == calls
        assert sum(len(state['purchases']) for state in native['task_states'].values()) == purchase_count
        assert all(not state['invoice_line_count'] and not state['outgoing_or_email_message_count'] for state in native['task_states'].values())
        assert {code: product['onhand'] for code, product in native['products'].items()} == stock
        assert {code: product['free'] for code, product in native['products'].items()} == stock
        assert {task['public_id'] for task in native['tasks']} <= {task['public_id'] for task in final['tasks']}
        for task in native['tasks']:
            final_task = next(row for row in final['tasks'] if row['id'] == task['id'])
            assert (task['public_id'], task['due_at'], task['goal_thread_ref']) == (
                final_task['public_id'], str(final_task['due_at']), final_task['goal_thread_ref'])
        if phase == 'discovery':
            assert not native['runs'] and {task['public_id'] for task in native['tasks']} == {
                task_keys['beans', 1]['public_id'], task_keys['milk', 1]['public_id']}
            assert all(task['status'] == 'active' for task in native['tasks'])
        if phase == 'commit':
            run, = native['runs']
            assert run['public_id'] == crashed['run_ref'] and run['status'] == 'running' and run['effect_receipt'] == crashed['effect_receipt']
            assert all(call['status'] == 'settled' for call in native['calls'])
        if phase == 'received':
            first = next(task for task in native['tasks'] if task['public_id'] == task_keys['beans', 1]['public_id'])
            assert first['status'] == 'succeeded' and all(task['monitor_generation'] == 1 for task in native['tasks'])
        if phase in ('recovered', 'changed', 'received', 'repeat', 'paused'):
            incoming = {'beans': 0 if phase == 'received' else 10, 'milk': 5, 'cups': 0 if phase == 'recovered' else 7}
            product_rows = {product_codes[row['environment_ref']]: row for row in api['products']}
            assert set(product_rows) == {'beans', 'milk', 'cups'}
            for code, row in product_rows.items():
                assert row['inventory'] == {'onhand': stock[code], 'free': stock[code], 'incoming': incoming[code]}
                assert row['generation'] == (2 if code == 'beans' and phase in ('repeat', 'paused') else 0 if code == 'cups' and phase == 'recovered' else 1)
                if code == 'cups' and phase == 'recovered':
                    assert row['state'] == 'healthy' and not row['task_ref']
        phase_evidence.append({'phase': phase, 'expected_tasks': task_count, 'expected_purchases': purchase_count,
            'expected_model_calls': calls, 'expected_onhand': stock, **evidence(DIRECTORY / (phase + '-snapshot.json'))})

    discoveries = [event['payload'] for event in final['monitor_events'] if event['kind'] == 'replenishment.monitor_task_discovered']
    assert len(discoveries) == 4 and {row['task_ref'] for row in discoveries} == {task['public_id'] for task in final['tasks']}
    for row in discoveries:
        assert row['monitor_ref'] == fixture['monitor_ref'] and row['monitor_thread_ref'] == fixture['monitor_thread_ref']
        task = next(task for task in final['tasks'] if task['public_id'] == row['task_ref'])
        line = lines[task['monitor_line_id']]
        assert row['line_ref'] == line['public_id'] and row['generation'] == task['monitor_generation']
        assert row['goal_thread_ref'] == task['goal_thread_ref'] and row['inventory']['free'] < int(line['reorder_point'])
        assert not row['inventory']['incoming'] and row['target_qty'] == line['target_qty']
    assert not snapshots['paused']['native']['monitor']['enabled']
    assert snapshots['paused']['native']['tasks'] == snapshots['repeat']['native']['tasks']
    assert snapshots['paused']['native']['calls'] == snapshots['repeat']['native']['calls']
    screen_evidence = verify_screens(snapshots)
    service_evidence = verify_service(fixture, crashed)
    regression = verify_before_fix()
    resumed = read(DIRECTORY / 'running-confirmation.json')
    first, second = resumed['first'], resumed['second']
    assert resumed['passed'] and resumed['service']['status'] == 'running'
    assert resumed['service']['monitor_ref'] == fixture['monitor_ref']
    assert first['model_calls'] == second['model_calls'] == 15 and first['runs'] == second['runs'] == 5
    assert first['task_refs'] == second['task_refs'] == [task['public_id'] for task in final['tasks']]
    assert second['monitor']['enabled'] and second['monitor']['authorized']
    assert second['monitor']['policy_revision'] == 2 and second['monitor']['last_scan_at'] > first['monitor']['last_scan_at']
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
    report = {'passed': True, 'verified_at': datetime.now(timezone.utc).isoformat(), 'fixture': fixture,
        'runtime': runtime, 'phase_evidence': phase_evidence, 'screen_evidence': screen_evidence, 'service_evidence': service_evidence,
        'native_final': final, 'model_calls': sum(run['model_calls'] for run in runtime),
        'received_events': sum(run['received_events'] for run in runtime),
        'calculated_micro_usd': sum(run['calculated_micro_usd'] for run in runtime),
        'test_evidence': checks, 'final_source_versions': source_versions(),
        'regression_before_fix': regression, 'post_resume_confirmation': evidence(DIRECTORY / 'running-confirmation.json'),
        'total_model_calls_including_failed_attempt': sum(run['model_calls'] for run in runtime) + regression['model_calls'],
        'total_calculated_micro_usd_including_failed_attempt': sum(run['calculated_micro_usd'] for run in runtime) + regression['calculated_micro_usd'],
        'per_run_code_sha256': {run['run_ref']: run['sdk_versions']['code_sha256'] for run in runtime},
        'boundary': dict(BOUNDARY, real_model=True, physical_stock_observations='independent virtual fixture',
            external_trace_export=False, operational_monitoring_accepted=False),
        'verification_scope': {'full_received_trace_payload': True, 'actual_model_tool_feedback': True,
            'official_typed_checkpoints': True, 'native_purchase_and_stock_records': True,
            'multi_product_screen_rows': True, 'automatic_discovery_after_stock_change': True,
            'native_commit_restart_additional_model_calls': 0, 'duplicate_service_additional_model_calls': 0,
            'policy_only_resume_additional_model_calls': 0, 'quick_toggle_after_resume_actual_model_case': False,
            'healthy_product_model_calls_before_shortage': 0, 'lifetime_task_cap': 4,
            'service_liveness_is_not_operational_acceptance': True, 'unresolved_inflight_model_retry': False}}
    encoded = json.dumps(report, ensure_ascii=False, indent=2, default=str) + '\n'
    assert not re.search(r'sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}', encoded)
    outputs = [DIRECTORY / 'verification.json', ROOT / 'docs/implementation/agentic-smb-os/verification-monitor.json']
    for path in outputs:
        path.write_text(encoded, encoding='utf-8')
    print(json.dumps({'passed': True, 'model_calls': report['model_calls'], 'received_events': report['received_events'],
        'calculated_micro_usd': report['calculated_micro_usd'], 'files': [evidence(path) for path in outputs]}))
    return report


def verify_before_fix():
    directory = ROOT / '.local/smb-os/monitor-attempt-1'
    record_path = directory / 'attempt-failure.json'
    record, fixture = read(record_path), read(directory / 'fixture.json')
    assert record['monitor_ref'] == fixture['monitor_ref'] and record['company_id'] == fixture['company_id']
    failed_refs = set(record['failed_zero_call_runs'])
    with database() as db:
        old = native_monitor(db, fixture)
        assert len(old['runs']) == record['run_count'] == 7 and len(old['calls']) == record['model_calls'] == 15
        assert sum(len(state['purchases']) for state in old['task_states'].values()) == record['native_purchase_count'] == 4
        assert {run['public_id'] for run in old['runs'] if run['status'] == 'failed'} == failed_refs and len(failed_refs) == 2
        by_task = {task['id']: task for task in old['tasks']}
        by_line = {line['id']: line for line in old['lines']}
        runtime, failures = [], []
        for run in old['runs']:
            task = by_task[run['task_id']]
            line = by_line[task['monitor_line_id']]
            if run['status'] == 'verified':
                runtime.append(verify_run(db, run, task, line, old['monitor'], old['task_states'][task['public_id']]['environment'],
                    previous_attempt=True))
                continue
            assert run['public_id'] in failed_refs and not run['effect_receipt']
            assert not run['facts']['monitor']['enabled'] and not run['facts']['policy']['authorized']
            assert task['status'] == 'failed' and task['reason'] == 'authorization_revoked'
            assert not any(call['run_id'] == run['id'] for call in old['calls'])
            path = directory / 'traces' / (run['public_id'] + '.jsonl')
            rows = [json.loads(row) for row in path.read_text(encoding='utf-8').splitlines()]
            items = [row for row in rows if 'kind' in row]
            acknowledged = {row['ack']: row['event_ref'] for row in rows if 'ack' in row}
            assert {row['event_key'] for row in items} == set(acknowledged)
            events = db.execute('SELECT public_id,kind,payload FROM smb_control_event WHERE replenishment_run_id=%s ORDER BY id', [run['id']]).fetchall()
            received = {event['public_id']: event for event in events}
            assert set(received) == set(acknowledged.values())
            for item in items:
                event = received[acknowledged[item['event_key']]]
                expected = dict(item['payload'], task_ref=task['public_id'], goal_thread_ref=task['goal_thread_ref'],
                    facts_hash=run['facts_hash'], run_ref=run['public_id'], thread_ref=run['thread_ref'],
                    monitor_ref=fixture['monitor_ref'], monitor_thread_ref=fixture['monitor_thread_ref'],
                    monitor_line_ref=line['public_id'], monitor_generation=task['monitor_generation'])
                assert event['kind'] == 'replenishment.agent.' + item['kind'] and event['payload'] == expected
            assert not any(item['kind'] in ('model.input', 'model.output', 'result') for item in items)
            assert any(item['kind'] == 'failure' and item['payload']['code'] == 'monitor_authorization_revoked' for item in items)
            failures.append({'run_ref': run['public_id'], 'task_ref': task['public_id'], 'status': run['status'],
                'model_calls': 0, 'native_effects': 0, 'received_events': len(items), 'trace': items, 'trace_evidence': evidence(path)})
        assert len(runtime) == 5 and sum(run['model_calls'] for run in runtime) == 15
        assert record['additional_model_calls_due_to_failure'] == record['additional_native_effects_due_to_failure'] == 0
    return {'summary': record, 'summary_evidence': evidence(record_path), 'runtime_before_fix': runtime,
        'failed_zero_call_runs': failures, 'model_calls': 15,
        'calculated_micro_usd': sum(run['calculated_micro_usd'] for run in runtime),
        'received_events': sum(run['received_events'] for run in runtime + failures),
        'failure_classification': 'pause/start/finish state race; protection blocked models and native effects but falsely failed pending tasks',
        'fix': 'guard pause before starting; park paused no-effect failures; pin policy revision per run',
        'excluded_from_final_success_counts': True}


def verify_screens(snapshots):
    result = []
    labels = {'healthy': '재고 충분', 'waiting': '입고·결과 확인 대기', 'succeeded': '목표 달성'}
    for phase in ('recovered', 'changed', 'repeat', 'paused'):
        path, image = DIRECTORY / ('ui-' + phase + '.json'), DIRECTORY / ('ui-' + phase + '.png')
        screen = read(path)
        snapshot = snapshots[phase]
        assert '/smb.replenishment.monitor/' in screen['url'] or str(snapshot['native']['monitor']['id']) in screen['url']
        assert snapshot['native']['monitor']['name'] in screen['text'] and '현재 재고' in screen['text'] and '예정 입고' in screen['text']
        assert len(screen['rows']) == 3 and image.read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
        for product in snapshot['api']['products']:
            candidates = [row for row in screen['rows'] if product['product_name'] in row['environment_id']]
            row, = candidates
            for field, fact in (('onhand_qty', 'onhand'), ('free_qty', 'free'), ('incoming_qty', 'incoming')):
                assert row[field].strip() == str(product['inventory'][fact]), 'Screen product quantity differs: ' + phase + '/' + product['product_name']
            assert row['state'].strip() == labels[product['state']]
            assert bool(row.get('current_task_id', '').strip()) == bool(product['task_ref'])
        result.append({'phase': phase, 'text': evidence(path), 'image': evidence(image), 'matched_product_rows': 3})
    return result


def verify_service(fixture, crashed):
    base = DIRECTORY / ('service-' + fixture['monitor_ref'] + '.jsonl')
    logs = [path for path in [base.with_name(base.name + '.' + str(number)) for number in (3, 2, 1)] + [base] if path.exists()]
    copies, rows = [], []
    destination = DIRECTORY / 'service-evidence'
    destination.mkdir(exist_ok=True)
    for path in logs:
        raw = path.read_bytes()
        copied = destination / (path.name + '.' + hashlib.sha256(raw).hexdigest()[:16] + '.snapshot')
        if copied.exists():
            assert copied.read_bytes() == raw, 'An existing service evidence copy must not change'
        else:
            copied.write_bytes(raw)
        rows.extend(json.loads(line) for line in raw.decode('utf-8').splitlines())
        copies.append({'live_source_path': path.relative_to(ROOT).as_posix(), **evidence(copied)})
    discover = [row for row in rows if row['event'] == 'monitor.intentional_exit_after_discovery_commit']
    assert len(discover) == 1 and len(discover[0]['task_refs']) == 2
    started = [row for row in rows if row['event'] == 'monitor.started']
    duplicates = [row for row in rows if row['event'] == 'monitor.already_running']
    assert len({row['instance_ref'] for row in started}) >= 3 and duplicates
    assert not {row['instance_ref'] for row in duplicates} & {row['instance_ref'] for row in started}
    assert sum(row['event'] == 'api.scan' for row in rows) > 6
    recovered = [row for row in rows if row['event'] == 'replenishment.recovered_no_model' and row['trace_ref'] == crashed['run_ref']]
    assert len(recovered) == 1
    return {'logs': copies, 'started_instances': len(started),
        'duplicate_instances_rejected': len(duplicates), 'scans_received': sum(row['event'] == 'api.scan' for row in rows),
        'discovery_commit_crash_task_refs': discover[0]['task_refs'], 'native_commit_recovered_run_ref': crashed['run_ref']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', choices=PHASES)
    parser.add_argument('--test-summary', action='append', type=Path, default=[])
    args = parser.parse_args()
    if args.capture:
        capture(args.capture)
    else:
        verify(args.test_summary)


if __name__ == '__main__':
    main()
