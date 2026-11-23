"""TenantAdminPort that drives one tenant database through `odoo-bin shell`.

Each call starts Odoo once, runs a small script that lives in odoo_scripts/, and reads one result line back.
The payload (which may hold the administrator password) goes in through the standard input of the process, never
through the command line. Standard error goes to a log file, and no error message ever repeats what the process
printed, because that output can contain API keys."""

import json
import os
import re
import subprocess
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import TypeVar

from saas.application.dtos import ConnectionRegistered, FeatureSourcePage, ReplenishmentRegistered, TrialRunRequested
from saas.application.errors import ConnectorRefusedError, OdooCommandError, ReplenishmentRefusedError, TrialRunRefusedError
from saas.domain.acceptance import AcceptanceFacts, CompanyFacts, StoreFacts, WorkflowFacts
from saas.domain.config_summary import ConfigSummary
from saas.domain.feature_request import FeatureSource
from saas.domain.replenishment import ReplenishmentTerms
from saas.domain.secret import Secret
from saas.domain.service_role import ServiceRole

SCRIPTS = Path(__file__).with_name('odoo_scripts')
MARKER = 'SAAS_RESULT:'
_REFUSAL = re.compile(r'[a-z][a-z0-9_]{0,63}')
T = TypeVar('T')


def _utc_text(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def _role(role: ServiceRole) -> dict:
    return {'name': role.name, 'login': role.login, 'groups': list(role.groups), 'scope': role.scope}


def _whole(value: object) -> int:
    if type(value) is not int or value < 0:
        raise ValueError('not a count')
    return value


def _truth(value: object) -> bool:
    if type(value) is not bool:
        raise ValueError('not true or false')
    return value


def _text(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError('not a text')
    return value


def _store_facts(item: dict) -> StoreFacts:
    """One store as the fact script reports it. Anything that is not shaped as agreed raises."""
    workflows = item['workflows']
    if workflows is not None:
        workflows = {_text(name): WorkflowFacts(installed=_truth(found['installed']), published=_truth(found['published']),
                                                evidence_verified=_truth(found['evidence_verified']),
                                                enabled_schedules=_whole(found['enabled_schedules']))
                     for name, found in workflows.items()}
    if not isinstance(item['members'], list):
        raise ValueError('members is not a list')
    if 'counts' in item:
        counts = {_text(name): None if found is None else _whole(found) for name, found in item['counts'].items()}
    else:
        counts = {name: None if item[name] is None else _whole(item[name])
                  for name in ('connections', 'catalog_collections', 'order_collections', 'reconciled_days', 'replenishment_environments',
                               'replenishment_monitors', 'pos_warehouse_mismatches', 'pos_product_faults')}
    return StoreFacts(store_ref=_text(item['store_ref']), name=_text(item['name']), managers=_whole(item['managers']),
                      members=frozenset(_text(login) for login in item['members']), workflows=workflows,
                      live_connections=_live_connections(item['live_connections']), counts=counts)


def _live_connections(value: object) -> dict[str, int] | None:
    """The connections that read the real store, counted for each provider that was asked about."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('live connections is not an object')
    return {_text(provider): _whole(found) for provider, found in value.items()}


def _packs_of(value: object) -> frozenset[str] | None:
    if not isinstance(value, list) or any(not isinstance(pack, str) for pack in value):
        return None
    return frozenset(value)


def _stores_of(value: object) -> tuple[StoreFacts, ...] | None:
    if not isinstance(value, list):
        return None
    try:
        return tuple(_store_facts(item) for item in value)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def _acceptance_facts(result: dict) -> AcceptanceFacts:
    """The reply of the fact script as facts. A part that is null, or not shaped as agreed, stays unread: it is never guessed."""
    setup = result.get('setup')
    return AcceptanceFacts(
        tool_packs=_packs_of(result.get('tool_packs')),
        setup={step: held for step, held in setup.items() if type(held) is bool} if isinstance(setup, dict) else None,
        stores=_stores_of(result.get('stores')), companies=_companies_of(result.get('companies')))


def _companies_of(value: object) -> tuple[CompanyFacts, ...] | None:
    if not isinstance(value, list):
        return None
    rows = []
    for item in value:
        if not isinstance(item, dict) or type(item.get('company_id')) is not int or not isinstance(item.get('name'), str):
            return None
        state = item.get('values') or {}
        if not isinstance(state, dict) or any(state.get(key) is not None and not isinstance(state[key], str)
                                              for key in ('chart', 'country', 'currency')):
            return None
        taxes = state.get('default_taxes')
        rows.append(CompanyFacts(item['company_id'], item['name'], state.get('chart'), state.get('country'),
                                 state.get('currency'), taxes if type(taxes) is bool else None))
    return tuple(rows)


def _answered(result: object, refusal: type[Exception], what: str, parse: Callable[[dict], T]) -> T:
    """The reply of a script that may refuse. A refusal carries its code and raises `refusal`. A reply that is not shaped as agreed
    (not an object, a part missing or of the wrong kind) is an OdooCommandError that names `what` was asked."""
    refused = result.get('refused') if isinstance(result, dict) else None
    if isinstance(refused, str) and _REFUSAL.fullmatch(refused):
        raise refusal(refused)
    if refused is None:
        try:
            return parse(result)
        except (KeyError, TypeError, ValueError):
            pass
    raise OdooCommandError(f'the tenant database did not answer {what} as agreed')


class OdooShellTenantAdmin:
    def __init__(self, *, root: Path, python: Path, config: Path, log_dir: Path, timeout: int = 900, declared_setup: bool = False):
        self._root, self._python, self._config, self._log_dir, self._timeout = Path(root), Path(python), Path(config), Path(log_dir), timeout
        self._setup_script = 'run_setup_declared' if declared_setup else 'run_setup'

    def initialize(self, database: str, admin_password: Secret, roles: Sequence[ServiceRole],
                   keys_expire_at: datetime) -> Mapping[str, Secret]:
        result = self._run(database, 'initialize_tenant', {
            'admin_password': admin_password.reveal(), 'roles': [_role(role) for role in roles], 'expires_at': _utc_text(keys_expire_at)})
        return self._keys(result, roles)

    def issue_service_keys(self, database: str, roles: Sequence[ServiceRole], keys_expire_at: datetime) -> Mapping[str, Secret]:
        result = self._run(database, 'issue_keys', {'roles': [_role(role) for role in roles], 'expires_at': _utc_text(keys_expire_at)})
        return self._keys(result, roles)

    def set_service_accounts_active(self, database: str, roles: Sequence[ServiceRole], active: bool) -> None:
        if roles:
            self._run(database, 'set_accounts_active', {'logins': [role.login for role in roles], 'active': active})

    def set_modules_locked(self, database: str, modules: Collection[str], locked: bool) -> None:
        if modules:
            self._run(database, 'set_modules_locked', {'modules': sorted(modules), 'locked': locked})

    def set_tool_packs(self, database: str, packs: Sequence[str]) -> None:
        self._run(database, 'set_tool_packs', {'packs': sorted(set(packs))})  # an empty list must run: it switches every pack off

    def run_setup(self, database: str, steps: Sequence[str]) -> None:
        if not steps:
            return
        reported = self._run(database, self._setup_script, {'steps': list(steps)}).get('steps', {})
        silent = [step for step in steps if step not in reported]
        if silent:
            raise OdooCommandError(f'the tenant database did not report the setup steps {silent}')

    def install_workflows(self, database: str, workflows: Sequence[str]) -> None:
        wanted = sorted(set(workflows))  # an empty list must run: it tells the database that no workflow is delivered
        written = self._run(database, 'install_workflows', {'workflows': wanted}).get('workflows')
        if written != wanted:
            raise OdooCommandError(f'the tenant database holds the workflows {written}, not {wanted}')

    def read_acceptance_facts(self, database: str, steps: Sequence[str], workflows: Sequence[str],
                              providers: Sequence[str] = (), *, count_names: Sequence[str] | None = None) -> AcceptanceFacts:
        """Implements AcceptanceFactsPort. The script it runs makes its transaction read-only before it reads anything."""
        payload = {'steps': list(steps), 'workflows': list(workflows), 'providers': sorted(set(providers))}
        name = 'acceptance_facts'
        if count_names is not None:
            name = 'acceptance_facts_declared'
            payload['facts'] = sorted(set(count_names))
        return _acceptance_facts(self._run(database, name, payload))

    def read_config_summary(self, database: str) -> ConfigSummary:
        result = self._run(database, 'config_summary', {})
        try:
            return ConfigSummary.from_payload(result)
        except (TypeError, ValueError) as error:
            raise OdooCommandError('the tenant database returned an invalid configuration summary') from error

    def read_feature_requests(self, database: str, after_id: int) -> FeatureSourcePage:
        result = self._run(database, 'feature_requests', {'after_id': after_id})
        try:
            rows = tuple(FeatureSource(**{**row, 'observed_at': datetime.fromisoformat(row['observed_at'])}) for row in result['records'])
            ids = tuple(row.source_id for row in rows)
            if len(rows) > 500 or any(type(value) is not int or value <= after_id for value in ids) or tuple(sorted(set(ids))) != ids:
                raise ValueError
            return FeatureSourcePage(rows, result['unread'])
        except (KeyError, TypeError, ValueError):
            raise OdooCommandError('the feature request read did not return a valid page') from None

    def register_connection(self, database: str, *, store_ref: str, provider: str, merchant_ref: str, name: str, mode: str,
                            credential_ref: str, fulfilment: str, owner_login: str | None) -> ConnectionRegistered:
        """Implements ConnectorAdminPort. The payload names where the credentials are kept and never holds them."""
        result = self._run(database, 'register_connection', {
            'store_ref': store_ref, 'provider': provider, 'merchant_ref': merchant_ref, 'name': name, 'mode': mode,
            'credential_ref': credential_ref, 'fulfilment': fulfilment, 'owner_login': owner_login})
        return _answered(result, ConnectorRefusedError, 'the registration of the connection', lambda reply: ConnectionRegistered(
            _text(reply['connection_ref']), _truth(reply['created']), _text(reply['owner_login'])))

    def request_trial_run(self, database: str, *, store_ref: str, workflow: str, connection_ref: str, business_date: str,
                          owner_login: str | None) -> TrialRunRequested:
        """Implements TrialRunAdminPort. The run is only made here; a worker executes it."""
        result = self._run(database, 'trial_run', {
            'store_ref': store_ref, 'workflow': workflow, 'connection_ref': connection_ref, 'business_date': business_date,
            'owner_login': owner_login})
        return _answered(result, TrialRunRefusedError, 'the request of the trial run', lambda reply: TrialRunRequested(
            _text(reply['run_ref']), _text(reply['version_ref']), _text(reply['owner_login'])))

    def register_replenishment(self, database: str, *, store_ref: str, terms: ReplenishmentTerms, owner_login: str | None,
                               worker_login: str) -> ReplenishmentRegistered:
        """Implements ReplenishmentAdminPort. Money and quantities go as text, as the module keeps them. Nothing is sent to a supplier."""
        result = self._run(database, 'register_replenishment', {
            'store_ref': store_ref, 'owner_login': owner_login, 'worker_login': worker_login, 'warehouse_code': terms.warehouse_code,
            'product_code': terms.product_code, 'supplier_name': terms.supplier_name, 'supplier_email': terms.supplier_email,
            'unit_price_minor': str(terms.unit_price_minor), 'reorder_point': str(terms.reorder_point), 'target_qty': str(terms.target_qty),
            'budget_minor': str(terms.budget_minor), 'interval_seconds': terms.interval_seconds, 'max_tasks': terms.max_tasks,
            'deadline_hours': terms.deadline_hours, 'name': terms.name, 'monitor_name': terms.monitor_name})
        return _answered(result, ReplenishmentRefusedError, 'the replenishment registration', lambda reply: ReplenishmentRegistered(
            _text(reply['environment_ref']), _text(reply['monitor_ref']), _truth(reply['environment_created']),
            _truth(reply['monitor_created']), _truth(reply['supplier_created']), _text(reply['owner_login']),
            _whole(reply['environments']), _whole(reply['monitors'])))

    def inspect(self, database: str, roles: Sequence[ServiceRole] = (), keys: Mapping[str, Secret] | None = None,
                admin_password: Secret | None = None) -> dict:
        """Read-only report on the access of a tenant: which keys authenticate, the groups and state of the service
        accounts, whether the administrator password is accepted, and the database identity. Not part of the port."""
        by_name = {role.name: role for role in roles}
        return self._run(database, 'check_access', {
            'keys': [{'name': name, 'scope': by_name[name].scope, 'key': key.reveal()} for name, key in (keys or {}).items()],
            'logins': [role.login for role in roles],
            'admin_password': admin_password.reveal() if admin_password else None})

    @staticmethod
    def _keys(result: dict, roles: Sequence[ServiceRole]) -> dict[str, Secret]:
        keys = result.get('keys', {})
        if set(keys) != {role.name for role in roles}:
            raise OdooCommandError('the tenant database did not return one key per role')
        return {name: Secret(key) for name, key in keys.items()}

    def _run(self, database: str, script: str, payload: dict) -> dict:
        self._log_dir.mkdir(parents=True, exist_ok=True)
        stem = f'{database}-{script}'
        source = (f'PAYLOAD = {json.dumps(json.dumps(payload))}\n' + (SCRIPTS / '_prelude.py').read_text(encoding='utf-8') + '\n'
                  + (SCRIPTS / f'{script}.py').read_text(encoding='utf-8'))
        command = [str(self._python), str(self._root / 'odoo-bin'), 'shell', '-c', str(self._config), '-d', database,
                   '--db-filter', f'^{database}$', '--no-http', '--logfile', str(self._log_dir / f'{stem}.log')]
        with open(self._log_dir / f'{stem}.stderr.log', 'ab') as stderr:
            try:
                completed = subprocess.run(command, input=source, text=True, encoding='utf-8', stdout=subprocess.PIPE,
                                           stderr=stderr, cwd=self._root, timeout=self._timeout,
                                           env=dict(os.environ, PYTHONIOENCODING='utf-8'))
            except subprocess.TimeoutExpired:
                raise OdooCommandError(f'odoo shell {script} timed out after {self._timeout} s; see {self._log_dir / stem}.log') from None
            except OSError as error:  # the interpreter or the working folder is missing: nothing ran
                raise OdooCommandError(f'odoo shell {script} could not be started: {error.strerror or type(error).__name__}') from error
        lines = [line for line in completed.stdout.splitlines() if line.startswith(MARKER)]
        if completed.returncode or not lines:
            raise OdooCommandError(f'odoo shell {script} failed (exit {completed.returncode}); see {self._log_dir / stem}.stderr.log')
        return json.loads(lines[-1][len(MARKER):])
