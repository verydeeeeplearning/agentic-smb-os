from odoo import fields, models


class SmbConsumerInbox(models.Model):
    _name = 'smb.consumer.inbox'
    _inherit = 'smb.pos.record'
    _description = 'Synthetic POS projection consumer inbox'

    source_event_id = fields.Many2one('smb.source.event', required=True, readonly=True, ondelete='restrict', check_company=True)
    consumer_name = fields.Char(required=True, readonly=True)
    payload_hash = fields.Char(required=True, readonly=True)
    processing_status = fields.Selection([
        ('pending', 'Pending'), ('applied', 'Applied'),
        ('duplicate', 'Duplicate'), ('quarantined', 'Quarantined'),
    ], required=True, readonly=True)
    receipt_id = fields.Many2one('smb.projection.receipt', readonly=True, ondelete='restrict', check_company=True)
    received_at = fields.Datetime(required=True, readonly=True)
    processed_at = fields.Datetime(readonly=True)

    _consumer_unique = models.Constraint('UNIQUE(source_event_id, consumer_name)', 'The event is already in this consumer inbox.')

