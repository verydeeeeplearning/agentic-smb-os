import copy
from uuid import uuid4

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import Form

from .test_knowledge_builder import KnowledgeBuilderCommon
from odoo.addons.agentic_smb.models.control_record import ControlError


class AuthoringCommon(KnowledgeBuilderCommon):
    def authoring(self, mode='suggest_only'):
        draft, compilation, source, index = self.compiled()
        request = self.env_for()['smb.authoring.request']._new(draft, '검색 결과 수를 1로 바꿔 주세요.', ['manual'], mode, str(uuid4()))
        return request, draft, source

    def start(self, request):
        worker = request.with_user(self.worker)
        started = worker._start(str(uuid4()), 'stub', {'fixture': 'i4a'})
        return worker, started['lease_epoch'], started['lease_token']

    def proposal(self, request, operations=None):
        worker, epoch, lease_token = self.start(request)
        proposal = {'operations': operations or [{'op': 'test', 'path': '/nodes/1/id', 'value': 'manual'},
            {'op': 'replace', 'path': '/nodes/1/config/top_k', 'value': 1}], 'explanation': '검색 결과 수를 1로 변경합니다.'}
        call = worker._reserve(epoch, lease_token, str(uuid4()))
        call._settle(100, 50, 'fixture-authoring-' + uuid4().hex)
        worker._log('model.input', {'call_ref': call.public_id, 'messages': [[{'role': 'human', 'content': request.request_text}]]}, str(uuid4()))
        worker._log('model.output', {'call_ref': call.public_id, 'response_id': call.provider_response_id,
            'input_tokens': 100, 'output_tokens': 50, 'message': {'tool_calls': [{'name': 'DraftPatchProposal', 'args': proposal}]}}, str(uuid4()))
        for name in ('read_draft', 'read_authoring_rules'):
            worker._log('tool.end', {'result': {'name': name, 'content': '{}'}}, str(uuid4()))
        patch = worker._propose(proposal, epoch, lease_token)
        return patch.with_user(self.owner), worker, epoch, lease_token


