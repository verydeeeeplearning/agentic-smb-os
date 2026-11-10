"""Use case: build a template database that holds exactly the modules of one plan, with warm assets.

Either the template is complete and verified, or the database does not exist afterwards."""

import re

from saas.application.compute_plan_closure import ComputePlanClosure
from saas.application.dtos import BuildTemplateRequest, BuildTemplateResult, PlanClosureRequest
from saas.application.errors import DatabaseAlreadyExistsError, TemplateNameNotAllowedError, TemplateVerificationError
from saas.application.ports import DatabaseAdminPort, ManifestReaderPort, OdooRunnerPort, PlanCatalogPort

_IDENTIFIER = re.compile(r'[a-z][a-z0-9_]{0,62}')


class BuildPlanTemplate:
    def __init__(self, manifests: ManifestReaderPort, catalog: PlanCatalogPort, database: DatabaseAdminPort,
                 odoo: OdooRunnerPort, *, allowed_prefix: str):
        self._catalog = catalog
        self._closure = ComputePlanClosure(manifests, catalog)
        self._database = database
        self._odoo = odoo
        self._prefix = allowed_prefix

    def execute(self, request: BuildTemplateRequest) -> BuildTemplateResult:
        name = request.database_name
        if not _IDENTIFIER.fullmatch(name) or not name.startswith(self._prefix):
            raise TemplateNameNotAllowedError(f'{name!r} must be a lowercase identifier starting with {self._prefix!r}')
        apps = self._catalog.load().selected_apps(request.plan_name)
        expected = frozenset(self._closure.execute(PlanClosureRequest(request.plan_name, frozenset({request.country_code}))).modules)
        if self._database.database_exists(name):
            raise DatabaseAlreadyExistsError(name)
        self._database.create_database(name)
        try:
            self._odoo.initialize_base(name)
            self._database.set_company_country(name, request.country_code)
            self._odoo.install_modules(name, apps)
            self._verify_modules(name, expected)
            warmup = self._odoo.warm_assets(name)
            if warmup.bundle_count < 1:
                raise TemplateVerificationError('asset warm-up produced no bundle')
        except BaseException as error:
            self._discard(name, error)
            raise
        return BuildTemplateResult(request.plan_name, name, len(expected), warmup.bundle_count)

    def _verify_modules(self, name: str, expected: frozenset[str]) -> None:
        installed = self._database.installed_modules(name)
        if installed != expected:
            raise TemplateVerificationError(
                f'missing: {sorted(expected - installed)}; unexpected: {sorted(installed - expected)}')

    def _discard(self, name: str, original: BaseException) -> None:
        try:
            self._database.drop_database(name)
        except Exception as cleanup_error:  # the build error matters more; keep the cleanup failure as a note
            original.add_note(f'cleanup of {name} failed: {cleanup_error}')
