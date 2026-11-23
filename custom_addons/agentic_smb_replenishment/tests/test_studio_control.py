"""Typed control-flow contracts over real virtual-company ERP records and explicit model stubs."""

import copy
from datetime import datetime, timedelta
import json
from unittest.mock import patch
from uuid import uuid4

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.addons.agentic_smb.tests.http_case import SmbHttpCase

from odoo.addons.agentic_smb.api.records import ControlError, now
from odoo.addons.agentic_smb.api import decision_protocol as protocol

from ..inventory_control_contract import evaluate_predicate, role_map, route_to_agent, wait_port
from ..decision_protocol import REPLENISHMENT_KEYS, REPLENISHMENT_TOOL
from ..models.studio_compiler import compile_definition as compile_legacy, template as legacy_template
from ..models.studio_control_compiler import compile_definition, template
from .common import ReplenishmentCommon, ReplenishmentFixture
from .test_studio import StudioFixture
from .test_studio_authoring import StudioAuthoringFixture


class StudioControlFixture(StudioFixture):
    def control_draft(self, graph=None):
        return self.draft(graph or template(), name='Unit typed inventory branches and deferred wait')

    def control_trial(self, draft=None, *, environment=None, case_kind='replenishment', key=None):
        draft = draft or self.control_draft()
        report = draft._compile()
        self.assertTrue(report.valid, report.errors)
        packet = self.studio().studio_test(draft.public_id, draft.revision,
            (environment or self.environment).public_id, key or str(uuid4()), case_kind=case_kind)
        task = self.owner_env()['smb.replenishment.task'].search([
            ('public_id', '=', packet['evaluation_task']['ref'])], limit=1)
        self.assertTrue(task)
        return draft, report, task

    def case_environment(self, case_kind, *, stock, price='1000'):
        env = self.owner_env()
        product = self.native['product.product'].create({'name': 'Unit control case ' + case_kind,
            'default_code': 'UNIT-CONTROL-' + uuid4().hex, 'type': 'consu', 'is_storable': True, 'tracking': False,
            'company_id': self.virtual_company.id, 'uom_id': self.product.uom_id.id, 'categ_id': self.product.categ_id.id,
            'standard_price': int(price), 'taxes_id': [Command.clear()], 'supplier_taxes_id': [Command.clear()]})
        environment = env['smb.replenishment.environment']._make(self.store, {
            'name': 'Unit typed case ' + case_kind, 'warehouse_id': self.warehouse.id, 'product_id': product.id,
            'supplier_id': self.supplier.id, 'owner_id': self.owner.id, 'studio_worker_id': self.worker.id,
            'unit_price_minor': price, 'mode': 'virtual_erp'})
        quant = self.native['stock.quant'].with_context(inventory_mode=True).create({
            'product_id': product.id, 'location_id': self.warehouse.lot_stock_id.id, 'inventory_quantity': stock})
        if isinstance(quant.action_apply_inventory(), dict):
            raise AssertionError('Unexpected fixture inventory review')
        return environment

    def start_control(self, task, *, key=None, execution_kind='stub'):
        return self.worker_record(task)._start_or_observe(
            {'fixture': 'Explicit unit provider: no actual model or supplier called', protocol.SDK_KEY: protocol.CURRENT},
            key or str(uuid4()), execution_kind=execution_kind)

    def control_run(self, task, *, key=None, execution_kind='stub'):
        result = self.start_control(task, key=key, execution_kind=execution_kind)
        self.assertEqual(result['kind'], 'run', result)
        run = self.worker_record(task).env['smb.replenishment.run'].search([
            ('public_id', '=', result['run']['run_ref'])], limit=1)
        self.assertTrue(run)
        return run

    def selected_trace(self, run, decision, *, wrong_branch=False, wrong_control=False):
        """Only the actually selected prefix is simulated; model use remains explicitly a fixture."""
        graph = run.facts['workflow_asset']['definition']
        nodes = {node['id']: node for node in graph['nodes']}
        route = run.workflow_control['route']
        for ref in route['node_refs']:
            node = nodes[ref]
            header = {'node_ref': ref, 'node_kind': node['kind'], 'workflow_control': run.workflow_control}
            if wrong_control:
                header['workflow_control'] = dict(run.workflow_control, epoch=999)
            run._log('checkpoint', dict(header, phase='workflow.node.start'), str(uuid4()))
            output = {}
            if node['kind'] == 'read':
                run._log('tool.end', {'result': {'name': node['config']['tool_key'],
                    'content': json.dumps(run.facts), 'tool_call_id': 'unit-' + ref}}, str(uuid4()))
            elif node['kind'] == 'condition':
                output = evaluate_predicate(node['config']['predicate'], run.facts)
                if wrong_branch:
                    output = dict(output, port='FORGED')
            elif node['kind'] == 'agent':
                call = run._reserve(str(uuid4()))
                call._settle(100, 20, 'resp_unit_control_' + uuid4().hex)
                content = {'business_instruction': node['config']['instruction'], 'evidence': run.facts,
                    'selected_branches': {item['node_ref']: item for item in route['branches']},
                    'workflow_control': run.workflow_control, 'fixture': 'SIMULATED PROVIDER; no live model invoked'}
                run._log('model.input', {'call_ref': call.public_id, 'messages': [[{
                    'role': 'human', 'content': json.dumps(content)}]]}, str(uuid4()))
                tool = REPLENISHMENT_TOOL if run.decision_protocol == protocol.CURRENT else 'ReplenishmentDecision'
                run._log('model.output', {'call_ref': call.public_id, 'response_id': call.response_id,
                    'input_tokens': 100, 'output_tokens': 20,
                    'message': {'tool_calls': [{'name': tool, 'args': decision}]}}, str(uuid4()))
            run._log('checkpoint', dict(header, phase='workflow.node.end', output=output), str(uuid4()))

    def close_segment(self, run, decision, *, finish=True):
        graph = run.facts['workflow_asset']['definition']
        roles = role_map(graph)
        nodes = {node['id']: node for node in graph['nodes']}
        for role in ('action', 'verify', 'wait'):
            ref = roles[role]
            header = {'node_ref': ref, 'node_kind': nodes[ref]['kind'], 'workflow_control': run.workflow_control}
            run._log('checkpoint', dict(header, phase='workflow.node.start'), str(uuid4()))
            if role == 'action':
                output = run._apply(decision)
            elif role == 'verify':
                output = run._verify_effect()
            else:
                output = run._park(ref, str(uuid4()))
            run._log('checkpoint', dict(header, phase='workflow.node.end', output=output), str(uuid4()))
        if run.park_receipt['port'] in ('done', 'exhausted'):
            header = {'node_ref': roles['end'], 'node_kind': 'end', 'workflow_control': run.workflow_control}
            for phase in ('workflow.node.start', 'workflow.node.end'):
                run._log('checkpoint', dict(header, phase=phase), str(uuid4()))
        if finish:
            run._finish('verified', decision)
        return run

    def control_stage(self, task, action, count='0', arrival=None, *, execution_kind='stub', finish=True):
        run = self.control_run(task, execution_kind=execution_kind)
        decision = self.decision(run, action, count, arrival)
        if run.decision_protocol == protocol.CURRENT:
            decision = protocol.model_part(decision, REPLENISHMENT_KEYS)
        self.selected_trace(run, decision)
        return self.close_segment(run, decision, finish=finish)

    def force_timer_due(self, task):
        task._set({'next_action_at': now(self.env) - timedelta(seconds=1)})

    def accepted_timer(self, task, *, key=None):
        self.force_timer_due(task)
        packet = self.start_control(task, key=key)
        self.assertEqual(packet['kind'], 'observation')
        self.assertTrue(packet['observation']['timer_accepted'])
        return packet['observation']

    @staticmethod
    def facts(*, free=2, target=12, new_order_qty=10, price='1000', ceiling='20000',
              outstanding=0, purchase_state=None, arrivals=None, authorized=True, deadline=False):
        return {'inventory': {'free': free, 'target': target, 'new_order_qty': new_order_qty},
            'purchase': {'state': purchase_state, 'outstanding_qty': outstanding},
            'policy': {'unit_price_minor': price, 'max_purchase_minor': ceiling,
                       'authorized': authorized, 'deadline_passed': deadline}, 'arrivals': arrivals or []}


