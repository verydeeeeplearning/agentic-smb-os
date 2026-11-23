"""Composition root of the control plane: the one place that picks adapters and hands them to the use cases."""

import os
import shutil
from dataclasses import dataclass, field
from datetime import timedelta
from functools import cached_property
from pathlib import Path

from saas.application.backup_tenant import BackupTenant
from saas.application.build_plan_template import BuildPlanTemplate
from saas.application.cell_health import ReportCellHealth
from saas.application.change_package import ChangePackage
from saas.application.change_plan import ChangePlan
from saas.application.check_custom_module import CheckCustomModule
from saas.application.check_module_versions import CheckModuleVersions
from saas.application.compute_package_closure import ComputePackageClosure
from saas.application.compute_plan_closure import ComputePlanClosure
from saas.application.delete_tenant import DeleteTenant
from saas.application.delivery_snapshots import DeliverySnapshots
from saas.application.draft_package import DraftPackage, ListBundles
from saas.application.validate_intake import INTAKE_DECISIONS, ReviewIntake, ValidateIntake
from saas.application.build_access import IssueBuildToken, SetBuildLimits
from saas.application.build_assignments import ListBuildAssignments
from saas.application.feature_requests import CollectFeatureRequests, ListFeatureRequests, ShowFeatureRequest, ChangeFeatureRequestStatus
from saas.application.errors import SecretStoreError
from saas.application.list_cells import ListCells
from saas.application.model_budget import ChangeModelBudget, ReportModelUsage
from saas.application.monitor_assignments import ListMonitorAssignments
from saas.application.plan_tool_packs import ShowPlanToolPacks
from saas.application.plan_upgrade import PlanUpgrade
from saas.application.provision_tenant import ProvisionTenant
from saas.application.prune_backups import PruneBackups
from saas.application.register_connector import ListConnectors, RegisterConnector
from saas.application.register_replenishment import RegisterReplenishment
from saas.application.render_services import RenderServices
from saas.application.relay_model_call import RelayModelCall
from saas.application.confirm_model_responses import ConfirmModelResponses
from saas.application.request_trial_run import RequestTrialRun
from saas.application.restore_backup import RestoreBackup
from saas.application.rotate_service_keys import RotateServiceKeys
from saas.application.run_acceptance import RunAcceptance
from saas.application.schedule_assignments import ListScheduleAssignments
from saas.application.service_assignments import ListServiceAssignments
from saas.application.scheduled_backups import RunScheduledBackups
from saas.application.suspend_tenant import ResumeTenant, SuspendTenant
from saas.application.tenant_lease import AcquireTenantLease, AssignWorker, ReleaseTenantLease, RenewTenantLease
from saas.application.tenant_queries import ListAcceptanceRuns, ListBackups, ListTenants, ShowPackageRevisions, ShowTenant
from saas.application.upgrade_cell import UpgradeCell
from saas.application.usage_export import ExportUsage
from saas.domain.backup import PG_DUMP, SNAPSHOT
from saas.domain.cell import DEFAULT_CELL, Cell, CellCatalog
from saas.domain.errors import InvalidCellError
from saas.domain.monitoring import MonitorThresholds
from saas.domain.package import PackageSpec
from saas.domain.retention import RetentionPolicy
from saas.domain.tenant import TenantStatus
from saas.infrastructure.addon_bundle_declarations import AddonBundleDeclarationReader
from saas.infrastructure.bundle_catalog_json import JsonBundleCatalogReader, format_package_spec, read_package_spec, write_package_spec
from saas.infrastructure.intake_json import JsonIntakeReader
from saas.infrastructure.platform_limits_json import read_replenishment_limits
from saas.infrastructure.cell_catalog_json import JsonCellCatalogReader
from saas.infrastructure.cell_registry import CellRegistry
from saas.infrastructure.cluster_snapshot_backup import ClusterSnapshotBackup
from saas.infrastructure.custom_module_check import CustomModuleFolderReader
from saas.infrastructure.encrypted_secret_store import SUFFIX as ENCRYPTED_SUFFIX
from saas.infrastructure.encrypted_secret_store import EncryptedFileSecretStore, new_key_file, read_key_file
from saas.infrastructure.file_secret_store import FileSecretStore
from saas.infrastructure.git_module_changes import GitModuleChangeReader
from saas.infrastructure.manifest_reader import OdooManifestReader
from saas.infrastructure.model_gateway_server import ModelGatewayServer
from saas.infrastructure.delivery_console.server import DeliveryConsoleServer
from saas.infrastructure.delivery_console.use_cases import DeliveryConsoleUseCases
from saas.infrastructure.model_prices_json import load_model_prices
from saas.infrastructure.odoo_config import addons_path_of
from saas.infrastructure.odoo_runner import SubprocessOdooRunner
from saas.infrastructure.odoo_shell_admin import OdooShellTenantAdmin
from saas.infrastructure.openai_responses_provider import OpenAiResponsesProvider, read_api_key
from saas.infrastructure.pg_dump_backup import PgDumpBackup
from saas.infrastructure.plan_catalog_json import JsonPlanCatalogReader
from saas.infrastructure.postgres_admin import PostgresDatabaseAdmin
from saas.infrastructure.postgres_gateway import PostgresGatewayAccounts, PostgresUsageLedger
from saas.infrastructure.postgres_feature_requests import PostgresFeatureRequests
from saas.infrastructure.postgres_registry import PostgresTenantRegistry
from saas.infrastructure.postgres_runtime_store import PostgresRuntimeStore
from saas.infrastructure.postgres_tenant_database import PostgresTenantDatabase
from saas.infrastructure.postgres_tenant_leases import PostgresTenantLeases
from saas.infrastructure.provider_catalog_json import AddonProviderCatalogReader
from saas.infrastructure.secret_rekey import rekey
from saas.infrastructure.service_probe import TcpServiceProbe
from saas.infrastructure.service_roles_json import load_service_roles
from saas.infrastructure.service_units import ServiceUnitWriter
from saas.infrastructure.system_services import RandomSecretGenerator, SystemClock, UuidGenerator
from saas.infrastructure.tool_pack_catalog_json import JsonToolPackCatalogReader, render_tool_pack_catalog
from saas.infrastructure.upgrade_plan_json import read_upgrade_plan as read_upgrade_plan, write_upgrade_plan as write_upgrade_plan

