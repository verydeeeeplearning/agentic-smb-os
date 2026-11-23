from datetime import timedelta
from uuid import uuid4

from odoo import api, fields, models

from odoo.addons.agentic_smb.api import decision_protocol as protocol
from odoo.addons.agentic_smb.api.profiles import MODEL_PROFILE as I4_PROFILE
from odoo.addons.agentic_smb.api.records import ControlError, atomic, digest, iso, now, role
from .. import portfolio_contract as contract
from ..decision_protocol import PORTFOLIO_KEYS, PORTFOLIO_TOOL
from .budget import rule
from .monitor import HOLD, RUN, WORKER
from .replenishment import BOUNDARY

# A real run showed that the instruction, both read tools and one correction round need more than the 10000 inherited tokens.
PROFILE = dict(I4_PROFILE, version='portfolio-luna-2', prompt_version='virtual-portfolio@2',
               tool_registry_version='portfolio-readonly@2', max_input_tokens=16000)
TOOLS = frozenset({'read_portfolio_shortages', 'read_portfolio_suppliers'})
TASK = 'smb.replenishment.task'


class PortfolioRun(models.Model):
    _name = RUN
    _inherit = 'smb.inference.run'
    _description = 'Bounded portfolio allocation decision and atomic creation of its goals'
    _order = 'id desc'
    _inference_call_model = 'smb.replenishment.portfolio.call'
    _inference_namespace = 'portfolio'
    _inference_trace_field = 'portfolio_run_id'
    _inference_required_tools = TOOLS
    _decision_model_keys = PORTFOLIO_KEYS

    monitor_id = fields.Many2one('smb.replenishment.monitor', required=True, readonly=True, check_company=True,
                                 ondelete='restrict', string='상시 재고 감시')
    status = fields.Selection([('running', '판단·결과 확인 중'), ('verified', '실행 확인 완료'),
        ('blocked', '보호 조건으로 중지'), ('failed', '실행 실패')], required=True, readonly=True, string='실행 상태')
    facts = fields.Json(required=True, readonly=True, string='판단에 사용한 사실')
    facts_hash = fields.Char(required=True, readonly=True, string='사실 버전 해시')
    effect_receipt = fields.Json(readonly=True, string='업무 생성 결과')
    call_ids = fields.One2many('smb.replenishment.portfolio.call', 'run_id', readonly=True)
    decision_summary = fields.Char(compute='_compute_display', string='모델 설명')
    order_count = fields.Integer(compute='_compute_display', string='새 발주 업무 수')
    replan_count = fields.Integer(compute='_compute_display', string='대안 교체 수')
    hold_count = fields.Integer(compute='_compute_display', string='보류 수')

    @api.depends('result', 'effect_receipt')
    def _compute_display(self):
        for record in self:
            orders = (record.effect_receipt or {}).get('orders', [])
            record.decision_summary = (record.result or {}).get('summary', '')
            record.replan_count = sum(1 for order in orders if order.get('kind') == 'replan')
            record.order_count = len(orders) - record.replan_count
            record.hold_count = len((record.effect_receipt or {}).get('holds', []))

    @api.model
    def _begin(self, monitor, facts, sdk_versions, execution_kind):
        selected = self._admit_decision_protocol(sdk_versions)
        return self._make(monitor.store_id, {'monitor_id': monitor.id, 'actor_id': self.env.uid,
            'requested_by_id': monitor.owner_id.id,
            'thread_ref': str(uuid4()), 'execution_kind': execution_kind, 'status': 'running', 'profile': PROFILE,
            'sdk_versions': sdk_versions, 'decision_protocol': selected, 'started_at': now(self.env), 'facts': facts, 'facts_hash': digest(facts)})

    def _owned(self):
        role(self.env, WORKER)
        record = self._scope(active=True)
        if record.actor_id.id != self.env.uid:
            raise ControlError('portfolio_run_owner', 403)
        record.monitor_id._lock()
        record._lock()
        return record

    def _trace_context(self):
        monitor = self.monitor_id
        return {'monitor_ref': monitor.public_id, 'monitor_thread_ref': monitor.monitor_thread_ref,
                'facts_hash': self.facts_hash}

    def _before_inference_reserve(self, reserved_micro_usd):
        monitor = self.monitor_id
        if monitor._portfolio_used() + reserved_micro_usd > monitor.portfolio_cost_limit_micro:
            raise ControlError('model_budget_exhausted')

    def _as_payload(self):
        record = self._scope()
        return {'run_ref': record.public_id, 'monitor_ref': record.monitor_id.public_id, 'thread_ref': record.thread_ref,
            'status': record.status, 'facts': record.facts, 'facts_hash': record.facts_hash, 'profile': record.profile,
            'sdk_versions': record.sdk_versions, 'execution_kind': record.execution_kind, 'result': record.result or None,
            'decision_protocol': record.decision_protocol,
            'effect_receipt': record.effect_receipt or None, 'budget': record._budget(), 'boundary': dict(BOUNDARY)}

    def _decision_ready(self, payload):
        required = {'monitor_ref', 'facts_hash', 'lines', 'summary', 'evidence_refs'}
        reference = self.monitor_id.public_id
        decision, tool = payload, 'PortfolioDecision'
        if self.decision_protocol == protocol.CURRENT:
            try:
                decision = protocol.with_context(payload, PORTFOLIO_KEYS,
                    {'monitor_ref': reference, 'facts_hash': self.facts_hash, 'evidence_refs': [reference]})
            except ValueError:
                raise ControlError('invalid_portfolio_decision', 422) from None
            tool = PORTFOLIO_TOOL
        if (not isinstance(decision, dict) or set(decision) != required or decision['monitor_ref'] != reference
                or decision['facts_hash'] != self.facts_hash or not isinstance(decision['lines'], list)
                or not isinstance(decision['summary'], str) or not 1 <= len(decision['summary']) <= 1000
                or decision['evidence_refs'] != [reference]):
            raise ControlError('invalid_portfolio_decision', 422)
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
        monitor = record.monitor_id._worker_scope()
        monitor._effect_guard()
        if digest(monitor._portfolio_facts()) != record.facts_hash:
            raise ControlError('portfolio_facts_changed')
        facts = record.facts
        pending = [{'line_ref': item['line_ref'], 'needed_qty': item['needed_qty'], 'line_cap': int(item['line_cap_minor']),
            'candidates': [{'supplier_id': c['supplier_id'], 'unit_price_minor': int(c['unit_price_minor']),
                            'selectable': c['selectable']} for c in item['candidates']],
            # Facts of a blocked goal never reach a decision, so a line that is here may be replanned.
            **({'replan': {'blocker': None, 'release_minor': int(item['replan']['release_minor'])}}
               if item.get('replan') else {})} for item in facts['lines']]
        plan = rule(contract.validate_allocation, pending, decision['lines'],
                    int(facts['shared_budget']['remaining_minor']), facts['order_slots'])
        created = record._create_goals(monitor, plan)
        post = monitor._portfolio_facts()
        monitor._set({'last_portfolio_hash': digest(post)})
        receipt = {'run_ref': record.public_id, 'monitor_ref': monitor.public_id, 'orders': created, 'holds': plan['holds'],
            'facts_before_hash': record.facts_hash, 'facts_after_hash': digest(post),
            'recorded_at': iso(now(self.env)), 'boundary': dict(BOUNDARY)}
        record._set({'result': decision, 'effect_receipt': receipt})
        record._event('portfolio.decision_applied', {'run_ref': record.public_id, 'monitor_ref': monitor.public_id,
            'orders': created, 'holds': plan['holds'], 'receipt_hash': digest(receipt)})
        return receipt

    def _create_goals(self, monitor, plan):
        """Create the ordered goals, reserve their budget and record the held lines; one transaction."""
        record = self
        owner_env = record.with_user(monitor.owner_id).with_context(
            allowed_company_ids=[monitor.company_id.id]).with_company(monitor.company_id).env
        lines = {line.public_id: line for line in monitor.line_ids}
        # A replan retires its old goal first, so the purchase is cancelled and the budget is released
        # before the replacement reserves anything; the hold ledger is read only after that.
        retired = {order['line_ref']: lines[order['line_ref']]._supersede(record)
                   for order in plan['orders'] if order['kind'] == 'replan'}
        shared, holds, current, created = int(monitor.shared_budget_minor), monitor._hold_pairs(), now(self.env), []
        for order in plan['orders']:
            line = lines[order['line_ref']]
            generation = line.generation + 1
            task = owner_env[TASK]._new(line.environment_id, line.target_qty, line.budget_minor,
                current + timedelta(hours=2), 'monitor:' + line.public_id + ':' + str(generation))
            values = {'monitor_line_id': line.id, 'monitor_generation': generation,
                'selected_supplier_id': order['supplier_id'], 'selected_unit_price_minor': str(order['unit_price_minor']),
                'portfolio_run_id': record.id, 'portfolio_priority': order['priority']}
            old = retired.get(order['line_ref'])
            if old:
                values.update(replan_of_id=old['task'].id, replan_attempt=old['task'].replan_attempt + 1)
            task._set(values)
            if not contract.can_reserve(shared, holds, order['cost_minor']):
                raise ControlError('shared_budget_exhausted')
            self.env[HOLD]._reserve(monitor, task, order['cost_minor'])
            holds.append(('reserved', order['cost_minor']))
            # The stock is read again, because a replan has just cancelled the purchase that was counted as incoming.
            observed = {key: value for key, value in (line.observed or {}).items() if key != 'replan'}
            line._set({'current_task_id': task.id, 'generation': generation, 'held_reason': False,
                'observed': dict(observed, state='active', task_ref=task.public_id, generation=generation,
                                 inventory=line._product_row()['inventory'])})
            entry = {'line_ref': line.public_id, 'task_ref': task.public_id, 'supplier_id': order['supplier_id'],
                'quantity': order['quantity'], 'unit_price_minor': str(order['unit_price_minor']),
                'cost_minor': str(order['cost_minor']), 'priority': order['priority'], 'kind': order['kind']}
            if old:
                entry.update(replaces_task_ref=old['task'].public_id, cancelled_purchase=old['cancelled_purchase'],
                             released_minor=old['released_minor'])
            created.append(entry)
        for item in plan['holds']:
            line = lines[item['line_ref']]
            line._set({'held_reason': item['hold_reason'],
                'observed': dict(line.observed or {}, state='portfolio_held', hold_reason=item['hold_reason'])})
        return created

    def _verify_effect(self):
        receipt = self.effect_receipt
        if not receipt:
            raise ControlError('portfolio_effect_receipt_required')
        for order in receipt['orders']:
            task = self.env[TASK].search([('public_id', '=', order['task_ref'])], limit=1)
            if (not task or task.portfolio_run_id != self or task.selected_supplier_id.id != order['supplier_id']
                    or not task.budget_hold_id):
                raise ControlError('portfolio_effect_changed')
            if order.get('kind') == 'replan':
                old = self.env[TASK].search([('public_id', '=', order['replaces_task_ref'])], limit=1)
                purchase = old.purchase_id.sudo()
                if (not old or task.replan_of_id != old or old.monitor_line_id != task.monitor_line_id
                        or task.replan_attempt != old.replan_attempt + 1 or old.status not in ('cancelled', 'failed')
                        or (purchase and purchase.state != 'cancel')):
                    raise ControlError('portfolio_effect_changed')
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
        record._set({'status': status, 'result': result, 'finished_at': now(self.env)})
        return record

    @atomic
    def _recover(self):
        record = self._owned()
        record._verify_effect()
        if record.status == 'running':
            record._finish('verified', record._submitted_result())
            record._event('portfolio.committed_effect_recovered', {'run_ref': record.public_id,
                'monitor_ref': record.monitor_id.public_id})
        return record


class PortfolioCall(models.Model):
    _name = 'smb.replenishment.portfolio.call'
    _inherit = 'smb.inference.call'
    _description = 'Portfolio inference reservation and usage'

    run_id = fields.Many2one(RUN, required=True, readonly=True, check_company=True, ondelete='restrict')
    status = fields.Selection([('held', '사용량 예약'), ('settled', '사용량 정산'), ('unknown', '사용량 확인 필요')],
                              required=True, readonly=True, string='사용량 상태')


class PortfolioEvent(models.Model):
    _inherit = 'smb.control.event'

    portfolio_run_id = fields.Many2one(RUN, readonly=True, check_company=True, ondelete='restrict')

    def _make(self, store, values):
        reference = values.get('payload', {}).get('run_ref')
        if values.get('kind', '').startswith('portfolio.') and reference:
            run = self.env[RUN].search([('public_id', '=', reference)], limit=1)
            if not run or run.store_id != store:
                raise ControlError('portfolio_trace_scope', 403)
            values = dict(values, portfolio_run_id=run.id)
        return super()._make(store, values)
