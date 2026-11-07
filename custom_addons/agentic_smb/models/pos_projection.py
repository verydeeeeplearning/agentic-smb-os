from odoo import fields, models


class SmbPosProjection(models.Model):
    _name = 'smb.pos.projection'
    _inherit = 'smb.pos.record'
    _description = 'Synthetic transaction projection, without accounting or stock posting'

    projection_key = fields.Char(required=True, readonly=True, index=True)
    kind = fields.Selection([('payment', 'Payment'), ('refund', 'Refund')], required=True, readonly=True)
    external_fact_id = fields.Char(required=True, readonly=True)
    parent_payment_external_id = fields.Char(required=True, readonly=True)
    source_event_id = fields.Many2one('smb.source.event', required=True, readonly=True, ondelete='restrict', check_company=True)
    amount_minor = fields.Char(required=True, readonly=True)
    currency = fields.Char(required=True, readonly=True)
    occurred_at = fields.Datetime(required=True, readonly=True)
    business_day = fields.Date(required=True, readonly=True)

    _projection_unique = models.Constraint('UNIQUE(projection_key)', 'This fact has already been projected.')
    _amount_check = models.Constraint("CHECK(amount_minor ~ '^[1-9][0-9]*$')", 'The amount must be a positive integer string.')

