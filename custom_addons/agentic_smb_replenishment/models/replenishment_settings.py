from uuid import uuid4

from odoo import api, fields, models
from odoo.exceptions import UserError

from odoo.addons.agentic_smb.api.records import ControlError, LIMITS, atomic, lookup, money, now, remember, role

from .replenishment import CUSTOMER, DEFAULT_DEADLINE_HOURS, MAX_UNIT_PRICE, quantity

MANAGER = 'agentic_smb_replenishment.group_replenishment_manager'
POLICIES = {'deadline': 'replenishment.deadline_hours', 'overshoot': 'replenishment.overshoot_percent',
            'approval': 'purchase.approval_threshold'}


def owner_required(record):
    if not record.env['smb.role.assignment']._has_function(record.env.user, record.company_id, 'R1', store=record.store_id):
        raise ControlError('replenishment_owner_required', 403)


def change_reason(reason):
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 256:
        raise ControlError('replenishment_change_reason_required', 422)
    return reason.strip()


class EnvironmentSettings(models.Model):
    _inherit = 'smb.replenishment.environment'

    terms_revision = fields.Integer(default=1, readonly=True, string='거래 조건 개정')
    settings_price = fields.Float(related='supplierinfo_id.price', string='구매 단위 가격 (원)')
    settings_uom_id = fields.Many2one(related='supplierinfo_id.uom_id', string='구매 단위')
    settings_deadline = fields.Integer(compute='_compute_policy', string='기한 (시간)')
    settings_overshoot = fields.Integer(compute='_compute_policy', string='구매 단위 추가 허용 (%)')
    settings_approval = fields.Char(compute='_compute_policy', string='자동 승인 범위')

    def _compute_policy(self):
        for rec in self:
            if rec.mode != CUSTOMER:
                rec.settings_deadline, rec.settings_overshoot, rec.settings_approval = 0, 0, False
                continue
            values = rec._policy_values()
            rec.settings_deadline = rec._deadline_hours()
            rec.settings_overshoot = values['overshoot']['value']
            approved = values['approval']['value']
            if approved:
                scope = '발주 한 건' if approved['scope'] == 'per_order' else '하루 합계'
                rec.settings_approval = f"{scope} {approved['limit_minor']:,}원 이하"
            else:
                rec.settings_approval = '모든 발주에 승인 필요'

    def _policy_values(self):
        service = self.env['smb.rule.service']
        return {key: service.value(self.store_id, name, scope_ref=self.public_id) for key, name in POLICIES.items()}

    @atomic
    def _change_terms(self, price, unit, minimum, reason, key):
        role(self.env, MANAGER)
        rec = self._validate(mode=CUSTOMER)
        owner_required(rec)
        rec._lock()
        reason = change_reason(reason)
        price = money(price)
        unit.ensure_one()
        unit.check_access('read')
        if price > MAX_UNIT_PRICE or type(minimum) is not int or not 0 <= minimum <= LIMITS['replenishment.max_quantity']:
            raise ControlError('supplier_terms_invalid', 422)
        route = 'replenishment.terms:' + rec.public_id
        cached, kh, rh = lookup(self.env, route, key, [price, unit.id, minimum, reason])
        if cached:
            return rec
        seller = rec._ensure_supplier_terms()
        changes = {'price': price, 'uom_id': unit.id, 'min_qty': minimum}
        before = {'price': seller.price, 'uom_id': seller.uom_id.id, 'min_qty': seller.min_qty}
        shared = self.sudo().search_count([('supplierinfo_id', '=', seller.id), ('id', '!=', rec.id)], limit=1)
        if shared:
            seller = seller.sudo().copy(changes)
        else:
            seller.sudo().write(changes)
        rec._set_settings({'supplierinfo_id': seller.id, 'terms_revision': rec.terms_revision + 1, 'unit_price_minor': str(price)})
        rec._frozen_terms(now(self.env))
        rec._event('replenishment.terms_changed', {'environment_ref': rec.public_id, 'before': before, 'after': changes,
                                                    'reason': reason, 'revision': rec.terms_revision})
        remember(self.env, rec.store_id, route, kh, rh, {'environment_ref': rec.public_id})
        return rec

    @atomic
    def _change_policy(self, mode, value, reason, key):
        role(self.env, MANAGER)
        rec = self._validate(mode=CUSTOMER)
        rec._lock()
        if mode not in POLICIES:
            raise ControlError('replenishment_policy_invalid', 422)
        if mode == 'approval':
            owner_required(rec)
        rule = self.env['smb.rule.value']._propose(rec.store_id, {'value_key': POLICIES[mode], 'value_data': value,
            'scope_ref': rec.public_id}, key, reason=change_reason(reason))
        proof = rule._confirmation_proof(rule._current()) if rule._requires_owner() else None
        rule._confirm(proof=proof)
        return rec

    @atomic
    def _replace_supplier(self, supplier, price, unit, minimum, reason, key):
        role(self.env, MANAGER)
        rec = self._scope(active=True)
        owner_required(rec)
        supplier.ensure_one()
        supplier.check_access('read')
        if not supplier.active or (supplier.company_id and supplier.company_id != rec.company_id) or supplier.supplier_rank < 1:
            raise ControlError('supplier_terms_unavailable', 422)
        line = self.env['smb.replenishment.monitor.line'].search([('environment_id', '=', rec.id)], limit=1)
        if line:
            line.monitor_id._lock()
        rec._lock()
        reason = change_reason(reason)
        route = 'replenishment.replace_supplier:' + rec.public_id
        cached, kh, rh = lookup(self.env, route, key, [supplier.id, price, unit.id, minimum, reason])
        if cached:
            return self.search([('public_id', '=', cached.response_payload['environment_ref'])], limit=1)._scope()
        rec._validate(mode=CUSTOMER)
        if supplier == rec.supplier_id or self.env['smb.replenishment.task'].search_count(
                [('environment_id', '=', rec.id), ('status', 'in', ['active', 'waiting'])]):
            raise ControlError('environment_has_active_goal')
        deadline = rec._deadline_hours()
        rec._set({'active': False})
        new = self._make(rec.store_id, {'name': rec.name, 'warehouse_id': rec.warehouse_id.id, 'product_id': rec.product_id.id,
            'supplier_id': supplier.id, 'owner_id': rec.owner_id.id, 'unit_price_minor': str(money(price)), 'mode': CUSTOMER,
            'approval_required': rec.approval_required, 'deadline_hours': deadline})
        new._change_terms(price, unit, minimum, reason, key + ':terms')
        if line:
            line._set({'environment_id': new.id, 'current_task_id': False, 'held_reason': False, 'observed': False})
            line.monitor_id._set({'policy_revision': line.monitor_id.policy_revision + 1})
        new._event('replenishment.supplier_replaced', {'previous_ref': rec.public_id, 'environment_ref': new.public_id, 'reason': reason})
        remember(self.env, rec.store_id, route, kh, rh, {'environment_ref': new.public_id})
        return new

    def action_settings_change(self):
        rec = self._validate(mode=CUSTOMER)
        role(self.env, MANAGER)
        operation = self.env.context.get('default_operation', 'deadline')
        return {'type': 'ir.actions.act_window', 'res_model': 'smb.replenishment.settings.change', 'views': [(False, 'form')],
            'target': 'new', 'context': {'default_environment_id': rec.id, 'default_operation': operation}}


