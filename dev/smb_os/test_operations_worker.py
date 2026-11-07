import unittest
from unittest.mock import patch

from pydantic import ValidationError

from i2_worker import ControlClient
from i7_worker import OperationsClient, OperationsDecision


class OperationsWorkerTests(unittest.TestCase):
    def test_shared_trace_and_budget_routes_remain_separate_from_business_goals(self):
        client = OperationsClient({})
        client.current_run = 'ops-run'
        with patch.object(ControlClient, 'request', return_value={}) as request:
            client.request('sdk/runs', 'ops-run', 'event', {'kind': 'checkpoint'}, 'key')
            self.assertEqual(request.call_args.args, ('operations/runs', 'ops-run', 'event', {'kind': 'checkpoint'}, 'key', 'operations_worker'))
            client.request('sdk/calls', 'model-call', 'settle', {'input_tokens': 12})
            self.assertEqual(request.call_args.args[3], {'input_tokens': 12, 'call_ref': 'model-call'})
            client.call('worker', 'connection', 'renew', {})
            self.assertEqual(request.call_args.args[:3], ('operations/runs', 'ops-run', 'read'))
        with self.assertRaises(RuntimeError):
            client.request('executor/operations', 'financial-op', 'dispatch')

    def test_result_schema_rejects_unsupported_health_and_numeric_amounts(self):
        value = {'connection_ref': 'c', 'window_ref': 'w', 'health': 'healthy', 'approved_amount_minor': '10000',
                 'cancelled_amount_minor': '2000', 'summary': '공개 규격 가상 매장입니다.', 'evidence_refs': ['c', 'w']}
        self.assertEqual(OperationsDecision(**value).cancelled_amount_minor, '2000')
        for change in ({'health': 'live_accepted'}, {'approved_amount_minor': 10000}, {'cancelled_amount_minor': '-1'}, {'write_payment': True}):
            with self.assertRaises(ValidationError):
                OperationsDecision(**dict(value, **change))


if __name__ == '__main__':
    unittest.main()
