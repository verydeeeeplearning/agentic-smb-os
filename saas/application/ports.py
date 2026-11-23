"""Interfaces the use cases need. Infrastructure implements them; nothing here knows how."""

from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import AbstractContextManager
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from saas.application.dtos import (AssetWarmup, ConnectionRegistered, ConsistentCopy, FeatureSourcePage, ProviderReply, RenderServicesRequest,
                                   ReplenishmentRegistered, ServiceUnit, TrialRunRequested)
from saas.domain.acceptance import AcceptanceFacts, AcceptanceRecord
from saas.domain.backup import BackupRecord, RestoreCheck
from saas.domain.cell import CellCatalog
from saas.domain.config_summary import ConfigSummary, DeliverySnapshot
from saas.domain.connector import ConnectorProvider
from saas.domain.custom_module import CustomModuleFacts
from saas.domain.fingerprint import DataFingerprint
from saas.domain.gateway_account import BuildLimits, GatewayAccount
from saas.domain.feature_request import FeatureEvent, FeatureRequest, FeatureSource, FeatureStatus
from saas.domain.intake import BusinessIntake
from saas.domain.lease import Lease
from saas.domain.model_usage import CallRecord, PeriodUsage, Purpose
from saas.domain.module_version import ModuleChange
from saas.domain.package import BundleCatalog, PackageSpec
from saas.domain.plan import ModuleManifest, PlanCatalog
from saas.domain.replenishment import ReplenishmentTerms
from saas.domain.secret import Secret
from saas.domain.service_role import ServiceRole
from saas.domain.tenant import Tenant
from saas.domain.tool_pack import ToolPackCatalog


class CodeChangePort(Protocol):
    def read(self, base: str, head: str = 'HEAD') -> tuple[str, str, tuple[ModuleChange, ...]]:
        """Return both resolved revisions and their addon changes."""


class ManifestReaderPort(Protocol):
    def read_all(self) -> Mapping[str, ModuleManifest]:
        """Every Odoo module known to the deployment, by technical name."""


class PlanCatalogPort(Protocol):
    def load(self) -> PlanCatalog:
        """The current plan definitions."""


class BundleCatalogPort(Protocol):
    def load(self) -> BundleCatalog:
        """The feature bundles a package may list. Raises a DomainError when the catalog breaks its own rules."""


class IntakeReaderPort(Protocol):
    def read(self, path: Path) -> BusinessIntake:
        """Read a submitted inquiry form or raise InvalidIntakeError."""


class PackageSpecPort(Protocol):
    """The numbered revisions of each customer's package. A stored revision never changes."""

    def add_package_spec(self, spec: PackageSpec, recorded_at: datetime) -> bool:
        """Store a revision. True when it was stored now, False when the same revision with the same content was already there.

        The same revision with other content raises PackageRevisionConflictError. A revision that is not the one after the
        latest (1 for the first) raises PackageRevisionOrderError. An unknown tenant raises TenantNotFoundError."""

    def latest_package_spec(self, tenant_id: str) -> PackageSpec | None: ...

    def list_package_specs(self, tenant_id: str) -> Sequence[PackageSpec]:
        """Every revision of the tenant, oldest first."""


class CellCatalogPort(Protocol):
    def load(self) -> CellCatalog:
        """The cells of the deployment. Raises a DomainError when the catalog breaks its own rules."""


class ServiceUnitWriterPort(Protocol):
    def write(self, request: RenderServicesRequest, units: Sequence[ServiceUnit]) -> tuple[str, ...]:
        """Render unit files for the requested platform without registering them."""


class ConfigSummaryPort(Protocol):
    def read_config_summary(self, database: str) -> ConfigSummary:
        """Read configuration evidence without payloads or writes to the tenant."""


class DeliverySnapshotPort(Protocol):
    def add_delivery_snapshot(self, record: DeliverySnapshot) -> None: ...

    def list_delivery_snapshots(self, tenant_id: str) -> tuple[DeliverySnapshot, ...]: ...

    def latest_delivery_snapshot(self, tenant_id: str, *, baseline: bool = False) -> DeliverySnapshot | None: ...


