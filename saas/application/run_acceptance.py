"""Use case: run the acceptance checks of the package a tenant is on, and keep the result.

The checks come from the revision that is applied, not from one that was only stored. The facts are read, never changed:
the installed modules from the database itself, everything else by asking Odoo. A part that could not be read leaves its
checks `unknown`, so a customer environment is never accepted on something nobody saw. Every run is kept, whatever its
outcome, so the record also shows how a delivery moved from rejected to accepted.
"""

from collections.abc import Sequence
from dataclasses import replace

from saas.application.dtos import AcceptanceItemView, AcceptanceReport, AcceptanceRequest
from saas.application.errors import AcceptanceNotApplicableError, ExternalSystemError
from saas.application.ports import (AcceptanceFactsPort, AcceptanceRecordPort, BundleCatalogPort, ClockPort, PackageSpecPort,
                                    ProviderCatalogPort, TenantDatabasePort, TenantRegistryPort)
from saas.application.tenant_support import load_tenant, require_applied_spec, roles_of
from saas.domain.acceptance import (FAILED, PASSED, UNKNOWN, AcceptanceFacts, AcceptanceRecord, acceptance_items, judge, outcome_of,
                                    providers_to_read)
from saas.domain.bundle_declaration import facts_to_read, judge_declared
from saas.domain.service_role import ServiceRole
from saas.domain.tenant import TenantStatus


def report_of(record: AcceptanceRecord, facts_error: str | None = None) -> AcceptanceReport:
    return AcceptanceReport(
        tenant_id=record.tenant_id, revision=record.revision, digest=record.digest, checked_at=record.checked_at, outcome=record.outcome,
        passed=record.count(PASSED), failed=record.count(FAILED), unknown=record.count(UNKNOWN),
        items=tuple(AcceptanceItemView(result.owner, result.check, result.subject, result.verdict, result.detail) for result in record.results),
        facts_error=facts_error)


class RunAcceptance:
    def __init__(self, registry: TenantRegistryPort, packages: PackageSpecPort, bundles: BundleCatalogPort, providers: ProviderCatalogPort,
                 databases: TenantDatabasePort, facts: AcceptanceFactsPort, records: AcceptanceRecordPort, clock: ClockPort,
                 roles: Sequence[ServiceRole]):
        self._registry, self._packages, self._bundles, self._providers, self._databases = registry, packages, bundles, providers, databases
        self._facts, self._records, self._clock, self._roles = facts, records, clock, tuple(roles)

    def execute(self, request: AcceptanceRequest) -> AcceptanceReport:
        tenant = load_tenant(self._registry, request.tenant_id)
        if tenant.package_revision is None:
            raise AcceptanceNotApplicableError(f'tenant {tenant.tenant_id} was created from a plan; acceptance checks belong to a package')
        tenant.require(TenantStatus.ACTIVE, 'an acceptance check')  # a suspended tenant has its service accounts switched off
        spec = require_applied_spec(self._packages, tenant)
        catalog = self._bundles.load()
        # The providers as registered now, not as the package was made. A package without a connector does not depend on them, so a
        # provider file that cannot be read does not stop the acceptance of every customer.
        providers = self._providers.load() if spec.connectors else {}
        declarations = catalog.declarations
        items = acceptance_items(catalog, spec, providers)
        contents = catalog.resolve(spec)
        facts, facts_error = AcceptanceFacts(), None
        try:
            options = {'count_names': facts_to_read(items, declarations)} if declarations else {}
            facts = self._facts.read_acceptance_facts(tenant.database_name, contents.setup, contents.workflows, providers_to_read(items), **options)
        except ExternalSystemError as error:  # the message names a log file and never repeats what the process printed
            facts_error = str(error)
        try:
            facts = replace(facts, installed_modules=self._databases.installed_modules(tenant.database_name))
        except ExternalSystemError:
            facts = replace(facts, installed_modules=None)
        logins = {role.name: role.login for role in roles_of(tenant, self._roles)}
        results = judge_declared(items, facts, logins, declarations) if declarations else judge(items, facts, logins)
        record = AcceptanceRecord(tenant.tenant_id, spec.revision, spec.digest(), self._clock.now(), outcome_of(results), results)
        self._records.add_acceptance_check(record)
        return report_of(record, facts_error)
