"""Use case: an operator asks for one trial run of a workflow that the package of a customer delivers.

A trial run is how a delivered workflow gets its evidence: the manager can publish the version only after a run of exactly
that version with the real model was verified. Until now the run could only be requested from the Odoo shell or the screen
of the manager. The request is made in the name of a manager of the store, so the rules of the customer database decide as
they do for the manager. This use case checks only what the control plane knows: the customer is in service and follows a
package, the package delivers the workflow, the day is a day, and the monthly model budget is not used up. It only requests
the run. A worker executes it, because the run calls the real model."""

from saas.application.dtos import ModelUsageRequest, RequestTrialRunRequest, TrialRunView
from saas.application.errors import AcceptanceNotApplicableError, TrialRunRefusedError
from saas.application.model_budget import ReportModelUsage
from saas.application.ports import BundleCatalogPort, PackageSpecPort, TenantRegistryPort, TrialRunAdminPort
from saas.application.tenant_support import load_tenant
from saas.domain.tenant import TenantStatus
from saas.domain.trial_run import valid_business_date


class RequestTrialRun:
    def __init__(self, registry: TenantRegistryPort, packages: PackageSpecPort, bundles: BundleCatalogPort, admin: TrialRunAdminPort,
                 usage: ReportModelUsage):
        self._registry, self._packages, self._bundles, self._admin, self._usage = registry, packages, bundles, admin, usage

    def execute(self, request: RequestTrialRunRequest) -> TrialRunView:
        tenant = load_tenant(self._registry, request.tenant_id)
        tenant.require(TenantStatus.ACTIVE, 'a trial run')  # a suspended tenant has its service accounts switched off
        tenant.require_package('a trial run')
        business_date = valid_business_date(request.business_date)
        specs = self._packages.list_package_specs(tenant.tenant_id)
        if len(specs) < tenant.package_revision:
            raise AcceptanceNotApplicableError(f'revision {tenant.package_revision} of the package of {tenant.tenant_id} is not on record')
        spec = specs[tenant.package_revision - 1]
        if request.workflow not in self._bundles.load().resolve(spec).workflows:
            raise TrialRunRefusedError('workflow_not_in_package')
        usage = self._usage.execute(ModelUsageRequest(tenant.tenant_id))
        remaining = usage.monthly_limit_micro_usd - usage.used_micro_usd - usage.held_micro_usd
        if remaining <= 0:
            raise TrialRunRefusedError('model_budget_used_up')  # the run would be refused at its first model call
        requested = self._admin.request_trial_run(
            tenant.database_name, store_ref=request.store_ref, workflow=request.workflow, connection_ref=request.connection_ref,
            business_date=business_date, owner_login=request.owner_login)
        return TrialRunView(
            tenant_id=tenant.tenant_id, store_ref=request.store_ref, workflow=request.workflow, connection_ref=request.connection_ref,
            business_date=business_date, run_ref=requested.run_ref, version_ref=requested.version_ref, owner_login=requested.owner_login,
            monthly_limit_micro_usd=usage.monthly_limit_micro_usd, remaining_micro_usd=remaining)
