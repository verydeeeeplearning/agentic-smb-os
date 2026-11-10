"""Canvas contracts over native ERP. Model responses here are simulated provider fixtures."""

import copy
from datetime import datetime, timedelta
import json
from uuid import uuid4

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged
from odoo.addons.agentic_smb.tests.http_case import SmbHttpCase

from odoo.addons.agentic_smb.models.control_record import ControlError

from ..models.studio_compiler import compile_definition, template
from .common import ReplenishmentCommon, ReplenishmentFixture


class StudioFixture:
    def studio(self, user=None):
        return self.native['smb.agent.definition'].with_user(user or self.owner)

    def draft(self, graph=None, *, name='Unit inventory canvas', key=None):
        return self.studio()._new(self.store, name, graph or template(), key or str(uuid4()))

    def compiled(self, graph=None):
        draft = self.draft(graph)
        report = draft._compile()
        self.assertTrue(report.valid, report.errors)
        return draft, report

    def trial(self, graph=None, *, key=None):
        draft, report = self.compiled(graph)
        document = self.studio().studio_test(draft.public_id, draft.revision, self.environment.public_id,
                                           key or str(uuid4()))
        task = self.owner_env()['smb.replenishment.task'].search([
            ('public_id', '=', document['evaluation_task']['ref'])], limit=1)
        return draft, report, task

    def stage(self, task, action, count='0', arrival=None, *, execution_kind='real', nodes=True, finish=True):
        # The service's real-provider annotation is simulated solely to exercise the publication gate.
        run = self.worker_record(task)._start_run(
            {'fixture': 'SIMULATED PROVIDER: no live model call; native Odoo documents are real test records'},
            str(uuid4()), execution_kind=execution_kind)
        decision = self.decision(run, action, count, arrival)
        workflow = run.facts['workflow_asset']['definition']
        for node in workflow['nodes']:
            if nodes:
                run._log('checkpoint', {'phase': 'workflow.node.start', 'node_ref': node['id'], 'node_kind': node['kind']}, str(uuid4()))
            if node['kind'] == 'read':
                run._log('tool.end', {'result': {'name': node['config']['tool_key'],
                    'content': json.dumps(run.facts), 'tool_call_id': 'unit-' + node['id']}}, str(uuid4()))
            elif node['kind'] == 'agent':
                call = run._reserve(str(uuid4()))
                call._settle(100, 20, 'resp_unit_simulated_' + uuid4().hex)
                run._log('model.input', {'call_ref': call.public_id, 'messages': [[{
                    'role': 'human', 'content': 'Explicit simulated provider fixture; no actual model was invoked.'}]]}, str(uuid4()))
                run._log('model.output', {'call_ref': call.public_id, 'response_id': call.response_id,
                    'input_tokens': 100, 'output_tokens': 20,
                    'message': {'tool_calls': [{'name': 'ReplenishmentDecision', 'args': decision}]}}, str(uuid4()))
            elif node['kind'] == 'action':
                run._apply(decision)
            if nodes:
                run._log('checkpoint', {'phase': 'workflow.node.end', 'node_ref': node['id'], 'node_kind': node['kind']}, str(uuid4()))
        if finish:
            run._finish('verified', decision)
        return run

    def complete_trial(self, *, execution_kind='real', nodes=True):
        draft, report, task = self.trial()
        self.stage(task, 'order', '10', execution_kind=execution_kind, nodes=nodes)
        arrival = self.arrive(task, '10')
        self.stage(task, 'receive', '10', arrival, execution_kind=execution_kind, nodes=nodes)
        self.assertEqual(task.status, 'succeeded')
        self.assertEqual(self.native_onhand(), 12)
        return draft, report, task


