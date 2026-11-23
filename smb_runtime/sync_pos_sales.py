"""Bring provider POS orders into Odoo sales: one whole business day, or one window of the running day.

For one connection the worker collects the catalog and the orders from the provider, posts them to the POS sales routes
and asks the server to turn the ready orders into sales orders. A whole business day is also reconciled; a window of the
running day is not, because the day is not over. Every decision is the server's: the worker maps nothing, creates no
document and compares nothing itself. The provider is read through the adapter the caller hands in, so the same steps
serve every provider that speaks the common contract.
"""

import argparse
from datetime import date, datetime, time, timedelta, timezone
import json
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .control_client import ControlClient
from .toss_place import MOCK_ACCESS_KEY as ACCESS_KEY, MOCK_MERCHANT_REF as MERCHANT_REF, MOCK_SECRET_KEY as SECRET_KEY
from .pos_contract import ProviderError
from .toss_place import TossPlaceClient

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / '.local/smb-os/pos-sales'
MOCK_PORT = 18877


class PosSalesClient(ControlClient):
    """The service account of a store: POS sales routes, and the failure report of the provider connection."""

    def pos(self, reference, command, body=None, key=None):
        return self.request('pos_sales/connections', reference, command, body, key, 'operations_worker')

    def ops(self, kind, reference, action, body=None, key=None):
        return self.request('operations/' + kind, reference, action, body, key, 'operations_worker')


def day_window(business_date, zone_name):
    """The start and the end of one business day in the store timezone, as UTC texts the provider client accepts."""
    try:
        day, zone = date.fromisoformat(business_date), ZoneInfo(zone_name)
    except (TypeError, ZoneInfoNotFoundError) as error:
        raise ValueError('invalid_business_day') from error
    if day.isoformat() != business_date:
        raise ValueError('invalid_business_day')

    def midnight(value):
        return datetime.combine(value, time.min, zone).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    return midnight(day), midnight(day + timedelta(days=1))


def _collect(service, source, connection_ref, window, result, *, catalog, page_size, project_limit, max_rounds):
    """Read the provider, post what was read and have the ready orders turned into sales. Fills `result` and returns
    None when the orders are in Odoo completely; otherwise the outcome that ends the collection.

    `window` is {'from', 'to'} or None (no orders are read); the catalog is read when `catalog` is true."""
    try:
        items = source.collect_catalog(page_size=page_size) if catalog else None
        orders = source.collect_orders(window['from'], window['to'], page_size=page_size) if window else None
    except ProviderError as error:
        result['provider_error'] = error.payload()
        failure = 'authentication_failed' if error.status in (401, 403) else 'transport_failed'
        result['failure'] = service.ops('connections', connection_ref, 'failure', {'code': failure})
        return 'failed'
    if items is not None:
        result['catalog'] = service.pos(connection_ref, 'ingest_catalog', {'envelope': items}, items['catalog_ref'])
    if orders is None:
        return 'nothing_to_read' if items is None else None
    result['orders'] = service.pos(connection_ref, 'ingest_orders', {'envelope': orders}, orders['sync_ref'])
    if not result['orders']['complete']:
        # The server recorded the collection and alerted the owner. Orders of a partial window are not turned into sales.
        return 'incomplete'
    projected = []
    for _round in range(max_rounds):
        batch = service.pos(connection_ref, 'project', {'limit': project_limit})
        projected += batch['projected']
        if not batch['projected'] or not batch['remaining_ready']:
            break
    result['projection'] = {'projected': projected, 'failed': batch['failed'], 'remaining_ready': batch['remaining_ready']}
    return None


def sync_day(service, source, connection_ref, business_date, *, page_size=100, project_limit=50, max_rounds=20):
    """Collect, post, project and reconcile one business day. Returns what happened; `outcome` is one of
    matched, needs_review, incomplete or failed."""
    summary = service.pos(connection_ref, 'read')
    if summary['source_mode'] != source.mode:
        raise ValueError('source_mode_mismatch')
    start, end = day_window(business_date, summary['timezone'])
    result = {'connection_ref': connection_ref, 'business_date': business_date, 'window': {'from': start, 'to': end}}
    ended = _collect(service, source, connection_ref, result['window'], result, catalog=True, page_size=page_size,
                     project_limit=project_limit, max_rounds=max_rounds)
    if ended:
        result['outcome'] = ended
        return result
    result['reconciliation'] = service.pos(connection_ref, 'reconcile', {'business_date': business_date})
    result['outcome'] = 'matched' if result['reconciliation']['is_match'] else 'needs_review'
    return result


def sync_window(service, source, connection_ref, window, *, catalog, page_size=100, project_limit=50, max_rounds=20):
    """Collect, post and project one window of the running business day, as the server named it when the slot was
    claimed. Returns what happened; `outcome` is one of collected, nothing_to_read, incomplete or failed.

    A window that failed or stayed incomplete is not read again here: the next slot starts where the complete
    collections of the day end, so it reads the same orders again."""
    result = {'connection_ref': connection_ref, 'window': window}
    result['outcome'] = _collect(service, source, connection_ref, window, result, catalog=catalog, page_size=page_size,
                                 project_limit=project_limit, max_rounds=max_rounds) or 'collected'
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--connection', required=True)
    parser.add_argument('--date', required=True, help='business day in the store timezone, YYYY-MM-DD')
    args = parser.parse_args()
    settings = json.loads((DIRECTORY / 'worker-config.json').read_text(encoding='utf-8-sig'))
    if settings['url'] != 'http://127.0.0.1:8069':
        raise SystemExit('Only the isolated local server is supported')
    service = PosSalesClient(settings)
    source = TossPlaceClient(ACCESS_KEY, SECRET_KEY, MERCHANT_REF, mode='mock_contract', base_url='http://127.0.0.1:%d' % MOCK_PORT,
                             allowed_mock_ports=(MOCK_PORT,), raw_directory=DIRECTORY / 'raw')
    try:
        result = sync_day(service, source, args.connection, args.date)
    finally:
        source.close()
    path = DIRECTORY / ('sync-' + uuid4().hex + '.json')
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'outcome': result['outcome'], 'connection_ref': args.connection, 'business_date': args.date,
                      'file': path.relative_to(ROOT).as_posix()}))
    raise SystemExit(0 if result['outcome'] in ('matched', 'needs_review') else 2)


if __name__ == '__main__':
    main()
