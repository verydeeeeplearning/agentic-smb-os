from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

from odoo import api, fields, models

from odoo.addons.agentic_smb.api import decision_protocol as protocol
from odoo.addons.agentic_smb.api.profiles import MODEL_PROFILE as I4_PROFILE
from odoo.addons.agentic_smb.api.records import ControlError, atomic, digest, identifier, iso, lookup, money, now, remember, role
from odoo.addons.agentic_smb.api.registries import require_pack
from odoo.addons.agentic_smb.api.records import LIMITS

from .. import approval_states
from ..decision_protocol import REPLENISHMENT_KEYS, REPLENISHMENT_TOOL
from ..replenishment_terms import check_order, order_range, terms_hash

PROFILE = dict(I4_PROFILE, version='replenishment-luna-1', prompt_version='virtual-replenishment@1',
               tool_registry_version='replenishment-readonly@1')
PACK_ID = 'inventory.replenishment'
BOUNDARY = {'mode': 'virtual_erp', 'native_purchase_and_stock': True, 'external_supplier_contacted': False,
            'real_payment': False, 'physical_receipt_verified': False}
VIRTUAL, CUSTOMER = 'virtual_erp', 'customer_erp'
MAX_UNIT_PRICE = LIMITS['replenishment.max_unit_price_minor']
VIRTUAL_DEADLINE_HOURS = 2
APPROVAL_WINDOW_HOURS = LIMITS['approval.window_hours']
WAIT_RECHECK_SECONDS = 30  # how long after an effect a waiting goal looks at its receipts again
DEFAULT_DEADLINE_HOURS = LIMITS['replenishment.deadline_hours']['default']
MAX_DEADLINE_HOURS = LIMITS['replenishment.deadline_hours']['max']

# One rule is one question about an environment (`s` holds the record and its company, warehouse, product and supplier).
# A mode lists the rules it applies and the code that refuses it, so a new rule or mode changes this table only.
RULES = {
    'not_default_company': lambda s: s.company != s.env.ref('base.main_company'),
    'warehouse_in_company': lambda s: s.warehouse.company_id == s.company,
    'master_in_company': lambda s: s.product.company_id == s.company and s.supplier.company_id == s.company,
    'master_in_company_or_shared': lambda s: s.product.company_id <= s.company and s.supplier.company_id <= s.company,
    'supplier_without_email': lambda s: not s.supplier.email,
    'storable': lambda s: s.product.is_storable,
    'untracked': lambda s: not s.product.tracking,
    'piece_unit': lambda s: s.product.uom_id == s.env.ref('uom.product_uom_unit'),
    'one_step_receipt': lambda s: s.warehouse.reception_steps == 'one_step',
    'backorder_always': lambda s: s.warehouse.in_type_id.create_backorder == 'always',
    'periodic_valuation': lambda s: s.product.categ_id.property_valuation == 'periodic',
    'won': lambda s: s.company.currency_id.name == 'KRW',
    'approval_off': lambda s: not s.record.approval_required,
    'approval_on': lambda s: s.record.approval_required,
    'deadline_over_approval': lambda s: APPROVAL_WINDOW_HOURS < s.record.deadline_hours <= MAX_DEADLINE_HOURS,
}
COMMON_RULES = ('warehouse_in_company', 'storable', 'untracked', 'piece_unit', 'one_step_receipt', 'won')
# Only an Agent that validates receipts itself needs these two: a backorder question or an accounting entry would stop it. Where
# employees receive the goods (D19) Odoo asks them, so the customer mode does not require either.
AGENT_RECEIPT_RULES = ('backorder_always', 'periodic_valuation')
# What differs between the two modes besides the rules:
#   actions: what a model decision may choose; `receive` is the Agent validating a receipt after an arrival fact.
#   negative_stock: `refuse` stops at stock below zero; `zero_with_warning` reads it as 0 and says so in the facts (D22).
#   wait_reason: the reason of a goal that waits, while nothing and while part of the goods has been received.
#   waiting_for: what the effect of a wait names.
#   open_receipts: the quantity still outstanding is at most what the open receipts of the purchase still expect, because
#     employees may close a receipt without a backorder.
#   deadline_hours: fixed for the mode, or None when the environment carries its own. min_deadline_hours: a goal must end later.
MODES = {
    VIRTUAL: {'rules': COMMON_RULES + AGENT_RECEIPT_RULES + ('not_default_company', 'master_in_company', 'supplier_without_email', 'approval_off'),
              'refusal': 'dedicated_virtual_environment_required', 'price_refusal': 'virtual_unit_price_limit',
              'boundary': BOUNDARY, 'profile': PROFILE,
              'actions': ('order', 'receive', 'wait', 'complete', 'fail'), 'negative_stock': 'refuse',
              'wait_reason': {'none': 'delivery_pending', 'partial': 'delivery_pending'}, 'waiting_for': 'virtual_delivery_fact',
              'open_receipts': False, 'deadline_hours': VIRTUAL_DEADLINE_HOURS, 'min_deadline_hours': 0},
    CUSTOMER: {'rules': COMMON_RULES + ('master_in_company_or_shared', 'approval_on', 'deadline_over_approval'),
               'refusal': 'customer_environment_scope_required', 'price_refusal': 'customer_unit_price_limit',
               'boundary': dict(BOUNDARY, mode=CUSTOMER),
               'profile': dict(PROFILE, prompt_version='customer-replenishment@3'),
               'actions': ('order', 'wait', 'complete', 'fail'), 'negative_stock': 'zero_with_warning',
               'wait_reason': {'none': 'receipt_pending', 'partial': 'partial_receipt'}, 'waiting_for': 'staff_receipt',
               'open_receipts': True, 'deadline_hours': None, 'min_deadline_hours': APPROVAL_WINDOW_HOURS},
}


def quantity(value, zero=False):
    number = money(value, zero=zero)
    if number > LIMITS['replenishment.max_quantity']:
        raise ControlError('quantity_limit', 422)
    return number


def valid_text(value, limit=LIMITS['text.max_chars']):
    return isinstance(value, str) and 1 <= len(value.strip()) <= limit


def valid_email(value):
    return isinstance(value, str) and 3 <= len(value) <= LIMITS['email.max_chars'] and '@' in value and not any(ch.isspace() for ch in value)


def is_whole(value):
    return abs(value - round(value)) <= 0.000001


def whole(value):
    if value < 0 or not is_whole(value):
        raise ControlError('integer_stock_required')
    return int(round(value))


def read_stock(product, mode):
    """Whole pieces on hand, free and incoming of a product in the warehouse of its context.

    Stock that is not a whole number is always refused. Stock below zero is refused in a mode that says `refuse`; a mode that says
    `zero_with_warning` reads it as 0 and names it in `warnings`, because a shop may sell goods before it books them in (D22)."""
    product.invalidate_recordset(['qty_available', 'free_qty', 'incoming_qty'])
    zero_below = MODES[mode]['negative_stock'] == 'zero_with_warning'
    warnings, counts = [], {}
    for key, value in (('onhand', product.qty_available), ('free', product.free_qty)):
        if zero_below and value < 0 and is_whole(value):
            counts[key] = 0
            warnings.append('negative_' + key)
        else:
            counts[key] = whole(value)
    counts['incoming'] = whole(product.incoming_qty)
    return dict(counts, warnings=warnings) if warnings else counts


