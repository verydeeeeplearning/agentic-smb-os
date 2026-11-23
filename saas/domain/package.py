"""Feature bundles and the package of one customer.

A feature bundle is what a customer asks for: a named set of Odoo modules together with the tool packs, connectors and
delivered workflows that belong to it, the bundles it needs, and the preparation its modules need after they are installed.
A package is the list of bundles one customer bought, plus that customer's own modules and limits. It is written as a
numbered revision, and a revision never changes.

The catalog decides what a package contains. A package that leaves out a required bundle is refused; this is how the Agent
platform is part of every sale. Nothing here talks to a database, Odoo or a file.
"""

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from saas.domain.cell import check_cell_name
from saas.domain.custom_module import custom_prefix, is_custom_name
from saas.domain.errors import (BundleRequirementCycleError, BundleRequirementNotIncludedError, DomainError, DuplicateBundleError,
                                EmptyCatalogError, InvalidBundleError, InvalidCellError, InvalidCustomModuleError, InvalidModelBudgetError,
                                InvalidPackageSpecError,
                                RequiredBundleMissingError, RequiredBundleNotIncludedError, UndeclaredConnectorError,
                                UndeclaredWorkflowError, UnknownBundleError)
from saas.domain.plan import LAB_MODULE
from saas.domain.gateway_account import BuildLimits
from saas.domain.tenant import check_tenant_id
from saas.domain.tool_pack import MODULE_NAME, PACK_ID

if TYPE_CHECKING:
    from saas.domain.bundle_declaration import BundleDeclaration

DOTTED_ID = PACK_ID  # bundles and workflows are named like tool packs: <group>.<name> in lower case
CONNECTOR_ID = re.compile(r'[a-z][a-z0-9_]{1,31}')
SETUP_STEPS = ('company_currency_krw', 'chart_of_accounts_kr', 'warehouse', 'korean_language', 'owner_role', 'work_calendar_seoul')
BACKUP_STEPS = frozenset({'chart_of_accounts_kr'})
# Every acceptance check a bundle may declare, in the order they are reported (saas.domain.acceptance judges them). The checks
# that follow from the modules, tool packs, setup steps and workflows of a bundle are not declared: every bundle gets them.
ACCEPTANCE_CHECKS = ('store_ready', 'run_account_joined', 'collect_account_joined', 'connection_registered', 'catalog_collected',
                     'orders_collected', 'day_reconciled', 'replenishment_account_joined', 'replenishment_environment_registered',
                     'replenishment_monitor_enabled', 'default_taxes_kr')
# The checks that belong to two bundles together, in the order they are reported. A bundle cannot declare them; the catalog joins
# them to the bundles they are about (`CrossCheck`), and a package is asked for them only when it carries all of those bundles.
CROSS_CHECKS = ('pos_replenishment_same_store', 'pos_warehouse_matches_environment', 'pos_mapped_products_storable')
MAX_TITLE = 100
MAX_BUDGET_MICRO_USD = 2 ** 63 - 1  # the limit is kept in a bigint
_LISTS = {'modules': MODULE_NAME, 'tool_packs': PACK_ID, 'connectors': CONNECTOR_ID, 'workflows': DOTTED_ID, 'requires': DOTTED_ID,
          'covers': MODULE_NAME}
_SPEC_KEYS = {'tenant_id', 'revision', 'bundles', 'custom_modules', 'workflows', 'connectors', 'limits', 'cell'}
_LIMIT_KEYS = {'model_budget_micro_usd', 'build_allowance_micro_usd', 'build_cap_micro_usd'}
_TEMPLATE_OWNER = 'template'  # stands in for a customer when bundles are resolved for a template database


def _names(owner: str, field: str, values: object, pattern: re.Pattern[str], error: type[DomainError]) -> None:
    if not isinstance(values, tuple):
        raise error(f'{owner}: {field} must be a tuple of names')
    for value in values:
        if not isinstance(value, str) or not pattern.fullmatch(value):
            raise error(f'{owner}: {value!r} is not a valid name in {field}')
    if len(set(values)) != len(values):
        raise error(f'{owner}: a name is listed twice in {field}')


