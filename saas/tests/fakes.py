"""In-memory stand-ins for the control-plane ports, shared by the unit tests.

All fakes write to one Journal so a test can check the global order of calls. The InMemoryRegistry is also run
against the same contract tests as the PostgreSQL registry (registry_contract.py)."""

import contextlib
import hashlib
import threading
from datetime import datetime, timedelta, timezone

from saas.application.dtos import ConnectionRegistered, ConsistentCopy, ProviderReply, ReplenishmentRegistered, TrialRunRequested
from saas.application.errors import (CallNotFoundError, ConnectorRefusedError, GatewayAccountExistsError, GatewayAccountNotFoundError,
                                     IdempotencyConflictError, PackageRevisionConflictError, PackageRevisionOrderError,
                                     ReplenishmentRefusedError, RuntimeStoreExistsError, TenantAlreadyExistsError, TenantNotFoundError,
                                     TrialRunRefusedError)
from saas.domain.acceptance import AcceptanceFacts
from saas.domain.cell import Cell
from saas.domain.connector import ConnectorProvider
from saas.domain.backup import PG_DUMP, SNAPSHOT, BackupRecord, RestoreCheck  # noqa: F401
from saas.domain.fingerprint import DataFingerprint
from saas.domain.gateway_account import BuildLimits, GatewayAccount
from saas.domain.model_usage import CallStatus, PeriodUsage, Purpose
from saas.domain.package import BundleCatalog, BundleSpec
from saas.domain.plan import ModuleManifest, PlanCatalog, PlanTier
from saas.domain.secret import Secret
from saas.domain.service_role import ServiceRole
from saas.domain.tool_pack import ToolPackCatalog, ToolPackSpec
from saas.domain.tenant import TenantStatus

T0 = datetime(2026, 11, 8, 9, 0, tzinfo=timezone.utc)
CORE = frozenset({'base', 'mail'})  # what the smallest package installs, see FakeBundles
STARTER = frozenset({'base', 'mail', 'sale', 'kr_sale'})
GROWTH = STARTER | {'crm'}
ROLES = (
    ServiceRole('control_worker', ('agentic_smb.group_smb_worker',), 'smb_control'),
    ServiceRole('crm_worker', ('agentic_smb_crm.group_crm_worker',), 'smb_crm', required_module='crm'),
)
REPLENISHMENT_WORKER = ServiceRole('replenishment_worker', ('agentic_smb_replenishment.group_replenishment_worker',), 'smb_replenishment')


def manifest(name, depends=(), **options):
    return ModuleManifest(name=name, depends=tuple(depends), **options)


class FakeManifests:
    def read_all(self):
        items = [manifest('base'), manifest('mail', ['base']), manifest('sale', ['mail']), manifest('crm', ['mail']),
                 manifest('kr_sale', ['sale'], auto_install_on=frozenset({'sale'}), countries=frozenset({'kr'}))]
        return {item.name: item for item in items}


class FakeCatalog:
    def load(self):
        return PlanCatalog((PlanTier('starter', ('sale',), ('shop.stock',)), PlanTier('growth', ('crm',), ('crm.followup',))))


class FakeToolPacks:
    """One pack that is always on, one that needs `sale` and one that needs `crm`."""

    def load(self):
        return ToolPackCatalog((ToolPackSpec('core.base', frozenset(), always_on=True), ToolPackSpec('shop.stock', frozenset({'sale'})),
                                ToolPackSpec('crm.followup', frozenset({'crm'}))))


class FakeBundles:
    """The platform every package carries, a sales bundle that needs a warehouse, and a CRM bundle that needs sales."""

    def load(self):
        return BundleCatalog((BundleSpec('platform.core', 'Agent platform', modules=('mail',), required=True,
                                         checks=('store_ready', 'run_account_joined')),
                              BundleSpec('shop.sales', 'Shop sales', modules=('sale',), tool_packs=('shop.stock',), setup=('warehouse',),
                                         workflows=('shop.daily_close',), checks=('connection_registered',)),
                              BundleSpec('crm.pipeline', 'CRM pipeline', modules=('crm',), tool_packs=('crm.followup',),
                                         requires=('shop.sales',)),
                              BundleSpec('inventory.replenishment', 'Replenishment', modules=('sale',), tool_packs=('shop.stock',),
                                         checks=('replenishment_account_joined', 'replenishment_environment_registered',
                                                 'replenishment_monitor_enabled'))))


