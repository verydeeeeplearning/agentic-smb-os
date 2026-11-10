"""A test provider that receives the effects the owner approved. No real message, payment or supplier is involved.

It does what a provider has to do for the executor to be safe: it stores a request once per idempotency key, answers a
repeated request with the first receipt, refuses the same key with another body, can be asked about a key, and signs every
receipt with the secret that the Odoo database verifies. It can also fail on purpose: drop the response after it stored the
message, fail before it stored anything, or stay unavailable.
"""

import argparse
import hashlib
import hmac
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

FAULTS = ('drop_after_store', 'fail_before_store', 'unavailable')
REQUEST_KEYS = frozenset({'effect_ref', 'dispatch_ref', 'payload_hash', 'counterparty_ref', 'amount_minor', 'currency', 'message'})
TEXT_KEYS = ('effect_ref', 'dispatch_ref', 'payload_hash', 'counterparty_ref', 'amount_minor', 'currency')
MESSAGES, BY_KEY = '/v1/messages', '/v1/messages/by-key/'


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


class MockOutbox:
    def __init__(self, receipt_secret, api_key, counterparties=('settlement-mailbox',), host='127.0.0.1', port=0):
        self.secret, self.api_key, self.counterparties, self.address = receipt_secret, api_key, tuple(counterparties), (host, port)
        self.messages, self.receipts, self.bodies, self.attempts, self.log = [], {}, {}, {}, []
        self.lock = threading.Lock()
        self.fault = None
        self.server = self.thread = None

    # --- control used by tests -----------------------------------------------------------------------------------------

    def fail_next(self, mode):
        """``drop_after_store`` and ``fail_before_store`` happen once. ``unavailable`` lasts until ``fail_next(None)``."""
        if mode is not None and mode not in FAULTS:
            raise ValueError('Unknown fault: ' + str(mode))
        with self.lock:
            self.fault = mode

    def start(self):
        outbox = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_GET(self):
                outbox.get(self)

            def do_POST(self):
                outbox.post(self)

        self.server = ThreadingHTTPServer(self.address, Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.server.server_address[:2]
        return f'http://{host}:{port}'

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(10)
            self.server = None

    # --- the provider ----------------------------------------------------------------------------------------------------

    @staticmethod
    def reply(handler, status, value):
        data = json.dumps(value, ensure_ascii=False).encode()
        handler.send_response(status)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Content-Length', str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    def authorized(self, handler):
        if not hmac.compare_digest(handler.headers.get('Authorization', ''), 'Bearer ' + self.api_key):
            self.reply(handler, 401, {'error': 'unauthorized'})
            return False
        return True

    def receipt(self, body, outcome, actual):
        payload = {'effect_ref': body['effect_ref'], 'dispatch_ref': body['dispatch_ref'], 'payload_hash': body['payload_hash'],
                   'outcome': outcome, 'actual_amount_minor': actual, 'provider_request_id': 'outbox-' + uuid4().hex[:16]}
        return {'payload': payload, 'signature': hmac.new(self.secret.encode(), canonical(payload).encode(), hashlib.sha256).hexdigest()}

    def get(self, handler):
        path = handler.path
        if path == MESSAGES:
            if self.authorized(handler):
                self.reply(handler, 200, {'messages': list(self.messages), 'attempts': dict(self.attempts)})
            return
        if not path.startswith(BY_KEY) or len(path) == len(BY_KEY):
            return self.reply(handler, 404, {'error': 'not_found'})
        if not self.authorized(handler):
            return
        key = path[len(BY_KEY):]
        with self.lock:
            self.log.append(('GET', key))
            receipt = self.receipts.get(key)
        self.reply(handler, 200, {'receipt': receipt}) if receipt else self.reply(handler, 404, {'error': 'not_found'})

    def post(self, handler):
        length = int(handler.headers.get('Content-Length') or 0)
        raw = handler.rfile.read(length)
        if handler.path != MESSAGES:
            return self.reply(handler, 404, {'error': 'not_found'})
        if not self.authorized(handler):
            return
        key = handler.headers.get('Idempotency-Key', '')
        if not key:
            return self.reply(handler, 422, {'error': 'missing_idempotency_key'})
        if not handler.headers.get('X-Dispatch-Token'):
            return self.reply(handler, 403, {'error': 'dispatch_capability_required'})
        try:
            body = json.loads(raw)
        except ValueError:
            return self.reply(handler, 422, {'error': 'invalid_json'})
        if (not isinstance(body, dict) or set(body) != REQUEST_KEYS or not isinstance(body['message'], dict)
                or any(not isinstance(body[name], str) for name in TEXT_KEYS)):
            return self.reply(handler, 422, {'error': 'invalid_request'})
        with self.lock:
            self.attempts[key] = self.attempts.get(key, 0) + 1
            self.log.append(('POST', key))
            fault = self.fault
            if fault == 'fail_before_store':
                self.fault = None
            if fault in ('unavailable', 'fail_before_store'):
                return self.reply(handler, 503, {'error': 'unavailable'})
            replayed = key in self.receipts
            if replayed and self.bodies[key] != digest(body):
                return self.reply(handler, 409, {'error': 'idempotency_conflict'})
            if not replayed:
                if body['counterparty_ref'] in self.counterparties:
                    self.messages.append(dict(body, idempotency_key=key, message_id='message-' + uuid4().hex[:16]))
                    self.receipts[key] = self.receipt(body, 'confirmed', body['amount_minor'])
                else:
                    self.receipts[key] = self.receipt(body, 'rejected', '0')
                self.bodies[key] = digest(body)
            receipt, created = self.receipts[key], not replayed and receipt_is_confirmed(self.receipts[key])
            if fault == 'drop_after_store' and not replayed:
                self.fault = None
                handler.close_connection = True
                handler.connection.shutdown(socket.SHUT_RDWR)
                return
        self.reply(handler, 201 if created else 200, {'receipt': receipt, 'replayed': replayed})


def receipt_is_confirmed(receipt):
    return receipt['payload']['outcome'] == 'confirmed'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--secret', required=True)
    parser.add_argument('--key', required=True)
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--counterparty', action='append', default=None)
    args = parser.parse_args()
    outbox = MockOutbox(args.secret, args.key, tuple(args.counterparty or ('settlement-mailbox',)), port=args.port)
    url = outbox.start()
    print(json.dumps({'url': url, 'host': outbox.server.server_address[0], 'port': outbox.server.server_address[1]}), flush=True)
    threading.Event().wait()


if __name__ == '__main__':
    main()