class TestInventoryControlCompiler(StudioControlFixture, ReplenishmentCommon):
    def test_schema4_has_exact_typed_roles_ports_and_one_deferred_edge(self):
        graph, fingerprint = compile_definition(template())
        self.assertEqual((graph['schema_version'], len(graph['nodes']), len(graph['edges'])), (4, 13, 17))
        roles = role_map(graph)
        self.assertEqual(graph['nodes'][0]['id'], roles['start'])
        self.assertEqual(next(node['config'] for node in graph['nodes'] if node['kind'] == 'wait'),
                         {'interval_seconds': 30, 'max_rechecks': 3})
        scrambled = copy.deepcopy(graph)
        scrambled['nodes'].reverse()
        scrambled['edges'].reverse()
        self.assertEqual(compile_definition(scrambled), (graph, fingerprint))

    def test_both_read_orders_compile_and_wait_resumes_at_the_authored_first_read(self):
        graph = template()
        changes = {('start', 'next'): 'policy', ('policy', 'success'): 'inventory',
                   ('inventory', 'success'): 'stock_condition', ('wait', 'recheck'): 'policy'}
        for edge in graph['edges']:
            edge['to'] = changes.get((edge['from'], edge['port']), edge['to'])
        normalized, _fingerprint = compile_definition(graph)
        roles = role_map(normalized)
        self.assertEqual((roles['first_read'], roles['second_read']), ('policy', 'inventory'))
        route = route_to_agent(normalized, self.facts(), roles['first_read'])
        self.assertEqual(route['node_refs'][:2], ['policy', 'inventory'])
        self.assertNotIn('start', route['node_refs'])

    def test_unregistered_predicates_values_and_unbounded_waits_fail_closed(self):
        cases = []
        graph = template(); graph['nodes'][3]['config']['predicate'] = 'eval_python'; cases.append(graph)
        graph = template(); graph['nodes'][3]['config']['expression'] = '__import__("os")'; cases.append(graph)
        for key, values in {'interval_seconds': [True, '30', 4, 3601, 30.5], 'max_rechecks': [True, '3', 0, 13]}.items():
            for value in values:
                graph = template(); graph['nodes'][11]['config'][key] = value; cases.append(graph)
        for graph in cases:
            with self.subTest(graph=graph):
                with self.assertRaises(ControlError):
                    compile_definition(graph)

    def test_general_cycles_missing_branch_ports_and_guard_bypasses_are_rejected(self):
        cases = []
        for source, port, target in [('wait', 'recheck', 'budget_condition'), ('wait', 'exhausted', 'inventory'),
                                     ('execute_agent', 'proposed', 'inventory'), ('stock_condition', 'sufficient', 'verify'),
                                     ('budget_condition', 'exceeded', 'execute_agent')]:
            graph = template()
            next(edge for edge in graph['edges'] if (edge['from'], edge['port']) == (source, port))['to'] = target
            cases.append(graph)
        graph = template(); graph['edges'][4] = copy.deepcopy(graph['edges'][3]); cases.append(graph)
        for graph in cases:
            with self.subTest(graph=graph):
                with self.assertRaises(ControlError):
                    compile_definition(graph)

    def test_opaque_valid_ids_and_layout_survive_canonicalization(self):
        graph = template()
        rename = {'stock_condition': 'constructor', 'wait': 'toString'}
        for node in graph['nodes']:
            node['id'] = rename.get(node['id'], node['id'])
        for edge in graph['edges']:
            edge['from'], edge['to'] = rename.get(edge['from'], edge['from']), rename.get(edge['to'], edge['to'])
        graph['layout'] = {rename.get(key, key): value for key, value in graph['layout'].items()}
        normalized, _fingerprint = compile_definition(graph)
        self.assertEqual(role_map(normalized)['stock_condition'], 'constructor')
        self.assertEqual(role_map(normalized)['wait'], 'toString')
        self.assertEqual(normalized['layout'], graph['layout'])

    def test_legacy_schema3_remains_separate_and_does_not_accept_schema4_cycles(self):
        legacy = legacy_template()
        self.assertEqual(compile_legacy(legacy)[0], legacy)
        with self.assertRaises(ControlError):
            compile_legacy(template())
        with self.assertRaises(ControlError):
            compile_definition(legacy)

    def test_condition_routes_use_physical_free_stock_numeric_budget_and_independent_arrivals(self):
        graph = template()
        normal = route_to_agent(graph, self.facts())
        self.assertEqual(normal['agent_ref'], 'execute_agent')
        self.assertEqual([choice['port'] for choice in normal['branches']], ['shortage', 'within', 'ready'])
        sufficient = route_to_agent(graph, self.facts(free=12, new_order_qty=0))
        self.assertEqual(sufficient['agent_ref'], 'complete_agent')
        self.assertEqual(len(sufficient['branches']), 1)
        expensive = route_to_agent(graph, self.facts(price='3000'))
        self.assertEqual(expensive['agent_ref'], 'budget_fail_agent')
        self.assertEqual(expensive['branches'][-1]['inputs']['required_minor'], 30000)
        waiting_facts = self.facts(new_order_qty=0, outstanding=10, purchase_state='purchase')
        waiting = route_to_agent(graph, waiting_facts, 'inventory')
        self.assertIsNone(waiting['agent_ref'])
        self.assertEqual(waiting['wait_node_ref'], 'wait')
        waiting_facts['arrivals'] = [{'arrival_ref': 'unit-independent-arrival', 'status': 'pending'}]
        self.assertEqual(route_to_agent(graph, waiting_facts, 'inventory')['agent_ref'], 'execute_agent')
        self.assertEqual(evaluate_predicate('stock_shortage', self.facts(free=12, outstanding=1))['port'], 'shortage')

    def test_wait_cap_is_not_business_success_and_later_external_arrival_is_still_a_route(self):
        self.assertEqual(wait_port('waiting', 2, 3), 'recheck')
        self.assertEqual(wait_port('waiting', 3, 3), 'exhausted')
        self.assertEqual(wait_port('succeeded', 3, 3), 'done')
        facts = self.facts(new_order_qty=0, outstanding=4, purchase_state='purchase',
                           arrivals=[{'arrival_ref': 'after-cap', 'status': 'pending'}])
        self.assertEqual(route_to_agent(template(), facts, 'inventory')['agent_ref'], 'execute_agent')


