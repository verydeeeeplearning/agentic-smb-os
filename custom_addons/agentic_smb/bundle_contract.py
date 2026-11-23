"""The Odoo-side contract for bundle declarations. It can be read without Odoo."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


DOTTED = re.compile(r'[a-z][a-z0-9_]{1,31}\.[a-z][a-z0-9_]{1,31}')
NAME = re.compile(r'[a-z][a-z0-9_]{0,63}')
CONNECTOR = re.compile(r'[a-z][a-z0-9_]{1,31}')
LISTS = dict(modules=NAME, facts=NAME, provides_setup=NAME, preparations=NAME, widgets=DOTTED, decision_sources=DOTTED,
             requires=DOTTED, tool_packs=DOTTED, connectors=CONNECTOR, workflows=DOTTED, setup=NAME, covers=NAME)
KEYS = set(LISTS) | {'schema_version', 'bundle_id', 'title', 'version', 'core_api', 'checks', 'cross_checks',
                    'service_roles', 'services'}
RULE_ARGS = {'at_least': {'fact', 'value'}, 'at_most': {'fact', 'value'}, 'role_member': {'role'},
             'manager_present': set(), 'both_or_neither': {'facts'}, 'company_kr_taxes': set()}


class BundleError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _named(value, pattern):
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def _names(values, pattern):
    if (not isinstance(values, list) or any(not _named(value, pattern) for value in values)
            or len(values) != len(set(values))):
        raise BundleError('bundle_names_invalid')
    return tuple(values)


def _check(record, *, cross=False):
    rule = record.get('rule')
    if not isinstance(rule, str) or rule not in RULE_ARGS:
        raise BundleError('bundle_rule_unknown')
    if record.keys() != {'name', 'rule', 'lacking'} | RULE_ARGS[rule] | ({'with'} if cross else set()):
        raise BundleError('bundle_check_keys_invalid')
    if not _named(record['name'], NAME) or not isinstance(record['lacking'], str) or not record['lacking'].strip():
        raise BundleError('bundle_check_text_invalid')
    facts = _names([record['fact']] if 'fact' in record else record.get('facts', []), NAME)
    value = record.get('value', 0)
    if (type(value) is not int or value < 0 or ('role' in record and not _named(record['role'], NAME))
            or (rule == 'both_or_neither' and len(facts) != 2)):
        raise BundleError('bundle_rule_arguments_invalid')
    if cross and not _names(record['with'], DOTTED):
        raise BundleError('bundle_cross_partners_missing')
    return record['name']


@dataclass(frozen=True)
class BundleDeclaration:
    bundle_id: str
    title: str
    version: int
    core_api: int
    modules: tuple[str, ...]
    facts: tuple[str, ...]
    provides_setup: tuple[str, ...]
    preparations: tuple[tuple[str, str], ...]
    widgets: tuple[str, ...]
    decision_sources: tuple[str, ...]
    checks: tuple[str, ...]
    cross_checks: tuple[str, ...]

    @classmethod
    def from_record(cls, record, *, filename):
        if not isinstance(record, dict) or record.keys() - KEYS:
            raise BundleError('bundle_keys_invalid')
        bundle_id, title = record.get('bundle_id'), record.get('title')
        schema, version, api = (record.get(key) for key in ('schema_version', 'version', 'core_api'))
        if type(schema) is not int or schema != 1 or type(api) is not int or api < 1 or type(version) is not int or not 1 <= version <= 1000:
            raise BundleError('bundle_version_invalid')
        if not _named(bundle_id, DOTTED) or bundle_id != filename or not isinstance(title, str) or not 1 <= len(title.strip()) <= 100:
            raise BundleError('bundle_identity_invalid')
        lists = {field: _names(record.get(field, []), pattern) for field, pattern in LISTS.items() if field != 'preparations'}
        for field in ('preparations', 'checks', 'cross_checks', 'services', 'service_roles'):
            entries = record.get(field, [])
            if not isinstance(entries, list) or any(not isinstance(item, dict) for item in entries):
                raise BundleError('bundle_entries_invalid')
        checks = tuple(_check(item) for item in record.get('checks', []))
        cross_checks = tuple(_check(item, cross=True) for item in record.get('cross_checks', []))
        if len(checks) + len(cross_checks) != len(set(checks + cross_checks)):
            raise BundleError('bundle_check_duplicate')
        preparations = record.get('preparations', [])
        for prep in preparations:
            if (prep.keys() != {'name', 'label'} or not _named(prep['name'], NAME)
                    or not isinstance(prep['label'], str) or not prep['label'].strip()):
                raise BundleError('bundle_preparation_invalid')
        _names([row['name'] for row in preparations], NAME)
        return cls(bundle_id, title, version, api, lists['modules'], lists['facts'], lists['provides_setup'],
                   tuple((row['name'], row['label']) for row in preparations), lists['widgets'], lists['decision_sources'], checks, cross_checks)


def load_bundle_file(path):
    path = Path(path)
    try:
        record = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as error:
        raise BundleError('bundle_file_unreadable') from error
    return BundleDeclaration.from_record(record, filename=path.stem)


@dataclass(frozen=True)
class FactProvider:
    names: tuple[str, ...]
    read: Callable


@dataclass(frozen=True)
class SetupStep:
    run: Callable
    holds: Callable


@dataclass(frozen=True)
class RegisteredBundle:
    module: str
    declarations: tuple[BundleDeclaration, ...]
    facts: tuple[FactProvider, ...]
    setup: dict[str, SetupStep]


class BundleRegistry:
    def __init__(self):
        self._modules = {}

    def register(self, module, declarations, *, core_api, facts=(), setup=None):
        if not declarations or module in self._modules:
            raise BundleError('bundle_module_invalid')
        known = {row.bundle_id for bundle in self._modules.values() for row in bundle.declarations}
        ids = [row.bundle_id for row in declarations]
        if any(row.core_api != core_api for row in declarations):
            raise BundleError('bundle_core_api_mismatch')
        if len(ids) != len(set(ids)) or known.intersection(ids):
            raise BundleError('bundle_id_duplicate')
        providers = tuple(FactProvider(*fact) for fact in facts)
        provided_facts = [name for provider in providers for name in provider.names]
        declared_facts = {name for row in declarations for name in row.facts}
        declared_setup = {name for row in declarations for name in row.provides_setup}
        occupied_facts = {name for group in self._modules.values() for provider in group.facts for name in provider.names}
        occupied_setup = {name for group in self._modules.values() for name in group.setup}
        preparations = [name for row in declarations for name, _label in row.preparations]
        if len(preparations) != len(set(preparations)) or set(preparations) & self.preparations().keys():
            raise BundleError('bundle_preparation_duplicate')
        if (len(set(provided_facts)) != len(provided_facts) or set(provided_facts) != declared_facts
                or declared_facts & occupied_facts or any(not callable(provider.read) for provider in providers)):
            raise BundleError('bundle_fact_registration_invalid')
        if set(setup or {}) != declared_setup or declared_setup & occupied_setup:
            raise BundleError('bundle_setup_registration_invalid')
        steps = {name: SetupStep(*handlers) for name, handlers in (setup or {}).items()}
        if any(not (callable(step.run) and callable(step.holds)) for step in steps.values()):
            raise BundleError('bundle_setup_registration_invalid')
        self._modules[module] = RegisteredBundle(module, tuple(declarations), providers, steps)

    def enabled(self, installed):
        return tuple(bundle for name, bundle in self._modules.items() if name in installed)

    def preparations(self, installed=None):
        bundles = self._modules.values() if installed is None else self.enabled(installed)
        return {name: label for bundle in bundles for row in bundle.declarations for name, label in row.preparations}


REGISTRY = BundleRegistry()


def register_module_bundle(module_file, *, core_api, facts=(), setup=None):
    module_path = Path(module_file).resolve().parents[1]
    entries = tuple(load_bundle_file(path) for path in sorted((module_path / 'bundles').glob('*.json')))
    REGISTRY.register(module_path.name, entries, core_api=core_api, facts=facts, setup=setup)
