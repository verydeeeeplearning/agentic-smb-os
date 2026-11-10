"""Compile a bounded, typed linear workflow; unsupported graph features fail closed."""

import re

from .control_record import ControlError, digest, identifier
from .knowledge import RETRIEVAL_PROFILE
from .tool_pack import pack_for_compiler

COMPILER_VERSION = 'smb-linear-1'
PACK_ID = 'core.synthetic'
PORTS = {'start': 'next', 'read': 'success', 'knowledge': 'success', 'agent': 'proposed', 'action': 'result', 'verify': 'checked'}


def template(index_refs, instruction='목표·정책과 승인 자료를 확인하고 근거를 인용해 합성 업무를 수행합니다.', query='합성 요청'):
    pack = pack_for_compiler(None, PACK_ID)
    nodes = [
        {'id': 'start', 'kind': 'start', 'config': {}},
        {'id': 'manual', 'kind': 'knowledge', 'config': {'slot': 'manual', 'query': query, 'top_k': 2}},
        {'id': 'planner', 'kind': 'agent', 'config': {'instruction': instruction}},
        {'id': 'apply', 'kind': 'action', 'config': {'tool_key': pack.action_tool_keys[0]}},
        {'id': 'check', 'kind': 'verify', 'config': {'evaluator': pack.evaluator_keys[0]}},
        {'id': 'end', 'kind': 'end', 'config': {}},
    ]
    return {'schema_version': 2, 'nodes': nodes,
            'edges': [{'from': a['id'], 'port': PORTS[a['kind']], 'to': b['id']} for a, b in zip(nodes, nodes[1:])],
            'knowledge_slots': [{'name': 'manual', 'index_refs': index_refs, 'retrieval_profile': RETRIEVAL_PROFILE}]}


def compile_definition(definition, packs=None):
    pack = pack_for_compiler(packs, PACK_ID)
    if not isinstance(definition, dict) or set(definition) != {'schema_version', 'nodes', 'edges', 'knowledge_slots'} or type(definition.get('schema_version')) is not int or definition['schema_version'] != 2:
        raise ControlError('unsupported_definition_schema', 422)
    nodes, edges, slots = definition['nodes'], definition['edges'], definition['knowledge_slots']
    if not isinstance(nodes, list) or not 6 <= len(nodes) <= 10 or not isinstance(edges, list) or len(edges) != len(nodes) - 1:
        raise ControlError('linear_graph_size', 422)
    if not isinstance(slots, list) or len(slots) != 1 or not isinstance(slots[0], dict) or set(slots[0]) != {'name', 'index_refs', 'retrieval_profile'}:
        raise ControlError('unsupported_knowledge_slots', 422)
    slot = slots[0]
    refs = slot['index_refs']
    if slot['name'] != 'manual' or slot['retrieval_profile'] != RETRIEVAL_PROFILE or not isinstance(refs, list) or not 1 <= len(refs) <= 4 or any(not isinstance(r, str) for r in refs) or len(set(refs)) != len(refs):
        raise ControlError('invalid_knowledge_binding', 422)
    for ref in refs:
        identifier(ref)
    by_id, counts = {}, {}
    for node in nodes:
        if not isinstance(node, dict) or set(node) != {'id', 'kind', 'config'}:
            raise ControlError('invalid_node_fields', 422)
        identifier(node['id'])
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', node['id']) or node['id'] in ('messages', 'structured_response', 'result'):
            raise ControlError('reserved_or_invalid_node_id', 422)
        kind, config = node['kind'], node['config']
        if not isinstance(kind, str) or kind not in (*PORTS, 'end') or not isinstance(config, dict):
            raise ControlError('unsupported_node_kind', 422)
        if node['id'] in by_id:
            raise ControlError('duplicate_node_id', 422)
        by_id[node['id']] = node
        counts[kind] = counts.get(kind, 0) + 1
        if kind in ('start', 'end') and config:
            raise ControlError('invalid_terminal_config', 422)
        if kind == 'read' and not pack.allows_node(kind, config):
            raise ControlError('unsupported_read_tool', 422)
        if kind == 'knowledge' and (set(config) != {'slot', 'query', 'top_k'} or config['slot'] != 'manual'
                or not isinstance(config['query'], str) or not 1 <= len(config['query'].strip()) <= 200
                or type(config['top_k']) is not int or not 1 <= config['top_k'] <= 3):
            raise ControlError('invalid_knowledge_node', 422)
        if kind == 'agent' and (set(config) != {'instruction'} or not isinstance(config['instruction'], str) or not 1 <= len(config['instruction'].strip()) <= 1200):
            raise ControlError('invalid_agent_node', 422)
        if kind == 'action' and not pack.allows_node(kind, config):
            raise ControlError('unsupported_action', 422)
        if kind == 'verify' and not pack.allows_node(kind, config):
            raise ControlError('unsupported_evaluator', 422)
    if any(counts.get(k) != 1 for k in ('start', 'end', 'agent', 'action', 'verify')) or not 1 <= counts.get('knowledge', 0) <= 2 or counts.get('read', 0) > 2:
        raise ControlError('required_node_cardinality', 422)
    outgoing, incoming = {}, {}
    for edge in edges:
        if not isinstance(edge, dict) or set(edge) != {'from', 'port', 'to'}:
            raise ControlError('invalid_edge', 422)
        source, target = edge['from'], edge['to']
        if source not in by_id or target not in by_id or edge['port'] != PORTS.get(by_id[source]['kind']):
            raise ControlError('invalid_edge_port', 422)
        if source in outgoing or target in incoming:
            raise ControlError('branching_not_supported', 422)
        outgoing[source], incoming[target] = target, source
    start = next(n['id'] for n in nodes if n['kind'] == 'start')
    order, cursor = [], start
    while cursor not in order:
        order.append(cursor)
        if cursor not in outgoing:
            break
        cursor = outgoing[cursor]
    if len(order) != len(nodes) or by_id[order[-1]]['kind'] != 'end' or start in incoming or order[-1] in outgoing:
        raise ControlError('cycle_or_unreachable_node', 422)
    ordered = [by_id[key] for key in order]
    if [n['kind'] for n in ordered][-4:] != ['agent', 'action', 'verify', 'end']:
        raise ControlError('guard_and_verification_order', 422)
    normalized = {'schema_version': 2, 'nodes': ordered,
                  'edges': [{'from': a['id'], 'port': PORTS[a['kind']], 'to': b['id']} for a, b in zip(ordered, ordered[1:])],
                  'knowledge_slots': [dict(slot, index_refs=sorted(refs))]}
    return normalized, digest(normalized)
