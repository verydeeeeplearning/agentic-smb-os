"""Use case: create a tenant from a template database, for a plan or for a customer package.

The request key makes the call safe to repeat. Either the tenant ends up active with its secrets stored, or it ends
up failed with nothing left behind that this call created.

A plan tenant copies the template of its plan, and that template must hold exactly the modules of the plan. A package
tenant copies the largest template that holds no module the package lacks; the modules still missing are installed
into the copy. A template with one module too many is never copied, because removing a module deletes its data."""

import hashlib
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from saas.application.compute_package_closure import ComputePackageClosure
from saas.application.compute_plan_closure import ComputePlanClosure
from saas.application.delivery_snapshots import DeliverySnapshots
from saas.application.dtos import (PackageClosureRequest, PlanClosureRequest, ProvisionPackageRequest, ProvisionTenantRequest,
                                   ProvisionTenantResult)
from saas.application.errors import (DatabaseAlreadyExistsError, PackageRevisionConflictError, PackageRevisionOrderError,
                                     TemplateNotFoundError, TemplateVerificationError)
from saas.application.ports import (BundleCatalogPort, ClockPort, GatewayAccountPort, ManifestReaderPort, OdooRunnerPort,
                                    PackageSpecPort, PlanCatalogPort, RuntimeStorePort, SecretGeneratorPort, SecretStorePort,
                                    TenantAdminPort, TenantDatabasePort, TenantRegistryPort, ToolPackCatalogPort)
from saas.application.tenant_support import redact, roles_for_modules, store_service_keys, to_view
from saas.domain.cell import Cell, check_placement
from saas.domain.gateway_account import BUILD_TOKEN_NAME, BuildLimits
from saas.domain.package import PackageSpec, choose_template
from saas.domain.secret import Secret
from saas.domain.service_role import ServiceRole
from saas.domain.tenant import Tenant

_logger = logging.getLogger(__name__)
COUNTRY = 'KR'  # the templates are built with a Korean company, so a tenant cloned from one is Korean too


@dataclass
class _Progress:
    """What this call has created so far, so a failure removes exactly that and nothing it did not create."""
    database: bool = False
    runtime: bool = False
    gateway: bool = False


@dataclass(frozen=True)
class _Blueprint:
    """What a new tenant database is made of, whichever kind of request asked for it."""
    label: str  # names the request in messages
    template: str  # the database to copy
    modules: frozenset[str]  # every module the finished database holds, no more and no fewer
    tool_packs: tuple[str, ...]  # pack ids as listed; checked against the installed modules before they are written
    model_budget_micro_usd: int
    build_limits: BuildLimits
    install: tuple[str, ...] = ()  # what Odoo is asked for when the copy lacks it; empty means the template must be complete
    setup: tuple[str, ...] = ()
    workflows: tuple[str, ...] = ()  # written into a package tenant, also when empty; a plan tenant delivers none
    spec: PackageSpec | None = None  # stored as the first revision once everything else worked


def fingerprint(request: ProvisionTenantRequest) -> str:
    return hashlib.sha256(f'{request.tenant_id}\n{request.plan_name}'.encode()).hexdigest()


def package_fingerprint(spec: PackageSpec) -> str:
    return hashlib.sha256(f'{spec.tenant_id}\npackage:{spec.digest()}'.encode()).hexdigest()