class ToolPackCatalogPort(Protocol):
    def load(self) -> ToolPackCatalog:
        """The tool packs the platform offers, with the Odoo modules each one needs."""


class DatabaseAdminPort(Protocol):
    def database_exists(self, name: str) -> bool: ...

    def create_database(self, name: str) -> None:
        """Create an empty database. Fails if it already exists."""

    def drop_database(self, name: str) -> None: ...

    def set_company_country(self, name: str, country_code: str) -> None:
        """Set the country of the main company of an initialised Odoo database."""

    def installed_modules(self, name: str) -> frozenset[str]: ...


class OdooRunnerPort(Protocol):
    def initialize_base(self, name: str) -> None:
        """Run Odoo once so the empty database receives the `base` module."""

    def install_modules(self, name: str, modules: Sequence[str]) -> None: ...

    def upgrade_modules(self, name: str, modules: Sequence[str]) -> None:
        """Update the modules in the database, as `odoo -u` does. Raises OdooCommandError when the update fails."""

    def warm_assets(self, name: str) -> AssetWarmup:
        """Open the web client once so the asset bundles are generated and stored in the database."""


class TenantRegistryPort(Protocol):
    """The control plane's own record of tenants, request keys and backups."""

    def register(self, request_key: str, fingerprint: str, tenant: Tenant) -> tuple[Tenant, bool]:
        """Store a new tenant under a request key, atomically.

        A known key with the same fingerprint returns (stored tenant, False); with another fingerprint it raises
        IdempotencyConflictError. A new key for a tenant id that exists raises TenantAlreadyExistsError, except when
        that tenant has failed: then it is replaced by the given tenant and (tenant, True) is returned."""

    def get(self, tenant_id: str) -> Tenant | None: ...

    def save(self, tenant: Tenant) -> None:
        """Replace the stored tenant. Raises TenantNotFoundError for an unknown id."""

    def list_all(self) -> Sequence[Tenant]:
        """Every tenant ordered by id."""

    def add_backup(self, tenant_id: str, record: BackupRecord) -> None: ...

    def latest_backup(self, tenant_id: str) -> BackupRecord | None:
        """The newest backup of any kind."""

    def list_backups(self, tenant_id: str) -> Sequence[BackupRecord]:
        """Every backup of the tenant, oldest first."""

    def remove_backup(self, tenant_id: str, location: str) -> None:
        """Forget one backup record. Removing a record that is not there is not an error."""

    def add_restore_check(self, tenant_id: str, check: RestoreCheck) -> None:
        """Raises TenantNotFoundError for an unknown tenant."""

    def latest_restore_check(self, tenant_id: str) -> RestoreCheck | None:
        """The newest restore test; of two at the same moment, the one added last."""


class TenantDatabasePort(Protocol):
    def exists(self, database: str) -> bool: ...

    def clone(self, source: str, database: str, *, disconnect_source: bool = False) -> None:
        """Copy a database and its file store under a new name. Fails if the target exists.

        `disconnect_source` ends other sessions on the source first; it is only for a source that is out of service."""

    def drop(self, database: str) -> None:
        """Remove the database and its file store. A missing database is not an error."""

    def installed_modules(self, database: str) -> frozenset[str]: ...

    def size_bytes(self, database: str) -> int: ...

    def create_empty(self, database: str) -> None:
        """Create a database with nothing in it, under a name this port may create. Fails if it exists."""

    def archive_files(self, database: str, archive: Path) -> tuple[int, int]:
        """Pack the file store of the database into one archive file. Returns the number of files packed and their size in bytes."""

    def unpack_files(self, database: str, archive: Path) -> None:
        """Unpack an archive made by archive_files as the file store of the database."""

    def fingerprint(self, database: str) -> DataFingerprint:
        """Describe the data of the database: row counts, content checksums, installed modules and file store size."""

    def consistent_copy(self, database: str) -> AbstractContextManager[ConsistentCopy]:
        """Hold a view of the database that does not change while the context is open, and describe it. A dump made from the
        view of the context is exactly the state the description names, whatever the tenant does meanwhile."""


