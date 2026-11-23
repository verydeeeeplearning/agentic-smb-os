from odoo import api, fields, models

from odoo.addons.agentic_smb.api.records import ControlError, digest

from ..rule_logic import decimal_value


class RuleUnit(models.Model):
    _name = 'smb.rule.unit'
    _inherit = 'smb.rule.record'
    _description = '단위 환산'
    _rec_name = 'from_uom_id'

    from_uom_id = fields.Many2one('uom.uom', required=True, readonly=True, ondelete='restrict', string='원래 단위')
    to_uom_id = fields.Many2one('uom.uom', required=True, readonly=True, ondelete='restrict', string='바꿀 단위')
    rate = fields.Char(required=True, readonly=True, string='환산 계수')

    @api.model
    def _prepare(self, store, values):
        if not isinstance(values, dict) or set(values) != {'from_uom_id', 'to_uom_id', 'rate'}:
            raise ControlError('rule_unit_invalid', 422)
        left, right = values['from_uom_id'], values['to_uom_id']
        if any(type(unit) is not int or unit <= 0 for unit in (left, right)) or left == right:
            raise ControlError('rule_unit_invalid', 422)
        units = self.env['uom.uom'].browse([left, right]).exists()
        if len(units) != 2 or not units.has_access('read') or not all(units.mapped('active')):
            raise ControlError('rule_unit_invalid', 422)
        try:
            decimal_value(values['rate'], positive=True)
        except ValueError as error:
            raise ControlError(str(error), 422) from error
        return {**values, 'rule_key': digest([left, right])}