class TestInventoryControlRuntime(StudioControlFixture, ReplenishmentCommon):
    def test_shortage_order_partial_receipts_and_goal_verification_use_real_native_documents(self):
        _draft, _report, task = self.control_trial()
        first = self.control_stage(task, 'order', '10')
        self.assertEqual((task.status, task.workflow_epoch, task.workflow_timer_count), ('waiting', 1, 0))
        self.assertEqual(first.park_receipt['port'], 'recheck')
        self.assertEqual(task.purchase_id.sudo().order_line.product_qty, 10)
        self.accepted_timer(task)
        partial = self.arrive(task, '6')
        second = self.control_stage(task, 'receive', '6', partial)
        self.assertEqual((task.status, self.native_onhand()), ('waiting', 8))
        self.assertNotIn('start', second.workflow_control['route']['node_refs'])
        final = self.arrive(task, '4')
        third = self.control_stage(task, 'receive', '4', final)
        self.assertEqual((task.status, self.native_onhand()), ('succeeded', 12))
        self.assertEqual(third.park_receipt['port'], 'done')
        self.assertFalse(task.next_action_at)
        self.assertEqual(task.purchase_id.sudo().order_line.qty_received, 10)
        self.assertEqual(len(task.run_ids), 3)
        self.assertEqual(len(task.run_ids.mapped('call_ids')), 3)
        self.assertTrue(all(run.status == 'verified' for run in task.run_ids))
        self.assertEqual(len(task.arrival_ids.filtered(lambda arrival: arrival.status == 'received')), 2)

    def test_sufficient_and_over_budget_branches_end_without_purchase_or_false_goal_success(self):
        draft = self.control_draft()
        enough = self.case_environment('sufficient', stock=12)
        _draft, report, complete = self.control_trial(draft, environment=enough, case_kind='sufficient')
        success = self.control_stage(complete, 'complete')
        self.assertEqual(success.workflow_control['route']['agent_ref'], 'complete_agent')
        self.assertEqual(complete.status, 'succeeded')
        self.assertFalse(complete.purchase_id)
        expensive = self.case_environment('over_budget', stock=2, price='3000')
        _draft, same_report, failure = self.control_trial(draft, environment=expensive, case_kind='over_budget')
        failed = self.control_stage(failure, 'fail')
        self.assertEqual(same_report, report)
        self.assertEqual(success.task_id.studio_version_id, failure.studio_version_id)
        self.assertEqual(failed.workflow_control['route']['agent_ref'], 'budget_fail_agent')
        self.assertEqual((failure.status, failure.reason), ('failed', 'budget_exhausted'))
        self.assertFalse(failure.purchase_id)
        self.assertFalse(failed.effect_receipt['effect']['goal_succeeded'])
        self.assertEqual(failed.park_receipt['port'], 'done')

    def test_declared_case_is_checked_against_current_stock_and_numeric_price(self):
        draft = self.control_draft()
        for case in ('sufficient', 'over_budget', 'arbitrary'):
            with self.subTest(case=case), self.assertRaises(ControlError):
                self.control_trial(draft, case_kind=case)
        self.assertFalse(draft.studio_task_ids)

    def test_timer_poll_duplicate_restart_and_exhaustion_never_create_an_agentless_run(self):
        _draft, _report, task = self.control_trial()
        self.control_stage(task, 'order', '10')
        before = (len(task.run_ids), len(task.run_ids.mapped('call_ids')))
        events = self.native['smb.control.event']
        domain = [('workflow_task_id', '=', task.id), ('kind', '=', 'replenishment.workflow.observation')]
        not_due = self.start_control(task)
        self.assertEqual(not_due['observation']['state'], 'not_due')
        self.assertEqual(events.search_count(domain), 0)
        for count in range(1, 4):
            key = str(uuid4())
            observation = self.accepted_timer(task, key=key)
            self.assertEqual(observation['timer_count'], count)
            self.assertEqual(observation['model_calls_delta'], 0)
            self.assertIsNone(observation['route']['agent_ref'])
            replay = self.start_control(task, key=key)
            self.assertEqual(replay['observation'], observation)
            # Fresh ORM identity represents process reconnection to persisted cursor/counter.
            task.invalidate_recordset()
            self.assertEqual(self.start_control(task)['observation']['state'], 'not_due')
            self.assertEqual((len(task.run_ids), len(task.run_ids.mapped('call_ids'))), before)
            self.assertEqual(events.search_count(domain), count)
        self.assertEqual((task.workflow_wait_state, task.status), ('exhausted', 'waiting'))
        self.assertFalse(task.next_action_at)
        self.assertFalse(task.completed_at)
        for _index in range(3):
            self.assertEqual(self.start_control(task)['kind'], 'observation')
        self.assertEqual((len(task.run_ids), len(task.run_ids.mapped('call_ids'))), before)
        self.assertEqual(events.search_count(domain), 3)
        arrival = self.arrive(task, '10')
        run = self.control_stage(task, 'receive', '10', arrival)
        self.assertEqual((run.workflow_control['timer_count'], task.workflow_timer_count), (3, 3))
        self.assertEqual((task.status, self.native_onhand()), ('succeeded', 12))

    def test_park_is_an_immutable_replayable_receipt_not_a_second_iteration(self):
        _draft, _report, task = self.control_trial()
        run = self.control_stage(task, 'order', '10', finish=False)
        receipt = copy.deepcopy(run.park_receipt)
        epoch, next_at = task.workflow_epoch, task.next_action_at
        self.assertEqual(run._park('wait', str(uuid4())), receipt)
        self.assertEqual((task.workflow_epoch, task.next_action_at), (epoch, next_at))
        with self.assertRaises(ControlError):
            run._park('end', str(uuid4()))
        with self.assertRaises(ControlError):
            run._reserve(str(uuid4()))
        run._finish('verified', run.result)
        self.assertEqual(run._park('wait', str(uuid4())), receipt)
        with self.assertRaises((AccessError, ControlError)):
            run.write({'park_receipt': dict(receipt, port='done')})

    def test_committed_effect_can_resume_and_finish_without_an_extra_call_or_purchase(self):
        _draft, _report, task = self.control_trial()
        run = self.control_run(task)
        decision = self.decision(run, 'order', '10')
        self.selected_trace(run, decision)
        effect = run._apply(decision)
        purchase = task.purchase_id
        run.invalidate_recordset()
        self.assertEqual(run._apply(decision), effect)
        self.close_segment(run, decision)
        self.assertEqual((len(task.run_ids), len(run.call_ids)), (1, 1))
        self.assertEqual(task.purchase_id, purchase)
        self.assertEqual(task.workflow_epoch, 1)
        self.assertEqual(run.status, 'verified')

    def test_unknown_usage_blocks_timer_and_changed_facts_and_unsafe_supersession(self):
        _draft, _report, task = self.control_trial()
        run = self.control_run(task)
        held = run._reserve(str(uuid4()))
        held._unknown()
        self.set_native_quantity(3)
        with self.assertRaises(ControlError):
            self.start_control(task)
        with self.assertRaises(ControlError):
            run._supersede()
        self.assertEqual((len(task.run_ids), len(run.call_ids)), (1, 1))
        self.assertFalse(run.effect_receipt)
        self.assertEqual(held.status, 'unknown')

    def test_supersession_only_releases_stale_uneffected_settled_segments(self):
        _draft, _report, task = self.control_trial()
        run = self.control_run(task)
        with self.assertRaises(ControlError) as caught:
            run._supersede()
        self.assertEqual(caught.exception.code, 'workflow_facts_not_changed')
        self.set_native_quantity(3)
        run._supersede()
        self.assertEqual(run.status, 'blocked')
        self.assertFalse(task.active_run_id)
        self.assertTrue(run._validate_superseded())
        self.assertEqual(run._supersede(), run)
        replacement = self.control_run(task)
        self.assertEqual(replacement.facts['inventory']['new_order_qty'], 9)
        self.assertFalse(replacement.effect_receipt)
        self.assertEqual(len(task.run_ids), 2)

    def test_current_owner_revocation_blocks_new_calls_timer_and_native_effects(self):
        _draft, _report, task = self.control_trial()
        run = self.control_run(task)
        decision = self.decision(run, 'order', '10')
        self.selected_trace(run, decision)
        self.owner.sudo().write({'group_ids': [Command.unlink(self.env.ref(
            'agentic_smb.group_fn_purchasing').id)]})
        for action in (lambda: run._reserve(str(uuid4())), lambda: run._apply(decision), lambda: run._supersede()):
            with self.assertRaises((ControlError, AccessError)):
                action()
        self.assertFalse(task.sudo().purchase_id)
        self.assertFalse(run.sudo().effect_receipt)

    def test_worker_membership_revocation_prevents_recheck(self):
        _draft, _report, task = self.control_trial()
        self.control_stage(task, 'order', '10')
        self.force_timer_due(task)
        self.store.sudo().write({'member_ids': [Command.unlink(self.worker.id)]})
        with self.assertRaises((ControlError, AccessError)):
            self.start_control(task)
        self.assertEqual(task.workflow_timer_count, 0)

    def test_expired_goal_uses_failure_route_without_a_new_order(self):
        _draft, _report, task = self.control_trial()
        task._set({'due_at': now(self.env) - timedelta(seconds=1)})
        run = self.control_stage(task, 'fail')
        self.assertEqual((task.status, task.reason), ('failed', 'deadline_passed'))
        self.assertFalse(task.purchase_id)
        self.assertEqual(run.park_receipt['port'], 'done')

    def test_forged_condition_output_cannot_reach_native_effect(self):
        _draft, _report, task = self.control_trial()
        run = self.control_run(task)
        decision = self.decision(run, 'order', '10')
        self.selected_trace(run, decision, wrong_branch=True)
        with self.assertRaises(ControlError) as caught:
            run._apply(decision)
        self.assertEqual(caught.exception.code, 'workflow_branch_trace_mismatch')
        self.assertFalse(task.purchase_id)

    def test_forged_control_cursor_or_epoch_cannot_reach_native_effect(self):
        _draft, _report, task = self.control_trial()
        run = self.control_run(task)
        decision = self.decision(run, 'order', '10')
        self.selected_trace(run, decision, wrong_control=True)
        with self.assertRaises(ControlError):
            run._apply(decision)
        self.assertFalse(task.purchase_id)

    def test_missing_or_all_node_end_coverage_does_not_substitute_for_the_selected_path(self):
        _draft, _report, task = self.control_trial()
        run = self.control_run(task)
        decision = self.decision(run, 'order', '10')
        self.selected_trace(run, decision)
        for ref in ('complete_agent', 'budget_fail_agent'):
            run._log('checkpoint', {'phase': 'workflow.node.end', 'node_ref': ref,
                'node_kind': 'agent', 'workflow_control': run.workflow_control}, str(uuid4()))
        with self.assertRaises(ControlError) as caught:
            run._apply(decision)
        self.assertEqual(caught.exception.code, 'workflow_node_trace_missing')
        self.assertFalse(task.purchase_id)

    def test_stub_completion_and_two_missing_typed_cases_cannot_publish(self):
        draft, report, task = self.control_trial()
        self.control_stage(task, 'order', '10')
        self.accepted_timer(task)
        arrival = self.arrive(task, '10')
        self.control_stage(task, 'receive', '10', arrival)
        self.assertEqual(task.status, 'succeeded')
        with self.assertRaises(ControlError) as caught:
            report._publish()
        self.assertEqual(caught.exception.code, 'workflow_three_case_evaluation_required')
        self.assertFalse(draft.published_version_id)

    def test_positive_three_case_publication_pins_bounded_control_and_typed_evidence(self):
        # Service annotations are explicitly simulated only to test the publication gate.
        # No actual provider, endpoint or payment is invoked by this ORM suite.
        draft, report, normal = self.control_trial()
        self.control_stage(normal, 'order', '10', execution_kind='real')
        self.accepted_timer(normal)
        arrival = self.arrive(normal, '10')
        self.control_stage(normal, 'receive', '10', arrival, execution_kind='real')
        enough = self.case_environment('sufficient', stock=12)
        _draft, _report, sufficient = self.control_trial(draft, environment=enough, case_kind='sufficient')
        with patch.object(type(self.env['smb.replenishment.run']), '_new_decision_protocol', return_value=protocol.CURRENT):
            current = self.control_stage(sufficient, 'complete', execution_kind='real')
        self.assertEqual(current.decision_protocol, protocol.CURRENT)
        costly = self.case_environment('over_budget', stock=2, price='3000')
        _draft, _report, budget = self.control_trial(draft, environment=costly, case_kind='over_budget')
        self.control_stage(budget, 'fail', execution_kind='real')
        self.assertEqual(set(report._accepted_control_cases()), {'replenishment', 'sufficient', 'over_budget'})
        self.studio().studio_publish(draft.public_id, draft.revision)
        published = draft.published_version_id
        self.assertEqual(set(published.native_evaluation_task_ids.ids), {normal.id, sufficient.id, budget.id})
        self.assertEqual(published.compilation_id, report)
        for environment, action in ((enough, 'complete'), (costly, 'fail')):
            document = self.studio().studio_execute_published(draft.public_id, published.public_id,
                environment.public_id, str(uuid4()))
            executed = self.owner_env()['smb.replenishment.task'].search([
                ('public_id', '=', document['execution_task']['ref'])], limit=1)
            self.assertTrue(executed)
            self.assertFalse(executed.studio_trial)
            self.assertFalse(executed.purchase_id)
            branch = self.control_stage(executed, action)
            self.assertEqual(branch.workflow_control['route']['agent_ref'],
                             'complete_agent' if action == 'complete' else 'budget_fail_agent')
            self.assertFalse(executed.purchase_id)
        pinned = copy.deepcopy(published.definition)
        graph = copy.deepcopy(draft.current_revision_id.definition)
        graph['nodes'][11]['config']['max_rechecks'] = 5
        self.studio().studio_save(draft.public_id, graph, draft.revision, str(uuid4()))
        self.assertEqual(published.definition, pinned)
        self.assertEqual(next(node['config'] for node in pinned['definition']['nodes'] if node['kind'] == 'wait')['max_rechecks'], 3)


