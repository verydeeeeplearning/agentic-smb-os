from odoo import fields, models

from .control_record import BOUNDARY, ControlError, atomic, lookup, money, remember, role


class SmbBudgetAccount(models.Model):
    _name = 'smb.budget.account'
    _inherit = 'smb.control.record'
    _description = 'I2 exact minor-unit budget'
    _rec_name = 'name'  # a screen names a budget by its name, not by its number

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

    @atomic
    def _new(self, store, name, currency, limit_minor, key):
        """A manager opens a budget for a store. Only Korean won in whole minor units is supported."""
        role(self.env, 'manager')
        store = store.with_user(self.env.user)
        store.ensure_one()
        store.check_access('read')
        if not store.active or store.company_id not in self.env.companies:
            raise ControlError('store_unavailable', 403)
        if not isinstance(name, str) or not name.strip() or len(name) > 100 or currency != 'KRW':
            raise ControlError('invalid_budget', 422)
        limit = money(limit_minor)
        cached, kh, rh = lookup(self.env, 'budget.new', key, [store.public_id, name, currency, limit_minor])
        if cached:
            return self.search([('public_id', '=', cached.response_payload['budget_ref'])], limit=1)._scope()
        budget = self._make(store, {'name': name, 'currency': currency, 'limit_minor': str(limit), 'reserved_minor': '0',
                                    'committed_minor': '0', 'over_limit_minor': '0', 'revision': 1})
        remember(self.env, store, 'budget.new', kh, rh, {'budget_ref': budget.public_id})
        budget._event('budget.created', {'budget_ref': budget.public_id, 'limit_minor': str(limit)})
        return budget

    def _set_limit(self, value):
        role(self.env, 'manager')
        budget = self._scope(active=True)
        budget._lock()
        limit = money(value)
        budget._set({'limit_minor': str(limit), 'over_limit_minor': str(max(0, int(budget.committed_minor) - limit)), 'revision': budget.revision + 1})
        budget._event('budget.limit_changed', {'limit_minor': str(limit)})
