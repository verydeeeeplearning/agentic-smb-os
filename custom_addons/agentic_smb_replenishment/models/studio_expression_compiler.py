"""Schema5 extends the guarded inventory graph with typed expressions and structured loop nesting."""

import math

from odoo.addons.agentic_smb.models.control_record import digest
from odoo.addons.agentic_smb.models.tool_pack import pack_for_compiler
from ..inventory_expression_contract import REGISTRY_VERSION, expression_tree, projected_definition, role_map
from .replenishment import PACK_ID
from .studio_control_compiler import CONTROL_PROFILE, compile_definition as compile_control
from .studio_compiler import fail

COMPILER_VERSION = 'native-inventory-3'
EXPRESSION_PROFILE = dict(CONTROL_PROFILE, version='replenishment-nested-luna-1',
                          prompt_version='virtual-replenishment@3', tool_registry_version=REGISTRY_VERSION)


def compile_definition(definition, packs=None):
    pack_for_compiler(packs, PACK_ID)
    if (not isinstance(definition, dict) or type(definition.get('schema_version')) is not int
            or definition['schema_version'] != 5 or set(definition) != {'schema_version', 'workflow_type', 'nodes', 'edges', 'layout'}
            or not isinstance(definition['nodes'], list) or not 14 <= len(definition['nodes']) <= 16
            or not isinstance(definition['edges'], list) or not isinstance(definition['layout'], dict)):
        fail('inventory_expression_schema_required')
    nodes = definition['nodes']
    ids = [node.get('id') for node in nodes if isinstance(node, dict)]
    if len(ids) != len(nodes) or any(not isinstance(key, str) for key in ids) or len(set(ids)) != len(ids):
        fail('inventory_node_invalid')
    loops = [node for node in nodes if node.get('kind') == 'loop']
    if not 1 <= len(loops) <= 3 or len(nodes) != 13 + len(loops) or len(definition['edges']) != 17 + 2 * len(loops):
        fail('inventory_nested_cardinality')
    by_id = {node['id']: node for node in nodes}
    capacity = 1
    for node in nodes:
        if node.get('kind') == 'condition':
            config = node.get('config', {})
            if not isinstance(config, dict) or set(config) != {'role', 'expression'} or config['role'] not in ('stock_shortage', 'purchase_budget', 'delivery_waiting'):
                fail('inventory_expression_role_invalid', node['id'])
            try:
                expression_tree(config['expression'])
            except ValueError as error:
                fail(str(error), node['id'])
        elif node.get('kind') == 'loop':
            config = node.get('config', {})
            if (not isinstance(config, dict) or set(node) != {'id', 'kind', 'config'} or set(config) != {'parent_loop', 'max_iterations'}
                    or type(config['max_iterations']) is not int or not 1 <= config['max_iterations'] <= 6
                    or config['parent_loop'] is not None and (not isinstance(config['parent_loop'], str)
                        or config['parent_loop'] not in by_id or by_id[config['parent_loop']].get('kind') != 'loop')):
                fail('inventory_nested_loop_config', node['id'])
            capacity *= config['max_iterations']
    if capacity > 24:
        fail('inventory_nested_total_limit')
    try:
        roles = role_map(definition)
        projected = projected_definition(definition)
    except (KeyError, ValueError, TypeError, StopIteration):
        fail('inventory_nested_topology')
    if len(set(roles['loop_refs'])) != len(loops):
        fail('inventory_nested_topology')
    # The previous compiler checks every ordinary role/tool, branch merge and effect guard.
    normalized, _hash = compile_control(projected, packs)
    config = by_id[roles['wait']]['config']
    if type(config.get('max_rechecks')) is not int or config['max_rechecks'] != capacity:
        fail('inventory_nested_total_limit', roles['wait'])
    loop_refs = roles['loop_refs']
    expected = {(edge['from'], edge['port']): edge['to'] for edge in normalized['edges']}
    expected[roles['start'], 'next'] = loop_refs[0]
    expected[roles['wait'], 'recheck'] = loop_refs[-1]
    for index, ref in enumerate(loop_refs):
        expected[ref, 'body'] = loop_refs[index + 1] if index + 1 < len(loop_refs) else roles['first_read']
        expected[ref, 'exhausted'] = loop_refs[index - 1] if index else roles['end']
    try:
        actual = {(edge['from'], edge['port']): edge['to'] for edge in definition['edges'] if set(edge) == {'from', 'port', 'to'}}
    except (TypeError, KeyError):
        fail('inventory_connection_invalid')
    if len(actual) != len(definition['edges']) or actual != expected:
        fail('inventory_nested_topology')
    if set(definition['layout']) != set(ids):
        fail('inventory_layout_invalid')
    for ref, point in definition['layout'].items():
        if (not isinstance(point, dict) or set(point) != {'x', 'y'}
                or any(type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 10000 for value in point.values())):
            fail('inventory_layout_invalid', ref)
    # Reuse opaque ID validation for loop headers without weakening legacy reserved names.
    import re
    if any(not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', ref)
            or ref in ('messages', 'structured_response', 'result', 'evidence', 'receipt', 'verification',
                       'routes', 'control', 'loop_context', 'visits', '__start__', '__end__') for ref in ids):
        fail('inventory_node_invalid')
    order = [roles['start'], *loop_refs, *[node['id'] for node in normalized['nodes'] if node['id'] != roles['start']]]
    result = {'schema_version': 5, 'workflow_type': 'inventory_replenishment', 'nodes': [by_id[ref] for ref in order],
        'edges': [{'from': source, 'port': port, 'to': target} for (source, port), target in expected.items()],
        'layout': {ref: dict(definition['layout'][ref]) for ref in sorted(ids)}}
    return result, digest(result)