class ReplenishmentEnvironment(models.Model):
    _name = 'smb.replenishment.environment'
    _inherit = 'smb.control.record'
    _description = 'Protected company, warehouse, product and supplier binding of a virtual or customer environment'
    _rec_name = 'name'

    name = fields.Char(required=True, readonly=True, string='환경 이름')
    warehouse_id = fields.Many2one('stock.warehouse', required=True, readonly=True, check_company=True, ondelete='restrict')
    product_id = fields.Many2one('product.product', required=True, readonly=True, check_company=True, ondelete='restrict')
    supplier_id = fields.Many2one('res.partner', required=True, readonly=True, check_company=True, ondelete='restrict')
    supplierinfo_id = fields.Many2one('product.supplierinfo', readonly=True, check_company=True, ondelete='restrict')
    owner_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    unit_price_minor = fields.Char(required=True, readonly=True, default='1000')
    mode = fields.Selection([(VIRTUAL, '가상 회사의 실제 Odoo 문서'), (CUSTOMER, '고객 회사의 실제 Odoo 문서')],
                            required=True, readonly=True, default=VIRTUAL)
    approval_required = fields.Boolean(readonly=True, default=False, string='발주 전 점주 승인')
    deadline_hours = fields.Integer(readonly=True, default=0, string='고객 업무 기한(시간)')
    active = fields.Boolean(readonly=True, default=True, string='사용 중')
    task_ids = fields.One2many('smb.replenishment.task', 'environment_id', readonly=True)
    _active_product_binding_unique = models.UniqueIndex(
        '(warehouse_id, product_id) WHERE active', 'This product already has an active replenishment binding in the warehouse.')

    def _validate(self, mode=None):
        """Return the environment when its mode's rules hold. `mode` names the only mode the caller supports."""
        record = self._scope(active=True)
        if not record.active:
            raise ControlError('environment_archived')
        if mode and record.mode != mode:
            raise ControlError(MODES[mode]['refusal'], 403)
        spec, company = MODES[record.mode], record.company_id
        scope = SimpleNamespace(env=self.env, record=record, company=company,
            warehouse=record.warehouse_id.sudo().with_company(company),
            product=record.product_id.sudo().with_company(company), supplier=record.supplier_id.sudo())
        if not all(RULES[name](scope) for name in spec['rules']):
            raise ControlError(spec['refusal'], 403)
        if money(record.unit_price_minor) > MAX_UNIT_PRICE:
            raise ControlError(spec['price_refusal'], 422)
        return record

    def _spec(self):
        """The row of `MODES` that rules this environment."""
        return MODES[self.sudo().mode]

    def _boundary(self):
        return dict(self._spec()['boundary'])

    def _profile(self):
        return self._spec()['profile']

    def _deadline_hours(self):
        """How many hours a goal of this environment has: the mode fixes it, or the environment was registered with its own."""
        fallback = self._spec()['deadline_hours'] or self.sudo().deadline_hours
        if self.mode != CUSTOMER:
            return fallback
        rule = self.env['smb.rule.service'].value(self.store_id, 'replenishment.deadline_hours', scope_ref=self.public_id)
        return rule['value'] if rule['rule_ref'] else fallback

    def _ensure_supplier_terms(self):
        self.ensure_one()
        if self.mode != CUSTOMER or self.supplierinfo_id:
            return self.supplierinfo_id
        if self.env['stock.warehouse.orderpoint'].sudo().search_count([
            ('product_id', '=', self.product_id.id), ('warehouse_id', '=', self.warehouse_id.id), ('trigger', '=', 'auto')], limit=1):
            raise ControlError('automatic_orderpoint_conflict')
        seller = self.env['product.supplierinfo'].sudo().with_company(self.company_id)
        values = {'partner_id': self.supplier_id.id, 'company_id': self.company_id.id,
                  'product_id': self.product_id.id, 'product_tmpl_id': self.product_id.product_tmpl_id.id,
                  'currency_id': self.company_id.currency_id.id, 'uom_id': self.product_id.uom_id.id,
                  'min_qty': 0, 'price': int(self.unit_price_minor)}
        row = seller.search([(k, '=', v) for k, v in values.items()] + [('date_start', '=', False), ('date_end', '=', False)], limit=1)
        row = row or seller.create(values)
        super(ReplenishmentEnvironment, self)._set({'supplierinfo_id': row.id})
        return row

    def _frozen_terms(self, at):
        self.ensure_one()
        seller = self.supplierinfo_id.sudo()
        if self.mode != CUSTOMER or not seller:
            return {}
        stock_uom, purchase_uom = self.product_id.sudo().uom_id, seller.uom_id
        if (not purchase_uom or not purchase_uom.active or not stock_uom.active
                or seller.company_id != self.company_id or seller.currency_id != self.company_id.currency_id
                or seller.partner_id != self.supplier_id or seller.product_id != self.product_id
                or (seller.date_start and seller.date_start > at.date()) or (seller.date_end and seller.date_end < at.date())):
            raise ControlError('supplier_terms_unavailable', 422)
        service = self.env['smb.rule.service']
        unit = service.convert(self.store_id, '1', purchase_uom, stock_uom, as_of=at)
        factor = whole(float(unit['value']))
        price, minimum = whole(seller.price), whole(seller.min_qty)
        if (factor < 1 or not 0 < price <= MAX_UNIT_PRICE or minimum < 0
                or abs(purchase_uom._compute_quantity(1, stock_uom, round=False) - factor) > 0.000001):
            raise ControlError('supplier_terms_invalid', 422)
        overshoot = service.value(self.store_id, 'replenishment.overshoot_percent', scope_ref=self.public_id, as_of=at)
        approval = service.value(self.store_id, 'purchase.approval_threshold', scope_ref=self.public_id, as_of=at)
        return {'supplierinfo_id': seller.id, 'supplier_ref': seller.partner_id.id, 'currency': 'KRW',
                'stock_uom_ref': stock_uom.id, 'purchase_uom_ref': purchase_uom.id, 'purchase_uom': purchase_uom.name,
                'factor': factor, 'minimum': minimum, 'unit_price_minor': str(price), 'unit_rule_ref': unit['rule_ref'],
                'overshoot_percent': overshoot['value'], 'overshoot_rule_ref': overshoot['rule_ref'],
                'approval': approval, 'frozen_at': iso(at)}

    @atomic
    def _archive_environment(self):
        """Retire an environment so the same warehouse and product can be bound again with other terms."""
        role(self.env, 'manager')
        record = self._scope(active=True)
        if record.owner_id != self.env.user:
            raise ControlError('replenishment_owner_required', 403)
        record._lock()
        if self.env['smb.replenishment.task'].search_count([('environment_id', '=', record.id), ('status', 'in', ['active', 'waiting'])]):
            raise ControlError('environment_has_active_goal')
        if self.env['smb.replenishment.monitor.line'].search_count([('environment_id', '=', record.id)]):
            raise ControlError('environment_bound_to_monitor')
        record._set({'active': False})
        record._event('replenishment.environment_archived', {'environment_ref': record.public_id})
        return record

    def _set(self, values):
        if values != {'active': False}:
            raise ControlError('replenishment_environment_is_immutable')
        return super()._set(values)

    def _set_settings(self, values):
        if not values.keys() <= {'supplierinfo_id', 'terms_revision', 'unit_price_minor'}:
            raise ControlError('replenishment_environment_is_immutable')
        return super()._set(values)

    @api.model
    def _registration_counts(self, store):
        """What a customer store has registered: active customer environments and enabled monitors that watch one.

        The registration reports these and the acceptance check reads them, so both use this one reading."""
        monitors = self.env['smb.replenishment.monitor'].sudo().search_count([
            ('store_id', '=', store.id), ('enabled', '=', True), ('line_ids.environment_id.mode', '=', CUSTOMER)])
        return {'environments': self.sudo().search_count([('store_id', '=', store.id), ('mode', '=', CUSTOMER)]), 'monitors': monitors}

    @atomic
    def _register_customer(self, store, *, warehouse_code, product_code, supplier_name, supplier_email, unit_price_minor, name,
                           deadline_hours=DEFAULT_DEADLINE_HOURS):
        """Bind a warehouse, a product and a supplier of one customer store, or return the binding that is there.

        The caller is a replenishment manager who belongs to the store. The warehouse and the product must exist; the supplier
        is found by its exact name and made, with the email when one is given, only when the store has none. Nothing is sent to
        a supplier. `deadline_hours` is how long a goal has once the monitor starts it; it has to outlast the approval window.
        A binding of the same warehouse and product with other terms is refused and nothing is changed."""
        role(self.env, 'agentic_smb_replenishment.group_replenishment_manager')
        store = store.with_env(self.env)
        store_sudo = store.sudo()
        if not store_sudo.active or self.env.user not in store_sudo.member_ids or store_sudo.company_id not in self.env.companies:
            raise ControlError('store_unavailable', 403)
        texts = (warehouse_code, product_code, supplier_name, name)
        if not all(map(valid_text, texts)) or (supplier_email is not None and not valid_email(supplier_email)):
            raise ControlError('invalid_registration', 422)
        warehouse_code, product_code, supplier_name, name = (text.strip() for text in texts)
        if type(deadline_hours) is not int or not APPROVAL_WINDOW_HOURS < deadline_hours <= MAX_DEADLINE_HOURS:
            raise ControlError('invalid_deadline_hours', 422)
        price = str(money(unit_price_minor))
        company = store.company_id
        shared = ['|', ('company_id', '=', False), ('company_id', '=', company.id)]
        # A code that Odoo made from a company name may end in a blank, so the blanks around both codes are left out of the comparison.
        warehouse = self.env['stock.warehouse'].sudo().search([('company_id', '=', company.id)]).filtered(
            lambda found: (found.code or '').strip() == warehouse_code)
        if not warehouse:
            raise ControlError('warehouse_not_found', 404)
        if len(warehouse) > 1:
            raise ControlError('warehouse_ambiguous', 409)
        products = self.env['product.product'].sudo().search([('default_code', '=', product_code)] + shared)
        if not products:
            raise ControlError('product_not_found', 404)
        if len(products) > 1:
            raise ControlError('product_ambiguous', 409)
        suppliers = self.env['res.partner'].sudo().search([('name', '=', supplier_name), ('supplier_rank', '>', 0)] + shared)
        if len(suppliers) > 1:
            raise ControlError('supplier_ambiguous')
        # Whoever made the binding, in whichever store of the company: a manager of another store cannot see it, and the unique index
        # would still refuse a second one.
        found = self.sudo().search([('warehouse_id', '=', warehouse.id), ('product_id', '=', products.id)])
        if found:
            if (found.store_id, found.mode, found.owner_id, found.unit_price_minor, found.supplier_id.sudo().name, found.deadline_hours) != (
                    store, CUSTOMER, self.env.user, price, supplier_name, deadline_hours):
                raise ControlError('environment_exists_with_other_terms')
            return found.with_env(self.env)._validate(mode=CUSTOMER), False
        supplier = suppliers or self.env['res.partner'].sudo().create({
            'name': supplier_name, 'supplier_rank': 1, 'company_id': company.id, 'email': supplier_email or False})
        environment = self._make(store, {'name': name, 'warehouse_id': warehouse.id, 'product_id': products.id,
            'supplier_id': supplier.id, 'owner_id': self.env.uid, 'unit_price_minor': price, 'mode': CUSTOMER, 'approval_required': True,
            'deadline_hours': deadline_hours})
        environment._validate(mode=CUSTOMER)
        environment._ensure_supplier_terms()
        environment._event('replenishment.environment_registered', {'environment_ref': environment.public_id, 'mode': CUSTOMER})
        return environment, True


