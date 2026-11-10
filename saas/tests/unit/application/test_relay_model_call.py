"""The model gateway use case: who may call, what a call may cost, and what the ledger says afterwards. Fake ports only.

A call is reserved before it leaves for the provider, so the budget holds even when many calls run at once."""

import json
import threading
import time
import unittest

from saas.application.dtos import ProviderReply, RelayRequest
from saas.application.errors import (GatewayAccountInactiveError, GatewayAuthenticationError, InvalidModelRequestError,
                                     ModelBudgetExceededError, ModelNotPricedError, ProviderUnavailableError)
from saas.application.relay_model_call import request_size_bytes
from saas.domain.model_usage import CallStatus
from saas.domain.secret import Secret
from saas.tests.fakes import World
from saas.tests.wiring import PRICES, open_gateway_account, relay_model_call

PRICE = PRICES['gpt-6-luna']
CANARY = 'sk-PROVIDER-CANARY-0123456789'


def payload(**extra):
    return {'model': 'gpt-6-luna', 'input': 'hello', **extra}


class Fixture:
    def __init__(self, limit=1_000_000, **options):
        self.w = World()
        self.token = open_gateway_account(self.w, limit=limit)
        self.relay = relay_model_call(self.w, **options)

    def call(self, body=None, token=None):
        return self.relay.execute(RelayRequest(token or self.token, payload() if body is None else body))

    def records(self):
        return list(self.w.ledger._calls.values())

    def usage(self):
        return self.w.ledger.usage('cafe1', '2026-11')


class SuccessTest(unittest.TestCase):
    def test_a_priced_call_is_forwarded_and_settled_with_its_real_cost(self):
        f = Fixture()
        result = f.call()
        self.assertEqual((result.status, result.body['id']), (200, 'resp_1'))
        [record] = f.records()
        self.assertEqual((record.status, record.actual_micro_usd, record.input_tokens, record.output_tokens, record.response_id),
                         (CallStatus.SETTLED, PRICE.cost(100, 20), 100, 20, 'resp_1'))
        self.assertEqual((f.usage().settled_micro_usd, f.usage().held_micro_usd), (PRICE.cost(100, 20), 0))

    def test_a_call_without_an_output_cap_gets_the_default_cap_and_the_callers_payload_is_not_changed(self):
        f = Fixture(default_max_output_tokens=777)
        original = payload()
        f.call(original)
        self.assertEqual(f.w.provider.calls[0]['max_output_tokens'], 777)
        self.assertNotIn('max_output_tokens', original)

    def test_a_cap_the_caller_set_is_kept(self):
        f = Fixture(default_max_output_tokens=777)
        f.call(payload(max_output_tokens=300))
        self.assertEqual(f.w.provider.calls[0]['max_output_tokens'], 300)

    def test_the_budget_is_reserved_for_the_worst_case_while_the_provider_works(self):
        f = Fixture(default_max_output_tokens=1000)
        seen = {}
        f.w.provider.before_answer = lambda sent: seen.update(usage=f.usage(), sent=sent)
        f.call()
        expected = PRICE.reserve(request_size_bytes(seen['sent']), 1000)
        self.assertEqual((seen['usage'].held_micro_usd, seen['usage'].settled_micro_usd), (expected, 0))

    def test_the_request_size_counts_utf8_bytes_not_characters(self):
        self.assertGreater(request_size_bytes({'input': '한글'}), request_size_bytes({'input': 'ab'}))


