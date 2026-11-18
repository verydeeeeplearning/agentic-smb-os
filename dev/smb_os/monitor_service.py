"""Watch the stock of the customers' replenishment environments without a person.

One pass asks the customer's Odoo which monitors are switched on for the service account, and looks at each of them once:
the scan, the tasks the scan names, and at most one shared-budget decision (`monitor_worker.scan_once`). The server decides
whether a monitor is due, so a look at a monitor that is not due changes nothing. The service keeps no state of its own: every
fact is in the customer database, so a pass that stops half way is simply continued by the next pass, and the service may be
started again at any time.

The settings file names one tenant ({"assignment": {"tenant_id": "..."}}), the legacy local setup (no assignment), or a whole
cell ({"cell": {...}}): then every tenant `monitor-assignments` of the control plane lists is served, each under its own lease
(the workload `monitors`), so several services split the tenants between them and no tenant is watched twice. A monitor is
looked at at most once per pass, so it is looked at every `--interval` seconds or at its own interval, whichever is longer.

    python monitor_service.py --config <file> [--once] [--interval 10]
"""

import argparse
import json
import logging
from logging.handlers import RotatingFileHandler
import signal
from pathlib import Path

import monitor_worker
import tenant_runtime

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / '.local/smb-os/monitor-service'
WORKLOAD = 'monitors'
ROLES = ('replenishment_worker',)
ADDRESS_MESSAGE = 'Only the isolated local server is supported'
DEFAULT_INTERVAL_SECONDS = 10
_logger = logging.getLogger('smb.inventory.monitor.service')


def watch_tenant(settings, lease):
    """One look at every enabled monitor of the tenant these settings belong to. A lost lease ends the pass."""
    # A store that is down raises here. In cell mode `serve_cell` reports it for this tenant and the next pass tries again; for a single
    # tenant (an `assignment` in the settings) nothing catches it, the process ends and the service manager starts it again.
    monitor_worker.prepare_runtime(settings)
    client = monitor_worker.MonitorClient(settings, _logger)
    portfolio_client = monitor_worker.MonitorPortfolioClient(settings, _logger)
    try:
        listed = client.api('monitors', 'enabled', 'list')['monitors']
    except monitor_worker.SERVER_ERRORS as error:
        code = tenant_runtime.error_code(error)
        client.log('monitor.list_unavailable', code=code)
        return [{'status': 'list_unavailable', 'code': code}]
    outcomes = []
    for item in listed:
        lease.execute('SELECT 1')
        monitor_worker.scan_once(client, item['monitor_ref'], lease, portfolio_client=portfolio_client)
        outcomes.append({'monitor_ref': item['monitor_ref'], 'status': 'watched'})
    return outcomes


def serve(settings, *, roles=ROLES, plane=None, interrupt_on_loss=True):
    """One pass for one tenant, as the only monitor service of that tenant."""
    with tenant_runtime.serving(settings, address_message=ADDRESS_MESSAGE, lock_key='smb-os:' + WORKLOAD, workload=WORKLOAD, roles=roles,
                                plane=plane, interrupt_on_loss=interrupt_on_loss) as served:
        if served is None:
            return {'status': 'already_served', 'monitors': []}
        return {'status': 'served', 'monitors': watch_tenant(served.settings, served.lock)}


def serve_cell(settings, *, plane=None):
    """One pass for every tenant whose package carries replenishment. The pass of a tenant that loses its lease ends at its next monitor."""
    return tenant_runtime.serve_cell(settings, assignments_of=lambda control_plane: control_plane.monitor_assignments.execute(),
                                     serve=serve, empty_outcome={'monitors': []}, plane=plane)


report = tenant_runtime.report


def _stop(number, frame):
    """A stop request ends the service the way an interrupt does, so the lease of the pass in progress is given back."""
    raise SystemExit(0)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--config', default=str(DIRECTORY / 'worker-config.json'))
    parser.add_argument('--once', action='store_true', help='make one pass and stop')
    parser.add_argument('--interval', type=int, default=DEFAULT_INTERVAL_SECONDS, help='seconds between two passes (at least 5)')
    args = parser.parse_args()
    settings = json.loads(Path(args.config).read_text(encoding='utf-8-sig'))
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    _logger.setLevel(logging.INFO)
    _logger.addHandler(RotatingFileHandler(DIRECTORY / 'service.jsonl', maxBytes=1000000, backupCount=3, encoding='utf-8'))
    signal.signal(signal.SIGTERM, _stop)
    tenant_runtime.run_passes(serve_cell if 'cell' in settings else serve, settings, once=args.once, interval=args.interval)


if __name__ == '__main__':
    main()