class TestInventoryStudio(StudioFixture, ReplenishmentCommon):
    def test_native_graph_compiles_into_the_same_revision_and_compilation_stores(self):
        draft, report = self.compiled()
        self.assertEqual(draft._name, 'smb.agent.definition')
        self.assertEqual(draft.current_revision_id._name, 'smb.agent.draft.revision')
        self.assertEqual(report._name, 'smb.agent.compilation')
        self.assertFalse(report.knowledge_snapshot_id)
        self.assertEqual(report.compiler_version, 'native-inventory-1')
        self.assertEqual(report.manifest['definition'], compile_definition(template())[0])
        self.assertEqual(draft._compile(), report)

    def test_read_connection_order_controls_compiled_order(self):
        graph = template()
        graph['edges'][0]['to'] = 'policy'
        graph['edges'][1] = {'from': 'policy', 'port': 'success', 'to': 'inventory'}
        graph['edges'][2] = {'from': 'inventory', 'port': 'success', 'to': 'planner'}
        normalized, _fingerprint = compile_definition(graph)
        self.assertEqual([node['id'] for node in normalized['nodes']][:4], ['start', 'policy', 'inventory', 'planner'])
        self.assertNotEqual(compile_definition(graph)[1], compile_definition(template())[1])

    def test_partial_canvas_is_saved_but_cannot_be_tested(self):
        graph = template()
        graph['nodes'].pop(2)
        draft = self.draft(graph)
        self.assertEqual(draft.current_revision_id.definition, graph)
        report = draft._compile()
        self.assertFalse(report.valid)
        self.assertTrue(report.errors)
        with self.assertRaises(ControlError):
            self.studio().studio_test(draft.public_id, draft.revision, self.environment.public_id, str(uuid4()))
        self.assertFalse(self.owner_env()['smb.replenishment.task'].search([('environment_id', '=', self.environment.id)]))

    def test_unregistered_tools_edges_and_executable_config_fail_closed(self):
        cases = []
        graph = template(); graph['nodes'][4]['config']['tool_key'] = 'supplier.real_payment'; cases.append(graph)
        graph = template(); graph['nodes'][3]['config']['code'] = 'import os'; cases.append(graph)
        graph = template(); graph['nodes'][3]['kind'] = 'condition'; cases.append(graph)
        graph = template(); graph['nodes'][1]['config']['tool_key'] = 'read_replenishment_policy'; cases.append(graph)
        graph = template(); graph['edges'][2]['from'] = 'inventory'; cases.append(graph)
        graph = template(); graph['edges'][-1]['to'] = 'start'; cases.append(graph)
        graph = template(); graph['edges'][0]['port'] = 'arbitrary'; cases.append(graph)
        graph = template(); graph['nodes'][3]['config']['model'] = 'unbounded-model'; cases.append(graph)
        graph = template(); graph['nodes'][3]['id'] = 'evidence'; cases.append(graph)
        for graph in cases:
            with self.subTest(graph=graph):
                with self.assertRaises(ControlError):
                    compile_definition(graph)

    def test_canvas_configuration_and_coordinates_have_bounded_types(self):
        cases = []
        for value in (True, '-1', '1.5', '100000001'):
            graph = template(); graph['nodes'][0]['config']['budget_minor'] = value; cases.append(graph)
        graph = template(); graph['nodes'][0]['config']['target_qty'] = '100001'; cases.append(graph)
        graph = template(); graph['nodes'][3]['config']['instruction'] = 'x' * 1201; cases.append(graph)
        for value in (True, '20', float('nan'), 10001):
            graph = template(); graph['layout']['start']['x'] = value; cases.append(graph)
        for graph in cases:
            with self.subTest(graph=graph):
                with self.assertRaises(ControlError):
                    compile_definition(graph)

    def test_canvas_save_has_compare_and_swap_and_preserves_published_input(self):
        draft, report = self.compiled()
        old = draft.current_revision_id
        graph = copy.deepcopy(old.definition)
        graph['layout']['start']['x'] = 110
        graph['nodes'][3]['config']['instruction'] = 'Unit changed instruction.'
        document = self.studio().studio_save(draft.public_id, graph, draft.revision, str(uuid4()))
        self.assertEqual(document['revision'], 2)
        self.assertTrue(document['current_compilation']['stale'])
        self.assertEqual(old.definition, template())
        with self.assertRaises(ControlError) as caught:
            self.studio().studio_save(draft.public_id, graph, 1, str(uuid4()))
        self.assertEqual(caught.exception.code, 'draft_revision_conflict')
        with self.assertRaises(ControlError):
            report._candidate()

    def test_public_creation_replay_is_semantic_and_manager_scoped(self):
        key = str(uuid4())
        first = self.studio().studio_create(self.store.public_id, 'Unit public canvas', template(), key)
        second = self.studio().studio_create(self.store.public_id, 'Unit public canvas', template(), key)
        self.assertEqual(first['ref'], second['ref'])
        with self.assertRaises(ControlError):
            self.studio().studio_create(self.store.public_id, 'Changed meaning', template(), key)
        with self.assertRaises((ControlError, AccessError)):
            self.studio(self.worker).studio_bootstrap()

    def test_test_action_enqueues_one_pinned_candidate_without_model_or_native_effect(self):
        draft, report = self.compiled()
        key = str(uuid4())
        first = self.studio().studio_test(draft.public_id, draft.revision, self.environment.public_id, key)
        second = self.studio().studio_test(draft.public_id, draft.revision, self.environment.public_id, key)
        self.assertEqual(first['evaluation_task']['ref'], second['evaluation_task']['ref'])
        task = self.owner_env()['smb.replenishment.task'].search([('public_id', '=', first['evaluation_task']['ref'])])
        self.assertEqual(task.studio_version_id.compilation_id, report)
        self.assertEqual(task.studio_version_id.publication_kind, 'evaluation_candidate')
        self.assertEqual(task.studio_version_id.execution_mode, 'virtual_erp')
        self.assertFalse(task.run_ids)
        self.assertFalse(task.purchase_id)
        self.assertEqual(self.native_onhand(), 2)

    def test_designated_worker_and_current_store_membership_are_rechecked(self):
        _draft, _report, task = self.trial()
        self.store.sudo().write({'member_ids': [Command.link(self.outsider.id)]})
        other = task.with_user(self.outsider).with_context(allowed_company_ids=[self.virtual_company.id])
        with self.assertRaises(ControlError):
            other._start_run({'fixture': 'No model'}, str(uuid4()), execution_kind='stub')
        self.assertFalse(task.run_ids)
        self.store.sudo().write({'member_ids': [Command.unlink(self.worker.id)]})
        with self.assertRaises((ControlError, AccessError)):
            self.worker_record(task)._start_run({'fixture': 'No model'}, str(uuid4()), execution_kind='stub')

    def test_publish_rejects_waiting_order_only_even_with_received_real_marked_trace(self):
        draft, report, task = self.trial()
        self.stage(task, 'order', '10')
        self.assertEqual(task.status, 'waiting')
        self.assertEqual(self.native_onhand(), 2)
        with self.assertRaises(ControlError):
            self.studio().studio_publish(draft.public_id, draft.revision)
        self.assertFalse(draft.published_version_id)

    def test_publish_rejects_completed_model_stub_and_missing_node_evidence(self):
        draft, report, task = self.complete_trial(execution_kind='stub')
        with self.assertRaises(ControlError):
            report._publish()
        self.assertFalse(draft.published_version_id)

    def test_publish_rejects_node_evidence_missing_after_native_completion(self):
        draft, report, task = self.complete_trial(nodes=False)
        with self.assertRaises(ControlError):
            report._publish()
        self.assertFalse(draft.published_version_id)
        self.assertEqual(task.purchase_id.sudo().order_line.qty_received, 10)

    def test_exact_completed_candidate_publishes_native_immutable_version(self):
        draft, report, task = self.complete_trial()
        published = report._publish()
        self.assertEqual(published, report._publish())
        self.assertEqual(published.execution_mode, 'virtual_erp')
        self.assertEqual(published.native_evaluation_task_id, task)
        self.assertEqual(published.compilation_id, report)
        self.assertEqual(published.definition, report.manifest)
        self.assertEqual(draft.published_version_id, published)
        self.assertFalse(published.evaluation_run_id)
        with self.assertRaises((AccessError, ValueError, ControlError)):
            published.write({'definition': {}})

    def test_published_native_execution_keeps_prior_graph_after_draft_changes(self):
        draft, report, _task = self.complete_trial()
        published = report._publish()
        frozen = copy.deepcopy(published.definition)
        changed = copy.deepcopy(draft.current_revision_id.definition)
        changed['nodes'][0]['config']['target_qty'] = '20'
        changed['nodes'][3]['config']['instruction'] = 'Later draft must not replace the published instruction.'
        draft._save(changed, draft.revision, str(uuid4()))
        document = self.studio().studio_execute_published(draft.public_id, published.public_id,
                                                         self.environment.public_id, str(uuid4()))
        task = self.owner_env()['smb.replenishment.task'].search([('public_id', '=', document['execution_task']['ref'])])
        self.assertEqual(task.target_qty, '12')
        self.assertEqual(task.studio_version_id, published)
        run = self.stage(task, 'complete')
        self.assertEqual(published.definition, frozen)
        self.assertEqual(run.facts['workflow_asset']['version_ref'], published.public_id)
        self.assertEqual(run.facts['workflow_asset']['draft_revision'], 1)
        self.assertEqual(task.status, 'succeeded')

    def test_candidate_cannot_be_used_as_a_published_execution(self):
        draft, report, task = self.trial()
        with self.assertRaises(ControlError):
            self.studio().studio_execute_published(draft.public_id, task.studio_version_id.public_id,
                                                   self.environment.public_id, str(uuid4()))
        self.assertEqual(len(report.version_ids), 1)

    def test_another_candidate_cannot_borrow_completed_native_evaluation(self):
        _draft, _report, completed = self.complete_trial()
        graph = template()
        graph['nodes'][3]['config']['instruction'] = 'A different candidate must not borrow an earlier model evaluation.'
        other, report = self.compiled(graph)
        candidate = report._candidate()
        completed._set({'studio_version_id': candidate.id})
        with self.assertRaises(ControlError):
            self.studio().studio_publish(other.public_id, other.revision)
        self.assertFalse(other.published_version_id)

    def test_published_execution_rejects_a_version_from_another_definition(self):
        _draft, report, _task = self.complete_trial()
        published = report._publish()
        other = self.draft(name='Another definition')
        with self.assertRaises(ControlError):
            self.studio().studio_execute_published(other.public_id, published.public_id,
                                                   self.environment.public_id, str(uuid4()))

    def test_panel_poll_is_read_only_and_arrival_needs_current_manager(self):
        draft, _report, task = self.trial()
        self.stage(task, 'order', '10')
        before = (len(task.run_ids), task.revision, task.purchase_id.id)
        first = self.studio().studio_poll(task.public_id)
        second = self.studio().studio_poll(task.public_id)
        self.assertEqual(first, second)
        self.assertEqual(before, (len(task.run_ids), task.revision, task.purchase_id.id))
        self.assertEqual(first['inventory']['onhand'], 2)
        self.assertFalse(first['can_publish'])
        with self.assertRaises((ControlError, AccessError)):
            self.studio(self.worker).studio_arrival(task.public_id, '10', 'unit-forged-arrival', str(uuid4()))
        self.assertFalse(task.arrival_ids)

    def test_manager_can_poll_an_active_worker_run_without_becoming_its_actor(self):
        _draft, _report, task = self.trial()
        run = self.worker_record(task)._start_run({'fixture': 'No model; active run poll'}, str(uuid4()), execution_kind='stub')
        panel = self.studio().studio_poll(task.public_id)
        self.assertEqual(panel['ref'], task.public_id)
        self.assertEqual(panel['environment_ref'], self.environment.public_id)
        self.assertEqual(panel['runs'][0]['ref'], run.public_id)
        self.assertEqual(panel['runs'][0]['status'], 'running')
        self.assertEqual(run.actor_id, self.worker)
        self.assertFalse(run.call_ids)

    def test_native_effect_rejects_goal_policy_changed_away_from_the_compiled_start(self):
        _draft, _report, task = self.trial()
        task._set({'target_qty': '20'})
        with self.assertRaises(ControlError) as caught:
            self.stage(task, 'order', '18')
        self.assertEqual(caught.exception.code, 'studio_start_policy_mismatch')
        self.assertFalse(task.purchase_id)
        self.assertEqual(self.native_onhand(), 2)

    def test_terminal_goal_with_committed_active_run_can_recover_same_native_receipt(self):
        _draft, _report, task = self.trial()
        self.stage(task, 'order', '10')
        arrival = self.arrive(task, '10')
        run = self.stage(task, 'receive', '10', arrival, finish=False)
        self.assertEqual(task.status, 'succeeded')
        self.assertEqual(run.status, 'running')
        self.assertEqual(task.active_run_id, run)
        run._recover()
        self.assertEqual(run.status, 'verified')
        self.assertFalse(task.active_run_id)
        self.assertEqual(self.native_onhand(), 12)
        self.assertEqual(len(task.purchase_id.sudo().picking_ids), 1)


