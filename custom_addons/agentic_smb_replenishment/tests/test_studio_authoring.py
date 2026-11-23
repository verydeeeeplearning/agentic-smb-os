"""Native GUI/authoring contracts; every model response in this module is an explicit unit stub."""

import copy
from datetime import datetime, timedelta
import json
from uuid import uuid4

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged
from odoo.addons.agentic_smb.tests.http_case import SmbHttpCase

from odoo.addons.agentic_smb.api.records import ControlError
from odoo.addons.agentic_smb.models.agent_compiler import template as legacy_template

from ..models.studio_compiler import compile_definition, template
from ..models.studio_authoring import INVENTORY_AUTHORING_PROFILE
from .common import ReplenishmentCommon, ReplenishmentFixture
from .test_studio import StudioFixture


class StudioAuthoringFixture(StudioFixture):
    def request_graph(self, draft=None, *, mode='suggest_only', key=None, text=None,
                      expected_revision=None, user=None, name='Unit natural-language inventory'):
        text = text or 'Unit stub request: create the supported inventory graph; no live model is called.'
        packet = self.studio(user).studio_authoring_request(
            definition_ref=draft.public_id if draft else None, store_ref=self.store.public_id,
            name=name, request_text=text, environment_ref=self.environment.public_id, mode=mode,
            key=key or str(uuid4()), intent='edit' if draft else 'create',
            expected_revision=(draft.revision if expected_revision is None else expected_revision) if draft else None)
        definition = self.owner_env()['smb.agent.definition'].search([
            ('public_id', '=', packet['document']['ref'])], limit=1)
        panel = packet['panel']
        reference = panel.get('request_ref') or panel.get('ref')
        request = self.owner_env()['smb.authoring.request'].search([('public_id', '=', reference)], limit=1)
        self.assertTrue(request, panel)
        return request, definition, packet

    def start_authoring(self, request):
        worker = self.worker_record(request)
        started = worker._start(str(uuid4()), 'stub', {'fixture': 'Explicit native authoring unit stub; no model call'})
        return worker, started['lease_epoch'], started['lease_token']

    def graph_proposal(self, graph=None, *, outcome='ready'):
        if graph is None and outcome == 'ready':
            graph = template()
            graph['nodes'][3]['config']['instruction'] = 'UNIT-NL: preserve independent arrival evidence and the purchase ceiling.'
            graph['edges'][0]['to'] = 'policy'
            graph['edges'][1] = {'from': 'policy', 'port': 'success', 'to': 'inventory'}
            graph['edges'][2] = {'from': 'inventory', 'port': 'success', 'to': 'planner'}
        return {'kind': 'inventory_graph', 'outcome': outcome, 'definition': graph,
                'explanation': 'Explicit unit provider proposal. No actual model or supplier was called.'}

    def propose_graph(self, request, graph=None, *, outcome='ready', proposal=None):
        proposal = proposal or self.graph_proposal(graph, outcome=outcome)
        worker, epoch, lease_token = self.start_authoring(request)
        call = worker._reserve(epoch, lease_token, str(uuid4()))
        call._settle(200, 80, 'unit_native_authoring_' + uuid4().hex)
        worker._log('model.input', {'call_ref': call.public_id, 'messages': [[{
            'role': 'human', 'content': request.request_text + ' EXPLICIT SIMULATED PROVIDER'}]]}, str(uuid4()))
        worker._log('model.output', {'call_ref': call.public_id, 'response_id': call.provider_response_id,
            'input_tokens': 200, 'output_tokens': 80,
            'message': {'tool_calls': [{'name': 'InventoryGraphProposal', 'args': proposal}]}}, str(uuid4()))
        for name in ('read_draft', 'read_authoring_rules'):
            content = {'base_ref': request.base_revision_id.public_id,
                       'base_hash': request.base_revision_id.definition_hash,
                       'definition': request.base_revision_id.definition} if name == 'read_draft' else {
                           'proposal_kind': 'inventory_graph', 'publication_allowed': False, 'effect_scope': 'draft_only'}
            worker._log('tool.end', {'result': {'name': name, 'content': json.dumps(content)}}, str(uuid4()))
        patch = worker._propose(proposal, epoch, lease_token)
        return patch.with_user(self.owner) if patch else patch, worker, epoch, lease_token

    def authoring_action(self, request, action, user=None):
        return self.studio(user).studio_authoring_action(request.public_id, action)