class TestInventoryControlAuthoring(StudioControlFixture, StudioAuthoringFixture, ReplenishmentCommon):
    def test_native_full_graph_proposal_upgrades_blank_and_gui_edits_share_the_same_head(self):
        request, draft, _packet = self.request_graph(mode='apply_within_scope')
        self.assertEqual(draft.current_revision_id.definition['schema_version'], 3)
        graph = template()
        graph['nodes'][6]['config']['instruction'] += ' UNIT-CONTROL-NL-CREATE'
        patch, _worker, _epoch, _token = self.propose_graph(request, graph)
        patch._validate()
        patch._apply()
        self.assertEqual(patch.status, 'applied')
        self.assertEqual(draft.current_revision_id.definition['schema_version'], 4)
        self.assertEqual(len(draft.current_revision_id.definition['nodes']), 13)
        gui = copy.deepcopy(draft.current_revision_id.definition)
        gui['layout']['wait']['x'] += 20
        gui['nodes'][6]['config']['instruction'] += ' UNIT-GUI-CONTINUE'
        self.studio().studio_save(draft.public_id, gui, draft.revision, str(uuid4()))
        edit, same, _packet = self.request_graph(draft, mode='apply_within_scope')
        self.assertEqual(same, draft)
        updated = copy.deepcopy(gui)
        updated['nodes'][11]['config']['interval_seconds'] = 5
        updated['nodes'][6]['config']['instruction'] += ' UNIT-NL-EDIT'
        second, _worker, _epoch, _token = self.propose_graph(edit, updated)
        second._validate()
        second._apply()
        self.assertEqual(second.status, 'applied')
        self.assertEqual(draft.revision, 4)
        self.assertEqual(draft.current_revision_id.definition, compile_definition(updated)[0])
        self.assertTrue(draft._compile().valid)
        self.assertFalse(draft.published_version_id)
        self.assertFalse(draft.studio_task_ids)

    def test_historical_profile1_cannot_accept_schema4_even_though_current_profile2_can(self):
        from ..models.studio_authoring import INVENTORY_AUTHORING_PROFILE
        request, draft, _packet = self.request_graph()
        request._set({'profile': dict(INVENTORY_AUTHORING_PROFILE)})
        with self.assertRaises(ControlError) as caught:
            self.propose_graph(request, template())
        self.assertEqual(caught.exception.code, 'invalid_inventory_authoring_schema')
        self.assertEqual(draft.revision, 1)
        self.assertFalse(request.patch_ids)


