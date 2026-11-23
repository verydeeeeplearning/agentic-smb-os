"""Read and validate the immutable workflow catalog and schema-7 definitions."""

import json
import math
import operator
import re
from dataclasses import dataclass
from pathlib import Path

CATALOG = 'flow-steps@1'
SCHEMA = 7
MAX_STEPS = 32
MAX_CALLS = 4
MAX_INPUT_BYTES = 16_000
_FILE = Path(__file__).with_name('contracts') / (CATALOG + '.json')
_LIMIT_FILE = Path(__file__).parents[1] / 'agentic_smb/contracts/platform-limits.json'
_REF = re.compile(r'[a-z][a-z0-9_-]{0,63}')
_ROLE = re.compile(r'R(?:[1-9]|1[0-3])')
_TIME = re.compile(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]')
_EVENT = re.compile(r'[a-z][a-z0-9_]{0,31}\.[a-z][a-z0-9_]{0,47}')
_COMPARE = {'<': operator.lt, '<=': operator.le, '>': operator.gt, '>=': operator.ge, '==': operator.eq, '!=': operator.ne}
MESSAGES = {
    'invalid_card': '단계 종류와 칸의 내용을 확인하세요.', 'unknown_step': '이 단계 종류를 지원하지 않습니다.',
    'invalid_slots': '단계에 필요한 칸을 확인하세요.', 'invalid_link': '연결할 단계를 확인하세요.',
    'invalid_branch': '조건의 값과 두 갈래를 확인하세요.', 'nested_branch': '두 갈래가 다시 합쳐진 뒤 다음 조건을 나누세요.',
    'cycle': '앞 단계로 돌아가는 연결을 지우세요.', 'unreachable': '시작부터 이 단계로 이어지는 경로가 필요합니다.',
    'decision_required': '이 단계에 도달하는 모든 경로에 금액과 범위를 정한 결정을 넣으세요.',
    'model_budget': 'Agent 단계의 호출 수와 입력 크기를 줄이세요.', 'invalid_trigger': '시작 조건을 확인하세요.',
}


@dataclass(frozen=True)
class FlowIssue:
    code: str
    step: str
    slot: str = ''

    @property
    def message(self):
        return MESSAGES[self.code]


class FlowError(ValueError):
    def __init__(self, code, step, slot=''):
        self.issue = FlowIssue(code, step, slot)
        super().__init__(f'{step}: {self.issue.message}')


def catalog():
    return json.loads(_FILE.read_text(encoding='utf-8'))['steps']


def _limits():
    return json.loads(_LIMIT_FILE.read_text(encoding='utf-8'))['limits']


def _identifier(value):
    return isinstance(value, str) and bool(_REF.fullmatch(value))


def _slot(rule, value, limits):
    kind = rule['type']
    if kind == 'choice':
        return isinstance(value, str) and value in rule['values']
    if kind == 'identifier':
        return _identifier(value)
    if kind == 'function':
        return isinstance(value, str) and bool(_ROLE.fullmatch(value))
    if kind == 'text':
        return isinstance(value, str) and rule.get('min', 0) <= len(value.strip()) <= rule['max'] and len(value) <= rule['max']
    if kind == 'integer':
        return type(value) is int and rule['min'] <= value <= rule['max']
    if kind == 'money':
        return type(value) is int and 0 <= value <= limits['replenishment.max_budget_minor']
    return False


def _fill_slots(step, values, definition, limits):
    if not isinstance(values, dict) or set(values) - definition.keys():
        raise FlowError('invalid_slots', step)
    filled = {}
    for name, rule in definition.items():
        value = values.get(name, rule.get('default'))
        if not _slot(rule, value, limits):
            raise FlowError('invalid_slots', step, name)
        filled[name] = value
    return filled


def check_trigger(trigger):
    if not isinstance(trigger, dict):
        raise FlowError('invalid_trigger', 'trigger')
    kind = trigger.get('kind')
    if kind == 'time':
        mode = trigger.get('mode')
        if mode == 'weekly':
            days = trigger.get('weekdays')
            if (set(trigger) == {'kind', 'mode', 'at', 'weekdays'} and isinstance(trigger['at'], str) and _TIME.fullmatch(trigger['at'])
                    and isinstance(days, list) and days and all(type(day) is int and 0 <= day < 7 for day in days) and len(set(days)) == len(days)):
                return {**trigger, 'weekdays': sorted(days)}
        if mode in ('interval', 'business_day_close') and set(trigger) == {'kind', 'mode', 'minutes'}:
            bounds = _limits()[f'schedule.{mode}_minutes']
            if type(trigger['minutes']) is int and bounds['min'] <= trigger['minutes'] <= bounds['max']:
                return dict(trigger)
    if kind == 'button' and set(trigger) == {'kind'}:
        return dict(trigger)
    if (kind in ('data', 'upload') and set(trigger) == {'kind', 'event'} and isinstance(trigger['event'], str)
            and _EVENT.fullmatch(trigger['event'])):
        return dict(trigger)
    raise FlowError('invalid_trigger', 'trigger')


