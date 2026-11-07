"""Bounded expression evaluation and nested retry routing; no Python execution or Odoo imports."""

import ast
import copy
import math

if __package__:
    from .inventory_control_contract import PREDICATES, role_map as legacy_roles, template as legacy_template
else:
    from inventory_control_contract import PREDICATES, role_map as legacy_roles, template as legacy_template

REGISTRY_VERSION = 'inventory-expressions@1'
FIELDS = {
    'inventory.free': 'number', 'inventory.onhand': 'number', 'inventory.target': 'number',
    'inventory.incoming': 'number', 'inventory.new_order_qty': 'number',
    'purchase.outstanding_qty': 'number', 'purchase.ordered_qty': 'number', 'purchase.received_qty': 'number',
    'purchase.state': 'state', 'policy.unit_price_minor': 'number', 'policy.max_purchase_minor': 'number',
    'policy.authorized': 'bool', 'policy.deadline_passed': 'bool',
    'delivery.pending_count': 'number', 'delivery.pending_qty': 'number',
}
EXPRESSIONS = {
    'stock_shortage': 'inventory.free < inventory.target or purchase.outstanding_qty > 0',
    'purchase_budget': 'inventory.new_order_qty * policy.unit_price_minor <= policy.max_purchase_minor',
    'delivery_waiting': 'policy.authorized and not policy.deadline_passed and purchase.state == "purchase" and purchase.outstanding_qty > 0 and delivery.pending_count == 0',
}


def expression_tree(expression):
    if not isinstance(expression, str) or not 1 <= len(expression) <= 256:
        raise ValueError('inventory_expression_length')
    try:
        tree = ast.parse(expression, mode='eval').body
    except (SyntaxError, ValueError, RecursionError) as error:
        raise ValueError('inventory_expression_syntax') from error
    if len(list(ast.walk(tree))) > 96:
        raise ValueError('inventory_expression_complexity')

    def infer(node, depth=0):
        if depth > 12:
            raise ValueError('inventory_expression_complexity')
        path = ast.unparse(node) if isinstance(node, (ast.Attribute, ast.Name)) else None
        if path in FIELDS:
            return FIELDS[path]
        if isinstance(node, ast.Constant):
            if type(node.value) is bool:
                return 'bool'
            if type(node.value) is int and abs(node.value) <= 10**12:
                return 'number'
            if node.value is None or isinstance(node.value, str) and len(node.value) <= 64:
                return 'state'
        if isinstance(node, ast.BoolOp) and isinstance(node.op, (ast.And, ast.Or)):
            if all(infer(value, depth + 1) == 'bool' for value in node.values):
                return 'bool'
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            if infer(node.operand, depth + 1) == 'bool':
                return 'bool'
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            if infer(node.operand, depth + 1) == 'number':
                return 'number'
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult)):
            if infer(node.left, depth + 1) == infer(node.right, depth + 1) == 'number':
                return 'number'
        if isinstance(node, ast.Compare):
            types = [infer(value, depth + 1) for value in [node.left, *node.comparators]]
            for index, op in enumerate(node.ops):
                if not isinstance(op, (ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE)):
                    break
                if types[index] != types[index + 1] or (types[index] != 'number' and not isinstance(op, (ast.Eq, ast.NotEq))):
                    break
            else:
                return 'bool'
        raise ValueError('inventory_expression_type_or_operation')

    if infer(tree) != 'bool':
        raise ValueError('inventory_expression_boolean_required')
    return tree


