"""Local Studio queue consumer; browser test requests reuse durable native inventory Tasks."""

import argparse
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import time

import requests

from . import tenant_runtime
from .authoring_worker import AuthoringClient, execute_request
from .monitor_worker import MonitorClient, process_task, save_state

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / '.local/smb-os/studio'


def process_authoring(client, log):
    try:
        queue = client.request('authoring', 'queue', 'read')
    except (RuntimeError, requests.RequestException) as error:
        log('studio.authoring_queue_unavailable', code=str(error)[:100] if isinstance(error, RuntimeError) else 'transport_error')
        return
    for reference in queue['request_refs']:
        client.lease = None
        try:
            execute_request(client, reference)
        except (RuntimeError, requests.RequestException) as error:
            log('studio.authoring_blocked', request_ref=reference,
                code=str(error)[:100] if isinstance(error, RuntimeError) else 'transport_error')
        # Skip ineligible requests, but give inventory its turn after one request acquired a lease.
        if client.lease is not None:
            return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--max-seconds', type=int)
    parser.add_argument('--crash-after-apply', action='store_true')
    args = parser.parse_args()
    if args.max_seconds is not None and args.max_seconds < 1:
        raise SystemExit('Evaluation duration must be positive')
    settings = json.loads((DIRECTORY / 'worker-config.json').read_text(encoding='utf-8'))
    with tenant_runtime.serving(settings, address_message='Studio worker is restricted to the isolated local server',
                                lock_key='smb.inventory.studio:' + str(settings.get('worker_uid')), workload='studio',
                                roles=('replenishment_worker',)) as served:
        os.environ['LANGSMITH_TRACING'] = 'false'
        os.environ['LANGCHAIN_TRACING_V2'] = 'false'
        DIRECTORY.mkdir(parents=True, exist_ok=True)
        logger = logging.getLogger('smb.studio.worker')
        logger.setLevel(logging.INFO)
        logger.addHandler(RotatingFileHandler(DIRECTORY / 'service.jsonl', maxBytes=1000000, backupCount=3, encoding='utf-8'))
        if served is None:
            print(json.dumps({'status': 'already_running'}), flush=True)
            return
        settings, lock = served.settings, served.lock
        client = MonitorClient(settings, logger)
        author = AuthoringClient(dict(settings, worker_key=settings['replenishment_worker_key']), namespace_prefix='replenishment/')
        author.log = client.log
        state = {'status': 'running', 'pid': os.getpid(), 'instance_ref': client.run_ref, 'worker_uid': settings.get('worker_uid')}
        save_state(DIRECTORY / 'service.json', state)
        print(json.dumps(state), flush=True)
        started = time.monotonic()
        try:
            while args.max_seconds is None or time.monotonic() - started < args.max_seconds:
                lock.execute('SELECT 1')
                process_authoring(author, client.log)
                try:
                    queue = client.api('studio', 'queue', 'read')
                    for reference in queue['task_refs']:
                        lock.execute('SELECT 1')
                        try:
                            process_task(client, reference, crash_after_apply=args.crash_after_apply)
                        except (RuntimeError, requests.RequestException) as error:
                            client.log('studio.task_blocked', task_ref=reference,
                                code=str(error)[:100] if isinstance(error, RuntimeError) else 'transport_error')
                except (RuntimeError, requests.RequestException) as error:
                    client.log('studio.queue_unavailable', code=str(error)[:100] if isinstance(error, RuntimeError) else 'transport_error')
                time.sleep(1)
        finally:
            state['status'] = 'stopped'
            save_state(DIRECTORY / 'service.json', state)


if __name__ == '__main__':
    main()
