"""The test provider that receives approved effects: idempotent, signed, with a lookup path and faults the executor must survive."""

import hashlib
import hmac
import json
import unittest

import requests

from mock_outbox import MockOutbox, canonical

SECRET = 'receipt-secret'
KEY = 'outbox-test-key'


def body(effect_ref='effect-1', **changes):
    value = {'effect_ref': effect_ref, 'dispatch_ref': 'dispatch-1', 'payload_hash': 'a' * 64, 'counterparty_ref': 'settlement-mailbox',
             'amount_minor': '0', 'currency': 'KRW', 'message': {'kind': 'settlement_note', 'summary': 'The totals match.'}}
    value.update(changes)
    return value


class OutboxCase(unittest.TestCase):
    def setUp(self):
        self.outbox = MockOutbox(SECRET, KEY)
        self.url = self.outbox.start()
        self.addCleanup(self.outbox.stop)

    def post(self, idempotency_key='effect-1', payload=None, *, api_key=KEY, token='capability', timeout=5):
        headers = {'Idempotency-Key': idempotency_key, 'X-Dispatch-Token': token}
        if api_key is not None:
            headers['Authorization'] = 'Bearer ' + api_key
        return requests.post(self.url + '/v1/messages', json=payload if payload is not None else body(), headers=headers, timeout=timeout)

    def lookup(self, idempotency_key='effect-1', api_key=KEY):
        headers = {'Authorization': 'Bearer ' + api_key} if api_key else {}
        return requests.get(self.url + '/v1/messages/by-key/' + idempotency_key, headers=headers, timeout=5)

    def signed(self, receipt):
        return hmac.new(SECRET.encode(), canonical(receipt['payload']).encode(), hashlib.sha256).hexdigest() == receipt['signature']


class SendTest(OutboxCase):
    def test_a_message_is_stored_once_and_answered_with_a_signed_receipt_that_names_the_request(self):
        response = self.post()
        self.assertEqual(response.status_code, 201)
        receipt = response.json()['receipt']
        self.assertTrue(self.signed(receipt))
        self.assertEqual({key: receipt['payload'][key] for key in ('effect_ref', 'dispatch_ref', 'payload_hash', 'outcome', 'actual_amount_minor')},
                         {'effect_ref': 'effect-1', 'dispatch_ref': 'dispatch-1', 'payload_hash': 'a' * 64, 'outcome': 'confirmed', 'actual_amount_minor': '0'})
        self.assertTrue(receipt['payload']['provider_request_id'])
        self.assertEqual(set(receipt['payload']), {'effect_ref', 'dispatch_ref', 'payload_hash', 'outcome', 'actual_amount_minor', 'provider_request_id'})
        self.assertEqual(len(self.outbox.messages), 1)
        self.assertEqual(self.outbox.messages[0]['message'], body()['message'])

    def test_the_amount_that_was_sent_is_the_amount_in_the_receipt(self):
        response = self.post(payload=body(amount_minor='30000'))
        self.assertEqual(response.json()['receipt']['payload']['actual_amount_minor'], '30000')

    def test_the_same_key_and_body_again_returns_the_first_receipt_and_stores_nothing_more(self):
        first = self.post().json()['receipt']
        again = self.post()
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.json()['receipt'], first)
        self.assertTrue(again.json()['replayed'])
        self.assertEqual(len(self.outbox.messages), 1)
        self.assertEqual(self.outbox.attempts['effect-1'], 2)

    def test_the_same_key_with_another_body_is_a_conflict_and_changes_nothing(self):
        first = self.post().json()['receipt']
        changed = self.post(payload=body(message={'kind': 'settlement_note', 'summary': 'Different.'}))
        self.assertEqual((changed.status_code, changed.json()['error']), (409, 'idempotency_conflict'))
        self.assertEqual(self.lookup().json()['receipt'], first)
        self.assertEqual(len(self.outbox.messages), 1)

    def test_a_request_without_the_provider_key_or_the_dispatch_capability_stores_nothing(self):
        self.assertEqual(self.post(api_key=None).status_code, 401)
        self.assertEqual(self.post(api_key='wrong').status_code, 401)
        self.assertEqual(self.post(token='').status_code, 403)
        self.assertEqual(self.outbox.messages, [])

    def test_a_malformed_request_is_refused(self):
        for label, payload in (('missing field', {key: value for key, value in body().items() if key != 'message'}),
                               ('extra field', body(extra='x')), ('amount as number', body(amount_minor=0)),
                               ('not an object', [1])):
            with self.subTest(label):
                self.assertEqual(self.post(payload=payload).status_code, 422)
        self.assertEqual(requests.post(self.url + '/v1/messages', data=b'not json', headers={
            'Authorization': 'Bearer ' + KEY, 'Idempotency-Key': 'k', 'X-Dispatch-Token': 't'}, timeout=5).status_code, 422)
        self.assertEqual(self.outbox.messages, [])

    def test_a_counterparty_the_provider_does_not_know_is_refused_with_a_signed_rejection(self):
        response = self.post(payload=body(counterparty_ref='unknown-mailbox'))
        self.assertEqual(response.status_code, 200)
        receipt = response.json()['receipt']
        self.assertEqual((receipt['payload']['outcome'], receipt['payload']['actual_amount_minor']), ('rejected', '0'))
        self.assertTrue(self.signed(receipt))
        self.assertEqual(self.outbox.messages, [])
        self.assertEqual(self.lookup().json()['receipt'], receipt)

    def test_only_the_known_paths_answer(self):
        self.assertEqual(requests.get(self.url + '/v1/other', timeout=5).status_code, 404)
        self.assertEqual(requests.post(self.url + '/v1/messages/by-key/x', timeout=5).status_code, 404)