@dataclass(frozen=True)
class BundleSpec:
    bundle_id: str
    title: str
    modules: tuple[str, ...] = ()
    tool_packs: tuple[str, ...] = ()
    connectors: tuple[str, ...] = ()
    workflows: tuple[str, ...] = ()
    requires: tuple[str, ...] = ()
    setup: tuple[str, ...] = ()
    required: bool = False  # True: every package carries this bundle
    checks: tuple[str, ...] = ()  # the acceptance checks this bundle asks for, out of ACCEPTANCE_CHECKS
    covers: tuple[str, ...] = ()  # work tags the bundle handles
    declared_by: str | None = None
    version: int = 1

    def __post_init__(self):
        if not isinstance(self.bundle_id, str) or not DOTTED_ID.fullmatch(self.bundle_id):
            raise InvalidBundleError(f'bundle id {self.bundle_id!r} is not <group>.<name> in lower case')
        owner = f'bundle {self.bundle_id}'
        if not isinstance(self.title, str) or not 1 <= len(self.title.strip()) <= MAX_TITLE:
            raise InvalidBundleError(f'{owner}: the title is a text of 1 to {MAX_TITLE} characters')
        for name, pattern in _LISTS.items():
            _names(owner, name, getattr(self, name), pattern, InvalidBundleError)
        if LAB_MODULE in self.modules or self.declared_by == LAB_MODULE:
            raise InvalidBundleError(f'{owner}: {LAB_MODULE} is unavailable for customer packages')
        if self.declared_by is not None and (not isinstance(self.declared_by, str) or not MODULE_NAME.fullmatch(self.declared_by)):
            raise InvalidBundleError(f'{owner}: invalid declaring module')
        if type(self.version) is not int or not 1 <= self.version <= 1000:
            raise InvalidBundleError(f'{owner}: invalid bundle version')
        _names(owner, 'setup', self.setup, MODULE_NAME, InvalidBundleError)
        unknown = [step for step in self.setup if step not in SETUP_STEPS] if self.declared_by is None else []
        if unknown:
            raise InvalidBundleError(f'{owner}: unknown setup step {unknown[0]!r}')
        if self.bundle_id in self.requires:
            raise InvalidBundleError(f'{owner} requires itself')
        if not isinstance(self.required, bool):
            raise InvalidBundleError(f'{owner}: required must be true or false')
        _names(owner, 'checks', self.checks, MODULE_NAME, InvalidBundleError)
        unknown = [check for check in self.checks if check not in ACCEPTANCE_CHECKS] if self.declared_by is None else []
        if unknown:
            raise InvalidBundleError(f'{owner}: unknown acceptance check {unknown[0]!r}')


@dataclass(frozen=True)
class CrossCheck:
    """An acceptance check about how two or more bundles are joined, asked of a package that carries all of them."""

    check: str  # out of CROSS_CHECKS
    bundles: tuple[str, ...]  # the bundles it is about; the catalog says which they are

    def __post_init__(self):
        if not isinstance(self.check, str) or self.check not in CROSS_CHECKS:
            raise InvalidBundleError(f'unknown acceptance check across bundles {self.check!r}')
        owner = f'check {self.check}'
        _names(owner, 'bundles', self.bundles, DOTTED_ID, InvalidBundleError)
        if len(self.bundles) < 2:
            raise InvalidBundleError(f'{owner} is about two bundles at least')


