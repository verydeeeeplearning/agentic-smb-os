from odoo import fields, models


class SmbOperationEvidence(models.Model):
    _name = 'smb.operation.evidence'
    _inherit = 'smb.control.record'
    _description = 'Immutable signed synthetic provider evidence'

    operation_id = fields.Many2one('smb.operation', required=True, readonly=True, ondelete='restrict', check_company=True)
    evidence_hash = fields.Char(required=True, readonly=True)
    payload = fields.Json(required=True, readonly=True)
    received_at = fields.Datetime(required=True, readonly=True)

    _evidence_unique = models.Constraint('UNIQUE(operation_id, evidence_hash)', 'This evidence is already recorded.')

    def _set(self, values):
        raise ValueError('Provider evidence is immutable.')