class LookupTest(OutboxCase):
    def test_a_key_that_was_never_sent_is_not_found_and_a_sent_one_returns_its_receipt(self):
        self.assertEqual(self.lookup().status_code, 404)
        receipt = self.post().json()['receipt']
        found = self.lookup()
        self.assertEqual((found.status_code, found.json()['receipt']), (200, receipt))

    def test_a_lookup_needs_the_provider_key(self):
        self.post()
        self.assertEqual(self.lookup(api_key='').status_code, 401)
        self.assertEqual(self.lookup(api_key='wrong').status_code, 401)


class FaultTest(OutboxCase):
    def test_a_response_cut_after_the_message_was_stored_leaves_the_message_findable(self):
        self.outbox.fail_next('drop_after_store')
        with self.assertRaises(requests.exceptions.ConnectionError):
            self.post()
        self.assertEqual(len(self.outbox.messages), 1)
        found = self.lookup()
        self.assertEqual(found.status_code, 200)
        replay = self.post()
        self.assertEqual((replay.status_code, replay.json()['receipt']), (200, found.json()['receipt']))
        self.assertEqual(len(self.outbox.messages), 1)

    def test_a_failure_before_the_message_was_stored_leaves_nothing_and_the_same_request_then_succeeds(self):
        self.outbox.fail_next('fail_before_store')
        self.assertEqual(self.post().status_code, 503)
        self.assertEqual(self.outbox.messages, [])
        self.assertEqual(self.lookup().status_code, 404)
        self.assertEqual(self.post().status_code, 201)
        self.assertEqual(len(self.outbox.messages), 1)

    def test_a_fault_happens_once(self):
        self.outbox.fail_next('fail_before_store')
        self.post()
        self.assertEqual(self.post().status_code, 201)

    def test_an_unavailable_provider_stays_unavailable_until_it_is_told_otherwise(self):
        self.outbox.fail_next('unavailable')
        for _attempt in range(4):
            self.assertEqual(self.post().status_code, 503)
        self.assertEqual(self.outbox.messages, [])
        self.outbox.fail_next(None)
        self.assertEqual(self.post().status_code, 201)

    def test_an_unknown_fault_name_is_refused(self):
        with self.assertRaises(ValueError):
            self.outbox.fail_next('explode')


class ProcessTest(unittest.TestCase):
    def test_the_provider_runs_as_a_process_that_prints_its_address(self):
        import subprocess
        import sys
        from pathlib import Path
        process = subprocess.Popen([sys.executable, str(Path(__file__).parent / 'mock_outbox.py'), '--secret', SECRET, '--key', KEY],
                                   stdout=subprocess.PIPE, text=True)
        try:
            address = json.loads(process.stdout.readline())
            response = requests.post(address['url'] + '/v1/messages', json=body(), timeout=5, headers={
                'Authorization': 'Bearer ' + KEY, 'Idempotency-Key': 'effect-1', 'X-Dispatch-Token': 't'})
            self.assertEqual(response.status_code, 201)
            self.assertEqual(address['host'], '127.0.0.1')
        finally:
            process.terminate()
            process.wait(10)
            process.stdout.close()


if __name__ == '__main__':
    unittest.main()
