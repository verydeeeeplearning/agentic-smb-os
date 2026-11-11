"""Run the delivered workflows of a customer at their times, and collect the running business day, without a person.

One pass first collects the running business day of every connection whose slot is due: the server names the slot and
the window, the service reads the provider once and posts what it read. Then it asks the customer's Odoo which schedule
is due, and for every due target does what the schedule says: prepare (for a POS daily close: collect that business day,
turn it into sales and reconcile it), start the run and execute it. The server decides what is due, how often a target
is tried and which run belongs to it; the service keeps no state of its own, so a pass that stops half way is simply
continued by the next pass.

The settings file names one tenant ({"assignment": {"tenant_id": "..."}}), the legacy local setup (no assignment), or a
whole cell ({"cell": {...}}): then every tenant the control plane lists is served, each under its own lease.

Each connection is read through the adapter of its provider (pos_adapters.py). The credentials of a connection come with
the assignment of the control plane, under the name the connection carries; a settings file that names a tenant or a
cell never holds them (what it says under that key is replaced). Only the legacy local setup, which has no control
plane, reads them from its file. A connection of a controlled mock store may name the mock reference instead, and
"mock_providers" in the settings file says where each mock listens ({"toss_place": {"port": 18877}}). A real store is
still refused by the server.

`--collect-day` is the operator's one collection of a whole business day of one connection, for example the first
collection before a delivery: python schedule_service.py --config <file> [--tenant <id>] --connection <ref> --collect-day YYYY-MM-DD
"""

import argparse
import json
import os
import time
from pathlib import Path

import tenant_runtime

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / '.local/smb-os/schedules'
WORKLOAD = 'pack-schedules'
ROLES = ('control_worker', 'operations_worker')
COLLECT_ROLES = ('operations_worker',)
COLLECT_KEY = tenant_runtime.SETTINGS_KEYS['operations_worker']
MOCK_CREDENTIAL_REF = 'local:mock-contract'
CONTROL_PREFIX = 'control:'
READY = ('matched', 'needs_review')  # the day was collected completely and reconciled; a difference is the Agent's to report
ADDRESS_MESSAGE = 'Only the isolated local server is supported'


def _error_text(error):
    """The text of an error as it is reported: at most 200 characters, never empty."""
    return str(error)[:200] or type(error).__name__


class Preparations:
    """What has to happen before a run starts, by the name the schedule carries. Returns the outcome of the preparation."""

    def __init__(self, collectors):
        self._collectors = dict(collectors)

    def __call__(self, item):
        collect = self._collectors.get(item['prepare'])
        if collect is None:
            raise ValueError('preparation_unsupported')
        return collect(item['subject']['connection_ref'], item['target'])['outcome']


def _published_mock_keys(provider):
    """The keys a controlled mock of the provider accepts, when it publishes any."""
    if provider == 'toss_place':
        from mock_toss_place import ACCESS_KEY, SECRET_KEY
        return {'access_key': ACCESS_KEY, 'secret_key': SECRET_KEY}
    return None


def _default_mock(provider):
    if provider == 'toss_place':
        import sync_pos_sales
        return {'port': sync_pos_sales.MOCK_PORT}
    return None


class Sources:
    """The provider adapter of each connection, built once per pass from what the server says about the connection."""

    def __init__(self, sales, settings, raw_directory, *, build=None):
        self._sales, self._settings, self._raw, self._build, self._built = sales, settings, raw_directory, build, {}

    def of(self, connection_ref):
        if connection_ref not in self._built:
            self._built[connection_ref] = self._new(self._sales.pos(connection_ref, 'read'))
        return self._built[connection_ref]

    def _credentials(self, summary):
        reference, mode = summary.get('credential_ref'), summary['source_mode']
        if reference == MOCK_CREDENTIAL_REF:
            found = _published_mock_keys(summary['provider']) if mode == 'mock_contract' else None
        elif isinstance(reference, str) and reference.startswith(CONTROL_PREFIX):
            found = (self._settings.get('connector_credentials') or {}).get(reference[len(CONTROL_PREFIX):])
        else:
            raise ValueError('credential_ref_unsupported')
        if not found:
            raise ValueError('connector_credentials_missing')  # the worker was not given them; no value is ever in a message
        return found

    def _new(self, summary):
        build = self._build
        if build is None:
            import pos_adapters
            build = pos_adapters.build
        provider, mode = summary['provider'], summary['source_mode']
        credentials = self._credentials(summary)
        mock = None
        if mode == 'mock_contract':  # only a controlled copy is ever told where a mock listens
            mock = (self._settings.get('mock_providers') or {}).get(provider) or _default_mock(provider)
        return build(provider, mode=mode, merchant_ref=summary['merchant_ref'], credentials=credentials, raw_directory=self._raw, mock=mock)

    def close(self):
        for source in self._built.values():
            source.close()
        self._built.clear()


