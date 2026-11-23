"""Reconcile one real-model portfolio scenario across independent sources and write a verification JSON.

Sources compared: the Odoo run and call records, the locally received trace (which Odoo acknowledged event by event), the
official LangGraph checkpoint, the native purchase documents, native stock and the shared-budget ledger.
Nothing here calls a model; a failed check exits with status 1 and is never rewritten as a pass.
"""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

import portfolio_worker
from i3_worker import RUNTIME_DSN
from platform_contract import protocol
from portfolio_schema import PortfolioChoice

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / '.local/smb-os/portfolio'
TRACES = ROOT / '.local/smb-os/monitor/traces'
DSN = 'postgresql://smb_os@127.0.0.1:54329/smb_os_dev'


class Report:
    def __init__(self):
        self.checks = []

    def check(self, name, ok, detail=None):
        self.checks.append({'check': name, 'passed': bool(ok), 'detail': detail})
        return bool(ok)


def trace_items(reference):
    path = TRACES / (reference + '.jsonl')
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()] if path.exists() else []


def verify_run(db, report, run, label):
    reference = run['public_id']
    items = trace_items(reference)
    sent = [item for item in items if 'kind' in item]
    acknowledged = {item['ack'] for item in items if 'ack' in item}
    report.check(label + ': every locally received trace event was acknowledged by Odoo',
                 sent and all(item['event_key'] in acknowledged for item in sent), {'events': len(sent)})
    odoo_events = db.execute('SELECT count(*) AS n FROM smb_control_event WHERE portfolio_run_id = %s '
                             "AND kind LIKE 'portfolio.agent.%%'", [run['id']]).fetchone()['n']
    report.check(label + ': Odoo holds the same number of agent events as the received trace', odoo_events == len(sent),
                 {'odoo': odoo_events, 'received_trace': len(sent)})
    tools = {item['payload']['result'].get('name') for item in sent if item['kind'] == 'tool.end'
             and isinstance(item['payload'].get('result'), dict)}
    report.check(label + ': both read tools were used', {'read_portfolio_shortages', 'read_portfolio_suppliers'} <= tools, sorted(tools))
    decisions = [item['payload'] for item in sent if item['kind'] == 'decision']
    expected = run['result']
    if run.get('decision_protocol') == protocol.CURRENT:
        expected = protocol.model_part(expected, PortfolioChoice.model_fields)
    report.check(label + ': the stored result equals the last decision the model returned',
                 bool(decisions) and decisions[-1] == expected)
    outputs = [item['payload'] for item in sent if item['kind'] == 'model.output']
    calls = db.execute('SELECT status, input_tokens, output_tokens, overrun FROM smb_replenishment_portfolio_call '
                       'WHERE run_id = %s', [run['id']]).fetchall()
    report.check(label + ': every call settled without overrun', calls and all(c['status'] == 'settled' and not c['overrun'] for c in calls),
                 {'calls': len(calls)})
    report.check(label + ': server usage equals the usage reported in the received trace',
                 (sum(c['input_tokens'] for c in calls), sum(c['output_tokens'] for c in calls))
                 == (sum(o['input_tokens'] for o in outputs), sum(o['output_tokens'] for o in outputs)),
                 {'server': [sum(c['input_tokens'] for c in calls), sum(c['output_tokens'] for c in calls)],
                  'trace': [sum(o['input_tokens'] for o in outputs), sum(o['output_tokens'] for o in outputs)]})
    report.check(label + ': the model named in the trace is the profile model',
                 {o.get('model', '').startswith(run['profile']['model']) for o in outputs} == {True}, run['profile']['model'])
    with psycopg.connect(RUNTIME_DSN, autocommit=True, row_factory=dict_row) as runtime:
        from langgraph.checkpoint.postgres import PostgresSaver
        checkpoint = PostgresSaver(runtime, serde=portfolio_worker.SERIALIZER).get_tuple(
            {'configurable': {'thread_id': run['thread_ref']}})
    stored = checkpoint.checkpoint['channel_values'].get('structured_response') if checkpoint else None
    report.check(label + ': the official checkpoint holds the same decision', stored is not None and stored.model_dump() == expected)
    return decisions[-1] if decisions else None


def onhand(db, product_id, company_id):
    return db.execute("SELECT coalesce(sum(q.quantity), 0) AS n FROM stock_quant q JOIN stock_location l ON l.id = q.location_id "
                      "WHERE q.product_id = %s AND l.usage = 'internal' AND l.company_id = %s", [product_id, company_id]).fetchone()['n']