class FakeProviders:
    """The provider the platform ships and the one the tests register. Orders and catalog of both are unverified (as the shipped
    entry is today) unless a test adds the provider to `verified`."""

    def __init__(self):
        self.verified = set()

    def load(self):
        def states(provider_id):
            state = 'available' if provider_id in self.verified else 'unverified'
            return (('catalog', state), ('orders', state))
        return {'toss_place': ConnectorProvider('toss_place', '토스플레이스', '[1-9][0-9]{0,17}', ('access_key', 'secret_key'), states('toss_place')),
                'sample_pos': ConnectorProvider('sample_pos', 'Sample POS', 'SHOP-[0-9]{1,12}', ('token',), states('sample_pos'))}


class Journal(list):
    """Ordered record of port calls. `fail_at` makes the named call raise once reached."""

    def __init__(self):
        super().__init__()
        self.fail_at = {}

    def step(self, name, *details):
        self.append((name, *details))
        error = self.fail_at.get(name)
        if error is not None:
            raise error

    def names(self):
        return [entry[0] for entry in self]


SHARED_CELL = Cell('shared', 'Shared cell', 'odoo.conf', 'http://{tenant_id}.localhost:8069', 'main', custom_modules_allowed=False)
DEDICATED_CELL = Cell('cafe1cell', 'Cell of cafe1', 'odoo-cafe1cell.conf', 'http://{tenant_id}.localhost:8079', 'main+cafe1',
                      custom_modules_allowed=True)


class FakeClock:
    def __init__(self, start=T0):
        self.current = start

    def now(self):
        return self.current

    def advance(self, **delta):
        self.current += timedelta(**delta)


class SequenceSecrets:
    """Generates recognisable values (SECRET-1, SECRET-2, ...) so a test can search logs for them."""

    def __init__(self, prefix='SECRET'):
        self.prefix, self.count, self.issued = prefix, 0, []

    def new_secret(self):
        self.count += 1
        secret = Secret(f'{self.prefix}-{self.count}')
        self.issued.append(secret.reveal())
        return secret


