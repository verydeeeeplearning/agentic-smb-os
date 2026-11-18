"""Where a worker gets its tenant from.

Legacy local mode (the settings file has no 'assignment'): what the development setup always did. One local Odoo on
127.0.0.1:8069, its keys in the settings file, one shared runtime database with PostgreSQL advisory locks, and the
provider key read from a local file.

Assigned mode (the settings file has {"assignment": {"tenant_id": "..."}}): the SaaS control plane grants a lease for one
workload of one tenant and returns everything the worker needs for it: the tenant's Odoo address, the keys of the roles
the worker asked for, the tenant's private runtime store, and a token for the model gateway. The worker never reads the
provider key. The lease is renewed in the background and checked through the same `execute('SELECT 1')` call the monitor
and studio loops already make on their PostgreSQL lock, so those loops did not have to change. A tenant that is suspended
or deleted makes the next renewal fail, and the worker stops."""

import _thread
import json
import os
import re
import signal
import socket
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LEGACY_URL = 'http://127.0.0.1:8069'
LEGACY_RUNTIME_DSN = 'postgresql://smb_os@127.0.0.1:54329/smb_os_runtime_dev'
DEFAULT_TTL_SECONDS = 60
MIN_INTERVAL_SECONDS = 5  # no service looks again sooner than this after a pass, whatever --interval says
# The settings key under which a role's API key is kept. Any other role follows the convention of ControlClient: <role>_key.
SETTINGS_KEYS = {'control_worker': 'worker_key', 'effect_executor': 'executor_key', 'operations_worker': 'operations_worker_key',
                 'release_executor': 'release_executor_key', 'replenishment_worker': 'replenishment_worker_key'}


def is_assigned(settings) -> bool:
    return isinstance(settings.get('assignment'), dict)


def settings_of(client) -> dict:
    """The settings a client was built from. A client without any (a test stand-in) is the legacy local setup."""
    return getattr(client, 'settings', None) or {}


def address_allowed(settings) -> bool:
    """Legacy: only the isolated local server. Assigned: the control plane decides the address, so only the assignment is checked."""
    if is_assigned(settings):
        return bool(settings['assignment'].get('tenant_id'))
    return settings['url'] == LEGACY_URL


def require_address(settings, message) -> None:
    if not address_allowed(settings):
        raise SystemExit(message)


def runtime_dsn(settings) -> str:
    return settings['runtime_dsn'] if is_assigned(settings) else LEGACY_RUNTIME_DSN


def model_connection(settings, load_legacy_key) -> dict:
    """Keyword arguments for ChatOpenAI that say where the model is and how to sign in."""
    if is_assigned(settings):
        return {'api_key': settings['model_api_key'], 'base_url': settings['model_base_url']}
    return {'api_key': load_legacy_key()}


def default_holder() -> str:
    return re.sub(r'[^A-Za-z0-9_:.@-]', '-', f'{socket.gethostname()}-{os.getpid()}')[:100]


@dataclass
class Served:
    settings: dict
    lock: object | None  # answers execute('SELECT 1') like a PostgreSQL lock connection; None when the worker takes no lock


class _Row:
    def __init__(self, values):
        self._values = values

    def fetchone(self):
        return self._values


