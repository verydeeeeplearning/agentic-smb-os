from odoo import fields, models


class SmbOutboxEvent(models.Model):
    _name = 'smb.outbox.event'
    _inherit = 'smb.pos.record'
    _description = 'Synthetic POS projection outbox, pending delivery'

    event_id = fields.Char(required=True, readonly=True, index=True)
    receipt_id = fields.Many2one('smb.projection.receipt', required=True, readonly=True, ondelete='restrict', check_company=True)
    event_type = fields.Char(required=True, readonly=True)
    schema_version = fields.Integer(required=True, readonly=True)
    payload = fields.Json(required=True, readonly=True)
    delivery_status = fields.Selection([('pending', 'Pending')], required=True, readonly=True)
    created_at = fields.Datetime(required=True, readonly=True)

    _event_unique = models.Constraint('UNIQUE(event_id)', 'The outbox event already exists.')
    _receipt_unique = models.Constraint('UNIQUE(receipt_id)', 'The receipt already has an outbox event.')

