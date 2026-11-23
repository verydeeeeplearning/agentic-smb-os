"""Compare received virtual-replenishment traces, checkpoints, native ERP and screen evidence.

Read-only against Odoo and the official checkpoint store. Never call a model or repeat an effect.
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
from replenishment_schema import ReplenishmentDecision, recorded_choice
from replenishment_worker import ReplenishmentClient, SERIALIZER, source_versions

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / '.local/smb-os/replenishment'
DB_DSN = 'postgresql://smb_os@127.0.0.1:54329/smb_os_dev'
PHASES = ('ordered', 'partial', 'final', 'budget')
BOUNDARY = {'mode': 'virtual_erp', 'native_purchase_and_stock': True, 'external_supplier_contacted': False,
            'real_payment': False, 'physical_receipt_verified': False}


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def evidence(path):
    path = Path(path).resolve()
    assert path.is_relative_to(ROOT), 'Evidence must stay inside the workspace'
    return {'path': path.relative_to(ROOT).as_posix(), 'sha256': sha(path)}


def database():
    db = psycopg.connect(DB_DSN, row_factory=dict_row)
    db.execute('SET TRANSACTION READ ONLY')
    location = db.execute('SHOW data_directory').fetchone()['data_directory']
    assert Path(location).resolve() == (ROOT / '.local/smb-os/pgdata').resolve(), 'Wrong local cluster'
    return db


def native_state(db, task_ref):
    task = db.execute('SELECT * FROM smb_replenishment_task WHERE public_id=%s', [task_ref]).fetchone()
    assert task, 'Task missing'
    environment = db.execute('SELECT * FROM smb_replenishment_environment WHERE id=%s', [task['environment_id']]).fetchone()
    warehouse = db.execute('SELECT id,company_id,lot_stock_id,in_type_id FROM stock_warehouse WHERE id=%s', [environment['warehouse_id']]).fetchone()
    stock = db.execute('SELECT id,parent_path FROM stock_location WHERE id=%s', [warehouse['lot_stock_id']]).fetchone()
    purchases = db.execute('SELECT id,name,state,company_id,partner_id,currency_id,picking_type_id,amount_total,replenishment_task_id '
        'FROM purchase_order WHERE replenishment_task_id=%s ORDER BY id', [task['id']]).fetchall()
    lines = db.execute('SELECT id,order_id,company_id,product_id,uom_id,product_qty,qty_received,price_unit,price_subtotal '
        'FROM purchase_order_line WHERE order_id IN (SELECT id FROM purchase_order WHERE replenishment_task_id=%s) ORDER BY id', [task['id']]).fetchall()
    moves = db.execute('SELECT id,picking_id,company_id,product_id,uom_id,state,product_uom_qty,quantity,location_id,location_dest_id,purchase_line_id '
        'FROM stock_move WHERE purchase_line_id IN (SELECT id FROM purchase_order_line WHERE order_id IN '
        '(SELECT id FROM purchase_order WHERE replenishment_task_id=%s)) ORDER BY id', [task['id']]).fetchall()
    pickings = db.execute('SELECT id,name,state,company_id,picking_type_id,location_id,location_dest_id,backorder_id,date_done '
        'FROM stock_picking WHERE id IN (SELECT picking_id FROM stock_move WHERE purchase_line_id IN '
        '(SELECT id FROM purchase_order_line WHERE order_id IN (SELECT id FROM purchase_order WHERE replenishment_task_id=%s))) ORDER BY id', [task['id']]).fetchall()
    quants = db.execute('SELECT q.id,q.company_id,q.location_id,q.quantity,q.reserved_quantity FROM stock_quant q '
        'JOIN stock_location l ON l.id=q.location_id WHERE q.product_id=%s AND l.usage=\'internal\' AND l.parent_path LIKE %s ORDER BY q.id',
        [environment['product_id'], stock['parent_path'] + '%']).fetchall()
    arrivals = db.execute('SELECT public_id,task_id,external_ref,quantity,status,picking_id,observed_at,received_at '
        'FROM smb_replenishment_arrival WHERE task_id=%s ORDER BY id', [task['id']]).fetchall()
    invoices = db.execute('SELECT count(*) AS n FROM account_move_line WHERE purchase_line_id IN '
        '(SELECT id FROM purchase_order_line WHERE order_id IN (SELECT id FROM purchase_order WHERE replenishment_task_id=%s))', [task['id']]).fetchone()['n']
    emails = db.execute("SELECT count(*) AS n FROM mail_message m WHERE m.model='purchase.order' AND m.res_id IN "
        '(SELECT id FROM purchase_order WHERE replenishment_task_id=%s) AND (m.message_type=\'email\' OR '
        'EXISTS (SELECT 1 FROM mail_mail e WHERE e.mail_message_id=m.id))', [task['id']]).fetchone()['n']
    return {'task': task, 'environment': environment, 'warehouse': warehouse, 'purchases': purchases, 'lines': lines,
        'moves': moves, 'pickings': pickings, 'quants': quants, 'arrivals': arrivals, 'invoice_line_count': invoices, 'outgoing_or_email_message_count': emails}


def capture(phase, task_ref):
    fixture = read(DIRECTORY / 'fixture.json')
    settings = read(DIRECTORY / 'worker-config.json')
    assert settings['url'] == fixture['url'] == 'http://127.0.0.1:8069'
    client = ReplenishmentClient(settings)
    actual = client.api('tasks', task_ref, 'read')
    with database() as db:
        native = native_state(db, task_ref)
    packet = {'phase': phase, 'captured_at': datetime.now(timezone.utc).isoformat(), 'api': actual, 'native': native}
    path = DIRECTORY / (phase + '-snapshot.json')
    path.write_text(json.dumps(packet, ensure_ascii=False, indent=2, default=str) + '\n', encoding='utf-8')
    print(json.dumps({'captured': phase, 'task_ref': task_ref, **evidence(path)}))


def tool_content(payload):
    result = payload['result']
    return json.loads(result['content']) if isinstance(result, dict) and 'content' in result else result


def verify_run(db, run, task, environment):
    assert run['status'] == 'verified' and run['execution_kind'] == 'real'
    decision = run['result']
    choice_name, choice = recorded_choice(run)
    assert ReplenishmentDecision.model_validate(decision).model_dump() == decision
    assert decision['task_ref'] == task['public_id'] and decision['facts_hash'] == run['facts_hash'] == digest(run['facts'])
    assert '가상' in decision['summary'] and set(decision['evidence_refs']) == {task['public_id'], environment['public_id']}
    assert run['facts']['goal_thread_ref'] == task['goal_thread_ref']
    assert run['facts']['environment_ref'] == environment['public_id'] and run['facts']['boundary'] == BOUNDARY
    calls = db.execute('SELECT * FROM smb_replenishment_call WHERE run_id=%s ORDER BY id', [run['id']]).fetchall()
    events = db.execute('SELECT public_id,kind,payload,request_id FROM smb_control_event WHERE replenishment_run_id=%s ORDER BY id', [run['id']]).fetchall()
    path = DIRECTORY / 'traces' / (run['public_id'] + '.jsonl')
    local = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
    items = [item for item in local if 'kind' in item]
    acknowledgements = [item for item in local if 'ack' in item]
    acknowledged = {item['ack']: item['event_ref'] for item in acknowledgements}
    assert len(items) == len({item['event_key'] for item in items}) and {item['event_key'] for item in items} == set(acknowledged)
    assert all(len({ack['event_ref'] for ack in acknowledgements if ack['ack'] == key}) == 1 for key in acknowledged)
    received = {event['public_id']: event for event in events}
    for item in items:
        event = received[acknowledged[item['event_key']]]
        assert item['run_ref'] == run['public_id'] and event['kind'] == 'replenishment.agent.' + item['kind'] and event['request_id']
        expected = dict(item['payload'], task_ref=task['public_id'], goal_thread_ref=task['goal_thread_ref'],
                        facts_hash=run['facts_hash'], run_ref=run['public_id'], thread_ref=run['thread_ref'])
        assert event['payload'] == expected, 'Full received payload differs from local acknowledged trace'
    assert {event['public_id'] for event in events if event['kind'].startswith('replenishment.agent.')} == set(acknowledged.values())
    inputs = [item['payload'] for item in items if item['kind'] == 'model.input']
    outputs = [item['payload'] for item in items if item['kind'] == 'model.output']
    assert 1 <= len(calls) <= 4 and len(inputs) == len(outputs) == len(calls)
    for call in calls:
        assert call['status'] == 'settled' and not call['overrun']
        inp, = [item for item in inputs if item['call_ref'] == call['public_id']]
        out, = [item for item in outputs if item['call_ref'] == call['public_id']]
        assert inp['sdk_run_id'] == out['sdk_run_id'] and inp['model'] == out['model'] == run['profile']['model'] == 'gpt-6-luna'
        assert inp['messages'] and inp['tools'] and out['elapsed_ms'] >= 0
        assert (out['response_id'], out['input_tokens'], out['output_tokens']) == (call['response_id'], call['input_tokens'], call['output_tokens'])
        assert out['response_id'].startswith('resp_') and call['input_tokens'] <= run['profile']['max_input_tokens'] and call['output_tokens'] <= run['profile']['max_output_tokens']
        profile = run['profile']
        expected_cost = (call['input_tokens'] * profile['input_micro_usd_per_10_tokens'] + call['output_tokens'] * profile['output_micro_usd_per_10_tokens'] + 9) // 10
        assert call['actual_micro_usd'] == expected_cost <= call['reserved_micro_usd']
    starts = {item['payload']['sdk_run_id']: item['payload'] for item in items if item['kind'] == 'tool.start'}
    ends = [item['payload'] for item in items if item['kind'] == 'tool.end']
    observed = {}
    for end in ends:
        start = starts[end['sdk_run_id']]
        name = start['name']
        if name in ('read_replenishment_inventory', 'read_replenishment_policy'):
            message = end['result']
            assert message['name'] == name and message['tool_call_id']
            assert ast.literal_eval(start['arguments']) == {}
            assert any(any(m['tool_call_id'] == message['tool_call_id'] and m['content'] == message['content'] and m['name'] == name
                for batch in inp['messages'] for m in batch) for inp in inputs), 'Read-tool result never reached the model'
            assert any(any(tool['id'] == message['tool_call_id'] and tool['name'] == name and tool['args'] == {}
                for tool in output['message']['tool_calls']) for output in outputs)
            observed[name] = tool_content(end)
    assert set(observed) == {'read_replenishment_inventory', 'read_replenishment_policy'}
    facts = run['facts']
    inventory = observed['read_replenishment_inventory']
    policy = observed['read_replenishment_policy']
    assert inventory == {key: facts[key] for key in ('task_ref', 'environment_ref', 'inventory', 'purchase', 'arrivals', 'boundary')} | {'facts_hash': run['facts_hash']}
    assert policy == {'task_ref': task['public_id'], 'facts_hash': run['facts_hash'], 'policy': facts['policy'],
                      'evidence_refs': [task['public_id'], environment['public_id']]}
    if decision['action'] == 'order':
        assert not facts['purchase']['id'] and int(decision['quantity']) == facts['inventory']['new_order_qty'] > 0
        assert int(decision['quantity']) * int(facts['policy']['unit_price_minor']) <= int(facts['policy']['max_purchase_minor'])
        assert facts['policy']['authorized'] and not facts['policy']['deadline_passed']
    elif decision['action'] == 'receive':
        arrival, = [item for item in facts['arrivals'] if item['arrival_ref'] == decision['arrival_ref']]
        assert arrival['status'] == 'pending' and arrival['quantity'] == decision['quantity']
        assert 0 < int(decision['quantity']) <= facts['purchase']['outstanding_qty']
        assert facts['purchase']['terms_match'] and facts['policy']['authorized'] and not facts['policy']['deadline_passed']
    else:
        assert decision['action'] == 'fail' and decision['quantity'] == '0' and decision['arrival_ref'] is None
        assert facts['inventory']['new_order_qty'] * int(facts['policy']['unit_price_minor']) > int(facts['policy']['max_purchase_minor'])
    proposals = [tool['args'] for output in outputs for tool in output['message']['tool_calls'] if tool['name'] == choice_name]
    assert proposals.count(decision) == 1
    assert any(item['kind'] == 'decision' and item['payload'] == choice for item in items)
    receipt = run['effect_receipt']
    assert receipt['run_ref'] == run['public_id'] and receipt['task_ref'] == task['public_id']
    assert receipt['action'] == decision['action'] and receipt['facts_before_hash'] == run['facts_hash']
    assert receipt['facts_after_hash'] == digest(receipt['facts_after']) and receipt['boundary'] == BOUNDARY
    assert any(item['kind'] == 'result' and item['payload'] == receipt for item in items)
    effect_event, = [event for event in events if event['kind'] == 'replenishment.native_effect_recorded']
    assert effect_event['payload']['receipt_hash'] == digest(receipt) and effect_event['payload']['effect'] == receipt['effect']
    failures = [item['payload'] for item in items if item['kind'] == 'failure']
    phases = [item['payload'].get('phase') for item in items if item['kind'] == 'checkpoint']
    crash_after = any(item.get('code') == 'intentional_process_exit_after_native_commit' for item in failures)
    crash_before = any(item.get('code') == 'intentional_process_exit_before_native_apply' for item in failures)
    rejection_markers = [item for item in items if item['kind'] == 'checkpoint' and item['payload'].get('phase') == 'decision_rejected_before_effect']
    correction = None
    if rejection_markers:
        marker, = rejection_markers
        assert crash_before and not crash_after and decision['action'] == 'fail' and len(calls) == 4
        assert marker['payload']['code'] == 'purchase_budget_exhausted'
        rejected, accepted = proposals
        assert accepted == choice and rejected['action'] == 'order' and rejected['quantity'] == '10'
        if choice_name == 'ReplenishmentDecision':
            assert all(rejected[key] == decision[key] for key in ('task_ref', 'facts_hash', 'evidence_refs'))
        assert rejected['arrival_ref'] is None
        required_cost = int(rejected['quantity']) * int(facts['policy']['unit_price_minor'])
        assert int(rejected['quantity']) == facts['inventory']['new_order_qty'] and required_cost > int(facts['policy']['max_purchase_minor'])
        assert '초과' in rejected['summary'] and '실패' in rejected['summary'], 'Preserve the original contradictory action and explanation'
        marker_index = items.index(marker)
        following_inputs = [item['payload'] for item in items[marker_index + 1:] if item['kind'] == 'model.input']
        following_outputs = [item['payload'] for item in items[marker_index + 1:] if item['kind'] == 'model.output']
        assert len(following_inputs) == len(following_outputs) == 1
        assert following_inputs[0] == inputs[-1] and following_outputs[0] == outputs[-1]
        feedback = [message['content'] for batch in following_inputs[0]['messages'] for message in batch if message['role'] == 'human']
        assert any('purchase_budget_exhausted' in text and 'No purchase or stock effect was committed' in text
                   and 'action MUST be "fail"' in text for text in feedback), 'The correcting model must receive the authoritative rejection'
        assert not any(item['kind'] == 'tool.start' and item['payload']['name'].startswith('read_replenishment_') for item in items[marker_index + 1:])
        tool_errors = [item['payload'] for item in items[:marker_index] if item['kind'] == 'tool.error']
        assert len(tool_errors) == 2 and all(starts[error['sdk_run_id']]['name'] == 'reconcile_replenishment_effect' for error in tool_errors)
        preapply_path = DIRECTORY / 'budget-preapply-snapshot.json'
        preapply = read(preapply_path)
        active = preapply['api']['active_run']
        assert active['run_ref'] == run['public_id'] and active['thread_ref'] == run['thread_ref']
        assert active['facts'] == facts and active['budget']['calls'] == 3 and active['budget']['unresolved_calls'] == 0
        assert active['budget']['used_or_held_micro_usd'] == sum(call['actual_micro_usd'] for call in calls[:3])
        assert not active['effect_receipt'] and not preapply['api']['purchase']['id']
        assert not preapply['native']['purchases'] and not preapply['native']['moves']
        assert preapply['api']['inventory']['onhand'] == 12
        rejected_log = DIRECTORY / '06-budget-checkpoint-recovery.stderr.log'
        assert 'RuntimeError: purchase_budget_exhausted' in rejected_log.read_text(encoding='utf-8')
        assert (DIRECTORY / '06-budget-checkpoint-recovery.exit.txt').read_text(encoding='utf-8-sig').strip() == '1'
        assert (DIRECTORY / '07-budget-correction-recovery.exit.txt').read_text(encoding='utf-8-sig').strip() == '0'
        correction = {'rejected_decision': rejected, 'accepted_decision': accepted, 'rejection_code': marker['payload']['code'],
            'required_purchase_minor': str(required_cost), 'permitted_purchase_minor': facts['policy']['max_purchase_minor'],
            'additional_model_calls': 1, 'same_run_and_thread': True, 'worker_versions': marker['payload']['worker_versions'],
            'preapply_snapshot': evidence(preapply_path), 'server_rejection_log': evidence(rejected_log),
            'first_recovery_exit_code': 1, 'corrected_recovery_exit_code': 0}
    else:
        assert proposals == [choice]
    if crash_after:
        apply_starts = [sid for sid, start in starts.items() if start['name'] == 'apply_replenishment_decision']
        assert len(apply_starts) == 1 and not any(end['sdk_run_id'] in apply_starts for end in ends)
        recovered = [end for end in ends if starts[end['sdk_run_id']]['name'] == 'reconcile_replenishment_effect']
        assert len(recovered) == 1 and tool_content(recovered[0])['effect_receipt'] == receipt
        assert 'commit_recovered_without_model' in phases
    elif crash_before and not correction:
        assert not any(start['name'] == 'apply_replenishment_decision' for start in starts.values())
        recovered = [end for end in ends if starts[end['sdk_run_id']]['name'] == 'reconcile_replenishment_effect']
        assert len(recovered) == 1 and tool_content(recovered[0])['effect_receipt'] == receipt
        assert 'decision_recovered_without_model' in phases
    else:
        applied = [end for end in ends if starts[end['sdk_run_id']]['name'] in ('apply_replenishment_decision', 'resume_replenishment_decision')]
        assert len(applied) == 1 and tool_content(applied[0]) == receipt
    if crash_before and not correction:
        assert any('recover' in str(phase) and 'model' in str(phase) for phase in phases)
    for index, item in enumerate(items):
        if item['kind'] == 'failure' and item['payload'] in failures:
            later_calls = sum(later['kind'] == 'model.input' for later in items[index + 1:])
            assert later_calls == (1 if correction else 0), 'Recovery exceeded its explicitly recorded model-call allowance'
    with psycopg.connect(RUNTIME_DSN, autocommit=True, prepare_threshold=0, row_factory=dict_row) as runtime:
        saver = PostgresSaver(runtime, serde=SERIALIZER)
        checkpoint = saver.get_tuple({'configurable': {'thread_id': run['thread_ref']}})
        assert checkpoint and not checkpoint.checkpoint.get('pending_sends')
        checkpoint_decision = checkpoint.checkpoint['channel_values']['structured_response']
        assert type(checkpoint_decision).__name__ == choice_name, 'Official checkpoint must restore the stable typed decision'
        assert checkpoint_decision.model_dump() == choice
        checkpoint_id = checkpoint.config['configurable']['checkpoint_id']
        if correction:
            persisted = [item['payload'] for item in items if item['kind'] == 'checkpoint' and item['payload'].get('phase') == 'decision_persisted']
            assert len(persisted) == 2
            original = saver.get_tuple({'configurable': {'thread_id': run['thread_ref'], 'checkpoint_id': persisted[0]['checkpoint_id']}})
            original_decision = original.checkpoint['channel_values']['structured_response']
            assert type(original_decision).__name__ == choice_name and original_decision.model_dump() == correction['rejected_decision']
            assert persisted[1]['checkpoint_id'] == checkpoint_id and persisted[0]['checkpoint_id'] != checkpoint_id
            correction.update(rejected_checkpoint_id=persisted[0]['checkpoint_id'], accepted_checkpoint_id=checkpoint_id)
    return {'run_ref': run['public_id'], 'task_ref': task['public_id'], 'goal_thread_ref': task['goal_thread_ref'],
        'thread_ref': run['thread_ref'], 'checkpoint_id': checkpoint_id, 'status': run['status'], 'result': decision,
        'effect_receipt': receipt, 'profile': run['profile'], 'sdk_versions': run['sdk_versions'],
        'model_calls': len(calls), 'calculated_micro_usd': sum(call['actual_micro_usd'] for call in calls),
        'calls': [{key: call[key] for key in ('public_id', 'status', 'response_id', 'input_tokens', 'output_tokens', 'actual_micro_usd', 'reserved_micro_usd', 'overrun')} for call in calls],
        'received_events': len(items), 'trace': items, 'trace_evidence': evidence(path), 'read_tool_evidence': observed,
        'crash_after_native_commit': crash_after, 'crash_before_native_apply': crash_before,
        'recovery_additional_model_calls': 1 if correction else 0, 'recovery_repeated_model': bool(correction),
        'rejected_proposal_and_bounded_correction': correction}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', choices=PHASES)
    parser.add_argument('--task')
    parser.add_argument('--budget-task')
    parser.add_argument('--test-summary', action='append', type=Path, default=[])
    args = parser.parse_args()
    fixture = read(DIRECTORY / 'fixture.json')
    if args.capture:
        capture(args.capture, args.task or fixture['task_ref'])
        return
    verify(args.task or fixture['task_ref'], args.budget_task, args.test_summary)


def verify(task_ref, budget_ref=None, test_summaries=()):
    fixture = read(DIRECTORY / 'fixture.json')
    assert task_ref == fixture['task_ref'] and fixture['company_id'] != 1
    snapshots = {phase: read(DIRECTORY / (phase + '-snapshot.json')) for phase in PHASES}
    budget_ref = budget_ref or snapshots['budget']['api']['task_ref']
    assert budget_ref != task_ref
    with database() as db:
        main = native_state(db, task_ref)
        budget = native_state(db, budget_ref)
        task, environment = main['task'], main['environment']
        assert task['id'] == fixture['task_id'] and environment['id'] == fixture['environment_id']
        assert task['company_id'] == environment['company_id'] == fixture['company_id']
        assert environment['product_id'] == fixture['product_id'] and environment['supplier_id'] == fixture['supplier_id']
        assert environment['warehouse_id'] == fixture['warehouse_id'] and environment['mode'] == 'virtual_erp'
        assert task['store_id'] == fixture['fixture_store_id'] and task['owner_id'] == fixture['operator_uid']
        assert int(task['initial_onhand']) == fixture['initial_onhand'] == 2 and int(task['target_qty']) == 12
        assert task['status'] == 'succeeded' and task['reason'] == 'stock_target_verified'
        assert not task['active_key'] and not task['active_run_id'] and task['completed_at'] and task['completion_evidence']
        assert budget['task']['environment_id'] == environment['id'] and budget['task']['status'] == 'failed'
        assert budget['task']['reason'] == 'budget_exhausted' and not budget['task']['purchase_id']
        assert int(budget['task']['target_qty']) == 22 and int(budget['task']['budget_minor']) == 5000
        assert not budget['purchases'] and not budget['arrivals'] and not budget['moves']
        runs = db.execute('SELECT * FROM smb_replenishment_run WHERE task_id=%s ORDER BY id', [task['id']]).fetchall()
        budget_runs = db.execute('SELECT * FROM smb_replenishment_run WHERE task_id=%s ORDER BY id', [budget['task']['id']]).fetchall()
        assert [run['result']['action'] for run in runs] == ['order', 'receive', 'receive']
        assert [run['result']['quantity'] for run in runs] == ['10', '6', '4']
        assert len(budget_runs) == 1 and budget_runs[0]['result']['action'] == 'fail'
        runtime = [verify_run(db, run, task, environment) for run in runs]
        runtime += [verify_run(db, run, budget['task'], environment) for run in budget_runs]
        assert len({run['thread_ref'] for run in runtime}) == 4
        assert all(run['thread_ref'] != run['goal_thread_ref'] for run in runtime)
        assert len({run['goal_thread_ref'] for run in runtime}) == 2
        assert runtime[0]['crash_after_native_commit'] and runtime[3]['crash_before_native_apply']
        assert runtime[0]['recovery_additional_model_calls'] == 0 and runtime[3]['recovery_additional_model_calls'] == 1
        assert sum(run['model_calls'] for run in runtime) == 13
        assert not runtime[1]['crash_after_native_commit'] and not runtime[2]['crash_after_native_commit']
        for current in (task, budget['task']):
            cohort = [run for run in runtime if run['task_ref'] == current['public_id']]
            assert sum(run['calculated_micro_usd'] for run in cohort) <= current['inference_cost_limit_micro'] == 24000
        assert all(run['calculated_micro_usd'] <= 6000 for run in runtime)
        purchase, = main['purchases']
        line, = main['lines']
        assert purchase['id'] == task['purchase_id'] and purchase['replenishment_task_id'] == task['id']
        assert purchase['company_id'] == line['company_id'] == fixture['company_id']
        assert purchase['state'] in ('purchase', 'done') and purchase['partner_id'] == fixture['supplier_id']
        assert purchase['picking_type_id'] == main['warehouse']['in_type_id']
        currency = db.execute('SELECT c.currency_id,r.name FROM res_company c JOIN res_currency r ON r.id=c.currency_id WHERE c.id=%s',
            [fixture['company_id']]).fetchone()
        assert purchase['currency_id'] == currency['currency_id'] and currency['name'] == 'KRW'
        assert float(purchase['amount_total']) == 10000 and float(line['price_unit']) == int(fixture['unit_price_minor']) == 1000
        assert line['product_id'] == fixture['product_id'] and float(line['product_qty']) == float(line['qty_received']) == 10
        assert float(line['price_subtotal']) == 10000 and not main['invoice_line_count'] and not budget['invoice_line_count']
        assert len(main['pickings']) == len(main['moves']) == len(main['arrivals']) == 2
        first, second = main['pickings']
        assert first['state'] == second['state'] == 'done' and second['backorder_id'] == first['id']
        assert not first['backorder_id'] and all(picking['date_done'] for picking in main['pickings'])
        for picking in main['pickings']:
            assert picking['company_id'] == fixture['company_id'] and picking['picking_type_id'] == main['warehouse']['in_type_id']
            assert picking['location_dest_id'] == main['warehouse']['lot_stock_id']
        assert [float(move['quantity']) for move in main['moves']] == [6, 4]
        for move in main['moves']:
            assert move['state'] == 'done' and move['company_id'] == fixture['company_id']
            assert move['product_id'] == fixture['product_id'] and move['purchase_line_id'] == line['id']
            assert move['location_dest_id'] == main['warehouse']['lot_stock_id'] and move['uom_id'] == line['uom_id']
        assert [int(arrival['quantity']) for arrival in main['arrivals']] == [6, 4]
        assert [arrival['picking_id'] for arrival in main['arrivals']] == [first['id'], second['id']]
        assert len({arrival['external_ref'] for arrival in main['arrivals']}) == 2
        assert all(arrival['status'] == 'received' and arrival['received_at'] for arrival in main['arrivals'])
        assert sum(float(quant['quantity']) for quant in main['quants']) == 12
        assert sum(float(quant['reserved_quantity']) for quant in main['quants']) == 0
        assert all(quant['company_id'] == fixture['company_id'] for quant in main['quants'])
        invoice_count = db.execute("SELECT count(*) AS n FROM account_move WHERE company_id=%s AND move_type IN ('in_invoice','in_refund')",
            [fixture['company_id']]).fetchone()['n']
        picking_email_count = db.execute("SELECT count(*) AS n FROM mail_message m WHERE m.model='stock.picking' AND m.res_id=ANY(%s) "
            "AND (m.message_type='email' OR EXISTS (SELECT 1 FROM mail_mail e WHERE e.mail_message_id=m.id))", [[first['id'], second['id']]]).fetchone()['n']
        assert invoice_count == picking_email_count == main['outgoing_or_email_message_count'] == budget['outgoing_or_email_message_count'] == 0
        supplier = db.execute('SELECT company_id,email,phone FROM res_partner WHERE id=%s', [fixture['supplier_id']]).fetchone()
        assert supplier['company_id'] == fixture['company_id'] and not supplier['email'] and not supplier['phone']
    phase_expectations = {'ordered': (2, 10, 0, 'waiting', 'delivery_pending'),
        'partial': (8, 4, 6, 'waiting', 'partial_receipt'), 'final': (12, 0, 10, 'succeeded', 'stock_target_verified'),
        'budget': (12, 0, 0, 'failed', 'budget_exhausted')}
    phase_evidence = []
    for phase, packet in snapshots.items():
        api, native = packet['api'], packet['native']
        stock, incoming, received, status, reason = phase_expectations[phase]
        expected_ref = budget_ref if phase == 'budget' else task_ref
        assert packet['phase'] == phase and api['task_ref'] == native['task']['public_id'] == expected_ref
        assert api['status'] == native['task']['status'] == status and api['reason'] == native['task']['reason'] == reason
        assert api['inventory']['onhand'] == api['inventory']['free'] == stock and api['inventory']['incoming'] == incoming
        assert api['purchase']['received_qty'] == received and api['boundary'] == BOUNDARY
        assert sum(float(quant['quantity']) for quant in native['quants']) == stock
        assert not native['invoice_line_count'] and not native['outgoing_or_email_message_count']
        if phase != 'budget':
            assert api['purchase']['id'] == purchase['id'] and api['purchase']['ordered_qty'] == 10
            assert api['purchase']['amount_minor'] == '10000' and api['purchase']['outstanding_qty'] == 10 - received
            assert len(native['purchases']) == 1 and native['purchases'][0]['id'] == purchase['id']
            assert sum(float(move['quantity']) for move in native['moves'] if move['state'] == 'done') == received
            assert len([picking for picking in native['pickings'] if picking['state'] == 'done']) == (0 if phase == 'ordered' else 1 if phase == 'partial' else 2)
            if phase == 'partial':
                backorder, = [picking for picking in native['pickings'] if picking['state'] not in ('done', 'cancel')]
                assert backorder['backorder_id'] == first['id']
        else:
            assert not api['purchase']['id'] and not native['purchases'] and not native['moves']
        ui_path, image_path = DIRECTORY / ('ui-' + phase + '.json'), DIRECTORY / ('ui-' + phase + '.png')
        ui = read(ui_path)
        assert expected_ref in ui['text'] and str(native['task']['id']) in ui['url']
        labels = {'delivery_pending': '가상 도착 대기', 'partial_receipt': '부분 입고 · 잔량 대기',
                  'stock_target_verified': '목표 재고 확인 완료', 'budget_exhausted': '발주 허용액 부족'}
        assert reason in ui['text'] or labels[reason] in ui['text']
        for label, value in (('목표 재고', 22 if phase == 'budget' else 12), ('현재 재고', stock), ('사용 가능한 재고', stock),
                             ('예정 입고', incoming), ('발주에서 받은 수량', received)):
            assert re.search(re.escape(label) + r'\s+' + str(value) + r'(?:\s|$)', ui['text']), 'Screen differs: ' + phase + '/' + label
        assert image_path.read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
        phase_evidence.append({'phase': phase, 'expected_onhand': stock, 'expected_incoming': incoming,
            'expected_received': received, 'status': status, 'reason': reason,
            'api_and_native_snapshot': evidence(DIRECTORY / (phase + '-snapshot.json')), 'screen_text': evidence(ui_path), 'screen_image': evidence(image_path)})
    assert task['completion_evidence'] == runtime[2]['effect_receipt']['facts_after']
    assert runtime[3]['effect_receipt']['effect'] == {'goal_succeeded': False, 'failure_reason': 'budget_exhausted'}
    checks = []
    for path in test_summaries:
        summary = read(path)
        assert summary['passed'] and summary.get('process_exit_code', 0) == 0
        assert summary.get('failed', 0) == summary.get('errors', 0) == 0
        if 'log' in summary:
            log_path = Path(summary['log'])
            if not log_path.is_absolute():
                log_path = (path.parent if len(log_path.parts) == 1 else ROOT) / log_path
            assert sha(log_path) == summary['log_sha256']
        checks.append({'summary': summary, **evidence(path)})
    final_sources = source_versions()
    report = {'passed': True, 'verified_at': datetime.now(timezone.utc).isoformat(), 'task_ref': task_ref, 'budget_task_ref': budget_ref,
        'fixture': fixture, 'runtime': runtime, 'model_calls': sum(run['model_calls'] for run in runtime),
        'received_events': sum(run['received_events'] for run in runtime),
        'calculated_micro_usd': sum(run['calculated_micro_usd'] for run in runtime),
        'native_final': main, 'native_budget_failure': budget, 'phase_evidence': phase_evidence, 'test_evidence': checks,
        'final_source_versions': final_sources, 'per_run_code_sha256': {run['run_ref']: run['sdk_versions']['code_sha256'] for run in runtime},
        'last_run_matches_final_source': runtime[-1]['sdk_versions']['code_sha256'] == final_sources['code_sha256'],
        'native_purchase_count': 1, 'native_done_receipt_count': 2, 'native_onhand': 12,
        'native_invoice_count': invoice_count, 'outgoing_or_email_message_count': 0,
        'boundary': dict(BOUNDARY, llm='real gpt-6-luna', external_trace_export=False,
            actual_provider_invoice_checked=False, operational_monitoring_active=False),
        'verification_scope': {'local_trace_to_full_received_payload': True, 'model_tool_feedback_to_frozen_facts': True,
            'official_typed_checkpoint_to_decision': True, 'native_effects_to_db_and_api': True,
            'screen_text_to_db_and_api': True, 'screenshots_recorded': True, 'screenshot_pixels_automatically_semantically_verified': False,
            'unresolved_inflight_model_restart': 'blocked; no blind retry',
            'automatic_retry_after_settled_failure': 'explicit terminal failure; no blind automatic retry',
            'positive_commit_recovery_additional_model_calls': 0,
            'budget_invalid_proposal_correction_additional_model_calls': 1,
            'healthy_preapply_zero_model_recovery_actual_model_case': False}}
    encoded = json.dumps(report, ensure_ascii=False, indent=2, default=str) + '\n'
    # Public refs and synthetic facts only; inspect output without loading any model credential.
    assert not re.search(r'sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}', encoded)
    outputs = [DIRECTORY / 'verification.json', ROOT / 'docs/implementation/agentic-smb-os/verification-replenishment.json']
    for path in outputs:
        path.write_text(encoded, encoding='utf-8')
    print(json.dumps({'passed': True, 'model_calls': report['model_calls'], 'received_events': report['received_events'],
        'calculated_micro_usd': report['calculated_micro_usd'], 'files': [evidence(path) for path in outputs]}))
    return report


if __name__ == '__main__':
    main()
