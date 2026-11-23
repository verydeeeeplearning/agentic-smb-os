from odoo import fields, models


class SmbOperationReservation(models.Model):
    _name = 'smb.operation.reservation'
    _inherit = 'smb.control.record'
    _description = 'I2 operation amount reservation'

    operation_id = fields.Many2one('smb.operation', required=True, readonly=True, ondelete='restrict', check_company=True)
    budget_id = fields.Many2one('smb.budget.account', required=True, readonly=True, ondelete='restrict', check_company=True)
    amount_minor = fields.Char(required=True, readonly=True)
    settled_minor = fields.Char(readonly=True)
    state = fields.Selection([('held', '예약 유지'), ('committed', '확정 정산'), ('released', '해제')], required=True, readonly=True)

    _reservation_unique = models.Constraint('UNIQUE(operation_id, budget_id)', 'The reservation is already recorded.')
