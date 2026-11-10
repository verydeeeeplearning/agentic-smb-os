"""The executor of approved effects, against a copy of the server's effect rules and the real HTTP test provider.

The copy keeps only the rules the executor depends on: one authorization (``send_allowed`` once), the unknown state, and a
signed receipt. The Odoo side has its own tests, and the end-to-end check runs the real routes."""

import hashlib
import hmac
from pathlib import Path
import threading
import unittest

from mock_outbox import MockOutbox, canonical
from pack_executor import EffectExecutor, OutboxProvider, digest

SECRET = 'receipt-secret'
KEY = 'outbox-test-key'
REF = 'effect-1'
PAYLOAD = {'tool_key': 'send_note', 'draft_ref': 'draft-1', 'draft_hash': 'd' * 64, 'counterparty_ref': 'settlement-mailbox',
           'amount_minor': '0', 'currency': 'KRW', 'message': {'kind': 'settlement_note', 'summary': 'The totals match.'}}


class FakeEffectServer:
    """The executor routes of one effect, with the rules of the Odoo model that matter to the executor."""

    def __init__(self, payload=PAYLOAD, status='approved'):
        self.payload, self.payload_hash = payload, digest(payload)
        self.status, self.dispatch_ref, self.requests, self.receipts = status, None, [], []
        self.lock = threading.Lock()
        self.tamper = False
        self.fail_receipt_once = False

    def ticket(self, send_allowed):
        payload = dict(self.payload, message={'kind': 'edited'}) if self.tamper else self.payload
        return {'effect_ref': REF, 'status': self.status, 'dispatch_ref': self.dispatch_ref, 'payload': payload,
                'payload_hash': self.payload_hash, 'idempotency_key': REF, 'dispatch_token': 'capability',
                'send_allowed': send_allowed, 'same_request_retry_supported': True}

    def request(self, namespace, reference, action, body=None, key=None, role='worker'):
        with self.lock:
            assert (namespace, reference, role) == ('executor/effects', REF, 'executor'), (namespace, reference, role)
            self.requests.append(action)
            if action == 'authorize':
                if self.status == 'approved':
                    self.status, self.dispatch_ref = 'dispatched', 'dispatch-1'
                    return self.ticket(True)
                if self.status in ('dispatched', 'unknown'):
                    return self.ticket(False)
                if self.status == 'expired':
                    return {'effect_ref': REF, 'status': 'expired', 'send_allowed': False}
                raise RuntimeError('effect_not_approved')
            if action == 'unknown':
                if self.status == 'dispatched':
                    self.status = 'unknown'
                elif self.status != 'unknown':
                    raise RuntimeError('effect_transition_invalid')
                return {'status': self.status}
            if action == 'receipt':
                return self.receive(body['payload'], body['signature'])
            raise RuntimeError('unsupported_action')

    def receive(self, payload, signature):
        if self.fail_receipt_once:
            self.fail_receipt_once = False
            raise RuntimeError('control_transport_error')
        if (payload['effect_ref'], payload['dispatch_ref'], payload['payload_hash']) != (REF, self.dispatch_ref, self.payload_hash):
            raise RuntimeError('evidence_scope')
        if not hmac.compare_digest(hmac.new(SECRET.encode(), canonical(payload).encode(), hashlib.sha256).hexdigest(), signature):
            raise RuntimeError('evidence_signature')
        if payload in self.receipts:
            return {'status': self.status}
        if self.status not in ('dispatched', 'unknown'):
            raise RuntimeError('evidence_without_authorization')
        self.receipts.append(payload)
        self.status = 'confirmed' if payload['outcome'] == 'confirmed' else 'rejected'
        return {'status': self.status}


class ExecutorCase(unittest.TestCase):
    def setUp(self):
        self.outbox = MockOutbox(SECRET, KEY)
        self.url = self.outbox.start()
        self.addCleanup(self.outbox.stop)
        self.server = FakeEffectServer()
        self.executor = self.build(self.server)

    def build(self, server):
        return EffectExecutor(server, OutboxProvider(self.url, KEY, timeout=2))


class SendTest(ExecutorCase):
    def test_an_approved_effect_is_sent_once_and_the_signed_result_is_reported(self):
        result = self.executor.run(REF)
        self.assertEqual(result, {'effect_ref': REF, 'sent': True, 'status': 'confirmed'})
        self.assertEqual((len(self.outbox.messages), self.server.status, len(self.server.receipts)), (1, 'confirmed', 1))
        self.assertEqual(self.server.requests, ['authorize', 'receipt'])

    def test_the_provider_receives_exactly_what_the_ticket_carries(self):
        self.executor.run(REF)
        stored = self.outbox.messages[0]
        self.assertEqual((stored['effect_ref'], stored['dispatch_ref'], stored['payload_hash']), (REF, 'dispatch-1', self.server.payload_hash))
        self.assertEqual((stored['counterparty_ref'], stored['amount_minor'], stored['currency'], stored['message']),
                         (PAYLOAD['counterparty_ref'], PAYLOAD['amount_minor'], PAYLOAD['currency'], PAYLOAD['message']))
        self.assertEqual(stored['idempotency_key'], REF)

    def test_a_rejection_from_the_provider_is_reported_as_rejected(self):
        server = FakeEffectServer(dict(PAYLOAD, counterparty_ref='unknown-mailbox'))
        result = self.build(server).run(REF)
        self.assertEqual((result['sent'], result['status'], server.status), (True, 'rejected', 'rejected'))
        self.assertEqual(self.outbox.messages, [])

    def test_running_again_after_the_end_sends_nothing_more(self):
        self.executor.run(REF)
        again = self.executor.run(REF)
        self.assertEqual(again, {'effect_ref': REF, 'sent': False, 'code': 'effect_not_approved'})
        self.assertEqual(len(self.outbox.messages), 1)


