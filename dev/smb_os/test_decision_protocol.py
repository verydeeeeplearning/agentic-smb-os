"""The model part is exact and the server owns its context."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = spec_from_file_location('smb_decision_protocol', ROOT / 'custom_addons/agentic_smb/decision_protocol.py')
protocol = module_from_spec(spec)
spec.loader.exec_module(protocol)


class DecisionProtocolTest(unittest.TestCase):
    def test_only_the_exact_tool_call_counts(self):
        summary = {'summary': '차이가 있습니다.'}
        messages = [{'tool_calls': [{'name': 'PackDecision', 'args': summary}]},
                    {'tool_calls': [{'name': 'AnotherDecision', 'args': summary}]}]
        self.assertEqual(protocol.tool_matches(messages, 'PackDecision', summary), 1)
        self.assertEqual(protocol.tool_matches(messages, 'PackDecision', {'summary': '이전 결과'}), 0)
        self.assertEqual(protocol.tool_matches(messages + messages, 'PackDecision', summary), 2)
        self.assertEqual(protocol.tool_matches([{'tool_calls': 3}], 'PackDecision', summary), 0)
        boolean = [{'tool_calls': [{'name': 'PortfolioChoice', 'args': {'supplier_id': True}}]}]
        self.assertEqual(protocol.tool_matches(boolean, 'PortfolioChoice', {'supplier_id': 1}), 0)
