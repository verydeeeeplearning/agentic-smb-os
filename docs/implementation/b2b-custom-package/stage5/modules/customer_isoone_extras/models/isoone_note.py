from odoo import fields, models


class IsooneNote(models.Model):
    _name = 'customer.isoone.note'
    _description = 'Note kept for the customer isoone'
    _inherit = ['mail.thread']

    name = fields.Char(required=True)
    partner_id = fields.Many2one('res.partner', string='Contact')
    body = fields.Text()
