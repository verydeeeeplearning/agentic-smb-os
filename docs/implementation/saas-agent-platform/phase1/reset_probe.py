"""Phase 1: reproduce the HTTP-test ConnectionResetError outside the test runner and count how often it happens.

Hypothesis: Odoo answers a POST with 400 (CSRF) before it reads the request body and closes the socket;
on Windows unread data in the receive buffer turns the close into a TCP reset and the client loses the
response. The probe posts to /web/login without a CSRF token, which is rejected the same way.

Usage (repo root, .venv-smb): .venv-smb/Scripts/python.exe docs/implementation/saas-agent-platform/phase1/reset_probe.py \
    --database smb_os_p0_a_starter1 --rounds 200
"""
import argparse, json, socket, subprocess, time
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parents[4]
PY = ROOT / '.venv-smb' / 'Scripts' / 'python.exe'
CONF = ROOT / '.local' / 'smb-os' / 'odoo.conf'
PORT = 8070


def start_server(database, log):
    command = [str(PY), str(ROOT / 'odoo-bin'), '-c', str(CONF), '-d', database, '--db-filter', f'^{database}$',
               '--without-demo=true', '--http-port', str(PORT), '--logfile', str(log)]
    server = subprocess.Popen(command, cwd=ROOT)
    for _ in range(180):
        with socket.socket() as probe:
            if probe.connect_ex(('127.0.0.1', PORT)) == 0:
                time.sleep(1)
                return server
        time.sleep(1)
    server.kill()
    raise SystemExit('server did not start')


def attempt(post):
    """Return the status code, or the exception class name."""
    try:
        return post().status_code
    except requests.exceptions.RequestException as error:
        text = str(error)
        if '10054' in text or 'Connection aborted' in text or 'Connection broken' in text:
            return 'reset:' + type(error).__name__
        return 'error:' + type(error).__name__


def tally(results):
    counts = {}
    for item in results:
        counts[str(item)] = counts.get(str(item), 0) + 1
    return counts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--database', required=True)
    parser.add_argument('--rounds', type=int, default=200)
    parser.add_argument('--out', type=Path, default=Path(__file__).with_name('result-reset-probe.json'))
    args = parser.parse_args()
    if not args.database.startswith('smb_os_p0_'):
        raise SystemExit('Only smb_os_p0_ databases are allowed')
    log = ROOT / '.local' / 'smb-os' / 'p0' / 'reset-probe.log'
    server = start_server(args.database, log)
    base = f'http://127.0.0.1:{PORT}'
    url = base + '/web/login'
    small = {'login': 'x', 'password': 'y'}
    large = {'login': 'x', 'password': 'y', 'pad': 'z' * 200_000}
    out = {'rounds': args.rounds}
    try:
        out['new_connection_small_json'] = tally(attempt(lambda: requests.post(url, json=small, timeout=30)) for _ in range(args.rounds))
        out['new_connection_large_json'] = tally(attempt(lambda: requests.post(url, json=large, timeout=30)) for _ in range(args.rounds))
        out['new_connection_small_json_connection_close'] = tally(
            attempt(lambda: requests.post(url, json=small, headers={'Connection': 'close'}, timeout=30)) for _ in range(args.rounds))
        session = requests.Session()
        results = []
        for _ in range(args.rounds):  # like the test: a normal request first, then the rejected POST on the same session
            session.get(url, timeout=30)
            results.append(attempt(lambda: session.post(url, json=small, timeout=30)))
        out['keep_alive_session_small_json'] = tally(results)
        # Same rejected POST, but the client sends form data (Odoo reads form bodies while checking CSRF).
        out['new_connection_small_form'] = tally(attempt(lambda: requests.post(url, data=small, timeout=30)) for _ in range(args.rounds))
        # A request rejected by the Bearer check, like the monitor test: wrong API key, small JSON-RPC body.
        route = base + '/smb/v1/replenishment/monitors/00000000-0000-0000-0000-000000000000/read'
        rpc = {'jsonrpc': '2.0', 'method': 'call', 'params': {}, 'id': 1}
        headers = {'Authorization': 'Bearer not-a-real-key', 'Idempotency-Key': 'probe'}
        out['bad_bearer_new_connection'] = tally(attempt(lambda: requests.post(route, json=rpc, headers=headers, timeout=30)) for _ in range(args.rounds))
        session = requests.Session()
        out['bad_bearer_keep_alive_session'] = tally(attempt(lambda: session.post(route, json=rpc, headers=headers, timeout=30)) for _ in range(args.rounds))
        # Same request, but headers and body leave the client in one send() call.
        body = json.dumps(rpc).encode()
        raw = (f'POST /smb/v1/replenishment/monitors/00000000-0000-0000-0000-000000000000/read HTTP/1.1\r\nHost: 127.0.0.1:{PORT}\r\n'
               f'Authorization: Bearer not-a-real-key\r\nIdempotency-Key: probe\r\nContent-Type: application/json\r\n'
               f'Content-Length: {len(body)}\r\nConnection: close\r\n\r\n').encode() + body

        def single_send():
            with socket.create_connection(('127.0.0.1', PORT), timeout=30) as sock:
                sock.sendall(raw)
                data = b''
                while chunk := sock.recv(65536):
                    data += chunk
            return int(data.split(b' ', 2)[1]) if data.startswith(b'HTTP/') else 'no_response'

        def single_send_result():
            try:
                return single_send()
            except ConnectionError as error:
                return 'reset:' + type(error).__name__
        out['bad_bearer_single_send'] = tally(single_send_result() for _ in range(args.rounds))
    finally:
        server.terminate()
        try:
            server.wait(timeout=60)
        except subprocess.TimeoutExpired:
            server.kill()
    args.out.write_text(json.dumps(out, indent=1), encoding='utf-8')
    print(json.dumps(out))


if __name__ == '__main__':
    main()