class RefusalTest(unittest.TestCase):
    def assert_refused(self, f, error, body=None, token=None):
        with self.assertRaises(error):
            f.call(body, token)
        self.assertEqual(f.w.provider.calls, [])  # nothing reached the provider

    def test_an_unknown_token_is_refused_and_leaves_no_record(self):
        f = Fixture()
        self.assert_refused(f, GatewayAuthenticationError, token=Secret('tok-someone-else'))
        self.assertEqual(f.records(), [])

    def test_a_suspended_tenant_is_refused(self):
        f = Fixture()
        f.w.gateway.set_active('cafe1', False)
        self.assert_refused(f, GatewayAccountInactiveError)

    def test_a_closed_account_no_longer_authenticates(self):
        f = Fixture()
        f.w.gateway.close('cafe1')
        self.assert_refused(f, GatewayAuthenticationError)

    def test_a_model_without_a_price_is_refused(self):
        self.assert_refused(Fixture(), ModelNotPricedError, payload(model='gpt-unknown'))

    def test_malformed_requests_are_refused(self):
        f = Fixture(max_output_tokens_limit=1000)
        for body in (['not', 'a', 'mapping'], {'input': 'x'}, payload(stream=True), payload(max_output_tokens=0),
                     payload(max_output_tokens=-5), payload(max_output_tokens=1001), payload(max_output_tokens=True),
                     payload(max_output_tokens='100'), payload(max_output_tokens=1.5)):
            with self.subTest(body=body):
                self.assert_refused(f, InvalidModelRequestError, body)
        self.assertEqual(f.records(), [])

    def test_only_function_tools_are_allowed_because_other_tools_are_billed_per_use_and_not_per_token(self):
        f = Fixture()
        for tools in ([{'type': 'web_search'}], [{'type': 'file_search'}], [{'type': 'function', 'name': 'ok'}, {'type': 'code_interpreter'}],
                      ['not a mapping'], 'web_search', {'type': 'function'}):
            with self.subTest(tools=tools):
                self.assert_refused(f, InvalidModelRequestError, payload(tools=tools))

    def test_function_tools_and_plain_text_parts_are_allowed(self):
        f = Fixture()
        body = payload(tools=[{'type': 'function', 'name': 'lookup', 'parameters': {'type': 'object'}}],
                       input=[{'role': 'user', 'content': [{'type': 'input_text', 'text': 'hello'}]},
                              {'type': 'function_call_output', 'call_id': 'c1', 'output': '{}'}])
        self.assertEqual(f.call(body).status, 200)

    def test_images_files_and_audio_are_refused_because_their_token_cost_is_not_bounded_by_their_size(self):
        f = Fixture()
        for part in ({'type': 'input_image', 'image_url': 'data:image/png;base64,AAAA'}, {'type': 'input_file', 'file_id': 'file-1'},
                     {'type': 'input_audio', 'data': 'AAAA'}):
            for nesting in (lambda value: [{'role': 'user', 'content': [value]}], lambda value: {'deep': {'er': [[value]]}}):
                with self.subTest(part=part['type']):
                    self.assert_refused(f, InvalidModelRequestError, payload(input=nesting(part)))

    def test_a_ledger_that_fails_while_keeping_a_reservation_does_not_hide_the_provider_error(self):
        f = Fixture()
        f.w.provider.error = ProviderUnavailableError('timeout')

        def failing(call_id, decide):
            raise RuntimeError('ledger down')

        f.w.ledger.change_call = failing
        with self.assertRaises(ProviderUnavailableError) as raised:
            f.call()
        self.assertIn('ledger down', ' '.join(raised.exception.__notes__))

    def test_a_tenant_over_its_budget_is_refused_before_the_provider_and_the_refusal_is_recorded(self):
        f = Fixture(limit=100)  # the worst case of any call is above 100 micro USD
        self.assert_refused(f, ModelBudgetExceededError)
        [record] = f.records()
        self.assertEqual(record.status, CallStatus.REJECTED)
        self.assertEqual((f.usage().rejected_calls, f.usage().used_or_held_micro_usd), (1, 0))

    def test_one_tenants_unfinished_call_does_not_reduce_another_tenants_budget(self):
        reserve = PRICE.reserve(request_size_bytes({**payload(), 'max_output_tokens': 1000}), 1000)
        f = Fixture(limit=reserve + 10, default_max_output_tokens=1000)  # room for exactly one call
        other = open_gateway_account(f.w, 'shop2', 'tok-shop2', limit=reserve + 10)
        f.w.provider.error = ProviderUnavailableError('timeout')
        with self.assertRaises(ProviderUnavailableError):
            f.call()  # cafe1 now has its whole budget held by an unknown call
        f.w.provider.error = None
        self.assertEqual(f.call(token=other).status, 200)
        with self.assertRaises(ModelBudgetExceededError):
            f.call()