class InMemoryRegistry:
    def __init__(self):
        self._lock = threading.Lock()
        self._tenants, self._keys, self._backups, self._checks, self._packages, self._acceptances = {}, {}, {}, {}, {}, {}
        self._snapshots = {}

    def register(self, request_key, fingerprint, tenant):
        with self._lock:
            known = self._keys.get(request_key)
            if known is not None:
                tenant_id, stored_fingerprint = known
                if stored_fingerprint != fingerprint:
                    raise IdempotencyConflictError(request_key)
                return self._tenants[tenant_id], False
            existing = self._tenants.get(tenant.tenant_id)
            if existing is not None and existing.status is not TenantStatus.FAILED:
                raise TenantAlreadyExistsError(tenant.tenant_id)
            self._tenants[tenant.tenant_id] = tenant
            self._keys[request_key] = (tenant.tenant_id, fingerprint)
            return tenant, True

    def get(self, tenant_id):
        return self._tenants.get(tenant_id)

    def save(self, tenant):
        with self._lock:
            if tenant.tenant_id not in self._tenants:
                raise TenantNotFoundError(tenant.tenant_id)
            self._tenants[tenant.tenant_id] = tenant

    def list_all(self):
        return tuple(self._tenants[key] for key in sorted(self._tenants))

    def add_backup(self, tenant_id, record):
        with self._lock:
            if tenant_id not in self._tenants:
                raise TenantNotFoundError(tenant_id)
            self._backups.setdefault(tenant_id, []).append(record)

    def latest_backup(self, tenant_id):
        records = self._backups.get(tenant_id, [])
        return max(records, key=lambda record: record.taken_at) if records else None

    def list_backups(self, tenant_id):
        return tuple(sorted(self._backups.get(tenant_id, []), key=lambda record: record.taken_at))

    def remove_backup(self, tenant_id, location):
        with self._lock:
            records = self._backups.get(tenant_id, [])
            records[:] = [record for record in records if record.location != location]

    def add_restore_check(self, tenant_id, check):
        with self._lock:
            if tenant_id not in self._tenants:
                raise TenantNotFoundError(tenant_id)
            self._checks.setdefault(tenant_id, []).append(check)

    def latest_restore_check(self, tenant_id):
        checks = self._checks.get(tenant_id, [])
        return max(enumerate(checks), key=lambda item: (item[1].checked_at, item[0]))[1] if checks else None  # a tie goes to the later one

    def add_package_spec(self, spec, recorded_at):
        with self._lock:
            if spec.tenant_id not in self._tenants:
                raise TenantNotFoundError(spec.tenant_id)
            stored = self._packages.setdefault(spec.tenant_id, [])
            if spec.revision <= len(stored):
                if stored[spec.revision - 1].digest() != spec.digest():
                    raise PackageRevisionConflictError(f'revision {spec.revision} of the package of {spec.tenant_id} is stored with other content')
                return False
            if spec.revision != len(stored) + 1:
                raise PackageRevisionOrderError(f'the next package revision of {spec.tenant_id} is {len(stored) + 1}, not {spec.revision}')
            stored.append(spec)
            return True

    def latest_package_spec(self, tenant_id):
        stored = self._packages.get(tenant_id, [])
        return stored[-1] if stored else None

    def list_package_specs(self, tenant_id):
        return tuple(self._packages.get(tenant_id, []))

    def add_acceptance_check(self, record):
        with self._lock:
            if record.tenant_id not in self._tenants:
                raise TenantNotFoundError(record.tenant_id)
            self._acceptances.setdefault(record.tenant_id, []).append(record)

    def list_acceptance_checks(self, tenant_id):
        records = self._acceptances.get(tenant_id, [])
        return tuple(record for _index, record in sorted(enumerate(records), key=lambda item: (item[1].checked_at, item[0])))

    def latest_acceptance_check(self, tenant_id):
        records = self.list_acceptance_checks(tenant_id)
        return records[-1] if records else None

    def add_delivery_snapshot(self, record):
        with self._lock:
            snapshots = self._snapshots.setdefault(record.tenant_id, [])
            if record.event in ('provision', 'package_apply') and any(
                    (item.event, item.package_revision) == (record.event, record.package_revision) for item in snapshots):
                return
            snapshots.append(record)

    def list_delivery_snapshots(self, tenant_id):
        return tuple(self._snapshots.get(tenant_id, []))

    def latest_delivery_snapshot(self, tenant_id, *, baseline=False):
        return next((item for item in reversed(self.list_delivery_snapshots(tenant_id))
                     if not baseline or (not item.event.startswith('rehearsal_') and not item.error and item.summary)), None)


class FakeDatabases:
    """Template databases and tenant databases, each a set of installed module names."""

    def __init__(self, journal, templates=None):
        self.j = journal
        self.databases = {'smb_os_tpl_core': set(CORE), 'smb_os_tpl_starter': set(STARTER), 'smb_os_tpl_growth': set(GROWTH)}
        self.databases.update(templates or {})
        self.rows = {}  # database -> {table: row count}; what the fingerprint reports
        self.checks = {}  # database -> {table: content checksum}
        self.fail_drop = False

    def exists(self, database):
        return database in self.databases

    def clone(self, source, database, *, disconnect_source=False):
        self.j.step('clone', source, database)
        self.databases[database] = set(self.databases[source])
        self.rows[database] = dict(self.rows.get(source, {}))
        self.checks[database] = dict(self.checks.get(source, {}))

    def drop(self, database):
        self.j.append(('drop', database))
        if self.fail_drop:
            raise RuntimeError('drop failed')
        self.databases.pop(database, None)
        self.rows.pop(database, None)
        self.checks.pop(database, None)

    def installed_modules(self, database):
        return frozenset(self.databases[database])

    def create_empty(self, database):
        self.j.step('create_empty', database)
        self.databases[database] = set()

    def archive_files(self, database, archive):
        self.j.step('archive_files', database)
        return 0, 0

    @contextlib.contextmanager
    def consistent_copy(self, database):
        yield ConsistentCopy('fake-snapshot', self.fingerprint(database))

    def unpack_files(self, database, archive):
        self.j.step('unpack_files', database)

    def fingerprint(self, database):
        return DataFingerprint(table_counts=dict(self.rows.get(database, {})), checksums=dict(self.checks.get(database, {})),
                               modules=frozenset(self.databases[database]), file_count=0, file_bytes=0)

    def size_bytes(self, database):
        return 1000 + len(self.databases[database])


