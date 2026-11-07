from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from langchain_core.messages import HumanMessage
from pydantic import ValidationError

from i4a_worker import AuthoringBudget, DraftPatchProposal


class TestAuthoringWorker(unittest.TestCase):
    def test_cancelled_request_never_invokes_a_new_model_call(self):
        client, trace, handler = Mock(), Mock(), Mock()
        client.request.side_effect = RuntimeError('authoring_cancelled_or_finished')
        middleware = AuthoringBudget(client, 'request', trace)
        with self.assertRaises(RuntimeError):
            middleware.wrap_model_call(SimpleNamespace(messages=[HumanMessage('synthetic')], system_message=None, tools=[]), handler)
        handler.assert_not_called()

    def test_provider_timeout_is_unknown_without_automatic_replay(self):
        client, trace, handler = Mock(), Mock(), Mock(side_effect=TimeoutError())
        client.request.return_value = {'call_ref': 'reserved'}
        middleware = AuthoringBudget(client, 'request', trace)
        with self.assertRaises(TimeoutError):
            middleware.wrap_model_call(SimpleNamespace(messages=[HumanMessage('synthetic')], system_message=None, tools=[]), handler)
        self.assertEqual(handler.call_count, 1)
        self.assertEqual(client.request.call_args.args, ('authoring/calls', 'reserved', 'unknown'))

    def test_schema_rejects_boolean_or_identity_injection(self):
        for value in ({'operations': [{'op': 'replace', 'path': '/nodes/1/config/top_k', 'value': True}], 'explanation': 'bad'},
                      {'operations': [{'op': 'replace', 'path': '/nodes/1/config/top_k', 'value': 1}], 'explanation': 'bad', 'tenant_id': 'other'}):
            with self.assertRaises(ValidationError):
                DraftPatchProposal.model_validate(value)


if __name__ == '__main__':
    unittest.main()