class ReplenishmentTask(models.Model):
    _name = 'smb.replenishment.task'
    _inherit = 'smb.control.record'
    _description = 'Virtual stock target backed by native Odoo purchase and stock documents'
    _order = 'id desc'
    _rec_name = 'name'

    name = fields.Char(required=True, readonly=True, string='재고 보충 목표')
    environment_id = fields.Many2one('smb.replenishment.environment', required=True, readonly=True, check_company=True, ondelete='restrict', string='환경')
    environment_mode = fields.Selection(related='environment_id.mode', string='환경 종류')
    owner_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict', string='위임자')
    target_qty = fields.Char(required=True, readonly=True, string='목표 재고')
    policy_started_at = fields.Datetime(readonly=True)
    budget_minor = fields.Char(required=True, readonly=True, string='발주 허용액')
    due_at = fields.Datetime(required=True, readonly=True, string='완료 기한')
    initial_onhand = fields.Char(required=True, readonly=True, string='초기 재고')
    goal_thread_ref = fields.Char(required=True, readonly=True, string='업무 연결 참조')
    status = fields.Selection([('active', '판단 중'), ('waiting', '입고·복구 대기'), ('succeeded', '목표 달성'),
                               ('failed', '목표 미달'), ('cancelled', '중지')], required=True, readonly=True)
    reason = fields.Selection([('delivery_pending', '가상 도착 대기'), ('receipt_pending', '직원 입고 대기'), ('partial_receipt', '부분 입고 · 잔량 대기'),
        ('question_pending', '대표 답변 대기'), ('question_expired', '답변 기한 경과'),
        ('stock_target_verified', '목표 재고 확인 완료'), ('user_cancelled', '사용자가 목표 중지'),
        ('authorization_revoked', '실행 위임 철회'), ('deadline_passed', '완료 기한 경과'),
        ('budget_exhausted', '발주 허용액 부족'), ('replenishment_replan_required', '현재 발주로 목표 달성 불가'),
        ('inference_or_execution_failed', '판단 또는 실행 실패')], readonly=True, string='현재 사유')
    revision = fields.Integer(required=True, readonly=True, default=1)
    authorization_active = fields.Boolean(required=True, readonly=True, default=True, string='위임 유효')
    active_key = fields.Char(readonly=True)
    purchase_id = fields.Many2one('purchase.order', readonly=True, check_company=True, ondelete='restrict', string='발주 문서')
    run_ids = fields.One2many('smb.replenishment.run', 'task_id', readonly=True)
    active_run_id = fields.Many2one('smb.replenishment.run', readonly=True, check_company=True, ondelete='restrict')
    question_id = fields.Many2one('smb.agent.question', readonly=True, check_company=True, ondelete='set null')
    terms = fields.Json(readonly=True)
    terms_hash = fields.Char(readonly=True)
    inference_epoch = fields.Integer(required=True, readonly=True, default=0)
    arrival_ids = fields.One2many('smb.replenishment.arrival', 'task_id', readonly=True)
    last_facts_hash = fields.Char(readonly=True)
    last_basis_hash = fields.Char(readonly=True)  # the facts the Agent last saw without the stock, which a sale changes all the time
    next_action_at = fields.Datetime(readonly=True, string='다음 확인 시각')
    completed_at = fields.Datetime(readonly=True, string='완료 시각')
    completion_evidence = fields.Json(readonly=True, string='목표 달성 근거')
    inference_cost_limit_micro = fields.Integer(readonly=True, required=True, default=LIMITS['inference.goal_cost_limit_micro_usd'])
    onhand_qty = fields.Char(compute='_compute_progress', string='현재 재고')
    free_qty = fields.Char(compute='_compute_progress', string='사용 가능한 재고')
    incoming_qty = fields.Char(compute='_compute_progress', string='예정 입고')
    required_qty = fields.Char(compute='_compute_progress', string='새 발주 필요 수량')
    received_qty = fields.Char(compute='_compute_progress', string='발주에서 받은 수량')

    _active_unique = models.Constraint('UNIQUE(active_key)', 'This virtual environment already has an active replenishment goal.')
    _purchase_unique = models.Constraint('UNIQUE(purchase_id)', 'This purchase is already bound to another goal.')

    def _compute_progress(self):
        for record in self:
            facts = record._facts()
            record.onhand_qty = str(facts['inventory']['onhand'])
            record.free_qty = str(facts['inventory']['free'])
            record.incoming_qty = str(facts['inventory']['incoming'])
            record.required_qty = str(facts['inventory']['new_order_qty'])
            record.received_qty = str(facts['purchase']['received_qty'])

    @atomic
    def _new(self, environment, target_qty, budget_minor, due_at, key):
        require_pack(self.env, PACK_ID)
        environment = environment.with_env(self.env)._validate()
        self.env['smb.job.function']._require(self.env.user, environment.store_id, ('purchasing', 'stock'), 'admit')
        target, budget = quantity(target_qty), money(budget_minor)
        if budget > LIMITS['replenishment.max_budget_minor'] or not isinstance(due_at, datetime) or due_at.tzinfo is not None:
            raise ControlError('invalid_replenishment_goal', 422)
        if environment.owner_id != self.env.user:
            raise ControlError('replenishment_owner_required', 403)
        cached, kh, rh = lookup(self.env, 'replenishment.new', key, [environment.public_id, target_qty, budget_minor, iso(due_at)])
        if cached:
            return self.search([('public_id', '=', cached.response_payload['task_ref'])], limit=1)._scope()
        environment._lock()
        if due_at <= now(self.env):
            raise ControlError('invalid_replenishment_goal', 422)
        window = environment._spec()['min_deadline_hours']
        if window and due_at <= now(self.env) + timedelta(hours=window):
            raise ControlError('customer_deadline_too_short', 422)
        if self.search_count([('active_key', '=', environment.public_id)]):
            raise ControlError('active_replenishment_exists')
        product = environment.product_id.sudo().with_company(environment.company_id).with_context(warehouse_id=environment.warehouse_id.id)
        stock = read_stock(product, environment.mode)
        if stock['incoming']:
            raise ControlError('existing_incoming_not_supported')
        stamp = now(self.env)
        frozen = environment._frozen_terms(stamp)
        task = self._make(environment.store_id, {'name': environment.name + ' · 목표 ' + str(target), 'environment_id': environment.id,
            'owner_id': self.env.uid, 'target_qty': target_qty, 'budget_minor': budget_minor, 'due_at': due_at,
            'initial_onhand': str(stock['onhand']), 'policy_started_at': stamp, 'terms': frozen or False,
            'terms_hash': terms_hash(frozen) if frozen else False,
            'goal_thread_ref': str(uuid4()), 'status': 'active', 'active_key': environment.public_id,
            'next_action_at': now(self.env)})
        task._guard()
        remember(self.env, task.store_id, 'replenishment.new', kh, rh, {'task_ref': task.public_id})
        task._event('replenishment.task_created', {'task_ref': task.public_id, 'goal_thread_ref': task.goal_thread_ref, 'target_qty': target_qty})
        return task

    def _authorized(self):
        if not self.authorization_active:
            return False
        try:
            self.env['smb.job.function']._require(self.owner_id, self.store_id, ('purchasing', 'stock'), 'call')
        except ControlError:
            return False
        return True

    def _guard(self):
        task = self._scope(active=True)
        task.environment_id._validate()
        if not task._authorized():
            raise ControlError('replenishment_authorization_revoked', 403)
        if task.status not in ('active', 'waiting'):
            raise ControlError('replenishment_task_terminal')
        if task.due_at <= now(self.env):
            raise ControlError('replenishment_deadline_passed')
        return task

    def _spec(self):
        return self.environment_id._spec()

    def _set(self, values):
        if {'terms', 'terms_hash'} & values.keys():
            raise ControlError('replenishment_terms_immutable')
        return super()._set(values)

    def _boundary(self):
        return self.environment_id._boundary()

    def _supplier(self):
        """Supplier this goal orders from; a portfolio decision may choose another candidate."""
        if self.terms:
            return self.env['res.partner'].sudo().browse(self.terms['supplier_ref'])
        return self.environment_id.supplier_id.sudo()

    def _unit_price(self):
        return self.terms['unit_price_minor'] if self.terms else self.environment_id.unit_price_minor

    def _purchase_uom(self):
        if self.terms:
            return self.env['uom.uom'].sudo().browse(self.terms['purchase_uom_ref'])
        return self.environment_id.sudo().product_id.uom_id

    def _order_range(self, needed):
        terms = self.terms
        if not terms:
            return None
        if self.terms_hash != terms_hash(terms):
            raise ControlError('replenishment_terms_changed')
        stock = self.environment_id.sudo().product_id.uom_id
        if (stock.id != terms['stock_uom_ref'] or not self._purchase_uom().active
                or abs(self._purchase_uom()._compute_quantity(1, stock, round=False) - terms['factor']) > 0.000001):
            raise ControlError('replenishment_terms_unit_changed')
        code = None
        try:
            minimum, maximum = order_range(needed, terms['factor'], terms['minimum'], terms['overshoot_percent'],
                                           int(self.budget_minor), int(self._unit_price()), maximum_units=LIMITS['replenishment.max_quantity'])
        except ValueError as error:
            code = str(error)
            minimum = maximum = 0
        return {'min': minimum, 'max': maximum, 'purchase_uom': terms['purchase_uom'], 'factor': terms['factor'],
                'purchase_unit_price_minor': terms['unit_price_minor'],
                'minimum_order_cost_minor': str(minimum * int(terms['unit_price_minor'])),
                'rule_ref': terms['unit_rule_ref'], 'error': code}

    def _inventory(self):
        environment = self.environment_id._validate()
        product = environment.product_id.sudo().with_company(self.company_id).with_context(warehouse_id=environment.warehouse_id.id)
        return read_stock(product, environment.mode)

    def _facts(self):
        task = self._scope()
        inventory = task._inventory()
        purchase = task.purchase_id.sudo()
        lines = purchase.order_line.filtered(lambda line: line.product_id == task.environment_id.product_id)
        factor = task.terms['factor'] if task.terms else 1
        ordered = sum(lines.mapped('product_qty')) * factor
        received = sum(lines.mapped('qty_received')) * factor
        outstanding = max(whole(ordered) - whole(received), 0)
        if purchase and purchase.state != 'draft' and task._spec()['open_receipts']:
            # A draft waits for the owner's approval and has no receipt yet; its whole quantity is what the owner may still release.
            outstanding = min(outstanding, task._open_receipt_qty(purchase))
        arrivals = [{'arrival_ref': a.public_id, 'external_ref': a.external_ref, 'quantity': a.quantity,
                     'status': a.status, 'picking_id': a.picking_id.id or None} for a in task.arrival_ids.sorted('id')]
        needed = max(int(task.target_qty) - inventory['free'] - inventory['incoming'], 0)
        order_runs = task.run_ids.filtered(lambda r: r.effect_receipt and r.effect_receipt.get('action') == 'order').sorted('id')
        expected_qty = order_runs[0].effect_receipt['effect']['ordered_qty'] if order_runs else None
        result = {'task_ref': task.public_id, 'environment_ref': task.environment_id.public_id, 'goal_thread_ref': task.goal_thread_ref,
            'product_ref': task.environment_id.product_id.id, 'warehouse_ref': task.environment_id.warehouse_id.id,
            'inventory': dict(inventory, target=int(task.target_qty), shortage=max(int(task.target_qty) - inventory['free'], 0), new_order_qty=needed),
            'purchase': {'id': purchase.id or None, 'name': purchase.name if purchase else None, 'state': purchase.state if purchase else None,
                         'ordered_qty': whole(ordered), 'received_qty': whole(received), 'outstanding_qty': outstanding,
                         'amount_minor': str(round(purchase.amount_total)) if purchase else '0',
                         'terms_match': task._purchase_terms_match(purchase, expected_qty) if purchase else True},
            'arrivals': arrivals,
            'policy': {'authorized': task._authorized(), 'unit_price_minor': task._unit_price(),
                'max_purchase_minor': task.budget_minor, 'due_at': iso(task.due_at), 'deadline_passed': task.due_at <= now(self.env),
                'mode': task.environment_id.sudo().mode, 'supplier_ref': task._supplier().id, 'currency': 'KRW'},
            'boundary': task._boundary()}
        if task.question_id.state in ('answered', 'consumed'):
            result['owner_answer'] = {'question_ref': task.question_id.public_id, 'text': task.question_id.answer}
        if task.terms:
            result['policy'].update(order_range=task._order_range(needed), terms_hash=task.terms_hash)
        return result

    def _as_payload(self):
        task = self._scope()
        facts = task._facts()
        active = task.active_run_id if task.active_run_id.status == 'running' else task.run_ids.filtered(lambda r: r.status == 'running').sorted('id')[:1]
        return dict(facts, status=task.status, reason=task.reason or None, revision=task.revision, facts_hash=digest(facts),
            next_action_at=iso(task.next_action_at), completed_at=iso(task.completed_at), completion_evidence=task.completion_evidence or None,
            active_run=active[0]._as_payload() if active else None,
            ready_for_decision=task.status in ('active', 'waiting') and not active and task._decision_due(facts),
            model_budget={'limit_micro_usd': task.inference_cost_limit_micro, 'used_or_held_micro_usd': task._inference_used()})

    def _inference_used(self):
        return sum(c.actual_micro_usd if c.status == 'settled' else c.reserved_micro_usd for c in self.run_ids.mapped('call_ids'))

    def _basis_digest(self, facts):
        """The facts of the order and its terms. A purchase that is on its way changes only when its quantities, its request or the
        policy change; the stock moves with every sale, so it is left out."""
        return digest({key: value for key, value in facts.items() if key not in ('inventory', 'monitor')})

    def _decision_due(self, facts):
        if self.reason == 'question_pending' and self.question_id.state == 'open':
            return False
        return self.last_facts_hash != digest(facts) or (self.reason == 'partial_receipt' and any(a['status'] == 'pending' for a in facts['arrivals']))

    def _runtime_profile(self):
        return self.environment_id._profile()

    @atomic
    def _start_run(self, sdk_versions, key, execution_kind='real'):
        role(self.env, 'agentic_smb_replenishment.group_replenishment_worker')
        task = self._scope(active=True)
        task._lock()
        if not isinstance(sdk_versions, dict) or len(str(sdk_versions)) > 4000 or execution_kind not in ('real', 'stub'):
            raise ControlError('invalid_run_configuration', 422)
        cached, kh, rh = lookup(self.env, 'replenishment.start:' + task.public_id, key, [sdk_versions, execution_kind])
        if cached:
            existing = self.env['smb.replenishment.run'].search([('public_id', '=', cached.response_payload['run_ref'])], limit=1)
            if existing.status == 'running':
                raise ControlError('replenishment_run_in_progress')
            return existing
        if task.status not in ('active', 'waiting') or task.run_ids.filtered(lambda r: r.status == 'running'):
            raise ControlError('replenishment_task_not_ready')
        if task.reason == 'question_pending' and task.question_id.state == 'open':
            raise ControlError('replenishment_question_pending')
        if task.run_ids.mapped('call_ids').filtered(lambda c: c.status != 'settled' or c.overrun):
            raise ControlError('model_usage_unresolved')
        facts = task._facts()
        if not task._decision_due(facts):
            raise ControlError('replenishment_decision_not_due')
        if len(task.run_ids) >= 8 or task._inference_used() + 1500 > task.inference_cost_limit_micro:
            raise ControlError('model_budget_exhausted')
        runs = self.env['smb.replenishment.run']
        selected = runs._admit_decision_protocol(sdk_versions)
        run = runs._make(task.store_id, {'task_id': task.id, 'actor_id': self.env.uid, 'decision_protocol': selected,
            'requested_by_id': task.owner_id.id,
            'thread_ref': str(uuid4()), 'execution_kind': execution_kind, 'status': 'running', 'profile': self._runtime_profile(),
            'sdk_versions': sdk_versions, 'started_at': now(self.env), 'facts': facts, 'facts_hash': digest(facts)})
        task._set({'active_run_id': run.id, 'inference_epoch': task.inference_epoch + 1})
        if task.question_id.state == 'answered':
            question = task.question_id
            question._consume(question._source_run())
            run._event('replenishment.started_after_answer', {'run_ref': run.public_id, 'question_ref': question.public_id,
                                                              'facts_hash': run.facts_hash})
        remember(self.env, task.store_id, 'replenishment.start:' + task.public_id, kh, rh, {'run_ref': run.public_id})
        return run

    @atomic
    def _arrival(self, external_ref, arrival_quantity, key):
        role(self.env, 'manager')
        task = self._scope(active=True)
        task._lock()
        if 'receive' not in task._spec()['actions']:
            raise ControlError('virtual_arrival_not_supported', 403)  # employees receive the goods in Odoo; there is no arrival fact to record
        identifier(external_ref)
        count = quantity(arrival_quantity)
        cached, kh, rh = lookup(self.env, 'replenishment.arrival:' + task.public_id, key, [external_ref, arrival_quantity])
        existing = self.env['smb.replenishment.arrival'].search([('task_id', '=', task.id), ('external_ref', '=', external_ref)], limit=1)
        if existing:
            if existing.quantity != arrival_quantity:
                raise ControlError('arrival_conflict')
            return existing
        task._guard()
        if not task.purchase_id or task.purchase_id.sudo().state != 'purchase':
            raise ControlError('confirmed_purchase_required')
        outstanding = task._facts()['purchase']['outstanding_qty']
        pending = sum(int(a.quantity) for a in task.arrival_ids if a.status == 'pending')
        if count + pending > outstanding:
            raise ControlError('arrival_exceeds_outstanding')
        arrival = self.env['smb.replenishment.arrival']._make(task.store_id, {'task_id': task.id, 'external_ref': external_ref,
            'quantity': arrival_quantity, 'status': 'pending', 'observed_at': now(self.env)})
        task._set({'revision': task.revision + 1, 'next_action_at': now(self.env)})
        if not cached:
            remember(self.env, task.store_id, 'replenishment.arrival:' + task.public_id, kh, rh, {'arrival_ref': arrival.public_id})
        task._event('replenishment.virtual_arrival', {'task_ref': task.public_id, 'arrival_ref': arrival.public_id, 'quantity': arrival_quantity})
        return arrival

    def _owner_env(self):
        return self.with_user(self.owner_id).with_context(allowed_company_ids=[self.company_id.id]).with_company(self.company_id).env

    def _open_receipt_qty(self, purchase):
        """Pieces of this product that the open receipts of the purchase still expect. Employees decide in Odoo whether a receipt that
        was only partly received leaves a backorder, so what is not expected by an open receipt is not outstanding."""
        product = self.environment_id.sudo().product_id
        moves = purchase.picking_ids.move_ids.filtered(lambda move: move.product_id == product and move.state not in ('done', 'cancel'))
        return whole(sum(self._receipt_qty(move, move.product_uom_qty) for move in moves))

    def _receipt_qty(self, move, qty):
        if self.terms and move.uom_id == self._purchase_uom():
            return qty * self.terms['factor']
        return qty

    def _awaiting_approval(self, facts):
        """True while the owner has not decided: the goal has an open request for its purchase."""
        return facts.get('approval', {}).get('status') == approval_states.PENDING

    def _purchase_in_force(self, facts):
        """True when the purchase of the goal can still bring goods: confirmed, or waiting for the owner to confirm it.

        A draft that was cancelled by hand has no quantity left to receive (`outstanding_qty` is 0), so the Agent cannot wait for it."""
        return facts['purchase']['state'] in ('purchase', 'done') or self._awaiting_approval(facts)

    def _purchase_terms_match(self, purchase, expected_qty=None):
        lines = purchase.order_line.filtered(lambda line: not line.display_type)
        environment = self.environment_id.sudo()
        return bool(purchase.company_id == self.company_id and purchase.partner_id == self._supplier()
            and purchase.currency_id == self.company_id.currency_id and purchase.picking_type_id == environment.warehouse_id.in_type_id
            and purchase.replenishment_task_id == self and len(lines) == 1 and lines.product_id == environment.product_id
            and lines.uom_id == self._purchase_uom() and not lines.tax_ids and not lines.discount
            and lines.price_unit == int(self._unit_price())
            and (expected_qty is None or lines.product_qty == expected_qty)
            and abs(purchase.amount_total - lines.product_qty * int(self._unit_price())) < 0.000001
            and purchase.amount_total <= int(self.budget_minor))

    def _commit_budget(self, count):
        """Turn the budget a goal holds into the value of its purchase. A goal without a shared budget holds nothing."""

    def _effect_scope(self):
        """The goal as a decision about its purchase sees it, before the goal's own guard. A monitored goal adds its monitor."""
        return self._scope(active=True)

    def _after_effect(self):
        """Close an effect on the goal: raise the revision, set the next look of a goal that waits, and record the facts the model now
        sees. Both hashes are written together, so the effect is no news for the model. Returns the new facts."""
        self._set({'revision': self.revision + 1,
                   'next_action_at': now(self.env) + timedelta(seconds=WAIT_RECHECK_SECONDS) if self.status == 'waiting' else False})
        facts = self._facts()
        self._set({'last_facts_hash': digest(facts), 'last_basis_hash': self._basis_digest(facts)})
        return facts

    def _create_purchase(self, count):
        """Create the native purchase of the goal. Where the environment requires the owner's approval the purchase stays a draft and
        an approval request is opened; only the owner's approval confirms it (`smb.replenishment.approval._approve`)."""
        task = self._guard()
        approval_required = task.environment_id.sudo().approval_required
        if task.purchase_id:
            raise ControlError('purchase_already_exists')
        facts = task._facts()
        bounds = facts['policy'].get('order_range')
        if bounds is not None:
            if bounds['error']:
                raise ControlError(bounds['error'])
            try:
                check_order(count, (bounds['min'], bounds['max']))
            except ValueError as error:
                raise ControlError(str(error), 422) from error
        elif count != facts['inventory']['new_order_qty'] or not count:
            raise ControlError('purchase_quantity_mismatch')
        total = count * int(task._unit_price())
        if total > int(task.budget_minor):
            raise ControlError('purchase_budget_exhausted')
        env = task._owner_env()
        environment = task.environment_id.with_env(env)
        purchase = env['purchase.order'].with_context(mail_create_nosubscribe=True, mail_notify_force_send=False).create({
            'partner_id': task._supplier().id, 'company_id': task.company_id.id, 'currency_id': task.company_id.currency_id.id,
            'picking_type_id': environment.warehouse_id.in_type_id.id, 'origin': 'virtual-replenishment:' + task.public_id,
            'receipt_reminder_email': False, 'replenishment_task_id': task.id,
            'order_line': [(0, 0, {'product_id': environment.product_id.id, 'name': environment.product_id.display_name,
                'uom_id': task._purchase_uom().id, 'product_qty': count,
                'price_unit': int(task._unit_price()), 'discount': 0, 'tax_ids': [(5, 0, 0)], 'date_planned': task.due_at})],
        })
        effect = {'purchase_id': purchase.id, 'purchase_name': purchase.name, 'ordered_qty': count, 'amount_minor': str(total)}
        if task.terms:
            effect.update(terms_hash=task.terms_hash, ordered_stock_qty=count * task.terms['factor'])
        if approval_required:
            request = self.env['smb.replenishment.approval']._open(task, purchase, count, total)
            task._set({'purchase_id': purchase.id, 'status': 'waiting', 'reason': 'approval_pending'})
            request._auto_approve()
            return dict(effect, approval_ref=request.public_id, approval_status=request.status)
        self.env['smb.replenishment.approval']._confirm_purchase(task, purchase, total)
        task._set({'purchase_id': purchase.id, 'status': 'waiting', 'reason': 'delivery_pending'})
        return effect

    def _receipt_scope_matches(self, picking):
        environment = self.environment_id.sudo()
        warehouse, product = environment.warehouse_id, environment.product_id
        source = self.env.ref('stock.stock_location_suppliers')
        destination = warehouse.lot_stock_id
        purchase = self.purchase_id.sudo()
        moves = picking.move_ids
        lines = picking.move_line_ids | moves.move_line_ids
        allowed_units = product.uom_id | self._purchase_uom()
        return bool(picking.company_id == self.company_id and picking.purchase_id == purchase
            and picking.picking_type_id == warehouse.in_type_id and picking.location_id == source
            and source.usage == 'supplier' and picking.location_dest_id == destination
            and destination.company_id == self.company_id and destination.usage == 'internal'
            and len(moves) == 1 and moves.product_id == product and moves.company_id == self.company_id
            and moves.picking_id == picking and moves.picking_type_id == warehouse.in_type_id
            and moves.location_id == source and moves.location_dest_id == destination
            and moves.uom_id in allowed_units and moves.purchase_line_id == purchase.order_line
            and not moves.move_dest_ids and not moves.origin_returned_move_id
            and all(line.product_id == product and line.company_id == self.company_id
                    and line.picking_id == picking and line.move_id == moves and line.uom_id in allowed_units
                    and line.location_id == source and line.location_dest_id == destination for line in lines))

    def _receive(self, arrival):
        task = self._guard()
        arrival = arrival.with_env(self.env)._scope()
        if arrival.task_id != task:
            raise ControlError('arrival_scope', 403)
        arrival._lock()
        if arrival.status == 'received':
            return {'arrival_ref': arrival.public_id, 'picking_id': arrival.picking_id.id, 'received_qty': int(arrival.quantity)}
        env = task._owner_env()
        purchase = task.purchase_id.with_env(env)
        pickings = purchase.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel')).sorted('id')
        order_runs = task.run_ids.filtered(lambda r: r.effect_receipt and r.effect_receipt.get('action') == 'order').sorted('id')
        if not order_runs or not task._purchase_terms_match(purchase, order_runs[0].effect_receipt['effect']['ordered_qty']):
            raise ControlError('native_purchase_terms_changed')
        if purchase.state != 'purchase' or len(pickings) != 1:
            raise ControlError('one_open_receipt_required')
        picking = pickings[0]
        if not task._receipt_scope_matches(picking):
            raise ControlError('native_receipt_scope_changed')
        moves = picking.move_ids.filtered(lambda m: m.product_id == task.environment_id.product_id and m.state not in ('done', 'cancel'))
        count = int(arrival.quantity)
        if len(moves) != 1 or count > task._facts()['purchase']['outstanding_qty']:
            raise ControlError('receipt_quantity_mismatch')
        moves.write({'quantity': count, 'picked': True})
        if not task._receipt_scope_matches(picking):
            raise ControlError('native_receipt_scope_changed')
        action = picking.button_validate()
        if (isinstance(action, dict) or picking.state != 'done' or not task._receipt_scope_matches(picking)
                or whole(sum(picking.move_ids.mapped('quantity'))) != count):
            raise ControlError('native_receipt_not_done')
        arrival._set({'status': 'received', 'picking_id': picking.id, 'received_at': now(self.env)})
        task.invalidate_recordset()
        facts = task._facts()
        complete = facts['inventory']['free'] >= int(task.target_qty) and facts['purchase']['received_qty'] >= facts['purchase']['ordered_qty']
        task._set({'status': 'succeeded' if complete else 'waiting', 'reason': 'stock_target_verified' if complete else 'partial_receipt',
            'completed_at': now(self.env) if complete else False, 'completion_evidence': facts if complete else False,
            'active_key': False if complete else task.active_key})
        return {'arrival_ref': arrival.public_id, 'picking_id': picking.id, 'picking_name': picking.name, 'received_qty': count,
                'onhand_after': facts['inventory']['onhand'], 'incoming_after': facts['inventory']['incoming'], 'goal_succeeded': complete}

    def action_cancel(self):
        role(self.env, 'manager')
        task = self._scope()
        task._lock()
        if task.status not in ('succeeded', 'failed', 'cancelled'):
            task._set({'status': 'cancelled', 'reason': 'user_cancelled', 'authorization_active': False,
                       'active_key': False, 'revision': task.revision + 1})
        return True

    def action_revoke(self):
        role(self.env, 'manager')
        task = self._scope()
        task._lock()
        task._set({'authorization_active': False, 'reason': 'authorization_revoked', 'revision': task.revision + 1})
        return True

    def action_arrival(self):
        self._scope()
        return {'type': 'ir.actions.act_window', 'name': '가상 도착 증거 등록', 'res_model': 'smb.replenishment.arrival.intake',
            'view_mode': 'form', 'target': 'new', 'context': {'default_task_id': self.id}}


