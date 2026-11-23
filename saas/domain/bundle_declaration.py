"""Interpret the declarations that product addons ship."""

import re
from dataclasses import dataclass

from saas.domain.acceptance import AcceptanceItem, CheckResult, FAILED, _across, _acceptance_items, _counted, _judge
from saas.domain.errors import InvalidBundleError
from saas.domain.package import BundleCatalog, BundleSpec, CONNECTOR_ID, DOTTED_ID
from saas.domain.service_role import ServiceRole
from saas.domain.tool_pack import MODULE_NAME


_LISTS = dict(modules=MODULE_NAME, requires=DOTTED_ID, tool_packs=DOTTED_ID, connectors=CONNECTOR_ID,
              workflows=DOTTED_ID, setup=MODULE_NAME, provides_setup=MODULE_NAME,
              facts=MODULE_NAME, covers=MODULE_NAME, widgets=DOTTED_ID, decision_sources=DOTTED_ID)
_KEYS = set(_LISTS) | {'schema_version', 'bundle_id', 'title', 'version', 'core_api', 'checks', 'cross_checks',
                     'service_roles', 'services', 'preparations'}
_RULE_ARGS = {'at_least': {'fact', 'value'}, 'at_most': {'fact', 'value'}, 'role_member': {'role'},
              'manager_present': set(), 'both_or_neither': {'facts'}, 'company_kr_taxes': set()}
_WORKLOAD = re.compile(r'[a-z][a-z0-9-]{0,63}')


def _named(value, pattern):
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def _names(values, pattern):
    if (not isinstance(values, list) or any(not _named(value, pattern) for value in values)
            or len(set(values)) != len(values)):
        raise InvalidBundleError('bundle_names_invalid')
    return tuple(values)


def _entries(data, key):
    entries = data.get(key, [])
    if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
        raise InvalidBundleError('bundle_entries_invalid')
    return entries


@dataclass(frozen=True)
class CheckSpec:
    name: str
    rule: str
    lacking: str
    fact_names: tuple[str, ...] = ()
    value: int = 0
    role: str = ''
    with_bundles: tuple[str, ...] = ()

    @classmethod
    def read(cls, row, *, cross=False):
        rule = row.get('rule')
        if not isinstance(rule, str) or rule not in _RULE_ARGS:
            raise InvalidBundleError('bundle_rule_unknown')
        if row.keys() != {'name', 'rule', 'lacking'} | _RULE_ARGS[rule] | ({'with'} if cross else set()):
            raise InvalidBundleError('bundle_check_keys_invalid')
        if not _named(row['name'], MODULE_NAME) or not isinstance(row['lacking'], str) or not row['lacking'].strip():
            raise InvalidBundleError('bundle_check_text_invalid')
        if 'fact' in row:
            facts = _names([row['fact']], MODULE_NAME)
        else:
            facts = _names(row.get('facts', []), MODULE_NAME)
        value, role = row.get('value', 0), row.get('role', '')
        if (type(value) is not int or value < 0 or ('role' in row and not _named(role, MODULE_NAME))
                or (rule == 'both_or_neither' and len(facts) != 2)):
            raise InvalidBundleError('bundle_rule_arguments_invalid')
        with_bundles = _names(row.get('with', []), DOTTED_ID)
        if cross and not with_bundles:
            raise InvalidBundleError('bundle_cross_partners_missing')
        return cls(row['name'], rule, row['lacking'], facts, value, role, with_bundles)


@dataclass(frozen=True)
class ServiceSpec:
    workload: str
    role: str
    optional_roles: tuple[str, ...]
    requires_workflows: bool

    @classmethod
    def read(cls, row):
        if (set(row) - {'workload', 'role', 'optional_roles', 'requires_workflows'} or not _named(row.get('workload'), _WORKLOAD)
                or not _named(row.get('role'), MODULE_NAME) or type(row.get('requires_workflows', False)) is not bool):
            raise InvalidBundleError('bundle_service_invalid')
        optional = _names(row.get('optional_roles', []), MODULE_NAME)
        if row['role'] in optional:
            raise InvalidBundleError('bundle_service_invalid')
        return cls(row['workload'], row['role'], optional, row.get('requires_workflows', False))


def _service_role(row):
    if (not {'name', 'groups', 'scope'} <= row.keys() <= {'name', 'groups', 'scope', 'required_module'}
            or not _named(row['name'], MODULE_NAME) or not _named(row['scope'], MODULE_NAME)):
        raise InvalidBundleError('bundle_service_role_invalid')
    required = row.get('required_module')
    if required is not None and not _named(required, MODULE_NAME):
        raise InvalidBundleError('bundle_service_role_invalid')
    return ServiceRole(row['name'], _names(row['groups'], re.compile(r'[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*')),
                       row['scope'], required)