class FakeAdmin:
    """Stand-in for the Odoo administration port. Keys are recognisable: KEY-<role>-<n>."""

    def __init__(self, journal, databases):
        self.j, self.databases, self.count, self.tool_packs = journal, databases, 0, {}
        self.setup_done = {}  # database -> the setup steps that ran there
        self.stores = {}  # database -> the StoreFacts of its active stores; people make stores, so a test sets them
        self.connector_stores = {}  # database -> {store public id: login of its manager}; a test sets them
        self.connections = {}  # database -> {connection public id: what was registered}
        self.fail_register = None  # exception raised by every registration
        self.trial_workflows = {}  # database -> {store public id: the workflows installed there}; a test sets them
        self.trial_runs = {}  # database -> the trial runs requested there
        self.fail_trial_run = None  # exception raised by every request of a trial run
        self.replenishment_masters = {}  # database -> {'warehouses', 'products', 'suppliers'}: the names that exist there; a test sets them
        self.replenishments = {}  # database -> {(store, warehouse, product): the binding and the policy that were registered}
        self.fail_replenishment = None  # exception raised by every registration of a replenishment

    def _keys(self, roles):
        keys = {}
        for role in roles:
            self.count += 1
            keys[role.name] = Secret(f'KEY-{role.name}-{self.count}')
        return keys

    def initialize(self, database, admin_password, roles, keys_expire_at):
        self.j.step('initialize', database, tuple(role.name for role in roles), keys_expire_at)
        self.last_admin_password = admin_password
        return self._keys(roles)

    def issue_service_keys(self, database, roles, keys_expire_at):
        self.j.step('issue_keys', database, tuple(role.name for role in roles), keys_expire_at)
        return self._keys(roles)

    def set_service_accounts_active(self, database, roles, active):
        self.j.step('accounts_active', database, tuple(role.name for role in roles), active)

    def set_modules_locked(self, database, modules, locked):
        self.j.step('lock' if locked else 'unlock', database, frozenset(modules))

    def set_tool_packs(self, database, packs):
        self.j.step('tool_packs', database, tuple(packs))
        self.tool_packs[database] = tuple(packs)

    def run_setup(self, database, steps):
        self.j.step('setup', database, tuple(steps))
        self.setup_done.setdefault(database, set()).update(steps)

    def read_acceptance_facts(self, database, steps, workflows, providers=()):
        """Like the real reader it changes nothing, never reports the installed modules, and reports a setup step only as
        the database is: a step that ran holds, one that did not run does not."""
        self.j.step('facts', database, tuple(steps), tuple(workflows), tuple(providers))
        return AcceptanceFacts(tool_packs=frozenset(self.tool_packs[database]) if database in self.tool_packs else None,
                               setup={step: step in self.setup_done.get(database, ()) for step in steps},
                               stores=tuple(self.stores.get(database, ())))

    def install_workflows(self, database, workflows):
        self.j.step('workflows', database, tuple(workflows))

    def register_connection(self, database, *, store_ref, provider, merchant_ref, name, mode, credential_ref, fulfilment, owner_login):
        """Like the real database: an unknown store or a login that is not its manager is refused, the same store,
        provider and store reference give the one connection again, and a name of keys serves one connection."""
        self.j.step('register_connection', database, store_ref, provider, merchant_ref)
        if self.fail_register is not None:
            raise self.fail_register
        manager = self.connector_stores.get(database, {}).get(store_ref)
        if manager is None:
            raise ConnectorRefusedError('store_not_found')
        if owner_login not in (None, manager):
            raise ConnectorRefusedError('owner_not_manager')
        found = self.connections.setdefault(database, {})
        values = {'store_ref': store_ref, 'provider': provider, 'merchant_ref': merchant_ref, 'name': name, 'mode': mode,
                  'credential_ref': credential_ref, 'fulfilment': fulfilment, 'owner_login': manager}
        same = ('store_ref', 'provider', 'merchant_ref')
        for reference, known in found.items():
            if all(known[part] == values[part] for part in same):
                if (known['mode'], known['credential_ref']) != (mode, credential_ref):
                    raise ConnectorRefusedError('connection_exists_with_other_reference')
                known['fulfilment'] = fulfilment
                return ConnectionRegistered(reference, False, known['owner_login'])
        if any(known['credential_ref'] == credential_ref for known in found.values()):
            raise ConnectorRefusedError('credential_reference_in_use')
        reference = f'connection-{len(found) + 1:04d}'
        found[reference] = values
        return ConnectionRegistered(reference, True, manager)

    def request_trial_run(self, database, *, store_ref, workflow, connection_ref, business_date, owner_login):
        """Like the real database: in the name of a manager of the store, for a workflow installed in that store and a
        connection of it. A refusal leaves no run."""
        self.j.step('request_trial_run', database, store_ref, workflow, connection_ref, business_date)
        if self.fail_trial_run is not None:
            raise self.fail_trial_run
        manager = self.connector_stores.get(database, {}).get(store_ref)
        if manager is None:
            raise TrialRunRefusedError('store_not_found')
        if owner_login not in (None, manager):
            raise TrialRunRefusedError('owner_not_manager')
        if workflow not in self.trial_workflows.get(database, {}).get(store_ref, ()):
            raise TrialRunRefusedError('workflow_not_installed')
        if connection_ref not in self.connections.get(database, {}):
            raise TrialRunRefusedError('connection_not_found')
        runs = self.trial_runs.setdefault(database, [])
        runs.append((store_ref, workflow, connection_ref, business_date))
        return TrialRunRequested(f'run-{len(runs):04d}', f'version-{workflow}-1', manager)

    def register_replenishment(self, database, *, store_ref, terms, owner_login, worker_login):
        """Like the real database: in the name of a manager of the store, for a warehouse and a product that exist. The same terms
        give the same environment and monitor, other terms for the same warehouse and product are refused, and a supplier is made
        only when none has that name. A refusal changes nothing."""
        self.j.step('register_replenishment', database, store_ref, terms.warehouse_code, terms.product_code, worker_login)
        if self.fail_replenishment is not None:
            raise self.fail_replenishment
        manager = self.connector_stores.get(database, {}).get(store_ref)
        if manager is None:
            raise ReplenishmentRefusedError('store_not_found')
        if owner_login not in (None, manager):
            raise ReplenishmentRefusedError('owner_not_manager')
        masters = self.replenishment_masters.setdefault(database, {'warehouses': set(), 'products': set(), 'suppliers': set()})
        if terms.warehouse_code not in masters['warehouses']:
            raise ReplenishmentRefusedError('warehouse_not_found')
        if terms.product_code not in masters['products']:
            raise ReplenishmentRefusedError('product_not_found')
        found = self.replenishments.setdefault(database, {})
        key = (store_ref, terms.warehouse_code, terms.product_code)
        binding = (terms.supplier_name, terms.unit_price_minor, terms.deadline_hours)
        policy = (terms.reorder_point, terms.target_qty, terms.budget_minor, terms.interval_seconds, terms.max_tasks)
        known = found.get(key)
        if known is not None and known['binding'] != binding:
            raise ReplenishmentRefusedError('environment_exists_with_other_terms')
        if known is not None and known['policy'] != policy:
            raise ReplenishmentRefusedError('monitor_exists_with_other_policy')
        created = known is None
        supplier_created = terms.supplier_name not in masters['suppliers']
        masters['suppliers'].add(terms.supplier_name)
        if created:
            known = found[key] = {'environment_ref': f'environment-{len(found) + 1:04d}', 'monitor_ref': f'monitor-{len(found) + 1:04d}',
                                  'binding': binding, 'policy': policy}
        count = sum(1 for other in found if other[0] == store_ref)  # every registered environment has an enabled monitor
        return ReplenishmentRegistered(known['environment_ref'], known['monitor_ref'], created, created, supplier_created, manager, count, count)


