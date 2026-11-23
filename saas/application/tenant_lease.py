"""Use cases: which worker serves which tenant, and what a worker is given to do it.

A worker acquires a lease for one workload of one tenant and renews it while it works. Every grant and every renewal
looks at the tenant's status in the same atomic step, so suspending or deleting a tenant stops its workers at their next
renewal, without any message to the workers."""

import logging

from saas.application.dtos import (AcquireLeaseRequest, AssignWorkerRequest, LeaseGrant, ReleaseLeaseRequest, RenewLeaseRequest,
                                   WorkerAssignment)
from saas.application.errors import LeaseUnavailableError, MissingSecretError, TenantNotFoundError
from saas.application.ports import ClockPort, SecretStorePort, TenantLeasePort, TenantRegistryPort
from saas.application.tenant_support import load_tenant
from saas.domain.connector import COLLECTING_ROLE, CREDENTIAL_PREFIX
from saas.domain.errors import InvalidServiceRoleError, LeaseLostError
from saas.domain.gateway_account import BUILD_TOKEN_NAME
from saas.domain.lease import Lease, claim, release, renew, valid_holder, valid_ttl, valid_workload
from saas.domain.secret import Secret
from saas.domain.tenant import TenantStatus

_logger = logging.getLogger(__name__)


def _grant(lease: Lease) -> LeaseGrant:
    return LeaseGrant(lease.tenant_id, lease.workload, lease.holder, lease.epoch, lease.expires_at)


class AcquireTenantLease:
    def __init__(self, leases: TenantLeasePort, clock: ClockPort):
        self._leases, self._clock = leases, clock

    def execute(self, request: AcquireLeaseRequest) -> LeaseGrant:
        workload, holder, ttl = valid_workload(request.workload), valid_holder(request.holder), valid_ttl(request.ttl_seconds)

        def decide(tenant, current):
            if tenant is None:
                raise TenantNotFoundError(request.tenant_id)
            tenant.require(TenantStatus.ACTIVE, 'a worker lease')
            lease = claim(current, tenant_id=tenant.tenant_id, workload=workload, holder=holder, now=self._clock.now(), ttl=ttl)
            if lease is None:
                raise LeaseUnavailableError(f'{workload} of tenant {tenant.tenant_id} is served by another worker')
            return lease

        granted = self._leases.transact(request.tenant_id, workload, decide)
        _logger.info('lease %s of tenant %s: %s, epoch %d', workload, request.tenant_id, holder, granted.epoch)
        return _grant(granted)


class RenewTenantLease:
    """Strict: a lease that expired, was taken over, or belongs to a tenant that is no longer active is lost."""

    def __init__(self, leases: TenantLeasePort, clock: ClockPort):
        self._leases, self._clock = leases, clock

    def execute(self, request: RenewLeaseRequest) -> LeaseGrant:
        ttl = valid_ttl(request.ttl_seconds)

        def decide(tenant, current):
            if tenant is None or tenant.status is not TenantStatus.ACTIVE:
                raise LeaseLostError(f'tenant {request.tenant_id} is not in service')
            return renew(current, holder=request.holder, epoch=request.epoch, now=self._clock.now(), ttl=ttl)

        return _grant(self._leases.transact(request.tenant_id, request.workload, decide))


class ReleaseTenantLease:
    """A worker that stops says so, so the next worker does not have to wait for the expiry. Works for any tenant status."""

    def __init__(self, leases: TenantLeasePort, clock: ClockPort):
        self._leases, self._clock = leases, clock

    def execute(self, request: ReleaseLeaseRequest) -> None:
        self._leases.transact(request.tenant_id, request.workload, lambda _tenant, current: release(
            current, holder=request.holder, epoch=request.epoch, now=self._clock.now()))


class AssignWorker:
    """Gives a worker its lease together with everything it needs for that tenant, and nothing more.

    The worker receives the keys of the roles it asks for, never the others, and never the administrator password. The
    provider credentials of the tenant's connections go only to a worker that asked for the role that collects."""

    def __init__(self, acquire: AcquireTenantLease, release_lease: ReleaseTenantLease, registry: TenantRegistryPort,
                 secrets: SecretStorePort, *, odoo_url_template: str, gateway_url: str):
        self._acquire, self._release, self._registry, self._secrets = acquire, release_lease, registry, secrets
        self._odoo_url_template, self._gateway_url = odoo_url_template, gateway_url

    def execute(self, request: AssignWorkerRequest) -> WorkerAssignment:
        grant = self._acquire.execute(AcquireLeaseRequest(request.tenant_id, request.workload, request.holder, request.ttl_seconds))
        try:
            assignment = self._assemble(request, grant)
        except BaseException:
            self._release.execute(ReleaseLeaseRequest(request.tenant_id, request.workload, request.holder, grant.epoch))
            raise
        return assignment

    def _assemble(self, request: AssignWorkerRequest, grant: LeaseGrant) -> WorkerAssignment:
        tenant = load_tenant(self._registry, request.tenant_id)
        build = request.workload == 'build'
        if (build and request.roles != ('build_worker',)) or (not build and 'build_worker' in request.roles):
            raise InvalidServiceRoleError('the build role serves only the build workload')
        not_granted = [role for role in request.roles if role not in tenant.service_roles]
        if not_granted:
            raise InvalidServiceRoleError(f'tenant {tenant.tenant_id} has no service role {not_granted}')
        keys = {role: self._secret(tenant.tenant_id, f'service/{role}') for role in request.roles}
        credentials = {}
        if COLLECTING_ROLE in request.roles:
            credentials = {name: self._secret(tenant.tenant_id, name) for name in self._secrets.names(tenant.tenant_id)
                           if name.startswith(CREDENTIAL_PREFIX)}
        return WorkerAssignment(
            lease=grant, odoo_url=self._odoo_url_template.format(tenant_id=tenant.tenant_id), service_keys=keys,
            runtime_dsn=self._secret(tenant.tenant_id, 'runtime_dsn'), gateway_url=self._gateway_url,
            gateway_token=self._secret(tenant.tenant_id, BUILD_TOKEN_NAME if build else 'gateway_token'), connector_credentials=credentials)

    def _secret(self, tenant_id: str, name: str) -> Secret:
        secret = self._secrets.get(tenant_id, name)
        if secret is None:
            raise MissingSecretError(f'secret {name} of tenant {tenant_id} is not stored')
        return secret
