from odoo import fields, models

from .pos_record import BOUNDARY


class SmbProjectionReceipt(models.Model):
    _name = 'smb.projection.receipt'
    _inherit = 'smb.pos.record'
    _description = 'Synthetic POS projection receipt'

    projection_key = fields.Char(required=True, readonly=True, index=True)
    source_event_id = fields.Many2one('smb.source.event', required=True, readonly=True, ondelete='restrict', check_company=True)
    projection_id = fields.Many2one('smb.pos.projection', required=True, readonly=True, ondelete='restrict', check_company=True)
    source_hash = fields.Char(required=True, readonly=True)
    target_model = fields.Char(required=True, readonly=True)
    target_record_id = fields.Integer(required=True, readonly=True)
    outcome = fields.Selection([('applied', 'Applied')], required=True, readonly=True)
    applied_revision = fields.Integer(required=True, readonly=True)
    occurred_at = fields.Datetime(required=True, readonly=True)

    _projection_unique = models.Constraint('UNIQUE(projection_key)', 'The projection receipt already exists.')

    def _as_payload(self):
        self._check_read_scope()
        return {
            'receipt_ref': self.public_id, 'projection_key': self.projection_key,
            'source_ref': self.source_event_id.public_id, 'source_hash': self.source_hash,
            'projection_ref': self.projection_id.public_id,
            'target_model': self.target_model, 'target_ref': self.projection_id.public_id,
            'outcome': self.outcome, 'applied_revision': self.applied_revision,
            'boundary': dict(BOUNDARY),
        }