class TestInventoryStudioAuthoring(StudioAuthoringFixture, ReplenishmentCommon):
    def test_creation_enqueues_one_empty_native_definition_without_business_effect(self):
        request, draft, packet = self.request_graph(mode='apply_within_scope')
        self.assertEqual(request.definition_id, draft)
        self.assertEqual(request.proposal_kind, 'inventory_graph')
        self.assertEqual(request.intent, 'create')
        self.assertEqual(request.studio_environment_id, self.environment)
        self.assertEqual(request.designated_worker_id, self.worker)
        self.assertEqual(request.status, 'queued')
        self.assertEqual(draft.current_revision_id.definition['schema_version'], 3)
        self.assertFalse(draft.current_revision_id.definition['nodes'])
        self.assertFalse(request.call_ids)
        self.assertFalse(request.patch_ids)
        self.assertFalse(draft.studio_task_ids)
        self.assertFalse(draft.published_version_id)
        self.assertEqual(self.native_onhand(), 2)
        self.assertEqual(packet['document']['ref'], draft.public_id)

    def test_creation_intent_replay_is_semantic_and_keeps_one_request_and_definition(self):
        key = str(uuid4())
        first, draft, _packet = self.request_graph(key=key)
        second, repeated, _packet = self.request_graph(key=key)
        self.assertEqual((first, draft), (second, repeated))
        with self.assertRaises(ControlError):
            self.request_graph(key=key, text='A different instruction cannot reuse this creation intent.')
        self.assertEqual(self.owner_env()['smb.authoring.request'].search_count([('definition_id', '=', draft.id)]), 1)

    def test_complete_proposal_fills_the_same_definition_and_normalizes_connections(self):
        request, draft, _packet = self.request_graph(mode='apply_within_scope')
        base = draft.current_revision_id
        raw = self.graph_proposal()['definition']
        patch, worker, _epoch, _token = self.propose_graph(request, raw)
        patch.with_user(worker.env.user)._apply(automatic=True)
        expected, fingerprint = compile_definition(raw)
        self.assertEqual(draft.revision, 2)
        self.assertEqual(draft.current_revision_id.definition, expected)
        self.assertEqual(draft.current_revision_id.definition_hash, fingerprint)
        self.assertEqual(draft.current_revision_id.parent_id, base)
        self.assertEqual(draft.current_revision_id.origin, 'authoring')
        self.assertEqual(draft.current_revision_id.authoring_patch_id, patch)
        self.assertEqual(patch.proposed_definition, raw)
        self.assertEqual(patch.candidate, expected)
        self.assertNotEqual(raw['nodes'], expected['nodes'])
        self.assertFalse(draft.studio_task_ids)
        self.assertFalse(draft.published_version_id)

    def test_ready_and_nonready_proposal_replays_keep_one_patch_with_native_null_operations(self):
        for outcome in ('ready', 'unsupported', 'needs_information'):
            with self.subTest(outcome=outcome):
                request, _draft, _packet = self.request_graph()
                proposal = self.graph_proposal(outcome=outcome)
                patch, worker, epoch, lease_token = self.propose_graph(request, proposal=proposal)
                patch._validate()
                self.assertFalse(patch.operations)
                repeated = worker._propose(proposal, epoch, lease_token)
                self.assertEqual(repeated, patch.with_user(worker.env.user))
                self.assertEqual(len(request.patch_ids), 1)

    def test_nullable_native_fields_do_not_allow_empty_legacy_scope_or_patch(self):
        env = self.owner_env()
        source = env['smb.knowledge.document']._register_source(self.store, 'Unit legacy authoring',
            'unit-legacy.txt', b'Synthetic legacy source; no external provider.', str(uuid4()))
        source.action_convert()
        source.current_rendition_id.action_approve()
        source.current_rendition_id.action_index()
        draft = self.studio()._new(self.store, 'Unit legacy graph', legacy_template([source.current_index_id.public_id]), str(uuid4()))
        model = env['smb.authoring.request']
        with self.assertRaises(ControlError):
            model._new(draft, 'An empty legacy scope must remain invalid.', [], 'suggest_only', str(uuid4()))
        request = model._new(draft, 'Keep the legacy patch contract.', ['manual'], 'suggest_only', str(uuid4()))
        legacy_worker = new_test_user(self.native, login='native_legacy_author_' + uuid4().hex,
            groups='agentic_smb.group_smb_worker', company_id=self.virtual_company.id)
        self.store.sudo().write({'member_ids': [Command.link(legacy_worker.id)]})
        worker = request.with_user(legacy_worker).with_context(allowed_company_ids=[self.virtual_company.id])
        lease = worker._start(str(uuid4()), 'stub', {'fixture': 'Legacy validation remains bounded'})
        epoch, lease_token = lease['lease_epoch'], lease['lease_token']
        call = worker._reserve(epoch, lease_token, str(uuid4()))
        call._settle(100, 50, 'unit_legacy_empty_patch_' + uuid4().hex)
        proposal = {'operations': [], 'explanation': 'This deliberately empty legacy patch must be rejected.'}
        worker._log('model.input', {'call_ref': call.public_id, 'messages': [[{
            'role': 'human', 'content': 'Explicit legacy stub; no real model called.'}]]}, str(uuid4()))
        worker._log('model.output', {'call_ref': call.public_id, 'response_id': call.provider_response_id,
            'input_tokens': 100, 'output_tokens': 50,
            'message': {'tool_calls': [{'name': 'DraftPatchProposal', 'args': proposal}]}}, str(uuid4()))
        for name in ('read_draft', 'read_authoring_rules'):
            worker._log('tool.end', {'result': {'name': name, 'content': '{}'}}, str(uuid4()))
        with self.assertRaises(ControlError) as caught:
            worker._propose(proposal, epoch, lease_token)
        self.assertEqual(caught.exception.code, 'invalid_authoring_proposal')
        self.assertEqual(request.profile['max_output_tokens'], 1500)
        self.assertFalse(request.patch_ids)

    def test_gui_to_natural_language_to_gui_uses_one_history_and_keeps_native_publish_gate(self):
        draft = self.draft()
        gui = copy.deepcopy(draft.current_revision_id.definition)
        gui['nodes'][3]['config']['instruction'] += ' UNIT-GUI: preserve this manual instruction.'
        gui['layout']['planner']['x'] = 170
        self.studio().studio_save(draft.public_id, gui, draft.revision, str(uuid4()))
        request, same, _packet = self.request_graph(draft, mode='apply_within_scope')
        proposal = copy.deepcopy(gui)
        proposal['nodes'][0]['config']['target_qty'] = '14'
        patch, worker, _epoch, _token = self.propose_graph(request, proposal)
        patch.with_user(worker.env.user)._apply(automatic=True)
        self.assertEqual(same, draft)
        self.assertIn('UNIT-GUI', draft.current_revision_id.definition['nodes'][3]['config']['instruction'])
        later = copy.deepcopy(draft.current_revision_id.definition)
        later['nodes'][0]['config']['target_qty'] = '12'
        later['nodes'][3]['config']['instruction'] += ' UNIT-GUI-AFTER-NL.'
        self.studio().studio_save(draft.public_id, later, draft.revision, str(uuid4()))
        report = draft._compile()
        self.assertTrue(report.valid)
        packet = self.studio().studio_test(draft.public_id, draft.revision, self.environment.public_id, str(uuid4()))
        task = self.owner_env()['smb.replenishment.task'].search([('public_id', '=', packet['evaluation_task']['ref'])])
        self.stage(task, 'order', '10', execution_kind='stub')
        self.stage(task, 'receive', '10', self.arrive(task, '10'), execution_kind='stub')
        self.assertEqual(task.status, 'succeeded')
        self.assertEqual(self.native_onhand(), 12)
        self.assertIn('UNIT-GUI-AFTER-NL', task.run_ids[0].facts['workflow_asset']['definition']['nodes'][3]['config']['instruction'])
        with self.assertRaises(ControlError):
            self.studio().studio_publish(draft.public_id, draft.revision)
        self.assertFalse(draft.published_version_id)

    def test_unsupported_and_missing_information_are_persisted_without_fabricating_a_graph(self):
        for outcome in ('unsupported', 'needs_information'):
            with self.subTest(outcome=outcome):
                request, draft, _packet = self.request_graph(mode='apply_within_scope')
                patch, worker, _epoch, _token = self.propose_graph(request, outcome=outcome)
                patch.with_user(worker.env.user)._apply(automatic=True)
                self.assertEqual(patch.proposal_outcome, outcome)
                self.assertFalse(patch.proposed_definition)
                self.assertFalse(patch.applied_revision_id)
                self.assertFalse(patch.candidate)
                self.assertEqual(draft.revision, 1)
                self.assertFalse(draft.studio_task_ids)
                recorded = self.env['smb.feature.request'].sudo().search([('source_ref', '=', request.public_id)])
                self.assertEqual(len(recorded), int(outcome == 'unsupported'))
                if recorded:
                    self.assertEqual((recorded.store_id, recorded.request_text, recorded.reason),
                                     (request.store_id, request.request_text, patch.explanation))

    def test_native_compiler_rejects_executable_and_authority_injection(self):
        cases = []
        graph = template(); graph['nodes'][4]['config']['tool_key'] = 'supplier.send_order'; cases.append(graph)
        graph = template(); graph['nodes'][3]['config']['model'] = 'unbounded-model'; cases.append(graph)
        graph = template(); graph['nodes'][0]['config']['budget_minor'] = True; cases.append(graph)
        graph = template(); graph['nodes'][0]['config']['target_qty'] = 12; cases.append(graph)
        graph = template(); graph['environment_ref'] = 'forged'; cases.append(graph)
        graph = template(); graph['edges'][-1]['to'] = 'start'; cases.append(graph)
        for graph in cases:
            with self.subTest(graph=graph):
                request, draft, _packet = self.request_graph(mode='apply_within_scope')
                patch, worker, _epoch, _token = self.propose_graph(request, graph)
                patch.with_user(worker.env.user)._apply(automatic=True)
                self.assertEqual(patch.status, 'invalid')
                self.assertFalse(patch.applied_revision_id)
                self.assertEqual(draft.revision, 1)

    def test_suggested_graph_requires_creator_apply_and_replays_one_revision(self):
        request, draft, _packet = self.request_graph()
        patch, worker, _epoch, _token = self.propose_graph(request)
        patch._validate()
        self.assertEqual(draft.revision, 1)
        with self.assertRaises(ControlError):
            patch.with_user(worker.env.user)._apply(automatic=True)
        self.authoring_action(request, 'apply')
        applied = draft.current_revision_id
        self.authoring_action(request, 'apply')
        self.assertEqual(draft.revision, 2)
        self.assertEqual(draft.current_revision_id, applied)

    def test_reject_does_not_change_the_draft_or_allow_late_application(self):
        request, draft, _packet = self.request_graph()
        patch, _worker, _epoch, _token = self.propose_graph(request)
        self.authoring_action(request, 'reject')
        self.assertIn(patch.status, ('cancelled', 'rejected'))
        try:
            self.authoring_action(request, 'apply')
        except ControlError:
            pass
        self.assertEqual(draft.revision, 1)
        self.assertFalse(patch.applied_revision_id)

    def test_gui_edit_conflict_preserves_both_graphs_and_old_base(self):
        request, draft, _packet = self.request_graph(self.draft())
        base = request.base_revision_id
        patch, _worker, _epoch, _token = self.propose_graph(request)
        patch._validate()
        candidate = copy.deepcopy(patch.candidate)
        manual = copy.deepcopy(draft.current_revision_id.definition)
        manual['nodes'][3]['config']['instruction'] = 'Manual GUI save won the compare-and-swap.'
        self.studio().studio_save(draft.public_id, manual, draft.revision, str(uuid4()))
        self.authoring_action(request, 'apply')
        self.assertEqual(patch.status, 'conflict')
        self.assertEqual(draft.current_revision_id.definition, manual)
        self.assertEqual(patch.candidate, candidate)
        self.assertEqual(request.base_revision_id, base)
        self.assertFalse(patch.applied_revision_id)

    def test_edit_intake_rejects_a_stale_gui_revision_without_a_ghost_request(self):
        draft = self.draft()
        manual = copy.deepcopy(draft.current_revision_id.definition)
        manual['layout']['start']['x'] = 70
        draft._save(manual, draft.revision, str(uuid4()))
        with self.assertRaises(ControlError):
            self.request_graph(draft, expected_revision=1)
        self.assertFalse(self.owner_env()['smb.authoring.request'].search([('definition_id', '=', draft.id)]))

    def test_revert_creates_a_revision_and_cannot_erase_a_later_gui_save(self):
        request, draft, _packet = self.request_graph(self.draft())
        patch, _worker, _epoch, _token = self.propose_graph(request)
        self.authoring_action(request, 'apply')
        applied = draft.current_revision_id
        self.authoring_action(request, 'revert')
        self.assertEqual(draft.current_revision_id.definition, request.base_revision_id.definition)
        self.assertEqual(draft.current_revision_id.parent_id, applied)
        self.assertEqual(draft.current_revision_id.origin, 'authoring_revert')
        self.authoring_action(request, 'revert')
        self.assertEqual(draft.revision, 3)
        next_request, _draft, _packet = self.request_graph(draft)
        next_patch, _worker, _epoch, _token = self.propose_graph(next_request)
        self.authoring_action(next_request, 'apply')
        manual = copy.deepcopy(draft.current_revision_id.definition)
        manual['layout']['planner']['x'] += 10
        draft._save(manual, draft.revision, str(uuid4()))
        self.authoring_action(next_request, 'revert')
        self.assertEqual(draft.current_revision_id.definition, manual)
        self.assertFalse(next_patch.reverted_revision_id)

    def test_cancel_before_claim_and_inflight_output_prevent_new_draft_effects(self):
        queued, draft, _packet = self.request_graph(mode='apply_within_scope')
        self.authoring_action(queued, 'cancel')
        with self.assertRaises(ControlError):
            self.start_authoring(queued)
        self.assertFalse(queued.call_ids)
        request, second, _packet = self.request_graph(mode='apply_within_scope')
        worker, epoch, lease_token = self.start_authoring(request)
        call = worker._reserve(epoch, lease_token, str(uuid4()))
        self.authoring_action(request, 'cancel')
        call._settle(200, 80, 'unit_native_cancelled_' + uuid4().hex)
        self.assertIsNone(worker._propose(self.graph_proposal(), epoch, lease_token))
        with self.assertRaises(ControlError):
            worker._reserve(epoch, lease_token, str(uuid4()))
        self.assertEqual(call.status, 'settled')
        self.assertEqual((draft.revision, second.revision), (1, 1))
        self.assertFalse(request.patch_ids)

    def test_cancel_after_apply_does_not_claim_to_restore_an_old_graph(self):
        request, draft, _packet = self.request_graph()
        patch, _worker, _epoch, _token = self.propose_graph(request)
        self.authoring_action(request, 'apply')
        applied = draft.current_revision_id
        self.authoring_action(request, 'cancel')
        self.assertEqual(draft.current_revision_id, applied)
        self.assertEqual(patch.status, 'applied')
        self.assertFalse(patch.reverted_revision_id)

    def test_current_creator_membership_is_required_even_for_an_applied_replay(self):
        request, draft, _packet = self.request_graph()
        _patch, _worker, _epoch, _token = self.propose_graph(request)
        self.authoring_action(request, 'apply')
        applied = draft.current_revision_id
        self.store.sudo().write({'member_ids': [Command.unlink(self.owner.id)]})
        with self.assertRaises((ControlError, AccessError)):
            self.authoring_action(request, 'apply')
        self.assertEqual(draft.sudo().current_revision_id, applied.sudo())

    def test_other_manager_cannot_borrow_an_environment_owned_by_the_creator(self):
        other = new_test_user(self.native, login='native_authoring_manager_' + uuid4().hex,
            groups='agentic_smb_replenishment.group_replenishment_manager', company_id=self.virtual_company.id)
        self.store.sudo().write({'member_ids': [Command.link(other.id)]})
        before = (self.owner_env()['smb.agent.definition'].search_count([('store_id', '=', self.store.id)]),
                  self.owner_env()['smb.authoring.request'].search_count([('store_id', '=', self.store.id)]))
        with self.assertRaises(ControlError) as caught:
            self.request_graph(user=other)
        self.assertEqual((caught.exception.code, caught.exception.status), ('studio_environment_scope', 403))
        after = (self.owner_env()['smb.agent.definition'].search_count([('store_id', '=', self.store.id)]),
                 self.owner_env()['smb.authoring.request'].search_count([('store_id', '=', self.store.id)]))
        self.assertEqual(before, after)

    def test_designated_worker_is_exact_without_granting_legacy_worker_authority(self):
        request, _draft, _packet = self.request_graph()
        self.assertFalse(self.worker.with_user(self.worker).has_group('agentic_smb.group_smb_worker'))
        self.store.sudo().write({'member_ids': [Command.link(self.outsider.id)]})
        with self.assertRaises(ControlError):
            self.worker_record(request).with_user(self.outsider)._start(str(uuid4()), 'stub', {})
        worker, _epoch, _token = self.start_authoring(request)
        self.assertEqual(worker.worker_id, self.worker)
        self.assertFalse(self.worker.with_user(self.worker).has_group('agentic_smb.group_smb_worker'))

    def test_native_authoring_budget_and_unknown_usage_do_not_borrow_legacy_limits(self):
        request, _draft, _packet = self.request_graph()
        self.assertEqual((request.profile['max_input_tokens'], request.profile['max_output_tokens']), (16000, 5000))
        worker, epoch, lease_token = self.start_authoring(request)
        first = worker._reserve(epoch, lease_token, str(uuid4()))
        self.assertEqual((first.reserved_tokens, first.reserved_micro_usd), (21000, 4100))
        first._unknown()
        with self.assertRaises(ControlError):
            worker._reserve(epoch, lease_token, str(uuid4()))
        first._settle(16000, 5000, 'unit_native_usage_0')
        for index in range(1, 4):
            call = worker._reserve(epoch, lease_token, str(uuid4()))
            call._settle(16000, 5000, 'unit_native_usage_' + str(index))
        budget = request._budget()
        self.assertEqual((budget['calls'], budget['used_or_held_tokens'], budget['used_or_held_micro_usd']), (4, 84000, 16400))
        with self.assertRaises(ControlError):
            worker._reserve(epoch, lease_token, str(uuid4()))

    def test_historical_native_profile_keeps_frozen_old_limits_and_schema3_rules(self):
        request, draft, _packet = self.request_graph()
        # Explicit persisted-history fixture: current requests snapshot the newest profile.
        request._set({'profile': dict(INVENTORY_AUTHORING_PROFILE)})
        old_profile = copy.deepcopy(request.profile)
        newer, _new_draft, _packet = self.request_graph()
        self.assertEqual(newer.profile['version'], 'inventory-authoring-luna-3')
        self.assertEqual(request.profile, old_profile)
        worker, epoch, token = self.start_authoring(request)
        call = worker._reserve(epoch, token, str(uuid4()))
        self.assertEqual((call.reserved_tokens, call.reserved_micro_usd), (13000, 2500))
        call._settle(100, 20, 'unit_historical_native_profile')
        self.assertEqual(worker._budget_limits()['token_limit'], 52000)
        self.assertEqual(worker._budget_limits()['cost_limit_micro_usd'], 10000)
        self.assertEqual(worker._rules()['validation_scope']['schema_version'], 3)
        self.assertEqual(draft.revision, 1)

    def test_reconnect_read_is_stable_and_does_not_start_worker_or_reset_scope(self):
        request, draft, _packet = self.request_graph()
        first = self.studio().studio_authoring_read(request.public_id)
        second = self.studio().studio_authoring_read(request.public_id)
        self.assertEqual(first, second)
        self.assertEqual(request.base_revision_id, draft.current_revision_id)
        self.assertEqual(request.status, 'queued')
        self.assertFalse(request.worker_id)
        self.assertFalse(request.call_ids)

    def test_individual_model_token_caps_block_proposals_even_within_combined_reservation(self):
        for input_tokens, output_tokens in ((100, 5001), (16001, 100)):
            with self.subTest(input_tokens=input_tokens, output_tokens=output_tokens):
                request, draft, _packet = self.request_graph(mode='apply_within_scope')
                worker, epoch, lease_token = self.start_authoring(request)
                call = worker._reserve(epoch, lease_token, str(uuid4()))
                call._settle(input_tokens, output_tokens, 'unit_native_overrun_' + uuid4().hex)
                self.assertTrue(call.overrun)
                self.assertLess(input_tokens + output_tokens, call.reserved_tokens)
                self.assertLess(call.actual_micro_usd, call.reserved_micro_usd)
                proposal = self.graph_proposal()
                worker._log('model.input', {'call_ref': call.public_id, 'messages': [[{
                    'role': 'human', 'content': 'Explicit simulated provider profile-overrun fixture.'}]]}, str(uuid4()))
                worker._log('model.output', {'call_ref': call.public_id, 'response_id': call.provider_response_id,
                    'input_tokens': input_tokens, 'output_tokens': output_tokens,
                    'message': {'tool_calls': [{'name': 'InventoryGraphProposal', 'args': proposal}]}}, str(uuid4()))
                for name in ('read_draft', 'read_authoring_rules'):
                    worker._log('tool.end', {'result': {'name': name, 'content': '{}'}}, str(uuid4()))
                with self.assertRaises(ControlError) as caught:
                    worker._propose(proposal, epoch, lease_token)
                self.assertEqual(caught.exception.code, 'authoring_trace_or_usage_incomplete')
                with self.assertRaises(ControlError):
                    worker._reserve(epoch, lease_token, str(uuid4()))
                self.assertEqual(draft.revision, 1)
                self.assertFalse(request.patch_ids)

    def test_owner_role_loss_blocks_new_actions_but_preserves_sealed_worker_closing(self):
        request, draft, _packet = self.request_graph(mode='apply_within_scope')
        worker, epoch, lease_token = self.start_authoring(request)
        call = worker._reserve(epoch, lease_token, str(uuid4()))
        self.owner.sudo().write({'group_ids': [Command.unlink(self.env.ref(
            'agentic_smb_replenishment.group_replenishment_manager').id)]})
        with self.assertRaises(ControlError):
            worker._reserve(epoch, lease_token, str(uuid4()))
        call._settle(200, 80, 'unit_native_revoked_' + uuid4().hex)
        worker._log('failure', {'code': 'unit_creator_role_revoked_after_reservation'}, str(uuid4()))
        with self.assertRaises(ControlError):
            worker._propose(self.graph_proposal(), epoch, lease_token)
        worker._finish('failed', {'code': 'unit_creator_role_revoked_after_reservation'}, epoch, lease_token)
        self.assertEqual(request.sudo().status, 'failed')
        self.assertTrue(request.sudo().finished_at)
        self.assertEqual(call.status, 'settled')
        self.assertFalse(request.sudo().patch_ids)
        self.assertEqual(draft.sudo().revision, 1)

    def test_current_environment_worker_drift_does_not_discard_accepted_usage(self):
        request, draft, _packet = self.request_graph(mode='apply_within_scope')
        worker, epoch, lease_token = self.start_authoring(request)
        call = worker._reserve(epoch, lease_token, str(uuid4()))
        self.store.sudo().write({'member_ids': [Command.link(self.outsider.id)]})
        # Environment has no public mutation path. This is an explicit private corruption fixture.
        self.env.cr.execute('UPDATE smb_replenishment_environment SET studio_worker_id=%s WHERE id=%s',
                            [self.outsider.id, self.environment.id])
        self.environment.invalidate_recordset(['studio_worker_id'])
        with self.assertRaises(ControlError):
            worker._reserve(epoch, lease_token, str(uuid4()))
        call._settle(200, 80, 'unit_native_binding_drift_' + uuid4().hex)
        worker._log('failure', {'code': 'unit_environment_binding_changed_after_reservation'}, str(uuid4()))
        worker._finish('failed', {'code': 'unit_environment_binding_changed_after_reservation'}, epoch, lease_token)
        self.assertEqual(request.status, 'failed')
        self.assertEqual(call.status, 'settled')
        self.assertEqual(draft.revision, 1)

    def test_history_read_and_cancel_after_binding_drift_cannot_apply_or_revert(self):
        for applied in (False, True):
            with self.subTest(applied=applied):
                request, draft, _packet = self.request_graph(self.draft())
                patch, _worker, _epoch, _token = self.propose_graph(request)
                self.authoring_action(request, 'validate')
                if applied:
                    self.authoring_action(request, 'apply')
                saved = draft.current_revision_id
                # Deliberately corrupt the immutable binding to exercise the defensive current-scope gate.
                self.env.cr.execute('UPDATE smb_replenishment_environment SET studio_worker_id=%s WHERE id=%s',
                                    [self.outsider.id, self.environment.id])
                self.environment.invalidate_recordset(['studio_worker_id'])
                panel = self.studio().studio_authoring_read(request.public_id)
                self.assertFalse(panel['can_apply'])
                self.assertFalse(panel['can_revert'])
                for action in ('validate', 'apply', 'revert'):
                    with self.assertRaises(ControlError):
                        self.authoring_action(request, action)
                self.authoring_action(request, 'cancel')
                self.assertEqual(draft.current_revision_id, saved)
                self.assertFalse(patch.reverted_revision_id)
                self.env.cr.execute('UPDATE smb_replenishment_environment SET studio_worker_id=%s WHERE id=%s',
                                    [self.worker.id, self.environment.id])
                self.environment.invalidate_recordset(['studio_worker_id'])

    def test_closing_does_not_bypass_the_workers_current_store_membership(self):
        request, _draft, _packet = self.request_graph()
        worker, epoch, lease_token = self.start_authoring(request)
        call = worker._reserve(epoch, lease_token, str(uuid4()))
        self.store.sudo().write({'member_ids': [Command.unlink(self.worker.id)]})
        with self.assertRaises((ControlError, AccessError)):
            call._settle(200, 80, 'unit_native_removed_worker_' + uuid4().hex)
        with self.assertRaises((ControlError, AccessError)):
            worker._log('failure', {'code': 'unit_removed_worker'}, str(uuid4()))
        self.assertEqual(call.sudo().status, 'held')