@tagged('-at_install', 'post_install')
class TestInventoryControlHttp(StudioControlFixture, ReplenishmentFixture, SmbHttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.make_virtual_fixture()
        expires = datetime.now() + timedelta(days=1)
        cls.worker_key = cls.native['res.users.apikeys'].with_user(cls.worker)._generate(
            'smb_replenishment', 'Typed control unit HTTP scope', expires)
        cls.wrong_key = cls.native['res.users.apikeys'].with_user(cls.worker)._generate(
            'smb_control', 'Wrong typed control unit scope', expires)
        cls.other_key = cls.native['res.users.apikeys'].with_user(cls.outsider)._generate(
            'smb_replenishment', 'Other typed control unit worker', expires)

    def api(self, task, command, body=None, *, credential=None, key=None):
        return self.url_open('/smb/v1/replenishment/tasks/' + task.public_id + '/' + command,
            json={'jsonrpc': '2.0', 'method': 'call', 'params': body if body is not None else {
                'sdk_versions': {'fixture': 'HTTP stub, no actual model'}, 'execution_kind': 'stub'}, 'id': 1},
            headers={'Authorization': 'Bearer ' + (credential or self.worker_key),
                'Idempotency-Key': key or str(uuid4())})

    def test_task_start_returns_typed_run_and_duplicate_cannot_enqueue_another(self):
        _draft, _report, task = self.control_trial()
        packet = self.api(task, 'start').json()['result']
        self.assertTrue(packet['ok'], packet.get('error'))
        self.assertEqual(packet['data']['kind'], 'run')
        self.assertEqual(packet['data']['run']['workflow_control']['cursor'], 'start')
        self.assertFalse(self.api(task, 'start').json()['result']['ok'])
        self.assertEqual(len(task.run_ids), 1)
        self.assertFalse(task.run_ids.call_ids)

    def test_recheck_not_due_and_accepted_timer_are_observations_with_zero_extra_calls(self):
        _draft, _report, task = self.control_trial()
        self.control_stage(task, 'order', '10')
        packet = self.api(task, 'recheck').json()['result']
        self.assertTrue(packet['ok'], packet.get('error'))
        self.assertEqual(packet['data']['kind'], 'observation')
        self.assertEqual(packet['data']['observation']['state'], 'not_due')
        self.force_timer_due(task)
        key = str(uuid4())
        first = self.api(task, 'recheck', key=key).json()['result']
        second = self.api(task, 'recheck', key=key).json()['result']
        self.assertTrue(first['ok'], first.get('error'))
        self.assertEqual(first['data']['observation'], second['data']['observation'])
        self.assertTrue(first['data']['observation']['timer_accepted'])
        self.assertEqual((len(task.run_ids), len(task.run_ids.call_ids)), (1, 1))
        injected = self.api(task, 'recheck', {'sdk_versions': {}, 'timer_count': 0}).json()['result']
        self.assertFalse(injected['ok'])
        self.assertEqual(injected['error']['code'], 'invalid_fields')

    def test_scope_worker_identity_and_browser_cookie_do_not_grant_control_admission(self):
        _draft, _report, task = self.control_trial()
        self.assertIn('error', self.api(task, 'start', credential=self.wrong_key).json())
        other = self.api(task, 'start', credential=self.other_key).json()['result']
        self.assertFalse(other['ok'])
        self.authenticate(self.worker.login, self.worker.login)
        cookie = self.url_open('/smb/v1/replenishment/tasks/' + task.public_id + '/recheck',
            json={'jsonrpc': '2.0', 'method': 'call', 'params': {'sdk_versions': {}}, 'id': 1},
            headers={'Sec-Fetch-Dest': 'document', 'Sec-Fetch-Mode': 'navigate',
                     'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-User': '?1'}).json()['result']
        self.assertFalse(cookie['ok'])
        self.assertEqual(cookie['error']['code'], 'bearer_required')
        self.assertFalse(task.run_ids)
