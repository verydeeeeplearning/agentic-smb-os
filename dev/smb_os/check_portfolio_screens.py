"""Read the monitor screen data of a real-model scenario the way the web client does, and compare it with the database.

This signs in as the scenario's generated owner on the isolated local server, loads the monitor form definition and reads its
fields with web_read. It checks the data and the field list the screen is built from; it does NOT render pixels.
"""

import argparse
import json
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
import requests

DIRECTORY = Path(__file__).resolve().parents[2] / '.local/smb-os/portfolio'
URL = 'http://127.0.0.1:8069'
MODEL = 'smb.replenishment.monitor'
NAME = {'fields': {'display_name': {}}}
SPEC = {
    'name': {}, 'enabled': {}, 'shared_budget_minor': {}, 'budget_remaining_minor': {}, 'budget_reserved_minor': {},
    'budget_committed_minor': {}, 'portfolio_cost_limit_micro': {},
    'line_ids': {'fields': {'environment_id': NAME, 'state': {}, 'held_reason': {}, 'current_priority': {},
                            'current_supplier_id': NAME, 'current_replan_attempt': {}, 'onhand_qty': {}, 'incoming_qty': {}}},
    'hold_ids': {'fields': {'task_id': NAME, 'state': {}, 'amount_minor': {}, 'released_reason_label': {}}},
    'portfolio_run_ids': {'fields': {'status': {}, 'execution_kind': {}, 'order_count': {}, 'replan_count': {}, 'hold_count': {},
                                     'decision_summary': {}}},
    'task_ids': {'fields': {'status': {}, 'reason': {}, 'selected_supplier_id': NAME, 'selected_unit_price_minor': {},
                            'portfolio_priority': {}, 'replan_attempt': {}, 'replan_of_id': NAME, 'purchase_id': NAME}},
}
VIEW_FIELDS = ('held_reason', 'current_priority', 'current_supplier_id', 'current_replan_attempt', 'released_reason_label',
               'order_count', 'replan_count', 'hold_count', 'decision_summary', 'replan_of_id', 'portfolio_priority')