def run_collections(sales, collect, *, lease=None):
    """One pass over the connections whose running business day is due. Each claims the slot the server names and reads
    what the server says; a slot is attempted once, whatever comes of it. A connection that fails is reported and the
    next one still runs; a lost lease ends the pass."""
    outcomes = []
    for item in sales.pos('due', 'list')['due']:
        if lease is not None:
            lease.execute('SELECT 1')
        reference, slot = item['connection_ref'], item['slot']
        outcome = {'connection_ref': reference, 'provider': item['provider'], 'slot': slot, 'window': None}
        try:
            begun = sales.pos(reference, 'collect_begin', {'slot': slot}, f'collect:{reference}:{slot}')
            outcome['window'] = begun['window']
            result = collect(reference, begun['window'], begun['collect_catalog'])
            outcome['status'] = result['outcome']
            if 'provider_error' in result:
                outcome['provider_error'] = result['provider_error']
        except Exception as error:
            outcome.update(status='error', error=_error_text(error))
        sales.log('collection.slot', **outcome)
        outcomes.append(outcome)
    return outcomes


def _run_target(control, item, prepare, execute):
    """One due target. Returns the fields of its outcome that are known when it ends."""
    run_ref = item['run_ref']
    if run_ref is None:
        prepared = None
        if item['prepare']:
            prepared = prepare(item)
            if prepared not in READY:
                return {'status': 'waiting', 'prepare': prepared}  # nothing is started; the target stays due
        key = f"{item['schedule_ref']}:{item['target']}:{item['attempt']}"
        run_ref = control.request('schedules', item['schedule_ref'], 'start', {'target': item['target']}, key)['run_ref']
        started = {'run_ref': run_ref, 'prepare': prepared}
    else:
        started = {}  # a run that has not ended is continued: its day was prepared before it was started
    return {**started, 'status': execute(run_ref)['status']}


def run_due(control, *, prepare, execute, lease=None):
    """One pass over what is due. A target that fails is reported and the next one still runs; a lost lease ends the pass."""
    outcomes = []
    for item in control.request('schedules', 'due', 'list')['due']:
        if lease is not None:
            lease.execute('SELECT 1')
        outcome = {'schedule_ref': item['schedule_ref'], 'workflow': item['workflow'], 'target': item['target'],
                   'attempt': item['attempt'], 'run_ref': item['run_ref'], 'prepare': None}
        try:
            outcome.update(_run_target(control, item, prepare, execute))
        except Exception as error:
            outcome.update(status='error', error=_error_text(error))
        control.log('schedule.target', **outcome)
        outcomes.append(outcome)
    return outcomes


def _collecting(settings):
    """The POS sales client of the tenant and the adapters of its connections. Only a worker that holds the collecting key."""
    import sync_pos_sales
    tenant = settings['assignment']['tenant_id'] if tenant_runtime.is_assigned(settings) else 'local'
    sales = sync_pos_sales.PosSalesClient(settings)
    return sales, Sources(sales, settings, DIRECTORY / 'raw' / tenant)


def collect_tenant(settings, lease):
    """One pass over the running business day of the tenant these settings belong to."""
    if not settings.get(COLLECT_KEY):
        return []
    import sync_pos_sales
    sales, sources = _collecting(settings)
    try:
        return run_collections(sales, lambda connection_ref, window, catalog: sync_pos_sales.sync_window(
            sales, sources.of(connection_ref), connection_ref, window, catalog=catalog), lease=lease)
    finally:
        sources.close()


def day_of_tenant(settings, connection_ref, business_date):
    """One whole business day of one connection: collected, turned into sales and reconciled. What the operator needs to know of it."""
    import sync_pos_sales
    sales, sources = _collecting(settings)
    try:
        result = sync_pos_sales.sync_day(sales, sources.of(connection_ref), connection_ref, business_date)
    finally:
        sources.close()
    summary = {name: result[name] for name in ('connection_ref', 'business_date', 'window', 'outcome', 'provider_error') if name in result}
    for part in ('catalog', 'orders'):
        if part in result:
            summary[part] = {name: result[part].get(name) for name in ('sync_ref', 'status', 'complete')}
    if 'projection' in result:
        summary['projection'] = {'projected': len(result['projection']['projected']), 'failed': len(result['projection']['failed']),
                                 'remaining_ready': result['projection']['remaining_ready']}
    if 'reconciliation' in result:
        summary['reconciliation'] = {name: result['reconciliation'].get(name) for name in ('reconcile_ref', 'is_match', 'difference_codes')}
    return summary


