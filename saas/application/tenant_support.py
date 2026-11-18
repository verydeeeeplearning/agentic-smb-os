"""Small helpers the tenant use cases share."""

from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence

from saas.application.dtos import BackupView, TenantView
from saas.application.errors import AcceptanceNotApplicableError, TenantNotFoundError
from saas.application.ports import PackageSpecPort, SecretStorePort, TenantAdminPort, TenantRegistryPort
from saas.domain.backup import BackupRecord
from saas.domain.package import PackageSpec
from saas.domain.secret import Secret
from saas.domain.service_role import ServiceRole
from saas.domain.tenant import Tenant, TenantStatus

HIDDEN = '<hidden>'


def load_tenant(registry: TenantRegistryPort, tenant_id: str) -> Tenant:
    tenant = registry.get(tenant_id)
    if tenant is None:
        raise TenantNotFoundError(tenant_id)
    return tenant


def applied_package_spec(packages: PackageSpecPort, tenant: Tenant) -> PackageSpec | None:
    """The revision of the package the tenant is on, or None when that revision is not stored: nothing says what it was delivered.

    The tenant has to follow a package (its package revision is not None)."""
    specs = packages.list_package_specs(tenant.tenant_id)
    if len(specs) < tenant.package_revision:
        return None
    return specs[tenant.package_revision - 1]


def require_applied_spec(packages: PackageSpecPort, tenant: Tenant) -> PackageSpec:
    """The revision of the package the tenant is on, or AcceptanceNotApplicableError when that revision is not stored."""
    spec = applied_package_spec(packages, tenant)
    if spec is None:
        raise AcceptanceNotApplicableError(f'revision {tenant.package_revision} of the package of {tenant.tenant_id} is not on record')
    return spec


def served_tenants(registry: TenantRegistryPort, packages: PackageSpecPort, role: str) -> Iterator[tuple[Tenant, PackageSpec]]:
    """The active tenants that follow a package and have the service role, by tenant id, each with the revision it is on.

    A tenant whose applied revision is not stored is left out: nothing says what it was delivered."""
    for tenant in sorted(registry.list_all(), key=lambda tenant: tenant.tenant_id):
        if tenant.status is not TenantStatus.ACTIVE or tenant.package_revision is None or role not in tenant.service_roles:
            continue
        spec = applied_package_spec(packages, tenant)
        if spec is not None:
            yield tenant, spec


def to_view(tenant: Tenant) -> TenantView:
    return TenantView(tenant_id=tenant.tenant_id, plan_name=tenant.plan_name, status=tenant.status.value,
                      database_name=tenant.database_name, service_roles=tenant.service_roles,
                      locked_modules=tuple(sorted(tenant.locked_modules)), keys_expire_at=tenant.keys_expire_at,
                      suspended_at=tenant.suspended_at, failure=tenant.failure, package_revision=tenant.package_revision,
                      cell=tenant.cell)


def backup_view(record: BackupRecord) -> BackupView:
    return BackupView(kind=record.kind, location=record.location, taken_at=record.taken_at, size_bytes=record.size_bytes)


def roles_of(tenant: Tenant, roles: Sequence[ServiceRole]) -> tuple[ServiceRole, ...]:
    """The service roles this tenant was given when it was provisioned."""
    return tuple(role for role in roles if role.name in tenant.service_roles)


def roles_for_modules(roles: Sequence[ServiceRole], installed: Iterable[str]) -> tuple[ServiceRole, ...]:
    """The roles a tenant with these installed modules gets: those without a required module, or whose module is installed."""
    installed = frozenset(installed)
    return tuple(role for role in roles if role.required_module is None or role.required_module in installed)


def apply_module_locks(admin: TenantAdminPort, database: str, previously_locked: Collection[str],
                       locked: Collection[str]) -> tuple[frozenset[str], frozenset[str]]:
    """Hide the modules that are locked now and were not, show those that were locked and are not. Returns both sets."""
    previous, current = frozenset(previously_locked), frozenset(locked)
    newly_locked, unlocked = current - previous, previous - current
    if newly_locked:
        admin.set_modules_locked(database, newly_locked, True)
    if unlocked:
        admin.set_modules_locked(database, unlocked, False)
    return newly_locked, unlocked


def store_service_keys(secrets: SecretStorePort, tenant_id: str, roles: Iterable[ServiceRole], keys: Mapping[str, Secret]) -> None:
    """Keep the key of each role under service/<role name>, the name a lease reads it by."""
    for role in roles:
        secrets.put(tenant_id, f'service/{role.name}', keys[role.name])


def redact(text: str, secrets: Iterable[Secret]) -> str:
    """Replace every known secret value in a piece of text, so an adapter error cannot carry one into a log or the registry."""
    for secret in secrets:
        text = text.replace(secret.reveal(), HIDDEN)
    return text
