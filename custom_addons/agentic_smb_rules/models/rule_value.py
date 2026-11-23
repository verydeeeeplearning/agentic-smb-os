from odoo import api, fields, models

from odoo.addons.agentic_smb.api.records import ControlError, digest, identifier

from .rule_declaration import DECLARATIONS
from ..rule_logic import valid_value


class RuleValue(models.Model):
    _name = 'smb.rule.value'
    _inherit = 'smb.rule.record'
    _description = '사업장 규칙 값'
    _rec_name = 'value_key'

    value_key = fields.Char(required=True, readonly=True, string='규칙')
    scope_ref = fields.Char(readonly=True, string='적용 대상')
    value_data = fields.Json(readonly=True, string='값')
    can_confirm = fields.Boolean(compute='_compute_can_confirm')

    @api.depends('status', 'value_key', 'store_id')
    @api.depends_context('uid', 'company')
    def _compute_can_confirm(self):
        for record in self:
            record.can_confirm = False
            if record.status == 'proposed':
                try:
                    record._check_confirmer()
                except ControlError:
                    continue
                record.can_confirm = True

    @api.model
    def _declaration(self, key):
        module, declaration = DECLARATIONS.get(key, (None, None))
        installed = module and self.env['ir.module.module'].sudo().search_count([
            ('name', '=', module), ('state', 'in', ('installed', 'to upgrade'))], limit=1)
        if not installed:
            raise ControlError('rule_key_unknown', 422)
        return declaration

    @api.model
    def _validate_scope(self, store, declaration, reference):
        if declaration['scope'] == 'store':
            if reference:
                raise ControlError('rule_scope_invalid', 422)
            return False
        reference = identifier(reference)
        model = 'smb.replenishment.environment'
        if model not in self.env:
            raise ControlError('rule_scope_invalid', 422)
        target = self.env[model].search([('public_id', '=', reference), ('store_id', '=', store.id)], limit=1)
        if not target:
            raise ControlError('rule_scope_invalid', 422)
        return reference

    @api.model
    def _prepare(self, store, values):
        if not isinstance(values, dict) or set(values) - {'value_key', 'scope_ref', 'value_data'}:
            raise ControlError('rule_value_invalid', 422)
        key = identifier(values.get('value_key'))
        declaration = self._declaration(key)
        reference = self._validate_scope(store, declaration, values.get('scope_ref'))
        if 'value_data' not in values or not valid_value(declaration, values['value_data']):
            raise ControlError('rule_value_invalid', 422)
        return {'rule_key': digest([key, reference]), 'value_key': key,
                'scope_ref': reference, 'value_data': values['value_data']}

    def _requires_owner(self):
        return self._declaration(self.value_key)['requires_owner']
