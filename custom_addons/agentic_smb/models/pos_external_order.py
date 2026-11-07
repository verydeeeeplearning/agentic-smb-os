from odoo import api, fields, models

from .pos_record import BOUNDARY


class SmbExternalOrder(models.Model):
    _name = 'smb.external.order'
    _inherit = 'smb.pos.record'
    _description = 'Synthetic POS order payment summary'

    external_id = fields.Char(required=True, readonly=True, index=True)
    currency = fields.Char(required=True, readonly=True)
    payment_ids = fields.One2many('smb.external.payment', 'order_id', readonly=True)
    refund_ids = fields.One2many('smb.external.refund', 'order_id', readonly=True)
    captured_minor = fields.Char(compute='_compute_totals')
    refunded_minor = fields.Char(compute='_compute_totals')
    net_minor = fields.Char(compute='_compute_totals')

    _external_unique = models.Constraint('UNIQUE(connection_id, external_id)', 'The order is already registered.')

    @api.depends('payment_ids.amount_minor', 'refund_ids.amount_minor', 'refund_ids.projection_status')
    def _compute_totals(self):
        for order in self:
            captured = sum(int(payment.amount_minor) for payment in order.payment_ids)
            refunded = sum(int(refund.amount_minor) for refund in order.refund_ids if refund.projection_status == 'applied')
            order.captured_minor = str(captured)
            order.refunded_minor = str(refunded)
            order.net_minor = str(captured - refunded)

    def _as_payload(self):
        self._check_read_scope()
        return {
            'external_order_ref': self.public_id, 'external_id': self.external_id,
            'connection_ref': self.connection_id.public_id, 'currency': self.currency,
            'captured_minor': self.captured_minor, 'refunded_minor': self.refunded_minor,
            'net_minor': self.net_minor, 'boundary': dict(BOUNDARY),
        }

