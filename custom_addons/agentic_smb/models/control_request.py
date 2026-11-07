from odoo import fields, models


class SmbControlRequest(models.Model):
    _name = 'smb.control.request'
    _inherit = 'smb.control.record'
    _description = 'I2 scoped request receipt without capability plaintext'

    actor_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    route_key = fields.Char(required=True, readonly=True)
    key_hash = fields.Char(required=True, readonly=True)
    request_hash = fields.Char(required=True, readonly=True)
    response_payload = fields.Json(required=True, readonly=True)

    _request_unique = models.Constraint('UNIQUE(actor_id, route_key, key_hash)', 'The request was already recorded.')

    def _set(self, values):
        raise ValueError('Request receipts are immutable.')