@tagged('-at_install', 'post_install')
class TestInventoryStudioAuthoringHttp(StudioAuthoringFixture, ReplenishmentFixture, SmbHttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.make_virtual_fixture()
        expires = datetime.now() + timedelta(days=1)
        cls.worker_key = cls.native['res.users.apikeys'].with_user(cls.worker)._generate('smb_replenishment', 'Native authoring unit scope', expires)
        cls.control_key = cls.native['res.users.apikeys'].with_user(cls.worker)._generate('smb_control', 'Wrong native authoring unit scope', expires)
        cls.store.sudo().write({'member_ids': [Command.link(cls.outsider.id)]})
        cls.other_key = cls.native['res.users.apikeys'].with_user(cls.outsider)._generate('smb_replenishment', 'Other native authoring worker', expires)
        model = cls.native['smb.agent.definition'].with_user(cls.owner)
        packet = model.studio_authoring_request(None, cls.store.public_id, 'Native authoring HTTP fixture',
            'Explicit HTTP unit fixture; no real model call.', cls.environment.public_id, 'suggest_only', str(uuid4()), intent='create')
        panel = packet['panel']
        cls.request_ref = panel.get('request_ref') or panel.get('ref')

    def api(self, action='read', body=None, *, credential=None, queue=False, key=None, call_ref=None):
        namespace = 'calls/' + call_ref if call_ref else 'requests/' + self.request_ref
        path = '/smb/v1/replenishment/authoring/queue/read' if queue else '/smb/v1/replenishment/authoring/' + namespace + '/' + action
        return self.url_open(path, json={'jsonrpc': '2.0', 'method': 'call', 'params': body or {}, 'id': 1},
            headers={'Authorization': 'Bearer ' + (credential or self.worker_key), 'Idempotency-Key': key or str(uuid4())})

    def test_queue_is_read_only_and_only_returns_current_designated_requests(self):
        packet = self.api(queue=True).json()['result']
        self.assertTrue(packet['ok'], packet.get('error'))
        self.assertEqual(packet['data']['request_refs'], [self.request_ref])
        other = self.api(queue=True, credential=self.other_key).json()['result']
        self.assertTrue(other['ok'])
        self.assertFalse(other['data']['request_refs'])
        record = self.native['smb.authoring.request'].search([('public_id', '=', self.request_ref)])
        self.assertEqual(record.status, 'queued')
        self.assertFalse(record.call_ids)

    def test_wrong_scope_cookie_fallback_and_identity_injection_are_rejected(self):
        self.assertIn('error', self.api(queue=True, credential=self.control_key).json())
        forged = self.api('start', {'instance': str(uuid4()), 'execution_kind': 'stub', 'sdk_versions': {}, 'worker_id': self.outsider.id}).json()['result']
        self.assertFalse(forged['ok'])
        self.assertEqual(forged['error']['code'], 'invalid_fields')
        self.authenticate(self.worker.login, self.worker.login)
        packet = self.url_open('/smb/v1/replenishment/authoring/queue/read',
            json={'jsonrpc': '2.0', 'method': 'call', 'params': {}, 'id': 1},
            headers={'Sec-Fetch-Dest': 'document', 'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-User': '?1'}).json()['result']
        self.assertFalse(packet['ok'])
        self.assertEqual(packet['error']['code'], 'bearer_required')

    def test_scoped_native_authoring_key_cannot_use_general_json2_rpc(self):
        response = self.url_open('/json/2/res.partner/search_count', json={'domain': []},
            headers={'Authorization': 'Bearer ' + self.worker_key, 'Connection': 'close'})
        self.assertIn(response.status_code, (401, 403))

    def test_manager_browser_poll_reads_the_same_request_without_starting_models(self):
        self.authenticate(self.owner.login, self.owner.login)
        packet = self.url_open('/web/dataset/call_kw/smb.agent.definition/studio_authoring_read',
            json={'jsonrpc': '2.0', 'method': 'call', 'params': {'model': 'smb.agent.definition',
                'method': 'studio_authoring_read', 'args': [self.request_ref], 'kwargs': {}}, 'id': 1}).json()
        self.assertNotIn('error', packet, packet.get('error'))
        self.assertIn(self.request_ref, str(packet['result']))
        record = self.native['smb.authoring.request'].search([('public_id', '=', self.request_ref)])
        self.assertEqual(record.status, 'queued')
        self.assertFalse(record.call_ids)

    def test_owner_role_revocation_still_accepts_received_usage_event_and_failed_finish(self):
        started = self.api('start', {'instance': str(uuid4()), 'execution_kind': 'stub', 'sdk_versions': {'fixture': 'HTTP closing'}}).json()['result']
        self.assertTrue(started['ok'], started.get('error'))
        lease = {name: started['data'][name] for name in ('lease_epoch', 'lease_token')}
        reserved = self.api('reserve', lease).json()['result']
        self.assertTrue(reserved['ok'], reserved.get('error'))
        self.owner.sudo().write({'group_ids': [Command.unlink(self.env.ref(
            'agentic_smb_replenishment.group_replenishment_manager').id)]})
        self.assertFalse(self.api('reserve', lease).json()['result']['ok'])
        settled = self.api('settle', {'input_tokens': 200, 'output_tokens': 80,
            'response_id': 'unit_native_http_closed_' + uuid4().hex}, call_ref=reserved['data']['call_ref']).json()['result']
        self.assertTrue(settled['ok'], settled.get('error'))
        event = self.api('event', {'kind': 'failure', 'payload': {'code': 'unit_current_owner_revoked'}}).json()['result']
        self.assertTrue(event['ok'], event.get('error'))
        finished = self.api('finish', dict(lease, status='failed', result={'code': 'unit_current_owner_revoked'})).json()['result']
        self.assertTrue(finished['ok'], finished.get('error'))
        self.assertEqual(finished['data']['status'], 'failed')

    def test_binding_drift_preserves_owner_cancel_and_sealed_worker_read_and_closing(self):
        started = self.api('start', {'instance': str(uuid4()), 'execution_kind': 'stub', 'sdk_versions': {'fixture': 'HTTP drift'}}).json()['result']
        self.assertTrue(started['ok'], started.get('error'))
        lease = {name: started['data'][name] for name in ('lease_epoch', 'lease_token')}
        reserved = self.api('reserve', lease).json()['result']
        self.assertTrue(reserved['ok'], reserved.get('error'))
        # Explicit private corruption: immutable Environment has no public worker reassignment API.
        self.env.cr.execute('UPDATE smb_replenishment_environment SET studio_worker_id=%s WHERE id=%s',
                            [self.outsider.id, self.environment.id])
        self.environment.invalidate_recordset(['studio_worker_id'])
        own_read = self.api().json()['result']
        self.assertTrue(own_read['ok'], own_read.get('error'))
        self.assertEqual(own_read['data']['request_ref'], self.request_ref)
        self.assertFalse(self.api('reserve', lease).json()['result']['ok'])
        model = self.native['smb.agent.definition'].with_user(self.owner)
        self.assertIn(self.request_ref, str(model.studio_authoring_read(self.request_ref)))
        model.studio_authoring_action(self.request_ref, 'cancel')
        settled = self.api('settle', {'input_tokens': 200, 'output_tokens': 80,
            'response_id': 'unit_native_http_drift_' + uuid4().hex}, call_ref=reserved['data']['call_ref']).json()['result']
        self.assertTrue(settled['ok'], settled.get('error'))
        event = self.api('event', {'kind': 'failure', 'payload': {'code': 'unit_binding_drift_cancelled'}}).json()['result']
        self.assertTrue(event['ok'], event.get('error'))
        finished = self.api('finish', dict(lease, status='cancelled', result={'cancelled': True})).json()['result']
        self.assertTrue(finished['ok'], finished.get('error'))
        self.assertEqual(finished['data']['status'], 'cancelled')
