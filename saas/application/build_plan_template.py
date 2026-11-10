"""Use case: build a template database that holds exactly the modules of one plan or of a set of bundles, with warm assets.

Either the template is complete and verified, or the database does not exist afterwards."""

import re

from saas.application.dtos import BuildTemplateRequest, BuildTemplateResult
from saas.application.errors import DatabaseAlreadyExistsError, TemplateNameNotAllowedError, TemplateVerificationError
from saas.application.ports import BundleCatalogPort, DatabaseAdminPort, ManifestReaderPort, OdooRunnerPort, PlanCatalogPort
from saas.domain.plan import compute_install_closure

_IDENTIFIER = re.compile(r'[a-z][a-z0-9_]{0,62}')


class BuildPlanTemplate:
    def __init__(self, manifests: ManifestReaderPort, catalog: PlanCatalogPort, database: DatabaseAdminPort,
                 odoo: OdooRunnerPort, *, allowed_prefix: str, bundles: BundleCatalogPort):
        self._catalog = catalog
        self._manifests = manifests
        self._bundles = bundles
        self._database = database
        self._odoo = odoo
        self._prefix = allowed_prefix

    def execute(self, request: BuildTemplateRequest) -> BuildTemplateResult:
        name = request.database_name
        if not _IDENTIFIER.fullmatch(name) or not name.startswith(self._prefix):
            raise TemplateNameNotAllowedError(f'{name!r} must be a lowercase identifier starting with {self._prefix!r}')
        label, selected, expected = self._contents(request)
        if self._database.database_exists(name):
            raise DatabaseAlreadyExistsError(name)
        self._database.create_database(name)
        try:
            self._odoo.initialize_base(name)
            self._database.set_company_country(name, request.country_code)
            self._odoo.install_modules(name, selected)
            self._verify_modules(name, expected)
            warmup = self._odoo.warm_assets(name)
            if warmup.bundle_count < 1:
                raise TemplateVerificationError('asset warm-up produced no bundle')
        except BaseException as error:
            self._discard(name, error)
            raise
        return BuildTemplateResult(label, name, len(expected), warmup.bundle_count)

    def _contents(self, request: BuildTemplateRequest) -> tuple[str, tuple[str, ...], frozenset[str]]:
        """The label of the template, the modules to ask Odoo for, and every module the finished template must hold."""
        if request.bundles:
            label, selected = 'bundles:' + ','.join(sorted(request.bundles)), self._bundles.load().modules_of(request.bundles)
        else:
            label, selected = request.plan_name, self._catalog.load().selected_apps(request.plan_name)
        return label, selected, compute_install_closure(selected, self._manifests.read_all(), frozenset({request.country_code}))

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
