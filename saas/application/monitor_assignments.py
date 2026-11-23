"""Use case: which tenants a monitor service has to serve.

A monitor service watches the stock of a customer's replenishment environments at the pace each monitor sets. It is needed
where the applied package of an active tenant carries the replenishment bundle and the tenant has the service account the
monitor runs as. The monitors themselves live in the customer database, where the customer switches them on and off; this
list only says where to look.

The service takes the lease of the workload named here, so two services never watch the monitors of one tenant at once."""

from saas.application.dtos import MonitorAssignment
from saas.application.ports import PackageSpecPort, TenantRegistryPort
from saas.application.service_assignments import ListServiceAssignments
from saas.application.tenant_support import served_tenants
from saas.domain.replenishment import BUNDLE, WORKER_ROLE

WORKLOAD = 'monitors'
ROLE = WORKER_ROLE  # the account that reads the stock and runs the goals; without it a tenant cannot be served


class ListMonitorAssignments:
    def __init__(self, registry: TenantRegistryPort, packages: PackageSpecPort, *, declared: ListServiceAssignments | None = None):
        self._registry, self._packages = registry, packages
        self._declared = declared

    def execute(self) -> tuple[MonitorAssignment, ...]:
        if self._declared:
            return self._declared.execute(WORKLOAD)
        return tuple(MonitorAssignment(tenant.tenant_id, WORKLOAD, (ROLE,))
                     for tenant, spec in served_tenants(self._registry, self._packages, ROLE) if BUNDLE in spec.bundles)
