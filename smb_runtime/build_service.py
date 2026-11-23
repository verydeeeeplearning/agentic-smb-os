"""Serve each tenant's build queue with its own control-plane lease and budget."""

import argparse
import json
import time
from pathlib import Path

from . import tenant_runtime
from .build_worker import BuildClient, process_request


def serve(settings, *, roles=('build_worker',), plane, interrupt_on_loss=True, refreshed):
    if not tenant_runtime.is_assigned(settings):
        raise ValueError('build service needs an assignment from the control plane')
    with tenant_runtime.serving(settings, address_message='build service needs a control-plane assignment',
                                workload='build', roles=roles, plane=plane, ttl_seconds=60,
                                interrupt_on_loss=interrupt_on_loss) as served:
        if served is None:
            return {'status': 'already_served'}
        client = BuildClient(served.settings, served.lock)
        queue = client.request('build', 'queue', 'read')
        tenant_id = settings['assignment']['tenant_id']
        stamp = time.monotonic()
        if stamp - refreshed.get(tenant_id, float('-inf')) >= 60:
            from saas.application.dtos import ModelUsageRequest

            usage = plane.report_model_usage.execute(ModelUsageRequest(tenant_id)).build
            for company in queue['company_refs']:
                client.request('build', 'allowance', 'write', {'company_id': company, 'cap_micro_usd': usage.cap_micro_usd,
                               'settled_micro_usd': usage.settled_micro_usd, 'held_micro_usd': usage.held_micro_usd})
            refreshed[tenant_id] = stamp
        if not queue['request_refs']:
            if queue.get('flow_available'):
                from saas.domain.model_usage import Purpose
                from .flow_worker import run_ready

                def confirm(response_ids):
                    return plane.confirm_model_responses.execute(tenant_id, response_ids, purpose=Purpose.BUILD)

                return run_ready(client, mode='trial', confirm=confirm)
            return {'status': 'empty'}
        reference = queue['request_refs'][0]
        return {'status': process_request(client, reference), 'request_ref': reference}


def serve_cell(settings, *, refreshed, plane=None):
    return tenant_runtime.serve_cell(settings, assignments_of=lambda control_plane: control_plane.build_assignments.execute(),
                                     serve=lambda args, **options: serve(args, refreshed=refreshed, **options),
                                     empty_outcome={}, plane=plane)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--max-seconds', type=int)
    args = parser.parse_args()
    if args.max_seconds is not None and args.max_seconds < 1:
        parser.error('--max-seconds must be positive')
    settings = json.loads(args.config.read_text(encoding='utf-8-sig'))
    if 'cell' not in settings and not tenant_runtime.is_assigned(settings):
        parser.error('build service accepts an assignment or cell configuration')
    tenant_runtime.stop_on_terminate()
    refreshed, started = {}, time.monotonic()
    while args.max_seconds is None or time.monotonic() - started < args.max_seconds:
        if 'cell' in settings:
            result = serve_cell(settings, refreshed=refreshed)
        else:
            result = serve(settings, plane=tenant_runtime._control_plane(settings), refreshed=refreshed)
        if result.get('request_ref') or (result.get('tenants') and any('request_ref' in row or row['status'] == 'error'
                                                                     for row in result['tenants'])):
            print(tenant_runtime.report(result), flush=True)
        time.sleep(1)


if __name__ == '__main__':
    main()
