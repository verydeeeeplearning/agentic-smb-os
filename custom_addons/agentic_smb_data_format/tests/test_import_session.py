import io

from openpyxl import Workbook

from odoo.addons.agentic_smb.api.records import digest
from odoo.orm.fields_binary import BinaryBytes
from odoo.tests import TransactionCase, new_test_user


class TestImportSession(TransactionCase):
    def test_upload_preserves_physical_rows_and_reuses_the_saved_format(self):
        env = self.env(context={**self.env.context, 'no_reset_password': True})
        owner = new_test_user(env, login='fictional_import_owner', groups='agentic_smb.group_smb_manager,base.group_partner_manager')
        store = env['smb.store'].with_user(owner).create({'name': '가상 자료 사업장'})
        workbook = Workbook()
        for row in [('name', 'ref'), ('가상 거래처 하나', 'ABC-01'), ('', ''), ('가상 거래처 둘', 'ABC-02')]:
            workbook.active.append(row)
        target = io.BytesIO()
        workbook.save(target)
        values = {'store_id': store.id, 'target_model': 'res.partner', 'filename': 'fictional.xlsx', 'file': BinaryBytes(target.getvalue())}
        sessions = env['smb.data.import.session'].with_user(owner)
        opened = sessions.create(values)._open()
        self.assertEqual((opened.row_count, [row[0] for row in opened.row_map]), (2, [2, 4]))
        self.assertEqual(opened.column_ids.mapped('status'), ['auto_matched', 'auto_matched'])
        opened.action_check()
        opened.action_remember()
        repeated = sessions.create(values)._open()
        self.assertEqual((repeated.recognized_format_id, repeated.status), (opened.recognized_format_id, 'checked'))
        partners = env['res.partner'].with_user(owner)
        existing = partners.create({'name': '바꾸기 전 거래처', 'ref': 'ABC-01'})
        repeated._trial()
        self.assertEqual(repeated.tested_rows, 2)
        self.assertFalse(repeated.error_rows)
        self.assertEqual(existing.name, '바꾸기 전 거래처')
        self.assertFalse(partners.search([('ref', '=', 'ABC-02')]))
        batch = repeated._import()
        self.assertEqual(repeated._import(), batch)
        self.assertEqual(batch.line_ids.mapped('operation'), ['updated', 'created'])
        self.assertEqual(batch.line_ids[0].previous, {'name': '바꾸기 전 거래처'})
        plan = batch._undo_preview()
        self.assertEqual([item['action'] for item in plan], ['restore', 'delete'])
        self.assertEqual(batch._undo(digest(plan)), plan)
        self.assertEqual(batch._undo(digest(plan)), plan)
        self.assertEqual(existing.name, '바꾸기 전 거래처')
        self.assertFalse(partners.search([('ref', '=', 'ABC-02')]))

    def test_an_explicit_new_field_is_created_separately_from_the_row_trial(self):
        env = self.env(context={**self.env.context, 'no_reset_password': True})
        owner = new_test_user(env, login='fictional_import_schema', groups='agentic_smb.group_smb_manager,base.group_partner_manager')
        store = env['smb.store'].with_user(owner).create({'name': '가상 새 항목 사업장'})
        session = env['smb.data.import.session'].with_user(owner).create({'store_id': store.id, 'target_model': 'res.partner',
            'filename': 'schema.csv', 'file': BinaryBytes('name,배송 메모\n가상 거래처,오전 배송\n'.encode())})._open()
        session.column_ids[1].write({'field_name': False, 'new_field_type': 'char', 'new_field_name': 'x_smb_delivery_probe'})
        session._trial()
        self.assertNotIn('x_smb_delivery_probe', env['res.partner']._fields)
        session.action_make_schema()
        self.assertIn('x_smb_delivery_probe', env['res.partner']._fields)
        self.assertEqual(session.column_ids[1].field_name, 'x_smb_delivery_probe')
        self.assertTrue(env['smb.data.schema.change'].search([('name', '=', 'x_smb_delivery_probe')]))