class FakeRunner:
    """Installing an app adds the modules listed in `effects` (app -> modules), like Odoo's dependency resolution."""

    def __init__(self, journal, databases, effects=None):
        self.j, self.databases = journal, databases
        self.effects = effects if effects is not None else {'crm': {'crm'}}
        self.fail_upgrade = {}  # database -> exception raised by the upgrade
        self.on_upgrade = {}  # database -> callable(database) run by a successful upgrade, to change data

    def install_modules(self, database, modules):
        self.j.step('install', database, tuple(modules))
        for module in modules:
            self.databases.databases[database] |= self.effects.get(module, set())

    def upgrade_modules(self, database, modules):
        self.j.step('upgrade', database, tuple(modules))
        if database in self.fail_upgrade:
            raise self.fail_upgrade[database]
        if database in self.on_upgrade:
            self.on_upgrade[database](database)


class InMemorySecrets:
    def __init__(self, journal):
        self.j, self.values = journal, {}

    def put(self, tenant_id, name, secret):
        self.j.step('secret_put', tenant_id, name)
        self.values[(tenant_id, name)] = secret

    def get(self, tenant_id, name):
        return self.values.get((tenant_id, name))

    def delete_all(self, tenant_id):
        self.j.append(('secrets_deleted', tenant_id))
        for key in [key for key in self.values if key[0] == tenant_id]:
            del self.values[key]

    def names(self, tenant_id):
        return sorted(name for (owner, name) in self.values if owner == tenant_id)