class TenantAdminPort(Protocol):
    """Administration inside one tenant's Odoo database. Nothing here can uninstall a module or delete data."""

    def initialize(self, database: str, admin_password: Secret, roles: Sequence[ServiceRole],
                   keys_expire_at: datetime) -> Mapping[str, Secret]:
        """First run on a cloned database, in one Odoo session: set the administrator password, replace the identity
        values copied from the template (database.secret, database.uuid), create the service account of each role and
        return one API key per role name."""

    def issue_service_keys(self, database: str, roles: Sequence[ServiceRole], keys_expire_at: datetime) -> Mapping[str, Secret]:
        """Revoke the current keys of the roles and return one new key per role name."""

    def set_service_accounts_active(self, database: str, roles: Sequence[ServiceRole], active: bool) -> None: ...

    def set_modules_locked(self, database: str, modules: Collection[str], locked: bool) -> None:
        """Hide (or show again) the menus of the modules. The modules and their data stay."""

    def set_tool_packs(self, database: str, packs: Sequence[str]) -> None:
        """Write the ids of the tool packs this database may run, replacing the list that was there. An empty list switches
        every pack off except those that are always on. Nothing the packs already made is removed."""

    def run_setup(self, database: str, steps: Sequence[str]) -> None:
        """Run the named one-time preparations (saas.domain.package.SETUP_STEPS) in the given order. A step changes nothing
        when the database is already as it wants it, so the call can be repeated. Raises OdooCommandError when a step fails."""

    def install_workflows(self, database: str, workflows: Sequence[str]) -> None:
        """Write the ids of the workflows the customer's package delivers, replacing the list that was there, and install
        them for every store the database has. A store created later installs them itself. An empty list delivers none.
        Definitions the customer already has are never removed. The call can be repeated."""


class AcceptanceFactsPort(Protocol):
    def read_acceptance_facts(self, database: str, steps: Sequence[str], workflows: Sequence[str],
                              providers: Sequence[str] = (), *, count_names: Sequence[str] | None = None) -> AcceptanceFacts:
        """What the customer database holds, for the acceptance checks: the tool packs that are on, whether each of the
        setup steps holds, and for every active store its managers, members, connections, collections, the state of each of
        the workflows and, for each of the providers, how many connections read the real store with keys the control plane
        keeps. Read only: nothing in the database changes. A part that could not be read is None (a setup step is left
        out), never a guess. The installed modules are not read here. Raises OdooCommandError when the database could not
        be asked at all."""


class AcceptanceRecordPort(Protocol):
    """The kept results of acceptance checks. A stored record never changes."""

    def add_acceptance_check(self, record: AcceptanceRecord) -> None:
        """Raises TenantNotFoundError for an unknown tenant."""

    def latest_acceptance_check(self, tenant_id: str) -> AcceptanceRecord | None:
        """The newest record; of two at the same moment, the one added last."""

    def list_acceptance_checks(self, tenant_id: str) -> Sequence[AcceptanceRecord]:
        """Every record of the tenant, oldest first."""


class ProviderCatalogPort(Protocol):
    def load(self) -> Mapping[str, ConnectorProvider]:
        """The providers the installed Odoo modules register, by provider id. Raises a DomainError for a broken entry."""


class ConnectorAdminPort(Protocol):
    def register_connection(self, database: str, *, store_ref: str, provider: str, merchant_ref: str, name: str, mode: str,
                            credential_ref: str, fulfilment: str, owner_login: str | None) -> ConnectionRegistered:
        """Create the connection of one store in the customer database, in the name of a manager of that store, or find
        the one that is there with the same store, provider, store reference, mode and credential reference. The fulfilment
        policy of a found connection is brought to the one given. Credentials never pass through here, only their name.

        Raises ConnectorRefusedError when the database refuses (unknown store, no manager, provider not usable, a
        connection of the same store reference under another credential reference); nothing was changed then. Raises
        OdooCommandError when the database could not be asked."""