def purchases(db, monitor_id):
    return db.execute('''
        SELECT t.id AS task_id, t.status, t.reason, t.replan_attempt, t.replan_of_id, t.selected_supplier_id, t.selected_unit_price_minor,
               t.public_id AS task_ref, e.product_id, po.name AS purchase, po.state AS purchase_state, po.partner_id,
               coalesce(sum(l.product_qty), 0) AS ordered, coalesce(sum(l.qty_received), 0) AS received, max(l.price_unit) AS price_unit
        FROM smb_replenishment_task t
        JOIN smb_replenishment_environment e ON e.id = t.environment_id
        LEFT JOIN purchase_order po ON po.id = t.purchase_id
        LEFT JOIN purchase_order_line l ON l.order_id = po.id
        WHERE t.monitor_line_id IN (SELECT id FROM smb_replenishment_monitor_line WHERE monitor_id = %s)
        GROUP BY t.id, e.product_id, po.id ORDER BY t.id''', [monitor_id]).fetchall()


def common(db, report, state, monitor):
    runs = db.execute('SELECT * FROM smb_replenishment_portfolio_run WHERE monitor_id = %s ORDER BY id', [monitor['id']]).fetchall()
    verified = [run for run in runs if run['status'] == 'verified']
    report.check('every verified decision came from the real model', verified and all(r['execution_kind'] == 'real' for r in verified),
                 {'verified_runs': len(verified)})
    for run in verified:
        verify_run(db, report, run, 'decision %d' % run['id'])
    holds = db.execute('SELECT state, amount_minor, released_reason FROM smb_replenishment_budget_hold WHERE monitor_id = %s',
                       [monitor['id']]).fetchall()
    committed = sum(int(h['amount_minor']) for h in holds if h['state'] == 'committed')
    reserved = sum(int(h['amount_minor']) for h in holds if h['state'] == 'reserved')
    total = int(monitor['shared_budget_minor'])
    report.check('committed plus reserved money never exceeds the shared budget', committed + reserved <= total,
                 {'total': total, 'committed': committed, 'reserved': reserved})
    rows = purchases(db, monitor['id'])
    live = [row for row in rows if row['status'] in ('waiting', 'active', 'succeeded') and row['purchase']]
    report.check('the committed ledger equals the live purchase documents (quantity times price)',
                 committed == sum(int(row['ordered'] * row['price_unit']) for row in live),
                 {'ledger': committed, 'purchases': sum(int(row['ordered'] * row['price_unit']) for row in live)})
    task_runs = db.execute("SELECT r.status, r.execution_kind FROM smb_replenishment_run r WHERE r.task_id IN "
                           "(SELECT id FROM smb_replenishment_task WHERE monitor_line_id IN "
                           "(SELECT id FROM smb_replenishment_monitor_line WHERE monitor_id = %s))", [monitor['id']]).fetchall()
    report.check('every task step ran with the real model and was verified', task_runs and all(
        r['status'] == 'verified' and r['execution_kind'] == 'real' for r in task_runs), {'task_runs': len(task_runs)})
    return runs, verified, rows, holds, total, committed


def scenario_a(db, report, state, monitor):
    runs, verified, rows, holds, total, committed = common(db, report, state, monitor)
    run = verified[-1]
    receipt, facts = run['effect_receipt'], run['facts']
    orders, held = receipt['orders'], receipt['holds']
    cost = sum(int(order['cost_minor']) for order in orders)
    report.check('the shortages together cost more than the budget, so a hold was unavoidable',
                 sum(int(item['needed_qty']) * min(int(c['unit_price_minor']) for c in item['candidates'])
                     for item in facts['lines']) > total)
    report.check('the ordered total fits the shared budget', cost <= total, {'orders': cost, 'budget': total})
    report.check('at least one product was held, with a stated reason', held and all(h.get('hold_reason') or h.get('reason') for h in held),
                 held)
    remaining = total - cost
    cheapest = {item['line_ref']: min(int(item['needed_qty']) * int(c['unit_price_minor']) for c in item['candidates'])
                for item in facts['lines']}
    report.check('every held product really did not fit in the money left after the orders',
                 all(cheapest[h['line_ref']] > remaining for h in held), {'left': remaining, 'held': [cheapest[h['line_ref']] for h in held]})
    report.check('orders and purchase documents agree', {o['task_ref'] for o in orders} == {r['task_ref'] for r in rows if r['purchase']}
                 and all(r['purchase_state'] == 'purchase' for r in rows))
    earlier = [r for r in runs if r['status'] == 'failed']
    return {'failed_attempts_before_success': [{'run': r['id'], 'code': (r['result'] or {}).get('code'),
            'profile': r['profile']['version']} for r in earlier]}


