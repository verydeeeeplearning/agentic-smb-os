"""Durable, idempotent I2 provider fixture. No payment or supplier integration."""

import hashlib
import hmac
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


class SyntheticProvider:
    def __init__(self, path, secret):
        self.path, self.secret = Path(path), secret
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS effects (
                operation_ref TEXT PRIMARY KEY, dispatch_ref TEXT NOT NULL,
                payload_hash TEXT NOT NULL, receipt TEXT NOT NULL, attempts INTEGER NOT NULL)''')

    def _signed(self, payload):
        return {'payload': payload, 'signature': hmac.new(
            self.secret.encode(), canonical(payload).encode(), hashlib.sha256,
        ).hexdigest()}

    def lookup(self, operation_ref):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute('SELECT receipt FROM effects WHERE operation_ref=?', (operation_ref,)).fetchone()
        return self._signed(json.loads(row[0])) if row else None

    def execute(self, ticket, outcome='confirmed', actual_minor=None):
        payload = ticket['payload']
        if hashlib.sha256(canonical(payload).encode()).hexdigest() != ticket['payload_hash']:
            raise ValueError('Provider payload hash mismatch')
        if payload['tool_key'] != 'synthetic.spend' or payload['target_ref'] != 'synthetic-supplier' or payload['currency'] != 'KRW':
            raise ValueError('Unsupported synthetic provider request')
        if not ticket.get('dispatch_token') or outcome not in ('confirmed', 'rejected'):
            raise ValueError('An authorized synthetic ticket is required')
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT dispatch_ref,payload_hash,receipt FROM effects WHERE operation_ref=?', (ticket['operation_ref'],)).fetchone()
            if row:
                if row[:2] != (ticket['dispatch_ref'], ticket['payload_hash']):
                    raise ValueError('Provider idempotency conflict')
                db.execute('UPDATE effects SET attempts=attempts+1 WHERE operation_ref=?', (ticket['operation_ref'],))
                receipt = json.loads(row[2])
            else:
                amount = '0' if outcome == 'rejected' else (actual_minor if actual_minor is not None else payload['amount_minor'])
                receipt = {'operation_ref': ticket['operation_ref'], 'dispatch_ref': ticket['dispatch_ref'],
                           'payload_hash': ticket['payload_hash'], 'outcome': outcome,
                           'actual_amount_minor': amount, 'provider_request_id': 'provider-' + uuid4().hex}
                db.execute('INSERT INTO effects VALUES(?,?,?,?,1)', (
                    ticket['operation_ref'], ticket['dispatch_ref'], ticket['payload_hash'], canonical(receipt),
                ))
        return self._signed(receipt)
