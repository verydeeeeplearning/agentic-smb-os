"""Data that crosses the use-case boundary. Plain values only, no domain entities."""

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from saas.domain.cell import DEFAULT_CELL
from saas.domain.config_summary import DeliverySnapshot
from saas.domain.fingerprint import DataFingerprint
from saas.domain.feature_request import FeatureEvent, FeatureRequest, FeatureSource, FeatureStatus
from saas.domain.intake import BusinessIntake, IntakeSuggestion
from saas.domain.module_version import VersionViolation
from saas.domain.package import PackageSpec
from saas.domain.replenishment import DEFAULT_INTERVAL_SECONDS
from saas.domain.secret import Secret
from saas.domain.upgrade_plan import UpgradePlan


@dataclass(frozen=True)
class ModuleVersionsRequest:
    base: str
    head: str = 'HEAD'


@dataclass(frozen=True)
class ModuleVersionsReport:
    base: str
    head: str
    modules: int
    passed: bool
    violations: tuple[VersionViolation, ...]


@dataclass(frozen=True)
class PlanClosureRequest:
    plan_name: str
    company_countries: frozenset[str] = frozenset()


@dataclass(frozen=True)
class PlanClosure:
    plan_name: str
    modules: tuple[str, ...]
    module_count: int


@dataclass(frozen=True)
class PlanChangeRequest:
    current_plan: str
    target_plan: str
    company_countries: frozenset[str] = frozenset()


@dataclass(frozen=True)
class PlanChangeResult:
    install: tuple[str, ...]
    lock: tuple[str, ...]


@dataclass(frozen=True)
class PlanToolPacksRequest:
    plan_name: str
    company_countries: frozenset[str] = frozenset()


@dataclass(frozen=True)
class PlanToolPacks:
    plan_name: str
    tool_packs: tuple[str, ...]  # the packs the plan switches on
    always_on: tuple[str, ...]  # the packs that are on in every plan


@dataclass(frozen=True)
class PackageClosureRequest:
    spec: PackageSpec
    company_countries: frozenset[str] = frozenset()


@dataclass(frozen=True)
class PackageClosure:
    tenant_id: str
    revision: int
    modules: tuple[str, ...]  # every module the customer database ends up with, sorted
    module_count: int
    selected_modules: tuple[str, ...]  # what the bundles and the customer name, before dependencies are added
    tool_packs: tuple[str, ...]
    workflows: tuple[str, ...]
    connectors: tuple[str, ...]
    setup: tuple[str, ...]
    model_budget_micro_usd: int | None


@dataclass(frozen=True)
class AssetWarmup:
    bundle_count: int
    seconds: float


@dataclass(frozen=True)
class BuildTemplateRequest:
    plan_name: str  # empty when the template is built from bundles
    database_name: str
    country_code: str = 'KR'
    bundles: tuple[str, ...] = ()

    def __post_init__(self):
        if bool(self.plan_name) == bool(self.bundles):
            raise ValueError('a template is built from a plan or from bundles, exactly one of the two')


@dataclass(frozen=True)
class BuildTemplateResult:
    plan_name: str
    database_name: str
    module_count: int
    warmed_bundles: int


@dataclass(frozen=True)
class TenantView:
    """What callers may see of a tenant. It carries no secret, only the names under which secrets are stored."""
    tenant_id: str
    plan_name: str
    status: str
    database_name: str
    service_roles: tuple[str, ...]
    locked_modules: tuple[str, ...]
    keys_expire_at: datetime | None
    suspended_at: datetime | None
    failure: str | None
    package_revision: int | None = None  # the package revision the database holds; None for a tenant on a plan
    cell: str = DEFAULT_CELL  # the cell the tenant belongs to for as long as it exists


@dataclass(frozen=True)
class PackageRevisionView:
    revision: int
    digest: str
    package: dict


@dataclass(frozen=True)
class PackageRevisionsView:
    tenant_id: str
    applied_revision: int | None
    revisions: tuple[PackageRevisionView, ...]
    delivery_snapshot: DeliverySnapshot | None

    def as_payload(self) -> dict:
        payload = {'tenant_id': self.tenant_id, 'applied_revision': self.applied_revision,
                   'revisions': [asdict(entry) for entry in self.revisions]}
        snapshot = self.delivery_snapshot
        if snapshot:
            report = asdict(snapshot)
            report['summary'] = snapshot.summary.as_payload() if snapshot.summary else None
            payload['delivery_snapshot'] = report
        return payload