def call(session, model, method, args=None, kwargs=None):
    response = session.post(URL + '/web/dataset/call_kw/%s/%s' % (model, method), json={
        'jsonrpc': '2.0', 'method': 'call', 'id': str(uuid4()),
        'params': {'model': model, 'method': method, 'args': args or [], 'kwargs': kwargs or {}}}, timeout=30)
    response.raise_for_status()
    packet = response.json()
    if 'error' in packet:
        raise SystemExit(json.dumps(packet['error'], ensure_ascii=False)[:600])
    return packet['result']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scenario', required=True, choices=['a', 'b', 'c'])
    args = parser.parse_args()
    state = json.loads((DIRECTORY / ('real-%s.json' % args.scenario)).read_text(encoding='utf-8'))
    credentials = json.loads((DIRECTORY / ('real-%s.credentials.json' % args.scenario)).read_text(encoding='utf-8'))
    session = requests.Session()
    login = session.post(URL + '/web/session/authenticate', json={'jsonrpc': '2.0', 'method': 'call', 'id': 1, 'params': {
        'db': 'smb_os_dev', 'login': credentials['login'], 'password': credentials['password']}}, timeout=30).json()
    if not login.get('result', {}).get('uid'):
        raise SystemExit('sign-in failed')
    company = state['company_id']
    context = {'allowed_company_ids': [company]}
    found = call(session, MODEL, 'search', [[['public_id', '=', state['monitor_ref']]]], {'context': context})
    views = call(session, MODEL, 'get_views', [], {'views': [[False, 'form']], 'context': context})
    arch = views['views']['form']['arch']
    read = call(session, MODEL, 'web_read', [found], {'specification': SPEC, 'context': context})[0]
    with psycopg.connect('postgresql://smb_os@127.0.0.1:54329/smb_os_dev', autocommit=True, row_factory=dict_row) as db:
        monitor = db.execute('SELECT id, shared_budget_minor FROM smb_replenishment_monitor WHERE public_id = %s', [state['monitor_ref']]).fetchone()
        holds = db.execute('SELECT state, amount_minor FROM smb_replenishment_budget_hold WHERE monitor_id = %s', [monitor['id']]).fetchall()
        runs = db.execute("SELECT status, effect_receipt FROM smb_replenishment_portfolio_run WHERE monitor_id = %s AND status = 'verified'",
                          [monitor['id']]).fetchall()
        lines = db.execute("SELECT held_reason, observed->>'state' AS state FROM smb_replenishment_monitor_line WHERE monitor_id = %s",
                           [monitor['id']]).fetchall()
        tasks = db.execute('SELECT count(*) AS n FROM smb_replenishment_task WHERE monitor_line_id IN '
                           '(SELECT id FROM smb_replenishment_monitor_line WHERE monitor_id = %s)', [monitor['id']]).fetchone()['n']
    committed = sum(int(h['amount_minor']) for h in holds if h['state'] == 'committed')
    reserved = sum(int(h['amount_minor']) for h in holds if h['state'] == 'reserved')
    checks = [
        ('the form definition lists every new column', all(field in arch for field in VIEW_FIELDS), [f for f in VIEW_FIELDS if f not in arch]),
        ('screen budget total equals the stored total', str(read['shared_budget_minor']) == monitor['shared_budget_minor']),
        ('screen committed money equals the ledger', int(read['budget_committed_minor']) == committed, [read['budget_committed_minor'], committed]),
        ('screen reserved money equals the ledger', int(read['budget_reserved_minor']) == reserved),
        ('screen remaining money is total minus committed and reserved',
         int(read['budget_remaining_minor']) == int(monitor['shared_budget_minor']) - committed - reserved, read['budget_remaining_minor']),
        ('screen hold rows equal the stored holds', len(read['hold_ids']) == len(holds), [len(read['hold_ids']), len(holds)]),
        ('screen decision rows equal the verified decisions', len(read['portfolio_run_ids']) >= len(runs)
         and sum(1 for r in read['portfolio_run_ids'] if r['status'] == 'verified') == len(runs)),
        ('screen order, replan and hold counts equal the stored receipts',
         (sum(r['order_count'] for r in read['portfolio_run_ids'] if r['status'] == 'verified'),
          sum(r['replan_count'] for r in read['portfolio_run_ids'] if r['status'] == 'verified'),
          sum(r['hold_count'] for r in read['portfolio_run_ids'] if r['status'] == 'verified'))
         == (sum(sum(1 for o in r['effect_receipt']['orders'] if o['kind'] == 'order') for r in runs),
             sum(sum(1 for o in r['effect_receipt']['orders'] if o['kind'] == 'replan') for r in runs),
             sum(len(r['effect_receipt']['holds']) for r in runs))),
        ('screen task history equals every stored task', len(read['task_ids']) == tasks, [len(read['task_ids']), tasks]),
        ('screen line states and hold reasons equal the stored lines',
         sorted((l['state'], l['held_reason'] or '') for l in read['line_ids'])
         == sorted((l['state'], l['held_reason'] or '') for l in lines)),
        ('every released hold shows a Korean reason label, never the raw code',
         all(h['released_reason_label'] and not h['released_reason_label'].isascii()
             for h in read['hold_ids'] if h['state'] == 'released')),
    ]
    result = {'scenario': args.scenario, 'method': 'web client JSON-RPC (get_views, web_read); no pixels rendered',
              'passed': sum(1 for c in checks if c[1]), 'failed': sum(1 for c in checks if not c[1]),
              'checks': [{'check': c[0], 'passed': bool(c[1]), 'detail': c[2] if len(c) > 2 else None} for c in checks],
              'screen': {'lines': [{'product': l['environment_id']['display_name'], 'state': l['state'], 'held_reason': l['held_reason'],
                                    'priority': l['current_priority'], 'supplier': (l['current_supplier_id'] or {}).get('display_name'),
                                    'replans': l['current_replan_attempt']} for l in read['line_ids']],
                         'budget': {k: read[k] for k in ('shared_budget_minor', 'budget_remaining_minor', 'budget_reserved_minor', 'budget_committed_minor')},
                         'released_reasons': [h['released_reason_label'] for h in read['hold_ids'] if h['released_reason_label']]}}
    path = DIRECTORY / ('screen-data-real-%s.json' % args.scenario)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str) + '\n', encoding='utf-8')
    for c in result['checks']:
        print(('PASS ' if c['passed'] else 'FAIL ') + c['check'] + ('' if c['passed'] else '  ' + json.dumps(c['detail'], ensure_ascii=False, default=str)))
    print('%d passed, %d failed -> %s' % (result['passed'], result['failed'], path))
    raise SystemExit(1 if result['failed'] else 0)


if __name__ == '__main__':
    main()
