"""Use case: an operator registers the replenishment of one product of a customer store.

The registration binds a warehouse, a product and a supplier of the customer database as one customer replenishment
environment and switches on a monitor that watches it. It is made in the name of a replenishment manager of the store, so
the rules of the customer database decide what is accepted, as they do on the screen. This use case checks only what the
control plane knows: the customer is in service, follows a package that carries the replenishment bundle, and the terms are
inside the limits of the module. It writes nothing of its own and sends nothing to a supplier."""

import logging
from collections.abc import Sequence

from saas.application.dtos import RegisterReplenishmentRequest, ReplenishmentRegistration
from saas.application.errors import ReplenishmentRefusedError
from saas.application.ports import PackageSpecPort, ReplenishmentAdminPort, TenantRegistryPort
from saas.application.tenant_support import load_tenant, require_applied_spec
from saas.domain.replenishment import BUNDLE, WORKER_ROLE, ReplenishmentLimits, check_terms
from saas.domain.service_role import ServiceRole
from saas.domain.tenant import TenantStatus

_logger = logging.getLogger(__name__)


class RegisterReplenishment:
    def __init__(self, registry: TenantRegistryPort, packages: PackageSpecPort, admin: ReplenishmentAdminPort,
                 roles: Sequence[ServiceRole], limits: ReplenishmentLimits):
        self._registry, self._packages, self._admin, self._roles = registry, packages, admin, roles
        self._limits = limits

    def execute(self, request: RegisterReplenishmentRequest) -> ReplenishmentRegistration:
        tenant = load_tenant(self._registry, request.tenant_id)
        tenant.require(TenantStatus.ACTIVE, 'a replenishment registration')  # a suspended tenant has its service accounts switched off
        tenant.require_package('a replenishment registration')
        if BUNDLE not in require_applied_spec(self._packages, tenant).bundles:
            raise ReplenishmentRefusedError('bundle_not_in_package')
        worker = next((role for role in self._roles if role.name == WORKER_ROLE), None)
        if worker is None:
            raise ReplenishmentRefusedError('worker_role_not_configured')  # nothing says whose account runs the monitor
        terms = check_terms(
            limits=self._limits, warehouse_code=request.warehouse_code, product_code=request.product_code, supplier_name=request.supplier_name,
            supplier_email=request.supplier_email, unit_price_minor=request.unit_price_minor, reorder_point=request.reorder_point,
            target_qty=request.target_qty, budget_minor=request.budget_minor, interval_seconds=request.interval_seconds, name=request.name,
            max_tasks=self._limits.task_range[1] if request.max_tasks is None else request.max_tasks,
            deadline_hours=self._limits.deadline_hours[1] if request.deadline_hours is None else request.deadline_hours)
        registered = self._admin.register_replenishment(tenant.database_name, store_ref=request.store_ref, terms=terms,
                                                        owner_login=request.owner_login, worker_login=worker.login)
        _logger.info('replenishment of tenant %s, store %s, product %s: environment %s %s, monitor %s %s', tenant.tenant_id,
                     request.store_ref, terms.product_code, registered.environment_ref, 'created' if registered.environment_created else 'found',
                     registered.monitor_ref, 'created' if registered.monitor_created else 'found')
        return ReplenishmentRegistration(
            tenant_id=tenant.tenant_id, store_ref=request.store_ref, warehouse_code=terms.warehouse_code, product_code=terms.product_code,
            supplier_name=terms.supplier_name, name=terms.name, environment_ref=registered.environment_ref, monitor_ref=registered.monitor_ref,
            environment_created=registered.environment_created, monitor_created=registered.monitor_created,
            supplier_created=registered.supplier_created, owner_login=registered.owner_login, environments=registered.environments,
            monitors=registered.monitors)
