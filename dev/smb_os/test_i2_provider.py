import hashlib
import tempfile
import unittest
from pathlib import Path

from synthetic_provider import SyntheticProvider, canonical


class TestSyntheticProvider(unittest.TestCase):
    def test_duplicate_request_returns_original_evidence_and_rejects_changed_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            provider = SyntheticProvider(Path(directory) / 'provider.sqlite', 'test-only-key')
            payload = {'tool_key': 'synthetic.spend', 'target_ref': 'synthetic-supplier',
                       'currency': 'KRW', 'amount_minor': '10000'}
            ticket = {'operation_ref': 'test-operation', 'dispatch_ref': 'test-dispatch',
                      'payload': payload, 'payload_hash': hashlib.sha256(canonical(payload).encode()).hexdigest(),
                      'dispatch_token': 'test-only-capability'}
            first = provider.execute(ticket)
            self.assertEqual(provider.execute(ticket, 'rejected'), first)
            self.assertEqual(provider.lookup('test-operation'), first)
            changed = dict(payload, amount_minor='20000')
            with self.assertRaisesRegex(ValueError, 'idempotency conflict'):
                provider.execute(dict(ticket, payload=changed, payload_hash=hashlib.sha256(canonical(changed).encode()).hexdigest()))
            self.assertEqual(provider.lookup('test-operation'), first)
            self.assertIsNone(provider.lookup('unknown-operation'))


if __name__ == '__main__':
    unittest.main()