@dataclass(frozen=True)
class BackupView:
    kind: str
    location: str
    taken_at: datetime
    size_bytes: int


@dataclass(frozen=True)
class ProvisionTenantRequest:
    request_key: str
    tenant_id: str
    plan_name: str


@dataclass(frozen=True)
class ProvisionPackageRequest:
    request_key: str
    spec: PackageSpec  # revision 1 of the customer's package; the tenant id is the one the package names


@dataclass(frozen=True)
class ChangePackageRequest:
    spec: PackageSpec  # the revision after the latest stored one, or the latest again to finish an interrupted change


@dataclass(frozen=True)
class ChangePackageResult:
    tenant: TenantView
    installed: tuple[str, ...]  # the modules Odoo was asked to add; their dependencies came with them
    locked: tuple[str, ...]  # modules this call hid because the package no longer has them
    unlocked: tuple[str, ...]  # modules this call showed again
    tool_packs: tuple[str, ...]  # what the database may run now
    backup: str | None  # the dump taken before the install; None when nothing had to be installed


@dataclass(frozen=True)
class ProvisionTenantResult:
    tenant: TenantView
    created: bool  # False when the request key was seen before and the stored result is returned


@dataclass(frozen=True)
class TenantRequest:
    tenant_id: str


@dataclass(frozen=True)
class CollectFeatureRequestsRequest:
    tenant_id: str | None = None


@dataclass(frozen=True)
class FeatureCollection:
    tenant_id: str
    added: int
    error: str | None = None


@dataclass(frozen=True)
class FeatureSourcePage:
    records: tuple[FeatureSource, ...]
    unread: str | None = None


@dataclass(frozen=True)
class ListFeatureRequestsRequest:
    tenant_id: str | None = None
    status: str | None = None


@dataclass(frozen=True)
class FeatureRequestView:
    request: FeatureRequest
    history: tuple[FeatureEvent, ...]
    available: tuple[FeatureStatus, ...]


@dataclass(frozen=True)
class ShowFeatureRequestRequest:
    feature_id: int


@dataclass(frozen=True)
class ChangeFeatureRequestStatusRequest:
    feature_id: int
    status: str
    expected: str
    request_key: str
    note: str = ''
    resolved_by: str = ''


@dataclass(frozen=True)
class ChangeTenantPlanRequest:
    tenant_id: str
    target_plan: str


@dataclass(frozen=True)
class DeleteTenantRequest:
    tenant_id: str
    confirm: str  # must equal tenant_id


@dataclass(frozen=True)
class AcquireLeaseRequest:
    tenant_id: str
    workload: str
    holder: str
    ttl_seconds: int


@dataclass(frozen=True)
class RenewLeaseRequest:
    tenant_id: str
    workload: str
    holder: str
    epoch: int
    ttl_seconds: int


@dataclass(frozen=True)
class ReleaseLeaseRequest:
    tenant_id: str
    workload: str
    holder: str
    epoch: int


@dataclass(frozen=True)
class LeaseGrant:
    tenant_id: str
    workload: str
    holder: str
    epoch: int
    expires_at: datetime


@dataclass(frozen=True)
class AssignWorkerRequest:
    tenant_id: str
    workload: str
    holder: str
    ttl_seconds: int
    roles: tuple[str, ...]  # the service roles this worker needs; it receives the keys of these roles only


@dataclass(frozen=True)
class WorkerAssignment:
    """Everything a worker needs to serve one tenant. It carries secrets; only the worker that asked may keep it."""
    lease: LeaseGrant
    odoo_url: str
    service_keys: Mapping[str, Secret]
    runtime_dsn: Secret
    gateway_url: str
    gateway_token: Secret
    # The provider credentials of the tenant's connections, by secret name. Empty unless the worker asked for the collecting role.
    connector_credentials: Mapping[str, Secret] = field(default_factory=dict)


@dataclass(frozen=True)
class ChangeModelBudgetRequest:
    tenant_id: str
    monthly_limit_micro_usd: int


@dataclass(frozen=True)
class SetBuildLimitsRequest:
    tenant_id: str
    allowance_micro_usd: int
    cap_micro_usd: int


@dataclass(frozen=True)
class ModelUsageRequest:
    tenant_id: str
    period: str | None = None  # YYYY-MM; the current month when missing


@dataclass(frozen=True)
class BuildUsageView:
    allowance_micro_usd: int | None
    cap_micro_usd: int | None
    settled_micro_usd: int
    held_micro_usd: int
    rejected_calls: int
    calls: int
    overage_micro_usd: int | None


