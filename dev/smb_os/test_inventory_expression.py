"""Safe expressions and actual installed SDK nested loop visits; explicitly simulated model/ERP."""

import copy
import json
from pathlib import Path
import tempfile
import unittest

from langgraph.checkpoint.memory import InMemorySaver
from pydantic import ValidationError

from agent_trace import ReceivedTrace
from inventory_graph_worker import build_graph
from inventory_expression_contract import (evaluate_expression, expression_tree, initial_context,
    loop_step, role_map, route_to_agent, template)
from inventory_authoring import InventoryGraphProposal, InventoryGraphProposalV2
from replenishment_worker import SERIALIZER
from test_inventory_control_worker import ControlClient, ControlModel
from test_inventory_graph_worker import FaultTrace, ProcessExit


class ExpressionClient(ControlClient):
    def __init__(self, action='order', context=None, count=0, cursor='start'):
        super().__init__(action)
        graph = template()
        self.run['facts']['workflow_asset']['definition'] = graph
        self.run['facts']['purchase'].update(ordered_qty=0, received_qty=0)
        self.run['workflow_control'] = {'cursor': cursor, 'entry_node_ref': cursor, 'epoch': count,
            'timer_count': count, 'case_kind': 'replenishment', 'loop_context': context or initial_context(graph)}
        self.run['workflow_control']['route'] = route_to_agent(graph, self.run['facts'], cursor, self.run['workflow_control']['loop_context'])


