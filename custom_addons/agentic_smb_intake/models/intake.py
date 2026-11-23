from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from odoo import Command, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.agentic_smb.api.records import ControlError, LIMITS, atomic, lookup, now, remember, role

from ..intake_rules import hint_term, model_packet, parse_line, split_lines, text_hash


def _sales(env, store):
    role(env, 'user')
    store.check_access('read')
    if (not store.active or store.company_id not in env.companies or env.user not in store.sudo().member_ids
            or not env['smb.role.assignment']._has_function(env.user, store.company_id, 'R4', store=store)):
        raise ControlError('intake_sales_function_required', 403)


class IntakeBatch(models.Model):
    _name = 'smb.intake.batch'
    _inherit = 'smb.control.record'
    _description = '붙여넣은 주문 묶음'
    _order = 'id desc'

    owner_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    partner_id = fields.Many2one('res.partner', required=True, readonly=True, check_company=True, ondelete='restrict')
    raw_text = fields.Text(readonly=True, string='받은 주문 글')
    text_hash = fields.Char(required=True, readonly=True)
    status = fields.Selection([('waiting', '확인할 줄 있음'), ('resolved', '연결 확인'), ('drafted', '초안 생성'),
        ('discarded', '버림'), ('expired', '기한 지남')], required=True, readonly=True, index=True)
    line_ids = fields.One2many('smb.intake.line', 'batch_id', readonly=True)
    ignored_count = fields.Integer(readonly=True, string='주문 줄이 아닌 내용')
    interpreted_hints = fields.Json(readonly=True)
    interpreted_summary = fields.Text(compute='_compute_interpreted_summary', string='글에서 읽은 날짜와 금액')
    question_id = fields.Many2one('smb.agent.question', readonly=True, check_company=True, ondelete='set null')
    sale_id = fields.Many2one('sale.order', readonly=True, check_company=True, ondelete='restrict')
    expires_at = fields.Datetime(required=True, readonly=True, index=True)

    @api.depends('interpreted_hints')
    def _compute_interpreted_summary(self):
        for batch in self:
            entries = []
            for hint in batch.interpreted_hints or ():
                if 'date' in hint:
                    value = self.env._('%s 무렵', hint['date']) if hint['approximate'] else hint['date']
                    caption = self.env._('글에 적힌 날짜')
                else:
                    value = self.env._('%s원', format(hint['amount_minor'], ',d'))
                    caption = self.env._('글에 적힌 금액')
                entries.append(self.env._('%(row)s행 · %(caption)s %(value)s', row=hint['row'], caption=caption, value=value))
            batch.interpreted_summary = '\n'.join(entries)

    @api.model
    @atomic
    def _open_batch(self, store, partner, text, key):
        store = store.with_env(self.env)
        _sales(self.env, store)
        partner = partner.with_env(self.env)
        partner.ensure_one()
        partner.check_access('read')
        if not partner.active or (partner.company_id and partner.company_id != store.company_id):
            raise ControlError('intake_customer_unavailable', 403)
        aliases = self.env['smb.rule.service']._confirmed_aliases(store, 'intake_unit', False, match_kind='text')
        one_unit_words = {term: (1, term) for term, alias in aliases.items()
                          if term.startswith('한') and len(term) > 1 and alias.uom_id.active}
        try:
            rows = split_lines(text)
            text_sig = text_hash(text)
            now_utc = now(self.env)
            today = fields.Datetime.context_timestamp(self.with_context(tz=store.timezone), now_utc).date()
            hints = list(self.env['smb.rule.service'].interpret_many(store, ((index, hint_term(row)) for index, row in rows), today))
            hint_rows = {hint['row'] for hint in hints}
            candidates = [item for index, row in rows if index not in hint_rows
                          if (item := parse_line(index, row, one_unit_words)) is not None]
            packet = model_packet(candidates)
        except ValueError as error:
            raise ControlError(str(error), 422) from error
        if not candidates:
            raise ControlError('intake_no_order_lines', 422)
        route = 'intake.open:' + store.public_id
        cached, kh, rh = lookup(self.env, route, key, [partner.id, text_sig])
        if cached:
            return self.search([('public_id', '=', cached.response_payload['batch_ref'])], limit=1)._scope()
        batch = self._make(store, {'owner_id': self.env.uid, 'partner_id': partner.id, 'raw_text': text, 'text_hash': text_sig,
            'status': 'waiting', 'interpreted_hints': hints, 'ignored_count': len(rows) - len(candidates) - len(hints),
            'expires_at': now_utc + timedelta(days=7)})
        for row in packet:
            self.env['smb.intake.line']._make(store, {'batch_id': batch.id, 'position': row['line'], 'masked_item': row['product'],
                'requested_qty': row['quantity'], 'unit_text': row['unit'], 'status': 'unresolved'})
        remember(self.env, store, route, kh, rh, {'batch_ref': batch.public_id})
        batch._event('intake.opened', {'batch_ref': batch.public_id, 'text_hash': text_sig, 'rows': len(packet),
                                        'ignored_count': batch.ignored_count})
        return batch._resolve()

    def _owner(self):
        record = self._scope(active=True)
        _sales(self.env, record.store_id)
        if record.owner_id != self.env.user:
            raise ControlError('intake_owner_required', 403)
        return record

    @atomic
    def _resolve(self):
        batch = self._owner()
        batch._lock()
        if batch.status not in ('waiting', 'resolved') or batch.expires_at <= now(self.env):
            return batch
        rules = self.env['smb.rule.service']
        products = self.env['product.product']
        base = [('company_id', 'in', (False, batch.company_id.id)), ('active', '=', True), ('sale_ok', '=', True)]
        for line in batch.line_ids:
            if line.status == 'resolved':
                line._set({'status': 'unresolved', 'product_id': False, 'quantity': False, 'rule_refs': False})
            alias = rules.resolve(batch.store_id, 'intake_product', line.masked_item)
            target = alias['value']
            product = (products.search(base + [('id', '=', target['id'])], limit=1) if target and target['model'] == 'product.product'
                       else products.search(base + ['|', ('default_code', '=', line.masked_item), ('name', '=', line.masked_item)], limit=2))
            if len(product) != 1:
                continue
            quantity = Decimal(line.requested_qty)
            refs = [ref for ref in (alias['rule_ref'],) if ref]
            if line.unit_text and line.unit_text not in ('개', product.uom_id.name):
                units = rules.resolve(batch.store_id, 'intake_unit', line.unit_text)
                if not units['value'] or units['value']['model'] != 'uom.uom':
                    continue
                source = self.env['uom.uom'].browse(units['value']['id'])
                converted = rules.convert(batch.store_id, str(quantity), source, product.uom_id)
                quantity = Decimal(converted['value'])
                refs.append(units['rule_ref'])
                if converted['rule_ref']:
                    refs.append(converted['rule_ref'])
            if not 0 < quantity <= LIMITS['replenishment.max_quantity']:
                continue
            line._set({'status': 'resolved', 'product_id': product.id, 'quantity': format(quantity, 'f'), 'rule_refs': refs})
            if line.question_id.state in ('open', 'answered'):
                line._close_question()
        unresolved = batch.line_ids.filtered(lambda line: line.status != 'resolved')
        if unresolved:
            batch._set({'status': 'waiting'})
            for line in unresolved.filtered(lambda item: not item.question_id):
                question = self.env['smb.agent.question']._ask(line, batch.owner_id, role_code='R4',
                    text=self.env._('%(line)s번째 주문 줄의 상품과 단위를 확인해 주세요.', line=line.position))
                line._set({'question_id': question.id})
            if not batch.question_id:
                batch._set({'question_id': unresolved[0].question_id.id})
        else:
            batch._set({'status': 'resolved'})
            batch._close_question()
        return batch

    def _question_waiting(self, question):
        return self.status == 'waiting' and self.question_id == question

    def _close_question(self):
        if self.question_id.state in ('open', 'answered'):
            self.question_id._lock()
            if self.question_id.state in ('open', 'answered'):
                self.question_id._move('withdrawn')

    @atomic
    def _make_draft(self, *, partial=False):
        batch = self._owner()
        batch._lock()
        if batch.sale_id:
            return batch.sale_id
        if batch.expires_at <= now(self.env) or (batch.status != 'resolved' and not (partial and batch.status == 'waiting')):
            raise ControlError('intake_resolution_required')
        batch._resolve()
        lines = batch.line_ids.filtered(lambda line: line.status == 'resolved')
        if not lines or (len(lines) != len(batch.line_ids) and not partial):
            raise ControlError('intake_resolution_required')
        if any(not line.product_id.active or not line.product_id.sale_ok or not line.product_id.has_access('read') for line in lines):
            raise ControlError('intake_product_unavailable', 403)
        order = self.env['sale.order'].with_company(batch.company_id).with_context(
            mail_create_nosubscribe=True, mail_notify_force_send=False).create({
                'company_id': batch.company_id.id, 'partner_id': batch.partner_id.id, 'origin': 'paste:' + batch.public_id,
                'order_line': [Command.create({'product_id': line.product_id.id, 'product_uom_qty': float(line.quantity)})
                               for line in lines]})
        if order.state != 'draft':
            raise ControlError('intake_draft_required')
        batch._set({'sale_id': order.id})
        batch._event('intake.drafted', {'batch_ref': batch.public_id, 'text_hash': batch.text_hash, 'sale_ref': order.id,
            'resolved_rows': len(lines), 'unresolved_rows': len(batch.line_ids) - len(lines),
            'rule_refs': sorted({ref for line in lines for ref in (line.rule_refs or [])})})
        batch._close('drafted')
        return order

    def _close(self, status):
        self._close_question()
        for line in self.line_ids:
            line._close_question()
        (self.question_id | self.line_ids.question_id)._set({'answer': False})
        self._set({'raw_text': False, 'status': status})
        self.line_ids._set({'masked_item': False, 'unit_text': False})
        self._event('intake.closed', {'batch_ref': self.public_id, 'text_hash': self.text_hash, 'status': status})

    @api.model
    def _expire_lapsed(self):
        if not self.env.su:
            raise ControlError('role_forbidden', 403)
        for batch in self.search([('status', 'in', ('waiting', 'resolved')), ('expires_at', '<=', now(self.env))], limit=100):
            batch._lock()
            if batch.status in ('waiting', 'resolved'):
                batch._close('expired')

    def action_resolve(self):
        return self._resolve()._form()

    def action_draft(self):
        return self._order_action(self._make_draft())

    def action_partial(self):
        return self._order_action(self._make_draft(partial=True))

    def action_discard(self):
        batch = self._owner()
        batch._lock()
        if batch.status in ('waiting', 'resolved'):
            batch._close('discarded')
        return batch._form()

    def _order_action(self, order):
        return {'type': 'ir.actions.act_window', 'res_model': 'sale.order', 'res_id': order.id,
                'views': [(False, 'form')], 'target': 'current'}

    def _form(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'views': [(False, 'form')], 'target': 'current'}


