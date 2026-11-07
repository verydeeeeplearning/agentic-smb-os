"""Pure versioned inventory conditions shared by Odoo and the official SDK worker."""

CONDITION_REGISTRY_VERSION = 'inventory-conditions@1'
PREDICATES = {
    'stock_shortage': [('shortage', '보충·입고 확인 필요'), ('sufficient', '목표 충족')],
    'purchase_budget': [('within', '허용액 이내'), ('exceeded', '허용액 초과')],
    'delivery_waiting': [('waiting', '도착 대기'), ('ready', '판단 가능')],
}
WAIT_PORTS = [('done', '업무 종료'), ('recheck', '다음 시각에 재확인'), ('exhausted', '자동 재확인 상한')]


def evaluate_predicate(predicate, facts):
    inventory, purchase, policy = facts['inventory'], facts['purchase'], facts['policy']
    if predicate == 'stock_shortage':
        inputs = {'free': inventory['free'], 'target': inventory['target'], 'outstanding_qty': purchase['outstanding_qty']}
        port = 'shortage' if inputs['free'] < inputs['target'] or inputs['outstanding_qty'] > 0 else 'sufficient'
    elif predicate == 'purchase_budget':
        inputs = {'new_order_qty': inventory['new_order_qty'], 'unit_price_minor': int(policy['unit_price_minor']),
                  'max_purchase_minor': int(policy['max_purchase_minor'])}
        inputs['required_minor'] = inputs['new_order_qty'] * inputs['unit_price_minor']
        port = 'exceeded' if inputs['required_minor'] > inputs['max_purchase_minor'] else 'within'
    elif predicate == 'delivery_waiting':
        inputs = {'authorized': policy['authorized'], 'deadline_passed': policy['deadline_passed'],
                  'purchase_state': purchase['state'], 'outstanding_qty': purchase['outstanding_qty'],
                  'pending_arrival_refs': [arrival['arrival_ref'] for arrival in facts['arrivals'] if arrival['status'] == 'pending']}
        port = 'waiting' if (inputs['authorized'] and not inputs['deadline_passed']
            and inputs['purchase_state'] in ('purchase', 'done') and inputs['outstanding_qty'] > 0
            and not inputs['pending_arrival_refs']) else 'ready'
    else:
        raise ValueError('unsupported_inventory_predicate')
    return {'predicate': predicate, 'port': port, 'inputs': inputs}


def role_map(definition):
    nodes = definition['nodes']
    edges = {(edge['from'], edge['port']): edge['to'] for edge in definition['edges']}
    roles = {kind: next(node['id'] for node in nodes if node['kind'] == kind)
             for kind in ('start', 'action', 'verify', 'wait', 'end')}
    for tool, role in [('read_replenishment_inventory', 'read_inventory'), ('read_replenishment_policy', 'read_policy')]:
        roles[role] = next(node['id'] for node in nodes if node['kind'] == 'read' and node['config']['tool_key'] == tool)
    for predicate, role in [('stock_shortage', 'stock_condition'), ('purchase_budget', 'budget_condition'),
                            ('delivery_waiting', 'delivery_condition')]:
        roles[role] = next(node['id'] for node in nodes if node['kind'] == 'condition' and node['config']['predicate'] == predicate)
    roles['complete_agent'] = edges[roles['stock_condition'], 'sufficient']
    roles['budget_fail_agent'] = edges[roles['budget_condition'], 'exceeded']
    roles['execute_agent'] = edges[roles['delivery_condition'], 'ready']
    roles['first_read'] = edges[roles['start'], 'next']
    roles['second_read'] = edges[roles['first_read'], 'success']
    return roles


def route_to_agent(definition, facts, entry_node_ref=None):
    roles = role_map(definition)
    entry = entry_node_ref or roles['start']
    if entry not in (roles['start'], roles['first_read']):
        raise ValueError('invalid_inventory_entry')
    by_id = {node['id']: node for node in definition['nodes']}
    edges = {(edge['from'], edge['port']): edge['to'] for edge in definition['edges']}
    current, visited, branches = entry, [], []
    while current not in visited:
        visited.append(current)
        node = by_id[current]
        if node['kind'] in ('agent', 'wait', 'end'):
            return {'entry_node_ref': entry, 'node_refs': visited, 'branches': branches,
                    'agent_ref': current if node['kind'] == 'agent' else None,
                    'wait_node_ref': current if node['kind'] == 'wait' else None}
        if node['kind'] == 'condition':
            choice = dict(evaluate_predicate(node['config']['predicate'], facts), node_ref=current)
            branches.append(choice)
            port = choice['port']
        else:
            port = {'start': 'next', 'read': 'success'}[node['kind']]
        current = edges[current, port]
    raise ValueError('inventory_route_cycle')