class LeaseSession:
    """The ownership of one tenant workload, shaped like the lock connection the loops already use."""

    def __init__(self, plane, grant, ttl_seconds, *, monotonic=time.monotonic, interrupt_on_loss=False):
        from saas.domain.errors import LeaseLostError
        self._lost_error = LeaseLostError
        self._plane, self._grant, self._ttl, self._monotonic = plane, grant, ttl_seconds, monotonic
        self._interrupt_on_loss = interrupt_on_loss
        self._valid_until = monotonic() + ttl_seconds
        self._lost, self._guard, self._stop, self._thread = False, threading.Lock(), threading.Event(), None

    def start_heartbeat(self) -> None:
        self._thread = threading.Thread(target=self._heartbeat, name='lease-heartbeat', daemon=True)
        self._thread.start()

    def _heartbeat(self) -> None:
        while not self._stop.wait(self._ttl / 3):
            self.beat()
            if self._lost:
                return

    def beat(self) -> None:
        """Renew the lease. A refusal means the worker no longer owns the tenant; an error that may pass is tried again."""
        from saas.application.dtos import RenewLeaseRequest
        g = self._grant
        try:
            self._plane.renew_lease.execute(RenewLeaseRequest(g.tenant_id, g.workload, g.holder, g.epoch, self._ttl))
        except self._lost_error:
            self._mark_lost()
        except Exception:  # the control database may be unreachable for a moment; the deadline decides when that is too long
            if self._monotonic() >= self._valid_until:
                self._mark_lost()
        else:
            with self._guard:
                self._valid_until = self._monotonic() + self._ttl

    def _mark_lost(self) -> None:
        with self._guard:
            already, self._lost = self._lost, True
        if not already and self._interrupt_on_loss:
            _thread.interrupt_main()  # a one-shot worker has no loop that checks ownership

    def check(self) -> None:
        if not self._lost and self._monotonic() >= self._valid_until:
            self._mark_lost()
        if self._lost:
            raise self._lost_error(f'tenant {self._grant.tenant_id} is no longer served by this worker')

    def execute(self, sql, params=None) -> _Row:
        if sql.strip().upper() != 'SELECT 1':
            raise ValueError('a lease session only answers the ownership check')
        self.check()
        return _Row((1,))

    def close(self) -> None:
        from saas.application.dtos import ReleaseLeaseRequest
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(2)
        g = self._grant
        try:
            self._plane.release_lease.execute(ReleaseLeaseRequest(g.tenant_id, g.workload, g.holder, g.epoch))
        except Exception:  # giving the lease back is a courtesy: the expiry frees it anyway
            pass


def resolve_localhost_names() -> None:
    """Resolve every *.localhost name to this machine. RFC 6761 allows an application to do that, and a tenant address is
    <tenant>.localhost on a development machine, where the operating system may not know such names. The Host header still
    carries the tenant name, which is how Odoo picks the tenant's database."""
    if getattr(socket.getaddrinfo, 'resolves_localhost_names', False):
        return
    original = socket.getaddrinfo

    def getaddrinfo(host, *args, **kwargs):
        if isinstance(host, str) and host.lower().rstrip('.').endswith('.localhost'):
            host = '127.0.0.1'
        return original(host, *args, **kwargs)

    getaddrinfo.resolves_localhost_names = True
    socket.getaddrinfo = getaddrinfo


# What a settings file may choose about the control plane. Anything that could point secrets or data somewhere else is not on it.
_CONTROL_PLANE_CHOICES = ('control_database', 'pg_host', 'pg_port', 'pg_user', 'gateway_url', 'odoo_url_template', 'cell')


def control_plane_settings(assignment):
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from saas.infrastructure.composition import ControlPlaneSettings
    chosen = assignment.get('control_plane') or {}
    unknown = sorted(set(chosen) - set(_CONTROL_PLANE_CHOICES))
    if unknown:
        raise SystemExit(f'the assignment may not choose {unknown}')
    return ControlPlaneSettings(**chosen)


def _control_plane(settings):
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from saas.infrastructure.composition import ControlPlane
    return ControlPlane(control_plane_settings(settings['assignment']))


def error_text(error) -> str:
    """The text of an error as a service reports it: at most 200 characters, never empty."""
    return str(error)[:200] or type(error).__name__


def error_code(error, fallback='transport_error') -> str:
    """The code a worker logs for a failed call to the server of a tenant. A RuntimeError carries the code the server gave, at
    most 100 characters of it. Any other error is only reported as `fallback`, because its text may name the host."""
    return str(error)[:100] if isinstance(error, RuntimeError) else fallback


def report(result) -> str:
    """The outcome of one pass of a service, as one JSON line."""
    return json.dumps(result, ensure_ascii=False)


def stop_on_terminate() -> None:
    """Let a stop request of the operating system end the process the way an interrupt does, so that the `finally` blocks run and the
    lease of the pass in progress is given back instead of waiting for its time to run out."""
    signal.signal(signal.SIGTERM, lambda number, frame: sys.exit(0))


def run_passes(one_pass, settings, *, once, interval) -> None:
    """Make one pass after the other, print the outcome of each as one line, and wait `interval` seconds (at least
    MIN_INTERVAL_SECONDS) between two passes. With `once` the service stops after the first pass."""
    while True:
        print(report(one_pass(settings)), flush=True)
        if once:
            return
        time.sleep(max(interval, MIN_INTERVAL_SECONDS))