def evaluate_expression(expression, facts):
    tree = expression_tree(expression)
    pending = [arrival for arrival in facts['arrivals'] if arrival['status'] == 'pending']
    values = {key: facts[section][name] for key in FIELDS if (section := key.split('.')[0]) != 'delivery'
              for name in [key.split('.')[1]]}
    for key, kind in FIELDS.items():
        if key.startswith('delivery.'):
            values[key] = len(pending) if key.endswith('count') else sum(int(row['quantity']) for row in pending)
        elif kind == 'number':
            value = values[key]
            if isinstance(value, str) and value.isascii() and value.isdigit():
                value = int(value)
            if type(value) not in (int, float) or abs(value) > 10**15 or not math.isfinite(value) or int(value) != value:
                raise ValueError('inventory_expression_fact_type')
            values[key] = int(value)
        elif kind == 'bool' and type(values[key]) is not bool:
            raise ValueError('inventory_expression_fact_type')
        elif kind == 'state' and values[key] is not None and not isinstance(values[key], str):
            raise ValueError('inventory_expression_fact_type')
    referenced = {}

    def evaluate(node):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, (ast.Attribute, ast.Name)):
            path = ast.unparse(node)
            referenced[path] = values[path]
            return values[path]
        if isinstance(node, ast.BoolOp):
            return all(evaluate(value) for value in node.values) if isinstance(node.op, ast.And) else any(evaluate(value) for value in node.values)
        if isinstance(node, ast.UnaryOp):
            return not evaluate(node.operand) if isinstance(node.op, ast.Not) else -evaluate(node.operand)
        if isinstance(node, ast.BinOp):
            left, right = evaluate(node.left), evaluate(node.right)
            result = left + right if isinstance(node.op, ast.Add) else left - right if isinstance(node.op, ast.Sub) else left * right
            if abs(result) > 10**18:
                raise ValueError('inventory_expression_numeric_limit')
            return result
        left = evaluate(node.left)
        for op, right_node in zip(node.ops, node.comparators):
            right = evaluate(right_node)
            passed = (left == right if isinstance(op, ast.Eq) else left != right if isinstance(op, ast.NotEq)
                else left < right if isinstance(op, ast.Lt) else left <= right if isinstance(op, ast.LtE)
                else left > right if isinstance(op, ast.Gt) else left >= right)
            if not passed:
                return False
            left = right
        return True

    result = evaluate(tree)
    return {'expression': expression, 'result': result, 'inputs': referenced, 'registry_version': REGISTRY_VERSION}


def evaluate_condition(node, facts):
    result = evaluate_expression(node['config']['expression'], facts)
    role = node['config']['role']
    return dict(result, predicate=role, port=PREDICATES[role][0 if result['result'] else 1][0])


def projected_definition(definition):
    result = copy.deepcopy(definition)
    result['schema_version'] = 4
    loops = {node['id']: node for node in result['nodes'] if node['kind'] == 'loop'}
    result['nodes'] = [node for node in result['nodes'] if node['kind'] != 'loop']
    for node in result['nodes']:
        if node['kind'] == 'condition':
            node['config'] = {'predicate': node['config']['role']}
        if node['kind'] == 'wait':
            node['config']['max_rechecks'] = min(12, node['config']['max_rechecks'])
    result['layout'] = {key: value for key, value in result['layout'].items() if key not in loops}
    edges = {(edge['from'], edge['port']): edge['to'] for edge in result['edges']}
    start = next(node['id'] for node in result['nodes'] if node['kind'] == 'start')
    first = edges[start, 'next']
    seen = set()
    while first in loops:
        if first in seen:
            raise ValueError('inventory_nested_topology')
        seen.add(first)
        first = edges[first, 'body']
    result['edges'] = [edge for edge in result['edges'] if edge['from'] not in loops and edge['to'] not in loops]
    wait = next(node['id'] for node in result['nodes'] if node['kind'] == 'wait')
    result['edges'] += [{'from': start, 'port': 'next', 'to': first}, {'from': wait, 'port': 'recheck', 'to': first}]
    return result


def role_map(definition):
    roles = legacy_roles(projected_definition(definition))
    loops = [node for node in definition['nodes'] if node['kind'] == 'loop']
    ordered, parent = [], None
    for _ in loops:
        node = next(node for node in loops if node['config']['parent_loop'] == parent)
        ordered.append(node['id'])
        parent = node['id']
    return dict(roles, loop_refs=ordered)


