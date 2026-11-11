from odoo.tests.common import TransactionCase


class TestIsooneExtras(TransactionCase):
    def test_note_belongs_to_a_contact(self):
        partner = self.env['res.partner'].create({'name': 'Isoone contact', 'isoone_loyalty_code': 'ISO-1'})
        note = self.env['customer.isoone.note'].create({'name': 'First note', 'partner_id': partner.id, 'body': 'kept'})
        self.assertEqual(note.partner_id.isoone_loyalty_code, 'ISO-1')
        self.assertEqual(self.env['customer.isoone.note'].search_count([('partner_id', '=', partner.id)]), 1)

    def test_the_menu_opens_the_notes(self):
        menu = self.env.ref('customer_isoone_extras.isoone_note_menu')
        self.assertEqual(menu.action.res_model, 'customer.isoone.note')
