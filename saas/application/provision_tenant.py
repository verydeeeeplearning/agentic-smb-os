"""Use case: create a tenant from the template database of its plan.

The request key makes the call safe to repeat. Either the tenant ends up active with its secrets stored, or it ends
up failed with nothing left behind that this call created."""

import hashlib
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta

from saas.application.compute_plan_closure import ComputePlanClosure
from saas.application.dtos import PlanClosureRequest, ProvisionTenantRequest, ProvisionTenantResult
from saas.application.errors import DatabaseAlreadyExistsError, TemplateVerificationError
from saas.application.ports import (ClockPort, GatewayAccountPort, ManifestReaderPort, PlanCatalogPort, RuntimeStorePort,
                                    SecretGeneratorPort, SecretStorePort, TenantAdminPort, TenantDatabasePort,
                                    TenantRegistryPort, ToolPackCatalogPort)
from saas.application.tenant_support import redact, roles_for_modules, to_view
from saas.domain.secret import Secret
from saas.domain.service_role import ServiceRole
from saas.domain.tenant import Tenant
from saas.domain.tool_pack import tool_packs_of_plan

_logger = logging.getLogger(__name__)
COUNTRY = 'KR'  # the templates are built with a Korean company, so a tenant cloned from one is Korean too


@dataclass
class _Progress:
    """What this call has created so far, so a failure removes exactly that and nothing it did not create."""
    database: bool = False
    runtime: bool = False
    gateway: bool = False


def fingerprint(request: ProvisionTenantRequest) -> str:
    return hashlib.sha256(f'{request.tenant_id}\n{request.plan_name}'.encode()).hexdigest()


class ProvisionTenant:
    def __init__(self, registry: TenantRegistryPort, databases: TenantDatabasePort, admin: TenantAdminPort,
                 secrets: SecretStorePort, generator: SecretGeneratorPort, clock: ClockPort,
                 manifests: ManifestReaderPort, catalog: PlanCatalogPort, roles: Sequence[ServiceRole], *,
                 template_prefix: str, key_lifetime: timedelta, runtime: RuntimeStorePort, gateway: GatewayAccountPort,
                 model_budget_micro_usd: int, tool_packs: ToolPackCatalogPort):
        self._registry, self._databases, self._admin = registry, databases, admin
        self._secrets, self._generator, self._clock = secrets, generator, clock
        self._catalog, self._closure = catalog, ComputePlanClosure(manifests, catalog)
        self._roles, self._template_prefix, self._key_lifetime = tuple(roles), template_prefix, key_lifetime
        self._runtime, self._gateway, self._model_budget = runtime, gateway, model_budget_micro_usd
        self._tool_packs = tool_packs

    def execute(self, request: ProvisionTenantRequest) -> ProvisionTenantResult:
        now = self._clock.now()
        tenant = Tenant.request(request.tenant_id, request.plan_name, now)  # checks the id
        self._catalog.load().selected_apps(request.plan_name)  # checks the plan
        registered, created = self._registry.register(request.request_key, fingerprint(request), tenant)
        if not created:
            return ProvisionTenantResult(to_view(registered), created=False)
        _logger.info('provisioning tenant %s on plan %s', tenant.tenant_id, tenant.plan_name)
        progress, known = _Progress(), []
        try:
            if self._databases.exists(tenant.database_name):
                raise DatabaseAlreadyExistsError(tenant.database_name)  # never drop a database this call did not create
            self._databases.clone(self._template_prefix + tenant.plan_name, tenant.database_name)
            progress.database = True
            installed = self._verified_modules(tenant)
            packs = tool_packs_of_plan(self._catalog.load(), self._tool_packs.load(), tenant.plan_name, installed)
            admin_password = self._generator.new_secret()
            known.append(admin_password)
            roles = roles_for_modules(self._roles, installed)
            expires = now + self._key_lifetime
            keys = self._admin.initialize(tenant.database_name, admin_password, roles, expires)
            known.extend(keys.values())
            self._admin.set_tool_packs(tenant.database_name, packs)
            self._store(tenant.tenant_id, admin_password, roles, keys)
            self._open_runtime_and_gateway(tenant.tenant_id, progress, known)
            active = tenant.activate(tuple(role.name for role in roles), expires)
            self._registry.save(active)
        except BaseException as error:
            self._fail(tenant, progress, known, error)
            raise
        _logger.info('tenant %s is active with %d service roles', tenant.tenant_id, len(roles))
        return ProvisionTenantResult(to_view(active), created=True)

    def _verified_modules(self, tenant: Tenant) -> frozenset[str]:
        expected = frozenset(self._closure.execute(PlanClosureRequest(tenant.plan_name, frozenset({COUNTRY}))).modules)
        installed = self._databases.installed_modules(tenant.database_name)
        if installed != expected:
            raise TemplateVerificationError(
                f'template of {tenant.plan_name}: missing {sorted(expected - installed)}; unexpected {sorted(installed - expected)}')
        return installed

    def _store(self, tenant_id: str, admin_password: Secret, roles: Sequence[ServiceRole], keys) -> None:
        self._secrets.put(tenant_id, 'admin_password', admin_password)
        for role in roles:
            self._secrets.put(tenant_id, f'service/{role.name}', keys[role.name])

    def _open_runtime_and_gateway(self, tenant_id: str, progress: _Progress, known: list[Secret]) -> None:
        password = self._generator.new_secret()
        known.append(password)
        dsn = self._runtime.create(tenant_id, password)  # all or nothing: when it raises there is nothing to remove
        progress.runtime = True
        known.append(dsn)
        self._secrets.put(tenant_id, 'runtime_dsn', dsn)
        token = self._generator.new_secret()
        known.append(token)
        self._gateway.open(tenant_id, token, self._model_budget)
        progress.gateway = True
        self._secrets.put(tenant_id, 'gateway_token', token)

    def _fail(self, tenant: Tenant, progress: _Progress, known: list[Secret], error: BaseException) -> None:
        reason = redact(f'{type(error).__name__}: {error}', known)
        if progress.gateway:
            reason += self._cleanup('gateway cleanup', lambda: self._gateway.close(tenant.tenant_id), known)
        if progress.runtime:
            reason += self._cleanup('runtime store cleanup', lambda: self._runtime.drop(tenant.tenant_id), known)
        if progress.database:
            reason += self._cleanup('database cleanup', lambda: self._databases.drop(tenant.database_name), known)
        reason += self._cleanup('secret cleanup', lambda: self._secrets.delete_all(tenant.tenant_id), known)
        _logger.error('provisioning of tenant %s failed: %s', tenant.tenant_id, reason)
        try:
            self._registry.save(tenant.fail(reason))
        except Exception as save_error:  # the original error matters more; keep this one as a note
            error.add_note(redact(f'could not record the failure of {tenant.tenant_id}: {save_error}', known))

    @staticmethod
    def _cleanup(label: str, action, known: list[Secret]) -> str:
        try:
            action()
        except Exception as cleanup_error:
            return redact(f'; {label} failed: {cleanup_error}', known)
        return ''
