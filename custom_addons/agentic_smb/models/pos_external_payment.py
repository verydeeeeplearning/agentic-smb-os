from odoo import fields, models


class SmbExternalPayment(models.Model):
    _name = 'smb.external.payment'
    _inherit = 'smb.pos.record'
    _description = 'Synthetic confirmed payment fact'

    external_id = fields.Char(required=True, readonly=True, index=True)
    order_id = fields.Many2one('smb.external.order', required=True, readonly=True, ondelete='restrict', check_company=True)
    source_event_id = fields.Many2one('smb.source.event', required=True, readonly=True, ondelete='restrict', check_company=True)
    amount_minor = fields.Char(required=True, readonly=True)
    currency = fields.Char(required=True, readonly=True)
    occurred_at = fields.Datetime(required=True, readonly=True)
    business_day = fields.Date(required=True, readonly=True)
    fact_hash = fields.Char(required=True, readonly=True)

    _external_unique = models.Constraint('UNIQUE(connection_id, external_id)', 'The payment is already registered.')
    _amount_check = models.Constraint("CHECK(amount_minor ~ '^[1-9][0-9]*$')", 'The payment amount must be a positive integer string.')