class ReplenishmentArrival(models.Model):
    _name = 'smb.replenishment.arrival'
    _inherit = 'smb.control.record'
    _description = 'Independent virtual delivery fact and immutable native receipt binding'

    task_id = fields.Many2one('smb.replenishment.task', required=True, readonly=True, check_company=True, ondelete='restrict', string='재고 보충 목표')
    external_ref = fields.Char(required=True, readonly=True, string='도착 참조')
    quantity = fields.Char(required=True, readonly=True, string='도착 수량')
    status = fields.Selection([('pending', '도착 확인·미반영'), ('received', '입고 문서 확인')], required=True, readonly=True, string='입고 상태')
    observed_at = fields.Datetime(required=True, readonly=True, string='도착 기록 시각')
    received_at = fields.Datetime(readonly=True, string='입고 확인 시각')
    picking_id = fields.Many2one('stock.picking', readonly=True, check_company=True, ondelete='restrict', string='입고 문서')
    _delivery_unique = models.Constraint('UNIQUE(task_id,external_ref)', 'This virtual delivery fact already exists.')
    _picking_unique = models.Constraint('UNIQUE(picking_id)', 'This receipt is already bound to a delivery fact.')

    def _set(self, values):
        if set(values) - {'status', 'received_at', 'picking_id'} or self.status == 'received':
            raise ControlError('arrival_fact_is_immutable')
        return super()._set(values)


