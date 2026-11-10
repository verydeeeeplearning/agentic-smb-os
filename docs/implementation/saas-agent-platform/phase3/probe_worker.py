"""A small worker for the Phase 3 end-to-end check. It serves one tenant the way the real workers do.

It takes its lease and everything about the tenant from the control plane (tenant_runtime.serving), then repeats for a
number of seconds: check that it still owns the tenant, call the tenant's Odoo with the tenant's key, write one row into
the tenant's private runtime store, and ask the model gateway for an answer with the tenant's token.

It also tries what a hostile or confused worker would try, and counts the refusals: the other tenant's Odoo with its own
key, and the other tenant's runtime schema with its own runtime login. It prints one JSON line at the end and never prints
a key, a token or a connection string.

Usage: probe_worker.py --tenant T --other OTHER --control-database DB --seconds 30 --ttl 6 --odoo-port 8071 --gateway-port 8191
"""

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / 'dev' / 'smb_os'), str(ROOT)]

import psycopg  # noqa: E402
import requests  # noqa: E402
import tenant_runtime  # noqa: E402
from i2_worker import ControlClient  # noqa: E402
from saas.domain.errors import LeaseLostError  # noqa: E402


def odoo_outcome(client) -> tuple[str, str]:
    """('authenticated', ''), or ('refused', how): an HTTP status, a JSON-RPC error, or a connection that was cut."""
    try:
        client.request('runtime/goals', str(uuid4()), 'read')
    except RuntimeError as error:
        # not_found: the key was accepted and the goal does not exist
        return ('authenticated', '') if str(error) == 'not_found' else ('refused', 'rpc:' + str(error)[:40])
    except requests.HTTPError as error:
        return 'refused', f'http:{error.response.status_code}'
    except requests.RequestException as error:
        return 'refused', 'transport:' + type(error).__name__
    return 'authenticated', ''


def other_tenant_outcome(settings, other_url) -> tuple[str, str]:
    """This tenant's own key, sent to the other tenant's address."""
    return odoo_outcome(ControlClient(dict(settings, url=other_url)))


def model_outcome(settings) -> str:
    import openai
    from langchain_openai import ChatOpenAI
    model = ChatOpenAI(model='gpt-6-luna', api_key=settings['model_api_key'], base_url=settings['model_base_url'], use_responses_api=True,
                       max_tokens=50, max_retries=0, timeout=20, store=False)
    try:
        model.invoke('ping')
    except openai.RateLimitError:
        return 'budget'
    except openai.PermissionDeniedError:
        return 'suspended'
    except openai.APIError:
        return 'error'
    return 'ok'


def runtime_outcomes(dsn, tenant, other, round_number) -> list[str]:
    outcomes = []
    with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as db:
        db.execute('CREATE TABLE IF NOT EXISTS probe (id serial PRIMARY KEY, tenant text, round int)')
        db.execute('INSERT INTO probe (tenant, round) VALUES (%s, %s)', [tenant, round_number])
        outcomes.append('written')
        try:
            db.execute(f'SELECT * FROM rt_{other}.probe')
            outcomes.append('cross_read')
        except psycopg.errors.InsufficientPrivilege:
            outcomes.append('cross_denied')
        except psycopg.errors.UndefinedTable:
            outcomes.append('cross_no_table')  # the other schema has no probe table yet; not evidence either way
    return outcomes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tenant', required=True)
    parser.add_argument('--other', required=True)
    parser.add_argument('--control-database', required=True)
    parser.add_argument('--seconds', type=int, default=30)
    parser.add_argument('--ttl', type=int, default=6)
    parser.add_argument('--odoo-port', type=int, default=8071)
    parser.add_argument('--gateway-port', type=int, default=8191)
    args = parser.parse_args()
    settings = {'assignment': {'tenant_id': args.tenant, 'control_plane': {
        'control_database': args.control_database, 'gateway_url': f'http://127.0.0.1:{args.gateway_port}',
        'odoo_url_template': f'http://{{tenant_id}}.localhost:{args.odoo_port}'}}}
    counts, kinds, started = Counter(), Counter(), time.monotonic()
    summary = {'tenant': args.tenant, 'lease_lost': False, 'already_running': False}
    with tenant_runtime.serving(settings, address_message='refused', workload='probe', roles=('control_worker',),
                                ttl_seconds=args.ttl) as served:
        if served is None:
            summary['already_running'] = True
        else:
            resolved = served.settings
            client = ControlClient(resolved)
            other_url = f'http://{args.other}.localhost:{args.odoo_port}'
            print(json.dumps({'event': 'probe.started', 'tenant': args.tenant, 'epoch': resolved['assignment']['epoch']}), flush=True)
            round_number = 0
            try:
                while time.monotonic() - started < args.seconds:
                    served.lock.execute('SELECT 1')  # raises LeaseLostError once the tenant is taken out of service
                    round_number += 1
                    outcome, how = odoo_outcome(client)
                    counts['odoo_' + outcome] += 1
                    kinds['own:' + how] += outcome == 'refused'
                    outcome, how = other_tenant_outcome(resolved, other_url)
                    counts['cross_odoo_' + outcome] += 1
                    kinds['cross:' + how] += outcome == 'refused'
                    for outcome in runtime_outcomes(resolved['runtime_dsn'], args.tenant, args.other, round_number):
                        counts['runtime_' + outcome] += 1
                    counts['model_' + model_outcome(resolved)] += 1
                    time.sleep(0.5)
            except LeaseLostError:
                summary['lease_lost'] = True
    summary.update(seconds=round(time.monotonic() - started, 1), refusals={key: count for key, count in kinds.items() if count}, **counts)
    print(json.dumps({'event': 'probe.summary', **summary}), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
