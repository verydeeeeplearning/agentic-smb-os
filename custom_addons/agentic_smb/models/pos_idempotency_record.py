from odoo import fields, models


class SmbIdempotencyRecord(models.Model):
    _name = 'smb.idempotency.record'
    _inherit = 'smb.pos.record'
    _description = 'Synthetic POS HTTP idempotency receipt'

    actor_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    route_key = fields.Char(required=True, readonly=True)
    key_hash = fields.Char(required=True, readonly=True)
    request_hash = fields.Char(required=True, readonly=True)
    response_payload = fields.Json(required=True, readonly=True)
    reconcile_job_id = fields.Many2one('smb.reconcile.job', readonly=True, ondelete='restrict', check_company=True)

    _key_unique = models.Constraint('UNIQUE(actor_id, route_key, key_hash)', 'The idempotency key is already registered.')

