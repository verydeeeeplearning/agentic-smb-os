"""Shared tenant reads for the command line and the delivery console."""

from dataclasses import dataclass

from saas.application.dtos import (AcceptanceReport, BackupView, PackageRevisionsView, PackageRevisionView,
                                   TenantRequest, TenantView)
from saas.application.errors import TenantInOtherCellError, TenantNotFoundError
from saas.application.ports import AcceptanceRecordPort, DeliverySnapshotPort, PackageSpecPort, TenantRegistryPort
from saas.application.run_acceptance import report_of
from saas.application.tenant_support import backup_view, load_tenant, to_view


def _in_cell(registry, tenant_id):
    try:
        return load_tenant(registry, tenant_id)
    except TenantInOtherCellError:
        raise TenantNotFoundError(tenant_id) from None


@dataclass(frozen=True)
class ListTenants:
    registry: TenantRegistryPort

    def execute(self) -> tuple[TenantView, ...]:
        return tuple(to_view(row) for row in sorted(self.registry.list_all(), key=lambda row: row.tenant_id))


@dataclass(frozen=True)
class ShowTenant:
    registry: TenantRegistryPort

    def execute(self, request: TenantRequest) -> TenantView:
        return to_view(_in_cell(self.registry, request.tenant_id))


@dataclass(frozen=True)
class ShowPackageRevisions:
    registry: TenantRegistryPort
    packages: PackageSpecPort
    snapshots: DeliverySnapshotPort

    def execute(self, request: TenantRequest) -> PackageRevisionsView:
        tenant = _in_cell(self.registry, request.tenant_id)
        revisions = tuple(PackageRevisionView(spec.revision, spec.digest(), spec.as_record())
                          for spec in self.packages.list_package_specs(tenant.tenant_id))
        return PackageRevisionsView(tenant.tenant_id, tenant.package_revision, revisions,
                                    self.snapshots.latest_delivery_snapshot(tenant.tenant_id))


@dataclass(frozen=True)
class ListAcceptanceRuns:
    registry: TenantRegistryPort
    acceptance: AcceptanceRecordPort

    def execute(self, request: TenantRequest) -> tuple[AcceptanceReport, ...]:
        tenant = _in_cell(self.registry, request.tenant_id)
        return tuple(report_of(record) for record in self.acceptance.list_acceptance_checks(tenant.tenant_id))


@dataclass(frozen=True)
class ListBackups:
    registry: TenantRegistryPort

    def execute(self, request: TenantRequest) -> tuple[BackupView, ...]:
        tenant = _in_cell(self.registry, request.tenant_id)
        return tuple(backup_view(record) for record in self.registry.list_backups(tenant.tenant_id))
