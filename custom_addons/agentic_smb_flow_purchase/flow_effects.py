from contextvars import ContextVar
from datetime import timezone
from decimal import Decimal

from odoo import Command, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.agentic_smb.api.records import ControlError, decision_amount_within, digest, now
from odoo.addons.agentic_smb.api.registries import local_date
from odoo.addons.agentic_smb_flow.models.flow_handlers import planned_lines, register_effect

_DRAFTING = ContextVar('store_os_flow_purchase_draft', default=None)
_CONFIRMING = ContextVar('store_os_flow_purchase_confirmation', default=None)
_MODE = 'agentic_smb_flow_purchase'
_LINKS = {'flow_run_id', 'flow_source_step'}
_CONFIRMED = ('purchase', 'done', 'to approve')
_LINE_TERMS = {'order_id', 'product_id', 'product_qty', 'uom_id', 'price_unit', 'tax_ids', 'discount'}
_ORDER_TERMS = {'partner_id', 'currency_id', 'company_id', 'order_line', 'dest_address_id', 'picking_type_id', 'fiscal_position_id'}


def _whole(value):
    amount = Decimal(str(value))
    if not amount.is_finite() or amount < 0 or amount != amount.to_integral_value():
        raise ControlError('flow_purchase_amount_invalid', 422)
    return int(amount)


def _purchase_terms(order):
    return {'order_id': order.id, 'partner_id': order.partner_id.id, 'company_id': order.company_id.id,
            'currency_id': order.currency_id.id, 'amount_minor': _whole(order.amount_total),
            'destinations': {key: order[key].id for key in ('picking_type_id', 'dest_address_id', 'fiscal_position_id') if key in order._fields},
            'lines': [[line.product_id.id, str(line.product_qty), line.uom_id.id, str(line.price_unit), sorted(line.tax_ids.ids),
                       str(line.discount if 'discount' in line._fields else 0)] for line in order.order_line if not line.display_type]}


def _order_values(run, step, document):
    return {'partner_id': document['partner_id'], 'company_id': run.company_id.id,
            'currency_id': run.company_id.currency_id.id, 'flow_run_id': run.id, 'flow_source_step': step['id'],
            **({'picking_type_id': document['picking_type_id']} if 'picking_type_id' in document else {}),
            'order_line': [Command.create({'product_id': line['product_id'], 'name': line['name'], 'product_qty': line['qty'],
                'uom_id': line['uom_id'], 'price_unit': line['price_minor']}) for line in document['lines']]}


def preview_draft(env, run, step):
    documents = planned_lines(env, run, step, purchase=True)
    for document in documents:
        draft = env['purchase.order'].new(_order_values(run, step, document))
        draft.order_line._compute_tax_id()
        document['amount_minor'] = _whole(draft.amount_total)
    return {'purchase_orders': documents, 'amount_minor': sum(row['amount_minor'] for row in documents)}


def create_drafts(env, run, step):
    orders = env['purchase.order'].with_context(mail_create_nosubscribe=True, mail_notify_force_send=False, tracking_disable=True)
    drafts = []
    creation = _DRAFTING.set((run.id, step['id']))
    try:
        for document in planned_lines(env, run, step, purchase=True):
            order = orders.create(_order_values(run, step, document))
            if order.state != 'draft':
                raise ControlError('flow_purchase_draft_required')
            terms = _purchase_terms(order)
            drafts.append({**document, 'order_id': order.id, 'amount_minor': terms['amount_minor'], 'terms_hash': digest(terms)})
    finally:
        _DRAFTING.reset(creation)
    return {'purchase_orders': drafts, 'amount_minor': sum(row['amount_minor'] for row in drafts)}


def preview_confirmation(env, run, step):
    source = (run.facts or {}).get(step['config']['source']) or {}
    orders = source.get('purchase_orders')
    if not orders:
        raise ControlError('flow_purchase_draft_required')
    return {'orders': len(orders), 'amount_minor': sum(order['amount_minor'] for order in orders), 'will_confirm': False}


