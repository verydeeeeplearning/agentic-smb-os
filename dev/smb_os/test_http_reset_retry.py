"""Retry rule for HTTP tests that lose a response to a TCP reset. Pure Python, no Odoo and no network.

Odoo rejects some requests (for example a JSON body sent to a CSRF-protected http route) before it reads the
body and then closes the socket. Windows turns that close into a reset, and the client can lose the response.
The rejection itself is deterministic, so repeating the request is safe for tests that expect a rejection."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'custom_addons/agentic_smb/tests'))

import reset_retry as retry


def windows_reset():
    return ConnectionResetError(10054, 'An existing connection was forcibly closed by the remote host')


class WrappedError(Exception):
    """Stands in for requests' ChunkedEncodingError: the reset is only found through the cause or context chain."""


class ResetDetectionTests(unittest.TestCase):
    def test_a_plain_connection_reset_is_detected(self):
        self.assertTrue(retry.is_connection_reset(windows_reset()))

    def test_a_reset_wrapped_by_another_exception_is_detected(self):
        try:
            try:
                raise windows_reset()
            except ConnectionResetError as error:
                raise WrappedError('Connection broken') from error
        except WrappedError as wrapped:
            self.assertTrue(retry.is_connection_reset(wrapped))

    def test_a_reset_kept_only_as_context_is_detected(self):
        try:
            try:
                raise windows_reset()
            except ConnectionResetError:
                raise WrappedError('Connection aborted')
        except WrappedError as wrapped:
            self.assertTrue(retry.is_connection_reset(wrapped))

    def test_a_reset_passed_as_an_argument_is_detected(self):
        self.assertTrue(retry.is_connection_reset(WrappedError('Connection aborted.', windows_reset())))

    def test_the_windows_error_code_in_the_message_is_enough(self):
        self.assertTrue(retry.is_connection_reset(WrappedError("('Connection aborted.', ConnectionResetError(10054, 'x'))")))

    def test_other_errors_are_not_resets(self):
        for error in (ValueError('bad'), TimeoutError('timed out'), ConnectionRefusedError(10061, 'refused'), AssertionError('400 != 200')):
            with self.subTest(error=error):
                self.assertFalse(retry.is_connection_reset(error))

    def test_a_cycle_in_the_exception_chain_does_not_loop(self):
        first, second = WrappedError('a'), WrappedError('b')
        first.__context__, second.__context__ = second, first
        self.assertFalse(retry.is_connection_reset(first))


class CallWithResetRetryTests(unittest.TestCase):
    def flaky(self, failures, result='ok'):
        calls = []

        def call():
            calls.append(1)
            if len(calls) <= failures:
                raise windows_reset()
            return result
        return call, calls

    def test_a_call_that_works_runs_once(self):
        call, calls = self.flaky(0)
        self.assertEqual(retry.call_with_reset_retry(call), 'ok')
        self.assertEqual(len(calls), 1)

    def test_a_reset_is_retried_and_reported(self):
        call, calls = self.flaky(1)
        seen = []
        self.assertEqual(retry.call_with_reset_retry(call, on_retry=lambda attempt, error: seen.append(attempt)), 'ok')
        self.assertEqual((len(calls), seen), (2, [1]))

    def test_retries_are_bounded_and_the_last_reset_is_raised(self):
        call, calls = self.flaky(10)
        with self.assertRaises(ConnectionResetError):
            retry.call_with_reset_retry(call, retries=2)
        self.assertEqual(len(calls), 3)

    def test_other_errors_are_not_retried(self):
        calls = []

        def call():
            calls.append(1)
            raise ValueError('not a reset')
        with self.assertRaises(ValueError):
            retry.call_with_reset_retry(call)
        self.assertEqual(len(calls), 1)

    def test_zero_retries_means_one_attempt(self):
        call, calls = self.flaky(1)
        with self.assertRaises(ConnectionResetError):
            retry.call_with_reset_retry(call, retries=0)
        self.assertEqual(len(calls), 1)

    def test_a_negative_retry_count_is_rejected(self):
        with self.assertRaises(ValueError):
            retry.call_with_reset_retry(lambda: 'ok', retries=-1)


if __name__ == '__main__':
    unittest.main()
