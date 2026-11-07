from odoo import fields, models

from .control_record import BOUNDARY, role


class SmbBudgetAccount(models.Model):
    _name = 'smb.budget.account'
    _inherit = 'smb.control.record'
    _description = 'I2 exact minor-unit budget'

    name = fields.Char(required=True, readonly=True)
    currency = fields.Char(required=True, readonly=True)
    limit_minor = fields.Char(required=True, readonly=True)
    reserved_minor = fields.Char(required=True, readonly=True)
    committed_minor = fields.Char(required=True, readonly=True)
    over_limit_minor = fields.Char(required=True, readonly=True)
    revision = fields.Integer(required=True, readonly=True)

    def _as_payload(self):
        record = self._scope()
        return {'budget_ref': record.public_id, 'currency': record.currency,
                'limit_minor': record.limit_minor, 'reserved_minor': record.reserved_minor,
                'committed_minor': record.committed_minor, 'over_limit_minor': record.over_limit_minor,
                'revision': record.revision, 'boundary': dict(BOUNDARY)}

    def _set_limit(self, value):
        from .control_record import money
        role(self.env, 'manager')
        budget = self._scope(active=True)
        budget._lock()
        limit = money(value)
        budget._set({'limit_minor': str(limit), 'over_limit_minor': str(max(0, int(budget.committed_minor) - limit)), 'revision': budget.revision + 1})
        budget._event('budget.limit_changed', {'limit_minor': str(limit)})
