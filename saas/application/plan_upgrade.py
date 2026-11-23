import json

from saas.application.dtos import upgrade_plan_payload
from saas.application.ports import CodeChangePort, PlanCatalogPort, TenantDatabasePort, TenantRegistryPort
from saas.domain.cell import DEFAULT_CELL
from saas.domain.upgrade import select_for_rollout
from saas.domain.upgrade_plan import UpgradePlan, UpgradeTarget, plan_upgrade


class PlanUpgrade:
    def __init__(self, changes: CodeChangePort, databases: TenantDatabasePort, registry: TenantRegistryPort,
                 catalog: PlanCatalogPort, *, cell, template_prefix, extra_templates=(), required_modules=()):
        self._changes = changes
        self._db = databases
        self._registry = registry
        self._catalog = catalog
        self._cell = cell
        self._prefix = template_prefix
        self._extra = extra_templates
        self._required = required_modules

    def _target(self, name, database):
        exists = self._db.exists(database)
        modules = frozenset(self._db.installed_modules(database)) if exists else frozenset()
        return UpgradeTarget(name, database, modules, exists)

    def execute(self, base: str, head: str) -> UpgradePlan:
        before, after, changes = self._changes.read(base, head)
        tenants, _skipped = select_for_rollout(self._registry.list_all())
        targets = tuple(self._target(tenant.tenant_id, tenant.database_name) for tenant in tenants
                        if tenant.cell == self._cell.name)
        templates = ()
        if self._cell.name == DEFAULT_CELL:
            names = dict.fromkeys([*(f'{self._prefix}{name}' for name in self._catalog.load().names()), *self._extra])
            templates = tuple(self._target(name, name) for name in names)
        return plan_upgrade(before, after, self._cell.name, changes, templates, targets, self._required)

    def validate(self, payload) -> UpgradePlan:
        if type(payload.get('schema')) is not int or payload['schema'] != 1:
            raise ValueError('unsupported upgrade plan schema')
        if not all(isinstance(payload.get(key), str) for key in ('from', 'to')):
            raise ValueError('an upgrade plan needs both Git revisions')
        plan = self.execute(payload['from'], payload['to'])
        if json.dumps(payload, sort_keys=True) != json.dumps(upgrade_plan_payload(plan), sort_keys=True):
            raise ValueError('the upgrade plan has changed; generate and review a fresh plan')
        if not plan.ok:
            raise ValueError('the upgrade plan has blockers; review upgrade-plan output')
        return plan
