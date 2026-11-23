"""Acceptance checks: whether a customer environment is ready to be handed over.

A package says what has to be checked. Part of it follows from what each bundle installs (its modules, its tool packs, its
setup steps, the workflows the package delivers) and from the connectors it carries, when the provider of a connector is verified
for a real store; the rest a bundle declares by name (`package.ACCEPTANCE_CHECKS`), because only the bundle knows that it needs a
store, a provider connection or a first collection. A check about how two bundles are joined (`package.CROSS_CHECKS`) is declared by
the catalog, not by one bundle, and a package is asked for it only when it carries every bundle the declaration names.

The checks are judged against facts read from the customer environment. A fact that could not be read never passes: its
check is `unknown`. The environment is accepted only when every check passed.

Nothing here talks to a database, Odoo or a file.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime

from saas.domain.connector import COLLECTING_ROLE, ConnectorProvider
from saas.domain.package import ACCEPTANCE_CHECKS, CROSS_CHECKS, BundleCatalog, PackageSpec
from saas.domain.replenishment import WORKER_ROLE

PASSED, FAILED, UNKNOWN = 'passed', 'failed', 'unknown'
ACCEPTED, REJECTED, INCOMPLETE = 'accepted', 'rejected', 'incomplete'
MODULES, TOOL_PACKS, SETUP = 'modules_installed', 'tool_packs_enabled', 'setup_done'  # follow from what a bundle installs
WORKFLOW_CHECKS = ('workflow_installed', 'workflow_published', 'schedule_enabled')  # one of each per delivered workflow
LIVE_CONNECTION = 'live_connection_registered'  # one per connector whose provider is verified for a real store; the subject is the provider
ROLE_OF_CHECK = {'run_account_joined': 'control_worker', 'collect_account_joined': COLLECTING_ROLE,
                 'replenishment_account_joined': WORKER_ROLE}
CUSTOM_OWNER = 'custom_modules'  # stands in for a bundle: the modules made for this customer alone
NO_STORE = 'the customer has no active store'


@dataclass(frozen=True)
class AcceptanceItem:
    """One thing to check. `owner` is the bundle that asks for it."""

    owner: str
    check: str
    subject: str = ''  # the workflow, for the checks of a delivered workflow; the provider, for the live connection check
    expects: tuple[str, ...] = ()  # the modules, tool packs, setup steps or the service role the check is about

    @property
    def key(self) -> str:
        return f'{self.owner}:{self.check}' + (f':{self.subject}' if self.subject else '')


@dataclass(frozen=True)
class WorkflowFacts:
    installed: bool  # the store has the definition of the workflow
    published: bool
    evidence_verified: bool  # the published asset names a verified run with the real model
    enabled_schedules: int  # schedules of the published asset that are switched on


@dataclass(frozen=True)
class StoreFacts:
    """One active store. A value of None was not read, for example because its module is not installed."""

    store_ref: str
    name: str
    managers: int  # active members who are store managers
    members: frozenset[str]  # the logins of the active members
    workflows: Mapping[str, WorkflowFacts] | None = None  # by workflow id; a workflow the store lacks is absent
    live_connections: Mapping[str, int] | None = None  # by provider: connections that read the real store with keys the control plane keeps
    counts: Mapping[str, int | None] = field(default_factory=dict)

    def count(self, fact: str) -> int | None:
        value = self.counts.get(fact)
        return value if type(value) is int else None


@dataclass(frozen=True)
class CompanyFacts:
    company_id: int
    name: str
    chart: str | None
    country: str | None
    currency: str | None
    default_taxes: bool | None


@dataclass(frozen=True)
class AcceptanceFacts:
    """What was read from a customer environment. A value of None was not read."""

    installed_modules: frozenset[str] | None = None
    tool_packs: frozenset[str] | None = None  # the packs that are on
    setup: Mapping[str, bool] | None = None  # by setup step: whether the database is as the step leaves it; an unread step is absent
    stores: tuple[StoreFacts, ...] | None = None  # the active stores
    companies: tuple[CompanyFacts, ...] | None = None


@dataclass(frozen=True)
class CheckResult:
    owner: str
    check: str
    subject: str
    verdict: str
    detail: str

    def as_record(self) -> dict[str, str]:
        return asdict(self)

    @classmethod
    def from_record(cls, item: Mapping[str, str]) -> 'CheckResult':
        return cls(item['owner'], item['check'], item['subject'], item['verdict'], item['detail'])


@dataclass(frozen=True)
class AcceptanceRecord:
    """One run of the acceptance checks against one revision of a package."""

    tenant_id: str
    revision: int
    digest: str  # of the package revision that was checked
    checked_at: datetime
    outcome: str
    results: tuple[CheckResult, ...]

    def count(self, verdict: str) -> int:
        return sum(1 for result in self.results if result.verdict == verdict)

    def to_dict(self) -> dict:
        return {'tenant_id': self.tenant_id, 'revision': self.revision, 'digest': self.digest, 'checked_at': self.checked_at.isoformat(),
                'outcome': self.outcome,
                'results': [result.as_record() for result in self.results]}

    @classmethod
    def from_dict(cls, data: Mapping) -> 'AcceptanceRecord':
        return cls(tenant_id=data['tenant_id'], revision=int(data['revision']), digest=data['digest'],
                   checked_at=datetime.fromisoformat(data['checked_at']), outcome=data['outcome'],
                   results=tuple(CheckResult.from_record(item) for item in data['results']))


def acceptance_items(catalog: BundleCatalog, spec: PackageSpec,
                     providers: Mapping[str, ConnectorProvider] | None = None) -> tuple[AcceptanceItem, ...]:
    """Everything to check for a package, in an order that does not depend on how the package was written.

    `providers` are the registered providers. A connector of the package whose provider is verified for a real store adds the check
    that every store has a connection to it. A provider that is not verified, or not registered, adds none: a real connection
    cannot be made to it yet, and without `providers` nothing is known about any provider."""
    if catalog.declarations:
        from saas.domain.bundle_declaration import declared_items

        return declared_items(catalog, catalog.declarations, spec, providers)
    return _acceptance_items(catalog, spec, providers, _bundle_items, _cross_items)


def _bundle_items(bundle):
    return (AcceptanceItem(bundle.bundle_id, check, expects=(ROLE_OF_CHECK[check],) if check in ROLE_OF_CHECK else ())
            for check in ACCEPTANCE_CHECKS if check in bundle.checks)


def _acceptance_items(catalog, spec, providers, bundle_items, cross_items):
    contents = catalog.resolve(spec)  # a package the catalog refuses is not checked
    chosen = set(spec.bundles)
    known = providers or {}
    claimed: set[str] = set()  # a connector two bundles offer is checked once, for the first of them in the catalog
    items: list[AcceptanceItem] = []
    for bundle in catalog.bundles:
        if bundle.bundle_id not in chosen:
            continue
        owner = bundle.bundle_id
        if bundle.modules:
            items.append(AcceptanceItem(owner, MODULES, expects=bundle.modules))
        if bundle.tool_packs:
            items.append(AcceptanceItem(owner, TOOL_PACKS, expects=bundle.tool_packs))
        if bundle.setup:
            items.append(AcceptanceItem(owner, SETUP, expects=tuple(step for step in contents.setup if step in bundle.setup)))
        items.extend(bundle_items(bundle))
        for connector in contents.connectors:
            if connector in bundle.connectors and connector not in claimed and connector in known and known[connector].live_ready:
                claimed.add(connector)
                items.append(AcceptanceItem(owner, LIVE_CONNECTION, subject=connector))
        for workflow in contents.workflows:
            if workflow in bundle.workflows:
                items.extend(AcceptanceItem(owner, check, subject=workflow) for check in WORKFLOW_CHECKS)
    items.extend(cross_items(catalog, chosen))
    if spec.custom_modules:
        items.append(AcceptanceItem(CUSTOM_OWNER, MODULES, expects=spec.custom_modules))
    return tuple(items)


def _cross_items(catalog: BundleCatalog, chosen: set[str]) -> list[AcceptanceItem]:
    """The checks about how bundles are joined, for the links whose bundles the package all carries. The owner names those
    bundles in the order of the catalog, so it does not depend on how the link was written."""
    links = sorted((link for link in catalog.cross_checks if chosen.issuperset(link.bundles)), key=lambda link: CROSS_CHECKS.index(link.check))
    items = []
    for link in links:
        joined = tuple(bundle_id for bundle_id in catalog.ids() if bundle_id in link.bundles)
        items.append(AcceptanceItem('+'.join(joined), link.check, expects=joined))
    return items


def providers_to_read(items: Sequence[AcceptanceItem]) -> tuple[str, ...]:
    """The providers whose live connections the facts have to count: those the items ask about."""
    return tuple(item.subject for item in items if item.check == LIVE_CONNECTION)


def _lacking(expected: Sequence[str], present: frozenset[str] | None, unread: str, lacking: str) -> tuple[str, str]:
    if present is None:
        return UNKNOWN, unread
    missing = [name for name in expected if name not in present]
    if missing:
        return FAILED, f'{lacking}: {", ".join(missing)}'
    return PASSED, f'{len(expected)} of {len(expected)}'


def _setup(expected: Sequence[str], setup: Mapping[str, bool] | None) -> tuple[str, str]:
    if setup is None:
        return UNKNOWN, f'the setup steps could not be read: {", ".join(expected)}'
    undone = [step for step in expected if setup.get(step) is False]
    if undone:
        return FAILED, f'not as the setup step leaves it: {", ".join(undone)}'
    unread = [step for step in expected if step not in setup]
    if unread:
        return UNKNOWN, f'the setup steps could not be read: {", ".join(unread)}'
    return PASSED, f'{len(expected)} of {len(expected)}'


def _across(stores: tuple[StoreFacts, ...] | None, holds: Callable[[StoreFacts], bool | None], lacking: str) -> tuple[str, str]:
    """A check that every active store has to pass. `holds` answers None for a store whose fact was not read."""
    if stores is None:
        return UNKNOWN, 'the stores could not be read'
    if not stores:
        return FAILED, NO_STORE
    answers = [(store.name, holds(store)) for store in stores]
    failing = [name for name, answer in answers if answer is False]
    if failing:
        return FAILED, f'{lacking}: {", ".join(failing)}'
    unread = [name for name, answer in answers if answer is None]
    if unread:
        return UNKNOWN, f'could not be read for: {", ".join(unread)}'
    return PASSED, f'{len(stores)} of {len(stores)} stores'


def _counted(field: str, judge_count: Callable[[int], bool] = lambda count: count > 0) -> Callable[[StoreFacts], bool | None]:
    """A check on a count of the store: at least one by default. A count that was not read leaves the check unread."""
    def holds(store: StoreFacts) -> bool | None:
        value = store.count(field)
        return None if value is None else judge_count(value)
    return holds


def _joined(store: StoreFacts) -> bool | None:
    """The POS and the replenishment are both in the store or both left out of it. A store with neither is not failed here: the checks of
    each bundle fail it."""
    connections, environments = store.count('connections'), store.count('replenishment_environments')
    if connections is None or environments is None:
        return None
    return (connections > 0) == (environments > 0)


def _live(provider: str) -> Callable[[StoreFacts], bool | None]:
    def holds(store: StoreFacts) -> bool | None:
        count = (store.live_connections or {}).get(provider)  # None: the count of this provider was not read
        return None if count is None else count > 0
    return holds


def _workflow(workflow: str, holds: Callable[[WorkflowFacts], bool]) -> Callable[[StoreFacts], bool | None]:
    def answer(store: StoreFacts) -> bool | None:
        if store.workflows is None:
            return None
        found = store.workflows.get(workflow)
        return found is not None and found.installed and holds(found)
    return answer


_STORE_CHECKS: dict[str, tuple[Callable[[StoreFacts], bool | None], str]] = {
    'store_ready': (lambda store: store.managers > 0, 'no active store manager among the members of'),
    'connection_registered': (_counted('connections'), 'no provider connection registered by the operator in'),
    'catalog_collected': (_counted('catalog_collections'), 'no complete catalog collection in'),
    'orders_collected': (_counted('order_collections'), 'no complete order collection in'),
    'day_reconciled': (_counted('reconciled_days'), 'no reconciliation of a completely collected day in'),
    'replenishment_environment_registered': (_counted('replenishment_environments'), 'no replenishment environment registered by the operator in'),
    'replenishment_monitor_enabled': (_counted('replenishment_monitors'), 'no replenishment monitor switched on in'),
    'accountant_export_ready': (_counted('accountant_export_runs'),
                                'the company could not prepare a read-only accounting export'),
    'pos_replenishment_same_store': (_joined, 'the POS connection and the replenishment environment are not in the same store, as in'),
    'pos_warehouse_matches_environment': (_counted('pos_warehouse_mismatches', lambda count: count == 0),
                                          'a replenishment environment keeps another warehouse than the POS orders leave, in'),
    'pos_mapped_products_storable': (_counted('pos_product_faults', lambda count: count == 0),
                                     'a product the POS maps and an environment keeps cannot hold stock in its company, in'),
}
_WORKFLOW_CHECKS: dict[str, tuple[Callable[[WorkflowFacts], bool], str]] = {
    'workflow_installed': (lambda found: True, 'the workflow has no definition in'),
    'workflow_published': (lambda found: found.published and found.evidence_verified,
                           'the workflow is not published with a verified real-model run in'),
    'schedule_enabled': (lambda found: found.enabled_schedules > 0, 'no schedule of the published workflow is switched on in'),
}


def _judge(item: AcceptanceItem, facts: AcceptanceFacts, role_logins: Mapping[str, str]) -> tuple[str, str]:
    if item.check == MODULES:
        return _lacking(item.expects, facts.installed_modules, 'the installed modules could not be read', 'not installed')
    if item.check == TOOL_PACKS:
        return _lacking(item.expects, facts.tool_packs, 'the tool packs could not be read', 'switched off')
    if item.check == SETUP:
        return _setup(item.expects, facts.setup)
    if item.check == 'default_taxes_kr':
        if not facts.companies:
            return UNKNOWN, 'company accounting facts could not be read'
        failed = [company.name for company in facts.companies if company.default_taxes is not None
                  and (company.chart != 'kr' or company.country != 'KR' or company.currency != 'KRW' or not company.default_taxes)]
        if failed:
            return FAILED, 'Korean default taxes are missing in ' + ', '.join(failed)
        if any(company.default_taxes is None for company in facts.companies):
            return UNKNOWN, 'default taxes could not be read for every company'
        return PASSED, 'Korean default sale and purchase taxes are configured'
    if item.check in ROLE_OF_CHECK:
        role = ROLE_OF_CHECK[item.check]
        login = role_logins.get(role)
        if login is None:
            return FAILED, f'the customer environment has no service role {role}'
        return _across(facts.stores, lambda store: login in store.members, f'{login} is not a member of')
    if item.check in _STORE_CHECKS:
        holds, lacking = _STORE_CHECKS[item.check]
        return _across(facts.stores, holds, lacking)
    if item.check == LIVE_CONNECTION:
        return _across(facts.stores, _live(item.subject), f'no connection to the real {item.subject} registered by the operator in')
    if item.check in _WORKFLOW_CHECKS:
        holds, lacking = _WORKFLOW_CHECKS[item.check]
        return _across(facts.stores, _workflow(item.subject, holds), lacking)
    return UNKNOWN, f'this version cannot judge the check {item.check}'


def judge(items: Sequence[AcceptanceItem], facts: AcceptanceFacts, role_logins: Mapping[str, str]) -> tuple[CheckResult, ...]:
    """One result per item. `role_logins` maps each service role the customer environment has to the login of its account."""
    return tuple(CheckResult(item.owner, item.check, item.subject, *_judge(item, facts, role_logins)) for item in items)


def outcome_of(results: Sequence[CheckResult]) -> str:
    """Accepted only when there is at least one check and every check passed. A failed check rejects; otherwise a check that
    could not be judged leaves the acceptance incomplete."""
    verdicts = {result.verdict for result in results}
    if FAILED in verdicts:
        return REJECTED
    return ACCEPTED if verdicts == {PASSED} else INCOMPLETE
