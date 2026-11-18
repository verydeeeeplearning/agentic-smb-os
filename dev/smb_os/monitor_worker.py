"""Continuous virtual inventory discovery, using the existing guarded replenishment Agent."""

import argparse
from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import time
from uuid import UUID

from langgraph.checkpoint.postgres import PostgresSaver
import psycopg  # noqa: F401 - the lock errors are psycopg's, and the tests patch monitor_worker.psycopg
import requests

import portfolio_worker
import replenishment_worker as runtime
import tenant_runtime

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / '.local/smb-os/monitor'
SERVER_ERRORS = (RuntimeError, requests.RequestException)  # the server of a tenant refused a call or the call was not delivered
prepared = set()  # the runtime stores whose checkpoint tables this process has made


def prepare_runtime(settings):
    """Make the checkpoint tables of the runtime store that the model runs of this tenant write to.

    LangGraph never makes them by itself, and the private schema of a new tenant starts empty, so without this the first model run
    of a tenant fails. The statements may be repeated, and a store that could not be prepared is tried again at the next look."""
    dsn = tenant_runtime.runtime_dsn(settings)
    if dsn in prepared:
        return
    with PostgresSaver.from_conn_string(dsn) as saver:
        saver.setup()
    prepared.add(dsn)


def save_state(path, state):
    temporary = path.with_suffix('.' + str(os.getpid()) + '.tmp')
    temporary.write_text(json.dumps(state, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


class ServiceLog:
    def __init__(self, settings, logger):
        super().__init__(settings)
        self.logger = logger

    def log(self, event, **values):
        self.logger.info(json.dumps({'instance_ref': self.run_ref, 'event': event, **values}, ensure_ascii=False))


class MonitorClient(ServiceLog, runtime.ReplenishmentClient):
    """Single-product goals: SDK runs go to the replenishment run routes."""


class MonitorPortfolioClient(ServiceLog, portfolio_worker.PortfolioClient):
    """Shared-budget decisions: the same SDK calls must reach the portfolio run routes, so it is a separate client."""


def process_task(client, reference, *, crash_after_apply=False, crash_before_apply=False):
    task = client.api('tasks', reference, 'read')
    authorized = task.get('policy', {}).get('authorized', True)
    if task['active_run']:
        if not authorized and not task['active_run']['effect_receipt']:
            client.log('monitor.task_paused', task_ref=reference)
            return
        if not runtime.recover(client, task['active_run']):
            client.log('monitor.task_usage_or_checkpoint_blocked', task_ref=reference,
                       trace_ref=task['active_run']['run_ref'])
    elif authorized and task['status'] in ('active', 'waiting') and task['ready_for_decision']:
        runtime.execute(client, task, crash_after_apply=crash_after_apply, crash_before_apply=crash_before_apply)


def process_portfolio(client, monitor_ref, portfolio):
    """One bounded step for the shared-budget decision: finish an unfinished one, or start at most one new one."""
    if not portfolio.get('enabled'):
        return
    reference = portfolio.get('active_run_ref')
    if reference:
        run = client.api('portfolio-runs', reference, 'read')
        if run['status'] == 'running':
            if portfolio_worker.recover_portfolio(client, run) is not None:
                return
            budget = run['budget']
            if budget['unresolved_calls'] or budget['calls'] >= budget['max_calls']:
                client.log('monitor.portfolio_recovery_blocked', trace_ref=reference,
                           unresolved_calls=budget['unresolved_calls'], calls=budget['calls'])
                return
            # Nothing was stored and no usage is unclear, so the same run may ask the model once more.
            portfolio_worker.execute_portfolio(client, monitor_ref, run=run)
            return
    if portfolio.get('pending_lines'):
        portfolio_worker.execute_portfolio(client, monitor_ref)


def scan_once(client, reference, lock_connection, *, portfolio_client=None, crash_after_scan=False, crash_after_apply=False,
              crash_before_apply=False):
    """One look at one monitor: the scan, the tasks it names, then at most one shared-budget decision.

    Returns the seconds after which the monitor wants to be looked at again, 5 when the server could not be asked."""
    interval = 5
    try:
        # Losing the PostgreSQL session also loses ownership; stop before another scan.
        lock_connection.execute('SELECT 1')
        monitor = client.api('monitors', reference, 'scan')
        interval = monitor['interval_seconds']
        if not (monitor['enabled'] and monitor['authorized']):
            return interval
        if crash_after_scan and monitor['task_refs']:
            client.log('monitor.intentional_exit_after_discovery_commit', task_refs=monitor['task_refs'])
            os._exit(87)
        for task_ref in monitor['task_refs']:
            lock_connection.execute('SELECT 1')
            try:
                process_task(client, task_ref, crash_after_apply=crash_after_apply, crash_before_apply=crash_before_apply)
            except SERVER_ERRORS as error:
                client.log('monitor.task_blocked', task_ref=task_ref, code=tenant_runtime.error_code(error))
        if portfolio_client is not None and monitor.get('portfolio', {}).get('enabled'):
            lock_connection.execute('SELECT 1')
            try:
                process_portfolio(portfolio_client, reference, monitor['portfolio'])
            except SERVER_ERRORS as error:
                client.log('monitor.portfolio_blocked', code=tenant_runtime.error_code(error))
    except SERVER_ERRORS as error:
        client.log('monitor.scan_unavailable', code=tenant_runtime.error_code(error))
    return interval


def run_monitor(client, reference, lock_connection, *, portfolio_client=None, max_seconds=None, crash_after_scan=False,
                crash_after_apply=False, crash_before_apply=False):
    started = time.monotonic()
    while True:
        if max_seconds is not None and time.monotonic() - started >= max_seconds:
            return
        interval = scan_once(client, reference, lock_connection, portfolio_client=portfolio_client, crash_after_scan=crash_after_scan,
                             crash_after_apply=crash_after_apply, crash_before_apply=crash_before_apply)
        if max_seconds is not None and time.monotonic() - started >= max_seconds:
            return
        time.sleep(interval if max_seconds is None else min(interval, max(0, max_seconds - (time.monotonic() - started))))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--monitor', required=True, type=lambda value: str(UUID(value)))
    parser.add_argument('--max-seconds', type=int, help='Optional evaluation duration; the normal service runs until stopped.')
    parser.add_argument('--config', type=Path, help='Worker settings file; defaults to the shared monitor worker-config.json.')
    faults = parser.add_mutually_exclusive_group()
    faults.add_argument('--crash-after-scan', action='store_true')
    faults.add_argument('--crash-after-apply', action='store_true')
    faults.add_argument('--crash-before-apply', action='store_true')
    args = parser.parse_args()
    if args.max_seconds is not None and args.max_seconds < 1:
        raise SystemExit('Evaluation duration must be positive')
    settings = json.loads((args.config or DIRECTORY / 'worker-config.json').read_text(encoding='utf-8'))
    with tenant_runtime.serving(settings, address_message='Only the isolated local virtual company is supported',
                                lock_key='smb.inventory.monitor:' + args.monitor, workload='monitor:' + args.monitor,
                                roles=('replenishment_worker',)) as served:
        os.environ['LANGSMITH_TRACING'] = 'false'
        os.environ['LANGCHAIN_TRACING_V2'] = 'false'
        DIRECTORY.mkdir(parents=True, exist_ok=True)
        logger = logging.getLogger('smb.inventory.monitor')
        logger.setLevel(logging.INFO)
        logger.addHandler(RotatingFileHandler(DIRECTORY / ('service-' + args.monitor + '.jsonl'),
            maxBytes=1000000, backupCount=3, encoding='utf-8'))
        settings = served.settings if served is not None else settings
        client = MonitorClient(settings, logger)
        portfolio_client = MonitorPortfolioClient(settings, logger)
        if served is None:
            client.log('monitor.already_running', monitor_ref=args.monitor)
            print(json.dumps({'status': 'already_running', 'monitor_ref': args.monitor}), flush=True)
            return
        prepare_runtime(settings)
        state = {'status': 'running', 'pid': os.getpid(), 'monitor_ref': args.monitor, 'instance_ref': client.run_ref,
                 'started_at': datetime.now(timezone.utc).isoformat()}
        state_path = DIRECTORY / ('service-' + args.monitor + '.json')
        save_state(state_path, state)
        client.log('monitor.started', **state)
        print(json.dumps(state), flush=True)
        try:
            run_monitor(client, args.monitor, served.lock, portfolio_client=portfolio_client, max_seconds=args.max_seconds,
                        crash_after_scan=args.crash_after_scan, crash_after_apply=args.crash_after_apply,
                        crash_before_apply=args.crash_before_apply)
        finally:
            state.update(status='stopped', stopped_at=datetime.now(timezone.utc).isoformat())
            save_state(state_path, state)
            client.log('monitor.stopped', monitor_ref=args.monitor)


if __name__ == '__main__':
    main()
