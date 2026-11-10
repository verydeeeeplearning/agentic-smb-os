"""The provider adapter against a local stand-in server: what it sends, what it returns and what it never lets out."""

import tempfile
import unittest
from pathlib import Path

from saas.application.errors import MissingSecretError, ProviderUnavailableError
from saas.domain.secret import Secret
from saas.infrastructure.openai_responses_provider import OpenAiResponsesProvider, read_api_key
from saas.tests.fake_upstream import FULL_REPLY, FakeUpstream

KEY = 'sk-PROVIDER-CANARY-0123456789'


class ProviderTest(unittest.TestCase):
    def setUp(self):
        self.upstream = FakeUpstream()
        self.upstream.__enter__()
        self.addCleanup(self.upstream.__exit__)
        self.provider = OpenAiResponsesProvider(base_url=self.upstream.base_url, key=Secret(KEY), timeout=(2, 2))

    def test_the_request_goes_to_the_responses_endpoint_with_the_gateways_own_key_and_the_body_unchanged(self):
        reply = self.provider.respond({'model': 'gpt-6-luna', 'input': 'hello', 'max_output_tokens': 50})
        [(path, headers, body)] = self.upstream.requests
        self.assertEqual(path, '/v1/responses')
        self.assertEqual(headers['Authorization'], f'Bearer {KEY}')
        self.assertEqual(body, {'model': 'gpt-6-luna', 'input': 'hello', 'max_output_tokens': 50})
        self.assertEqual((reply.status, reply.body['id'], reply.body['usage']['input_tokens']), (200, 'resp_fake_1', 120))

    def test_any_http_answer_is_returned_with_its_status(self):
        self.upstream.status, self.upstream.body = 400, {'error': {'message': 'bad', 'type': 'invalid_request_error'}}
        reply = self.provider.respond({'model': 'm'})
        self.assertEqual((reply.status, reply.body['error']['message']), (400, 'bad'))

    def test_an_answer_that_is_not_a_json_object_counts_as_no_answer(self):
        for raw in (b'<html>gateway timeout</html>', b'[1, 2]', b'', b'null'):
            with self.subTest(raw=raw):
                self.upstream.raw = raw
                with self.assertRaises(ProviderUnavailableError):
                    self.provider.respond({'model': 'm'})

    def test_a_server_that_is_not_there_counts_as_no_answer_and_the_error_text_has_no_key(self):
        provider = OpenAiResponsesProvider(base_url='http://127.0.0.1:1/v1', key=Secret(KEY), timeout=(1, 1))
        with self.assertRaises(ProviderUnavailableError) as raised:
            provider.respond({'model': 'm'})
        self.assertNotIn(KEY, str(raised.exception))

    def test_a_slow_server_counts_as_no_answer(self):
        self.upstream.delay = 1.5
        provider = OpenAiResponsesProvider(base_url=self.upstream.base_url, key=Secret(KEY), timeout=(1, 0.3))
        with self.assertRaises(ProviderUnavailableError):
            provider.respond({'model': 'm'})

    def test_redirects_are_not_followed_so_the_key_cannot_be_sent_elsewhere(self):
        with FakeUpstream() as elsewhere:
            self.upstream.status, self.upstream.body = 307, {'error': {'message': 'moved'}}
            self.upstream.extra_headers = {'Location': elsewhere.base_url + '/responses'}
            reply = self.provider.respond({'model': 'm'})
            self.assertEqual(reply.status, 307)
            self.assertEqual(elsewhere.requests, [])

    def test_the_provider_must_be_https_unless_it_is_on_this_machine(self):
        for url in ('http://api.example.com/v1', 'ftp://api.example.com/v1', 'api.example.com/v1', 'https://user:pw@api.example.com/v1'):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    OpenAiResponsesProvider(base_url=url, key=Secret(KEY))
        OpenAiResponsesProvider(base_url='https://api.openai.com/v1', key=Secret(KEY))
        OpenAiResponsesProvider(base_url='http://127.0.0.1:9/v1', key=Secret(KEY))

    def test_the_reply_fixture_has_the_shape_the_application_reads(self):
        self.assertEqual(sorted(FULL_REPLY['usage']), ['input_tokens', 'input_tokens_details', 'output_tokens',
                                                        'output_tokens_details', 'total_tokens'])


class ReadApiKeyTest(unittest.TestCase):
    def write(self, text, encoding='utf-8'):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / 'model.env'
        path.write_bytes(text.encode(encoding))
        return path

    def test_the_key_is_read_from_a_dotenv_style_file_with_quotes_and_a_byte_order_mark_removed(self):
        for text in ('OPENAI_API_KEY=abc123\n', 'OTHER=1\nOPENAI_API_KEY="abc123"\n', "OPENAI_API_KEY='abc123'", '﻿OPENAI_API_KEY = abc123\r\n'):
            with self.subTest(text=text):
                self.assertEqual(read_api_key(self.write(text)).reveal(), 'abc123')

    def test_a_file_without_the_key_or_with_an_empty_one_is_reported_without_quoting_the_file(self):
        for text in ('', 'OTHER=1\n', 'OPENAI_API_KEY=\n', 'OPENAI_API_KEY_OLD=abc\n'):
            with self.subTest(text=text):
                with self.assertRaises(MissingSecretError) as raised:
                    read_api_key(self.write(text))
                self.assertNotIn('abc', str(raised.exception))

    def test_a_missing_file_is_reported(self):
        with self.assertRaises(MissingSecretError):
            read_api_key(Path(tempfile.gettempdir()) / 'smb-os-no-such-model.env')

    def test_the_returned_key_never_prints(self):
        self.assertNotIn('abc123', repr(read_api_key(self.write('OPENAI_API_KEY=abc123'))))


if __name__ == '__main__':
    unittest.main()
