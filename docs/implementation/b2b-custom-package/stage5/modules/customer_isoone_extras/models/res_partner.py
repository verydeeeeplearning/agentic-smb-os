from odoo import fields, models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    isoone_loyalty_code = fields.Char(string='Isoone loyalty code')