@dataclass(frozen=True)
class PackageSpec:
    """One revision of what one customer bought."""

    tenant_id: str
    revision: int
    bundles: tuple[str, ...]
    custom_modules: tuple[str, ...] = ()
    workflows: tuple[str, ...] = ()
    connectors: tuple[str, ...] = ()
    model_budget_micro_usd: int | None = None  # None: the default budget of the deployment
    cell: str | None = None  # the cell the customer environment is made in; None: the cell it is applied in
    build_allowance_micro_usd: int | None = None
    build_cap_micro_usd: int | None = None

    def __post_init__(self):
        check_tenant_id(self.tenant_id)
        owner = f'package of {self.tenant_id}'
        if self.cell is not None:
            try:
                check_cell_name(self.cell)
            except InvalidCellError as error:
                raise InvalidPackageSpecError(f'{owner}: {error}') from error
        if type(self.revision) is not int or self.revision < 1:
            raise InvalidPackageSpecError(f'{owner}: the revision is a whole number from 1')
        _names(owner, 'bundles', self.bundles, DOTTED_ID, InvalidPackageSpecError)
        if not self.bundles:
            raise InvalidPackageSpecError(f'{owner} lists no bundle')
        _names(owner, 'workflows', self.workflows, DOTTED_ID, InvalidPackageSpecError)
        _names(owner, 'connectors', self.connectors, CONNECTOR_ID, InvalidPackageSpecError)
        if not isinstance(self.custom_modules, tuple):
            raise InvalidPackageSpecError(f'{owner}: custom_modules must be a tuple of names')
        for module in self.custom_modules:  # each entry is checked before the set below, which needs entries that can be hashed
            if not is_custom_name(self.tenant_id, module):
                raise InvalidCustomModuleError(f'{owner}: {module!r} is not named {custom_prefix(self.tenant_id)}<name>')
        if len(set(self.custom_modules)) != len(self.custom_modules):
            raise InvalidPackageSpecError(f'{owner}: a name is listed twice in custom_modules')
        budget = self.model_budget_micro_usd
        if budget is not None and (type(budget) is not int or not 0 <= budget <= MAX_BUDGET_MICRO_USD):
            raise InvalidPackageSpecError(f'{owner}: the model budget is a whole number of micro USD from 0 to {MAX_BUDGET_MICRO_USD}')
        try:
            self.build_limits()
        except InvalidModelBudgetError as error:
            raise InvalidPackageSpecError(f'{owner}: {error}') from error

    def build_limits(self) -> BuildLimits:
        return BuildLimits.from_values(self.build_allowance_micro_usd, self.build_cap_micro_usd)

    def as_record(self) -> dict[str, object]:
        """Plain data, as it is written to a file or a table. Items that say nothing are left out."""
        record = {'tenant_id': self.tenant_id, 'revision': self.revision, 'bundles': list(self.bundles)}
        for name in ('custom_modules', 'workflows', 'connectors'):
            if getattr(self, name):
                record[name] = list(getattr(self, name))
        limits = {name: getattr(self, name) for name in sorted(_LIMIT_KEYS) if getattr(self, name) is not None}
        if limits:
            record['limits'] = limits
        if self.cell is not None:
            record['cell'] = self.cell
        return record

    @classmethod
    def from_record(cls, record: object) -> 'PackageSpec':
        """The opposite of `as_record`. An item this version does not know is an error, never something to skip."""
        if not isinstance(record, Mapping):
            raise InvalidPackageSpecError('a package is written as an object')
        unknown, missing = set(record) - _SPEC_KEYS, {'tenant_id', 'revision', 'bundles'} - set(record)
        if unknown or missing:
            raise InvalidPackageSpecError(f'a package has unknown items {sorted(unknown)} or misses {sorted(missing)}')
        limits = record.get('limits', {})
        if not isinstance(limits, Mapping) or set(limits) - _LIMIT_KEYS:
            raise InvalidPackageSpecError(f'the limits of a package may only hold {sorted(_LIMIT_KEYS)}')
        lists = {}
        for name in ('bundles', 'custom_modules', 'workflows', 'connectors'):
            value = record.get(name, [])
            if not isinstance(value, list):
                raise InvalidPackageSpecError(f'{name} of a package is a list')
            lists[name] = tuple(value)
        return cls(tenant_id=record['tenant_id'], revision=record['revision'], cell=record.get('cell'), **limits, **lists)

    def digest(self) -> str:
        """A name for exactly this content. Two specs with the same digest are the same revision of the same package."""
        text = json.dumps(self.as_record(), sort_keys=True, separators=(',', ':'), ensure_ascii=True)
        return hashlib.sha256(text.encode()).hexdigest()


@dataclass(frozen=True)
class PackageContents:
    """What a package puts into a customer database, in an order that does not depend on how the package was written."""

    modules: tuple[str, ...]  # the modules the bundles name, then the customer's own; dependencies are not added here
    tool_packs: tuple[str, ...]
    workflows: tuple[str, ...]
    connectors: tuple[str, ...]
    setup: tuple[str, ...]
    model_budget_micro_usd: int | None


