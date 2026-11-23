"""Use case: which tenants a schedule service has to serve.

A schedule service runs the delivered workflows of a customer at their times. It is needed where the applied package of
an active tenant delivers at least one workflow. The schedules themselves live in the customer database, where the
customer switches them on; this list only says where to look.

The service takes the lease of the workload named here, so two services never run the schedules of one tenant at once."""

from saas.application.dtos import ScheduleAssignment
from saas.application.ports import PackageSpecPort, TenantRegistryPort
from saas.application.service_assignments import ListServiceAssignments
from saas.application.tenant_support import served_tenants
from saas.domain.connector import COLLECTING_ROLE

WORKLOAD = 'pack-schedules'
RUN_ROLE = 'control_worker'  # starts and executes runs; without it a tenant cannot be served


class ListScheduleAssignments:
    def __init__(self, registry: TenantRegistryPort, packages: PackageSpecPort, *, declared: ListServiceAssignments | None = None):
        self._registry, self._packages = registry, packages
        self._declared = declared

    def execute(self) -> tuple[ScheduleAssignment, ...]:
        if self._declared:
            return self._declared.execute(WORKLOAD)
        assignments = []
        for tenant, spec in served_tenants(self._registry, self._packages, RUN_ROLE):
            if spec.workflows:
                roles = tuple(role for role in (RUN_ROLE, COLLECTING_ROLE) if role in tenant.service_roles)  # the collecting role is asked for only where the tenant has it
                assignments.append(ScheduleAssignment(tenant.tenant_id, WORKLOAD, roles, tuple(spec.workflows)))
        return tuple(assignments)