class IntakeLine(models.Model):
    _name = 'smb.intake.line'
    _inherit = 'smb.control.record'
    _description = '붙여넣은 주문의 한 줄'
    _order = 'position'

    batch_id = fields.Many2one('smb.intake.batch', required=True, readonly=True, check_company=True, ondelete='restrict')
    owner_id = fields.Many2one(related='batch_id.owner_id', store=True)
    position = fields.Integer(required=True, readonly=True, string='줄')
    masked_item = fields.Char(readonly=True, string='입력 품목')
    requested_qty = fields.Integer(required=True, readonly=True, string='입력 수량')
    unit_text = fields.Char(readonly=True, string='입력 단위')
    product_id = fields.Many2one('product.product', readonly=True, check_company=True, ondelete='restrict', string='연결 상품')
    quantity = fields.Char(readonly=True, string='연결 수량')
    rule_refs = fields.Json(readonly=True)
    question_id = fields.Many2one('smb.agent.question', readonly=True, check_company=True, ondelete='set null', string='확인 질문')
    status = fields.Selection([('unresolved', '확인 필요'), ('resolved', '연결 확인')], required=True, readonly=True)

    def _question_lock(self):
        self.batch_id._lock()
        self._lock()

    def _question_waiting(self, question):
        return self.batch_id.status == 'waiting' and self.status != 'resolved' and self.question_id == question

    def _close_question(self):
        question = self.question_id
        if question.state in ('open', 'answered'):
            question._lock()
            if question.state == 'answered' and self.status == 'resolved':
                question._consume(self)
            elif question.state in ('open', 'answered'):
                question._move('withdrawn')


class IntakeWizard(models.TransientModel):
    _name = 'smb.intake.wizard'
    _description = '주문 붙여넣기'

    store_id = fields.Many2one('smb.store', required=True, string='사업장')
    partner_id = fields.Many2one('res.partner', required=True, string='고객')
    text = fields.Text(required=True, string='주문 글')
    request_key = fields.Char(readonly=True, default=lambda self: str(uuid4()))

    def action_open(self):
        self.ensure_one()
        self.check_access('read')
        try:
            batch = self.env['smb.intake.batch']._open_batch(self.store_id, self.partner_id, self.text, self.request_key)
        except ControlError as error:
            messages = {'intake_no_order_lines': '상품 이름과 수량이 있는 줄을 넣으세요.',
                        'intake_text_too_long': '40줄과 2,000자 이내로 넣으세요.'}
            raise UserError(self.env._(messages.get(error.code, '이 사업장과 고객의 주문을 등록할 권한을 확인하세요.'))) from error
        self.unlink()
        return batch._form()
