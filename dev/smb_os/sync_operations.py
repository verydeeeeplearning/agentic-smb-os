"""Collect one public-contract virtual-store window and persist the scoped result."""

import argparse
import json
from pathlib import Path
from uuid import uuid4

from i7_worker import OperationsClient
from mock_toss_place import ACCESS_KEY, MERCHANT_REF, SECRET_KEY
from toss_place import TossPlaceClient, TossPlaceError

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / '.local/smb-os/i7'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--connection', required=True)
    parser.add_argument('--from', dest='window_from', required=True)
    parser.add_argument('--to', dest='window_to', required=True)
    args = parser.parse_args()
    settings = json.loads((DIRECTORY / 'worker-config.json').read_text(encoding='utf-8'))
    if settings['url'] != 'http://127.0.0.1:8069':
        raise SystemExit('Only the isolated local server is supported')
    service = OperationsClient(settings)
    connection = service.ops('connections', args.connection, 'read')
    if connection['source_mode'] != 'mock_contract' or connection['merchant_ref'] != MERCHANT_REF:
        raise SystemExit('This bounded runner supports only the public-contract virtual store')
    source = TossPlaceClient(ACCESS_KEY, SECRET_KEY, MERCHANT_REF, mode='mock_contract',
        base_url='http://127.0.0.1:18877', allowed_mock_ports=(18877,), raw_directory=DIRECTORY / 'raw')
    result = {'connection_ref': args.connection, 'before': connection}
    code = 0
    try:
        envelope = source.collect(args.window_from, args.window_to, page_size=2)
        result['envelope'] = envelope
        result['receipt'] = service.ops('connections', args.connection, 'ingest', {'envelope': envelope}, envelope['sync_ref'])
        result['outcome'] = 'completed' if envelope['complete_window'] and not envelope['quarantines'] else 'incomplete'
        code = 0 if result['outcome'] == 'completed' else 2
    except TossPlaceError as error:
        result['provider_error'] = error.payload()
        failure = 'authentication_failed' if error.status in (401, 403) else 'transport_failed'
        result['failure'] = service.ops('connections', args.connection, 'failure', {'code': failure})
        result['outcome'], code = 'failed', 2
    finally:
        source.close()
    result['after'] = service.ops('connections', args.connection, 'read')
    path = DIRECTORY / ('poll-' + uuid4().hex + '.json')
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'outcome': result['outcome'], 'connection_ref': args.connection,
        'state': result['after']['state'], 'file': path.relative_to(ROOT).as_posix()}))
    raise SystemExit(code)


if __name__ == '__main__':
    main()
