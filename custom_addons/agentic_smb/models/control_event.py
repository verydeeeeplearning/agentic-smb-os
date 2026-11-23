from odoo import fields, models


class SmbControlEvent(models.Model):
    _name = 'smb.control.event'
    _inherit = 'smb.control.record'
    _description = 'Persisted control execution event'
    _order = 'id'

    actor_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    kind = fields.Char(required=True, readonly=True)
    request_id = fields.Char(required=True, readonly=True)
    payload = fields.Json(required=True, readonly=True)
    observed_at = fields.Datetime(required=True, readonly=True)
    module_version = fields.Char(required=True, readonly=True)
    delivery_status = fields.Selection([('pending', '미전달')], default='pending', readonly=True)

    def _set(self, values):
        raise ValueError('Control events are immutable.')