@dataclass(frozen=True)
class ModelUsageView:
    tenant_id: str
    period: str
    monthly_limit_micro_usd: int
    used_micro_usd: int  # settled cost
    held_micro_usd: int  # reserved or unknown calls: money that may still be owed
    rejected_calls: int
    calls: int
    build: BuildUsageView | None = None


@dataclass(frozen=True)
class ProviderReply:
    status: int
    body: Mapping[str, Any]


@dataclass(frozen=True)
class RelayRequest:
    token: Secret
    payload: Mapping[str, Any]


@dataclass(frozen=True)
class RelayResult:
    status: int
    body: Mapping[str, Any]


@dataclass(frozen=True)
class RestoreBackupRequest:
    tenant_id: str
    location: str | None = None  # the newest backup of `kind` when missing
    kind: str = 'pg_dump'
    target_database: str | None = None  # the tenant's own database name when missing, and then only if that database is gone
    keep: bool = True  # False: the restore is only a test, the copy is removed afterwards


@dataclass(frozen=True)
class RestoreReport:
    tenant_id: str
    location: str
    database: str
    kept: bool
    seconds: float


@dataclass(frozen=True)
class ScheduledBackupRequest:
    interval_hours: int = 24
    verify: bool = False  # restore every new dump into a scratch database and compare it, then remove the copy

    def __post_init__(self):
        if type(self.interval_hours) is not int or self.interval_hours < 1:
            raise ValueError('the interval between backups is a whole number of hours, at least 1')


@dataclass(frozen=True)
class ScheduledBackupItem:
    tenant_id: str
    action: str  # backed_up, fresh (a recent dump exists) or failed
    location: str | None
    verified: bool | None  # None when verification was not asked for
    error: str | None


@dataclass(frozen=True)
class PruneBackupsRequest:
    dry_run: bool = False


@dataclass(frozen=True)
class PrunedBackup:
    tenant_id: str
    kind: str
    location: str
    taken_at: datetime
    removed: bool
    error: str | None


@dataclass(frozen=True)
class UpgradeCellRequest:
    modules: tuple[str, ...] = ()  # the Odoo modules to update, as in `odoo -u`
    tenants: tuple[str, ...] = ()  # every tenant of the cell when empty
    rehearse: bool = False  # upgrade restored copies only; no real tenant and no template is changed
    max_failures: int = 1  # the rollout stops when this many tenants failed; a rehearsal always goes through all
    include_templates: bool = True
    plan: Mapping[str, Any] | None = None
    use_catalog: bool = False

    def __post_init__(self):
        if sum((bool(self.modules), self.plan is not None, self.use_catalog)) != 1:
            raise ValueError('an upgrade needs modules, an upgrade plan or the catalog')
        if type(self.max_failures) is not int or self.max_failures < 1:
            raise ValueError('the failure limit is a whole number of at least 1')


def upgrade_plan_payload(plan: UpgradePlan) -> dict:
    payload = asdict(plan)
    payload['from'] = payload.pop('base')
    payload['to'] = payload.pop('head')
    return {'schema': 1, **json.loads(json.dumps(payload))}


@dataclass(frozen=True)
class TemplateUpgrade:
    database: str
    outcome: str
    detail: str


@dataclass(frozen=True)
class TenantUpgrade:
    tenant_id: str
    outcome: str
    backup: str | None  # the location of the dump taken before the change
    differences: tuple[str, ...]  # what an upgrade lost, when it did
    detail: str
    seconds: float


@dataclass(frozen=True)
class UpgradeReport:
    rehearsal: bool
    templates: tuple[TemplateUpgrade, ...]
    tenants: tuple[TenantUpgrade, ...]
    stopped: bool  # some tenants were not started because a template or too many tenants failed


@dataclass(frozen=True)
class RenderServicesRequest:
    cell: str
    target: str
    out: Path
    root: str
    python: str
    run_as: str
    control_database: str
    runtime_database: str
    pg_port: int


@dataclass(frozen=True)
class ServiceUnit:
    name: str
    run: str
    continuous: bool
    at: str | None
    every_minutes: int | None
    interval_seconds: int | None


@dataclass(frozen=True)
class DraftPackageRequest:
    tenant_id: str
    bundles: tuple[str, ...]  # what the customer asked for; required bundles and requirements are added
    revision: int = 1
    model_budget_micro_usd: int | None = None
    intake: BusinessIntake | None = None


@dataclass(frozen=True)
class IntakeReviewRequest:
    text: str
    decisions: dict[int, tuple[str, str]]


