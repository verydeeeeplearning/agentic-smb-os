"""Validate the registered native inventory workflow without accepting arbitrary code."""

import math
import re

from odoo.addons.agentic_smb.api.records import ControlError, digest, money
from odoo.addons.agentic_smb.api.registries import pack_for_compiler
from odoo.addons.agentic_smb.api.records import LIMITS
from .replenishment import PACK_ID, quantity

COMPILER_VERSION = 'native-inventory-1'
WORKFLOW_TYPE = 'inventory_replenishment'
PORTS = {'start': 'next', 'read': 'success', 'agent': 'proposed', 'action': 'result', 'verify': 'checked'}
ERROR_MESSAGES = {
    'inventory_schema_required': '지원하는 재고 워크플로 형식을 확인해 주세요.',
    'inventory_nodes_required': '시작·조회 두 개·Agent·실행·확인·종료의 일곱 단계를 연결해 주세요.',
    'inventory_node_invalid': '노드의 이름·종류·설정을 확인해 주세요.',
    'inventory_node_config': '선택한 노드의 설정을 확인해 주세요.',
    'inventory_reads_required': '재고 조회와 운영 기준 조회를 각각 한 번 연결해 주세요.',
    'inventory_connection_invalid': '연결할 수 있는 노드와 출력 지점을 확인해 주세요.',
    'inventory_branch_not_supported': '이번 재고 흐름은 각 단계의 다음 연결을 하나씩 지원합니다.',
    'inventory_unreachable_node': '모든 노드를 시작부터 종료까지 하나의 흐름으로 연결해 주세요.',
    'inventory_guard_order': '조회 두 단계 뒤에 Agent·실행·결과 확인·종료를 연결해 주세요.',
    'inventory_layout_invalid': '노드 위치를 저장할 수 없습니다. 화면을 다시 맞춰 주세요.',
    'tool_pack_not_enabled': '현재 플랜에서 재고 보충 도구 팩을 사용할 수 없습니다.',
}


def fail(code, node_ref=None):
    error = ControlError(code, 422)
    error.node_ref = node_ref
    raise error