class ReplenishmentAdminPort(Protocol):
    def register_replenishment(self, database: str, *, store_ref: str, terms: ReplenishmentTerms, owner_login: str | None,
                               worker_login: str) -> ReplenishmentRegistered:
        """Bind one warehouse, one product and one supplier of the store as a customer replenishment environment, and switch
        on a monitor that watches it, in the name of a replenishment manager of the store, so the rules of the database
        decide as they do on the screen. A supplier of that exact name is found, and made only when there is none. Nothing is
        sent to a supplier. The monitor runs under the account `worker_login`, which has to belong to the store already.

        The same terms again give the same environment and monitor (the monitor is switched on again when it was off).
        Raises ReplenishmentRefusedError when the database refuses (unknown store, no such manager, unknown warehouse or
        product, a worker account that does not belong to the store, a setup outside what a customer environment may be,
        the same warehouse and product under other terms); nothing was changed then. Raises OdooCommandError when the
        database could not be asked."""


class CustomModuleReaderPort(Protocol):
    def read(self, folder: Path) -> CustomModuleFacts:
        """What the folder of a customer module says of itself. Nothing in the folder is imported or run.

        Raises CustomModuleUnreadableError when the folder is not a module whose manifest can be read."""


class TrialRunAdminPort(Protocol):
    def request_trial_run(self, database: str, *, store_ref: str, workflow: str, connection_ref: str, business_date: str,
                          owner_login: str | None) -> TrialRunRequested:
        """Make one run of the candidate version of a delivered workflow in the customer database, in the name of a manager
        of the store, so the rules of the database decide as they do on the screen. The run is only requested: a worker
        executes it.

        Raises TrialRunRefusedError when the database refuses (unknown store, no such manager, a workflow that is not
        installed in the store, an unknown connection); nothing was changed then. Raises OdooCommandError when the
        database could not be asked."""


class SecretStorePort(Protocol):
    """Raises SecretStoreError when the store itself cannot be used. A value that is not stored is None."""

    def put(self, tenant_id: str, name: str, secret: Secret) -> None: ...

    def get(self, tenant_id: str, name: str) -> Secret | None: ...

    def names(self, tenant_id: str) -> Sequence[str]:
        """The names stored for the tenant, sorted. Never a value."""

    def delete_all(self, tenant_id: str) -> None: ...


class SecretGeneratorPort(Protocol):
    def new_secret(self) -> Secret: ...


class ClockPort(Protocol):
    def now(self) -> datetime:
        """The current time, timezone-aware (UTC)."""


class BackupPort(Protocol):
    """One kind of backup. The record it returns carries that kind."""

    def create(self, tenant_id: str, database: str, taken_at: datetime) -> BackupRecord:
        """Copy the database (and its file store) of a tenant."""

    def restore(self, record: BackupRecord, database: str) -> None:
        """Create `database` from the backup. All or nothing: a failure leaves no database and no files behind, and raises
        BackupRestoreError. An existing database is never touched."""

    def expected_fingerprint(self, record: BackupRecord) -> DataFingerprint:
        """What a database restored from this backup has to look like."""

    def remove(self, record: BackupRecord) -> None:
        """Destroy the copy. A copy that is already gone is not an error."""


class ServiceProbePort(Protocol):
    def is_reachable(self, url: str) -> bool:
        """Whether something answers at the address. Never raises."""


class TenantLeasePort(Protocol):
    """Where leases are stored. The tenant row and the lease row are locked together, so a lease cannot be granted or renewed
    for a tenant that is being suspended or deleted at the same moment."""

    def transact(self, tenant_id: str, workload: str, decide: Callable[[Tenant | None, Lease | None], Lease | None]) -> Lease | None:
        """In one atomic step, call decide(tenant, current lease) and store the lease it returns (None stores nothing).
        Whatever decide raises leaves the stored lease unchanged and is raised to the caller. Returns what decide returned."""

    def list_all(self) -> Sequence[Lease]:
        """Every stored lease ordered by tenant and workload, expired ones included."""