def run_tenant(settings, lease):
    """One pass over the due schedules of the tenant these settings belong to, with the real collection and the real pack worker."""
    os.environ['LANGSMITH_TRACING'] = 'false'
    os.environ['LANGCHAIN_TRACING_V2'] = 'false'
    from langgraph.checkpoint.postgres import PostgresSaver
    from langsmith import tracing_context

    import pack_worker
    import sync_pos_sales

    control = pack_worker.ControlClient(settings)
    collectors, sources = {}, None
    if settings.get(COLLECT_KEY):
        sales, sources = _collecting(settings)
        collectors['pos_sales_day'] = lambda connection_ref, day: sync_pos_sales.sync_day(sales, sources.of(connection_ref), connection_ref, day)
    try:
        with PostgresSaver.from_conn_string(tenant_runtime.runtime_dsn(settings)) as saver, tracing_context(enabled=False):
            saver.setup()
            return run_due(control, prepare=Preparations(collectors), execute=lambda run_ref: pack_worker.execute_run(control, run_ref, saver=saver),
                           lease=lease)
    finally:
        if sources is not None:
            sources.close()


def serve(settings, *, roles=ROLES, plane=None, interrupt_on_loss=True):
    """One pass for one tenant, as the only schedule service of that tenant: the running day first, then the due schedules."""
    with tenant_runtime.serving(settings, address_message=ADDRESS_MESSAGE, lock_key='smb-os:' + WORKLOAD, workload=WORKLOAD, roles=roles,
                                plane=plane, interrupt_on_loss=interrupt_on_loss) as served:
        if served is None:
            return {'status': 'already_served', 'collections': [], 'outcomes': []}
        try:
            collections = collect_tenant(served.settings, served.lock)
        except Exception as error:  # the due schedules still run; a lost lease is found again at their first target
            collections = [{'status': 'error', 'error': _error_text(error)}]
        return {'status': 'served', 'collections': collections, 'outcomes': run_tenant(served.settings, served.lock)}


def collect_day(settings, connection_ref, business_date, *, plane=None):
    """The operator's collection of one whole business day of one connection. It takes the lease of the schedule
    workload, so it never runs beside a pass of the service, and asks for the collecting role only."""
    with tenant_runtime.serving(settings, address_message=ADDRESS_MESSAGE, lock_key='smb-os:' + WORKLOAD, workload=WORKLOAD,
                                roles=COLLECT_ROLES, plane=plane, interrupt_on_loss=True) as served:
        if served is None:
            return {'status': 'already_served'}
        return {'status': 'served', 'collection': day_of_tenant(served.settings, connection_ref, business_date)}


def settings_for_tenant(settings, tenant_id):
    """The settings of one tenant. A cell file needs the tenant named; any other file serves the tenant it is written for."""
    if 'cell' in settings:
        if not tenant_id:
            raise SystemExit('a cell settings file needs --tenant')
        shared = {key: value for key, value in settings.items() if key != 'cell'}
        return {**shared, 'assignment': {'tenant_id': tenant_id, 'control_plane': settings['cell'].get('control_plane') or {}}}
    if tenant_id and (settings.get('assignment') or {}).get('tenant_id') != tenant_id:
        raise SystemExit('the settings file does not belong to that tenant')
    return settings


def serve_cell(settings, *, plane=None):
    """One pass for every tenant whose package delivers a workflow. A tenant that fails is reported and the next one is served.

    A lost lease does not interrupt the process here, because that would end the service for every tenant: the pass of
    that tenant ends at its next target instead."""
    cell = settings['cell']
    choices = cell.get('control_plane') or {}
    plane = plane or tenant_runtime._control_plane({'assignment': {'control_plane': choices}})
    shared = {key: value for key, value in settings.items() if key != 'cell'}
    tenants = []
    for assignment in plane.schedule_assignments.execute():
        try:
            result = serve({**shared, 'assignment': {'tenant_id': assignment.tenant_id, 'control_plane': choices}},
                           roles=tuple(assignment.roles), plane=plane, interrupt_on_loss=False)
        except Exception as error:
            result = {'status': 'error', 'error': _error_text(error), 'outcomes': []}
        tenants.append({'tenant_id': assignment.tenant_id, **result})
    return {'status': 'served', 'tenants': tenants}


def report(result):
    return json.dumps(result, ensure_ascii=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', default=str(DIRECTORY / 'worker-config.json'))
    parser.add_argument('--once', action='store_true', help='make one pass and stop')
    parser.add_argument('--interval', type=int, default=60, help='seconds between two passes')
    parser.add_argument('--collect-day', help='collect this whole business day (YYYY-MM-DD) of --connection once and stop')
    parser.add_argument('--connection', help='the connection --collect-day reads, as connector-register printed it')
    parser.add_argument('--tenant', help='the tenant of --collect-day, when the settings file names a cell')
    args = parser.parse_args()
    settings = json.loads(Path(args.config).read_text(encoding='utf-8-sig'))
    if args.collect_day:
        if not args.connection:
            raise SystemExit('--collect-day needs --connection')
        result = collect_day(settings_for_tenant(settings, args.tenant), args.connection, args.collect_day)
        print(report(result), flush=True)
        raise SystemExit(0 if result.get('collection', {}).get('outcome') in READY else 2)
    one_pass = serve_cell if 'cell' in settings else serve
    while True:
        print(report(one_pass(settings)), flush=True)
        if args.once:
            return
        time.sleep(max(args.interval, 5))


if __name__ == '__main__':
    main()