@dataclass(frozen=True)
class IntakeReview:
    intake: BusinessIntake | None = None
    suggestion: IntakeSuggestion | None = None
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class PackageDraft:
    spec: PackageSpec
    added_bundles: tuple[str, ...]  # in the draft although nobody asked for them
    intake_suggestion: IntakeSuggestion | None = None


@dataclass(frozen=True)
class BundleView:
    bundle_id: str
    title: str
    required: bool
    modules: tuple[str, ...]
    tool_packs: tuple[str, ...]
    connectors: tuple[str, ...]
    workflows: tuple[str, ...]
    requires: tuple[str, ...]
    setup: tuple[str, ...]
    checks: tuple[str, ...]  # the acceptance checks the bundle declares; the checks of its modules, packs and workflows follow by themselves
    covers: tuple[str, ...] = ()
    declared_by: str | None = None
    version: int = 1


@dataclass(frozen=True)
class AcceptanceRequest:
    tenant_id: str


@dataclass(frozen=True)
class AcceptanceItemView:
    owner: str  # the bundle that asks for the check, or 'custom_modules'
    check: str
    subject: str  # the workflow, for the checks of a delivered workflow; the provider, for the live connection check; otherwise empty
    verdict: str  # passed, failed or unknown
    detail: str


@dataclass(frozen=True)
class AcceptanceReport:
    """One run of the acceptance checks. `outcome` is accepted only when every item passed."""
    tenant_id: str
    revision: int
    digest: str
    checked_at: datetime
    outcome: str  # accepted, rejected or incomplete
    passed: int
    failed: int
    unknown: int
    items: tuple[AcceptanceItemView, ...]
    facts_error: str | None = None  # why Odoo could not be asked, when it could not


@dataclass(frozen=True)
class ScheduleAssignment:
    """One tenant a schedule service has to serve: the workload whose lease it takes and the service roles it asks for."""
    tenant_id: str
    workload: str
    roles: tuple[str, ...]
    workflows: tuple[str, ...]  # what the applied package delivers


@dataclass(frozen=True)
class MonitorAssignment:
    """One tenant a monitor service has to serve: the workload whose lease it takes and the service roles it asks for."""
    tenant_id: str
    workload: str
    roles: tuple[str, ...]


@dataclass(frozen=True)
class BuildAssignment:
    tenant_id: str
    workload: str = 'build'
    roles: tuple[str, ...] = ('build_worker',)


@dataclass(frozen=True)
class RegisterConnectorRequest:
    """One store of a customer at one provider. The credentials are secrets, so printing the request shows none of them."""
    tenant_id: str
    store_ref: str  # the public id of the store in the customer database
    provider: str
    merchant_ref: str  # how the provider names the store
    name: str
    credentials: Mapping[str, Secret]  # exactly the credential fields of the provider
    mode: str  # never assumed: the keys of a mock connection are sent to a mock address on the worker's computer
    fulfilment: str = 'immediate'
    owner_login: str | None = None  # the manager who receives the alerts; the first manager of the store when missing


@dataclass(frozen=True)
class ConnectionRegistered:
    """What the customer database answers to a registration."""
    connection_ref: str
    created: bool  # False when the connection was there already
    owner_login: str


@dataclass(frozen=True)
class CheckCustomModuleRequest:
    tenant_id: str
    path: str  # the folder of the module; its name is the name of the module


@dataclass(frozen=True)
class ViolationView:
    rule: str
    detail: str


@dataclass(frozen=True)
class CustomModuleReport:
    tenant_id: str
    module: str
    passed: bool
    violations: tuple[ViolationView, ...]
    shared_cell_ready: bool = False  # the rules are met and the code shows no effect on the process it runs in
    shared_cell_findings: tuple[ViolationView, ...] = ()  # the effects on the process; a module with one belongs in a cell of its own


@dataclass(frozen=True)
class RequestTrialRunRequest:
    """One trial run of a workflow the package delivers, for one business day of one connection of one store."""
    tenant_id: str
    store_ref: str  # the public id of the store in the customer database
    workflow: str  # the id of the delivered workflow
    connection_ref: str  # the public id of the connection whose data the run reads
    business_date: str  # YYYY-MM-DD
    owner_login: str | None = None  # the manager in whose name the run is requested; the first manager of the store when missing


@dataclass(frozen=True)
class TrialRunRequested:
    """What the customer database answers to a request: the run it made and the candidate version the run executes."""
    run_ref: str
    version_ref: str
    owner_login: str


