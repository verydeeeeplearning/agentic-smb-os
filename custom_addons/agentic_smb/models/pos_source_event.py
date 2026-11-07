from odoo import fields, models

from .pos_record import BOUNDARY


class SmbSourceEvent(models.Model):
    _name = 'smb.source.event'
    _inherit = 'smb.pos.record'
    _description = 'Synthetic POS source event'
    _order = 'id'

    dedupe_key = fields.Char(required=True, readonly=True, index=True)
    event_type = fields.Char(required=True, readonly=True)
    raw_bytes = fields.Binary(required=True, readonly=True, attachment=False, groups='agentic_smb.group_smb_manager')
    raw_hash = fields.Char(required=True, readonly=True)
    canonical_payload = fields.Json(required=True, readonly=True, groups='agentic_smb.group_smb_manager')
    processing_status = fields.Selection([
        ('received', 'Received'), ('validated', 'Validated'),
        ('projected', 'Projected'), ('quarantined', 'Quarantined'),
    ], required=True, readonly=True)
    waiting_reason = fields.Char(readonly=True)
    error_code = fields.Char(readonly=True)
    fact_kind = fields.Selection([('payment', 'Payment'), ('refund', 'Refund')], required=True, readonly=True)
    external_fact_id = fields.Char(required=True, readonly=True, index=True)
    fact_hash = fields.Char(required=True, readonly=True)
    occurred_at = fields.Datetime(required=True, readonly=True)
    business_day = fields.Date(required=True, readonly=True)
    received_at = fields.Datetime(required=True, readonly=True)

    _dedupe_unique = models.Constraint('UNIQUE(connection_id, dedupe_key)', 'The source event is already registered.')

    def _as_payload(self):
        self._check_read_scope()
        return {
            'event_ref': self.public_id, 'connection_ref': self.connection_id.public_id,
            'event_id': self.dedupe_key, 'event_type': self.event_type,
            'status': self.processing_status, 'waiting_reason': self.waiting_reason or None,
            'error_code': self.error_code or None, 'raw_hash': self.raw_hash,
            'business_day': str(self.business_day), 'boundary': dict(BOUNDARY),
        }

