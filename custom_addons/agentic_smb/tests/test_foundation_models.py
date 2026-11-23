from uuid import UUID, uuid4

from odoo import Command
from odoo.addons.base.tests.common import BaseCommon
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form
from odoo.tests.common import new_test_user


class StoreModelCase(BaseCommon):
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


class TestStoreModels(StoreModelCase):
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