@tagged('-at_install', 'post_install')
class TestInventoryStudioHttp(StudioFixture, ReplenishmentFixture, SmbHttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.make_virtual_fixture()
        expires = datetime.now() + timedelta(days=1)
        cls.worker_key = cls.native['res.users.apikeys'].with_user(cls.worker)._generate('smb_replenishment', 'Studio unit scope', expires)
        cls.wrong_scope_key = cls.native['res.users.apikeys'].with_user(cls.worker)._generate('smb_control', 'Studio wrong unit scope', expires)
        cls.other = new_test_user(cls.native, login='studio_other_' + uuid4().hex[:8],
            groups='agentic_smb_replenishment.group_replenishment_worker', company_id=cls.virtual_company.id)
        cls.store.sudo().write({'member_ids': [Command.link(cls.other.id)]})
        cls.other_key = cls.native['res.users.apikeys'].with_user(cls.other)._generate('smb_replenishment', 'Studio other worker unit scope', expires)
        model = cls.native['smb.agent.definition'].with_user(cls.owner)
        cls.definition = model._new(cls.store, 'Studio HTTP fixture', template(), str(uuid4()))
        cls.compilation = cls.definition._compile()
        document = model.studio_test(cls.definition.public_id, cls.definition.revision, cls.environment.public_id, str(uuid4()))
        cls.task_ref = document['evaluation_task']['ref']

    def queue(self, *, credential=None, body=None):
        return self.url_open('/smb/v1/replenishment/studio/queue/read',
            json={'jsonrpc': '2.0', 'method': 'call', 'params': body or {}, 'id': 1},
            headers={'Authorization': 'Bearer ' + (credential or self.worker_key), 'Idempotency-Key': str(uuid4())})

    def test_worker_queue_returns_only_designated_pinned_task(self):
        packet = self.queue().json()['result']
        self.assertTrue(packet['ok'], packet.get('error'))
        self.assertEqual(packet['data']['task_refs'], [self.task_ref])
        self.assertTrue(packet['boundary']['native_purchase_and_stock'])
        self.assertNotIn(self.worker_key, str(packet))
        self.assertFalse(self.queue(credential=self.other_key).json()['result']['data']['task_refs'])

    def test_queue_rejects_wrong_scope_and_identity_injection(self):
        self.assertIn('error', self.queue(credential=self.wrong_scope_key).json())
        packet = self.queue(body={'worker_id': self.other.id}).json()['result']
        self.assertFalse(packet['ok'])
        self.assertEqual(packet['error']['code'], 'invalid_fields')

    def test_cookie_fallback_cannot_drive_the_worker_queue(self):
        self.authenticate(self.worker.login, self.worker.login)
        response = self.url_open('/smb/v1/replenishment/studio/queue/read',
            json={'jsonrpc': '2.0', 'method': 'call', 'params': {}, 'id': 1},
            headers={'Sec-Fetch-Dest': 'document', 'Sec-Fetch-Mode': 'navigate',
                     'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-User': '?1'})
        packet = response.json()['result']
        self.assertFalse(packet['ok'])
        self.assertEqual(packet['error']['code'], 'bearer_required')

    def test_browser_manager_poll_does_not_start_an_execution(self):
        self.authenticate(self.owner.login, self.owner.login)
        packet = self.url_open('/web/dataset/call_kw/smb.agent.definition/studio_poll',
            json={'jsonrpc': '2.0', 'method': 'call', 'params': {
                'model': 'smb.agent.definition', 'method': 'studio_poll', 'args': [self.task_ref], 'kwargs': {}}, 'id': 1}).json()
        self.assertNotIn('error', packet, packet.get('error'))
        self.assertEqual(packet['result']['ref'], self.task_ref)
        self.assertFalse(packet['result']['runs'])