def scenario_replan(db, report, state, monitor, *, limit):
    runs, verified, rows, holds, total, committed = common(db, report, state, monitor)
    beans = state['products']['beans']['product_id']
    chain = [row for row in rows if row['product_id'] == beans]
    replans = [row for row in chain if row['replan_of_id']]
    by_id = {row['task_id']: row for row in chain}
    report.check('each replaced task is cancelled as superseded and its purchase is cancelled with nothing received',
                 all(by_id[r['replan_of_id']]['status'] == 'cancelled' and by_id[r['replan_of_id']]['reason'] == 'superseded_by_replan'
                     and by_id[r['replan_of_id']]['purchase_state'] == 'cancel' and by_id[r['replan_of_id']]['received'] == 0
                     for r in replans), {'replans': len(replans)})
    report.check('each replacement buys from another supplier than the one it replaced',
                 all(r['selected_supplier_id'] != by_id[r['replan_of_id']]['selected_supplier_id'] for r in replans))
    report.check('the replacement buys the whole need as a new purchase document', all(
        r['ordered'] == 10 and r['purchase'] != by_id[r['replan_of_id']]['purchase'] for r in replans))
    released = [h for h in holds if h['released_reason'] == 'superseded_by_replan']
    report.check('every replaced purchase gave its money back to the shared budget', len(released) == len(replans),
                 {'released_holds': len(released), 'replans': len(replans)})
    notices = db.execute("SELECT count(*) AS n FROM smb_replenishment_supply_notice WHERE kind = 'out_of_stock' AND environment_id IN "
                         "(SELECT environment_id FROM smb_replenishment_task WHERE id = ANY(%s))", [[r['task_id'] for r in chain]]).fetchone()['n']
    if not limit:
        report.check('exactly one stock-out was replanned once', len(replans) == 1 and notices == 1, {'replans': len(replans), 'notices': notices})
        final = chain[-1]
        report.check('the alternative purchase was received and stock was verified at the goal',
                     final['status'] == 'succeeded' and final['reason'] == 'stock_target_verified' and final['received'] == final['ordered'])
        for code, product in state['products'].items():
            goal = db.execute('SELECT l.target_qty FROM smb_replenishment_monitor_line l JOIN smb_replenishment_environment e ON e.id = l.environment_id '
                              'WHERE l.monitor_id = %s AND e.product_id = %s', [monitor['id'], product['product_id']]).fetchone()
            level = onhand(db, product['product_id'], monitor['company_id'])
            report.check('native stock of %s equals its goal after receipt' % code if code != 'cups' else 'cups stayed untouched',
                         (level == int(goal['target_qty'])) if code != 'cups' else level == 8, {'onhand': float(level)})
    else:
        report.check('two replans happened and no third one', len(replans) == 2 and max(r['replan_attempt'] for r in chain) == 2,
                     [r['replan_attempt'] for r in chain])
        report.check('three out-of-stock notices were recorded', notices == 3, {'notices': notices})
        line = db.execute("SELECT held_reason, observed->>'state' AS state FROM smb_replenishment_monitor_line l JOIN smb_replenishment_environment e "
                          'ON e.id = l.environment_id WHERE l.monitor_id = %s AND e.product_id = %s', [monitor['id'], beans]).fetchone()
        report.check('the third stock-out is held for the owner with reason replan_limit', (line['held_reason'], line['state']) == ('replan_limit', 'portfolio_held'), line)
        report.check('the third stock-out never reached the model: exactly two replanning decisions exist',
                     len([r for r in verified if any(o.get('kind') == 'replan' for o in r['effect_receipt']['orders'])]) == 2
                     and len(verified) == 3)
        last = chain[-1]
        report.check('the last purchase was left as it was and is not shown as a success',
                     last['purchase_state'] == 'purchase' and last['status'] == 'waiting' and last['received'] == 0)
        report.check('nothing was received and stock did not reach the goal',
                     onhand(db, state['products']['beans']['product_id'], monitor['company_id']) < 12)
    return {}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scenario', required=True, choices=['a', 'b', 'c'])
    args = parser.parse_args()
    state = json.loads((DIRECTORY / ('real-%s.json' % args.scenario)).read_text(encoding='utf-8'))
    report = Report()
    with psycopg.connect(DSN, autocommit=True, row_factory=dict_row) as db:
        monitor = db.execute('SELECT * FROM smb_replenishment_monitor WHERE public_id = %s', [state['monitor_ref']]).fetchone()
        extra = (scenario_a(db, report, state, monitor) if args.scenario == 'a'
                 else scenario_replan(db, report, state, monitor, limit=args.scenario == 'c'))
    failed = [item for item in report.checks if not item['passed']]
    result = {'scenario': args.scenario, 'monitor_ref': state['monitor_ref'], 'database': 'smb_os_dev',
              'generated_at': datetime.now(timezone.utc).isoformat(), 'passed': len(report.checks) - len(failed),
              'failed': len(failed), 'checks': report.checks, **extra,
              'boundary': {'mode': 'virtual_erp', 'real_supplier': False, 'real_payment': False, 'real_store': False}}
    path = DIRECTORY / ('verification-real-%s.json' % args.scenario)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str) + '\n', encoding='utf-8')
    for item in report.checks:
        print(('PASS ' if item['passed'] else 'FAIL ') + item['check'] + ('' if item['passed'] else '  ' + json.dumps(item['detail'], ensure_ascii=False, default=str)))
    print('%d passed, %d failed -> %s' % (result['passed'], result['failed'], path))
    raise SystemExit(1 if failed else 0)


if __name__ == '__main__':
    main()
