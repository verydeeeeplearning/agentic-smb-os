"""Target-adapter unit checks; publication evidence is stubbed only where stated."""

from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from odoo import Command, SUPERUSER_ID, api
from odoo.exceptions import AccessError
from odoo.http.retrying import retrying
from odoo.modules.registry import Registry
from odoo.tests import new_test_user, tagged
from odoo.tests.common import BaseCase, get_db_name
from odoo.tools import SQL, mute_logger

from .test_knowledge_builder import KnowledgeBuilderCommon
from odoo.addons.agentic_smb.models.agent_profile import PROFILE
from odoo.addons.agentic_smb.models.control_record import ControlError, digest, now


class TestReleaseTarget(KnowledgeBuilderCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.release_executor = new_test_user(cls.env, login='i6_target_executor',
            groups='agentic_smb.group_smb_release_executor', company_id=cls.company.id)
        cls.store.sudo().write({'member_ids': [Command.link(cls.release_executor.id)]})

    def published(self, *, with_evaluation=False):
        draft, report, source, index = self.compiled()
        values = {'name': 'I6 unit publication fixture', 'definition': report.manifest,
            'artifact_hash': report.artifact_hash, 'execution_mode': 'synthetic',
            'publication_kind': 'published_asset', 'compilation_id': report.id}
        if with_evaluation:
            goal = report._candidate()._new_trial_goal('합성 자료를 확인합니다.')
            run = self.env_for()['smb.agent.run']._make(self.store, {
                'goal_id': goal.id, 'actor_id': self.worker.id, 'execution_kind': 'real',
                'status': 'verified', 'profile': report.manifest['model_profile'],
                'sdk_versions': {'fixture': 'I6 unit DB fixture; no model called'}, 'started_at': now(self.env),
                'result': {'artifact_hash': report.artifact_hash,
                    'knowledge_snapshot_ref': report.knowledge_snapshot_id.public_id,
                    'decision': {'citations': []}},
            })
            values['evaluation_run_id'] = run.id
        return self.env_for()['smb.agent.version']._make(self.store, values)

    def fixture(self):
        baseline, candidate = self.published(), self.published()
        env = self.env_for()
        setup = env['smb.agent.deployment']._setup(self.store, 'I6 unit target', '50000', str(uuid4()), agent_version=baseline)
        deployment = env['smb.agent.deployment'].search([('public_id', '=', setup['deployment_ref'])], limit=1)
        delegation = env['smb.delegation'].search([('public_id', '=', setup['delegation_ref'])], limit=1)
        return deployment, delegation, candidate

    def authorize(self, deployment, candidate, *, key=None):
        # These unit tests isolate the adapter; actual model publication is checked separately.
        model = self.env_for()['smb.release.target.request']
        with patch.object(type(model), '_validate_release_asset', lambda record, version: version):
            return model._new(deployment, candidate, 'I6 synthetic target unit check', key or str(uuid4()))

    def apply(self, request, *, operation=None, epoch=1, revision=None, bundle=None):
        target = request.with_user(self.release_executor)
        return target._apply('release-' + target.public_id, operation or str(uuid4()), epoch,
            target.expected_revision if revision is None else revision,
            target.candidate_bundle_hash if bundle is None else bundle)

    def apply_fixture(self):
        deployment, delegation, candidate = self.fixture()
        request = self.authorize(deployment, candidate)
        model = self.env_for()['smb.release.target.request']
        with patch.object(type(model), '_validate_release_asset', lambda record, version: version):
            receipt = self.apply(request)
        return request, receipt, deployment, delegation

    def test_authorization_freezes_target_and_replays_same_request(self):
        deployment, delegation, candidate = self.fixture()
        self.assertEqual(deployment.display_name, deployment.name)
        key = str(uuid4())
        request = self.authorize(deployment, candidate, key=key)
        self.assertEqual(self.authorize(deployment, candidate, key=key), request)
        self.assertEqual(request.previous_snapshot_id, deployment.active_snapshot_id)
        self.assertEqual(request.expected_revision, deployment.revision)
        self.assertEqual(request.version_id, candidate)
        self.assertEqual(request.authorizer_id, self.owner)
        self.assertTrue(request.manifest)
        model = self.env_for()['smb.release.target.request']
        with patch.object(type(model), '_validate_release_asset', lambda record, version: version):
            self.apply(request)
        self.assertEqual(self.authorize(deployment, candidate, key=key), request)
        with self.assertRaises(AccessError):
            request.write({'reason': 'changed'})
        with self.assertRaises(ControlError):
            request._set({'manifest': {}})

    def test_candidate_asset_cannot_replace_published_asset(self):
        deployment, delegation, candidate = self.fixture()
        evaluation_candidate = candidate.compilation_id._candidate()
        with self.assertRaises(ControlError) as caught:
            self.env_for()['smb.release.target.request']._new(deployment, evaluation_candidate, 'not published', str(uuid4()))
        self.assertEqual(caught.exception.code, 'published_asset_required')

    def test_published_label_without_received_trace_is_rejected(self):
        version = self.published(with_evaluation=True)
        model = self.env_for()['smb.release.target.request']
        with self.assertRaises(ControlError) as caught:
            model._validate_release_asset(version)
        self.assertIn(caught.exception.code, ('trace_not_received', 'tool_evidence_missing'))

    def test_worker_cannot_authorize_or_apply_and_unassigned_cannot_read(self):
        deployment, delegation, candidate = self.fixture()
        with self.assertRaises(ControlError) as caught:
            self.env_for(self.worker)['smb.release.target.request']._new(deployment, candidate, 'forbidden', str(uuid4()))
        self.assertEqual(caught.exception.code, 'role_forbidden')
        request = self.authorize(deployment, candidate)
        with self.assertRaises(ControlError) as caught:
            request.with_user(self.worker)._apply('release-' + request.public_id, str(uuid4()), 1,
                request.expected_revision, request.candidate_bundle_hash)
        self.assertEqual(caught.exception.code, 'role_forbidden')
        self.assertFalse(request.with_user(self.outsider).search([('id', '=', request.id)]))

    def test_expired_authorization_blocks_new_effect(self):
        deployment, delegation, candidate = self.fixture()
        request = self.authorize(deployment, candidate)
        self.env.cr.execute('UPDATE smb_release_target_request SET expires_at=%s WHERE id=%s',
            [now(self.env) - timedelta(seconds=1), request.id])
        request.invalidate_recordset(['expires_at'])
        with self.assertRaises(ControlError) as caught:
            self.apply(request)
        self.assertEqual(caught.exception.code, 'release_authorization_expired')
        self.assertEqual(deployment.active_snapshot_id, request.previous_snapshot_id)

    def test_authorizer_role_or_store_loss_blocks_new_effect(self):
        deployment, delegation, candidate = self.fixture()
        request = self.authorize(deployment, candidate)
        manager_group = self.env.ref('agentic_smb.group_smb_manager')
        self.owner.sudo().write({'group_ids': [Command.unlink(manager_group.id)]})
        with self.assertRaises(ControlError) as caught:
            self.apply(request)
        self.assertEqual(caught.exception.code, 'release_authorization_revoked')

    def test_executor_current_store_membership_is_required(self):
        deployment, delegation, candidate = self.fixture()
        request = self.authorize(deployment, candidate)
        self.store.sudo().write({'member_ids': [Command.unlink(self.release_executor.id)]})
        with self.assertRaises((ControlError, AccessError)):
            self.apply(request)
        self.assertEqual(deployment.active_snapshot_id, request.previous_snapshot_id)

    def test_apply_receipt_replay_and_unknown_read_do_not_duplicate_snapshot(self):
        deployment, delegation, candidate = self.fixture()
        request = self.authorize(deployment, candidate)
        model = self.env_for()['smb.release.target.request']
        key = str(uuid4())
        before = self.env_for()['smb.agent.deployment.snapshot'].search_count([('deployment_id', '=', deployment.id)])
        with patch.object(type(model), '_validate_release_asset', lambda record, version: version):
            receipt = self.apply(request, operation=key)
            self.assertEqual(self.apply(request, operation=key), receipt)
            with self.assertRaises(ControlError):
                self.apply(request, operation=key, bundle='0' * 64)
        known = request.with_user(self.release_executor)._receipt(key)
        self.assertEqual(known['status'], 'confirmed')
        self.assertEqual(known['snapshot_ref'], deployment.active_snapshot_id.public_id)
        self.assertIsNone(request.with_user(self.release_executor)._receipt(str(uuid4())))
        after = self.env_for()['smb.agent.deployment.snapshot'].search_count([('deployment_id', '=', deployment.id)])
        self.assertEqual(after, before + 1)
        with self.assertRaises(ControlError):
            receipt._set({'response_payload': {}})

    def test_same_expected_revision_allows_only_one_authorized_candidate(self):
        deployment, delegation, candidate = self.fixture()
        first = self.authorize(deployment, candidate)
        second = self.authorize(deployment, self.published())
        self.assertEqual(first.expected_revision, second.expected_revision)
        model = self.env_for()['smb.release.target.request']
        with patch.object(type(model), '_validate_release_asset', lambda record, version: version):
            self.apply(first)
            with self.assertRaises(ControlError) as caught:
                self.apply(second)
        self.assertIn(caught.exception.code, ('revision_conflict', 'release_target_changed'))
        self.assertFalse(second.apply_receipt_id)

    def test_rollback_revalidates_previous_asset_and_preserves_earlier_goal(self):
        deployment, delegation, candidate = self.fixture()
        old_goal = self.env_for()['smb.goal']._start(deployment, delegation, 'before-' + uuid4().hex, '10000',
            now(self.env) + timedelta(hours=1), str(uuid4()))
        original = old_goal.deployment_snapshot_id
        thread = old_goal.runtime_thread_id
        request = self.authorize(deployment, candidate)
        model = self.env_for()['smb.release.target.request']
        with patch.object(type(model), '_validate_release_asset', lambda record, version: version):
            receipt = self.apply(request)
            applied = deployment.active_snapshot_id

        def previous_only(record, version):
            if version == candidate:
                raise ControlError('unit_candidate_revoked')
            return version

        with patch.object(type(model), '_validate_release_asset', previous_only):
            rollback = request.with_user(self.release_executor)._rollback('release-' + request.public_id,
                str(uuid4()), 2, deployment.revision, request.candidate_bundle_hash)
        self.assertNotEqual(deployment.active_snapshot_id, original)
        self.assertNotEqual(deployment.active_snapshot_id, applied)
        self.assertEqual(deployment.active_snapshot_id.agent_version_id, original.agent_version_id)
        self.assertEqual(deployment.active_snapshot_id.public_id, rollback._as_payload()['snapshot_ref'])
        self.assertEqual(old_goal.deployment_snapshot_id, original)
        self.assertEqual(old_goal.agent_version_id, original.agent_version_id)
        self.assertEqual(old_goal.runtime_thread_id, thread)
        self.assertEqual(receipt._as_payload()['snapshot_ref'], applied.public_id)

    def test_old_snapshot_button_cannot_bypass_release_control(self):
        request, receipt, deployment, delegation = self.apply_fixture()
        with self.assertRaises(ControlError) as caught:
            deployment.action_new_snapshot()
        self.assertEqual(caught.exception.code, 'release_control_required')
        self.assertEqual(deployment.active_snapshot_id.public_id, receipt._as_payload()['snapshot_ref'])

    def test_paused_target_cannot_create_new_business_verification_evidence(self):
        request, receipt, deployment, delegation = self.apply_fixture()
        goal = request._new_verification_goal('apply')
        deployment.action_pause()
        with self.assertRaises(ControlError) as caught:
            request.with_user(self.release_executor)._verify(goal.public_id, 'apply')
        self.assertEqual(caught.exception.code, 'release_target_changed')
        self.assertFalse(request.apply_evidence)

    def test_verification_requires_exact_goal_snapshot_and_received_trace(self):
        request, receipt, deployment, delegation = self.apply_fixture()
        goal = request._new_verification_goal('apply')
        self.assertEqual(goal, request._new_verification_goal('apply'))
        self.assertEqual(goal.deployment_snapshot_id.public_id, receipt._as_payload()['snapshot_ref'])
        self.assertEqual(goal.agent_version_id, request.version_id)
        with self.assertRaises(ControlError):
            request.with_user(self.release_executor)._verify(goal.public_id, 'apply')
        self.assertFalse(request.apply_evidence)
        wrong_goal = self.env_for()['smb.goal']._start(deployment, delegation, 'unbound-' + uuid4().hex, '10000',
            now(self.env) + timedelta(hours=1), str(uuid4()))
        with self.assertRaises(ControlError):
            request.with_user(self.release_executor)._verify(wrong_goal.public_id, 'apply')
        self.assertFalse(request.apply_evidence)
        worker_goal = goal.with_user(self.worker)
        lease = worker_goal._claim(str(uuid4()), 120)
        worker_goal._prepare(lease['lease_epoch'], lease['lease_token'], worker_goal.revision, str(uuid4()))
        run = worker_goal._start_agent_run(lease['lease_epoch'], lease['lease_token'], 'real',
            {'fixture': 'I6 unit DB state; no model called'}, str(uuid4()))
        worker_goal._set({'status': 'succeeded'})
        run._set({'status': 'verified', 'result': {'fixture': 'missing actual trace'}})
        with self.assertRaises(ControlError) as caught:
            request.with_user(self.release_executor)._verify(goal.public_id, 'apply')
        self.assertIn(caught.exception.code, ('trace_not_received', 'tool_evidence_missing'))
        self.assertFalse(request.apply_evidence)


@tagged('-at_install', 'post_install')
class TestReleaseTargetConcurrency(BaseCase):
    @mute_logger('odoo.sql_db')
    def test_overlapping_target_applications_retry_and_only_one_changes_snapshot(self):
        registry = Registry(get_db_name())
        suffix = uuid4().hex
        with registry.cursor() as cr:
            root = api.Environment(cr, SUPERUSER_ID, {})
            owner = new_test_user(root, login='i6_race_owner_' + suffix, groups='agentic_smb.group_smb_manager')
            executor = new_test_user(root, login='i6_race_executor_' + suffix, groups='agentic_smb.group_smb_release_executor')
            user_ids, partner_ids = [owner.id, executor.id], [owner.partner_id.id, executor.partner_id.id]
            store = root['smb.store'].with_user(owner).create({'name': suffix, 'member_ids': [Command.link(executor.id)]})
            store_id, company_id, executor_id = store.id, store.company_id.id, executor.id
            env = root['smb.agent.deployment'].with_user(owner).env
            versions = [env['smb.agent.version']._make(store, {
                'name': 'I6 race unit fixture ' + str(i), 'definition': {'fixture': i,
                    'definition_hash': digest(['unit-definition', i]), 'knowledge_fingerprint': digest(['unit-knowledge', i]),
                    'model_profile': dict(PROFILE)},
                'artifact_hash': digest(['i6-race-fixture', i]), 'execution_mode': 'synthetic',
                'publication_kind': 'published_asset',
            }) for i in range(3)]
            setup = env['smb.agent.deployment']._setup(store, suffix, '50000', str(uuid4()), agent_version=versions[0])
            deployment = env['smb.agent.deployment'].search([('public_id', '=', setup['deployment_ref'])], limit=1)
            model = env['smb.release.target.request']
            # This race isolates DB serialization, not publication/model evaluation.
            with patch.object(type(model), '_validate_release_asset', lambda record, version: version):
                requests = [model._new(deployment, version, 'I6 CAS race', str(uuid4())) for version in versions[1:]]
            request_ids = [request.id for request in requests]
            args = [(request.public_id, request.expected_revision, request.candidate_bundle_hash) for request in requests]
            deployment_id = deployment.id

        def cleanup():
            with registry.cursor() as cr:
                for table in ('smb_control_request', 'smb_control_event'):
                    cr.execute(SQL('DELETE FROM %s WHERE store_id=%s', SQL.identifier(table), store_id))
                cr.execute('UPDATE smb_agent_deployment_snapshot SET release_request_id=NULL WHERE store_id=%s', [store_id])
                cr.execute('UPDATE smb_release_target_request SET apply_receipt_id=NULL,rollback_receipt_id=NULL WHERE store_id=%s', [store_id])
                for table in ('smb_release_target_receipt', 'smb_release_target_request'):
                    cr.execute(SQL('DELETE FROM %s WHERE store_id=%s', SQL.identifier(table), store_id))
                cr.execute('UPDATE smb_agent_deployment SET active_snapshot_id=NULL WHERE store_id=%s', [store_id])
                for table in ('smb_agent_deployment_snapshot', 'smb_agent_deployment', 'smb_delegation',
                              'smb_budget_account', 'smb_agent_version'):
                    cr.execute(SQL('DELETE FROM %s WHERE store_id=%s', SQL.identifier(table), store_id))
                cr.execute('DELETE FROM smb_store_user_rel WHERE store_id=%s', [store_id])
                cr.execute('DELETE FROM smb_store WHERE id=%s', [store_id])
                root = api.Environment(cr, SUPERUSER_ID, {})
                root['res.users'].browse(user_ids).unlink()
                root['res.partner'].browse(partner_ids).unlink()
        self.addCleanup(cleanup)
        context = {'allowed_company_ids': [company_id]}
        with registry.cursor() as first_cr, registry.cursor() as second_cr:
            first_env = api.Environment(first_cr, executor_id, context)
            second_env = api.Environment(second_cr, executor_id, context)
            first = first_env['smb.release.target.request'].browse(request_ids[0])
            second = second_env['smb.release.target.request'].browse(request_ids[1])
            first._as_payload()
            second._as_payload()
            with patch.object(type(first), '_validate_release_asset', lambda record, version: version):
                first._apply('release-' + args[0][0], str(uuid4()), 1, args[0][1], args[0][2])
                first_cr.commit()
                attempts = []

                def overlapping_apply():
                    attempts.append(1)
                    return second._apply('release-' + args[1][0], 'same-race-operation', 1, args[1][1], args[1][2])

                with self.assertRaises(ControlError) as caught:
                    retrying(overlapping_apply, second_env, close_on_commit=False)
                self.assertIn(caught.exception.code, ('revision_conflict', 'release_target_changed'))
                self.assertEqual(len(attempts), 2)
        with registry.cursor() as cr:
            env = api.Environment(cr, executor_id, context)
            self.assertEqual(env['smb.agent.deployment.snapshot'].search_count([('deployment_id', '=', deployment_id)]), 2)
            self.assertEqual(env['smb.release.target.receipt'].search_count([('store_id', '=', store_id)]), 1)
