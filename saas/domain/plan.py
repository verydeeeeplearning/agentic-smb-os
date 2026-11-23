"""Plans, install closures and plan changes.

A plan is a cumulative list of Odoo apps. Its install set is every dependency of those apps plus the
auto-install modules Odoo would add on its own. The auto-install rule mirrors `button_install` in
`odoo/addons/base/models/ir_module.py`: a module is added when every trigger dependency is installed,
at least one trigger is newly installed (not pre-installed), and a country-specific module also needs
a company in one of its countries.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from saas.domain.errors import (
    DependencyCycleError, DomainError, DuplicatePlanAppError, DuplicatePlanNameError, DuplicatePlanToolPackError,
    EmptyCatalogError, ModuleNotInstallableError, ReservedPlanNameError, UnknownModuleError, UnknownPlanError,
)
from saas.domain.gateway_account import BuildLimits

ROOT_MODULE = 'base'
LAB_MODULE = 'agentic_smb_lab'
PACKAGE_PLAN = 'package'  # the plan name of a tenant whose contents come from a package; never a plan of the catalog


@dataclass(frozen=True)
class ModuleManifest:
    """The parts of an Odoo `__manifest__.py` that decide what gets installed."""

    name: str
    depends: tuple[str, ...] = ()
    installable: bool = True
    application: bool = False
    # Dependencies that must all be installed for Odoo to add this module by itself; None when it is not auto-install.
    auto_install_on: frozenset[str] | None = None
    countries: frozenset[str] = frozenset()


@dataclass(frozen=True)
class PlanTier:
    name: str
    apps: tuple[str, ...]
    tool_packs: tuple[str, ...] = ()  # pack ids this plan switches on, in addition to those of the earlier plans
    build_limits: BuildLimits = BuildLimits()


@dataclass(frozen=True)
class PlanCatalog:
    """Plans from the smallest to the largest. Each plan includes the apps of every earlier plan."""

    tiers: tuple[PlanTier, ...]

    def __post_init__(self):
        if not self.tiers:
            raise EmptyCatalogError('a catalog needs at least one plan')
        names, owner, pack_owner = set(), {}, {}
        for tier in self.tiers:
            if tier.name == PACKAGE_PLAN:
                raise ReservedPlanNameError(f'{PACKAGE_PLAN} names the tenants that follow a package')
            if tier.name in names:
                raise DuplicatePlanNameError(tier.name)
            names.add(tier.name)
            for app in tier.apps:
                if app == LAB_MODULE:
                    raise ModuleNotInstallableError(app)
                if app in owner:
                    raise DuplicatePlanAppError(f'{app} is in both {owner[app]} and {tier.name}')
                owner[app] = tier.name
            for pack in tier.tool_packs:
                if pack in pack_owner:
                    raise DuplicatePlanToolPackError(f'{pack} is in both {pack_owner[pack]} and {tier.name}')
                pack_owner[pack] = tier.name

    def names(self) -> tuple[str, ...]:
        return tuple(tier.name for tier in self.tiers)

    def build_limits_for(self, plan_name: str) -> BuildLimits:
        for tier in self.tiers:
            if tier.name == plan_name:
                return tier.build_limits
        raise UnknownPlanError(plan_name)

    def selected_apps(self, plan_name: str) -> tuple[str, ...]:
        apps: list[str] = []
        for tier in self.tiers:
            apps.extend(tier.apps)
            if tier.name == plan_name:
                return tuple(apps)
        raise UnknownPlanError(plan_name)

    def selected_tool_packs(self, plan_name: str) -> tuple[str, ...]:
        packs: list[str] = []
        for tier in self.tiers:
            packs.extend(tier.tool_packs)
            if tier.name == plan_name:
                return tuple(packs)
        raise UnknownPlanError(plan_name)


@dataclass(frozen=True)
class PlanChange:
    """Modules to install and modules to lock. Nothing is ever removed, because removing a module deletes its data."""

    install: frozenset[str]
    lock: frozenset[str]


def _add_with_dependencies(name: str, manifests: Mapping[str, ModuleManifest], installed: set[str], visiting: list[str]) -> None:
    if name == LAB_MODULE:
        raise ModuleNotInstallableError(name)
    if name in installed:
        return
    if name in visiting:
        raise DependencyCycleError(' -> '.join([*visiting, name]))
    manifest = manifests.get(name)
    if manifest is None:
        raise UnknownModuleError(name)
    if not manifest.installable:
        raise ModuleNotInstallableError(name)
    visiting.append(name)
    for dependency in manifest.depends:
        _add_with_dependencies(dependency, manifests, installed, visiting)
    visiting.pop()
    installed.add(name)


def _auto_install_applies(manifest: ModuleManifest, installed: set[str], preinstalled: frozenset[str], countries: set[str]) -> bool:
    if manifest.auto_install_on is None or not manifest.installable:
        return False
    if manifest.countries and not ({c.upper() for c in manifest.countries} & countries):
        return False
    triggers = manifest.auto_install_on
    return triggers <= installed and bool(triggers - preinstalled)


def compute_install_closure(
    selected_apps: Iterable[str],
    manifests: Mapping[str, ModuleManifest],
    company_countries: frozenset[str] = frozenset(),
    preinstalled: frozenset[str] = frozenset(),
) -> frozenset[str]:
    """Every module installed when `selected_apps` are installed.

    By default the database is empty: `base` is installed in the same step, so modules that auto-install
    on `base` alone (for example `rpc`) are included. Pass the modules that already exist as `preinstalled`
    to describe an existing database; auto-install modules whose triggers are all pre-installed stay out."""
    countries = {c.upper() for c in company_countries}
    installed = {ROOT_MODULE, *preinstalled}
    for app in selected_apps:
        _add_with_dependencies(app, manifests, installed, [])
    changed = True
    while changed:
        changed = False
        for name in sorted(manifests):
            if name in installed or not _auto_install_applies(manifests[name], installed, preinstalled, countries):
                continue
            trial = set(installed)
            try:
                _add_with_dependencies(name, manifests, trial, [])
            except DomainError:
                continue  # Odoo cannot install a candidate whose other dependencies are unavailable, so it stays out.
            installed, changed = trial, True
    return frozenset(installed)


def plan_change(current: frozenset[str], target: frozenset[str]) -> PlanChange:
    return PlanChange(install=target - current, lock=current - target)