class MonitorSettings(models.Model):
    _inherit = 'smb.replenishment.monitor'

    @atomic
    def _change_monitor(self, interval, max_tasks):
        monitor = self._manager_scope()
        monitor._lock()
        for value, key in ((interval, 'monitor.interval_seconds'), (max_tasks, 'monitor.max_tasks')):
            bounds = LIMITS[key]
            if type(value) is not int or not bounds['min'] <= value <= bounds['max']:
                raise ControlError('monitor_policy_invalid', 422)
        if (monitor.interval_seconds, monitor.max_tasks) != (interval, max_tasks):
            monitor._set({'interval_seconds': interval, 'max_tasks': max_tasks, 'policy_revision': monitor.policy_revision + 1})
            monitor._event('replenishment.monitor_policy_changed', {'monitor_ref': monitor.public_id, 'policy_revision': monitor.policy_revision})
        return monitor


class MonitorLineSettings(models.Model):
    _inherit = 'smb.replenishment.monitor.line'

    @atomic
    def _change_line(self, reorder_point, target_qty, budget):
        line = self._scope(active=True)
        monitor = line.monitor_id._manager_scope()
        monitor._lock()
        line._lock()
        if quantity(reorder_point, zero=True) > quantity(target_qty) or money(budget) > LIMITS['replenishment.max_budget_minor']:
            raise ControlError('monitor_policy_invalid', 422)
        if budget != line.budget_minor:
            owner_required(line)
        if (line.reorder_point, line.target_qty, line.budget_minor) != (reorder_point, target_qty, budget):
            line._set({'reorder_point': reorder_point, 'target_qty': target_qty, 'budget_minor': budget})
            monitor._set({'policy_revision': monitor.policy_revision + 1})
            line._event('replenishment.line_policy_changed', {'line_ref': line.public_id, 'policy_revision': monitor.policy_revision})
        return line