class ReplenishmentRun(models.Model):
    _name = 'smb.replenishment.run'
    _inherit = 'smb.inference.run'
    _description = 'Bounded inventory decision and atomic native Odoo effect'
    _order = 'id desc'
    _inference_call_model = 'smb.replenishment.call'
    _inference_namespace = 'replenishment'
    _inference_trace_field = 'replenishment_run_id'
    _inference_required_tools = frozenset({'read_replenishment_inventory', 'read_replenishment_policy'})
    _decision_model_keys = REPLENISHMENT_KEYS

    task_id = fields.Many2one('smb.replenishment.task', required=True, readonly=True, check_company=True, ondelete='restrict', string='재고 보충 목표')
    status = fields.Selection([('running', '판단·결과 확인 중'), ('verified', '실행 확인 완료'),
        ('blocked', '보호 조건으로 중지'), ('waiting_answer', '답변 대기'), ('failed', '실행 실패')],
        required=True, readonly=True, string='실행 상태')
    facts = fields.Json(required=True, readonly=True, string='판단에 사용한 사실')
    facts_hash = fields.Char(required=True, readonly=True, string='사실 버전 해시')
    effect_receipt = fields.Json(readonly=True, string='Odoo 처리 결과')
    native_summary = fields.Text(compute='_compute_native_summary', string='Odoo 확인 결과')
    call_ids = fields.One2many('smb.replenishment.call', 'run_id', readonly=True)

    @api.depends('effect_receipt', 'result', 'task_id.terms')
    def _compute_native_summary(self):
        for run in self:
            receipt = run.effect_receipt or {}
            if receipt.get('action') == 'order' and run.task_id.terms:
                effect = receipt['effect']
                terms = run.task_id.terms
                unit, stock = effect['ordered_qty'], effect['ordered_stock_qty']
                amount = int(effect['amount_minor'])
                run.native_summary = f'발주서 {effect["purchase_name"]} · {unit} {terms["purchase_uom"]} · 입고 단위 {stock:,}개 · {amount:,}원'
            else:
                run.native_summary = (run.result or {}).get('summary')

    def _owned(self):
        role(self.env, 'agentic_smb_replenishment.group_replenishment_worker')
        record = self._scope(active=True)
        if record.actor_id.id != self.env.uid:
            raise ControlError('replenishment_run_owner', 403)
        record.task_id._lock()
        record._lock()
        return record

    def _trace_context(self):
        return {'task_ref': self.task_id.public_id, 'goal_thread_ref': self.task_id.goal_thread_ref, 'facts_hash': self.facts_hash}

    def _before_inference_reserve(self, reserved_micro_usd):
        if self.task_id._inference_used() + reserved_micro_usd > self.task_id.inference_cost_limit_micro:
            raise ControlError('model_budget_exhausted')
        self.task_id._set({'inference_epoch': self.task_id.inference_epoch + 1})

    def _as_payload(self):
        record = self._scope()
        return {'run_ref': record.public_id, 'task_ref': record.task_id.public_id, 'goal_thread_ref': record.task_id.goal_thread_ref,
            'thread_ref': record.thread_ref, 'status': record.status, 'facts': record.facts, 'facts_hash': record.facts_hash,
            'profile': record.profile, 'sdk_versions': record.sdk_versions, 'execution_kind': record.execution_kind,
            'decision_protocol': record.decision_protocol,
            'question_capable': record.decision_protocol == protocol.CURRENT and not record.task_id.question_id,
            'result': record.result or None, 'effect_receipt': record.effect_receipt or None, 'budget': record._budget(),
            'boundary': record.task_id._boundary()}

    def _question_lock(self):
        self.task_id._lock()
        self._lock()

    def _question_waiting(self, question):
        return (self.status == 'waiting_answer' and self.task_id.status == 'waiting'
                and self.task_id.reason == 'question_pending' and self.task_id.question_id == question)

    def _on_question_answered(self, question):
        self.task_id._set({'next_action_at': now(self.env)})

    def _on_question_expired(self, question):
        if self._question_waiting(question):
            self.task_id._set({'status': 'failed', 'reason': 'question_expired', 'active_key': False, 'next_action_at': False})

    @atomic
    def _ask(self, text):
        run = self._owned()
        task = run.task_id
        existing = task.question_id
        if existing and run._question_waiting(existing) and existing.text == text:
            return run
        if (run.status != 'running' or existing or run.effect_receipt or run.decision_protocol != protocol.CURRENT
                or not run.call_ids or any(call.status != 'settled' or call.overrun for call in run.call_ids)):
            raise ControlError('question_unavailable')
        messages = (event.payload.get('message') for event in run._trace_ready() if event.kind == 'replenishment.agent.model.output')
        if protocol.tool_matches(messages, 'ReplenishmentQuestion', {'question': text}) != 1:
            raise ControlError('replenishment_question_not_received')
        question = self.env['smb.agent.question']._ask(run, task.owner_id, text=text, money=True,
            expires_at=min(task.due_at, now(self.env) + timedelta(days=1)))
        task._set({'question_id': question.id, 'status': 'waiting', 'reason': 'question_pending', 'active_run_id': False,
                   'inference_epoch': task.inference_epoch + 1})
        task._after_effect()
        run._set({'status': 'waiting_answer', 'finished_at': now(self.env), 'result': {'question_ref': question.public_id}})
        run._event('replenishment.waiting_answer', {'run_ref': run.public_id, 'task_ref': task.public_id,
                                                    'question_ref': question.public_id})
        return run

    def _decision_ready(self, payload):
        decision, tool = payload, 'ReplenishmentDecision'
        if self.decision_protocol == protocol.CURRENT:
            task = self.task_id
            try:
                decision = protocol.with_context(payload, REPLENISHMENT_KEYS, {'task_ref': task.public_id, 'facts_hash': self.facts_hash,
                    'evidence_refs': [task.public_id, task.environment_id.public_id]})
            except ValueError:
                raise ControlError('invalid_replenishment_decision', 422) from None
            tool = REPLENISHMENT_TOOL
        required = {'task_ref', 'facts_hash', 'action', 'quantity', 'arrival_ref', 'summary', 'evidence_refs'}
        if (not isinstance(decision, dict) or set(decision) != required
                or decision['action'] not in self.task_id._spec()['actions']
                or decision['task_ref'] != self.task_id.public_id or decision['facts_hash'] != self.facts_hash
                or not isinstance(decision['summary'], str) or not 1 <= len(decision['summary']) <= 1000
                or not isinstance(decision['evidence_refs'], list) or not all(isinstance(ref, str) for ref in decision['evidence_refs'])
                or set(decision['evidence_refs']) != {self.task_id.public_id, self.task_id.environment_id.public_id}):
            raise ControlError('invalid_replenishment_decision', 422)
        quantity(decision['quantity'], zero=True)
        if decision['arrival_ref'] is not None:
            identifier(decision['arrival_ref'])
        self._require_received_decision(tool, payload)
        return decision

    @atomic
    def _apply(self, decision):
        record = self._owned()
        if record.effect_receipt:
            if record._submitted_result() != decision:
                raise ControlError('idempotency_conflict')
            return record.effect_receipt
        if record.status != 'running':
            raise ControlError('run_already_finished')
        decision = record._decision_ready(decision)
        task = record.task_id
        if digest(task._facts()) != record.facts_hash:
            raise ControlError('replenishment_facts_changed')
        action, count = decision['action'], int(decision['quantity'])
        if action in ('order', 'receive'):
            task._guard()
        if action == 'order':
            if decision['arrival_ref'] is not None:
                raise ControlError('unexpected_arrival')
            effect = task._create_purchase(count)
        elif action == 'receive':
            arrival = self.env['smb.replenishment.arrival'].search([('public_id', '=', decision['arrival_ref']), ('task_id', '=', task.id)], limit=1)
            if not arrival or int(arrival.quantity) != count:
                raise ControlError('arrival_quantity_mismatch')
            effect = task._receive(arrival)
        elif action == 'complete':
            task._guard()
            facts = task._facts()
            if count or decision['arrival_ref'] is not None or facts['inventory']['free'] < int(task.target_qty) or facts['purchase']['outstanding_qty']:
                raise ControlError('stock_target_not_met')
            task._set({'status': 'succeeded', 'reason': 'stock_target_verified', 'completed_at': now(self.env),
                       'completion_evidence': facts, 'active_key': False})
            effect = {'onhand': facts['inventory']['onhand'], 'goal_succeeded': True}
        elif action == 'fail':
            facts = task._facts()
            bounds = facts['policy'].get('order_range')
            cost = (bounds['min'] if bounds else facts['inventory']['new_order_qty']) * int(task._unit_price())
            cannot_order = bool(bounds and bounds['error'])
            replan = bool(task.purchase_id and facts['inventory']['free'] < int(task.target_qty)
                          and (not task._purchase_in_force(facts) or not facts['purchase']['outstanding_qty']))
            if (count or decision['arrival_ref'] is not None
                    or (not facts['policy']['deadline_passed'] and cost <= int(task.budget_minor) and not cannot_order
                        and facts['policy']['authorized'] and not replan)):
                raise ControlError('failure_condition_missing')
            reason = ('deadline_passed' if facts['policy']['deadline_passed'] else
                      'authorization_revoked' if not facts['policy']['authorized'] else
                      'replenishment_replan_required' if replan else bounds['error'] if cannot_order else 'budget_exhausted')
            task._set({'status': 'failed', 'reason': reason, 'active_key': False})
            effect = {'goal_succeeded': False, 'failure_reason': reason}
        else:
            facts = task._facts()
            if (count or decision['arrival_ref'] is not None or not task.purchase_id
                    or not facts['policy']['authorized'] or facts['policy']['deadline_passed']
                    or not task._purchase_in_force(facts) or not facts['purchase']['outstanding_qty']
                    or any(a['status'] == 'pending' for a in facts['arrivals'])):
                raise ControlError('wait_condition_missing')
            if task._awaiting_approval(facts):
                task._set({'status': 'waiting', 'reason': 'approval_pending'})
                effect = {'goal_succeeded': False, 'waiting_for': 'owner_approval'}
            else:
                mode = task._spec()
                task._set({'status': 'waiting', 'reason': mode['wait_reason']['partial' if facts['purchase']['received_qty'] else 'none']})
                effect = {'goal_succeeded': False, 'waiting_for': mode['waiting_for']}
        post = task._after_effect()
        receipt = {'run_ref': record.public_id, 'task_ref': task.public_id, 'action': action, 'effect': effect,
            'goal_status': task.status, 'facts_before_hash': record.facts_hash, 'facts_after_hash': digest(post), 'facts_after': post,
            'recorded_at': iso(now(self.env)), 'boundary': task._boundary()}
        record._set({'result': decision, 'effect_receipt': receipt})
        record._event('replenishment.native_effect_recorded', {'run_ref': record.public_id, 'task_ref': task.public_id,
            'action': action, 'receipt_hash': digest(receipt), 'effect': effect})
        return receipt

    def _verify_effect(self):
        receipt = self.effect_receipt
        if not receipt:
            raise ControlError('native_effect_receipt_required')
        effect = receipt['effect']
        if receipt['action'] == 'order':
            purchase = self.task_id.purchase_id.sudo()
            # An order that asked for the owner's approval is a draft with its request; the owner may decide it before this check.
            requested = bool(effect.get('approval_ref') and self.env['smb.replenishment.approval'].sudo().search_count([
                ('public_id', '=', effect['approval_ref']), ('purchase_id', '=', purchase.id), ('task_id', '=', self.task_id.id)]))
            if (purchase.id != effect['purchase_id'] or (purchase.state not in ('purchase', 'done') and not requested)
                    or (self.task_id.terms and effect.get('terms_hash') != self.task_id.terms_hash)
                    or not self.task_id._purchase_terms_match(purchase, effect['ordered_qty'])):
                raise ControlError('native_purchase_state_changed')
        elif receipt['action'] == 'receive':
            arrival = self.env['smb.replenishment.arrival'].search([('public_id', '=', effect['arrival_ref'])], limit=1)
            if not arrival or arrival.status != 'received' or arrival.picking_id.id != effect['picking_id'] or arrival.picking_id.sudo().state != 'done':
                raise ControlError('native_receipt_state_changed')
            picking = arrival.picking_id.sudo()
            if (not self.task_id._receipt_scope_matches(picking)
                    or whole(sum(picking.move_ids.mapped('quantity'))) != int(arrival.quantity)):
                raise ControlError('native_receipt_state_changed')
        return receipt

    @atomic
    def _finish(self, status, result):
        record = self._owned()
        if status not in ('verified', 'failed') or not isinstance(result, dict):
            raise ControlError('invalid_result', 422)
        if record.status != 'running':
            if record.status != status or (record._submitted_result() if status == 'verified' else record.result) != result:
                raise ControlError('run_already_finished')
            return record
        if status == 'verified':
            result = record._decision_ready(result)
            if record.result != result:
                raise ControlError('decision_result_mismatch')
            record._verify_effect()
        elif record.effect_receipt:
            raise ControlError('committed_effect_requires_recovery')
        else:
            task = record.task_id
            facts = task._facts()
            values = {'last_facts_hash': digest(facts)}
            if task.status in ('active', 'waiting'):
                terminal_reason = ('deadline_passed' if facts['policy']['deadline_passed'] else
                                   'authorization_revoked' if not facts['policy']['authorized'] else None)
                values.update(status='failed', reason=terminal_reason or 'inference_or_execution_failed',
                              active_key=False, next_action_at=False)
            task._set(values)
        record._set({'status': status, 'result': result, 'finished_at': now(self.env)})
        record.task_id._set({'active_run_id': False, 'inference_epoch': record.task_id.inference_epoch + 1})
        return record

    @atomic
    def _recover(self):
        record = self._owned()
        record._verify_effect()
        if record.status == 'running':
            record._finish('verified', record._submitted_result())
            record._event('replenishment.committed_effect_recovered', {'run_ref': record.public_id, 'task_ref': record.task_id.public_id})
        return record


