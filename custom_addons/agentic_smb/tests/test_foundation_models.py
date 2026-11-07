from uuid import UUID, uuid4

from odoo import SUPERUSER_ID, Command, api
from odoo.addons.base.tests.common import BaseCommon
from odoo.exceptions import AccessError, ValidationError
from odoo.http.retrying import retrying
from odoo.modules.registry import Registry
from odoo.tests import Form
from odoo.tests.common import BaseCase, get_db_name, new_test_user, tagged
from odoo.tools import mute_logger

from ..models.smb_foundation_check import IdempotencyConflict


class TestFoundationModels(BaseCommon):
    _test_user_groups = ('agentic_smb.group_smb_manager',)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = new_test_user(
            cls.env, login='smb_manager_models', groups='agentic_smb.group_smb_manager',
            company_id=cls.company.id,
        )
        cls.staff = new_test_user(
            cls.env, login='smb_staff_models', groups='agentic_smb.group_smb_user',
            company_id=cls.company.id,
        )
        cls.other_manager = new_test_user(
            cls.env, login='smb_other_manager_models', groups='agentic_smb.group_smb_manager',
            company_id=cls.company.id,
        )
        cls.unassigned = new_test_user(
            cls.env, login='smb_unassigned_models', groups='agentic_smb.group_smb_user',
            company_id=cls.company.id,
        )
        cls.other_company = cls.env['res.company'].sudo().create({'name': 'SMB isolated company'})
        cls.other_company_user = new_test_user(
            cls.env, login='smb_other_company_models', groups='agentic_smb.group_smb_user',
            company_id=cls.other_company.id,
        )
        cls.store = cls.env['smb.store'].with_user(cls.manager).with_context(
            allowed_company_ids=[cls.company.id],
        ).create({'name': 'Store A', 'member_ids': [Command.link(cls.staff.id)]})
        cls.second_store = cls.env['smb.store'].with_user(cls.manager).with_context(
            allowed_company_ids=[cls.company.id],
        ).create({'name': 'Store A2'})
        cls.other_store = cls.env['smb.store'].with_user(cls.other_manager).with_context(
            allowed_company_ids=[cls.company.id],
        ).create({'name': 'Store B'})

    def _checks(self, user=None):
        user = user or self.staff
        return self.env['smb.foundation.check'].with_user(user).with_context(allowed_company_ids=user.company_ids.ids)

    def _run(self, key=None, store=None, user=None):
        user = user or self.staff
        checks = self._checks(user)
        store = (store or self.store).with_env(checks.env)
        return checks._run_for_store(store, key or str(uuid4()), str(uuid4()))

    def test_manager_creation_assigns_identity_and_membership(self):
        store = self.store.with_user(self.manager)
        self.assertEqual(str(UUID(store.public_id)), store.public_id)
        self.assertEqual(store.revision, 1)
        self.assertIn(self.manager, store.member_ids)
        self.assertIn(self.staff, store.member_ids)

    def test_new_store_form_saves_with_server_assigned_reference(self):
        form = Form(
            self.env['smb.store'].with_user(self.manager),
            view='agentic_smb.smb_store_view_form',
        )
        form.name = 'Store created from the actual form'
        store = form.save()
        self.assertEqual(str(UUID(store.public_id)), store.public_id)
        self.assertEqual(store.revision, 1)

    def test_only_assigned_stores_are_visible(self):
        stores = self.env['smb.store'].with_user(self.staff).search([])
        self.assertEqual(stores, self.store.with_user(self.staff))
        with self.assertRaises(AccessError):
            self.other_store.with_user(self.staff).check_access('read')
        with self.assertRaises(AccessError):
            self.store.with_user(self.unassigned).check_access('read')

    def test_other_company_cannot_read(self):
        store = self.store.with_user(self.other_company_user).with_context(
            allowed_company_ids=self.other_company_user.company_ids.ids,
        )
        with self.assertRaises(AccessError):
            store.check_access('read')
        with self.assertRaises(AccessError):
            self._run(user=self.other_company_user)

    def test_user_cannot_create_manage_or_delete_stores(self):
        Store = self.env['smb.store'].with_user(self.staff)
        with self.assertRaises(AccessError):
            Store.create({'name': 'Unauthorized'})
        with self.assertRaises(AccessError):
            self.store.with_user(self.staff).write({'name': 'Changed'})
        with self.assertRaises(AccessError):
            self.store.with_user(self.manager).unlink()

    def test_manager_cannot_change_unassigned_store(self):
        with self.assertRaises(AccessError):
            self.other_store.with_user(self.manager).write({'name': 'Changed'})

    def test_identity_and_company_fields_cannot_be_forged(self):
        store = self.store.with_user(self.manager)
        for field, value in [('public_id', str(uuid4())), ('revision', 99), ('company_id', self.other_company.id)]:
            with self.subTest(field=field), self.assertRaises(AccessError):
                store.write({field: value})
        for values in [{'public_id': str(uuid4())}, {'revision': 99}]:
            with self.assertRaises(AccessError):
                store.create({'name': 'Forged', **values})

    def test_client_context_does_not_assign_identity(self):
        forged_id = str(uuid4())
        store = self.env['smb.store'].with_user(self.manager).with_context(
            default_public_id=forged_id, default_revision=99,
        ).create({'name': 'Server identity'})
        self.assertNotEqual(store.public_id, forged_id)
        self.assertEqual(store.revision, 1)

    def test_revision_increments_for_manager_edit(self):
        store = self.store.with_user(self.manager)
        store.write({'name': 'Renamed'})
        self.assertEqual(store.revision, 2)

    def test_company_membership_validation(self):
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.store.with_user(self.manager).write({'member_ids': [Command.link(self.other_company_user.id)]})

    def test_timezone_validation(self):
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.store.with_user(self.manager).write({'timezone': 'Invalid/Timezone'})

    def test_diagnostic_records_real_read_and_explicit_boundary(self):
        check, replayed = self._run()
        payload = check._as_payload()
        self.assertFalse(replayed)
        self.assertEqual(payload['status'], 'passed')
        self.assertEqual(payload['store_ref'], self.store.public_id)
        self.assertEqual(payload['events'][1]['kind'], 'store.read')
        self.assertEqual(payload['events'][1]['output']['revision'], self.store.revision)
        self.assertEqual(payload['boundary'], {
            'model': 'not_run', 'external_effects': 'none', 'trace_kind': 'foundation_diagnostic',
        })
        self.assertEqual(payload['module_version'], '20.0.10.0.0')
        self.assertNotIn('idempotency_key_hash', payload)
        self.assertNotIn('database', payload)

    def test_same_key_reuses_one_diagnostic(self):
        key = str(uuid4())
        first, _ = self._run(key=key)
        second, replayed = self._run(key=key)
        self.assertTrue(replayed)
        self.assertEqual(first, second)
        self.assertEqual(first.request_id, second.request_id)

    def test_same_key_with_different_input_conflicts(self):
        key = str(uuid4())
        self._run(key=key, user=self.manager)
        with self.assertRaises(IdempotencyConflict):
            self._run(key=key, store=self.second_store, user=self.manager)

    def test_key_scope_is_per_actor(self):
        key = str(uuid4())
        first, _ = self._run(key=key)
        second, replayed = self._run(key=key, user=self.manager)
        self.assertFalse(replayed)
        self.assertNotEqual(first.public_id, second.public_id)

    def test_current_membership_checked_before_replay_and_result_read(self):
        key = str(uuid4())
        check, _ = self._run(key=key)
        self.store.with_user(self.manager).write({'member_ids': [Command.unlink(self.staff.id)]})
        with self.assertRaises(AccessError):
            self._run(key=key)
        with self.assertRaises(AccessError):
            check._as_payload()

    def test_unassigned_user_cannot_read_diagnostic(self):
        check, _ = self._run()
        with self.assertRaises(AccessError):
            check.with_user(self.unassigned)._as_payload()

    def test_service_never_inherits_elevated_store_environment(self):
        with self.assertRaises(AccessError):
            self._checks(self.unassigned)._run_for_store(self.store.sudo(), str(uuid4()), str(uuid4()))

    def test_diagnostic_immutable_even_for_sudo_rpc(self):
        check, _ = self._run()
        for record in [check, check.sudo()]:
            with self.assertRaises(AccessError):
                record.write({'result': {'fake': True}})
            with self.assertRaises(AccessError):
                record.unlink()
            with self.assertRaises(AccessError):
                record.create({})

    def test_inactive_store_cannot_run(self):
        self.store.with_user(self.manager).write({'active': False})
        with self.assertRaises(AccessError):
            self._run()

    def test_button_returns_current_user_diagnostic(self):
        action = self.store.with_user(self.staff).action_run_foundation_check()
        check = self._checks().browse(action['res_id'])
        self.assertEqual(action['res_model'], 'smb.foundation.check')
        self.assertEqual(check.actor_id, self.staff)
        self.assertEqual(check._as_payload()['status'], 'passed')