def confirm_orders(env, run, step):
    source = step['config']['source']
    prepared = (run.facts.get(source) or {}).get('purchase_orders') or []
    ids = {order['order_id'] for order in prepared}
    if not ids:
        raise ControlError('flow_purchase_draft_required')
    decisions = env['smb.flow.decision'].search([('run_id', '=', run.id), ('status', 'in', ('approved', 'auto_approved'))], order='id desc')
    accepted = decisions.filtered(lambda record: ids == {order['order_id'] for order in record.documents or []})[:1]
    if not accepted:
        raise ControlError('flow_purchase_decision_required', 403)
    accepted._lock()
    at = now(env)
    if accepted.expires_at <= at or accepted.status not in ('approved', 'auto_approved'):
        raise ControlError('approval_expired')
    basis = accepted.basis
    if basis['scope'] == 'per_day' and basis['day'] != local_date(at.replace(tzinfo=timezone.utc), run.store_id.timezone).isoformat():
        raise ControlError('flow_purchase_day_changed')
    amount = accepted._amount(basis['scope'])
    if (basis['scope'] != step['config']['scope'] or amount > step['config']['amount_minor']
            or not decision_amount_within(basis['scope'], basis['limit_minor'], amount, basis['previous_day_minor'])):
        raise ControlError('flow_purchase_decision_limit', 403)
    orders = env['purchase.order'].browse(sorted(ids)).exists()
    if set(orders.ids) != ids or any(order.flow_run_id.id != run.id or order.flow_source_step != source or order.state != 'draft' for order in orders):
        raise ControlError('flow_purchase_draft_changed')
    orders.lock_for_update()
    orders.order_line.lock_for_update()
    frozen = {row['order_id']: row['terms_hash'] for row in accepted.documents}
    if any(digest(_purchase_terms(order)) != frozen[order.id] for order in orders):
        raise ControlError('flow_purchase_draft_changed')
    proof = _CONFIRMING.set((run.id, frozen))
    try:
        orders.with_context(mail_create_nosubscribe=True, mail_notify_force_send=False, tracking_disable=True).button_confirm()
        if any(order.state != 'purchase' or order.invoice_ids or digest(_purchase_terms(order)) != frozen[order.id] for order in orders):
            raise ControlError('flow_purchase_confirmation_refused')
    finally:
        _CONFIRMING.reset(proof)
    accepted._move('executed')
    return {'order_ids': orders.ids, 'decision_ref': accepted.public_id, 'amount_minor': accepted.amount_minor}


register_effect('purchase_order', _MODE, preview_draft, create_drafts)
register_effect('purchase_confirm', _MODE, preview_confirmation, confirm_orders)


class GuardedPurchase(models.Model):
    _inherit = 'purchase.order'

    flow_run_id = fields.Many2one('smb.flow.run', readonly=True, ondelete='restrict', copy=False, check_company=True)
    flow_source_step = fields.Char(readonly=True, copy=False)

    def _require_flow_decision(self):
        proof = _CONFIRMING.get()
        for order in self.sudo().filtered('flow_run_id'):
            if not proof or order.flow_run_id.id != proof[0] or proof[1].get(order.id) != digest(_purchase_terms(order)):
                raise UserError(self.env._('업무 흐름 결정에서 승인한 발주만 확정할 수 있습니다.'))

    @api.model_create_multi
    def create(self, vals_list):
        for values in vals_list:
            if _LINKS & values.keys() and (_DRAFTING.get() != (values.get('flow_run_id'), values.get('flow_source_step'))
                                          or values.get('state', 'draft') != 'draft'):
                raise UserError(self.env._('업무 흐름에서만 발주 초안을 연결할 수 있습니다.'))
        orders = super().create(vals_list)
        if any(order.flow_run_id for order in orders) and not _DRAFTING.get():
            raise UserError(self.env._('업무 흐름에서만 발주 초안을 연결할 수 있습니다.'))
        return orders

    def write(self, values):
        if _LINKS & values.keys():
            raise UserError(self.env._('기존 발주의 업무 흐름 연결을 바꿀 수 없습니다.'))
        if values.get('state') in _CONFIRMED:
            self._require_flow_decision()
        if _ORDER_TERMS & values.keys() and any(order.flow_run_id and order.state in _CONFIRMED for order in self.sudo()):
            raise UserError(self.env._('확정한 업무 흐름 발주의 조건을 바꿀 수 없습니다.'))
        return super().write(values)

    def button_confirm(self):
        self._require_flow_decision()
        return super().button_confirm()

    def button_approve(self, force=False):
        self._require_flow_decision()
        return super().button_approve(force=force)


class GuardedPurchaseLine(models.Model):
    _inherit = 'purchase.order.line'

    def _protect_flow_terms(self, orders):
        if any(order.flow_run_id and order.state in _CONFIRMED for order in orders.sudo()):
            raise UserError(self.env._('확정한 업무 흐름 발주의 줄을 바꿀 수 없습니다.'))

    @api.model_create_multi
    def create(self, vals_list):
        self._protect_flow_terms(self.env['purchase.order'].browse([values['order_id'] for values in vals_list if values.get('order_id')]))
        return super().create(vals_list)

    def write(self, values):
        if _LINE_TERMS & values.keys():
            self._protect_flow_terms(self.order_id | self.env['purchase.order'].browse(values.get('order_id', ())))
        return super().write(values)

    def unlink(self):
        self._protect_flow_terms(self.order_id)
        return super().unlink()
