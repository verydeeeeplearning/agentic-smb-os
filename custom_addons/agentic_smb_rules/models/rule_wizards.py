import json
from uuid import uuid4

from odoo import api, fields, models
from odoo.exceptions import UserError

from odoo.addons.agentic_smb.api.records import ControlError

from ..rule_messages import ERROR_TEXT


class RuleDraftWizard(models.TransientModel):
    _name = 'smb.rule.draft.wizard'
    _description = '업무 규칙 제안'

    store_id = fields.Many2one('smb.store', required=True, string='사업장')
    kind = fields.Selection([('alias', '대응'), ('unit', '단위 환산'), ('value', '규칙 값'), ('recipe', '상품 레시피')],
                            required=True, string='규칙 종류')
    source_kind = fields.Char(string='들어온 자료 종류')
    source_ref = fields.Char(string='출처 참조')
    match_kind = fields.Selection([('code', '코드'), ('text', '글')], default='text', string='비교 방식')
    raw_term = fields.Char(string='들어온 말')
    product_id = fields.Many2one('product.product', string='상품')
    partner_id = fields.Many2one('res.partner', string='거래처')
    uom_id = fields.Many2one('uom.uom', string='단위')
    from_uom_id = fields.Many2one('uom.uom', string='원래 단위')
    to_uom_id = fields.Many2one('uom.uom', string='바꿀 단위')
    rate = fields.Char(string='단위 계수')
    value_key = fields.Char(string='규칙 키')
    scope_ref = fields.Char(string='적용 대상')
    value_text = fields.Text(string='값')
    recipe_yield = fields.Char(default='1', string='완성 수량')
    recipe_line_ids = fields.One2many('smb.rule.recipe.wizard.line', 'wizard_id', string='재료')
    reason = fields.Char(string='이유')
    request_key = fields.Char(default=lambda self: str(uuid4()), required=True, readonly=True)

    def action_propose(self):
        self.ensure_one()
        self.check_access('read')
        if self.kind == 'alias':
            proposed = {key: self[key] for key in ('source_kind', 'source_ref', 'match_kind', 'raw_term', 'rate')}
            proposed.update({key: self[key].id for key in ('product_id', 'partner_id', 'uom_id') if self[key]})
        elif self.kind == 'unit':
            proposed = {'from_uom_id': self.from_uom_id.id, 'to_uom_id': self.to_uom_id.id, 'rate': self.rate}
        elif self.kind == 'recipe':
            lines = [{'product_id': line.product_id.id, 'uom_id': line.uom_id.id, 'quantity': line.quantity,
                      **({'option': line.option} if line.option else {})} for line in self.recipe_line_ids]
            proposed = {'value_key': 'recipe.components', 'scope_ref': str(self.product_id.id or 0),
                        'value_data': {'yield': self.recipe_yield, 'lines': lines}}
        else:
            try:
                value = json.loads(self.value_text or '')
            except ValueError as error:
                raise UserError('규칙 값의 형식을 확인하세요.') from error
            proposed = {'value_key': self.value_key, 'scope_ref': self.scope_ref, 'value_data': value}
        try:
            model = 'smb.rule.value' if self.kind == 'recipe' else 'smb.rule.' + self.kind
            record = self.env[model]._propose(
                self.store_id, proposed, self.request_key, reason=self.reason or '')
        except ControlError as error:
            raise UserError(ERROR_TEXT.get(error.code, '이 규칙을 제안할 수 없습니다.')) from error
        return {'type': 'ir.actions.act_window', 'res_model': record._name, 'res_id': record.id,
                'views': [(False, 'form')], 'target': 'current'}


class RecipeWizardLine(models.TransientModel):
    _name = 'smb.rule.recipe.wizard.line'
    _description = '레시피 제안의 재료'

    wizard_id = fields.Many2one('smb.rule.draft.wizard', required=True, ondelete='cascade')
    product_id = fields.Many2one('product.product', required=True, string='재료 상품')
    uom_id = fields.Many2one('uom.uom', required=True, string='단위')
    quantity = fields.Char(required=True, string='수량')
    option = fields.Char(string='선택 항목')

    @api.onchange('product_id')
    def _onchange_product(self):
        self.uom_id = self.product_id.uom_id


class RuleMoneyConfirmation(models.TransientModel):
    _name = 'smb.rule.money.confirm'
    _description = '금액 규칙 확인'

    rule_id = fields.Many2one('smb.rule.value', required=True, readonly=True)
    proof = fields.Char(required=True, readonly=True)
    previous_value = fields.Text(readonly=True, string='이전 값')
    proposed_value = fields.Text(readonly=True, string='새 값')
    impact = fields.Text(readonly=True, string='허용하는 일')
    confirm_change = fields.Boolean(string='이 조건을 적용합니다')

    @api.model
    def _start(self, record):
        current = record._current()
        data = record.value_data
        declaration = record._declaration(record.value_key)
        impact = declaration['description']
        if declaration['kind'] == 'decision_limit':
            if data:
                scope = '발주 건별' if data['scope'] == 'per_order' else '하루 합계'
                impact = f'{scope} {data["limit_minor"]:,}원 한도 안에서 구매 발주를 자동 확정합니다.'
            else:
                impact = '모든 구매 발주에 사람의 승인이 필요합니다.'
        prior = current.value_data if current else declaration['default']
        return self.create({'rule_id': record.id, 'proof': record._confirmation_proof(current),
                            'previous_value': json.dumps(prior, ensure_ascii=False),
                            'proposed_value': json.dumps(data, ensure_ascii=False), 'impact': impact})

    def action_apply(self):
        self.ensure_one()
        self.check_access('read')
        if not self.confirm_change:
            raise UserError('이전 값과 새 값을 확인한 뒤 적용 여부를 선택하세요.')
        try:
            self.rule_id._confirm(self.proof)
        except ControlError as error:
            raise UserError(ERROR_TEXT.get(error.code, '이 금액 규칙을 확정할 수 없습니다.')) from error
        return {'type': 'ir.actions.act_window_close'}
