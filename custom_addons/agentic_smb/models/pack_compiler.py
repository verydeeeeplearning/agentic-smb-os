"""Compile a workflow made of one tool pack's tools; unsupported graph features fail closed.

``smb-pack-1`` serves every pack whose declaration says ``runtime: generic``. The graph is one line:
start, the pack's read tools (each exactly once), one Agent, the pack's draft tool, the pack's evaluator, end.
Tool and evaluator names come from the pack registry; this file names none of them.
"""

import re

from ..tool_pack_contract import PackError
from .agent_profile import I4_PROFILE
from .control_record import ControlError, digest
from .tool_pack import pack_for_compiler

COMPILER_VERSION = 'smb-pack-1'
SCHEMA_VERSION = 6
EXECUTION_MODE = 'pack_draft'
PORTS = {'start': 'next', 'read': 'success', 'agent': 'proposed', 'action': 'result', 'verify': 'checked'}
PACK_PROFILE = dict(I4_PROFILE, version='pack-luna-1', prompt_version='smb-pack-1', tool_registry_version='tool-packs@1')
RESERVED_IDS = ('messages', 'structured_response', 'result', 'evidence', 'facts', '__start__', '__end__')
DEFAULT_INSTRUCTION = '고정된 사실을 확인해 업무 초안을 한 번 작성합니다. 사실에 없는 내용은 쓰지 않습니다.'


def fail(code, status=422):
    raise ControlError(code, status)


def generic_pack(packs, pack_id):
    if not isinstance(pack_id, str):
        fail('pack_nodes_invalid')
    pack = pack_for_compiler(packs, pack_id)
    if pack.runtime != 'generic':
        fail('pack_runtime_unsupported')
    return pack


def template(pack_id, packs=None, instruction=DEFAULT_INSTRUCTION):
    pack = generic_pack(packs, pack_id)
    nodes = [{'id': 'start', 'kind': 'start', 'config': {}},
             *({'id': 'read_' + str(index + 1), 'kind': 'read', 'config': {'tool_key': key}} for index, key in enumerate(pack.read_tool_keys)),
             {'id': 'planner', 'kind': 'agent', 'config': {'instruction': instruction}},
             {'id': 'apply', 'kind': 'action', 'config': {'tool_key': pack.action_tool_keys[0]}},
             {'id': 'check', 'kind': 'verify', 'config': {'evaluator': pack.evaluator_keys[0]}},
             {'id': 'end', 'kind': 'end', 'config': {}}]
    return {'schema_version': SCHEMA_VERSION, 'pack_id': pack_id, 'nodes': nodes,
            'edges': [{'from': a['id'], 'port': PORTS[a['kind']], 'to': b['id']} for a, b in zip(nodes, nodes[1:])]}


def compile_definition(definition, packs=None):
    if (not isinstance(definition, dict) or set(definition) != {'schema_version', 'pack_id', 'nodes', 'edges'}
            or type(definition['schema_version']) is not int or definition['schema_version'] != SCHEMA_VERSION):
        fail('pack_schema_required')
    pack = generic_pack(packs, definition['pack_id'])
    nodes, edges = definition['nodes'], definition['edges']
    if not isinstance(nodes, list) or len(nodes) != 5 + len(pack.read_tool_keys) or not isinstance(edges, list) or len(edges) != len(nodes) - 1:
        fail('pack_nodes_invalid')
    by_id, counts, reads = {}, {}, []
    for node in nodes:
        if (not isinstance(node, dict) or set(node) != {'id', 'kind', 'config'} or not isinstance(node['id'], str)
                or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', node['id']) or node['id'] in RESERVED_IDS or node['id'] in by_id
                or node['kind'] not in (*PORTS, 'end') or not isinstance(node['config'], dict)):
            fail('pack_nodes_invalid')
        by_id[node['id']] = node
        kind, config = node['kind'], node['config']
        counts[kind] = counts.get(kind, 0) + 1
        if kind in ('start', 'end'):
            ok = not config
        elif kind == 'read':
            ok = pack.allows_node(kind, config)
            reads.append(config.get('tool_key'))
        elif kind == 'agent':
            ok = (set(config) == {'instruction'} and isinstance(config['instruction'], str)
                  and 1 <= len(config['instruction'].strip()) <= 1200)
        elif kind == 'action':
            ok = pack.allows_node(kind, config)
        else:
            ok = pack.allows_node(kind, config)
        if not ok:
            fail('pack_node_config')
    if (any(counts.get(kind) != 1 for kind in ('start', 'agent', 'action', 'verify', 'end'))
            or sorted(reads, key=str) != sorted(pack.read_tool_keys)):
        fail('pack_reads_required')
    outgoing, incoming = {}, {}
    for edge in edges:
        if (not isinstance(edge, dict) or set(edge) != {'from', 'port', 'to'} or edge['from'] not in by_id or edge['to'] not in by_id
                or edge['port'] != PORTS.get(by_id[edge['from']]['kind'])):
            fail('pack_edge_invalid')
        if edge['from'] in outgoing or edge['to'] in incoming:
            fail('pack_branch_not_supported')
        outgoing[edge['from']], incoming[edge['to']] = edge['to'], edge['from']
    start = next(node['id'] for node in nodes if node['kind'] == 'start')
    order, cursor = [], start
    while cursor not in order:
        order.append(cursor)
        if cursor not in outgoing:
            break
        cursor = outgoing[cursor]
    if len(order) != len(nodes) or by_id[order[-1]]['kind'] != 'end' or start in incoming or order[-1] in outgoing:
        fail('pack_unreachable_node')
    kinds = [by_id[key]['kind'] for key in order]
    if kinds != ['start', *['read'] * len(pack.read_tool_keys), 'agent', 'action', 'verify', 'end']:
        fail('pack_guard_order')
    ordered = [by_id[key] for key in order]
    normalized = {'schema_version': SCHEMA_VERSION, 'pack_id': pack.pack_id, 'nodes': ordered,
                  'edges': [{'from': a['id'], 'port': PORTS[a['kind']], 'to': b['id']} for a, b in zip(ordered, ordered[1:])]}
    return normalized, digest(normalized)


def bundle(definition, packs=None):
    """The immutable compiled asset: the normalized graph and the pack it was compiled against."""
    normalized, definition_hash = compile_definition(definition, packs)
    pack = generic_pack(packs, normalized['pack_id'])
    return {'definition': normalized, 'definition_hash': definition_hash, 'pack_id': pack.pack_id, 'pack_version': pack.version,
            'model_profile': dict(PACK_PROFILE), 'compiler_version': COMPILER_VERSION, 'execution_mode': EXECUTION_MODE}


__all__ = ['COMPILER_VERSION', 'PackError', 'bundle', 'compile_definition', 'template']
