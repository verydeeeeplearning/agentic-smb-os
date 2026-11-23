"""Strict schema4 structure; only the registered deferred edge can form a cycle."""

import math
import re

from odoo.addons.agentic_smb.api.records import digest, money
from odoo.addons.agentic_smb.api.registries import pack_for_compiler
from odoo.addons.agentic_smb.api.records import LIMITS
from ..inventory_control_contract import CONDITION_REGISTRY_VERSION, PREDICATES, WAIT_PORTS, role_map, template as template
from .replenishment import PACK_ID, PROFILE, quantity
from .studio_compiler import fail

COMPILER_VERSION = 'native-inventory-2'
CONTROL_PROFILE = dict(PROFILE, version='replenishment-conditional-luna-1',
                       prompt_version='virtual-replenishment@2', tool_registry_version=CONDITION_REGISTRY_VERSION)
REGULAR_PORTS = {'start': 'next', 'read': 'success', 'agent': 'proposed', 'action': 'result', 'verify': 'checked'}


def ports(node):
    if node['kind'] == 'condition':
        return PREDICATES[node['config']['predicate']]
    if node['kind'] == 'wait':
        return WAIT_PORTS
    if node['kind'] == 'end':
        return []
    return [(REGULAR_PORTS[node['kind']], '다음 단계')]


def compile_definition(definition, packs=None):
    pack = pack_for_compiler(packs, PACK_ID)
    if (not isinstance(definition, dict) or set(definition) != {'schema_version', 'workflow_type', 'nodes', 'edges', 'layout'}
            or type(definition.get('schema_version')) is not int or definition['schema_version'] != 4
            or definition['workflow_type'] != 'inventory_replenishment'):
        fail('inventory_control_schema_required')
    nodes, edges, layout = definition['nodes'], definition['edges'], definition['layout']
    if not isinstance(nodes, list) or len(nodes) != 13 or not isinstance(edges, list) or len(edges) != 17:
        fail('inventory_control_graph_size')
    by_id, counts, predicates, reads = {}, {}, [], []
    for node in nodes:
        if (not isinstance(node, dict) or set(node) != {'id', 'kind', 'config'}
                or not isinstance(node['id'], str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', node['id'])
                or node['id'] in ('messages', 'structured_response', 'result', 'evidence', 'receipt', 'verification', 'routes', 'control', '__start__', '__end__')
                or node['id'] in by_id or node['kind'] not in (*REGULAR_PORTS, 'condition', 'wait', 'end')
                or not isinstance(node['config'], dict)):
            fail('inventory_node_invalid', node.get('id') if isinstance(node, dict) else None)
        key, kind, config = node['id'], node['kind'], node['config']
        by_id[key], counts[kind] = node, counts.get(kind, 0) + 1
        if kind == 'start':
            if set(config) != {'target_qty', 'budget_minor'}:
                fail('inventory_node_config', key)
            quantity(config['target_qty'])
            if money(config['budget_minor']) > LIMITS['replenishment.max_budget_minor']:
                fail('inventory_node_config', key)
        elif kind == 'read':
            if not pack.allows_node(kind, config):
                fail('inventory_node_config', key)
            reads.append(config['tool_key'])
        elif kind == 'agent':
            if set(config) != {'instruction'} or not isinstance(config['instruction'], str) or not 1 <= len(config['instruction'].strip()) <= 1200:
                fail('inventory_node_config', key)
        elif kind == 'condition':
            if set(config) != {'predicate'} or not isinstance(config['predicate'], str) or config['predicate'] not in PREDICATES:
                fail('inventory_predicate_invalid', key)
            predicates.append(config['predicate'])
        elif kind == 'wait':
            if (set(config) != {'interval_seconds', 'max_rechecks'} or type(config['interval_seconds']) is not int
                    or not 5 <= config['interval_seconds'] <= 3600 or type(config['max_rechecks']) is not int
                    or not 1 <= config['max_rechecks'] <= 12):
                fail('inventory_wait_bounds', key)
        elif kind == 'action' and not pack.allows_node(kind, config):
            fail('inventory_node_config', key)
        elif kind == 'verify' and not pack.allows_node(kind, config):
            fail('inventory_node_config', key)
        elif kind == 'end' and config:
            fail('inventory_node_config', key)
    if (any(counts.get(kind) != count for kind, count in {'start': 1, 'read': 2, 'condition': 3, 'agent': 3,
            'action': 1, 'verify': 1, 'wait': 1, 'end': 1}.items()) or sorted(predicates) != sorted(PREDICATES)
            or sorted(reads) != sorted(pack.read_tool_keys)):
        fail('inventory_control_cardinality')
    actual = {}
    for edge in edges:
        if (not isinstance(edge, dict) or set(edge) != {'from', 'port', 'to'}
                or not isinstance(edge['from'], str) or not isinstance(edge['port'], str) or not isinstance(edge['to'], str)
                or edge['from'] not in by_id or edge['to'] not in by_id
                or edge['port'] not in [key for key, _label in ports(by_id[edge['from']])]
                or (edge['from'], edge['port']) in actual):
            fail('inventory_connection_invalid')
        actual[edge['from'], edge['port']] = edge['to']
    try:
        roles = role_map(definition)
        first, second = roles['first_read'], roles['second_read']
        if {first, second} != {roles['read_inventory'], roles['read_policy']}:
            fail('inventory_control_topology')
        if {roles['execute_agent'], roles['complete_agent'], roles['budget_fail_agent']} != {node['id'] for node in nodes if node['kind'] == 'agent'}:
            fail('inventory_control_topology')
        links = [(roles['start'], 'next', first), (first, 'success', second), (second, 'success', roles['stock_condition']),
            (roles['stock_condition'], 'shortage', roles['budget_condition']), (roles['stock_condition'], 'sufficient', roles['complete_agent']),
            (roles['budget_condition'], 'within', roles['delivery_condition']), (roles['budget_condition'], 'exceeded', roles['budget_fail_agent']),
            (roles['delivery_condition'], 'waiting', roles['wait']), (roles['delivery_condition'], 'ready', roles['execute_agent']),
            *((roles[agent], 'proposed', roles['action']) for agent in ('execute_agent', 'complete_agent', 'budget_fail_agent')),
            (roles['action'], 'result', roles['verify']), (roles['verify'], 'checked', roles['wait']),
            (roles['wait'], 'done', roles['end']), (roles['wait'], 'recheck', first), (roles['wait'], 'exhausted', roles['end'])]
        if actual != {(source, port): target for source, port, target in links}:
            fail('inventory_control_topology')
    except (KeyError, StopIteration):
        fail('inventory_control_topology')
    if not isinstance(layout, dict) or set(layout) != set(by_id):
        fail('inventory_layout_invalid')
    for key, point in layout.items():
        if (not isinstance(point, dict) or set(point) != {'x', 'y'}
                or any(type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 10000 for value in point.values())):
            fail('inventory_layout_invalid', key)
    order = [roles[key] for key in ('start', 'first_read', 'second_read', 'stock_condition', 'budget_condition',
        'delivery_condition', 'execute_agent', 'complete_agent', 'budget_fail_agent', 'action', 'verify', 'wait', 'end')]
    normalized = {'schema_version': 4, 'workflow_type': 'inventory_replenishment', 'nodes': [by_id[key] for key in order],
        'edges': [{'from': source, 'port': port, 'to': target} for source, port, target in links],
        'layout': {key: dict(layout[key]) for key in sorted(layout)}}
    return normalized, digest(normalized)