class RuntimeStorePort(Protocol):
    """The private place where one tenant's workers keep their checkpoints and locks."""

    def create(self, tenant_id: str, password: Secret) -> Secret:
        """Create the store with credentials that reach nothing else. Returns the connection string. All or nothing:
        a failure leaves nothing behind, and an existing store raises RuntimeStoreExistsError."""

    def drop(self, tenant_id: str) -> None:
        """Remove the store and its credentials. A missing store is not an error."""


class GatewayAccountPort(Protocol):
    """Who may call the model gateway. A token is stored only as a hash."""

    def open(self, tenant_id: str, token: Secret, monthly_limit_micro_usd: int, *, build_token: Secret | None = None,
             build_limits: BuildLimits = BuildLimits()) -> None:
        """Raises GatewayAccountExistsError when the tenant already has an account."""

    def find_by_token(self, token: Secret) -> GatewayAccount | None: ...

    def find_by_tenant(self, tenant_id: str) -> GatewayAccount | None: ...

    def set_active(self, tenant_id: str, active: bool) -> None:
        """Raises GatewayAccountNotFoundError for an unknown tenant."""

    def set_limit(self, tenant_id: str, monthly_limit_micro_usd: int, *, build_limits: BuildLimits | None = None) -> None:
        """Raises GatewayAccountNotFoundError for an unknown tenant."""

    def issue_build_token(self, tenant_id: str, token_of: Callable[[], Secret]) -> bool:
        """Store a build token once, obtaining it under the account lock. Return whether the token was added."""

    def set_build_limits(self, tenant_id: str, limits: BuildLimits) -> None: ...

    def close(self, tenant_id: str) -> None:
        """Remove the token so it never authenticates again. The usage records stay. A missing account is not an error."""


class UsageLedgerPort(Protocol):
    """Record of every model call. Each change is atomic and serialised, so two calls cannot both take the last of a budget."""

    def record_call(self, tenant_id: str, period: str, decide: Callable[[PeriodUsage], CallRecord], *,
                    purpose: Purpose = Purpose.OPERATIONS) -> CallRecord:
        """Call decide with the usage of the period, store the record it returns and return it. Calls of one tenant run one at a time."""

    def change_call(self, call_id: str, decide: Callable[[CallRecord], CallRecord]) -> CallRecord:
        """Call decide with the stored record and store the record it returns. Raises CallNotFoundError for an unknown id."""

    def usage(self, tenant_id: str, period: str, *, purpose: Purpose = Purpose.OPERATIONS) -> PeriodUsage: ...

    def usage_by_tenant(self, period: str, *, purpose: Purpose = Purpose.OPERATIONS) -> Mapping[str, PeriodUsage]:
        """The usage of every tenant that has at least one call in the period, by tenant id."""

    def get(self, call_id: str) -> CallRecord | None: ...

    def settled_responses(self, tenant_id: str, response_ids: tuple[str, ...], *, purpose: Purpose) -> frozenset[str]: ...


class FeatureRequestSourcePort(Protocol):
    def read_feature_requests(self, database: str, after_id: int) -> FeatureSourcePage: ...


class FeatureRequestStorePort(Protocol):
    def cursor(self, tenant_id: str) -> int: ...
    def collect(self, tenant_id: str, rows: tuple[FeatureSource, ...]) -> int: ...
    def list(self, tenant_ids: tuple[str, ...], status: FeatureStatus | None) -> tuple[FeatureRequest, ...]: ...
    def get(self, feature_id: int) -> FeatureRequest | None: ...
    def history(self, feature_id: int) -> tuple[FeatureEvent, ...]: ...
    def change(self, feature_id: int, key: str, fingerprint: str, decide: Callable[[FeatureRequest], FeatureEvent]) -> FeatureEvent: ...


class ModelProviderPort(Protocol):
    def respond(self, payload: Mapping[str, Any]) -> ProviderReply:
        """Send a Responses API request. Any HTTP answer is returned as it is. Raises ProviderUnavailableError when no answer came."""


class IdGeneratorPort(Protocol):
    def new_id(self) -> str: ...