class FakeBackups:
    """A backup adapter of one kind. A snapshot keeps the old fixed location; a dump gets a location from the time it was taken."""

    def __init__(self, journal, databases, kind=SNAPSHOT):
        self.j, self.databases, self.kind = journal, databases, kind
        self.stored = {}  # location -> fingerprint of the database when it was backed up
        self.fail_for = {}  # database -> exception raised when it is backed up
        self.fail_restore = None  # exception raised by every restore
        self.fail_remove = {}  # location -> exception raised when it is removed
        self.damage_restore = None  # callable(database) run after a restore, to make it differ from the backup

    def create(self, tenant_id, database, taken_at):
        self.j.step('backup', tenant_id, database)
        if database in self.fail_for:
            raise self.fail_for[database]
        location = f'smb_os_bk_{tenant_id}' if self.kind == SNAPSHOT else f'dump/{tenant_id}/{taken_at:%Y%m%d%H%M%S}'
        self.stored[location] = self.databases.fingerprint(database)
        return BackupRecord(kind=self.kind, location=location, taken_at=taken_at, size_bytes=self.databases.size_bytes(database))

    def restore(self, record, database):
        self.j.step('restore', record.location, database)
        if self.fail_restore is not None:
            raise self.fail_restore
        fingerprint = self.stored[record.location]
        self.databases.databases[database] = set(fingerprint.modules)
        self.databases.rows[database] = dict(fingerprint.table_counts)
        self.databases.checks[database] = dict(fingerprint.checksums)
        if self.damage_restore is not None:
            self.damage_restore(database)

    def expected_fingerprint(self, record):
        return self.stored[record.location]

    def remove(self, record):
        self.j.step('backup_removed', record.location)
        if record.location in self.fail_remove:
            raise self.fail_remove[record.location]
        self.stored.pop(record.location, None)


class InMemoryLeases:
    """Like the PostgreSQL store, it reads the tenant and the lease and writes the lease while holding one lock."""

    def __init__(self, registry):
        self._registry, self._lock, self._leases = registry, threading.Lock(), {}

    def transact(self, tenant_id, workload, decide):
        with self._lock:
            new = decide(self._registry.get(tenant_id), self._leases.get((tenant_id, workload)))
            if new is not None:
                self._leases[(tenant_id, workload)] = new
            return new

    def list_all(self):
        return tuple(self._leases[key] for key in sorted(self._leases))