class FailureTest(unittest.TestCase):
    def test_a_provider_that_does_not_answer_leaves_the_reservation_held_as_unknown(self):
        f = Fixture(default_max_output_tokens=1000)
        f.w.provider.error = ProviderUnavailableError('timeout')
        with self.assertRaises(ProviderUnavailableError):
            f.call()
        [record] = f.records()
        self.assertEqual(record.status, CallStatus.UNKNOWN)
        self.assertEqual(f.usage().held_micro_usd, record.reserved_micro_usd)

    def test_unknown_calls_count_against_the_budget_until_someone_looks_at_them(self):
        reserve = PRICE.reserve(request_size_bytes({**payload(), 'max_output_tokens': 1000}), 1000)
        f = Fixture(limit=reserve + 10, default_max_output_tokens=1000)
        f.w.provider.error = ProviderUnavailableError('timeout')
        with self.assertRaises(ProviderUnavailableError):
            f.call()
        with self.assertRaises(ModelBudgetExceededError):
            f.call()
        self.assertEqual(len(f.w.provider.calls), 1)

    def test_any_unexpected_error_inside_the_call_also_keeps_the_reservation(self):
        f = Fixture()
        f.w.provider.error = RuntimeError('bug in an adapter')
        with self.assertRaises(RuntimeError):
            f.call()
        self.assertEqual([record.status for record in f.records()], [CallStatus.UNKNOWN])

    def test_a_server_error_from_the_provider_is_unknown_and_the_tenant_sees_a_plain_bad_gateway(self):
        f = Fixture()
        f.w.provider.reply = ProviderReply(500, {'error': {'message': f'internal key {CANARY}'}})
        result = f.call()
        self.assertEqual(result.status, 502)
        self.assertNotIn(CANARY, json.dumps(result.body))
        self.assertEqual([record.status for record in f.records()], [CallStatus.UNKNOWN])

    def test_a_rejected_request_costs_nothing_and_the_provider_answer_is_passed_on(self):
        f = Fixture()
        body = {'error': {'message': 'invalid input', 'type': 'invalid_request_error'}}
        f.w.provider.reply = ProviderReply(400, body)
        result = f.call()
        self.assertEqual((result.status, dict(result.body)), (400, body))
        [record] = f.records()
        self.assertEqual((record.status, record.actual_micro_usd), (CallStatus.SETTLED, 0))
        self.assertEqual(f.usage().used_or_held_micro_usd, 0)

    def test_the_gateways_own_credentials_being_refused_never_reaches_the_tenant(self):
        f = Fixture()
        for status in (401, 403):
            with self.subTest(status=status):
                f.w.provider.reply = ProviderReply(status, {'error': {'message': f'Incorrect API key provided: {CANARY}'}})
                result = f.call()
                self.assertEqual(result.status, 502)
                self.assertNotIn(CANARY, json.dumps(result.body))

    def test_an_answer_without_usable_usage_keeps_the_reservation_as_unknown_but_is_still_returned(self):
        for usage in (None, {}, {'input_tokens': -1, 'output_tokens': 2}, {'input_tokens': 'x', 'output_tokens': 2},
                      {'input_tokens': True, 'output_tokens': 2}, {'input_tokens': 5}):
            with self.subTest(usage=usage):
                f = Fixture()
                body = {'id': 'resp_9', 'status': 'completed'}
                if usage is not None:
                    body['usage'] = usage
                f.w.provider.reply = ProviderReply(200, body)
                self.assertEqual(f.call().status, 200)
                self.assertEqual([record.status for record in f.records()], [CallStatus.UNKNOWN])

    def test_the_budget_rejection_does_not_hide_which_limit_was_reached(self):
        f = Fixture(limit=100)
        with self.assertRaises(ModelBudgetExceededError) as raised:
            f.call()
        self.assertIn('budget', str(raised.exception))


class ConcurrencyTest(unittest.TestCase):
    def test_calls_at_the_same_moment_cannot_take_more_than_the_budget(self):
        reserve = PRICE.reserve(request_size_bytes({**payload(), 'max_output_tokens': 1000}), 1000)
        f = Fixture(limit=reserve * 3, default_max_output_tokens=1000)
        gate = threading.Event()
        f.w.provider.before_answer = lambda _sent: gate.wait(5)
        outcomes, lock = [], threading.Lock()

        def run():
            try:
                f.call()
                outcome = 'ok'
            except ModelBudgetExceededError:
                outcome = 'over budget'
            with lock:
                outcomes.append(outcome)

        threads = [threading.Thread(target=run) for _ in range(8)]
        for thread in threads:
            thread.start()
        stop = time.monotonic() + 5
        while len(f.records()) < 8 and time.monotonic() < stop:  # until every call has been decided; three wait inside the provider
            time.sleep(0.01)
        self.assertEqual(len(f.records()), 8)
        self.assertEqual(f.usage().held_micro_usd, reserve * 3)
        gate.set()
        for thread in threads:
            thread.join(5)
        self.assertEqual((outcomes.count('ok'), outcomes.count('over budget')), (3, 5))
        self.assertEqual(len(f.w.provider.calls), 3)
        self.assertLessEqual(f.usage().used_or_held_micro_usd, reserve * 3)


if __name__ == '__main__':
    unittest.main()