class ReplenishmentCall(models.Model):
    _name = 'smb.replenishment.call'
    _inherit = 'smb.inference.call'
    _description = 'Replenishment inference reservation and usage'
    run_id = fields.Many2one('smb.replenishment.run', required=True, readonly=True, check_company=True, ondelete='restrict')
    status = fields.Selection([('held', '사용량 예약'), ('settled', '사용량 정산'), ('unknown', '사용량 확인 필요')], required=True, readonly=True, string='사용량 상태')


class ReplenishmentPurchase(models.Model):
    _inherit = 'purchase.order'
    replenishment_task_id = fields.Many2one('smb.replenishment.task', readonly=True, check_company=True, ondelete='restrict', copy=False)
    _replenishment_unique = models.Constraint('UNIQUE(replenishment_task_id)', 'This goal already has its native purchase order.')


class ReplenishmentEvent(models.Model):
    _inherit = 'smb.control.event'
    replenishment_run_id = fields.Many2one('smb.replenishment.run', readonly=True, check_company=True, ondelete='restrict')

    def _make(self, store, values):
        reference = values.get('payload', {}).get('run_ref')
        if values.get('kind', '').startswith('replenishment.') and reference:
            run = self.env['smb.replenishment.run'].search([('public_id', '=', reference)], limit=1)
            if not run or run.store_id != store:
                raise ControlError('replenishment_trace_scope', 403)
            values = dict(values, replenishment_run_id=run.id)
        return super()._make(store, values)


