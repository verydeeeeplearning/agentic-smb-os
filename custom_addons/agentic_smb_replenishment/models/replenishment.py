from datetime import datetime, timedelta
from uuid import uuid4

from odoo import fields, models

from odoo.addons.agentic_smb.models.agent_profile import I4_PROFILE
from odoo.addons.agentic_smb.models.control_record import ControlError, atomic, digest, identifier, iso, lookup, money, now, remember, role
from odoo.addons.agentic_smb.models.tool_pack import require_pack

PROFILE = dict(I4_PROFILE, version='replenishment-luna-1', prompt_version='virtual-replenishment@1',
               tool_registry_version='replenishment-readonly@1')
PACK_ID = 'inventory.replenishment'
BOUNDARY = {'mode': 'virtual_erp', 'native_purchase_and_stock': True, 'external_supplier_contacted': False,
            'real_payment': False, 'physical_receipt_verified': False}


def quantity(value, zero=False):
    number = money(value, zero=zero)
    if number > 100000:
        raise ControlError('quantity_limit', 422)
    return number


def whole(value):
    if value < 0 or abs(value - round(value)) > 0.000001:
        raise ControlError('integer_stock_required')
    return int(round(value))


class ReplenishmentEnvironment(models.Model):
    _name = 'smb.replenishment.environment'
    _inherit = 'smb.control.record'
    _description = 'Protected dedicated virtual company, warehouse, product and supplier binding'
    _rec_name = 'name'

    name = fields.Char(required=True, readonly=True, string='가상 환경 이름')
    warehouse_id = fields.Many2one('stock.warehouse', required=True, readonly=True, check_company=True, ondelete='restrict')
    product_id = fields.Many2one('product.product', required=True, readonly=True, check_company=True, ondelete='restrict')
    supplier_id = fields.Many2one('res.partner', required=True, readonly=True, check_company=True, ondelete='restrict')
    owner_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    unit_price_minor = fields.Char(required=True, readonly=True, default='1000')
    mode = fields.Selection([('virtual_erp', '가상 회사의 실제 Odoo 문서')], required=True, readonly=True, default='virtual_erp')
    task_ids = fields.One2many('smb.replenishment.task', 'environment_id', readonly=True)
    _product_binding_unique = models.Constraint('UNIQUE(warehouse_id,product_id)', 'This virtual product already has a replenishment binding.')

    def _validate(self):
        record = self._scope(active=True)
        company = record.company_id
        warehouse = record.warehouse_id.sudo().with_company(company)
        product = record.product_id.sudo().with_company(company)
        supplier = record.supplier_id.sudo()
        if (company == self.env.ref('base.main_company') or warehouse.company_id != company or product.company_id != company
                or supplier.company_id != company or supplier.email or not product.is_storable or product.tracking
                or product.uom_id != self.env.ref('uom.product_uom_unit') or warehouse.reception_steps != 'one_step'
                or warehouse.in_type_id.create_backorder != 'always' or product.categ_id.property_valuation != 'periodic'
                or company.currency_id.name != 'KRW' or record.mode != 'virtual_erp'):
            raise ControlError('dedicated_virtual_environment_required', 403)
        if money(record.unit_price_minor) > 1000000:
            raise ControlError('virtual_unit_price_limit', 422)
        return record

    def _set(self, values):
        raise ControlError('replenishment_environment_is_immutable')