ROOT = Path(__file__).resolve().parents[2]


def module_versions_checker(root=ROOT):
    return CheckModuleVersions(GitModuleChangeReader(root))


# The environment variable that names the key file of the encrypted secret store. A deployment that sets it keeps every
# secret encrypted. It is read from the environment of the process and from nowhere else: no settings file and no
# command line option can point a process at another key.
KEY_FILE_VARIABLE = 'SMB_OS_SECRET_KEY_FILE'


def _key_file_from_environment() -> Path | None:
    value = os.environ.get(KEY_FILE_VARIABLE, '').strip()
    return Path(value) if value else None


@dataclass(frozen=True)
class ControlPlaneSettings:
    root: Path = ROOT
    pg_host: str = '127.0.0.1'
    pg_port: int = 54329
    pg_user: str = 'smb_os'
    control_database: str = 'smb_os_control'
    data_dir: Path = ROOT / '.local' / 'smb-os' / 'odoo-data'
    secrets_dir: Path = ROOT / '.local' / 'smb-os' / 'secrets'
    secret_key_file: Path | None = field(default_factory=_key_file_from_environment)  # None: the plain development store
    provider_addon_dirs: tuple[Path, ...] = (ROOT / 'custom_addons',)  # where the Odoo modules that register providers are
    odoo_python: Path = ROOT / '.venv-smb' / 'Scripts' / 'python.exe'
    cell: str = DEFAULT_CELL  # the cell this process works in: the cells file says what it is
    cells_file: Path | None = None  # None: saas/config/cells.json of the deployment
    odoo_config: Path | None = None  # None: the configuration file of the cell
    log_dir: Path = ROOT / '.local' / 'smb-os' / 'tenants'
    http_port: int = 8070
    template_prefix: str = 'smb_os_tpl_'
    core_template: str = 'smb_os_tpl_core'  # built from the bundles every package carries; the smallest database a package copies
    base_template: str = 'smb_os_tpl_base'
    template_log_dir: Path = ROOT / '.local' / 'smb-os' / 'templates'
    key_lifetime: timedelta = field(default=timedelta(days=90))
    runtime_database: str = 'smb_os_runtime_dev'
    # Temporary development default (2 USD per month). The real platform limits are undecided: plan document, section 4.2.
    model_budget_micro_usd: int = 2_000_000
    odoo_url_template: str | None = None  # None: the address of the cell
    gateway_url: str = 'http://127.0.0.1:8090'
    model_provider_url: str = 'https://api.openai.com/v1'
    model_key_file: Path = ROOT / '.local' / 'smb-os' / 'i3' / 'model.env'
    # Operations (6단계). The values of retention and thresholds are provisional defaults: plan document, sections 4.2 and 7.
    backup_dir: Path = ROOT / '.local' / 'smb-os' / 'backups' / 'tenants'
    pg_bin_dir: Path | None = ROOT / '.local' / 'smb-os' / 'pg-client'  # the folder with pg_dump and pg_restore; the PATH when missing
    retention: RetentionPolicy = RetentionPolicy()
    thresholds: MonitorThresholds = MonitorThresholds()