@dataclass(frozen=True)
class BundleDeclaration:
    bundle_id: str
    title: str
    version: int
    core_api: int
    lists: dict[str, tuple[str, ...]]
    checks: tuple[CheckSpec, ...]
    cross_checks: tuple[CheckSpec, ...]
    service_roles: tuple[ServiceRole, ...]
    services: tuple[ServiceSpec, ...]
    declared_by: str | None = None

    @classmethod
    def from_record(cls, record, *, filename):
        if not isinstance(record, dict) or record.keys() - _KEYS:
            raise InvalidBundleError('bundle_keys_invalid')
        bundle_id, title = record.get('bundle_id'), record.get('title')
        schema, version, api = (record.get(key) for key in ('schema_version', 'version', 'core_api'))
        if type(schema) is not int or schema != 1 or type(api) is not int or api < 1 or type(version) is not int or not 1 <= version <= 1000:
            raise InvalidBundleError('bundle_version_invalid')
        if not _named(bundle_id, DOTTED_ID) or bundle_id != filename or not isinstance(title, str) or not 1 <= len(title.strip()) <= 100:
            raise InvalidBundleError('bundle_identity_invalid')
        lists = {field: _names(record.get(field, []), pattern) for field, pattern in _LISTS.items()}
        checks = tuple(CheckSpec.read(row) for row in _entries(record, 'checks'))
        cross_checks = tuple(CheckSpec.read(row, cross=True) for row in _entries(record, 'cross_checks'))
        all_names = [row.name for row in (*checks, *cross_checks)]
        if len(all_names) != len(set(all_names)):
            raise InvalidBundleError('bundle_check_duplicate')
        roles = tuple(_service_role(row) for row in _entries(record, 'service_roles'))
        services = tuple(ServiceSpec.read(row) for row in _entries(record, 'services'))
        if len({role.name for role in roles}) != len(roles) or len({service.workload for service in services}) != len(services):
            raise InvalidBundleError('bundle_service_duplicate')
        return cls(bundle_id, title, version, api, lists, checks, cross_checks, roles, services)

    def as_bundle(self, *, required=False):
        fields = {key: value for key, value in self.lists.items()
                  if key in ('modules', 'requires', 'tool_packs', 'connectors', 'workflows', 'setup', 'covers')}
        return BundleSpec(self.bundle_id, self.title, required=required, checks=tuple(row.name for row in self.checks),
                          declared_by=self.declared_by, version=self.version, **fields)


def validate_declarations(catalog: BundleCatalog, declarations):
    """Check that each sold bundle can actually read the facts and perform its requested setup."""
    provided_steps = set()
    names = set()
    for declaration in declarations.values():
        provided_steps.update(declaration.lists['provides_setup'])
        for row in (*declaration.checks, *declaration.cross_checks):
            if row.name in names:
                raise InvalidBundleError('bundle_check_duplicate')
            names.add(row.name)
            owners = {declaration.bundle_id, 'platform.core', *row.with_bundles}
            if not owners <= set(catalog.ids()) or declaration.bundle_id in row.with_bundles:
                raise InvalidBundleError('bundle_cross_partner_unknown')
            pending = list(owners)
            while pending:
                for required in catalog.get(pending.pop()).requires:
                    if required not in owners:
                        owners.add(required)
                        pending.append(required)
            available = {fact for owner in owners if owner in declarations for fact in declarations[owner].lists['facts']}
            if not set(row.fact_names) <= available:
                raise InvalidBundleError('bundle_fact_unavailable')
    if any(set(bundle.setup) - provided_steps for bundle in catalog.bundles):
        raise InvalidBundleError('bundle_setup_unavailable')


def declared_items(catalog, declarations, spec, providers=None):
    def bundle_items(bundle):
        declaration = declarations.get(bundle.bundle_id)
        return (AcceptanceItem(bundle.bundle_id, row.name, expects=(row.role,) if row.role else ())
                for row in (declaration.checks if declaration else ()))

    def cross_items(catalog, chosen):
        for owner in catalog.ids():
            if owner not in chosen or owner not in declarations:
                continue
            for row in declarations[owner].cross_checks:
                if chosen.issuperset(row.with_bundles):
                    joined = tuple(bundle for bundle in catalog.ids() if bundle == owner or bundle in row.with_bundles)
                    yield AcceptanceItem('+'.join(joined), row.name, expects=joined)

    return _acceptance_items(catalog, spec, providers, bundle_items, cross_items)


def _together(store, facts):
    left, right = (store.count(name) for name in facts)
    if left is None or right is None:
        return None
    return (left > 0) == (right > 0)


RULES = {
    'at_least': lambda row: _counted(row.fact_names[0], lambda n: n >= row.value),
    'at_most': lambda row: _counted(row.fact_names[0], lambda n: n <= row.value),
    'manager_present': lambda _row: lambda store: store.managers > 0,
    'both_or_neither': lambda row: lambda store: _together(store, row.fact_names),
}


def judge_declared(items, facts, role_logins, declarations):
    checks = {row.name: row for declaration in declarations.values() for row in (*declaration.checks, *declaration.cross_checks)}
    results = []
    for item in items:
        row = checks.get(item.check)
        if row is None or row.rule == 'company_kr_taxes':
            verdict, detail = _judge(item, facts, role_logins)
        elif row.rule == 'role_member':
            login = role_logins.get(row.role)
            verdict, detail = (_across(facts.stores, lambda store: login in store.members, row.lacking.replace('{login}', login))
                               if login is not None else (FAILED, f'the customer environment has no service role {row.role}'))
        else:
            verdict, detail = _across(facts.stores, RULES[row.rule](row), row.lacking)
        results.append(CheckResult(item.owner, item.check, item.subject, verdict, detail))
    return tuple(results)


def facts_to_read(items, declarations):
    wanted = {item.check for item in items}
    return tuple(sorted({fact for row in declarations.values() for check in (*row.checks, *row.cross_checks)
                         if check.name in wanted for fact in check.fact_names}))