@dataclass(frozen=True)
class BundleCatalog:
    bundles: tuple[BundleSpec, ...]
    cross_checks: tuple[CrossCheck, ...] = ()  # the checks that belong to two bundles together
    declarations: 'Mapping[str, BundleDeclaration]' = field(default_factory=dict)

    def setup_order(self):
        if not self.declarations:
            return SETUP_STEPS
        return tuple(dict.fromkeys(step for key in self.ids() if key in self.declarations
                                   for step in self.declarations[key].lists['provides_setup']))

    def __post_init__(self):
        if not self.bundles:
            raise EmptyCatalogError('a bundle catalog needs at least one bundle')
        known = {}
        for bundle in self.bundles:
            if bundle.bundle_id in known:
                raise DuplicateBundleError(bundle.bundle_id)
            known[bundle.bundle_id] = bundle
        for bundle in self.bundles:
            for needed in bundle.requires:
                if needed not in known:
                    raise UnknownBundleError(f'{bundle.bundle_id} requires {needed}, which the catalog does not have')
        for bundle in self.bundles:
            self._follow(bundle.bundle_id, known, [])
        if not any(bundle.required for bundle in self.bundles):
            raise RequiredBundleMissingError('a bundle catalog needs a bundle that every package carries')
        self._check_cross_checks(known)

    def _check_cross_checks(self, known: Mapping[str, BundleSpec]) -> None:
        if not isinstance(self.cross_checks, tuple) or not all(isinstance(link, CrossCheck) for link in self.cross_checks):
            raise InvalidBundleError('the checks across bundles are a tuple of CrossCheck')
        declared: set[tuple[str, frozenset[str]]] = set()
        for link in self.cross_checks:
            for bundle_id in link.bundles:
                if bundle_id not in known:
                    raise UnknownBundleError(f'{link.check} is about {bundle_id}, which the catalog does not have')
            again = (link.check, frozenset(link.bundles))  # the order the bundles are written in does not make another declaration
            if again in declared:
                raise InvalidBundleError(f'{link.check} is declared twice for the same bundles')
            declared.add(again)

    @staticmethod
    def _follow(bundle_id: str, known: Mapping[str, BundleSpec], path: list[str]) -> None:
        if bundle_id in path:
            raise BundleRequirementCycleError(' -> '.join([*path, bundle_id]))
        path.append(bundle_id)
        for needed in known[bundle_id].requires:
            BundleCatalog._follow(needed, known, path)
        path.pop()

    def ids(self) -> tuple[str, ...]:
        return tuple(bundle.bundle_id for bundle in self.bundles)

    def required(self) -> tuple[str, ...]:
        return tuple(bundle.bundle_id for bundle in self.bundles if bundle.required)

    def get(self, bundle_id: str) -> BundleSpec:
        for bundle in self.bundles:
            if bundle.bundle_id == bundle_id:
                return bundle
        raise UnknownBundleError(bundle_id)

    def modules_of(self, bundle_ids: Iterable[str]) -> tuple[str, ...]:
        """The modules a set of bundles names. The set is checked like a package: required bundles and requirements included."""
        return self.resolve(PackageSpec(_TEMPLATE_OWNER, 1, tuple(bundle_ids))).modules

    def draft(self, tenant_id: str, bundle_ids: Iterable[str], *, revision: int = 1,
              model_budget_micro_usd: int | None = None) -> PackageSpec:
        """A package for a customer who asked for these bundles. The bundles every package carries and everything the asked
        bundles require are added, and every workflow and connector the bundles offer is taken. `resolve` accepts the result."""
        wanted: set[str] = set()
        pending = [*self.required(), *bundle_ids]
        while pending:
            bundle_id = pending.pop()
            if bundle_id not in wanted:
                pending.extend(self.get(bundle_id).requires)  # an unknown bundle is refused here
                wanted.add(bundle_id)
        included = [bundle for bundle in self.bundles if bundle.bundle_id in wanted]
        spec = PackageSpec(tenant_id, revision, tuple(bundle.bundle_id for bundle in included),
                           workflows=tuple(sorted({name for bundle in included for name in bundle.workflows})),
                           connectors=tuple(sorted({name for bundle in included for name in bundle.connectors})),
                           model_budget_micro_usd=model_budget_micro_usd)
        self.resolve(spec)
        return spec

    def resolve(self, spec: PackageSpec) -> PackageContents:
        """Check a package against the catalog and say what it contains."""
        chosen = set(spec.bundles)
        for bundle_id in spec.bundles:
            self.get(bundle_id)
        left_out = [bundle_id for bundle_id in self.required() if bundle_id not in chosen]
        if left_out:
            raise RequiredBundleNotIncludedError(f'package of {spec.tenant_id} must include {left_out}')
        included = [bundle for bundle in self.bundles if bundle.bundle_id in chosen]  # the catalog order, not the written order
        for bundle in included:
            absent = [needed for needed in bundle.requires if needed not in chosen]
            if absent:
                raise BundleRequirementNotIncludedError(f'{bundle.bundle_id} requires {absent}, which the package of {spec.tenant_id} lacks')
        offered_workflows = {name for bundle in included for name in bundle.workflows}
        offered_connectors = {name for bundle in included for name in bundle.connectors}
        for workflow in spec.workflows:
            if workflow not in offered_workflows:
                raise UndeclaredWorkflowError(f'no bundle of the package of {spec.tenant_id} offers workflow {workflow}')
        for connector in spec.connectors:
            if connector not in offered_connectors:
                raise UndeclaredConnectorError(f'no bundle of the package of {spec.tenant_id} offers connector {connector}')
        bundle_modules = (module for bundle in included for module in bundle.modules)
        steps = {step for bundle in included for step in bundle.setup}
        return PackageContents(
            modules=tuple(dict.fromkeys([*bundle_modules, *spec.custom_modules])),  # each module once, in the order first named
            tool_packs=tuple(sorted({pack for bundle in included for pack in bundle.tool_packs})),
            workflows=tuple(sorted(spec.workflows)), connectors=tuple(sorted(spec.connectors)),
            setup=tuple(step for step in self.setup_order() if step in steps), model_budget_micro_usd=spec.model_budget_micro_usd)


def choose_template(templates: Mapping[str, frozenset[str]], wanted: frozenset[str]) -> str | None:
    """The template database to copy for a package: the largest one that holds no module the package lacks.

    A template with even one extra module is never used, because removing a module from a copy deletes that module's data.
    Of two templates of the same size the first by name is taken, so the choice does not depend on the order they are given in."""
    fitting = [(-len(modules), name) for name, modules in templates.items() if modules <= wanted]
    return min(fitting)[1] if fitting else None
