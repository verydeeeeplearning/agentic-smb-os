from odoo import fields, models


class SmbSourceDelivery(models.Model):
    _name = 'smb.source.delivery'
    _inherit = 'smb.pos.record'
    _description = 'Synthetic POS delivery attempt'
    _order = 'id desc'

    source_event_id = fields.Many2one('smb.source.event', readonly=True, ondelete='restrict', check_company=True)
    delivery_id = fields.Char(required=True, readonly=True)
    request_id = fields.Char(required=True, readonly=True)
    raw_bytes = fields.Binary(required=True, readonly=True, attachment=False, groups='agentic_smb.group_smb_manager')
    raw_hash = fields.Char(required=True, readonly=True)
    outcome = fields.Selection([
        ('projected', 'Projected'), ('duplicate', 'Duplicate'),
        ('pending', 'Pending'), ('quarantined', 'Quarantined'),
    ], required=True, readonly=True)
    error_code = fields.Char(readonly=True)
    received_at = fields.Datetime(required=True, readonly=True)

