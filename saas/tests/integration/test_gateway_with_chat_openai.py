"""The gateway as the workers will use it: the real langchain_openai client (Responses API) -> gateway -> provider adapter -> stand-in provider.

Nothing here reaches a real model provider. What it proves is that the client the workers use accepts the gateway's
answers and errors, that the provider key stays on the gateway's side, and that the ledger records what the client caused.
Skipped when langchain_openai is not installed (run it with the agent virtual environment)."""

import threading
import unittest

from saas.application.relay_model_call import RelayModelCall
from saas.domain.gateway_account import BuildLimits
from saas.domain.model_usage import CallStatus, Purpose
from saas.domain.secret import Secret
from saas.infrastructure.model_gateway_server import ModelGatewayServer
from saas.infrastructure.openai_responses_provider import OpenAiResponsesProvider
from saas.tests.fake_upstream import FakeUpstream
from saas.tests.fakes import World
from saas.tests.wiring import PRICES, open_gateway_account

try:
    import openai
    from langchain_core.tools import tool
    from langchain_openai import ChatOpenAI
except ImportError:  # the system Python has no LangChain
    ChatOpenAI = None

TOKEN = 'tok-cafe1-CANARY-0123456789'
PROVIDER_KEY = 'sk-PROVIDER-CANARY-0123456789'


@unittest.skipIf(ChatOpenAI is None, 'langchain_openai is not installed in this Python')
class ChatOpenAiThroughGatewayTest(unittest.TestCase):
    def setUp(self):
        self.upstream = FakeUpstream()
        self.upstream.__enter__()
        self.addCleanup(self.upstream.__exit__)
        self.w = World()
        open_gateway_account(self.w, token=TOKEN, limit=1_000_000)
        provider = OpenAiResponsesProvider(base_url=self.upstream.base_url, key=Secret(PROVIDER_KEY), timeout=(2, 10))
        relay = RelayModelCall(self.w.gateway, self.w.ledger, provider, self.w.clock, self.w.ids, PRICES)
        self.server = ModelGatewayServer(relay, host='127.0.0.1', port=0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.close)
        self.url = f'http://127.0.0.1:{self.server.address[1]}/v1'

    def model(self, token=TOKEN, **options):
        settings = dict(model='gpt-6-luna', api_key=token, base_url=self.url, use_responses_api=True, reasoning={'effort': 'none'},
                        max_tokens=300, max_retries=0, timeout=30, store=False, model_kwargs={'parallel_tool_calls': False})
        settings.update(options)
        return ChatOpenAI(**settings)

    def test_a_worker_style_call_gets_the_answer_and_the_ledger_records_its_cost(self):
        reply = self.model().invoke('say ready')
        self.assertIn('ready', str(reply.content))
        [(path, headers, body)] = self.upstream.requests
        self.assertEqual(path, '/v1/responses')
        self.assertEqual(headers['Authorization'], f'Bearer {PROVIDER_KEY}')  # the provider key, never the tenant's token
        self.assertEqual((body['model'], body['max_output_tokens']), ('gpt-6-luna', 300))
        [record] = self.w.ledger._calls.values()
        self.assertEqual((record.status, record.input_tokens, record.output_tokens, record.actual_micro_usd),
                         (CallStatus.SETTLED, 120, 15, PRICES['gpt-6-luna'].cost(120, 15)))

    def test_neither_secret_crosses_to_the_other_side(self):
        self.model().invoke('say ready')
        [(_, headers, body)] = self.upstream.requests
        self.assertNotIn(TOKEN, repr((headers, body)))

    def test_function_tools_pass_through(self):
        @tool
        def lookup(sku: str) -> str:
            """Look up a product by sku."""
            return sku

        self.model().bind_tools([lookup]).invoke('find A1')
        [(_, _, body)] = self.upstream.requests
        self.assertEqual([item['type'] for item in body['tools']], ['function'])

    def test_a_wrong_token_is_an_authentication_error_for_the_client(self):
        with self.assertRaises(openai.AuthenticationError):
            self.model(token='tok-unknown').invoke('x')
        self.assertEqual(self.upstream.requests, [])

    def test_a_suspended_tenant_is_a_permission_error_for_the_client(self):
        self.w.gateway.set_active('cafe1', False)
        with self.assertRaises(openai.PermissionDeniedError):
            self.model().invoke('x')

    def test_a_tenant_over_budget_gets_one_rate_limit_error_and_the_client_does_not_retry(self):
        self.w.gateway.set_limit('cafe1', 1)
        with self.assertRaises(openai.RateLimitError):
            self.model(max_retries=2).invoke('x')  # the client's default would retry; the gateway tells it not to
        statuses = [record.status for record in self.w.ledger._calls.values()]
        self.assertEqual(statuses, [CallStatus.REJECTED])
        self.assertEqual(self.upstream.requests, [])

    def test_a_build_cap_blocks_one_build_call_and_keeps_operations_available(self):
        token = 'build-cafe1'
        self.assertTrue(self.w.gateway.issue_build_token('cafe1', lambda: Secret(token)))
        self.w.gateway.set_build_limits('cafe1', BuildLimits(0, 1))
        with self.assertRaises(openai.RateLimitError):
            self.model(token=token, max_retries=2).invoke('x')
        self.model().invoke('say ready')
        self.assertEqual(len(self.upstream.requests), 1)
        self.assertEqual([(record.purpose, record.status) for record in self.w.ledger._calls.values()],
                         [(Purpose.BUILD, CallStatus.REJECTED), (Purpose.OPERATIONS, CallStatus.SETTLED)])

    def test_a_provider_failure_reaches_the_client_as_a_server_error_without_the_providers_text(self):
        self.upstream.status = 500
        self.upstream.body = {'error': {'message': f'upstream trouble {PROVIDER_KEY}'}}
        with self.assertRaises(openai.InternalServerError) as raised:
            self.model().invoke('x')
        self.assertNotIn(PROVIDER_KEY, str(raised.exception))
        [record] = self.w.ledger._calls.values()
        self.assertEqual(record.status, CallStatus.UNKNOWN)


if __name__ == '__main__':
    unittest.main()