class NoAuthorizationTest(ExecutorCase):
    def test_nothing_is_sent_while_the_server_does_not_authorize(self):
        for status in ('pending', 'declined', 'withdrawn', 'confirmed', 'rejected'):
            with self.subTest(status=status):
                server = FakeEffectServer(status=status)
                result = self.build(server).run(REF)
                self.assertEqual(result, {'effect_ref': REF, 'sent': False, 'code': 'effect_not_approved'})
                self.assertEqual(server.requests, ['authorize'])
        self.assertEqual(self.outbox.messages, [])
        self.assertEqual(self.outbox.log, [])

    def test_an_expired_effect_is_not_sent(self):
        server = FakeEffectServer(status='expired')
        self.assertEqual(self.build(server).run(REF), {'effect_ref': REF, 'sent': False, 'code': 'expired'})
        self.assertEqual(self.outbox.log, [])

    def test_a_ticket_whose_payload_does_not_match_its_hash_is_not_sent(self):
        self.server.tamper = True
        with self.assertRaises(RuntimeError) as caught:
            self.executor.run(REF)
        self.assertEqual(str(caught.exception), 'ticket_payload_mismatch')
        self.assertEqual(self.outbox.log, [])
        self.assertNotIn('receipt', self.server.requests)


class RecoveryTest(ExecutorCase):
    def test_a_response_cut_after_the_message_was_stored_is_resolved_by_a_lookup_and_not_by_a_second_send(self):
        self.outbox.fail_next('drop_after_store')
        result = self.executor.run(REF)
        self.assertEqual((result['sent'], result['status']), (True, 'confirmed'))
        self.assertEqual((len(self.outbox.messages), self.outbox.attempts[REF]), (1, 1))
        self.assertEqual(self.server.requests, ['authorize', 'unknown', 'receipt'])
        self.assertEqual(self.outbox.log, [('POST', REF), ('GET', REF)])

    def test_a_failure_before_the_store_is_resolved_by_sending_the_same_request_again(self):
        self.outbox.fail_next('fail_before_store')
        result = self.executor.run(REF)
        self.assertEqual((result['sent'], result['status']), (True, 'confirmed'))
        self.assertEqual((len(self.outbox.messages), self.outbox.attempts[REF]), (1, 2))
        self.assertEqual(self.outbox.log, [('POST', REF), ('GET', REF), ('POST', REF)])

    def test_an_executor_that_died_between_the_authorization_and_the_send_looks_up_before_it_sends(self):
        self.server.request('executor/effects', REF, 'authorize', role='executor')
        self.server.requests.clear()
        result = self.executor.run(REF)
        self.assertEqual((result['sent'], result['status']), (True, 'confirmed'))
        self.assertEqual(self.outbox.log, [('GET', REF), ('POST', REF)])
        self.assertEqual(self.server.requests, ['authorize', 'unknown', 'receipt'])
        self.assertEqual(len(self.outbox.messages), 1)

    def test_an_executor_that_died_between_the_send_and_the_report_only_reports(self):
        self.server.fail_receipt_once = True
        with self.assertRaises(RuntimeError):
            self.executor.run(REF)
        self.assertEqual((len(self.outbox.messages), self.server.status), (1, 'dispatched'))
        result = self.build(self.server).run(REF)
        self.assertEqual((result['sent'], result['status']), (True, 'confirmed'))
        self.assertEqual((len(self.outbox.messages), self.outbox.attempts[REF]), (1, 1))

    def test_a_provider_that_keeps_failing_leaves_the_effect_unknown_after_a_bounded_number_of_tries(self):
        self.outbox.fail_next('unavailable')
        with self.assertRaises(RuntimeError) as caught:
            self.executor.run(REF)
        self.assertEqual(str(caught.exception), 'send_unconfirmed')
        self.assertEqual((self.server.status, self.outbox.messages, self.outbox.attempts[REF]), ('unknown', [], 4))
        self.outbox.fail_next(None)
        result = self.build(self.server).run(REF)
        self.assertEqual((result['status'], len(self.outbox.messages)), ('confirmed', 1))

    def test_two_executors_at_once_send_one_message(self):
        results = []

        def run():
            results.append(self.build(self.server).run(REF))
        threads = [threading.Thread(target=run) for _index in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual(len(results), 2)
        self.assertEqual(len(self.outbox.messages), 1)
        self.assertEqual(self.server.status, 'confirmed')
        self.assertEqual(len(self.server.receipts), 1)


class GuardTest(unittest.TestCase):
    def test_the_executor_holds_no_secret_names_no_pack_and_signs_nothing(self):
        text = (Path(__file__).parent / 'pack_executor.py').read_text(encoding='utf-8').lower()
        for word in ('settlement', 'sales', 'replenish', 'database.secret', 'psycopg', 'openai', 'hmac', 'i2_receipt_secret'):
            with self.subTest(word=word):
                self.assertNotIn(word, text)

    def test_the_hash_of_a_payload_is_the_one_the_server_computes(self):
        self.assertEqual(digest({'b': 1, 'a': '한'}), hashlib.sha256('{"a":"한","b":1}'.encode()).hexdigest())


if __name__ == '__main__':
    unittest.main()