def _when(step, branch):
    if not isinstance(branch, dict) or set(branch) != {'when', 'then', 'else'}:
        raise FlowError('invalid_branch', step)
    when = branch['when']
    if (not isinstance(when, dict) or set(when) != {'step', 'field', 'op', 'value'} or not _identifier(when['step'])
            or not _identifier(when['field']) or not isinstance(when['op'], str) or when['op'] not in _COMPARE
            or type(when['value']) not in (str, bool, int, float) or (isinstance(when['value'], str) and len(when['value']) > 160)
            or (type(when['value']) is float and not math.isfinite(when['value']))):
        raise FlowError('invalid_branch', step)
    for arm in ('then', 'else'):
        if not isinstance(branch[arm], list) or any(not _identifier(ref) for ref in branch[arm]) or len(set(branch[arm])) != len(branch[arm]):
            raise FlowError('invalid_branch', step)
    if set(branch['then']) & set(branch['else']):
        raise FlowError('invalid_branch', step)
    return when


def _edges(steps):
    transitions = {step_id: (step['next'],) for step_id, step in steps.items()}
    for step_id, step in steps.items():
        if step['kind'] != 'branch':
            continue
        branch = step['branch']
        transitions[step_id] = tuple(branch[path][0] if branch[path] else step['next'] for path in ('then', 'else'))
        for key in ('then', 'else'):
            for child, successor in zip(branch[key], [*branch[key][1:], step['next']]):
                if child in steps and steps[child]['kind'] == 'branch':
                    raise FlowError('nested_branch', child)
                if child not in steps or steps[child]['next'] != successor:
                    raise FlowError('invalid_branch', step_id)
    return transitions


def _validate_paths(steps, transitions, catalog_steps, start):
    active, order = set(), []
    parents = {ref: set() for ref in steps}

    def visit(ref):
        if ref in active:
            raise FlowError('cycle', ref)
        if ref in order:
            return
        active.add(ref)
        for successor in transitions[ref]:
            if successor is None:
                continue
            if successor not in steps:
                raise FlowError('invalid_link', ref)
            parents[successor].add(ref)
            visit(successor)
        active.remove(ref)
        order.append(ref)

    visit(start)
    missing = steps.keys() - set(order)
    if missing:
        raise FlowError('unreachable', sorted(missing)[0])
    approved, ancestors = {}, {}
    for ref in reversed(order):
        step = steps[ref]
        before = parents[ref]
        common = set.intersection(*(ancestors[parent] for parent in before)) if before else set()
        if step['kind'] == 'branch' and step['branch']['when']['step'] not in common:
            raise FlowError('invalid_branch', ref, 'when')
        limits = {scope: min((approved[parent][scope] for parent in before), default=-1) for scope in ('per_order', 'per_day')}
        config = step['config']
        if catalog_steps[step['kind']]['effect'] in ('money', 'external') and limits[config['scope']] < config['amount_minor']:
            raise FlowError('decision_required', ref)
        if step['kind'] == 'decision':
            limits[config['scope']] = max(limits[config['scope']], config['limit_minor'])
        approved[ref], ancestors[ref] = limits, common | {ref}


def validate(definition):
    if not isinstance(definition, dict) or set(definition) != {'schema_version', 'catalog', 'owner_function', 'trigger', 'steps'}:
        raise FlowError('invalid_card', 'trigger')
    owner, rows = definition['owner_function'], definition['steps']
    if (type(definition['schema_version']) is not int or definition['schema_version'] != SCHEMA or definition['catalog'] != CATALOG
            or not isinstance(owner, str) or not _ROLE.fullmatch(owner)
            or not isinstance(rows, list) or not 1 <= len(rows) <= MAX_STEPS):
        raise FlowError('invalid_card', 'trigger')
    trigger = check_trigger(definition['trigger'])
    types, limits = catalog(), _limits()
    steps, calls, total = {}, 0, 0
    for row in rows:
        if not isinstance(row, dict) or not _identifier(row.get('id')):
            raise FlowError('invalid_card', 'trigger')
        ref, kind = row['id'], row.get('kind')
        if not isinstance(kind, str) or kind not in types:
            raise FlowError('unknown_step', ref)
        keys = {'id', 'kind', 'config', 'next'} | ({'branch'} if kind == 'branch' else set())
        if set(row) != keys or ref in steps or (row['next'] is not None and not _identifier(row['next'])):
            raise FlowError('invalid_card', ref)
        if kind == 'trigger' and steps:
            raise FlowError('invalid_trigger', ref)
        config = _fill_slots(ref, row['config'], types[kind]['slots'], limits)
        if kind == 'branch':
            _when(ref, row['branch'])
        if kind == 'agent':
            calls += config['calls']
            total += config['input_bytes']
            if calls > MAX_CALLS or total > MAX_INPUT_BYTES:
                raise FlowError('model_budget', ref)
        steps[ref] = {**row, 'config': config}
    transitions = _edges(steps)
    _validate_paths(steps, transitions, types, next(iter(steps)))
    return {**definition, 'trigger': trigger, 'steps': list(steps.values())}


def next_step(step, outputs):
    branch = step.get('branch')
    if branch is None:
        return step['next']
    when = branch['when']
    try:
        actual = outputs[when['step']][when['field']]
        wanted = when['value']
        same = type(actual) is type(wanted) or (type(actual) in (int, float) and type(wanted) in (int, float))
        if not same:
            raise ValueError
        outcome = _COMPARE[when['op']](actual, wanted)
    except (KeyError, TypeError, ValueError) as error:
        raise FlowError('invalid_branch', step['id'], 'when') from error
    selected = branch['then' if outcome else 'else']
    return selected[0] if selected else step['next']