@tagged('-at_install', 'post_install')
class TestFoundationConcurrency(BaseCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.registry = Registry(get_db_name())
        with cls.registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            user = new_test_user(env, login='smb_race_' + uuid4().hex, groups='agentic_smb.group_smb_manager')
            cls.user_id = user.id
            cls.partner_id = user.partner_id.id
            cls.company_id = user.company_id.id
            cls.store_id = env['smb.store'].with_user(user).with_context(
                allowed_company_ids=[cls.company_id],
            ).create({'name': 'Isolated concurrent diagnostic'}).id
        cls.addClassCleanup(cls._clean_committed_fixture)

    @classmethod
    def _clean_committed_fixture(cls):
        with cls.registry.cursor() as cr:
            # These immutable test receipts cannot be removed through the product API.
            cr.execute('DELETE FROM smb_foundation_check WHERE store_id = %s', [cls.store_id])
            cr.execute('DELETE FROM smb_store_user_rel WHERE store_id = %s', [cls.store_id])
            cr.execute('DELETE FROM smb_store WHERE id = %s', [cls.store_id])
            env = api.Environment(cr, SUPERUSER_ID, {})
            env['res.users'].browse(cls.user_id).unlink()
            env['res.partner'].browse(cls.partner_id).unlink()

    @mute_logger('odoo.sql_db')
    def test_concurrent_same_key_retries_to_one_receipt(self):
        key = str(uuid4())
        context = {'allowed_company_ids': [self.company_id]}
        with self.registry.cursor() as first_cr, self.registry.cursor() as second_cr:
            first_env = api.Environment(first_cr, self.user_id, context)
            second_env = api.Environment(second_cr, self.user_id, context)
            first_store = first_env['smb.store'].browse(self.store_id)
            second_store = second_env['smb.store'].browse(self.store_id)
            # Overlap real transactions deterministically without test-runner thread locks.
            first_store._as_payload()
            second_store._as_payload()
            first, replayed = first_env['smb.foundation.check']._run_for_store(first_store, key, str(uuid4()))
            first_reference = first.public_id
            self.assertFalse(replayed)
            first_cr.commit()
            attempts = []

            def second_attempt():
                attempts.append(True)
                check, replayed = second_env['smb.foundation.check']._run_for_store(second_store, key, str(uuid4()))
                return check.public_id, replayed

            second_reference, replayed = retrying(second_attempt, second_env, close_on_commit=False)
            self.assertEqual(second_reference, first_reference)
            self.assertTrue(replayed)
            self.assertEqual(len(attempts), 2)
        with self.registry.cursor() as cr:
            env = api.Environment(cr, self.user_id, {'allowed_company_ids': [self.company_id]})
            self.assertEqual(env['smb.foundation.check'].search_count([('store_id', '=', self.store_id)]), 1)