def wait_port(goal_status, timer_count, max_rechecks):
    if goal_status in ('succeeded', 'failed', 'cancelled'):
        return 'done'
    return 'exhausted' if timer_count >= max_rechecks else 'recheck'


def template():
    nodes = [
        {'id': 'start', 'kind': 'start', 'config': {'target_qty': '12', 'budget_minor': '20000'}},
        {'id': 'inventory', 'kind': 'read', 'config': {'tool_key': 'read_replenishment_inventory'}},
        {'id': 'policy', 'kind': 'read', 'config': {'tool_key': 'read_replenishment_policy'}},
        {'id': 'stock_condition', 'kind': 'condition', 'config': {'predicate': 'stock_shortage'}},
        {'id': 'budget_condition', 'kind': 'condition', 'config': {'predicate': 'purchase_budget'}},
        {'id': 'delivery_condition', 'kind': 'condition', 'config': {'predicate': 'delivery_waiting'}},
        {'id': 'execute_agent', 'kind': 'agent', 'config': {'instruction': '가상 매장의 현재 재고·발주·도착 증거와 허용액을 확인해 필요한 발주 또는 입고를 판단합니다. 예정 입고를 실제 재고로 간주하지 않습니다.'}},
        {'id': 'complete_agent', 'kind': 'agent', 'config': {'instruction': '가상 매장의 실제 가용 재고가 목표 이상이고 발주 잔량이 없는지 확인해 완료를 판단합니다. 권한·기한과 서버의 처리 조건을 따릅니다.'}},
        {'id': 'budget_fail_agent', 'kind': 'agent', 'config': {'instruction': '필요 발주 금액이 가상 매장의 허용액을 초과했습니다. 새 발주 없이 예산 부족의 실패를 판단하고 수량·금액을 설명합니다.'}},
        {'id': 'apply', 'kind': 'action', 'config': {'tool_key': 'apply_replenishment_decision'}},
        {'id': 'verify', 'kind': 'verify', 'config': {'evaluator': 'native_stock_target@1'}},
        {'id': 'wait', 'kind': 'wait', 'config': {'interval_seconds': 30, 'max_rechecks': 3}},
        {'id': 'end', 'kind': 'end', 'config': {}},
    ]
    links = [('start', 'next', 'inventory'), ('inventory', 'success', 'policy'), ('policy', 'success', 'stock_condition'),
        ('stock_condition', 'shortage', 'budget_condition'), ('stock_condition', 'sufficient', 'complete_agent'),
        ('budget_condition', 'within', 'delivery_condition'), ('budget_condition', 'exceeded', 'budget_fail_agent'),
        ('delivery_condition', 'waiting', 'wait'), ('delivery_condition', 'ready', 'execute_agent'),
        ('execute_agent', 'proposed', 'apply'), ('complete_agent', 'proposed', 'apply'), ('budget_fail_agent', 'proposed', 'apply'),
        ('apply', 'result', 'verify'), ('verify', 'checked', 'wait'), ('wait', 'done', 'end'),
        ('wait', 'recheck', 'inventory'), ('wait', 'exhausted', 'end')]
    return {'schema_version': 4, 'workflow_type': 'inventory_replenishment', 'nodes': nodes,
        'edges': [{'from': source, 'port': port, 'to': target} for source, port, target in links],
        'layout': {key: {'x': x, 'y': y} for key, (x, y) in {
            'start': (40, 80), 'inventory': (320, 80), 'policy': (600, 80),
            'stock_condition': (40, 300), 'budget_condition': (320, 300), 'delivery_condition': (600, 300),
            'complete_agent': (40, 520), 'budget_fail_agent': (320, 520), 'execute_agent': (600, 520),
            'apply': (320, 720), 'verify': (600, 720), 'wait': (880, 720), 'end': (880, 940)}.items()}}
