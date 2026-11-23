"""Tool pack declarations, the pack registry and the per-database enablement rule.

A tool pack names the tools and evaluators a compiled workflow may use, the Odoo modules it needs, and how it runs.
Declarations are JSON files in a ``tool_packs`` folder of an Odoo module, so the Odoo module, the workers and the
control plane read the same facts. This file has no Odoo import and is tested without Odoo.

The registry is shared by the whole Python process, but one process can serve databases with different modules.
Whether a pack is on is therefore decided per database from the installed modules and the database setting
``agentic_smb.tool_packs``; see ``PackRegistry.enabled``.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

try:
    from .read_rules import check_arguments, check_schema
except ImportError:
    from read_rules import check_arguments, check_schema

SCHEMA_VERSION = 1
READ, ACTION = 'read', 'action'
# Effects a workflow tool may have. An external effect (a message to a supplier, a payment) is not among them: a pack may declare
# it only as the send tool of a generic pack, which the owner approves and the approval layer sends.
ACTION_EFFECTS = ('draft', 'synthetic', 'virtual')
# A send tool is the one tool that names an effect outside the database. A workflow can never hold it: only the approval layer may send.
EXTERNAL = 'external'
RUNTIMES = ('own', 'generic')
BASE_FIELDS = {'schema_version', 'pack_id', 'version', 'title', 'requires_modules', 'always_on', 'runtime', 'tools', 'evaluators'}
GENERIC_FIELDS = {'subject_fields', 'agent'}
AGENT_FIELDS = {'system_prompt', 'max_calls', 'decision_schema'}
MAX_SCHEMA_BYTES = 8000

PACK_ID = re.compile(r'[a-z][a-z0-9_]{1,31}\.[a-z][a-z0-9_]{1,31}')
TOOL_KEY = re.compile(r'[a-z][a-z0-9_.]{1,63}')
EVALUATOR_KEY = re.compile(r'[a-z][a-z0-9_]{1,63}@[1-9][0-9]{0,2}')
MODULE_NAME = re.compile(r'[a-z][a-z0-9_]{0,63}')
FIELD_NAME = re.compile(r'[a-z][a-z0-9_]{0,31}')


class PackError(ValueError):
    """A declaration or a request that the pack rules refuse. ``code`` is a fixed identifier."""

    def __init__(self, code, detail=''):
        self.code = code
        super().__init__(f'{code}: {detail}' if detail else code)


def _text(value, low, high):
    return isinstance(value, str) and low <= len(value.strip()) <= high


def _int(value, low, high):
    return type(value) is int and low <= value <= high


@dataclass(frozen=True)
class Tool:
    key: str
    kind: str
    effect: str
    summary: str
    sends: str = ''  # only a send tool has it: the key of the draft tool whose draft it sends
    function: str = ''
    arguments: dict | None = None
    max_rows: int = 0

    def checked_arguments(self, args):
        return check_arguments(self.arguments or {}, args)

    def to_dict(self):
        data = {'key': self.key, 'kind': self.kind, 'effect': self.effect, 'summary': self.summary}
        if self.sends:
            data['sends'] = self.sends
        if self.function:
            data['function'] = self.function
        if self.arguments is not None:
            data['arguments'] = self.arguments
            data['limits'] = {'max_rows': self.max_rows}
        return data


@dataclass(frozen=True)
class Evaluator:
    key: str
    summary: str

    def to_dict(self):
        return {'key': self.key, 'summary': self.summary}


def _tool(data):
    base = {'key', 'kind', 'effect', 'summary'}
    sends = isinstance(data, dict) and data.get('effect') == EXTERNAL
    if (not isinstance(data, dict) or not base <= set(data) <= base | {'sends', 'function', 'arguments', 'limits'}
            or ('sends' in data and not sends)):
        raise PackError('pack_tool_invalid')
    key, kind, effect, summary = data['key'], data['kind'], data['effect'], data['summary']
    if (not isinstance(key, str) or not TOOL_KEY.fullmatch(key) or kind not in (READ, ACTION)
            or not isinstance(effect, str) or not _text(summary, 1, 200)):
        raise PackError('pack_tool_invalid', str(key))
    if effect != 'none' if kind == READ else effect not in (*ACTION_EFFECTS, EXTERNAL):
        raise PackError('pack_effect_not_allowed', f'{key}: {effect}')
    function = data.get('function', '')
    if 'function' in data and (not isinstance(function, str) or not re.fullmatch(r'[a-z][a-z0-9_]{1,31}', function)):
        raise PackError('pack_tool_invalid', key)
    if 'arguments' in data or 'limits' in data:
        limits = data.get('limits')
        if (kind != READ or not function or not isinstance(limits, dict) or set(limits) != {'max_rows'}
                or not _int(limits['max_rows'], 1, 200)):
            raise PackError('pack_tool_invalid', key)
        try:
            args = check_schema(data.get('arguments'))
        except ValueError as error:
            raise PackError('pack_tool_invalid', key) from error
        return Tool(key, kind, effect, summary, function=function, arguments=args, max_rows=limits['max_rows'])
    if not sends:
        return Tool(key, kind, effect, summary, function=function)
    target = data.get('sends')
    if not isinstance(target, str) or not TOOL_KEY.fullmatch(target) or target == key:
        raise PackError('pack_external_sends_invalid', key)
    return Tool(key, kind, effect, summary, target, function)


def _evaluator(data):
    if not isinstance(data, dict) or set(data) != {'key', 'summary'}:
        raise PackError('pack_evaluator_invalid')
    if not isinstance(data['key'], str) or not EVALUATOR_KEY.fullmatch(data['key']) or not _text(data['summary'], 1, 200):
        raise PackError('pack_evaluator_invalid', str(data['key']))
    return Evaluator(data['key'], data['summary'])


def _agent(data):
    schema = data.get('decision_schema') if isinstance(data, dict) else None
    if (not isinstance(data, dict) or set(data) != AGENT_FIELDS or not _text(data['system_prompt'], 1, 4000)
            or not _int(data['max_calls'], 1, 4) or not isinstance(schema, dict)):
        raise PackError('pack_agent_invalid')
    properties, required = schema.get('properties'), schema.get('required')
    if (schema.get('type') != 'object' or schema.get('additionalProperties') is not False
            or not isinstance(properties, dict) or not properties or not isinstance(required, list)
            or any(not isinstance(name, str) or name not in properties for name in required)
            or len(json.dumps(schema, ensure_ascii=False).encode()) > MAX_SCHEMA_BYTES):
        raise PackError('pack_agent_invalid')
    return json.loads(json.dumps(data))


@dataclass(frozen=True)
class ToolPack:
    pack_id: str
    version: int
    title: str
    requires_modules: tuple
    always_on: bool
    runtime: str
    tools: tuple
    evaluators: tuple
    subject_fields: tuple = ()
    agent: object = None
    legacy_agent: object = None
    kind: str = ''

    @property
    def read_tool_keys(self):
        return tuple(tool.key for tool in self.tools if tool.kind == READ)

    @property
    def action_tool_keys(self):
        """The actions a workflow may hold. The send tool is not one of them."""
        return tuple(tool.key for tool in self.tools if tool.kind == ACTION and tool.effect != EXTERNAL)

    @property
    def send_tool(self):
        return next((tool for tool in self.tools if tool.effect == EXTERNAL), None)

    @property
    def evaluator_keys(self):
        return tuple(item.key for item in self.evaluators)

    def allows_node(self, kind, config):
        """Whether ``config`` is exactly what a workflow node of this kind may hold: one field, naming a tool or an
        evaluator that this pack declares for that kind. Every compiler uses this single check."""
        if kind == READ:
            field, allowed = 'tool_key', self.read_tool_keys
        elif kind == ACTION:
            field, allowed = 'tool_key', self.action_tool_keys
        elif kind == 'verify':
            field, allowed = 'evaluator', self.evaluator_keys
        else:
            raise ValueError(f'a {kind} node names no tool or evaluator')
        return set(config) == {field} and config[field] in allowed

    def tool(self, key):
        return next((tool for tool in self.tools if tool.key == key), None)

    def to_dict(self):
        data = {'schema_version': SCHEMA_VERSION, 'pack_id': self.pack_id, 'version': self.version, 'title': self.title,
                'requires_modules': list(self.requires_modules), 'always_on': self.always_on, 'runtime': self.runtime,
                'tools': [tool.to_dict() for tool in self.tools], 'evaluators': [item.to_dict() for item in self.evaluators]}
        if self.runtime == 'generic':
            data.update(subject_fields=list(self.subject_fields), agent=json.loads(json.dumps(self.agent)))
            if self.legacy_agent is not None:
                data['legacy_agent'] = json.loads(json.dumps(self.legacy_agent))
        if self.kind:
            data['kind'] = self.kind
        return data

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            raise PackError('pack_fields_invalid')
        if type(data.get('schema_version')) is not int or data['schema_version'] != SCHEMA_VERSION:
            raise PackError('pack_schema_unsupported')
        runtime = data.get('runtime')
        kind = data.get('kind', '')
        if runtime not in RUNTIMES:
            raise PackError('pack_runtime_invalid')
        if kind not in ('', 'reads') or (kind == 'reads' and (runtime != 'own' or data.get('always_on') is not True)):
            raise PackError('pack_fields_invalid')
        expected = BASE_FIELDS | (GENERIC_FIELDS if runtime == 'generic' else set())
        missing = expected - set(data)
        if 'agent' in missing:
            raise PackError('pack_agent_invalid')
        if 'subject_fields' in missing:
            raise PackError('pack_subject_invalid')
        optional = {'kind'} | ({'legacy_agent'} if runtime == 'generic' else set())
        if missing or set(data) - expected - optional:
            raise PackError('pack_fields_invalid')
        pack_id, modules = data['pack_id'], data['requires_modules']
        if not isinstance(pack_id, str) or not PACK_ID.fullmatch(pack_id):
            raise PackError('pack_id_invalid', str(pack_id))
        if not _int(data['version'], 1, 1000) or not _text(data['title'], 1, 100) or type(data['always_on']) is not bool:
            raise PackError('pack_fields_invalid')
        if (not isinstance(modules, list) or len(set(modules)) != len(modules)
                or any(not isinstance(name, str) or not MODULE_NAME.fullmatch(name) for name in modules)):
            raise PackError('pack_modules_invalid')
        if not isinstance(data['tools'], list) or not isinstance(data['evaluators'], list):
            raise PackError('pack_fields_invalid')
        tools = tuple(_tool(item) for item in data['tools'])
        evaluators = tuple(_evaluator(item) for item in data['evaluators'])
        if len({tool.key for tool in tools}) != len(tools):
            raise PackError('pack_tool_duplicate')
        if len({item.key for item in evaluators}) != len(evaluators):
            raise PackError('pack_evaluator_duplicate')
        if kind == 'reads':
            if not tools or evaluators or any(tool.kind != READ or tool.arguments is None for tool in tools):
                raise PackError('pack_tools_required')
            return cls(pack_id, data['version'], data['title'], tuple(modules), data['always_on'], runtime, tools, evaluators,
                       kind=kind)
        if not any(tool.kind == READ for tool in tools) or not any(tool.kind == ACTION for tool in tools):
            raise PackError('pack_tools_required')
        senders = [tool for tool in tools if tool.effect == EXTERNAL]
        if senders and runtime != 'generic':
            raise PackError('pack_external_requires_generic')
        if len(senders) > 1:
            raise PackError('pack_external_duplicate')
        if senders and not any(tool.key == senders[0].sends and tool.kind == ACTION and tool.effect == 'draft' for tool in tools):
            raise PackError('pack_external_sends_invalid', senders[0].key)
        if not evaluators:
            raise PackError('pack_evaluators_required')
        subject_fields, agent, legacy_agent = (), None, None
        if runtime == 'generic':
            actions = [tool for tool in tools if tool.kind == ACTION and tool.effect != EXTERNAL]
            if len(actions) != 1 or actions[0].effect != 'draft':
                raise PackError('pack_generic_draft_required')
            fields = data['subject_fields']
            if (not isinstance(fields, list) or not 1 <= len(fields) <= 4 or len(set(fields)) != len(fields)
                    or any(not isinstance(name, str) or not FIELD_NAME.fullmatch(name) for name in fields)):
                raise PackError('pack_subject_invalid')
            subject_fields, agent = tuple(fields), _agent(data['agent'])
            if 'legacy_agent' in data:
                legacy_agent = _agent(data['legacy_agent'])
        return cls(pack_id, data['version'], data['title'], tuple(modules), data['always_on'], runtime,
                   tools, evaluators, subject_fields, agent, legacy_agent)


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PackError('pack_file_invalid', f'duplicate key {key}')
        result[key] = value
    return result


def load_pack_file(path):
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=_unique_pairs)
    except (OSError, ValueError) as error:
        if isinstance(error, PackError):
            raise
        raise PackError('pack_file_invalid', path.name) from error
    if not isinstance(data, dict):
        raise PackError('pack_file_invalid', path.name)
    pack = ToolPack.from_dict(data)
    if path.name != pack.pack_id + '.json':
        raise PackError('pack_file_name_mismatch', path.name)
    return pack


def pack_directory(module_file):
    """The ``tool_packs`` folder of the Odoo module that contains ``module_file``."""
    folder = Path(module_file).resolve().parent
    while not (folder / '__manifest__.py').exists():
        if folder == folder.parent:
            raise PackError('pack_module_not_found', str(module_file))
        folder = folder.parent
    return folder / 'tool_packs'


@dataclass(frozen=True)
class EnabledPacks:
    """The packs that are on for one database."""
    packs: tuple

    @classmethod
    def of(cls, packs):
        return cls(tuple(sorted(packs, key=lambda pack: pack.pack_id)))

    def has(self, pack_id):
        return any(pack.pack_id == pack_id for pack in self.packs)

    def require(self, pack_id):
        for pack in self.packs:
            if pack.pack_id == pack_id:
                return pack
        raise PackError('tool_pack_not_enabled', pack_id)


class PackRegistry:
    def __init__(self):
        self._packs, self._tool_owner, self._evaluator_owner = {}, {}, {}

    def register(self, pack):
        known = self._packs.get(pack.pack_id)
        if known is not None:
            if known != pack:
                raise PackError('pack_already_registered', pack.pack_id)
            return pack
        if any(tool.key in self._tool_owner for tool in pack.tools):
            raise PackError('pack_tool_key_taken', pack.pack_id)
        if any(item.key in self._evaluator_owner for item in pack.evaluators):
            raise PackError('pack_evaluator_key_taken', pack.pack_id)
        self._packs[pack.pack_id] = pack
        self._tool_owner.update({tool.key: pack.pack_id for tool in pack.tools})
        self._evaluator_owner.update({item.key: pack.pack_id for item in pack.evaluators})
        return pack

    def load_directory(self, directory):
        directory = Path(directory)
        return [self.register(load_pack_file(path)) for path in sorted(directory.glob('*.json'))] if directory.is_dir() else []

    def get(self, pack_id):
        return self._packs.get(pack_id)

    def packs(self):
        return tuple(self._packs[key] for key in sorted(self._packs))

    def pack_of_tool(self, key):
        return self._packs.get(self._tool_owner.get(key))

    def pack_of_evaluator(self, key):
        return self._packs.get(self._evaluator_owner.get(key))

    def enabled(self, installed_modules, entitled=None):
        """Packs that are on in a database with ``installed_modules``.

        ``entitled`` is the database setting: ``None`` when it is absent (every pack whose modules are installed is on,
        the local test mode), otherwise the list of pack ids the tenant's plan allows. Packs marked ``always_on`` need
        no entry.
        """
        if entitled is not None and (not isinstance(entitled, (list, tuple)) or any(not isinstance(item, str) for item in entitled)):
            raise PackError('tool_pack_setting_invalid')
        installed = set(installed_modules)
        return EnabledPacks.of(pack for pack in self._packs.values()
                               if set(pack.requires_modules) <= installed
                               and (pack.always_on or entitled is None or pack.pack_id in entitled))


REGISTRY = PackRegistry()


def register_module_packs(module_file, registry=None):
    """Register the packs declared next to the Odoo module that contains ``module_file``."""
    return (registry or REGISTRY).load_directory(pack_directory(module_file))