@dataclass(frozen=True)
class TrialRunView:
    tenant_id: str
    store_ref: str
    workflow: str
    connection_ref: str
    business_date: str
    run_ref: str
    version_ref: str
    owner_login: str
    monthly_limit_micro_usd: int
    remaining_micro_usd: int  # what the month still allows, before this run


@dataclass(frozen=True)
class RegisterReplenishmentRequest:
    """The replenishment of one product in one warehouse of a customer store: the supplier, the price, and how the monitor watches it.

    Quantities are whole numbers of pieces and money is in the smallest unit of the company currency."""
    tenant_id: str
    store_ref: str  # the public id of the store in the customer database
    warehouse_code: str
    product_code: str  # the internal reference of the product
    supplier_name: str
    unit_price_minor: int
    reorder_point: int
    target_qty: int
    budget_minor: int  # the most one purchase may cost
    supplier_email: str | None = None  # used only when the supplier is not in the customer database yet
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS
    max_tasks: int | None = None  # when omitted, use the platform limit
    name: str | None = None
    owner_login: str | None = None  # the replenishment manager in whose name it is registered; the first one of the store when missing
    deadline_hours: int | None = None  # when omitted, use the platform deadline


@dataclass(frozen=True)
class ReplenishmentRegistered:
    """What the customer database answers to a registration."""
    environment_ref: str
    monitor_ref: str
    environment_created: bool  # False when the same binding was there already
    monitor_created: bool
    supplier_created: bool  # False when a supplier of that name was found
    owner_login: str
    environments: int  # active customer environments of the store after the registration
    monitors: int  # enabled monitors of the store that watch one


@dataclass(frozen=True)
class ReplenishmentRegistration:
    tenant_id: str
    store_ref: str
    warehouse_code: str
    product_code: str
    supplier_name: str
    name: str
    environment_ref: str
    monitor_ref: str
    environment_created: bool
    monitor_created: bool
    supplier_created: bool
    owner_login: str
    environments: int
    monitors: int


@dataclass(frozen=True)
class CellView:
    name: str
    title: str
    code_version: str
    odoo_url_template: str
    custom_modules_allowed: bool
    listed: bool  # False: customers are in this cell but the catalog no longer names it
    tenants: tuple[str, ...]  # the customers of the cell, in order of their ids


@dataclass(frozen=True)
class ConnectorRegistration:
    tenant_id: str
    connection_ref: str
    provider: str
    merchant_ref: str
    store_ref: str
    credential_ref: str  # what the customer database keeps instead of the credentials
    mode: str
    fulfilment: str
    created: bool


@dataclass(frozen=True)
class CellHealthRequest:
    gateway_url: str | None = None  # the model gateway is only checked when its address is given
    period: str | None = None  # the month whose model budget is read; the current month when missing


@dataclass(frozen=True)
class AlertView:
    severity: str
    code: str
    subject: str
    message: str


@dataclass(frozen=True)
class TenantHealth:
    tenant_id: str
    status: str
    database_exists: bool
    lease_count: int
    expired_lease_count: int
    max_lease_lag_seconds: float  # how long the most overdue lease has been expired; 0 when none is
    budget_used_micro_usd: int  # settled plus held
    budget_limit_micro_usd: int | None
    last_dump_age_seconds: float | None
    last_restore_check_ok: bool | None
    last_restore_check_age_seconds: float | None
    build_usage: BuildUsageView | None = None


@dataclass(frozen=True)
class CellHealthReport:
    generated_at: datetime
    period: str
    status_counts: Mapping[str, int]
    tenants: tuple[TenantHealth, ...]
    alerts: tuple[AlertView, ...]


@dataclass(frozen=True)
class ExportUsageRequest:
    period: str | None = None  # YYYY-MM; the current month when missing


@dataclass(frozen=True)
class UsageRow:
    tenant_id: str
    status: str  # the tenant status, or 'unknown' for a tenant the registry does not have
    period: str
    calls: int
    settled_micro_usd: int
    held_micro_usd: int
    rejected_calls: int
    monthly_limit_micro_usd: int | None  # None when the gateway account is closed
    build: BuildUsageView | None = None


@dataclass(frozen=True)
class UsageExport:
    period: str
    rows: tuple[UsageRow, ...]
    totals: UsageRow


@dataclass(frozen=True)
class ConsistentCopy:
    """A view of one tenant database that stays the same while it is open. `fingerprint` describes exactly that view, and a
    dump made with `snapshot` contains exactly that view, so the two can be compared even while the tenant keeps working."""
    snapshot: str
    fingerprint: DataFingerprint
