"""Choose database updates from addon changes and installed modules."""

from dataclasses import dataclass
from pathlib import PurePosixPath

from saas.domain.module_version import VersionViolation, version_violations
from saas.domain.upgrade import modules_to_update


@dataclass(frozen=True)
class UpgradeTarget:
    name: str
    database: str
    installed: frozenset[str]
    exists: bool = True


@dataclass(frozen=True)
class ModuleUpgradeChange:
    module: str
    previous: str | None
    current: str | None
    changes: tuple[str, ...]
    user_fields_added: tuple[str, ...]
    new_views: tuple[str, ...]

    @property
    def needs_update(self) -> bool:
        return self.changes != ('python',)


@dataclass(frozen=True)
class UpgradeTargetPlan:
    name: str
    database: str
    disposition: str
    modules: tuple[str, ...]
    suspend_first: bool


@dataclass(frozen=True)
class UpgradePlan:
    base: str
    head: str
    cell: str
    changes: tuple[ModuleUpgradeChange, ...]
    templates_first: bool
    templates: tuple[UpgradeTargetPlan, ...]
    tenants: tuple[UpgradeTargetPlan, ...]
    blockers: tuple[VersionViolation, ...]
    ok: bool


def _change(change):
    kinds = set()
    if change.previous is None or change.old_storage != change.new_storage or change.constraints_changed:
        kinds.add('schema')
    for path in change.paths:
        parts = PurePosixPath(path).parts
        if len(parts) > 3 and parts[2] in ('views', 'data', 'security', 'bundles', 'migrations'):
            kinds.add(parts[2])
    if change.new_views:
        kinds.add('views')
    old_fields = {(model, field) for model, field, _kind in change.old_storage}
    new_fields = {(model, field) for model, field, _kind in change.new_storage}
    user_fields = tuple(sorted(f'{model}.{field}' for model, field in new_fields - old_fields
                               if field and model in ('res.users', 'res.partner')))
    return ModuleUpgradeChange(change.module, change.previous, change.current, tuple(sorted(kinds)) or ('python',),
                               user_fields, change.new_views)


def _target(target, changes, required):
    if not target.exists:
        return UpgradeTargetPlan(target.name, target.database, 'missing', (), False)
    affected = tuple(change for change in changes if change.module in target.installed or
                     (change.previous is None and change.module in required))
    candidates = tuple(change for change in affected if change.needs_update)
    if not candidates:
        return UpgradeTargetPlan(target.name, target.database, 'restart' if affected else 'skipped', (), False)
    modules = ('base',) if 'website' in target.installed and any(change.new_views for change in candidates) else modules_to_update(
        (change.module for change in candidates), target.installed | set(required))
    return UpgradeTargetPlan(target.name, target.database, 'upgrade', modules,
                             any(change.user_fields_added for change in candidates))


def plan_upgrade(base, head, cell, changes, templates, tenants, required=()):
    """Stored user fields need pre-suspension. New website views need base. Data-bearing changes start with templates."""
    updates = tuple(_change(change) for change in changes)
    blockers = version_violations(changes)
    return UpgradePlan(
        base, head, cell, updates, any(change.needs_update for change in updates),
        tuple(_target(target, updates, required) for target in templates),
        tuple(_target(target, updates, required) for target in tenants), blockers, not blockers,
    )