class ControlPlane:
    """Builds each adapter once and wires it into the use cases. Nothing else in the package knows the concrete classes."""

    def __init__(self, settings: ControlPlaneSettings = ControlPlaneSettings()):
        self.settings = settings

    @cached_property
    def _cell_catalog(self) -> JsonCellCatalogReader:
        return JsonCellCatalogReader(self.settings.cells_file or self.settings.root / 'saas' / 'config' / 'cells.json')

    @cached_property
    def cells(self) -> CellCatalog:
        return self._cell_catalog.load()

    @cached_property
    def cell(self) -> Cell:
        return self.cells.get(self.settings.cell)

    @property
    def _odoo_config(self) -> Path:
        return self.settings.odoo_config or self.settings.root / self.cell.odoo_config

    @property
    def _odoo_url_template(self) -> str:
        return self.settings.odoo_url_template or self.cell.odoo_url_template

    @cached_property
    def all_tenants(self) -> PostgresTenantRegistry:
        """The registry of the whole deployment. Only a command that has to see every cell uses it; the others use `registry`."""
        s = self.settings
        return PostgresTenantRegistry(database=s.control_database, host=s.pg_host, port=s.pg_port, user=s.pg_user)

    @cached_property
    def registry(self) -> CellRegistry:
        """The registry as the cell of this process sees it: its own customers, and a refusal naming the cell for any other."""
        return CellRegistry(self.all_tenants, self.cell.name)

    @cached_property
    def list_cells(self) -> ListCells:
        return ListCells(self._cell_catalog, self.all_tenants)

    @cached_property
    def list_tenants(self) -> ListTenants:
        return ListTenants(self.registry)

    @cached_property
    def show_tenant(self) -> ShowTenant:
        return ShowTenant(self.registry)

    @cached_property
    def show_package_revisions(self) -> ShowPackageRevisions:
        return ShowPackageRevisions(self.registry, self.registry, self.registry)

    @cached_property
    def list_acceptance_runs(self) -> ListAcceptanceRuns:
        return ListAcceptanceRuns(self.registry, self.registry)

    @cached_property
    def list_backups(self) -> ListBackups:
        return ListBackups(self.registry)

    def delivery_console(self, host: str, port: int) -> DeliveryConsoleServer:
        return DeliveryConsoleServer(host, port, DeliveryConsoleUseCases(
            list_tenants=self.list_tenants, show_tenant=self.show_tenant,
            show_package_revisions=self.show_package_revisions, list_acceptance_runs=self.list_acceptance_runs,
            list_backups=self.list_backups, list_connectors=self.list_connectors, report_model_usage=self.report_model_usage,
            run_acceptance=self.run_acceptance, list_bundles=self.list_bundles, cell_health=self.cell_health,
            review_intake=ReviewIntake(JsonIntakeReader.parse, self._bundles), draft_package=self.draft_package,
            compute_package_closure=self.compute_package_closure, format_package=format_package_spec,
            intake_decisions=INTAKE_DECISIONS, collect_feature_requests=self.collect_feature_requests,
            list_feature_requests=self.list_feature_requests, show_feature_request=self.show_feature_request,
            change_feature_request_status=self.change_feature_request_status))

    @cached_property
    def _feature_requests(self) -> PostgresFeatureRequests:
        s = self.settings
        return PostgresFeatureRequests(database=s.control_database, host=s.pg_host, port=s.pg_port, user=s.pg_user)

    @cached_property
    def collect_feature_requests(self) -> CollectFeatureRequests:
        return CollectFeatureRequests(self.registry, self._admin, self._feature_requests)

    @cached_property
    def list_feature_requests(self) -> ListFeatureRequests:
        return ListFeatureRequests(self.registry, self._feature_requests)

    @cached_property
    def show_feature_request(self) -> ShowFeatureRequest:
        return ShowFeatureRequest(self.registry, self._feature_requests)

    @cached_property
    def change_feature_request_status(self) -> ChangeFeatureRequestStatus:
        return ChangeFeatureRequestStatus(self.show_feature_request, self._feature_requests, self._clock)

    @cached_property
    def render_services(self) -> RenderServices:
        return RenderServices(self._cell_catalog, ServiceUnitWriter())

    def render_tool_packs(self, *, check: bool):
        return render_tool_pack_catalog(self.settings.provider_addon_dirs, self.settings.root / 'saas/config/tool_packs.json', check=check)

    @cached_property
    def databases(self) -> PostgresTenantDatabase:
        s = self.settings
        return PostgresTenantDatabase(filestore_root=s.data_dir / 'filestore', host=s.pg_host, port=s.pg_port, user=s.pg_user)

    @cached_property
    def secrets(self) -> FileSecretStore | EncryptedFileSecretStore:
        """The encrypted store when a key file is set, otherwise the plain development store. The two use different
        files of the same folder and never read each other's; `encrypt_secrets` moves a deployment from one to the other.
        A folder that holds encrypted secrets is never served by the plain store: a command started without the key
        would write new secrets in plain text beside them, where the processes that have the key do not look."""
        s = self.settings
        if s.secret_key_file is None:
            if any(Path(s.secrets_dir).glob(f'*{ENCRYPTED_SUFFIX}')):
                raise SecretStoreError(f'the secrets folder holds encrypted secrets: name their key file in {KEY_FILE_VARIABLE}')
            return FileSecretStore(s.secrets_dir)
        return EncryptedFileSecretStore(s.secrets_dir, read_key_file(self._outside_secrets(s.secret_key_file)))

    def _outside_secrets(self, key_file: Path) -> Path:
        """The key file with its full path. A key file inside the secrets folder is refused: a copy of that folder would hold the key."""
        key_file = Path(key_file).resolve()
        if key_file.is_relative_to(Path(self.settings.secrets_dir).resolve()):
            raise SecretStoreError(f'the key file {key_file} must be kept outside the secrets folder: a copy of that folder would hold the key')
        return key_file

    @property
    def secrets_encrypted(self) -> bool:
        return self.settings.secret_key_file is not None

    @staticmethod
    def new_secret_key(path: Path) -> None:
        """Write a new key file for the encrypted store. An existing file is never replaced."""
        new_key_file(path)

    def rekey_secrets(self, new_key_file: Path, *, dry_run: bool = False) -> dict:
        """Seal every secret again under the key in `new_key_file` (made with secret-key-new). The key in use is not edited: the old
        files go to a folder beside the secrets, and the old key file stays where it is. A dry run does everything but the change.
        Afterwards every process that reads the secrets has to be pointed at the new key file."""
        s = self.settings
        if not self.secrets_encrypted:
            raise SecretStoreError(f'no key file is set: create one with secret-key-new and name it in {KEY_FILE_VARIABLE}')
        successor = self._outside_secrets(new_key_file)  # the new key file is checked first, as the first thing the operator chose
        return rekey(s.secrets_dir, read_key_file(self._outside_secrets(s.secret_key_file)), read_key_file(successor), dry_run=dry_run)

    def encrypt_secrets(self) -> dict[str, dict[str, int]]:
        """Move the secrets of every tenant from the development store into the encrypted store, and remove the plain
        file of each tenant once all its values are encrypted and read back. A value that is already encrypted is kept:
        it is the newer one. Returns, by tenant, how many values were moved and how many were already there."""
        if not self.secrets_encrypted:
            raise SecretStoreError(f'no key file is set: create one with secret-key-new and name it in {KEY_FILE_VARIABLE}')
        plain, sealed, report = FileSecretStore(self.settings.secrets_dir), self.secrets, {}
        for tenant_id in plain.tenant_ids():
            known, counts = set(sealed.names(tenant_id)), {'moved': 0, 'already_encrypted': 0}
            for name in plain.names(tenant_id):
                value = plain.get(tenant_id, name)
                if name in known:
                    counts['already_encrypted'] += 1
                elif value is not None:
                    sealed.put(tenant_id, name, value)
                    if sealed.get(tenant_id, name) != value:
                        raise SecretStoreError(f'the secret {name} of tenant {tenant_id} did not read back; its plain file was kept')
                    counts['moved'] += 1
            plain.delete_all(tenant_id)
            report[tenant_id] = counts
        return report

    @cached_property
    def providers(self) -> AddonProviderCatalogReader:
        return AddonProviderCatalogReader(self.settings.provider_addon_dirs)

    @cached_property
    def _manifests(self) -> OdooManifestReader:
        """The modules of the cell: the folders of the addons_path of its Odoo configuration. A deployment that has not written the
        configuration of the shared cell yet reads the folders of the repository; a dedicated cell never does."""
        root, config = self.settings.root, self._odoo_config
        if config.is_file():
            return OdooManifestReader(addons_path_of(config, root))
        if self.cell.name != DEFAULT_CELL:
            raise InvalidCellError(f'cell {self.cell.name}: its Odoo configuration {config} does not exist')
        return OdooManifestReader([root / 'odoo' / 'addons', root / 'addons', root / 'custom_addons'])

    @cached_property
    def _catalog(self) -> JsonPlanCatalogReader:
        return JsonPlanCatalogReader(self.settings.root / 'saas' / 'config' / 'plans.json')

    @cached_property
    def _tool_pack_catalog(self) -> JsonToolPackCatalogReader:
        return JsonToolPackCatalogReader(self.settings.root / 'saas' / 'config' / 'tool_packs.json')

    @cached_property
    def _bundles(self) -> JsonBundleCatalogReader:
        reader = AddonBundleDeclarationReader(self.settings.provider_addon_dirs)
        return JsonBundleCatalogReader(self.settings.root / 'saas' / 'config' / 'bundles.json', reader.load)

    @cached_property
    def _package_templates(self) -> tuple[str, ...]:
        """The databases a package may be copied from: the core template and the template of every plan."""
        return (self.settings.core_template, self.settings.base_template,
                *(self.settings.template_prefix + name for name in self._catalog.load().names()))

    @cached_property
    def _roles(self):
        catalog = self._bundles.load()
        declared = tuple(role for entry in catalog.declarations.values() for role in entry.service_roles)
        return load_service_roles(self.settings.root / 'saas' / 'config' / 'service_roles.json', declared)

    @cached_property
    def _admin(self) -> OdooShellTenantAdmin:
        s = self.settings
        return OdooShellTenantAdmin(root=s.root, python=s.odoo_python, config=self._odoo_config, log_dir=s.log_dir,
                                    declared_setup=bool(self._bundles.load().declarations))

    @cached_property
    def _runner(self) -> SubprocessOdooRunner:
        s = self.settings
        return SubprocessOdooRunner(root=s.root, python=s.odoo_python, config=self._odoo_config, log_dir=s.log_dir, port=s.http_port)

    @cached_property
    def compute_plan_closure(self) -> ComputePlanClosure:
        return ComputePlanClosure(self._manifests, self._catalog)

    @staticmethod
    def read_package(path: Path) -> PackageSpec:
        """One customer package from the JSON file an operator wrote."""
        return read_package_spec(path)

    @staticmethod
    def write_package(path: Path, spec: PackageSpec) -> None:
        """A drafted package as a new JSON file; an existing file is never replaced."""
        write_package_spec(path, spec)

    @cached_property
    def draft_package(self) -> DraftPackage:
        return DraftPackage(self._bundles)

    @cached_property
    def validate_intake(self) -> ValidateIntake:
        return ValidateIntake(JsonIntakeReader())

    @cached_property
    def list_bundles(self) -> ListBundles:
        return ListBundles(self._bundles)

    @cached_property
    def compute_package_closure(self) -> ComputePackageClosure:
        return ComputePackageClosure(self._manifests, self._bundles)

    @cached_property
    def show_plan_tool_packs(self) -> ShowPlanToolPacks:
        return ShowPlanToolPacks(self._manifests, self._catalog, self._tool_pack_catalog)

    @cached_property
    def build_plan_template(self) -> BuildPlanTemplate:
        s = self.settings
        runner = SubprocessOdooRunner(root=s.root, python=s.odoo_python, config=self._odoo_config, log_dir=s.template_log_dir,
                                      port=s.http_port, language='ko_KR')
        admin = PostgresDatabaseAdmin(host=s.pg_host, port=s.pg_port, user=s.pg_user)
        return BuildPlanTemplate(self._manifests, self._catalog, admin, runner, allowed_prefix=s.template_prefix, bundles=self._bundles)

    @cached_property
    def _clock(self) -> SystemClock:
        return SystemClock()

    @cached_property
    def leases(self) -> PostgresTenantLeases:
        s = self.settings
        return PostgresTenantLeases(database=s.control_database, host=s.pg_host, port=s.pg_port, user=s.pg_user)

    @cached_property
    def runtime_store(self) -> PostgresRuntimeStore:
        s = self.settings
        return PostgresRuntimeStore(database=s.runtime_database, host=s.pg_host, port=s.pg_port, user=s.pg_user)

    @cached_property
    def gateway_accounts(self) -> PostgresGatewayAccounts:
        s = self.settings
        return PostgresGatewayAccounts(database=s.control_database, host=s.pg_host, port=s.pg_port, user=s.pg_user)

    @cached_property
    def usage_ledger(self) -> PostgresUsageLedger:
        s = self.settings
        return PostgresUsageLedger(database=s.control_database, host=s.pg_host, port=s.pg_port, user=s.pg_user)

    @cached_property
    def delivery_snapshots(self) -> DeliverySnapshots:
        return DeliverySnapshots(self._admin, self.registry, self._clock, self.cell.code_version)

    @cached_property
    def provision_tenant(self) -> ProvisionTenant:
        return ProvisionTenant(self.registry, self.databases, self._admin, self.secrets, RandomSecretGenerator(), self._clock,
                               self._manifests, self._catalog, self._roles, template_prefix=self.settings.template_prefix,
                               cell=self.cell, key_lifetime=self.settings.key_lifetime, runtime=self.runtime_store,
                               gateway=self.gateway_accounts, model_budget_micro_usd=self.settings.model_budget_micro_usd,
                               tool_packs=self._tool_pack_catalog, runner=self._runner, bundles=self._bundles,
                               packages=self.registry, package_templates=self._package_templates, snapshots=self.delivery_snapshots)

    @cached_property
    def change_plan(self) -> ChangePlan:
        return ChangePlan(self.registry, self.databases, self._runner, self._admin, self._manifests, self._catalog, self._tool_pack_catalog)

    @cached_property
    def change_package(self) -> ChangePackage:
        return ChangePackage(self.registry, self.databases, self._runner, self._admin, self.secrets, self._manifests, self._bundles,
                             self._tool_pack_catalog, self.registry, self.gateway_accounts, self._clock, self._roles, self.backup_dump,
                             self.restore_backup, self.suspend_tenant, self.resume_tenant,
                             cell=self.cell, model_budget_micro_usd=self.settings.model_budget_micro_usd, snapshots=self.delivery_snapshots)

    @cached_property
    def run_acceptance(self) -> RunAcceptance:
        return RunAcceptance(self.registry, self.registry, self._bundles, self.providers, self.databases, self._admin, self.registry,
                             self._clock, self._roles)

    @cached_property
    def check_custom_module(self) -> CheckCustomModule:
        return CheckCustomModule(CustomModuleFolderReader(), self._manifests)

    @cached_property
    def request_trial_run(self) -> RequestTrialRun:
        return RequestTrialRun(self.registry, self.registry, self._bundles, self._admin, self.report_model_usage)

    @cached_property
    def register_replenishment(self) -> RegisterReplenishment:
        limits = read_replenishment_limits(self.settings.root)
        return RegisterReplenishment(self.registry, self.registry, self._admin, self._roles, limits)

    @cached_property
    def register_connector(self) -> RegisterConnector:
        return RegisterConnector(self.registry, self.providers, self.secrets, self._admin)

    @cached_property
    def list_connectors(self) -> ListConnectors:
        return ListConnectors(self.registry, self.secrets)

    @cached_property
    def suspend_tenant(self) -> SuspendTenant:
        return SuspendTenant(self.registry, self._admin, self._clock, self._roles, self.gateway_accounts)

    @cached_property
    def resume_tenant(self) -> ResumeTenant:
        return ResumeTenant(self.registry, self._admin, self._roles, self.gateway_accounts)

    @cached_property
    def rotate_service_keys(self) -> RotateServiceKeys:
        return RotateServiceKeys(self.registry, self._admin, self.secrets, self._clock, self._roles,
                                 key_lifetime=self.settings.key_lifetime)

    def pg_tool(self, name: str) -> str:
        """pg_dump or pg_restore: the one in the tool folder when it has it, otherwise the one on the PATH."""
        folder = self.settings.pg_bin_dir
        if folder is not None:
            for candidate in (f'{name}.exe', name):
                if (folder / candidate).is_file():
                    return str(folder / candidate)
        return shutil.which(name) or name

    @cached_property
    def _snapshot_backup(self) -> ClusterSnapshotBackup:
        return ClusterSnapshotBackup(self.databases)

    @cached_property
    def _dump_backup(self) -> PgDumpBackup:
        s = self.settings
        return PgDumpBackup(self.databases, root=s.backup_dir, pg_dump=self.pg_tool('pg_dump'), pg_restore=self.pg_tool('pg_restore'),
                            host=s.pg_host, port=s.pg_port, user=s.pg_user)

    @cached_property
    def backup_tenant(self) -> BackupTenant:
        return BackupTenant(self.registry, self._snapshot_backup, self._clock)

    @cached_property
    def backup_dump(self) -> BackupTenant:
        return BackupTenant(self.registry, self._dump_backup, self._clock, allowed_statuses=(TenantStatus.ACTIVE, TenantStatus.SUSPENDED))

    @cached_property
    def _backup_ports(self) -> dict:
        return {SNAPSHOT: self._snapshot_backup, PG_DUMP: self._dump_backup}

    @cached_property
    def restore_backup(self) -> RestoreBackup:
        return RestoreBackup(self.registry, self._backup_ports, self.databases, self._clock)

    @cached_property
    def scheduled_backups(self) -> RunScheduledBackups:
        return RunScheduledBackups(self.registry, self.backup_dump, self.restore_backup, self._clock)

    @cached_property
    def prune_backups(self) -> PruneBackups:
        return PruneBackups(self.registry, self._backup_ports, self._clock, self.settings.retention)

    @cached_property
    def upgrade_planner(self) -> PlanUpgrade:
        bundles = self._bundles.load()
        return PlanUpgrade(GitModuleChangeReader(self.settings.root), self.databases, self.registry, self._catalog,
                           cell=self.cell, template_prefix=self.settings.template_prefix,
                           extra_templates=(self.settings.core_template, self.settings.base_template),
                           required_modules=bundles.modules_of(bundles.required()))

    @cached_property
    def upgrade_cell(self) -> UpgradeCell:
        bundles = self._bundles.load()
        addon_modules = tuple(dict.fromkeys(module for bundle in bundles.bundles
                                           for module in bundle.modules if bundle.declared_by or module.startswith('agentic_smb')))
        return UpgradeCell(self.registry, self.databases, self._runner, self.backup_dump, self.restore_backup, self.suspend_tenant,
                           self.resume_tenant, self._catalog, self._clock, cell=self.cell, packages=self.registry,
                           template_prefix=self.settings.template_prefix,
                           extra_templates=(self.settings.core_template, self.settings.base_template),
                           required_modules=bundles.modules_of(bundles.required()), planner=self.upgrade_planner,
                           snapshots=self.delivery_snapshots, catalog_modules=addon_modules)

    @cached_property
    def cell_health(self) -> ReportCellHealth:
        return ReportCellHealth(self.registry, self.databases, self.leases, self.gateway_accounts, self.usage_ledger, TcpServiceProbe(),
                                self._clock, self.settings.thresholds)

    @cached_property
    def _declared_assignments(self) -> ListServiceAssignments | None:
        if self._bundles.load().declarations:
            return ListServiceAssignments(self.registry, self.registry, self._bundles)
        return None

    @cached_property
    def schedule_assignments(self) -> ListScheduleAssignments:
        return ListScheduleAssignments(self.registry, self.registry, declared=self._declared_assignments)

    @cached_property
    def monitor_assignments(self) -> ListMonitorAssignments:
        return ListMonitorAssignments(self.registry, self.registry, declared=self._declared_assignments)

    @cached_property
    def export_usage(self) -> ExportUsage:
        return ExportUsage(self.registry, self.gateway_accounts, self.usage_ledger, self._clock)

    @cached_property
    def delete_tenant(self) -> DeleteTenant:
        return DeleteTenant(self.registry, self.databases, self.secrets, self.runtime_store, self.gateway_accounts, self._clock)

    @cached_property
    def acquire_lease(self) -> AcquireTenantLease:
        return AcquireTenantLease(self.leases, self._clock)

    @cached_property
    def renew_lease(self) -> RenewTenantLease:
        return RenewTenantLease(self.leases, self._clock)

    @cached_property
    def release_lease(self) -> ReleaseTenantLease:
        return ReleaseTenantLease(self.leases, self._clock)

    @cached_property
    def assign_worker(self) -> AssignWorker:
        s = self.settings
        return AssignWorker(self.acquire_lease, self.release_lease, self.registry, self.secrets,
                            odoo_url_template=self._odoo_url_template, gateway_url=s.gateway_url)

    @cached_property
    def change_model_budget(self) -> ChangeModelBudget:
        return ChangeModelBudget(self.registry, self.gateway_accounts)

    @cached_property
    def issue_build_token(self) -> IssueBuildToken:
        build = next(role for role in self._roles if role.name == 'build_worker')
        return IssueBuildToken(self.registry, self.gateway_accounts, self.secrets, RandomSecretGenerator(), self._admin, build)

    @cached_property
    def build_assignments(self) -> ListBuildAssignments:
        return ListBuildAssignments(self.registry, self.gateway_accounts)

    @cached_property
    def set_build_limits(self) -> SetBuildLimits:
        return SetBuildLimits(self.registry, self.gateway_accounts)

    @cached_property
    def report_model_usage(self) -> ReportModelUsage:
        return ReportModelUsage(self.registry, self.gateway_accounts, self.usage_ledger, self._clock)

    @property
    def confirm_model_responses(self) -> ConfirmModelResponses:
        return ConfirmModelResponses(self.usage_ledger)

    def model_gateway_server(self, host: str, port: int) -> ModelGatewayServer:
        """The gateway process. It is the only one that reads the provider key, and only when it is built."""
        s = self.settings
        provider = OpenAiResponsesProvider(base_url=s.model_provider_url, key=read_api_key(s.model_key_file))
        prices = load_model_prices(s.root / 'saas' / 'config' / 'model_prices.json')
        relay = RelayModelCall(self.gateway_accounts, self.usage_ledger, provider, self._clock, UuidGenerator(), prices)
        return ModelGatewayServer(relay, host=host, port=port)
