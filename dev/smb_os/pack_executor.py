"""Send the effects the owner approved: ask the server for the one authorization, send exactly that, report the signed result.

The executor decides nothing. The server decides whether a request may be sent and gives the authorization once. This file
sends exactly the ticket it is given, and when it does not know whether the provider acted it looks the request up at the
provider before it sends anything. It sends again only the same request with the same idempotency key, and only a bounded
number of times. The result it reports is the provider's own signed receipt; the executor holds no signing secret.
"""

import hashlib
import json

import requests

EFFECTS = 'executor/effects'
MAX_RECOVERY_ATTEMPTS = 3
STARTED = ('dispatched', 'unknown')


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


class ProviderUnavailable(Exception):
    """The provider gave no usable answer. The request may or may not have been stored."""


class OutboxProvider:
    """The adapter of the test provider. A real provider gets its own adapter with the same two methods."""

    def __init__(self, url, api_key, timeout=10):
        self.url, self.api_key, self.timeout = url.rstrip('/'), api_key, timeout

    def headers(self, **extra):
        return dict(extra, Authorization='Bearer ' + self.api_key)

    def send(self, ticket):
        payload = ticket['payload']
        body = {'effect_ref': ticket['effect_ref'], 'dispatch_ref': ticket['dispatch_ref'], 'payload_hash': ticket['payload_hash'],
                'counterparty_ref': payload['counterparty_ref'], 'amount_minor': payload['amount_minor'],
                'currency': payload['currency'], 'message': payload['message']}
        headers = self.headers(**{'Idempotency-Key': ticket['idempotency_key'], 'X-Dispatch-Token': ticket['dispatch_token']})
        try:
            response = requests.post(self.url + '/v1/messages', json=body, headers=headers, timeout=self.timeout)
        except requests.RequestException as error:
            raise ProviderUnavailable(type(error).__name__) from None
        if response.status_code >= 500:
            raise ProviderUnavailable(str(response.status_code))
        if response.status_code not in (200, 201):
            raise RuntimeError('provider_refused_' + str(response.status_code))
        return response.json()['receipt']

    def lookup(self, idempotency_key):
        try:
            response = requests.get(self.url + '/v1/messages/by-key/' + idempotency_key, headers=self.headers(), timeout=self.timeout)
        except requests.RequestException as error:
            raise ProviderUnavailable(type(error).__name__) from None
        if response.status_code == 404:
            return None
        if response.status_code >= 500:
            raise ProviderUnavailable(str(response.status_code))
        if response.status_code != 200:
            raise RuntimeError('provider_lookup_failed_' + str(response.status_code))
        return response.json()['receipt']


class EffectExecutor:
    def __init__(self, client, provider, attempts=MAX_RECOVERY_ATTEMPTS):
        self.client, self.provider, self.attempts = client, provider, attempts

    def call(self, reference, action, body=None):
        return self.client.request(EFFECTS, reference, action, body, role='executor')

    def run(self, effect_ref):
        try:
            ticket = self.call(effect_ref, 'authorize')
        except RuntimeError as error:
            return {'effect_ref': effect_ref, 'sent': False, 'code': str(error)}
        if ticket['status'] not in STARTED:
            return {'effect_ref': effect_ref, 'sent': False, 'code': ticket['status']}
        if digest(ticket['payload']) != ticket['payload_hash']:
            raise RuntimeError('ticket_payload_mismatch')
        receipt = self.first_send(ticket) if ticket['status'] == 'dispatched' and ticket['send_allowed'] else None
        if receipt is None:
            receipt = self.recover(ticket)
        if receipt is None:
            return {'effect_ref': effect_ref, 'sent': False, 'code': 'effect_ended'}
        scope = {name: receipt['payload'].get(name) for name in ('effect_ref', 'dispatch_ref', 'payload_hash')}
        if scope != {'effect_ref': ticket['effect_ref'], 'dispatch_ref': ticket['dispatch_ref'], 'payload_hash': ticket['payload_hash']}:
            raise RuntimeError('receipt_mismatch')
        reported = self.call(effect_ref, 'receipt', {'payload': receipt['payload'], 'signature': receipt['signature']})
        return {'effect_ref': effect_ref, 'sent': True, 'status': reported['status']}

    def first_send(self, ticket):
        """The one send the server allowed. When the answer is lost, the caller goes on to recover and does not send again."""
        try:
            return self.provider.send(ticket)
        except ProviderUnavailable:
            return None

    def recover(self, ticket):
        """Record that the result is not known, then look the request up. Send again only what the provider does not have."""
        try:
            self.call(ticket['effect_ref'], 'unknown')
        except RuntimeError as error:
            if str(error) == 'effect_transition_invalid':
                return None  # another executor already finished this effect
            raise
        for _attempt in range(self.attempts):
            try:
                found = self.provider.lookup(ticket['idempotency_key'])
                return found if found else self.provider.send(ticket)
            except ProviderUnavailable:
                continue
        raise RuntimeError('send_unconfirmed')