class ReplenishmentIntake(models.TransientModel):
    _name = 'smb.replenishment.intake'
    _description = 'Create one virtual replenishment target'
    environment_id = fields.Many2one('smb.replenishment.environment', required=True, string='재고 보충 환경')
    environment_mode = fields.Selection(related='environment_id.mode', string='환경 종류')
    target_qty = fields.Char(required=True, default='12', string='목표 재고')
    budget_minor = fields.Char(required=True, default='20000', string='발주 허용액(KRW)')
    due_at = fields.Datetime(required=True, default=lambda self: fields.Datetime.now() + timedelta(hours=VIRTUAL_DEADLINE_HOURS), string='완료 기한')
    request_key = fields.Char(required=True, default=lambda self: str(uuid4()))

    @api.onchange('environment_id')
    def _onchange_environment_id(self):
        """Propose the time a goal of the chosen environment has: 2 hours for a virtual one, the registered hours for a customer one."""
        if self.environment_id:
            self.due_at = fields.Datetime.now() + timedelta(hours=self.environment_id._deadline_hours())

    def action_register(self):
        self.ensure_one()
        task = self.env['smb.replenishment.task']._new(self.environment_id, self.target_qty, self.budget_minor, self.due_at, self.request_key)
        return {'type': 'ir.actions.act_window', 'name': '가상 재고 보충 목표', 'res_model': task._name, 'res_id': task.id, 'view_mode': 'form'}


class ReplenishmentArrivalIntake(models.TransientModel):
    _name = 'smb.replenishment.arrival.intake'
    _description = 'Record independent virtual arrival evidence, without posting stock'
    task_id = fields.Many2one('smb.replenishment.task', required=True, readonly=True, string='재고 보충 목표')
    external_ref = fields.Char(required=True, default=lambda self: 'virtual-delivery-' + uuid4().hex, string='가상 배송 참조')
    quantity = fields.Char(required=True, string='실제 도착으로 가정한 수량')
    request_key = fields.Char(required=True, default=lambda self: str(uuid4()))

    def action_register(self):
        self.ensure_one()
        self.task_id._arrival(self.external_ref, self.quantity, self.request_key)
        return {'type': 'ir.actions.act_window_close'}