class ProvisionTenant:
    def __init__(self, registry: TenantRegistryPort, databases: TenantDatabasePort, admin: TenantAdminPort,
                 secrets: SecretStorePort, generator: SecretGeneratorPort, clock: ClockPort,
                 manifests: ManifestReaderPort, catalog: PlanCatalogPort, roles: Sequence[ServiceRole], *,
                 cell: Cell, template_prefix: str, key_lifetime: timedelta, runtime: RuntimeStorePort, gateway: GatewayAccountPort,
                 model_budget_micro_usd: int, tool_packs: ToolPackCatalogPort, runner: OdooRunnerPort,
                 bundles: BundleCatalogPort, packages: PackageSpecPort, package_templates: Sequence[str],
                 snapshots: DeliverySnapshots | None = None):
        self._cell = cell  # the cell this command runs in: every customer made here belongs to it
        self._registry, self._databases, self._admin = registry, databases, admin
        self._secrets, self._generator, self._clock = secrets, generator, clock
        self._catalog, self._closure = catalog, ComputePlanClosure(manifests, catalog)
        self._roles, self._template_prefix, self._key_lifetime = tuple(roles), template_prefix, key_lifetime
        self._runtime, self._gateway, self._model_budget = runtime, gateway, model_budget_micro_usd
        self._tool_packs, self._runner, self._packages = tool_packs, runner, packages
        self._package_closure, self._package_templates = ComputePackageClosure(manifests, bundles), tuple(package_templates)
        self._snapshots = snapshots

    def execute(self, request: ProvisionTenantRequest) -> ProvisionTenantResult:
        now = self._clock.now()
        tenant = Tenant.request(request.tenant_id, request.plan_name, now, self._cell.name)  # checks the id
        self._catalog.load().selected_apps(request.plan_name)  # checks the plan
        return self._provision(request.request_key, fingerprint(request), tenant, now, lambda: self._plan_blueprint(request.plan_name))

    def execute_package(self, request: ProvisionPackageRequest) -> ProvisionTenantResult:
        """Create the tenant a package names. Whatever the package gets wrong is refused before anything is registered."""
        now, spec = self._clock.now(), request.spec
        check_placement(self._cell, spec.cell, spec.custom_modules)
        tenant = Tenant.request_package(spec.tenant_id, spec.revision, now, self._cell.name)
        blueprint = self._package_blueprint(spec)
        return self._provision(request.request_key, package_fingerprint(spec), tenant, now, lambda: blueprint)

    def _plan_blueprint(self, plan_name: str) -> _Blueprint:
        modules = frozenset(self._closure.execute(PlanClosureRequest(plan_name, frozenset({COUNTRY}))).modules)
        catalog = self._catalog.load()
        return _Blueprint(label=f'template of {plan_name}', template=self._template_prefix + plan_name, modules=modules,
                          tool_packs=catalog.selected_tool_packs(plan_name), model_budget_micro_usd=self._model_budget,
                          build_limits=catalog.build_limits_for(plan_name))

    def _package_blueprint(self, spec: PackageSpec) -> _Blueprint:
        if spec.revision != 1:
            raise PackageRevisionOrderError(f'a new customer starts at package revision 1, not {spec.revision}')
        stored = self._packages.list_package_specs(spec.tenant_id)  # left by an attempt that failed after it stored the package
        if stored and stored[0].digest() != spec.digest():
            raise PackageRevisionConflictError(f'revision 1 of the package of {spec.tenant_id} is stored with other content')
        closure = self._package_closure.execute(PackageClosureRequest(spec, frozenset({COUNTRY})))
        modules = frozenset(closure.modules)
        self._tool_packs.load().enabled(closure.tool_packs, modules)  # a pack these modules cannot run stops here
        templates = {name: self._databases.installed_modules(name) for name in self._package_templates if self._databases.exists(name)}
        template = choose_template(templates, modules)
        if template is None:
            raise TemplateNotFoundError(f'none of {sorted(self._package_templates)} can be copied for the package of {spec.tenant_id}: '
                                        'each one is missing or holds a module the package lacks')
        budget = self._model_budget if closure.model_budget_micro_usd is None else closure.model_budget_micro_usd
        return _Blueprint(label=f'package of {spec.tenant_id} copied from {template}', template=template, modules=modules,
                          tool_packs=closure.tool_packs, model_budget_micro_usd=budget, build_limits=spec.build_limits(), install=closure.selected_modules,
                          setup=closure.setup, workflows=closure.workflows, spec=spec)

    def _provision(self, request_key: str, request_fingerprint: str, tenant: Tenant, now: datetime,
                   blueprint_of: Callable[[], _Blueprint]) -> ProvisionTenantResult:
        registered, created = self._registry.register(request_key, request_fingerprint, tenant)
        if not created:
            return ProvisionTenantResult(to_view(registered), created=False)
        _logger.info('provisioning tenant %s on plan %s', tenant.tenant_id, tenant.plan_name)
        progress, known = _Progress(), []
        try:
            blueprint = blueprint_of()
            if self._databases.exists(tenant.database_name):
                raise DatabaseAlreadyExistsError(tenant.database_name)  # never drop a database this call did not create
            self._databases.clone(blueprint.template, tenant.database_name)
            progress.database = True
            installed = self._complete_modules(tenant.database_name, blueprint)
            packs = self._tool_packs.load().enabled(blueprint.tool_packs, installed)
            if blueprint.setup:
                self._admin.run_setup(tenant.database_name, blueprint.setup)
            admin_password = self._generator.new_secret()
            known.append(admin_password)
            roles = roles_for_modules(self._roles, installed)
            expires = now + self._key_lifetime
            keys = self._admin.initialize(tenant.database_name, admin_password, roles, expires)
            known.extend(keys.values())
            self._admin.set_tool_packs(tenant.database_name, packs)
            if blueprint.spec is not None:
                self._admin.install_workflows(tenant.database_name, blueprint.workflows)
            self._store(tenant.tenant_id, admin_password, roles, keys)
            self._open_runtime_and_gateway(tenant.tenant_id, blueprint, progress, known)
            if blueprint.spec is not None:
                self._packages.add_package_spec(blueprint.spec, now)  # last, so a failed attempt leaves no revision behind
            active = tenant.activate(tuple(role.name for role in roles), expires)
            self._registry.save(active)
        except BaseException as error:
            self._fail(tenant, progress, known, error)
            raise
        _logger.info('tenant %s is active with %d service roles', tenant.tenant_id, len(roles))
        if self._snapshots:
            self._snapshots.record(self._snapshots.capture(active, 'provision'))
        return ProvisionTenantResult(to_view(active), created=True)

    def _complete_modules(self, database: str, blueprint: _Blueprint) -> frozenset[str]:
        """Install what the copy lacks, then insist that it holds exactly the modules of the blueprint."""
        installed = self._databases.installed_modules(database)
        absent = [module for module in blueprint.install if module not in installed]
        if absent:
            _logger.info('%s: installing %s', blueprint.label, absent)
            self._runner.install_modules(database, absent)
            installed = self._databases.installed_modules(database)
        if installed != blueprint.modules:
            raise TemplateVerificationError(
                f'{blueprint.label}: missing {sorted(blueprint.modules - installed)}; unexpected {sorted(installed - blueprint.modules)}')
        return installed

    def _store(self, tenant_id: str, admin_password: Secret, roles: Sequence[ServiceRole], keys: Mapping[str, Secret]) -> None:
        self._secrets.put(tenant_id, 'admin_password', admin_password)
        store_service_keys(self._secrets, tenant_id, roles, keys)

    def _open_runtime_and_gateway(self, tenant_id: str, blueprint: _Blueprint, progress: _Progress, known: list[Secret]) -> None:
        password = self._generator.new_secret()
        known.append(password)
        dsn = self._runtime.create(tenant_id, password)  # all or nothing: when it raises there is nothing to remove
        progress.runtime = True
        known.append(dsn)
        self._secrets.put(tenant_id, 'runtime_dsn', dsn)
        token, build_token = self._generator.new_secret(), self._generator.new_secret()
        known.extend((token, build_token))
        self._gateway.open(tenant_id, token, blueprint.model_budget_micro_usd, build_token=build_token, build_limits=blueprint.build_limits)
        progress.gateway = True
        self._secrets.put(tenant_id, 'gateway_token', token)
        self._secrets.put(tenant_id, BUILD_TOKEN_NAME, build_token)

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
