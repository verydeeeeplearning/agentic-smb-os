from odoo import Command
from odoo.addons.base.tests.common import BaseCommon
from odoo.exceptions import AccessError
from odoo.tests import new_test_user

from ..models.control_record import ControlError


class TestRoleAssignment(BaseCommon):
    @classmethod
    def setup_independent_company(cls):
        return cls.env['res.company'].create({'name': '가상 대표 계정 검증 회사'})

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.roles = cls.env['smb.role.assignment'].sudo()
        users = cls.env(context=dict(cls.env.context, no_reset_password=True))
        company_values = {'company_id': cls.company.id, 'company_ids': [Command.set(cls.company.ids)]}
        cls.owner = new_test_user(users, login='p2_fictional_owner', groups='base.group_user', **company_values)
        cls.worker = new_test_user(users, login='p2_fictional_staff', groups='base.group_user', **company_values)
        cls.service = new_test_user(users, login='svc_p2_role_probe', groups='agentic_smb.group_smb_worker', **company_values)
        cls.roles._ensure_owner(owner=cls.owner)
        cls.store = cls.env['smb.store'].with_user(cls.owner).with_company(cls.company).create({'name': '역할 검증 사업장'})
        cls.template = cls.env['smb.role.template'].sudo().create({
            'name': '현장 관리', 'company_id': cls.company.id, 'scope': 'sites',
            'function_ids': [Command.set(cls.env.ref('agentic_smb.function_r2').ids)],
        })

    def test_owner_setup_and_grant_are_idempotent_and_authorized(self):
        self.assertEqual(self.roles.sudo()._ensure_owner(owner=self.owner), 'unchanged')
        self.assertTrue(self.owner.sudo().has_group('agentic_smb.group_fn_owner'))
        self.assertIn(self.owner, self.store.sudo().member_ids)
        actor = self.roles.with_user(self.owner).with_company(self.company)
        wizard = actor.env['smb.role.grant.wizard'].create({
            'user_id': self.worker.id, 'template_id': self.template.id, 'store_ids': [Command.set(self.store.ids)],
            'request_key': 'demo-role-grant',
        })
        self.assertIn('사업장 관리', wizard.group_summary)
        wizard.action_grant()
        assignment = actor._grant(self.worker, self.template, self.store, 'demo-role-grant')
        self.assertEqual(actor._active_roles(self.company, self.worker), assignment)
        self.assertTrue(self.worker.sudo().has_group('agentic_smb.group_smb_manager'))
        self.assertIn(self.worker, self.store.sudo().member_ids)
        with self.assertRaisesRegex(ControlError, 'role_requires_internal_person'):
            actor._grant(self.service, self.template, self.store, 'demo-service-denied')
        with self.assertRaisesRegex(ControlError, 'role_admin_required'):
            self.roles.with_user(self.worker).with_company(self.company)._grant(
                self.worker, self.template, self.store, 'demo-worker-denied')
        with self.assertRaises(AccessError):
            assignment.with_user(self.worker).write({'active': False})
        only_owner = actor._active_roles(self.company, self.owner).with_env(actor.env)
        with self.assertRaisesRegex(ControlError, 'last_owner_role'):
            only_owner._revoke()

    def test_revocation_keeps_shared_membership_until_the_last_assignment(self):
        actor = self.roles.with_user(self.owner).with_company(self.company)
        companion = self.template.sudo().copy({'name': '같은 사업장 보조', 'function_ids': [Command.set(self.template.sudo().function_ids.ids)]})
        first = actor._grant(self.worker, self.template, self.store, 'first-role')
        second = actor._grant(self.worker, companion, self.store, 'second-role')
        configs = actor.env['smb.config.item']
        tracked = configs._by_key(self.store, 'role_assignment', f'role:{first.id}')
        self.assertEqual((tracked.state, tracked.revision), ('active', 1))
        self.assertEqual(configs._invalid_items(), [])
        configs.sudo()._sync_all()
        self.assertEqual(tracked.revision, 1)
        history = tracked.current_revision_id
        with self.assertRaises(AccessError):
            tracked.write({'state': 'retired'})
        with self.assertRaisesRegex(ControlError, 'config_revision_immutable'):
            history._set({'number': 2})
        self.assertEqual(first.sudo().linked_store_ids, self.store)
        self.assertFalse(second.sudo().linked_store_ids)
        first._revoke()
        self.assertEqual((tracked.state, tracked.current_revision_id), ('retired', history))
        self.assertEqual(second.sudo().linked_store_ids, self.store)
        self.assertIn(self.worker, self.store.sudo().member_ids)
        second.action_revoke()
        self.assertNotIn(self.worker, self.store.sudo().member_ids)
        self.assertFalse(self.worker.sudo().has_group('agentic_smb.group_smb_manager'))
        self.assertFalse(actor._grant(self.worker, self.template, self.store, 'first-role').active)
        for request in ('restore-first-1', 'restore-first-2'):
            restored = actor._grant(self.worker, self.template, self.store, request)
            self.assertEqual((tracked.state, tracked.revision), ('active', 1))
            restored._revoke()

    def test_configuration_replay_returns_the_original_revision(self):
        configs = self.env['smb.config.item'].with_user(self.owner).with_company(self.company)
        first = configs._track(self.store, 'display_name', 'probe', {'name': '작업장'}, 1, '최초 등록', 0, 'cfg-1')
        second = configs._track(self.store, 'display_name', 'probe', {'name': '사업장'}, 1, '표시 변경', 1, 'cfg-2')
        result = configs._track(self.store, 'display_name', 'probe', {'name': '작업장'}, 1, '최초 등록', 0, 'cfg-1')
        self.assertEqual((first.number, second.number, result), (1, 2, first))
        with self.assertRaisesRegex(ControlError, 'config_revision_conflict'):
            configs._track(self.store, 'display_name', 'probe', {'name': '점포'}, 1, '이전 버전', 1, 'cfg-stale')
        with self.assertRaisesRegex(ControlError, 'role_forbidden'):
            configs.with_user(self.service)._track(self.store, 'display_name', 'probe', {'name': '점포'}, 1, '변경', 2, 'cfg-denied')