class InMemoryRuntimeStore:
    def __init__(self, journal):
        self.j, self.stores = journal, {}

    def create(self, tenant_id, password):
        self.j.step('runtime_create', tenant_id)
        if tenant_id in self.stores:
            raise RuntimeStoreExistsError(tenant_id)
        self.stores[tenant_id] = password
        return Secret(f'postgresql://rt_{tenant_id}:{password.reveal()}@runtime.invalid/runtime')

    def drop(self, tenant_id):
        self.j.step('runtime_drop', tenant_id)
        self.stores.pop(tenant_id, None)


class InMemoryGatewayAccounts:
    """Tokens are kept as hashes, like the real store."""

    def __init__(self, journal):
        self.j, self._lock, self._accounts = journal, threading.Lock(), {}

    @staticmethod
    def _hash(token):
        return hashlib.sha256(token.reveal().encode()).hexdigest()

    def open(self, tenant_id, token, monthly_limit_micro_usd, *, build_token=None, build_limits=BuildLimits()):
        self.j.step('gateway_open', tenant_id, monthly_limit_micro_usd)
        with self._lock:
            if tenant_id in self._accounts:
                raise GatewayAccountExistsError(tenant_id)
            digest = self._hash(token)
            build_digest = self._hash(build_token) if build_token is not None else None
            used = {value for row in self._accounts.values() for value in (row['hash'], row['build_hash']) if value is not None}
            if digest in used or build_digest in used or digest == build_digest:
                raise GatewayAccountExistsError('gateway token is already assigned')
            self._accounts[tenant_id] = {'hash': digest, 'build_hash': build_digest, 'active': True,
                                         'limit': monthly_limit_micro_usd, 'build_limits': build_limits}

    def find_by_token(self, token):
        digest = self._hash(token)
        for tenant_id, row in self._accounts.items():
            if digest in (row['hash'], row['build_hash']):
                return GatewayAccount(tenant_id, row['active'], row['limit'], row['build_limits'], row['build_hash'] is not None,
                                      Purpose.OPERATIONS if row['hash'] == digest else Purpose.BUILD)
        return None

    def find_by_tenant(self, tenant_id):
        row = self._accounts.get(tenant_id)
        return GatewayAccount(tenant_id, row['active'], row['limit'], row['build_limits'], row['build_hash'] is not None) if row else None

    def issue_build_token(self, tenant_id, token_of):
        with self._lock:
            row = self._accounts.get(tenant_id)
            if row is None:
                raise GatewayAccountNotFoundError(tenant_id)
            if not row['active'] or row['build_hash'] is not None:
                return False
            token = token_of()
            if self.find_by_token(token) is not None:
                raise GatewayAccountExistsError('gateway token is already assigned')
            row['build_hash'] = self._hash(token)
            return True

    def set_build_limits(self, tenant_id, limits):
        with self._lock:
            if tenant_id not in self._accounts:
                raise GatewayAccountNotFoundError(tenant_id)
            self._accounts[tenant_id]['build_limits'] = limits

    def set_active(self, tenant_id, active):
        self.j.step('gateway_active', tenant_id, active)
        with self._lock:
            if tenant_id not in self._accounts:
                raise GatewayAccountNotFoundError(tenant_id)
            self._accounts[tenant_id]['active'] = active

    def set_limit(self, tenant_id, monthly_limit_micro_usd, *, build_limits=None):
        with self._lock:
            if tenant_id not in self._accounts:
                raise GatewayAccountNotFoundError(tenant_id)
            self._accounts[tenant_id]['limit'] = monthly_limit_micro_usd
            if build_limits is not None:
                self._accounts[tenant_id]['build_limits'] = build_limits

    def close(self, tenant_id):
        self.j.step('gateway_close', tenant_id)
        with self._lock:
            self._accounts.pop(tenant_id, None)