class ExpressionTests(unittest.TestCase):
    def test_boolean_money_and_parentheses_use_exact_typed_operands(self):
        facts = ExpressionClient().run['facts']
        result = evaluate_expression('(inventory.target - inventory.free) * policy.unit_price_minor <= 20000 and not policy.deadline_passed', facts)
        self.assertTrue(result['result'])
        self.assertEqual(result['inputs']['policy.unit_price_minor'], 1000)
        self.assertFalse(evaluate_expression('inventory.free >= 5 or delivery.pending_qty > 3', facts)['result'])
        facts['arrivals'] = [{'status': 'pending', 'quantity': '6'}]
        self.assertTrue(evaluate_expression('delivery.pending_count == 1 and delivery.pending_qty == 6', facts)['result'])

    def test_untrusted_code_unknown_fields_types_and_unbounded_syntax_are_rejected(self):
        for expression in ['__import__("os")', 'inventory.__class__ == None', 'inventory["free"] < 12',
                           'sum([1,2]) > 0', 'inventory.free / 0 > 0', '2 ** 100 > 1', 'True + 1 > 0',
                           'inventory.free == "2"', 'inventory.free', '1.2 < 2', 'unknown == None',
                           'x' * 257, '(' * 200 + 'True' + ')' * 200]:
            with self.subTest(expression=expression[:40]), self.assertRaises(ValueError):
                expression_tree(expression)

    def test_nested_rechecks_reset_only_child_and_keep_four_global_slots(self):
        graph, facts = template(), ExpressionClient().run['facts']
        facts['purchase'].update(state='purchase', outstanding_qty=10)
        facts['inventory']['new_order_qty'] = 0
        frames = {'outer_loop': 1, 'inner_loop': 0}
        observed = []
        for _ in range(4):
            route = route_to_agent(graph, facts, 'inner_loop', initial_context(graph, frames, True))
            self.assertIsNone(route['agent_ref'])
            frames = route['loop_context_after']['frames']
            observed.append((frames['outer_loop'], frames['inner_loop']))
        self.assertEqual(observed, [(1, 1), (1, 2), (2, 1), (2, 2)])

    def test_official_sdk_runs_three_loop_visits_at_rollover_and_recovers_same_visit(self):
        context = {'frames': {'outer_loop': 1, 'inner_loop': 2}, 'advance': True}
        client = ExpressionClient('complete', context, 3, 'inner_loop')
        saver = InMemorySaver(serde=SERIALIZER)
        with tempfile.TemporaryDirectory() as directory:
            trace = FaultTrace(client, 'run', Path(directory), node='inner_loop')
            graph = build_graph(client, client.run, trace, saver, model=ControlModel(action='complete'))
            config = {'configurable': {'thread_id': 'nested-restart'}, 'callbacks': [trace], 'recursion_limit': 48}
            with self.assertRaises(ProcessExit):
                graph.invoke({'evidence': {}}, config, durability='sync')
            state = graph.invoke(None, config, durability='sync')
            ends = [event['payload'] for event in client.events if event['payload'].get('phase') == 'workflow.node.end']
            self.assertEqual([(item['node_ref'], item['visit'], item['output']['port']) for item in ends if item['node_kind'] == 'loop'],
                             [('inner_loop', 1, 'exhausted'), ('outer_loop', 1, 'body'), ('inner_loop', 2, 'body')])
            self.assertEqual(state['loop_context']['frames'], {'outer_loop': 2, 'inner_loop': 1})
            self.assertEqual(client.calls.count('reserved'), 1)
            self.assertEqual(client.effects, 1)
            model_input = next(event['payload'] for event in client.events if event['kind'] == 'model.input')
            user, = [json.loads(message['content']) for batch in model_input['messages'] for message in batch if message['role'] in ('human', 'user')]
            self.assertEqual(user['selected_branches']['inner_loop']['frames_after'], {'outer_loop': 2, 'inner_loop': 1})

    def test_three_nested_headers_have_independent_carries(self):
        graph = template()
        graph['nodes'].insert(2, {'id': 'middle', 'kind': 'loop', 'config': {'parent_loop': 'outer_loop', 'max_iterations': 2}})
        next(node for node in graph['nodes'] if node['id'] == 'inner_loop')['config']['parent_loop'] = 'middle'
        for edge in graph['edges']:
            if edge['from'] == 'outer_loop' and edge['port'] == 'body':
                edge['to'] = 'middle'
            if edge['from'] == 'inner_loop' and edge['port'] == 'exhausted':
                edge['to'] = 'middle'
        graph['edges'] += [{'from': 'middle', 'port': 'body', 'to': 'inner_loop'}, {'from': 'middle', 'port': 'exhausted', 'to': 'outer_loop'}]
        facts = ExpressionClient().run['facts']
        context = initial_context(graph, {'outer_loop': 1, 'middle': 2, 'inner_loop': 2}, True)
        route = route_to_agent(graph, facts, 'inner_loop', context)
        self.assertEqual(route['loop_context_after']['frames'], {'outer_loop': 2, 'middle': 1, 'inner_loop': 1})

    def test_new_proposals_accept_nested_graph_and_historical_profile_does_not(self):
        proposal = {'kind': 'inventory_graph', 'outcome': 'ready', 'definition': template(), 'explanation': 'Explicit fixture.'}
        self.assertEqual(InventoryGraphProposal.model_validate(proposal).model_dump(by_alias=True), proposal)
        with self.assertRaises(ValidationError):
            InventoryGraphProposalV2.model_validate(proposal)
        invalid = copy.deepcopy(proposal)
        invalid['definition']['nodes'][1]['config']['max_iterations'] = True
        with self.assertRaises(ValidationError):
            InventoryGraphProposal.model_validate(invalid)

    def test_actual_rejected_read_swap_and_corrected_replacement(self):
        from verify_studio_expression import normalized_graph
        bad = json.loads((Path(__file__).parent / 'fixtures/expression-duplicate-read-edge.json').read_text(encoding='utf-8'))
        self.assertEqual((len(bad['nodes']), len(bad['edges'])), (15, 22))
        with self.assertRaises(AssertionError):
            normalized_graph(bad)
        fixed = copy.deepcopy(bad)
        fixed['edges'] = [edge for edge in fixed['edges'] if edge['from'] not in ('inventory', 'policy')]
        fixed['edges'] += [{'from': 'policy', 'port': 'success', 'to': 'inventory'},
                           {'from': 'inventory', 'port': 'success', 'to': 'stock_condition'}]
        self.assertEqual(len(normalized_graph(fixed)['edges']), 21)


if __name__ == '__main__':
    unittest.main()
