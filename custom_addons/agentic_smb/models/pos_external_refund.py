from odoo import fields, models


class SmbExternalRefund(models.Model):
    _name = 'smb.external.refund'
    _inherit = 'smb.pos.record'
    _description = 'Synthetic confirmed refund fact'

    external_id = fields.Char(required=True, readonly=True, index=True)
    payment_external_id = fields.Char(required=True, readonly=True, index=True)
    order_external_id = fields.Char(required=True, readonly=True)
    payment_id = fields.Many2one('smb.external.payment', readonly=True, ondelete='restrict', check_company=True)
    order_id = fields.Many2one('smb.external.order', readonly=True, ondelete='restrict', check_company=True)
    source_event_id = fields.Many2one('smb.source.event', required=True, readonly=True, ondelete='restrict', check_company=True)
    amount_minor = fields.Char(required=True, readonly=True)
    currency = fields.Char(required=True, readonly=True)
    occurred_at = fields.Datetime(required=True, readonly=True)
    business_day = fields.Date(required=True, readonly=True)
    fact_hash = fields.Char(required=True, readonly=True)
    state = fields.Selection([('confirmed', 'Source confirmed')], required=True, readonly=True)
    projection_status = fields.Selection([
        ('pending', 'Parent payment missing'), ('applied', 'Applied'), ('quarantined', 'Quarantined'),
    ], required=True, readonly=True)
    error_code = fields.Char(readonly=True)

    _external_unique = models.Constraint('UNIQUE(connection_id, external_id)', 'The refund is already registered.')
    _amount_check = models.Constraint("CHECK(amount_minor ~ '^[1-9][0-9]*$')", 'The refund amount must be a positive integer string.')