class TestAuthoring(AuthoringCommon):
    def test_request_replay_keeps_base_and_scope(self):
        request, draft, source = self.authoring()
        key = str(uuid4())
        first = self.env_for()['smb.authoring.request']._new(draft, 'one', ['manual'], 'suggest_only', key)
        self.assertEqual(first, self.env_for()['smb.authoring.request']._new(draft, 'one', ['manual'], 'suggest_only', key))
        with self.assertRaises(ControlError):
            self.env_for()['smb.authoring.request']._new(draft, 'changed', ['manual'], 'suggest_only', key)
        with self.assertRaises(ControlError):
            self.env_for()['smb.authoring.request']._new(draft, 'bad', ['apply'], 'apply_within_scope', str(uuid4()))
        with self.assertRaises(AccessError):
            request.write({'request_text': 'changed'})

    def test_static_validation_keeps_draft_and_shows_field_diff(self):
        request, draft, source = self.authoring()
        patch, worker, epoch, lease_token = self.proposal(request)
        patch.action_validate()
        self.assertEqual(patch.status, 'validated')
        self.assertEqual(draft.revision, 1)
        self.assertIn('manual / top_k', patch.diff_text)
        self.assertIn('변경 전: 2', patch.diff_text)
        self.assertIn('변경 후: 1', patch.diff_text)
        self.assertEqual(patch.validation['runtime_evaluation'], 'not_run')

    def test_apply_replay_and_revert_create_immutable_revisions(self):
        request, draft, source = self.authoring()
        patch, worker, epoch, lease_token = self.proposal(request)
        base = draft.current_revision_id
        patch.action_apply()
        applied = draft.current_revision_id
        patch.action_apply()
        self.assertEqual(draft.revision, 2)
        self.assertEqual(applied.origin, 'authoring')
        self.assertEqual(applied.authoring_patch_id, patch)
        self.assertEqual(applied.parent_id, base)
        patch.action_revert()
        reverted = draft.current_revision_id
        patch.action_revert()
        self.assertEqual(draft.revision, 3)
        self.assertEqual(reverted.definition, base.definition)
        self.assertEqual(reverted.parent_id, applied)
        self.assertEqual(reverted.origin, 'authoring_revert')
        self.assertEqual(applied.definition['nodes'][1]['config']['top_k'], 1)

    def test_manual_edit_conflict_preserves_both_definitions(self):
        request, draft, source = self.authoring()
        patch, worker, epoch, lease_token = self.proposal(request)
        patch.action_validate()
        manual = copy.deepcopy(draft.current_revision_id.definition)
        manual['nodes'][2]['config']['instruction'] = '동료가 먼저 저장한 지시입니다.'
        draft._save(manual, draft.revision, str(uuid4()))
        patch.action_apply()
        self.assertEqual(patch.status, 'conflict')
        self.assertEqual(draft.current_revision_id.definition, manual)
        self.assertEqual(patch.candidate['nodes'][1]['config']['top_k'], 1)
        self.assertFalse(patch.applied_revision_id)

    def test_revert_cannot_erase_later_manual_edit(self):
        request, draft, source = self.authoring()
        patch, worker, epoch, lease_token = self.proposal(request)
        patch.action_apply()
        manual = copy.deepcopy(draft.current_revision_id.definition)
        manual['nodes'][2]['config']['instruction'] = '나중에 추가한 지시입니다.'
        draft._save(manual, draft.revision, str(uuid4()))
        patch.action_revert()
        self.assertEqual(draft.current_revision_id.definition, manual)
        self.assertIn('되돌림 충돌', patch.notice)
        self.assertFalse(patch.reverted_revision_id)

    def test_scope_and_encoded_pointer_and_identity_changes_fail(self):
        for path in ('/nodes/2/config/instruction', '/nodes/1/config/~1top_k', '/schema_version', '/nodes/1/id'):
            with self.subTest(path=path):
                request, draft, source = self.authoring()
                patch, worker, epoch, lease_token = self.proposal(request, [{'op': 'replace', 'path': path, 'value': 'bad'}])
                patch.action_apply()
                self.assertEqual(patch.status, 'invalid')
                self.assertEqual(draft.revision, 1)

    def test_wrong_test_and_invalid_type_cannot_be_applied(self):
        for operations in ([{'op': 'test', 'path': '/nodes/1/id', 'value': 'other'}, {'op': 'replace', 'path': '/nodes/1/config/top_k', 'value': 1}],
                           [{'op': 'replace', 'path': '/nodes/1/config/top_k', 'value': True}]):
            request, draft, source = self.authoring()
            patch, worker, epoch, lease_token = self.proposal(request, operations)
            patch.action_apply()
            self.assertEqual(patch.status, 'invalid')
            self.assertEqual(draft.revision, 1)

    def test_cancel_blocks_late_proposal_and_new_calls_but_settles_usage(self):
        request, draft, source = self.authoring('apply_within_scope')
        worker, epoch, lease_token = self.start(request)
        call = worker._reserve(epoch, lease_token, str(uuid4()))
        request.action_cancel()
        call._settle(40, 10, 'late-fixture')
        self.assertIsNone(worker._propose({'operations': [], 'explanation': 'late'}, epoch, lease_token))
        with self.assertRaises(ControlError):
            worker._reserve(epoch, lease_token, str(uuid4()))
        worker._finish('cancelled', {'cancelled': True}, epoch, lease_token)
        self.assertEqual(request.status, 'cancelled')
        self.assertEqual(draft.revision, 1)
        self.assertEqual(call.status, 'settled')
        self.assertTrue(request.finished_at)

    def test_cancel_after_application_does_not_claim_to_revert(self):
        request, draft, source = self.authoring()
        patch, worker, epoch, lease_token = self.proposal(request)
        patch.action_apply()
        request.action_cancel()
        self.assertEqual(patch.status, 'applied')
        self.assertEqual(draft.current_revision_id, patch.applied_revision_id)
        self.assertFalse(patch.reverted_revision_id)

    def test_auto_apply_requires_grant_and_current_creator_permissions(self):
        request, draft, source = self.authoring()
        patch, worker, epoch, lease_token = self.proposal(request)
        with self.assertRaises(ControlError):
            patch.with_user(self.worker)._apply(automatic=True)
        auto, auto_draft, source = self.authoring('apply_within_scope')
        patch, worker, epoch, lease_token = self.proposal(auto)
        patch.with_user(self.worker)._apply(automatic=True)
        self.assertEqual(auto_draft.revision, 2)
        request2, draft2, source = self.authoring('apply_within_scope')
        patch2, worker, epoch, lease_token = self.proposal(request2)
        draft2.store_id.with_user(self.owner).write({'member_ids': [Command.unlink(self.owner.id)]})
        with self.assertRaises((ControlError, AccessError)):
            patch2.with_user(self.worker)._apply(automatic=True)

    def test_withdrawn_source_blocks_validation_and_application(self):
        request, draft, source = self.authoring()
        patch, worker, epoch, lease_token = self.proposal(request)
        patch.action_validate()
        source.action_withdraw()
        patch.action_apply()
        self.assertEqual(patch.status, 'invalid')
        self.assertEqual(draft.revision, 1)

    def test_busy_and_stale_worker_are_fenced_after_pause(self):
        request, draft, source = self.authoring()
        worker, epoch, lease_token = self.start(request)
        with self.assertRaisesRegex(ControlError, 'authoring_execution_busy'):
            worker._start(str(uuid4()), 'stub', {'fixture': 'i4a'})
        worker._finish('paused', {}, epoch, lease_token)
        next_run = worker._start(str(uuid4()), 'stub', {'fixture': 'i4a'})
        self.assertEqual(next_run['lease_epoch'], epoch + 1)
        with self.assertRaises(ControlError):
            worker._reserve(epoch, lease_token, str(uuid4()))

    def test_unknown_usage_and_exhausted_budget_prevent_new_model_call(self):
        request, draft, source = self.authoring()
        worker, epoch, lease_token = self.start(request)
        call = worker._reserve(epoch, lease_token, str(uuid4()))
        call._unknown()
        with self.assertRaises(ControlError):
            worker._reserve(epoch, lease_token, str(uuid4()))
        call._settle(10000, 1500, 'fixture-bound')
        for i in range(2):
            call = worker._reserve(epoch, lease_token, str(uuid4()))
            call._settle(10000, 1500, 'fixture-bound-' + str(i))
        with self.assertRaises(ControlError):
            worker._reserve(epoch, lease_token, str(uuid4()))

    def test_proposal_must_match_received_model_output(self):
        request, draft, source = self.authoring()
        patch, worker, epoch, lease_token = self.proposal(request)
        with self.assertRaises(ControlError):
            worker._propose({'operations': patch.operations, 'explanation': 'changed explanation'}, epoch, lease_token)

    def test_native_intake_uses_same_request_service(self):
        request, draft, source = self.authoring()
        with Form(self.env_for()['smb.authoring.intake'].with_context(default_definition_id=draft.id),
                  view='agentic_smb.smb_authoring_intake_form') as form:
            form.node_keys = 'manual'
            form.request_text = '검색 결과 수를 1로 바꿔 주세요.'
        action = form.record.action_request()
        self.assertEqual(self.env_for()['smb.authoring.request'].browse(action['res_id']).definition_id, draft)
