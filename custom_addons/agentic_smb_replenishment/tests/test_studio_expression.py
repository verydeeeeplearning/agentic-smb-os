"""Native ERP and trace contracts with explicitly simulated inference receipts."""
import copy
import json
from datetime import timedelta
from uuid import uuid4

from odoo.tests import tagged
from odoo.addons.agentic_smb.models.control_record import ControlError, now
from ..inventory_expression_contract import evaluate_condition, template
from ..models.studio_expression_compiler import compile_definition
from ..models.studio_authoring import INVENTORY_AUTHORING_PROFILE_V2
from .common import ReplenishmentCommon
from .test_studio_control import StudioControlFixture
from .test_studio_authoring import StudioAuthoringFixture


class ExpressionFixture(StudioControlFixture):
    def expression_trial(self, draft=None, **kwargs):
        return self.control_trial(draft or self.control_draft(template()), **kwargs)

    def selected_trace(self, run, decision, **kwargs):
        nodes = {node['id']: node for node in run.facts['workflow_asset']['definition']['nodes']}
        visits, loop_index = {}, 0
        for ref in run.workflow_control['route']['node_refs']:
            node = nodes[ref]
            visits[ref] = visits.get(ref, 0) + 1
            header = {'node_ref': ref, 'node_kind': node['kind'], 'workflow_control': run.workflow_control, 'visit': visits[ref]}
            run._log('checkpoint', dict(header, phase='workflow.node.start'), str(uuid4()))
            output = {}
            if node['kind'] == 'loop':
                output = run.workflow_control['route']['loop_steps'][loop_index]
                loop_index += 1
            elif node['kind'] == 'condition':
                output = evaluate_condition(node, run.facts)
            elif node['kind'] == 'read':
                run._log('tool.end', {'result': {'name': node['config']['tool_key'],
                    'content': json.dumps(run.facts), 'tool_call_id': 'explicit-fixture-' + ref}}, str(uuid4()))
            elif node['kind'] == 'agent':
                call = run._reserve(str(uuid4()))
                call._settle(100, 20, 'resp_unit_expression_' + uuid4().hex)
                run._log('model.input', {'call_ref': call.public_id, 'messages': [[{
                    'role': 'human', 'content': json.dumps({'evidence': run.facts,
                        'workflow_control': run.workflow_control, 'fixture': 'SIMULATED MODEL; NO PROVIDER CALLED'})}]]}, str(uuid4()))
                run._log('model.output', {'call_ref': call.public_id, 'response_id': call.response_id,
                    'input_tokens': 100, 'output_tokens': 20, 'message': {'tool_calls': [
                        {'name': 'ReplenishmentDecision', 'args': decision}]}}, str(uuid4()))
            run._log('checkpoint', dict(header, phase='workflow.node.end', output=output), str(uuid4()))

    def close_segment(self, run, decision, *, finish=True):
        roles = run.facts['workflow_asset']['node_roles']
        for kind in ('action', 'verify', 'wait'):
            ref = roles[kind]
            header = {'node_ref': ref, 'node_kind': kind, 'workflow_control': run.workflow_control, 'visit': 1}
            run._log('checkpoint', dict(header, phase='workflow.node.start'), str(uuid4()))
            output = run._apply(decision) if kind == 'action' else run._verify_effect() if kind == 'verify' else run._park(ref, str(uuid4()))
            run._log('checkpoint', dict(header, phase='workflow.node.end', output=output), str(uuid4()))
        if run.park_receipt['port'] in ('done', 'exhausted'):
            header = {'node_ref': roles['end'], 'node_kind': 'end', 'workflow_control': run.workflow_control, 'visit': 1}
            for phase in ('workflow.node.start', 'workflow.node.end'):
                run._log('checkpoint', dict(header, phase=phase, output={}), str(uuid4()))
        if finish:
            run._finish('verified', decision)
        return run