def cell_tenant_settings(settings, tenant_id) -> dict:
    """The settings of one tenant of a cell: what the file shares with every tenant, and the tenant under the control plane
    that the cell chooses."""
    shared = {key: value for key, value in settings.items() if key != 'cell'}
    return {**shared, 'assignment': {'tenant_id': tenant_id, 'control_plane': settings['cell'].get('control_plane') or {}}}


def serve_cell(settings, *, assignments_of, serve, empty_outcome, plane=None) -> dict:
    """One pass of a service for every tenant the control plane lists (`assignments_of(plane)`), each under its own lease.

    A tenant whose pass fails is reported with `empty_outcome`, the outcome fields of a pass that did nothing, and the next
    one is served. A lost lease does not interrupt the process here, because that would end the service for every tenant:
    the pass of that tenant ends at its next step instead."""
    choices = settings['cell'].get('control_plane') or {}
    plane = plane or _control_plane({'assignment': {'control_plane': choices}})
    tenants = []
    for assignment in assignments_of(plane):
        try:
            result = serve(cell_tenant_settings(settings, assignment.tenant_id),
                           roles=tuple(assignment.roles), plane=plane, interrupt_on_loss=False)
        except Exception as error:
            result = {'status': 'error', 'error': error_text(error), **empty_outcome}
        tenants.append({'tenant_id': assignment.tenant_id, **result})
    return {'status': 'served', 'tenants': tenants}


def _resolved(settings, assignment) -> dict:
    from saas.domain.connector import unpack
    merged = {key: value for key, value in settings.items() if key != 'assignment'}
    merged.update(url=assignment.odoo_url, runtime_dsn=assignment.runtime_dsn.reveal(),
                  model_base_url=assignment.gateway_url.rstrip('/') + '/v1', model_api_key=assignment.gateway_token.reveal())
    # The provider credentials of the tenant's connections, by the name each connection carries. They come from the
    # assignment only: whatever the settings file holds under this name is replaced.
    merged['connector_credentials'] = {name: unpack(secret) for name, secret in assignment.connector_credentials.items()}
    for role, key in assignment.service_keys.items():
        merged[SETTINGS_KEYS.get(role, f'{role}_key')] = key.reveal()
    merged['assignment'] = {'tenant_id': assignment.lease.tenant_id, 'workload': assignment.lease.workload,
                            'epoch': assignment.lease.epoch}
    return merged


@contextmanager
def serving(settings, *, address_message, lock_key=None, workload=None, roles=(), plane=None, holder=None,
            ttl_seconds=DEFAULT_TTL_SECONDS, heartbeat=True, interrupt_on_loss=False, monotonic=time.monotonic):
    """Run a block as the worker of one tenant workload. Yields Served, or None when another worker already serves it.

    Legacy mode takes the PostgreSQL advisory lock `lock_key` when one is given. Assigned mode takes the lease of `workload`."""
    require_address(settings, address_message)
    if not is_assigned(settings):
        if lock_key is None:
            yield Served(settings, None)
            return
        import psycopg
        with psycopg.connect(LEGACY_RUNTIME_DSN, autocommit=True, prepare_threshold=0) as lock:
            if not lock.execute('SELECT pg_try_advisory_lock(hashtextextended(%s, 0))', [lock_key]).fetchone()[0]:
                yield None
                return
            yield Served(settings, lock)
        return
    resolve_localhost_names()
    plane = plane or _control_plane(settings)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from saas.application.dtos import AssignWorkerRequest
    from saas.application.errors import LeaseUnavailableError
    try:
        assignment = plane.assign_worker.execute(AssignWorkerRequest(
            settings['assignment']['tenant_id'], workload, holder or default_holder(), ttl_seconds, tuple(roles)))
    except LeaseUnavailableError:
        yield None
        return
    session = LeaseSession(plane, assignment.lease, ttl_seconds, monotonic=monotonic, interrupt_on_loss=interrupt_on_loss)
    if heartbeat:
        session.start_heartbeat()
    try:
        yield Served(_resolved(settings, assignment), session)
    finally:
        session.close()