def template():
    pack = pack_for_compiler(None, PACK_ID)
    reads, action, evaluator = pack.read_tool_keys, pack.action_tool_keys[0], pack.evaluator_keys[0]
    nodes = [
        {'id': 'start', 'kind': 'start', 'config': {'target_qty': '12', 'budget_minor': '20000'}},
        {'id': 'inventory', 'kind': 'read', 'config': {'tool_key': reads[0]}},
        {'id': 'policy', 'kind': 'read', 'config': {'tool_key': reads[1]}},
        {'id': 'planner', 'kind': 'agent', 'config': {'instruction': '가상 매장의 재고와 운영 기준을 확인해 목표 수량을 확보합니다. 예정 입고와 별도 도착 증거를 구분하고 실제 발주·입고 기록으로 결과를 확인해 주세요.'}},
        {'id': 'apply', 'kind': 'action', 'config': {'tool_key': action}},
        {'id': 'verify', 'kind': 'verify', 'config': {'evaluator': evaluator}},
        {'id': 'end', 'kind': 'end', 'config': {}},
    ]
    return {'schema_version': 3, 'workflow_type': WORKFLOW_TYPE, 'nodes': nodes,
        'edges': [{'from': left['id'], 'port': PORTS[left['kind']], 'to': right['id']}
                  for left, right in zip(nodes, nodes[1:])],
        'layout': {node['id']: {'x': 50 + (index % 3) * 280, 'y': 80 + (index // 3) * 220}
                   for index, node in enumerate(nodes)}}


def palette():
    pack = pack_for_compiler(None, PACK_ID)
    reads, action, evaluator = pack.read_tool_keys, pack.action_tool_keys[0], pack.evaluator_keys[0]
    return [
        {'kind': 'start', 'label': '업무 시작', 'default_config': {'target_qty': '12', 'budget_minor': '20000'}, 'port': 'next'},
        {'kind': 'read', 'label': '재고 조회', 'tool_key': reads[0], 'default_config': {'tool_key': reads[0]}, 'port': 'success'},
        {'kind': 'read', 'label': '운영 기준 조회', 'tool_key': reads[1], 'default_config': {'tool_key': reads[1]}, 'port': 'success'},
        {'kind': 'agent', 'label': 'Agent 판단', 'default_config': {'instruction': template()['nodes'][3]['config']['instruction']}, 'port': 'proposed'},
        {'kind': 'action', 'label': '발주·입고 실행', 'default_config': {'tool_key': action}, 'port': 'result'},
        {'kind': 'verify', 'label': '실제 결과 확인', 'default_config': {'evaluator': evaluator}, 'port': 'checked'},
        {'kind': 'end', 'label': '업무 종료', 'default_config': {}, 'port': None},
    ]


def compile_definition(definition, packs=None):
    pack = pack_for_compiler(packs, PACK_ID)
    if (not isinstance(definition, dict) or set(definition) != {'schema_version', 'workflow_type', 'nodes', 'edges', 'layout'}
            or type(definition['schema_version']) is not int or definition['schema_version'] != 3
            or definition['workflow_type'] != WORKFLOW_TYPE):
        fail('inventory_schema_required')
    nodes, edges, layout = definition['nodes'], definition['edges'], definition['layout']
    if not isinstance(nodes, list) or len(nodes) != 7 or not isinstance(edges, list) or len(edges) != 6:
        fail('inventory_nodes_required')
    by_id, counts, reads = {}, {}, []
    for node in nodes:
        if (not isinstance(node, dict) or set(node) != {'id', 'kind', 'config'}
                or not isinstance(node['id'], str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', node['id'])
                or node['id'] in ('messages', 'structured_response', 'result', 'evidence', 'receipt', 'verification', '__start__', '__end__')
                or node['id'] in by_id or node['kind'] not in (*PORTS, 'end') or not isinstance(node['config'], dict)):
            fail('inventory_node_invalid', node.get('id') if isinstance(node, dict) else None)
        key, kind, config = node['id'], node['kind'], node['config']
        by_id[key] = node
        counts[kind] = counts.get(kind, 0) + 1
        if kind == 'start':
            if set(config) != {'target_qty', 'budget_minor'}:
                fail('inventory_node_config', key)
            try:
                quantity(config['target_qty'])
                if money(config['budget_minor']) > LIMITS['replenishment.max_budget_minor']:
                    fail('inventory_node_config', key)
            except ControlError:
                fail('inventory_node_config', key)
        elif kind == 'read':
            if not pack.allows_node(kind, config):
                fail('inventory_node_config', key)
            reads.append(config['tool_key'])
        elif kind == 'agent':
            if set(config) != {'instruction'} or not isinstance(config['instruction'], str) or not 1 <= len(config['instruction'].strip()) <= 1200:
                fail('inventory_node_config', key)
        elif kind == 'action' and not pack.allows_node(kind, config):
            fail('inventory_node_config', key)
        elif kind == 'verify' and not pack.allows_node(kind, config):
            fail('inventory_node_config', key)
        elif kind == 'end' and config:
            fail('inventory_node_config', key)
    if any(counts.get(kind) != 1 for kind in ('start', 'agent', 'action', 'verify', 'end')) or sorted(reads) != sorted(pack.read_tool_keys):
        fail('inventory_reads_required')
    outgoing, incoming = {}, {}
    for edge in edges:
        if (not isinstance(edge, dict) or set(edge) != {'from', 'port', 'to'}
                or not isinstance(edge['from'], str) or not isinstance(edge['to'], str)
                or edge['from'] not in by_id or edge['to'] not in by_id
                or edge['port'] != PORTS.get(by_id[edge['from']]['kind'])):
            fail('inventory_connection_invalid')
        if edge['from'] in outgoing or edge['to'] in incoming:
            fail('inventory_branch_not_supported', edge['from'])
        outgoing[edge['from']], incoming[edge['to']] = edge['to'], edge['from']
    start = next(node['id'] for node in nodes if node['kind'] == 'start')
    order, cursor = [], start
    while cursor not in order:
        order.append(cursor)
        if cursor not in outgoing:
            break
        cursor = outgoing[cursor]
    if len(order) != 7 or by_id[order[-1]]['kind'] != 'end' or start in incoming or order[-1] in outgoing:
        fail('inventory_unreachable_node')
    if [by_id[key]['kind'] for key in order] != ['start', 'read', 'read', 'agent', 'action', 'verify', 'end']:
        fail('inventory_guard_order')
    if not isinstance(layout, dict) or set(layout) != set(by_id):
        fail('inventory_layout_invalid')
    for key, position in layout.items():
        if (not isinstance(position, dict) or set(position) != {'x', 'y'}
                or any(type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 10000 for value in position.values())):
            fail('inventory_layout_invalid', key)
    normalized = {'schema_version': 3, 'workflow_type': WORKFLOW_TYPE, 'nodes': [by_id[key] for key in order],
        'edges': [{'from': left, 'port': PORTS[by_id[left]['kind']], 'to': right} for left, right in zip(order, order[1:])],
        'layout': {key: dict(layout[key]) for key in sorted(layout)}}
    return normalized, digest(normalized)