class ReplenishmentTask(models.Model):
    _name = 'smb.replenishment.task'
    _inherit = 'smb.control.record'
    _description = 'Virtual stock target backed by native Odoo purchase and stock documents'
    _order = 'id desc'
    _rec_name = 'name'

    name = fields.Char(required=True, readonly=True, string='재고 보충 목표')
    environment_id = fields.Many2one('smb.replenishment.environment', required=True, readonly=True, check_company=True, ondelete='restrict', string='가상 환경')
    owner_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict', string='위임자')
    target_qty = fields.Char(required=True, readonly=True, string='목표 재고')
    budget_minor = fields.Char(required=True, readonly=True, string='발주 허용액')
    due_at = fields.Datetime(required=True, readonly=True, string='완료 기한')
    initial_onhand = fields.Char(required=True, readonly=True, string='초기 재고')
    goal_thread_ref = fields.Char(required=True, readonly=True, string='업무 연결 참조')
    status = fields.Selection([('active', '판단 중'), ('waiting', '입고·복구 대기'), ('succeeded', '목표 달성'),
                               ('failed', '목표 미달'), ('cancelled', '중지')], required=True, readonly=True)
    reason = fields.Selection([('delivery_pending', '가상 도착 대기'), ('partial_receipt', '부분 입고 · 잔량 대기'),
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
    inference_epoch = fields.Integer(required=True, readonly=True, default=0)
    arrival_ids = fields.One2many('smb.replenishment.arrival', 'task_id', readonly=True)
    last_facts_hash = fields.Char(readonly=True)
    next_action_at = fields.Datetime(readonly=True, string='다음 확인 시각')
    completed_at = fields.Datetime(readonly=True, string='완료 시각')
    completion_evidence = fields.Json(readonly=True, string='목표 달성 근거')
    inference_cost_limit_micro = fields.Integer(readonly=True, required=True, default=24000)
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
        role(self.env, 'manager')
        require_pack(self.env, PACK_ID)
        environment = environment.with_env(self.env)._validate()
        target, budget = quantity(target_qty), money(budget_minor)
        if budget > 100000000 or not isinstance(due_at, datetime) or due_at.tzinfo is not None:
            raise ControlError('invalid_replenishment_goal', 422)
        if environment.owner_id != self.env.user or not self.env.user.has_group('agentic_smb_replenishment.group_replenishment_manager'):
            raise ControlError('replenishment_owner_required', 403)
        cached, kh, rh = lookup(self.env, 'replenishment.new', key, [environment.public_id, target_qty, budget_minor, iso(due_at)])
        if cached:
            return self.search([('public_id', '=', cached.response_payload['task_ref'])], limit=1)._scope()
        environment._lock()
        if due_at <= now(self.env):
            raise ControlError('invalid_replenishment_goal', 422)
        if self.search_count([('active_key', '=', environment.public_id)]):
            raise ControlError('active_replenishment_exists')
        product = environment.product_id.sudo().with_company(environment.company_id).with_context(warehouse_id=environment.warehouse_id.id)
        product.invalidate_recordset(['qty_available', 'incoming_qty'])
        if whole(product.incoming_qty):
            raise ControlError('existing_incoming_not_supported')
        task = self._make(environment.store_id, {'name': environment.name + ' · 목표 ' + str(target), 'environment_id': environment.id,
            'owner_id': self.env.uid, 'target_qty': target_qty, 'budget_minor': budget_minor, 'due_at': due_at,
            'initial_onhand': str(whole(product.qty_available)),
            'goal_thread_ref': str(uuid4()), 'status': 'active', 'active_key': environment.public_id,
            'next_action_at': now(self.env)})
        task._guard()
        remember(self.env, task.store_id, 'replenishment.new', kh, rh, {'task_ref': task.public_id})
        task._event('replenishment.task_created', {'task_ref': task.public_id, 'goal_thread_ref': task.goal_thread_ref, 'target_qty': target_qty})
        return task

    def _authorized(self):
        owner = self.owner_id.sudo()
        return bool(self.authorization_active and owner.active and owner in self.store_id.sudo().member_ids
            and self.company_id in owner.company_ids
            and owner.with_user(owner).has_group('agentic_smb_replenishment.group_replenishment_manager'))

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

    def _supplier(self):
        """Supplier this goal orders from; a portfolio decision may choose another candidate."""
        return self.environment_id.supplier_id.sudo()

    def _unit_price(self):
        return self.environment_id.unit_price_minor

    def _inventory(self):
        environment = self.environment_id._validate()
        product = environment.product_id.sudo().with_company(self.company_id).with_context(warehouse_id=environment.warehouse_id.id)
        product.invalidate_recordset(['qty_available', 'free_qty', 'incoming_qty'])
        return {'onhand': whole(product.qty_available), 'free': whole(product.free_qty), 'incoming': whole(product.incoming_qty)}

    def _facts(self):
        task = self._scope()
        inventory = task._inventory()
        purchase = task.purchase_id.sudo()
        ordered = sum(purchase.order_line.filtered(lambda l: l.product_id == task.environment_id.product_id).mapped('product_qty')) if purchase else 0
        received = sum(purchase.order_line.filtered(lambda l: l.product_id == task.environment_id.product_id).mapped('qty_received')) if purchase else 0
        arrivals = [{'arrival_ref': a.public_id, 'external_ref': a.external_ref, 'quantity': a.quantity,
                     'status': a.status, 'picking_id': a.picking_id.id or None} for a in task.arrival_ids.sorted('id')]
        needed = max(int(task.target_qty) - inventory['free'] - inventory['incoming'], 0)
        order_runs = task.run_ids.filtered(lambda r: r.effect_receipt and r.effect_receipt.get('action') == 'order').sorted('id')
        expected_qty = order_runs[0].effect_receipt['effect']['ordered_qty'] if order_runs else None
        return {'task_ref': task.public_id, 'environment_ref': task.environment_id.public_id, 'goal_thread_ref': task.goal_thread_ref,
            'product_ref': task.environment_id.product_id.id, 'warehouse_ref': task.environment_id.warehouse_id.id,
            'inventory': dict(inventory, target=int(task.target_qty), shortage=max(int(task.target_qty) - inventory['free'], 0), new_order_qty=needed),
            'purchase': {'id': purchase.id or None, 'name': purchase.name if purchase else None, 'state': purchase.state if purchase else None,
                         'ordered_qty': whole(ordered), 'received_qty': whole(received), 'outstanding_qty': max(whole(ordered) - whole(received), 0),
                         'amount_minor': str(round(purchase.amount_total)) if purchase else '0',
                         'terms_match': task._purchase_terms_match(purchase, expected_qty) if purchase else True},
            'arrivals': arrivals,
            'policy': {'authorized': task._authorized(), 'unit_price_minor': task._unit_price(),
                'max_purchase_minor': task.budget_minor, 'due_at': iso(task.due_at), 'deadline_passed': task.due_at <= now(self.env),
                'mode': 'virtual_erp', 'supplier_ref': task._supplier().id, 'currency': 'KRW'}, 'boundary': dict(BOUNDARY)}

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

    def _decision_due(self, facts):
        return self.last_facts_hash != digest(facts) or (self.reason == 'partial_receipt' and any(a['status'] == 'pending' for a in facts['arrivals']))

    def _runtime_profile(self):
        return PROFILE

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
        if task.run_ids.mapped('call_ids').filtered(lambda c: c.status != 'settled' or c.overrun):
            raise ControlError('model_usage_unresolved')
        facts = task._facts()
        if not task._decision_due(facts):
            raise ControlError('replenishment_decision_not_due')
        if len(task.run_ids) >= 8 or task._inference_used() + 1500 > task.inference_cost_limit_micro:
            raise ControlError('model_budget_exhausted')
        run = self.env['smb.replenishment.run']._make(task.store_id, {'task_id': task.id, 'actor_id': self.env.uid,
            'thread_ref': str(uuid4()), 'execution_kind': execution_kind, 'status': 'running', 'profile': self._runtime_profile(),
            'sdk_versions': sdk_versions, 'started_at': now(self.env), 'facts': facts, 'facts_hash': digest(facts)})
        task._set({'active_run_id': run.id, 'inference_epoch': task.inference_epoch + 1})
        remember(self.env, task.store_id, 'replenishment.start:' + task.public_id, kh, rh, {'run_ref': run.public_id})
        return run

    @atomic
    def _arrival(self, external_ref, arrival_quantity, key):
        role(self.env, 'manager')
        task = self._scope(active=True)
        task._lock()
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

    def _purchase_terms_match(self, purchase, expected_qty=None):
        lines = purchase.order_line.filtered(lambda line: not line.display_type)
        environment = self.environment_id.sudo()
        return bool(purchase.company_id == self.company_id and purchase.partner_id == self._supplier()
            and purchase.currency_id == self.company_id.currency_id and purchase.picking_type_id == environment.warehouse_id.in_type_id
            and purchase.replenishment_task_id == self and len(lines) == 1 and lines.product_id == environment.product_id
            and lines.uom_id == environment.product_id.uom_id and not lines.tax_ids
            and lines.price_unit == int(self._unit_price())
            and (expected_qty is None or lines.product_qty == expected_qty)
            and abs(purchase.amount_total - lines.product_qty * int(self._unit_price())) < 0.000001
            and purchase.amount_total <= int(self.budget_minor))

    def _create_purchase(self, count):
        task = self._guard()
        if task.purchase_id:
            raise ControlError('purchase_already_exists')
        facts = task._facts()
        if count != facts['inventory']['new_order_qty'] or not count:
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
                'uom_id': environment.product_id.uom_id.id, 'product_qty': count,
                'price_unit': int(task._unit_price()), 'tax_ids': [(5, 0, 0)], 'date_planned': task.due_at})],
        })
        purchase.button_confirm()
        if purchase.state != 'purchase' or round(purchase.amount_total) != total or purchase.invoice_ids:
            raise ControlError('native_purchase_confirmation_required')
        task._set({'purchase_id': purchase.id, 'status': 'waiting', 'reason': 'delivery_pending'})
        return {'purchase_id': purchase.id, 'purchase_name': purchase.name, 'ordered_qty': count, 'amount_minor': str(total)}

    def _receipt_scope_matches(self, picking):
        environment = self.environment_id.sudo()
        warehouse, product = environment.warehouse_id, environment.product_id
        source = self.env.ref('stock.stock_location_suppliers')
        destination = warehouse.lot_stock_id
        purchase = self.purchase_id.sudo()
        moves = picking.move_ids
        lines = picking.move_line_ids | moves.move_line_ids
        return bool(picking.company_id == self.company_id and picking.purchase_id == purchase
            and picking.picking_type_id == warehouse.in_type_id and picking.location_id == source
            and source.usage == 'supplier' and picking.location_dest_id == destination
            and destination.company_id == self.company_id and destination.usage == 'internal'
            and len(moves) == 1 and moves.product_id == product and moves.company_id == self.company_id
            and moves.picking_id == picking and moves.picking_type_id == warehouse.in_type_id
            and moves.location_id == source and moves.location_dest_id == destination
            and moves.uom_id == product.uom_id and moves.purchase_line_id == purchase.order_line
            and not moves.move_dest_ids and not moves.origin_returned_move_id
            and all(line.product_id == product and line.company_id == self.company_id
                    and line.picking_id == picking and line.move_id == moves and line.uom_id == product.uom_id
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

    task_id = fields.Many2one('smb.replenishment.task', required=True, readonly=True, check_company=True, ondelete='restrict', string='재고 보충 목표')
    status = fields.Selection([('running', '판단·결과 확인 중'), ('verified', '실행 확인 완료'),
        ('blocked', '보호 조건으로 중지'), ('failed', '실행 실패')], required=True, readonly=True, string='실행 상태')
    facts = fields.Json(required=True, readonly=True, string='판단에 사용한 사실')
    facts_hash = fields.Char(required=True, readonly=True, string='사실 버전 해시')
    effect_receipt = fields.Json(readonly=True, string='Odoo 처리 결과')
    call_ids = fields.One2many('smb.replenishment.call', 'run_id', readonly=True)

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
            'result': record.result or None, 'effect_receipt': record.effect_receipt or None, 'budget': record._budget(), 'boundary': dict(BOUNDARY)}

    def _decision_ready(self, decision):
        required = {'task_ref', 'facts_hash', 'action', 'quantity', 'arrival_ref', 'summary', 'evidence_refs'}
        if (not isinstance(decision, dict) or set(decision) != required or decision['action'] not in ('order', 'receive', 'wait', 'complete', 'fail')
                or decision['task_ref'] != self.task_id.public_id or decision['facts_hash'] != self.facts_hash
                or not isinstance(decision['summary'], str) or not 1 <= len(decision['summary']) <= 1000
                or not isinstance(decision['evidence_refs'], list) or not all(isinstance(ref, str) for ref in decision['evidence_refs'])
                or set(decision['evidence_refs']) != {self.task_id.public_id, self.task_id.environment_id.public_id}):
            raise ControlError('invalid_replenishment_decision', 422)
        quantity(decision['quantity'], zero=True)
        if decision['arrival_ref'] is not None:
            identifier(decision['arrival_ref'])
        events = self._trace_ready()
        choices = [call for event in events if event.kind == 'replenishment.agent.model.output'
                   for call in event.payload.get('message', {}).get('tool_calls', [])
                   if call.get('name') == 'ReplenishmentDecision' and call.get('args') == decision]
        if len(choices) != 1 or self.call_ids.filtered(lambda c: c.status != 'settled' or c.overrun):
            raise ControlError('replenishment_decision_not_received')

    @atomic
    def _apply(self, decision):
        record = self._owned()
        if record.effect_receipt:
            if record.result != decision:
                raise ControlError('idempotency_conflict')
            return record.effect_receipt
        if record.status != 'running':
            raise ControlError('run_already_finished')
        record._decision_ready(decision)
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
            cost = facts['inventory']['new_order_qty'] * int(task._unit_price())
            replan = bool(task.purchase_id and facts['inventory']['free'] < int(task.target_qty)
                          and (facts['purchase']['state'] not in ('purchase', 'done') or not facts['purchase']['outstanding_qty']))
            if (count or decision['arrival_ref'] is not None
                    or (not facts['policy']['deadline_passed'] and cost <= int(task.budget_minor) and facts['policy']['authorized'] and not replan)):
                raise ControlError('failure_condition_missing')
            reason = ('deadline_passed' if facts['policy']['deadline_passed'] else
                      'authorization_revoked' if not facts['policy']['authorized'] else
                      'replenishment_replan_required' if replan else 'budget_exhausted')
            task._set({'status': 'failed', 'reason': reason, 'active_key': False})
            effect = {'goal_succeeded': False, 'failure_reason': reason}
        else:
            facts = task._facts()
            if (count or decision['arrival_ref'] is not None or not task.purchase_id
                    or not facts['policy']['authorized'] or facts['policy']['deadline_passed']
                    or facts['purchase']['state'] not in ('purchase', 'done') or not facts['purchase']['outstanding_qty']
                    or any(a['status'] == 'pending' for a in facts['arrivals'])):
                raise ControlError('wait_condition_missing')
            task._set({'status': 'waiting', 'reason': 'delivery_pending'})
            effect = {'goal_succeeded': False, 'waiting_for': 'virtual_delivery_fact'}
        task._set({'revision': task.revision + 1, 'next_action_at': now(self.env) + timedelta(seconds=30) if task.status == 'waiting' else False})
        post = task._facts()
        task._set({'last_facts_hash': digest(post)})
        receipt = {'run_ref': record.public_id, 'task_ref': task.public_id, 'action': action, 'effect': effect,
            'goal_status': task.status, 'facts_before_hash': record.facts_hash, 'facts_after_hash': digest(post), 'facts_after': post,
            'recorded_at': iso(now(self.env)), 'boundary': dict(BOUNDARY)}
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
            if (purchase.id != effect['purchase_id'] or purchase.state not in ('purchase', 'done')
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
            if record.status != status or record.result != result:
                raise ControlError('run_already_finished')
            return record
        if status == 'verified':
            record._decision_ready(result)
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
            record._finish('verified', record.result)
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
    environment_id = fields.Many2one('smb.replenishment.environment', required=True, string='가상 매장 환경')
    target_qty = fields.Char(required=True, default='12', string='목표 재고')
    budget_minor = fields.Char(required=True, default='20000', string='발주 허용액(KRW)')
    due_at = fields.Datetime(required=True, default=lambda self: fields.Datetime.now() + timedelta(hours=2), string='완료 기한')
    request_key = fields.Char(required=True, default=lambda self: str(uuid4()))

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