@tagged('post_install', '-at_install')
class TestInventoryExpression(ExpressionFixture, ReplenishmentCommon):
    def test_schema5_compilation_and_native_snapshot(self):
        graph, fingerprint = compile_definition(template())
        self.assertEqual((graph['schema_version'], len(graph['nodes']), len(graph['edges'])), (5, 15, 21))
        self.assertEqual(len(fingerprint), 64)
        _draft, report, task = self.expression_trial()
        self.assertEqual(report.compiler_version, 'native-inventory-3')
        self.assertEqual(task._facts()['workflow_asset']['compiler_version'], report.compiler_version)

    def test_invalid_expressions_crossing_loops_and_bad_limits_are_rejected(self):
        mutations = [lambda graph: graph['nodes'][5]['config'].update(expression='__import__("os")'),
            lambda graph: graph['nodes'][5]['config'].update(expression='inventory.unknown > 0'),
            lambda graph: graph['nodes'][1]['config'].update(parent_loop='inner_loop'),
            lambda graph: graph['nodes'][1]['config'].update(max_iterations=True),
            lambda graph: graph['nodes'][1]['config'].update(max_iterations=7),
            lambda graph: next(node for node in graph['nodes'] if node['kind'] == 'wait')['config'].update(max_rechecks=3)]
        for mutate in mutations:
            graph = template()
            mutate(graph)
            with self.assertRaises(ControlError):
                compile_definition(graph)

    def test_four_due_checks_carry_inner_to_outer_without_runs_or_calls(self):
        _draft, _report, task = self.expression_trial()
        self.control_stage(task, 'order', '10')
        facts = task._facts()
        for outer, inner in [(1, 1), (1, 2), (2, 1), (2, 2)]:
            observation = self.accepted_timer(task)
            self.assertEqual(task.workflow_loop_frames, {'outer_loop': outer, 'inner_loop': inner})
            self.assertEqual((observation['run_count'], observation['call_count'], observation['model_calls_delta']), (1, 1, 0))
            self.assertEqual(task._facts(), facts)
        self.assertEqual((task.status, task.workflow_timer_count, task.workflow_wait_state), ('waiting', 4, 'exhausted'))
        self.assertFalse(task.next_action_at)

    def test_exhaustion_partial_and_final_arrival_keep_frames_and_budget(self):
        _draft, _report, task = self.expression_trial()
        self.control_stage(task, 'order', '10')
        for _ in range(4):
            self.accepted_timer(task)
        first = self.arrive(task, '6')
        partial = self.control_stage(task, 'receive', '6', first)
        self.assertEqual((task.status, task._facts()['inventory']['free'], task._facts()['purchase']['outstanding_qty']), ('waiting', 8, 4))
        self.assertEqual(partial.park_receipt['port'], 'exhausted')
        final = self.arrive(task, '4')
        self.control_stage(task, 'receive', '4', final)
        self.assertEqual((task.status, task._facts()['inventory']['free'], task.workflow_timer_count), ('succeeded', 12, 4))
        self.assertEqual(task.workflow_loop_frames, {'outer_loop': 2, 'inner_loop': 2})
        self.assertEqual(len(task.run_ids.mapped('call_ids')), 3)

    def test_arrival_on_rollover_revisits_inner_and_park_replays_exactly(self):
        _draft, _report, task = self.expression_trial()
        self.control_stage(task, 'order', '10')
        self.accepted_timer(task)
        self.accepted_timer(task)
        arrival = self.arrive(task, '10')
        self.force_timer_due(task)
        run = self.control_stage(task, 'receive', '10', arrival)
        self.assertEqual(run.workflow_control['route']['node_refs'][:3], ['inner_loop', 'outer_loop', 'inner_loop'])
        frames = copy.deepcopy(task.workflow_loop_frames)
        self.assertEqual(run._park('wait', str(uuid4())), run.park_receipt)
        self.assertEqual(task.workflow_loop_frames, frames)
        self.assertEqual(task.workflow_timer_count, 3)

    def test_duplicate_timer_and_unknown_call_cannot_advance_again(self):
        _draft, _report, task = self.expression_trial()
        self.control_stage(task, 'order', '10')
        key = str(uuid4())
        first = self.accepted_timer(task, key=key)
        self.assertEqual(self.start_control(task, key=key)['observation'], first)
        self.assertEqual(task.workflow_timer_count, 1)
        arrival = self.arrive(task, '10')
        run = self.control_run(task)
        call = run._reserve(str(uuid4()))
        call._unknown()
        frames = copy.deepcopy(task.workflow_loop_frames)
        with self.assertRaises(ControlError):
            self.start_control(task)
        self.assertEqual(task.workflow_loop_frames, frames)
        self.assertEqual(arrival.status, 'pending')

    def test_three_case_publication_includes_nested_rollover(self):
        draft, report, normal = self.expression_trial()
        self.control_stage(normal, 'order', '10', execution_kind='real')
        for _ in range(4):
            self.accepted_timer(normal)
        arrival = self.arrive(normal, '10')
        self.control_stage(normal, 'receive', '10', arrival, execution_kind='real')
        for case, stock, price, action in [('sufficient', 12, '1000', 'complete'), ('over_budget', 2, '3000', 'fail')]:
            environment = self.case_environment(case, stock=stock, price=price)
            _draft, _report, task = self.expression_trial(draft, environment=environment, case_kind=case)
            self.control_stage(task, action, execution_kind='real')
            self.assertFalse(task.purchase_id)
        self.assertEqual(set(report._accepted_control_cases()), {'replenishment', 'sufficient', 'over_budget'})
        self.studio().studio_publish(draft.public_id, draft.revision)
        self.assertEqual(draft.published_version_id.definition, report.manifest)

    def test_forged_loop_context_and_bad_expression_types_fail_closed(self):
        _draft, _report, task = self.expression_trial()
        run = self.control_run(task)
        context = copy.deepcopy(run.workflow_control)
        context['loop_context']['frames']['inner_loop'] = 1
        run._set({'workflow_control': context})
        with self.assertRaises(ControlError):
            run._control_snapshot()
        self.assertFalse(self.studio().studio_validate_expression('inventory.free < "12"')['valid'])
        self.assertTrue(self.studio().studio_validate_expression('inventory.free < 12')['valid'])

    def test_custom_wait_cannot_hide_expired_business_deadline(self):
        graph = template()
        next(node for node in graph['nodes'] if node['kind'] == 'condition' and node['config']['role'] == 'delivery_waiting')['config']['expression'] = 'True'
        _draft, _report, task = self.expression_trial(self.control_draft(graph))
        task._set({'due_at': now(self.env) - timedelta(seconds=1)})
        result = self.start_control(task)
        self.assertEqual(result['kind'], 'observation')
        self.assertEqual((task.status, task.reason, len(task.run_ids)), ('failed', 'deadline_passed', 0))

    def test_custom_complete_condition_cannot_silently_turn_into_an_order(self):
        graph = template()
        next(node for node in graph['nodes'] if node['kind'] == 'condition' and node['config']['role'] == 'stock_shortage')['config']['expression'] = 'False'
        _draft, _report, task = self.expression_trial(self.control_draft(graph))
        run = self.control_run(task)
        decision = self.decision(run, 'order', '10')
        self.selected_trace(run, decision)
        with self.assertRaises(ControlError):
            run._apply(decision)
        self.assertFalse(task.purchase_id)


@tagged('post_install', '-at_install')
class TestExpressionAuthoring(ExpressionFixture, StudioAuthoringFixture, ReplenishmentCommon):
    def test_new_profile_supports5_and_persisted_profile2_is_still_frozen(self):
        request, draft, _packet = self.request_graph(mode='apply_within_scope')
        self.assertEqual(request.profile['version'], 'inventory-authoring-luna-3')
        patch, worker, _epoch, _token = self.propose_graph(request, template())
        patch.with_user(worker.env.user)._apply(automatic=True)
        self.assertEqual(draft.current_revision_id.definition['schema_version'], 5)
        old, _draft, _packet = self.request_graph()
        old._set({'profile': dict(INVENTORY_AUTHORING_PROFILE_V2)})
        with self.assertRaises(ControlError):
            self.propose_graph(old, template())
