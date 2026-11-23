"""Builds the use cases from a World of fakes, so every test module wires them the same way."""

from datetime import timedelta

from saas.application.backup_tenant import BackupTenant
from saas.application.cell_health import ReportCellHealth
from saas.application.change_package import ChangePackage
from saas.application.delete_tenant import DeleteTenant
from saas.application.model_budget import ChangeModelBudget, ReportModelUsage
from saas.application.prune_backups import PruneBackups
from saas.application.provision_tenant import ProvisionTenant
from saas.application.relay_model_call import RelayModelCall
from saas.application.register_replenishment import RegisterReplenishment
from saas.application.request_trial_run import RequestTrialRun
from saas.application.restore_backup import RestoreBackup
from saas.application.run_acceptance import RunAcceptance
from saas.application.scheduled_backups import RunScheduledBackups
from saas.application.suspend_tenant import ResumeTenant, SuspendTenant
from saas.application.tenant_lease import AcquireTenantLease, AssignWorker, ReleaseTenantLease, RenewTenantLease
from saas.application.upgrade_cell import UpgradeCell
from saas.application.usage_export import ExportUsage
from saas.domain.backup import PG_DUMP, SNAPSHOT
from saas.domain.model_usage import ModelPrice
from saas.domain.monitoring import MonitorThresholds
from saas.domain.replenishment import ReplenishmentLimits
from saas.domain.retention import RetentionPolicy
from saas.domain.secret import Secret
from saas.domain.tenant import TenantStatus
from saas.infrastructure.cell_registry import CellRegistry
from saas.tests.fakes import REPLENISHMENT_WORKER, ROLES, SHARED_CELL

LIFETIME = timedelta(days=90)
BUDGET = 2_000_000  # micro USD per month, the development default
PRICES = {'gpt-6-luna': ModelPrice('gpt-6-luna', input_micro_usd_per_10_tokens=1, output_micro_usd_per_10_tokens=5)}
ODOO_URL = 'http://{tenant_id}.localhost:8069'
GATEWAY_URL = 'http://127.0.0.1:8090'
TEMPLATES = ('smb_os_tpl_core', 'smb_os_tpl_starter', 'smb_os_tpl_growth')  # what a package may be copied from
REPLENISHMENT_LIMITS = ReplenishmentLimits(100_000, 1_000_000, 100_000_000, 120, 200, (1, 300), (1, 100), (25, 168, 2160))


def provision_tenant(w, *, catalog=None, roles=ROLES, **overrides):
    options = dict(cell=SHARED_CELL, template_prefix='smb_os_tpl_', key_lifetime=LIFETIME, runtime=w.runtime, gateway=w.gateway,
                   model_budget_micro_usd=BUDGET, tool_packs=w.tool_pack_catalog, runner=w.runner, bundles=w.bundles,
                   packages=w.registry, package_templates=TEMPLATES)
    options.update(overrides)
    return ProvisionTenant(w.registry, w.databases, w.admin, w.secrets, w.generator, w.clock, w.manifests, catalog or w.catalog, roles,
                           **options)


def change_package(w, cell=SHARED_CELL):
    return ChangePackage(w.registry, w.databases, w.runner, w.admin, w.secrets, w.manifests, w.bundles, w.tool_pack_catalog, w.registry,
                         w.gateway, w.clock, ROLES, backup_dump(w), restore_backup(w), suspend_tenant(w), resume_tenant(w),
                         cell=cell, model_budget_micro_usd=BUDGET)


def request_trial_run(w):
    return RequestTrialRun(w.registry, w.registry, w.bundles, w.admin, ReportModelUsage(w.registry, w.gateway, w.ledger, w.clock))


def register_replenishment(w):
    return RegisterReplenishment(w.registry, w.registry, w.admin, ROLES + (REPLENISHMENT_WORKER,), REPLENISHMENT_LIMITS)


def run_acceptance(w):
    return RunAcceptance(w.registry, w.registry, w.bundles, w.providers, w.databases, w.admin, w.registry, w.clock, ROLES)


def suspend_tenant(w):
    return SuspendTenant(w.registry, w.admin, w.clock, ROLES, w.gateway)


def resume_tenant(w):
    return ResumeTenant(w.registry, w.admin, ROLES, w.gateway)


def delete_tenant(w):
    return DeleteTenant(w.registry, w.databases, w.secrets, w.runtime, w.gateway, w.clock)


def acquire_lease(w):
    return AcquireTenantLease(w.leases, w.clock)


def renew_lease(w):
    return RenewTenantLease(w.leases, w.clock)


def release_lease(w):
    return ReleaseTenantLease(w.leases, w.clock)


def assign_worker(w):
    return AssignWorker(acquire_lease(w), release_lease(w), w.registry, w.secrets, odoo_url_template=ODOO_URL,
                        gateway_url=GATEWAY_URL)


def change_model_budget(w):
    return ChangeModelBudget(w.registry, w.gateway)


def report_model_usage(w):
    return ReportModelUsage(w.registry, w.gateway, w.ledger, w.clock)


def relay_model_call(w, **overrides):
    return RelayModelCall(w.gateway, w.ledger, w.provider, w.clock, w.ids, PRICES, **overrides)


def open_gateway_account(w, tenant_id='cafe1', token='tok-cafe1', limit=10_000):
    w.gateway.open(tenant_id, Secret(token), limit)
    return Secret(token)


def backup_snapshot(w):
    return BackupTenant(w.registry, w.backups, w.clock)


def backup_dump(w):
    return BackupTenant(w.registry, w.dumps, w.clock, allowed_statuses=(TenantStatus.ACTIVE, TenantStatus.SUSPENDED))


def backup_ports(w):
    return {SNAPSHOT: w.backups, PG_DUMP: w.dumps}


def restore_backup(w):
    return RestoreBackup(w.registry, backup_ports(w), w.databases, w.clock)


def scheduled_backups(w):
    return RunScheduledBackups(w.registry, backup_dump(w), restore_backup(w), w.clock)


def prune_backups(w, policy=RetentionPolicy()):
    return PruneBackups(w.registry, backup_ports(w), w.clock, policy)


def upgrade_cell(w, cell=SHARED_CELL, *, planner=None, snapshots=None, catalog_modules=()):
    return UpgradeCell(CellRegistry(w.registry, cell.name), w.databases, w.runner, backup_dump(w), restore_backup(w), suspend_tenant(w),
                       resume_tenant(w), w.catalog, w.clock, cell=cell, packages=w.registry, template_prefix='smb_os_tpl_',
                       planner=planner, snapshots=snapshots, catalog_modules=catalog_modules)


def cell_health(w, thresholds=MonitorThresholds()):
    return ReportCellHealth(w.registry, w.databases, w.leases, w.gateway, w.ledger, w.probe, w.clock, thresholds)


def export_usage(w):
    return ExportUsage(w.registry, w.gateway, w.ledger, w.clock)