class RegistrationWizard(models.TransientModel):
    _name = 'smb.replenishment.register.wizard'
    _description = '재고 보충 설정 추가'

    name = fields.Char(required=True, string='설정 이름')
    store_id = fields.Many2one('smb.store', required=True, string='사업장')
    warehouse_id = fields.Many2one('stock.warehouse', required=True, string='창고')
    product_id = fields.Many2one('product.product', required=True, string='상품')
    supplier_id = fields.Many2one('res.partner', required=True, string='공급자')
    unit_id = fields.Many2one('uom.uom', required=True, string='구매 단위')
    price = fields.Char(required=True, string='구매 단위 가격 (원)')
    minimum = fields.Integer(string='공급자 최소 수량')
    reorder_point = fields.Char(required=True, string='보충 시작 재고')
    target = fields.Char(required=True, string='목표 재고')
    budget = fields.Char(required=True, string='업무별 한도 (원)')
    interval = fields.Integer(default=60, required=True, string='확인 간격 (초)')
    max_tasks = fields.Integer(default=1, required=True, string='진행 목표 수')
    worker_id = fields.Many2one('res.users', required=True, string='재고 보충 실행 계정')
    request_key = fields.Char(default=lambda self: str(uuid4()), readonly=True)
    company_id = fields.Many2one(related='store_id.company_id')

    @atomic
    def action_register(self):
        self.ensure_one()
        self.check_access('read')
        role(self.env, MANAGER)
        owner_required(self)
        for record in (self.warehouse_id, self.product_id, self.supplier_id, self.unit_id):
            record.check_access('read')
        environment, _new = self.env['smb.replenishment.environment']._register_customer(
            self.store_id, warehouse_code=self.warehouse_id.code, product_code=self.product_id.default_code,
            supplier_name=self.supplier_id.name, supplier_email=None, unit_price_minor=self.price,
            name=self.name, deadline_hours=DEFAULT_DEADLINE_HOURS)
        if (environment.warehouse_id, environment.product_id, environment.supplier_id) != (
                self.warehouse_id, self.product_id, self.supplier_id):
            raise UserError(self.env._('선택한 창고, 상품, 공급자가 등록된 조건과 다릅니다.'))
        environment._change_terms(self.price, self.unit_id, self.minimum, '첫 재고 보충 설정', self.request_key)
        self.env['smb.replenishment.monitor']._register_customer_monitor(
            environment, name=self.name, reorder_point=self.reorder_point, target_qty=self.target, budget_minor=self.budget,
            interval_seconds=self.interval, max_tasks=self.max_tasks, worker=self.worker_id)
        return settings_form(environment)

