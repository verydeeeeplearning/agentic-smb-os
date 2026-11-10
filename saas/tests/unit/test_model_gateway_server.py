"""The gateway's HTTP edge on a real local socket, with the use case built from fake ports.

It maps the use case's results and errors to what an OpenAI client expects, and it is the only place that reads bearer
tokens from headers. It must never echo a token or a request body."""

import http.client
import json
import logging
import threading
import unittest

from saas.application.errors import ProviderUnavailableError
from saas.infrastructure.model_gateway_server import ModelGatewayServer
from saas.tests.fakes import World
from saas.tests.wiring import open_gateway_account, relay_model_call

TOKEN = 'tok-cafe1-CANARY-0123456789'


class GatewayHttpTest(unittest.TestCase):
    def setUp(self):
        self.w = World()
        open_gateway_account(self.w, token=TOKEN, limit=1_000_000)
        self.server = ModelGatewayServer(relay_model_call(self.w), host='127.0.0.1', port=0)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.close)
        self.port = self.server.address[1]

    def request(self, method='POST', path='/v1/responses', body=None, headers=None, raw=None, token=TOKEN):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        self.addCleanup(connection.close)
        sent = dict(headers or {})
        if token is not None:
            sent.setdefault('Authorization', f'Bearer {token}')
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        if data is not None:
            sent.setdefault('Content-Type', 'application/json')
        connection.request(method, path, body=data, headers=sent)
        response = connection.getresponse()
        text = response.read()
        return response.status, dict(response.getheaders()), (json.loads(text) if text else None)

    def call(self, **options):
        return self.request(body=options.pop('body', {'model': 'gpt-6-luna', 'input': 'hello'}), **options)

    def test_a_valid_call_returns_the_providers_answer_with_status_200(self):
        status, headers, body = self.call()
        self.assertEqual((status, body['id'], headers['Content-Type']), (200, 'resp_1', 'application/json'))

    def test_the_provider_receives_the_payload_but_never_the_tenants_token(self):
        self.call()
        self.assertEqual(self.w.provider.calls[0]['input'], 'hello')
        self.assertNotIn(TOKEN, json.dumps(self.w.provider.calls[0]))

    def test_a_missing_or_malformed_or_unknown_token_is_401_in_the_openai_error_shape(self):
        cases = [dict(token=None), dict(token='tok-unknown'), dict(token=None, headers={'Authorization': 'Basic abc'}),
                 dict(token=None, headers={'Authorization': 'Bearer'}), dict(token=None, headers={'Authorization': 'Bearer '}),
                 dict(token=None, headers={'Authorization': 'bearer ' + TOKEN + ' extra'})]
        for options in cases:
            with self.subTest(options=options):
                status, _, body = self.call(**options)
                self.assertEqual((status, body['error']['code']), (401, 'invalid_api_key'))
        self.assertEqual(self.w.provider.calls, [])

    def test_the_word_bearer_may_be_written_in_any_case(self):
        status, _, _ = self.call(token=None, headers={'Authorization': 'bearer ' + TOKEN})
        self.assertEqual(status, 200)

    def test_a_suspended_tenant_gets_403(self):
        self.w.gateway.set_active('cafe1', False)
        status, _, body = self.call()
        self.assertEqual((status, body['error']['code']), (403, 'tenant_suspended'))

    def test_an_unpriced_model_and_a_malformed_request_get_400(self):
        status, _, body = self.call(body={'model': 'gpt-unknown', 'input': 'x'})
        self.assertEqual((status, body['error']['code']), (400, 'model_not_found'))
        for payload in ({'model': 'gpt-6-luna', 'stream': True}, {'input': 'x'}, ['list']):
            with self.subTest(payload=payload):
                status, _, body = self.call(body=payload)
                self.assertEqual((status, body['error']['code']), (400, 'invalid_request'))

    def test_a_body_that_is_not_json_gets_400_and_the_text_is_not_echoed(self):
        status, _, body = self.request(raw=b'{"model": "gpt-6-luna", "secret-looking-text": ', headers={'Content-Type': 'application/json'})
        self.assertEqual((status, body['error']['code']), (400, 'invalid_request'))
        self.assertNotIn('secret-looking-text', json.dumps(body))

    def test_a_tenant_over_its_budget_gets_429_and_is_told_not_to_retry(self):
        self.w.gateway.set_limit('cafe1', 1)
        status, headers, body = self.call()
        self.assertEqual((status, body['error']['code'], headers['x-should-retry']), (429, 'insufficient_quota', 'false'))
        self.assertEqual(self.w.provider.calls, [])

    def test_a_provider_that_does_not_answer_gets_502(self):
        self.w.provider.error = ProviderUnavailableError('timeout')
        status, _, body = self.call()
        self.assertEqual((status, body['error']['type']), (502, 'bad_gateway'))

    def test_an_unexpected_error_gets_a_plain_500_that_says_nothing_about_the_cause(self):
        self.w.provider.error = RuntimeError('database password is hunter2')
        with self.assertLogs('saas.infrastructure.model_gateway_server', level=logging.ERROR) as logs:
            status, _, body = self.call()
        self.assertEqual((status, body['error']['code']), (500, 'internal_error'))
        self.assertNotIn('hunter2', json.dumps(body))
        self.assertNotIn(TOKEN, ' '.join(logs.output))

    def test_a_body_above_the_limit_gets_413_without_being_read_into_the_use_case(self):
        small = ModelGatewayServer(relay_model_call(self.w), host='127.0.0.1', port=0, max_body_bytes=100)
        threading.Thread(target=small.serve_forever, daemon=True).start()
        self.addCleanup(small.close)
        connection = http.client.HTTPConnection('127.0.0.1', small.address[1], timeout=5)
        self.addCleanup(connection.close)
        connection.request('POST', '/v1/responses', body=json.dumps({'model': 'gpt-6-luna', 'input': 'x' * 500}),
                           headers={'Authorization': f'Bearer {TOKEN}', 'Content-Type': 'application/json'})
        self.assertEqual(connection.getresponse().status, 413)
        self.assertEqual(self.w.provider.calls, [])

    def test_a_request_without_a_length_gets_411(self):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        self.addCleanup(connection.close)
        connection.putrequest('POST', '/v1/responses')
        connection.putheader('Authorization', f'Bearer {TOKEN}')
        connection.endheaders()
        self.assertEqual(connection.getresponse().status, 411)

    def test_only_the_responses_path_with_post_is_served(self):
        self.assertEqual(self.request('GET', '/v1/responses')[0], 405)
        self.assertEqual(self.request('PUT', '/v1/responses', body={})[0], 405)
        for path in ('/v1/chat/completions', '/v1/models', '/', '/v1/responses/abc', '/v1/responses/../models'):
            with self.subTest(path=path):
                self.assertEqual(self.request('POST', path, body={'model': 'gpt-6-luna'})[0], 404)
        self.assertEqual(self.w.provider.calls, [])

    def test_a_query_string_does_not_change_the_route(self):
        self.assertEqual(self.call(path='/v1/responses?api-version=1')[0], 200)

    def test_the_health_check_needs_no_token_and_shows_nothing_about_tenants(self):
        status, _, body = self.request('GET', '/healthz', token=None)
        self.assertEqual((status, body), (200, {'status': 'ok'}))

    def test_no_response_ever_contains_the_token(self):
        for options in (dict(), dict(body={'model': 'x'}), dict(token='tok-unknown')):
            _, headers, body = self.call(**options)
            self.assertNotIn(TOKEN, json.dumps([headers, body]))

    def test_calls_from_two_threads_are_both_served(self):
        results = []

        def run():
            results.append(self.call()[0])

        threads = [threading.Thread(target=run) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(results, [200] * 4)

    def test_the_server_refuses_to_listen_on_a_public_address_unless_asked(self):
        with self.assertRaises(ValueError):
            ModelGatewayServer(relay_model_call(self.w), host='0.0.0.0', port=0)
        public = ModelGatewayServer(relay_model_call(self.w), host='0.0.0.0', port=0, allow_remote=True)
        public.close()


if __name__ == '__main__':
    unittest.main()
