"""Assign a tenant's declared workloads from its applied package and service roles."""

from saas.application.dtos import MonitorAssignment, ScheduleAssignment
from saas.application.ports import BundleCatalogPort, PackageSpecPort, TenantRegistryPort
from saas.application.tenant_support import served_tenants


class ListServiceAssignments:
    def __init__(self, registry: TenantRegistryPort, packages: PackageSpecPort, catalog: BundleCatalogPort):
        self._registry, self._packages, self._catalog = registry, packages, catalog

    def execute(self, workload: str) -> tuple[ScheduleAssignment | MonitorAssignment, ...]:
        catalog = self._catalog.load()
        result = {}
        for bundle_id in catalog.ids():
            declaration = catalog.declarations.get(bundle_id)
            if not declaration:
                continue
            for service in declaration.services:
                if service.workload != workload:
                    continue
                for tenant, spec in served_tenants(self._registry, self._packages, service.role):
                    if bundle_id not in spec.bundles or (service.requires_workflows and not spec.workflows):
                        continue
                    roles = tuple(role for role in (service.role, *service.optional_roles) if role in tenant.service_roles)
                    if service.requires_workflows:
                        result[tenant.tenant_id] = ScheduleAssignment(tenant.tenant_id, workload, roles, tuple(spec.workflows))
                    else:
                        result[tenant.tenant_id] = MonitorAssignment(tenant.tenant_id, workload, roles)
        return tuple(result[tenant] for tenant in sorted(result))
