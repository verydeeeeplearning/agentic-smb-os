import json
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from odoo import Command
from odoo.addons.base.tests.common import BaseCommon
from odoo.exceptions import AccessError
from odoo.tests import Form, new_test_user

from odoo.addons.agentic_smb.models.control_record import ControlError, digest, now, signature


class TestControlModels(BaseCommon):
    _test_user_groups = ('agentic_smb.group_smb_manager',)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = new_test_user(cls.env, login='ctl_manager', groups='agentic_smb.group_smb_manager', company_id=cls.company.id)
        cls.worker = new_test_user(cls.env, login='ctl_worker', groups='agentic_smb.group_smb_worker', company_id=cls.company.id)
        cls.worker2 = new_test_user(cls.env, login='ctl_worker2', groups='agentic_smb.group_smb_worker', company_id=cls.company.id)
        cls.executor = new_test_user(cls.env, login='ctl_executor', groups='agentic_smb.group_smb_executor', company_id=cls.company.id)
        cls.unassigned = new_test_user(cls.env, login='ctl_unassigned', groups='agentic_smb.group_smb_worker', company_id=cls.company.id)
        cls.store = cls.env['smb.store'].with_user(cls.manager).create({
            'name': 'I2 test store', 'member_ids': [Command.link(u.id) for u in (cls.worker, cls.worker2, cls.executor)],
        })
        env = cls.env['smb.goal'].with_user(cls.manager).with_context(allowed_company_ids=[cls.company.id]).env
        cls.setup_data = env['smb.agent.deployment']._setup(cls.store, 'I2 fixed fixture', '50000', str(uuid4()))
        cls.env['ir.config_parameter'].sudo().set_str('agentic_smb.i2_receipt_secret', 'i2-test-receipt-key')

    def _env(self, user=None):
        return self.env['smb.goal'].with_user(user or self.manager).with_context(allowed_company_ids=[self.company.id]).env

    def _find(self, model, ref, user=None):
        return self._env(user)[model].search([('public_id', '=', ref)], limit=1)

    def _new_goal(self, amount='10000', intent=None):
        env = self._env()
        return env['smb.goal']._start(
            self._find('smb.agent.deployment', self.setup_data['deployment_ref']),
            self._find('smb.delegation', self.setup_data['delegation_ref']),
            intent or 'intent-' + uuid4().hex, amount, now(env) + timedelta(hours=1), str(uuid4()),
        )

    def _worker_goal(self, goal, worker=None):
        return self._env(worker or self.worker)['smb.goal'].browse(goal.id)

    def _prepare(self, goal, worker=None, lease=None, key=None):
        g = self._worker_goal(goal, worker)
        lease = lease or g._claim(str(uuid4()))
        return g, lease, g._prepare(lease['lease_epoch'], lease['lease_token'], g.revision, key or str(uuid4()))

    def _authorize(self, goal):
        g, lease, op = self._prepare(goal)
        g._authorize(op, lease['lease_epoch'], lease['lease_token'], g.revision, str(uuid4()))
        return g, lease, op

    def _receipt(self, operation, *, actual=None, outcome='confirmed'):
        op = self._env(self.executor)['smb.operation'].browse(operation.id)
        payload = {'operation_ref': op.public_id, 'dispatch_ref': op.dispatch_ref, 'payload_hash': op.payload_hash,
                   'outcome': outcome, 'actual_amount_minor': actual if actual is not None else ('0' if outcome == 'rejected' else op.payload['amount_minor']),
                   'provider_request_id': 'provider-' + uuid4().hex}
        return op, payload, signature(op.env, payload)

    def _receive(self, operation, **kwargs):
        op, payload, sig = self._receipt(operation, **kwargs)
        op.goal_id._receive(op, payload, sig)
        return op

    def test_normal_path_confirms_reservation_and_goal_from_signed_effect(self):
        goal = self._new_goal()
        g, lease, op = self._authorize(goal)
        self.assertEqual(g.status, 'active')
        self.assertEqual(g.budget_id.reserved_minor, '10000')
        self.assertEqual(op.reservation_ids.state, 'held')
        self.assertNotIn('dispatch_token', op._as_payload())
        ticket = self._env(self.executor)['smb.goal'].browse(g.id)._ticket(op.with_user(self.executor))
        self.assertTrue(ticket['send_allowed'])
        self.assertFalse(self._env(self.executor)['smb.goal'].browse(g.id)._ticket(op.with_user(self.executor))['send_allowed'])
        self._receive(op)
        self.assertEqual((g.status, op.status), ('succeeded', 'confirmed'))
        self.assertEqual((g.budget_id.committed_minor, g.budget_id.reserved_minor), ('10000', '0'))

    def test_snapshot_is_immutable_and_running_goal_stays_pinned(self):
        goal = self._new_goal()
        original_snapshot, original_thread = goal.deployment_snapshot_id, goal.runtime_thread_id
        deployment = goal.deployment_id
        deployment._activate({'profile': 'second'}, deployment.revision)
        self.assertNotEqual(deployment.active_snapshot_id, original_snapshot)
        self.assertEqual(goal.deployment_snapshot_id, original_snapshot)
        self.assertEqual(goal.runtime_thread_id, original_thread)
        self.assertEqual(original_snapshot.snapshot_hash, digest(original_snapshot.normalized_settings))
        for record in (original_snapshot, goal.agent_version_id):
            with self.assertRaises(AccessError):
                record.sudo().write({'store_id': self.store.id})
            with self.assertRaises(ValueError):
                record._set({'public_id': 'forged'})

    def test_same_intent_and_request_do_not_create_another_goal(self):
        env = self._env()
        dep = self._find('smb.agent.deployment', self.setup_data['deployment_ref'])
        delegation = self._find('smb.delegation', self.setup_data['delegation_ref'])
        due = now(env) + timedelta(hours=1)
        key, intent = str(uuid4()), uuid4().hex
        first = env['smb.goal']._start(dep, delegation, intent, '10000', due, key)
        self.assertEqual(first, env['smb.goal']._start(dep, delegation, intent, '10000', due, key))
        self.assertEqual(first, env['smb.goal']._start(dep, delegation, intent, '10000', due, str(uuid4())))
        with self.assertRaises(ControlError):
            env['smb.goal']._start(dep, delegation, intent, '9000', due, key)

    def test_duplicate_prepare_dispatch_and_receipt_have_one_effect(self):
        goal = self._new_goal()
        g, lease, op = self._prepare(goal)
        again = g._prepare(lease['lease_epoch'], lease['lease_token'], g.revision, str(uuid4()))
        self.assertEqual(op, again)
        g._authorize(op, lease['lease_epoch'], lease['lease_token'], g.revision, 'dispatch-key')
        reference = op.dispatch_ref
        g._authorize(op, lease['lease_epoch'], lease['lease_token'], g.revision, 'dispatch-key')
        self.assertEqual(op.dispatch_ref, reference)
        eop, payload, sig = self._receipt(op)
        eop.goal_id._receive(eop, payload, sig)
        eop.goal_id._receive(eop, payload, sig)
        self.assertEqual(g.budget_id.committed_minor, '10000')
        self.assertEqual(len(op.reservation_ids), 1)
        self.assertEqual(self.env['smb.operation.evidence'].sudo().search_count([('operation_id', '=', op.id)]), 1)

    def test_lease_replay_renew_and_expired_owner_are_fenced(self):
        goal = self._worker_goal(self._new_goal())
        lease = goal._claim('claim-key')
        self.assertEqual(lease, goal._claim('claim-key'))
        revision = goal.revision
        goal._renew(lease['lease_epoch'], lease['lease_token'], 40, 'renew-key')
        self.assertEqual(goal.revision, revision)
        with self.assertRaises(ControlError):
            goal._claim('another-key')
        goal._set({'lease_expires_at': now(goal.env) - timedelta(seconds=1)})
        with self.assertRaises(ControlError):
            goal._renew(lease['lease_epoch'], lease['lease_token'])
        next_goal = self._worker_goal(goal, self.worker2)
        next_lease = next_goal._claim(str(uuid4()))
        self.assertEqual(next_lease['lease_epoch'], lease['lease_epoch'] + 1)
        with self.assertRaises(ControlError):
            goal._prepare(lease['lease_epoch'], lease['lease_token'], goal.revision, str(uuid4()))

    def test_big_epoch_uses_int8_and_remains_exact(self):
        goal = self._worker_goal(self._new_goal())
        goal._set({'lease_epoch': 2147483648})
        lease = goal._claim(str(uuid4()))
        self.assertEqual(lease['lease_epoch'], 2147483649)
        goal.flush_recordset(['lease_epoch'])
        self.cr.execute("SELECT data_type FROM information_schema.columns WHERE table_name='smb_goal' AND column_name='lease_epoch'")
        self.assertEqual(self.cr.fetchone()[0], 'bigint')

    def test_revocation_before_dispatch_blocks_new_authorization(self):
        g, lease, op = self._prepare(self._new_goal())
        delegation = g.delegation_id.with_user(self.manager)
        delegation._revoke(delegation.revision, 'test revoke')
        with self.assertRaises(ControlError):
            g._authorize(op, lease['lease_epoch'], lease['lease_token'], g.revision, str(uuid4()))
        self.assertEqual(op.status, 'prepared')
        self.assertEqual(op.reservation_ids.state, 'held')
        self._env()['smb.goal'].browse(g.id)._cancel(g.revision)
        self.assertEqual((op.status, op.reservation_ids.state), ('aborted', 'released'))

    def test_late_trusted_receipt_survives_revocation_cancel_and_new_epoch(self):
        g, lease, op = self._authorize(self._new_goal())
        delegation = g.delegation_id.with_user(self.manager)
        delegation._revoke(delegation.revision, 'revoke after authorization')
        g._set({'lease_expires_at': now(g.env) - timedelta(seconds=1)})
        new = self._worker_goal(g, self.worker2)
        new._claim(str(uuid4()))
        self.assertEqual((op.status, op.reservation_ids.state), ('unknown', 'held'))
        self._env()['smb.goal'].browse(g.id)._cancel(g.revision)
        self._receive(op)
        self.assertEqual((g.status, op.status, op.reservation_ids.state), ('cancelled', 'confirmed', 'committed'))
        self.assertEqual(g.budget_id.committed_minor, '10000')

    def test_unknown_keeps_reservation_and_semantic_duplicate_block(self):
        g, lease, op = self._authorize(self._new_goal())
        e = self._env(self.executor)
        e['smb.goal'].browse(g.id)._unknown(e['smb.operation'].browse(op.id))
        g._set({'lease_expires_at': now(g.env) - timedelta(seconds=1)})
        new = self._worker_goal(g, self.worker2)
        second = new._claim(str(uuid4()))
        recovered = new._prepare(second['lease_epoch'], second['lease_token'], new.revision, str(uuid4()))
        self.assertEqual(recovered.id, op.id)
        self.assertEqual(new.budget_id.reserved_minor, '10000')
        self.assertEqual(recovered.status, 'unknown')
        self.assertEqual(new.waiting_reason, 'external_confirmation')

    def test_goal_revision_requires_revalidation_without_another_reservation(self):
        g, lease, op = self._prepare(self._new_goal())
        original_thread = g.runtime_thread_id
        manager_goal = self._env()['smb.goal'].browse(g.id)
        manager_goal._revise_deadline(now(g.env) + timedelta(hours=2), manager_goal.revision)
        with self.assertRaises(ControlError):
            g._authorize(op, lease['lease_epoch'], lease['lease_token'], g.revision, str(uuid4()))
        repeated = g._prepare(lease['lease_epoch'], lease['lease_token'], g.revision, str(uuid4()))
        self.assertEqual(repeated, op)
        self.assertEqual(g.budget_id.reserved_minor, '10000')
        self.assertEqual(g.runtime_thread_id, original_thread)
        g._authorize(op, lease['lease_epoch'], lease['lease_token'], g.revision, str(uuid4()))

    def test_shared_budget_is_reserved_across_distinct_goals(self):
        first = self._new_goal('30000')
        second = self._new_goal('30000')
        self._prepare(first)
        with self.assertRaises(ControlError):
            self._prepare(second)
        self.assertEqual(first.budget_id.reserved_minor, '30000')

    def test_actual_over_budget_is_preserved_without_success(self):
        g, lease, op = self._authorize(self._new_goal())
        self._receive(op, actual='60000')
        self.assertEqual((g.budget_id.committed_minor, g.budget_id.over_limit_minor), ('60000', '10000'))
        self.assertEqual(op.actual_minor, '60000')
        self.assertEqual((g.status, g.waiting_reason), ('waiting', 'manual_review'))
        self.assertTrue(g.review_required)
        with self.assertRaises(ControlError):
            self._prepare(self._new_goal())

    def test_rejected_receipt_releases_without_spending(self):
        g, lease, op = self._authorize(self._new_goal())
        self._receive(op, outcome='rejected')
        self.assertEqual((op.status, op.reservation_ids.state), ('rejected', 'released'))
        self.assertEqual((g.status, g.budget_id.committed_minor, g.budget_id.reserved_minor), ('failed', '0', '0'))

    def test_invalid_signature_and_worker_cannot_write_evidence(self):
        g, lease, op = self._authorize(self._new_goal())
        eop, payload, sig = self._receipt(op)
        with self.assertRaises(ControlError):
            g._receive(op, payload, sig)
        with self.assertRaises(ControlError):
            eop.goal_id._receive(eop, payload, '0' * 64)
        self.assertEqual(g.budget_id.reserved_minor, '10000')
        self.assertEqual(self.env['smb.operation.evidence'].sudo().search_count([('operation_id', '=', op.id)]), 0)

    def test_conflicting_trusted_evidence_stops_success_without_double_settlement(self):
        g, lease, op = self._authorize(self._new_goal())
        self._receive(op)
        self._receive(op, actual='11000')
        self.assertEqual((g.status, g.waiting_reason, g.review_required), ('waiting', 'manual_review', True))
        self.assertEqual((g.budget_id.committed_minor, g.budget_id.reserved_minor, op.actual_minor), ('10000', '0', '10000'))
        self.assertEqual(self.env['smb.operation.evidence'].sudo().search_count([('operation_id', '=', op.id)]), 2)

    def test_grantor_acl_loss_blocks_even_without_explicit_revocation(self):
        g, lease, op = self._prepare(self._new_goal())
        self.store.sudo().write({'member_ids': [Command.unlink(self.manager.id)]})
        with self.assertRaises(ControlError):
            g._authorize(op, lease['lease_epoch'], lease['lease_token'], g.revision, str(uuid4()))

    def test_worker_store_membership_revoked_after_claim_blocks_dispatch(self):
        g, lease, op = self._prepare(self._new_goal())
        self.store.sudo().write({'member_ids': [Command.unlink(self.worker.id)]})
        with self.assertRaises((ControlError, AccessError)):
            g._authorize(op, lease['lease_epoch'], lease['lease_token'], g.revision, str(uuid4()))
        self.assertEqual(op.sudo().status, 'prepared')
        self.assertEqual(op.sudo().reservation_ids.state, 'held')

    def test_direct_mutation_and_unassigned_access_are_blocked(self):
        goal = self._new_goal()
        self.assertFalse(self._env(self.unassigned)['smb.goal'].search([('id', '=', goal.id)]))
        for record in (goal, goal.delegation_id, goal.budget_id, goal.deployment_id):
            with self.assertRaises(AccessError):
                record.sudo().write({'store_id': self.store.id})
            with self.assertRaises(AccessError):
                record.sudo().unlink()
        with self.assertRaises(AccessError):
            self._env()['smb.operation'].create({})

    def test_reservation_failure_rolls_back_prepare(self):
        goal = self._worker_goal(self._new_goal())
        lease = goal._claim(str(uuid4()))
        count = self.env['smb.operation'].sudo().search_count([('goal_id', '=', goal.id)])
        with patch.object(type(self.env['smb.operation.reservation']), '_make', side_effect=RuntimeError('injected reservation failure')):
            with self.assertRaises(RuntimeError):
                goal._prepare(lease['lease_epoch'], lease['lease_token'], goal.revision, str(uuid4()))
        self.assertEqual(self.env['smb.operation'].sudo().search_count([('goal_id', '=', goal.id)]), count)
        self.assertEqual(goal.budget_id.reserved_minor, '0')

    def test_no_capability_plaintext_in_request_receipts_or_events(self):
        g, lease, op = self._authorize(self._new_goal())
        eop = self._env(self.executor)['smb.operation'].browse(op.id)
        ticket = eop.goal_id._ticket(eop)
        receipts = self.env['smb.control.request'].sudo().search([('store_id', '=', self.store.id)])
        events = self.env['smb.control.event'].sudo().search([('store_id', '=', self.store.id)])
        serialized = json.dumps([r.response_payload for r in receipts] + [r.payload for r in events])
        self.assertNotIn(lease['lease_token'], serialized)
        self.assertNotIn(ticket['dispatch_token'], serialized)
        self.assertTrue(all(e.request_id for e in events))

    def test_native_wizard_creates_a_real_pinned_goal(self):
        with Form(self._env()['smb.control.scenario'], view='agentic_smb_lab.smb_control_scenario_view_form') as form:
            form.store_id = self.store.with_user(self.manager)
        action = form.record.action_start()
        goal = self._env()['smb.goal'].browse(action['res_id'])
        self.assertEqual(goal.status, 'active')
        self.assertTrue(goal.deployment_snapshot_id)
        self.assertEqual(goal.agent_version_id.execution_mode, 'synthetic')