class ChangeSettingsWizard(models.TransientModel):
    _name = 'smb.replenishment.settings.change'
    _description = '재고 보충 설정 변경'

    environment_id = fields.Many2one('smb.replenishment.environment', required=True, readonly=True, ondelete='cascade')
    operation = fields.Selection([('terms', '거래 조건'), ('supplier', '공급자 교체'), ('deadline', '기한'),
                                  ('overshoot', '추가 수량'), ('approval', '자동 승인'), ('monitor', '감시 설정')],
                                  required=True, default='deadline', string='바꿀 설정')
    supplier_id = fields.Many2one('res.partner', string='새 공급자')
    unit_id = fields.Many2one('uom.uom', string='구매 단위')
    price = fields.Char(string='구매 단위 가격 (원)')
    minimum = fields.Integer(string='공급자 최소 수량')
    value = fields.Integer(string='새 설정 값')
    scope = fields.Selection([('per_order', '발주 한 건'), ('per_day', '하루 합계')], string='자동 승인 범위')
    reorder_point = fields.Char(string='보충 시작 재고')
    target = fields.Char(string='목표 재고')
    budget = fields.Char(string='업무별 한도 (원)')
    interval = fields.Integer(string='확인 간격 (초)')
    max_tasks = fields.Integer(string='진행 목표 수')
    reason = fields.Char(string='바꾸는 이유', required=True)
    request_key = fields.Char(default=lambda self: str(uuid4()), readonly=True)

    @api.onchange('environment_id', 'operation')
    def _fill_current_values(self):
        rec = self.environment_id
        if not rec:
            return
        if self.operation in ('terms', 'supplier'):
            seller = rec.supplierinfo_id
            self.price = str(int(seller.price)) if seller else rec.unit_price_minor
            self.unit_id = seller.uom_id or rec.product_id.uom_id
            self.minimum = int(seller.min_qty or 0)
        elif self.operation == 'monitor':
            line = self.env['smb.replenishment.monitor.line'].search([('environment_id', '=', rec.id)], limit=1)
            if line:
                self.reorder_point, self.target, self.budget = line.reorder_point, line.target_qty, line.budget_minor
                self.interval, self.max_tasks = line.monitor_id.interval_seconds, line.monitor_id.max_tasks
        elif self.operation in POLICIES:
            values = rec._policy_values()
            if self.operation == 'approval':
                policy = values['approval']['value'] or {}
                self.value = policy.get('limit_minor', 0)
                self.scope = policy.get('scope', 'per_order')
            else:
                self.value = rec._deadline_hours() if self.operation == 'deadline' else values[self.operation]['value']

    @atomic
    def action_confirm(self):
        self.ensure_one()
        self.check_access('read')
        rec = self.environment_id._scope(active=True)
        if self.operation == 'terms':
            rec._change_terms(self.price, self.unit_id, self.minimum, self.reason, self.request_key)
        elif self.operation == 'supplier':
            rec = rec._replace_supplier(self.supplier_id, self.price, self.unit_id, self.minimum, self.reason, self.request_key)
        elif self.operation == 'monitor':
            change_reason(self.reason)
            line = self.env['smb.replenishment.monitor.line'].search([('environment_id', '=', rec.id)], limit=1)
            if not line:
                raise UserError(self.env._('이 상품을 확인하는 감시 설정을 먼저 만드세요.'))
            line._change_line(self.reorder_point, self.target, self.budget)
            line.monitor_id._change_monitor(self.interval, self.max_tasks)
        else:
            value = self.value
            if self.operation == 'approval':
                value = {'scope': self.scope, 'limit_minor': self.value} if self.value else None
            rec._change_policy(self.operation, value, self.reason, self.request_key)
        return settings_form(rec)


def settings_form(record):
    return {'type': 'ir.actions.act_window', 'res_model': record._name, 'res_id': record.id,
            'views': [(False, 'form')], 'target': 'current'}