class InMemoryLedger:
    def __init__(self):
        self._lock, self._calls = threading.Lock(), {}

    def _usage(self, tenant_id, period, purpose):
        rows = [row for row in self._calls.values() if (row.tenant_id, row.period, row.purpose) == (tenant_id, period, purpose)]
        return PeriodUsage(
            settled_micro_usd=sum(row.actual_micro_usd for row in rows if row.status is CallStatus.SETTLED),
            held_micro_usd=sum(row.reserved_micro_usd for row in rows if row.status in (CallStatus.HELD, CallStatus.UNKNOWN)),
            rejected_calls=sum(1 for row in rows if row.status is CallStatus.REJECTED), calls=len(rows))

    def record_call(self, tenant_id, period, decide, *, purpose=Purpose.OPERATIONS):
        with self._lock:
            record = decide(self._usage(tenant_id, period, purpose))
            if (record.tenant_id, record.period, record.purpose) != (tenant_id, period, purpose):
                raise ValueError('the recorded call must match the reserved ledger account and purpose')
            if record.call_id in self._calls:
                raise ValueError(f'call id {record.call_id} is already used')
            self._calls[record.call_id] = record
            return record

    def change_call(self, call_id, decide):
        with self._lock:
            if call_id not in self._calls:
                raise CallNotFoundError(call_id)
            record = decide(self._calls[call_id])
            self._calls[call_id] = record
            return record

    def usage(self, tenant_id, period, *, purpose=Purpose.OPERATIONS):
        with self._lock:
            return self._usage(tenant_id, period, purpose)

    def usage_by_tenant(self, period, *, purpose=Purpose.OPERATIONS):
        with self._lock:
            tenants = sorted({row.tenant_id for row in self._calls.values() if row.period == period and row.purpose is purpose})
            return {tenant_id: self._usage(tenant_id, period, purpose) for tenant_id in tenants}

    def get(self, call_id):
        return self._calls.get(call_id)

    def settled_responses(self, tenant_id, response_ids, *, purpose):
        with self._lock:
            return frozenset(row.response_id for row in self._calls.values()
                             if row.tenant_id == tenant_id and row.purpose is purpose
                             and row.status is CallStatus.SETTLED and row.response_id in response_ids)


def provider_reply(input_tokens=100, output_tokens=20, *, status=200, response_id='resp_1'):
    return ProviderReply(status, {'id': response_id, 'object': 'response', 'status': 'completed',
                                  'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': 'ok'}]}],
                                  'usage': {'input_tokens': input_tokens, 'output_tokens': output_tokens,
                                            'total_tokens': input_tokens + output_tokens}})


class FakeProvider:
    """Answers with the configured reply, or raises the configured error. `before_answer` runs inside the call."""

    def __init__(self):
        self.calls, self.reply, self.error, self.before_answer = [], provider_reply(), None, None

    def respond(self, payload):
        self.calls.append(payload)
        if self.before_answer is not None:
            self.before_answer(payload)
        if self.error is not None:
            raise self.error
        return self.reply


class FakeServiceProbe:
    def __init__(self):
        self.reachable, self.asked = set(), []

    def is_reachable(self, url):
        self.asked.append(url)
        return url in self.reachable


class SequenceIds:
    def __init__(self, prefix='call'):
        self.prefix, self.count = prefix, 0

    def new_id(self):
        self.count += 1
        return f'{self.prefix}-{self.count}'


class World:
    """All fakes wired together. Use cases are built from it by each test module."""

    def __init__(self, effects=None):
        self.journal = Journal()
        self.clock = FakeClock()
        self.registry = InMemoryRegistry()
        self.databases = FakeDatabases(self.journal)
        self.admin = FakeAdmin(self.journal, self.databases)
        self.runner = FakeRunner(self.journal, self.databases, effects)
        self.secrets = InMemorySecrets(self.journal)
        self.generator = SequenceSecrets()
        self.backups = FakeBackups(self.journal, self.databases)
        self.dumps = FakeBackups(self.journal, self.databases, kind=PG_DUMP)
        self.probe = FakeServiceProbe()
        self.manifests, self.catalog, self.tool_pack_catalog = FakeManifests(), FakeCatalog(), FakeToolPacks()
        self.bundles = FakeBundles()
        self.providers = FakeProviders()
        self.leases = InMemoryLeases(self.registry)
        self.runtime = InMemoryRuntimeStore(self.journal)
        self.gateway = InMemoryGatewayAccounts(self.journal)
        self.ledger = InMemoryLedger()
        self.provider, self.ids = FakeProvider(), SequenceIds()
