from odoo import api, fields, models

from odoo.addons.agentic_smb.api.records import ControlError, digest, identifier

from ..rule_logic import decimal_value, normalize


TARGETS = {'product_id': 'product.product', 'partner_id': 'res.partner', 'uom_id': 'uom.uom'}


class RuleAlias(models.Model):
    _name = 'smb.rule.alias'
    _inherit = 'smb.rule.record'
    _description = '상품·거래처·단위 대응'
    _rec_name = 'raw_term'

    source_kind = fields.Char(required=True, readonly=True, string='들어온 자료 종류')
    source_ref = fields.Char(readonly=True, string='출처 참조')
    match_kind = fields.Selection([('code', '코드'), ('text', '글')], required=True, readonly=True, string='비교 방식')
    raw_term = fields.Char(required=True, readonly=True, string='들어온 말')
    normalized_term = fields.Char(required=True, readonly=True, index=True)
    product_id = fields.Many2one('product.product', readonly=True, ondelete='restrict', check_company=True, string='상품')
    partner_id = fields.Many2one('res.partner', readonly=True, ondelete='restrict', check_company=True, string='거래처')
    uom_id = fields.Many2one('uom.uom', readonly=True, ondelete='restrict', string='단위')
    rate = fields.Char(readonly=True, string='단위 계수')

    @api.model
    def _prepare(self, store, values):
        if not isinstance(values, dict) or set(values) - {'source_kind', 'source_ref', 'match_kind', 'raw_term', 'rate', *TARGETS}:
            raise ControlError('rule_alias_invalid', 422)
        source = identifier(values.get('source_kind'))
        reference = identifier(values['source_ref']) if values.get('source_ref') else False
        kind = values.get('match_kind')
        if kind not in ('code', 'text'):
            raise ControlError('rule_alias_invalid', 422)
        raw = values.get('raw_term')
        rate = values.get('rate') or False
        try:
            normalized = normalize(raw, code=kind == 'code')
            if rate:
                decimal_value(rate, positive=True)
        except ValueError as error:
            raise ControlError(str(error), 422) from error
        targets = [key for key in TARGETS if values.get(key)]
        if len(targets) != 1:
            raise ControlError('rule_alias_target_required', 422)
        field = targets[0]
        target_id = values[field]
        if type(target_id) is not int or target_id <= 0:
            raise ControlError('rule_alias_target_required', 422)
        target = self.env[TARGETS[field]].browse(target_id).exists()
        if not target or not target.has_access('read') or not target.active:
            raise ControlError('rule_alias_target_required', 422)
        if 'company_id' in target._fields and target.company_id and target.company_id != store.company_id:
            raise ControlError('rule_alias_target_required', 422)
        return {'rule_key': digest([source, reference, kind, normalized]), 'source_kind': source, 'source_ref': reference,
                'match_kind': kind, 'raw_term': raw, 'normalized_term': normalized, field: target.id, 'rate': rate}

    def action_choose_target(self):
        self.ensure_one()
        self._scope(active=True)
        return {'type': 'ir.actions.act_window', 'res_model': 'smb.rule.draft.wizard', 'views': [(False, 'form')], 'target': 'new',
                'context': {'default_kind': 'alias', 'default_store_id': self.store_id.id, 'default_source_kind': self.source_kind,
                            'default_source_ref': self.source_ref, 'default_match_kind': self.match_kind, 'default_raw_term': self.raw_term}}

    @api.model
    def _adopt_pos_mappings(self):
        if not self.env.su:
            raise ControlError('rule_adoption_internal', 403)
        legacy = self.env['smb.pos.sales.mapping'].sudo().search([], order='id')
        present = set(self.search([('public_id', 'in', legacy.mapped('public_id'))]).mapped('public_id'))
        copied = 0
        for mapping in legacy:
            if mapping.public_id in present:
                continue
            reference = mapping.connection_id.public_id
            self._make(mapping.store_id, {
                'rule_key': digest(['pos_item_code', reference, 'code', mapping.code]),
                'source_kind': 'pos_item_code', 'source_ref': reference, 'match_kind': 'code',
                'raw_term': mapping.code, 'normalized_term': mapping.code, 'product_id': mapping.product_id.id,
                'status': 'confirmed' if mapping.status == 'active' else 'retired', 'revision': mapping.revision,
                'proposed_by_id': mapping.created_by_id.id, 'proposed_via': 'import',
                'confirmed_by_id': mapping.created_by_id.id, 'effective_from': mapping.create_date,
                'retired_at': mapping.retired_at,
            }, public_id=mapping.public_id)
            copied += 1
        return copied
