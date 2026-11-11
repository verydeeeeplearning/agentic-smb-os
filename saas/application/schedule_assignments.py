"""Use case: which tenants a schedule service has to serve.

A schedule service runs the delivered workflows of a customer at their times. It is needed where the applied package of
an active tenant delivers at least one workflow. The schedules themselves live in the customer database, where the
customer switches them on; this list only says where to look.

The service takes the lease of the workload named here, so two services never run the schedules of one tenant at once."""

from saas.application.dtos import ScheduleAssignment
from saas.application.ports import PackageSpecPort, TenantRegistryPort
from saas.domain.connector import COLLECTING_ROLE
from saas.domain.tenant import TenantStatus

WORKLOAD = 'pack-schedules'
RUN_ROLE = 'control_worker'  # starts and executes runs; without it a tenant cannot be served


class ListScheduleAssignments:
    def __init__(self, registry: TenantRegistryPort, packages: PackageSpecPort):
        self._registry, self._packages = registry, packages

    def execute(self) -> tuple[ScheduleAssignment, ...]:
        assignments = []
        for tenant in sorted(self._registry.list_all(), key=lambda tenant: tenant.tenant_id):
            if tenant.status is not TenantStatus.ACTIVE or tenant.package_revision is None or RUN_ROLE not in tenant.service_roles:
                continue
            specs = self._packages.list_package_specs(tenant.tenant_id)
            if len(specs) < tenant.package_revision:
                continue  # the applied revision is not stored: nothing says what this tenant was delivered
            workflows = specs[tenant.package_revision - 1].workflows
            if workflows:
                roles = tuple(role for role in (RUN_ROLE, COLLECTING_ROLE) if role in tenant.service_roles)  # the collecting role is asked for only where the tenant has it
                assignments.append(ScheduleAssignment(tenant.tenant_id, WORKLOAD, roles, tuple(workflows)))
        return tuple(assignments)