def initial_context(definition, frames=None, advance=False):
    refs = role_map(definition)['loop_refs']
    return {'frames': dict(frames or {ref: 0 for ref in refs}), 'advance': bool(advance)}


def loop_step(definition, node_ref, context):
    refs = role_map(definition)['loop_refs']
    node = next(node for node in definition['nodes'] if node['id'] == node_ref)
    position = refs.index(node_ref)
    frames = dict(context['frames'])
    before = dict(frames)
    if context['advance']:
        if frames[node_ref] >= node['config']['max_iterations']:
            port = 'exhausted'
        else:
            frames[node_ref] += 1
            for descendant in refs[position + 1:]:
                frames[descendant] = 0
            port = 'body'
    else:
        if position < len(refs) - 1 and frames[node_ref] == 0:
            frames[node_ref] = 1
        port = 'body'
    next_context = {'frames': frames, 'advance': context['advance'] and (port == 'exhausted' or position < len(refs) - 1)}
    return next_context, {'node_ref': node_ref, 'port': port, 'parent_loop': node['config']['parent_loop'],
        'max_iterations': node['config']['max_iterations'], 'iteration': frames[node_ref],
        'frames_before': before, 'frames_after': frames}


def route_to_agent(definition, facts, cursor, context):
    nodes = {node['id']: node for node in definition['nodes']}
    edges = {(edge['from'], edge['port']): edge['to'] for edge in definition['edges']}
    current, visited, branches, steps = cursor, [], [], []
    context = copy.deepcopy(context)
    for _ in range(32):
        visited.append(current)
        node = nodes[current]
        if node['kind'] in ('agent', 'wait', 'end'):
            return {'entry_node_ref': cursor, 'node_refs': visited, 'branches': branches, 'loop_steps': steps,
                'loop_context_after': context, 'agent_ref': current if node['kind'] == 'agent' else None,
                'wait_node_ref': current if node['kind'] == 'wait' else None}
        if node['kind'] == 'loop':
            context, output = loop_step(definition, current, context)
            steps.append(output)
            port = output['port']
        elif node['kind'] == 'condition':
            output = dict(evaluate_condition(node, facts), node_ref=current)
            branches.append(output)
            port = output['port']
        else:
            port = 'next' if node['kind'] == 'start' else 'success'
        current = edges[current, port]
    raise ValueError('inventory_nested_route_limit')


def template():
    definition = legacy_template()
    definition['schema_version'] = 5
    for node in definition['nodes']:
        if node['kind'] == 'condition':
            role = node['config']['predicate']
            node['config'] = {'role': role, 'expression': EXPRESSIONS[role]}
        if node['kind'] == 'wait':
            node['config']['max_rechecks'] = 4
    definition['nodes'][1:1] = [
        {'id': 'outer_loop', 'kind': 'loop', 'config': {'parent_loop': None, 'max_iterations': 2}},
        {'id': 'inner_loop', 'kind': 'loop', 'config': {'parent_loop': 'outer_loop', 'max_iterations': 2}},
    ]
    for edge in definition['edges']:
        if edge['from'] == 'start':
            edge['to'] = 'outer_loop'
        elif edge['from'] == 'wait' and edge['port'] == 'recheck':
            edge['to'] = 'inner_loop'
    definition['edges'] += [
        {'from': 'outer_loop', 'port': 'body', 'to': 'inner_loop'},
        {'from': 'outer_loop', 'port': 'exhausted', 'to': 'end'},
        {'from': 'inner_loop', 'port': 'body', 'to': 'inventory'},
        {'from': 'inner_loop', 'port': 'exhausted', 'to': 'outer_loop'},
    ]
    definition['layout'].update(outer_loop={'x': 320, 'y': -100}, inner_loop={'x': 600, 'y': -100})
    return definition
