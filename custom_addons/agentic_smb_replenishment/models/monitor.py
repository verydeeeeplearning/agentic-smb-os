from datetime import timedelta
from uuid import uuid4

from odoo import api, fields, models

from odoo.addons.agentic_smb.api.records import ControlError, atomic, digest, iso, lookup, money, now, remember, role
from odoo.addons.agentic_smb.api.records import LIMITS
from .. import portfolio_contract as contract
from .budget import rule
from .replenishment import BOUNDARY, CUSTOMER, VIRTUAL, quantity, read_stock


MANAGER = 'agentic_smb_replenishment.group_replenishment_manager'
WORKER = 'agentic_smb_replenishment.group_replenishment_worker'
HOLD = 'smb.replenishment.budget.hold'
RUN = 'smb.replenishment.portfolio.run'
MAX_SHARED_BUDGET = 1000000000
MAX_PORTFOLIO_COST = 1000000
INTERVAL = LIMITS['monitor.interval_seconds']
MAX_TASKS = LIMITS['monitor.max_tasks']
PORTFOLIO_LINES = 6  # keeps the frozen facts inside the model input limit
PORTFOLIO_RETRY_SECONDS = 300  # a failed decision on unchanged facts is not repeated sooner, so one fault cannot burn the model budget
PENDING = ('awaiting_portfolio', 'portfolio_held', 'awaiting_replan')
HELD_REASONS = [('budget_limited', '공동 예산 부족'), ('no_available_supplier', '선택 가능한 공급자 없음'),
                ('line_cap_exceeded', '상품별 발주 한도 초과'), ('task_limit', '자동 업무 상한'),
                ('owner_review', '점주 확인 필요'), ('replan_limit', '재계획 상한 도달')]
REPLAN_FACTS = ('task_ref', 'reason', 'previous_supplier_id', 'attempt', 'purchase_state', 'ordered_qty', 'release_minor')
STATES = [('not_scanned', '감시 시작 전'), ('healthy', '재고 충분'), ('shortage', '재고 부족'),
    ('active', 'Agent 판단 대기'), ('waiting', '입고·결과 확인 대기'), ('recovering', '저장된 실행 확인 중'),
    ('failed', '실패 사유 확인 필요'), ('cancelled', '업무 중지'), ('usage_unresolved', '모델 사용량 확인 대기'),
    ('external_task', '기존 별도 업무 진행 중'),
    ('external_incoming', '별도 예정 입고 확인 필요'), ('limit_reached', '자동 업무 생성 상한 도달'),
    ('shared_budget_blocked', '공동 예산 부족으로 대기'), ('awaiting_portfolio', '포트폴리오 판단 대기'),
    ('portfolio_held', '포트폴리오 판단으로 보류'), ('awaiting_replan', '대안 공급자 판단 대기'), ('read_failed', '재고 읽기 실패')]


class ReplenishmentMonitor(models.Model):
    _name = 'smb.replenishment.monitor'
    _inherit = 'smb.control.record'
    _description = 'Owner-delegated continuous virtual inventory monitor'
    _rec_name = 'name'

    name = fields.Char(required=True, readonly=True, string='재고 감시 이름')
    owner_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict', string='위임자')
    worker_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict', string='실행 계정')
    enabled = fields.Boolean(readonly=True, string='자동 감시 사용')
    interval_seconds = fields.Integer(required=True, readonly=True, string='확인 주기(초)')
    max_tasks = fields.Integer(required=True, readonly=True, string='누적 자동 업무 상한')
    shared_budget_minor = fields.Char(required=True, readonly=True, default='0', string='공동 발주 예산(KRW)')
    portfolio_cost_limit_micro = fields.Integer(required=True, readonly=True, default=0,
                                                string='공동 재고 판단의 모델 비용 한도(백만분의 1달러)')
    last_portfolio_hash = fields.Char(readonly=True)
    portfolio_run_ids = fields.One2many(RUN, 'monitor_id', readonly=True, string='포트폴리오 판단 내역')
    hold_ids = fields.One2many(HOLD, 'monitor_id', readonly=True, string='공동 예산 보유 내역')
    budget_reserved_minor = fields.Char(compute='_compute_budget', string='예약 중인 예산(KRW)')
    budget_committed_minor = fields.Char(compute='_compute_budget', string='발주 확정 예산(KRW)')
    budget_remaining_minor = fields.Char(compute='_compute_budget', string='남은 공동 예산(KRW)')
    created_tasks = fields.Integer(compute='_compute_created_tasks', string='생성한 업무 수')
    task_ids = fields.Many2many('smb.replenishment.task', compute='_compute_task_history', string='자동 업무 이력')
    monitor_thread_ref = fields.Char(required=True, readonly=True, string='감시 연결 참조')
    last_scan_at = fields.Datetime(readonly=True, string='최근 확인 시각')
    next_scan_at = fields.Datetime(readonly=True, string='다음 확인 시각')
    epoch = fields.Integer(required=True, readonly=True, default=0)
    policy_revision = fields.Integer(required=True, readonly=True, default=0, string='감시 위임 차수')
    line_ids = fields.One2many('smb.replenishment.monitor.line', 'monitor_id', readonly=True, string='감시 상품')
    last_snapshot = fields.Json(readonly=True, string='최근 상품별 확인 기록')

    @api.depends('line_ids.task_ids')
    def _compute_created_tasks(self):
        for record in self:
            record.created_tasks = record._task_count()

    @api.depends('line_ids.task_ids')
    def _compute_task_history(self):
        for record in self:
            record.task_ids = record.line_ids.task_ids

    def _task_count(self):
        return self.env['smb.replenishment.task'].search_count([('monitor_line_id.monitor_id', '=', self.id)])

    @api.depends('shared_budget_minor', 'hold_ids.state', 'hold_ids.amount_minor')
    def _compute_budget(self):
        for record in self:
            summary = record._budget_summary()
            record.budget_reserved_minor = summary['reserved_minor']
            record.budget_committed_minor = summary['committed_minor']
            record.budget_remaining_minor = summary['remaining_minor']

    def _hold_pairs(self, exclude=None):
        holds = self.env[HOLD].search([('monitor_id', '=', self.id)])
        return [(hold.state, int(hold.amount_minor)) for hold in holds if hold != exclude]

    def _budget_remaining(self):
        return contract.remaining(int(self.shared_budget_minor), self._hold_pairs())

    def _budget_summary(self):
        shared = int(self.shared_budget_minor)
        if not shared:
            return {'total_minor': '0', 'reserved_minor': '0', 'committed_minor': '0', 'remaining_minor': '0'}
        holds = self._hold_pairs()
        return {'total_minor': str(shared), 'remaining_minor': str(contract.remaining(shared, holds)),
            'reserved_minor': str(sum(amount for state, amount in holds if state == 'reserved')),
            'committed_minor': str(sum(amount for state, amount in holds if state == 'committed'))}

    def _portfolio_used(self):
        return sum(run._budget()['used_or_held_micro_usd'] for run in self.env[RUN].search([('monitor_id', '=', self.id)]))

    def _portfolio_summary(self):
        monitor = self
        pending = sum(1 for line in monitor.line_ids if (line.observed or {}).get('state') in PENDING)
        enabled = bool(monitor.portfolio_cost_limit_micro)
        running = self.env[RUN].search([('monitor_id', '=', monitor.id), ('status', '=', 'running')], limit=1) if enabled else None
        return {'enabled': enabled, 'cost_limit_micro': monitor.portfolio_cost_limit_micro,
                'used_or_held_micro': monitor._portfolio_used() if enabled else 0, 'pending_lines': pending,
                'active_run_ref': running.public_id if running else None}

    def _portfolio_facts(self):
        """Current facts of every product waiting for a portfolio decision, read fresh from native stock."""
        monitor = self._scope()
        lines = []
        for line in monitor.line_ids.sorted('id'):
            if (line.observed or {}).get('state') not in PENDING:
                continue
            row = line._product_row()
            inventory = row['inventory']
            replan = line._replan_view()
            if replan and replan['blocker']:
                continue  # the server already left this goal to the owner, so the model has nothing to choose
            if not replan and (inventory['free'] >= int(line.reorder_point) or inventory['incoming']):
                continue  # the next scan will report it as healthy or externally covered
            item = {'line_ref': line.public_id, 'environment_ref': row['environment_ref'],
                'product_name': row['product_name'], 'inventory': inventory, 'reorder_point': int(line.reorder_point),
                'target': int(line.target_qty), 'needed_qty': max(int(line.target_qty) - inventory['free'], 0),
                'line_cap_minor': line.budget_minor, 'candidates': line.environment_id._supplier_candidates()}
            if replan:
                # The old purchase is cancelled first, so the supplier that failed it can not be chosen again.
                item['candidates'] = [c for c in item['candidates'] if c['supplier_id'] != replan['previous_supplier_id']]
                item['replan'] = {key: replan[key] for key in REPLAN_FACTS}
            lines.append(item)
        summary = monitor._budget_summary()
        return {'monitor_ref': monitor.public_id, 'order_slots': max(monitor.max_tasks - monitor._task_count(), 0),
                'shared_budget': {'total_minor': summary['total_minor'], 'remaining_minor': summary['remaining_minor']},
                'lines': lines[:PORTFOLIO_LINES], 'boundary': dict(BOUNDARY)}

    @atomic
    def _portfolio_start(self, sdk_versions, key, execution_kind='real'):
        monitor = self._worker_scope()
        if not monitor.portfolio_cost_limit_micro:
            raise ControlError('portfolio_not_enabled', 403)
        if not isinstance(sdk_versions, dict) or len(str(sdk_versions)) > 4000 or execution_kind not in ('real', 'stub'):
            raise ControlError('invalid_run_configuration', 422)
        monitor._effect_guard()
        route = 'replenishment.portfolio.start:' + monitor.public_id
        cached, kh, rh = lookup(self.env, route, key, [sdk_versions, execution_kind])
        if cached:
            return self.env[RUN].search([('public_id', '=', cached.response_payload['run_ref'])], limit=1)
        runs = self.env[RUN].search([('monitor_id', '=', monitor.id)])
        if runs.filtered(lambda run: run.status == 'running'):
            raise ControlError('portfolio_run_in_progress')
        if runs.mapped('call_ids').filtered(lambda call: call.status != 'settled' or call.overrun):
            raise ControlError('model_usage_unresolved')
        facts = monitor._portfolio_facts()
        if not facts['lines']:
            raise ControlError('portfolio_not_due')
        if digest(facts) == monitor.last_portfolio_hash:
            raise ControlError('portfolio_decision_not_due')
        latest = runs.sorted('id', reverse=True)[:1]
        if (latest.status == 'failed' and latest.facts_hash == digest(facts) and latest.finished_at
                and latest.finished_at + timedelta(seconds=PORTFOLIO_RETRY_SECONDS) > now(self.env)):
            raise ControlError('portfolio_decision_not_due')
        run = self.env[RUN]._begin(monitor, facts, sdk_versions, execution_kind)
        remember(self.env, monitor.store_id, route, kh, rh, {'run_ref': run.public_id})
        return run

    def _owner_authorized(self):
        owner = self.owner_id.sudo()
        return bool(owner.active and owner in self.store_id.sudo().member_ids and self.company_id in owner.company_ids
                    and owner.with_user(owner).has_group(MANAGER))

    def _manager_scope(self):
        role(self.env, MANAGER)
        record = self._scope(active=True)
        if record.owner_id != self.env.user or not record._owner_authorized():
            raise ControlError('monitor_owner_required', 403)
        return record

    def _worker_scope(self):
        role(self.env, WORKER)
        record = self._scope(active=True)
        if record.worker_id != self.env.user:
            raise ControlError('monitor_worker_required', 403)
        return record

    @atomic
    def _create_monitor(self, name, lines, interval_seconds, max_tasks, worker, key, shared_budget_minor='0',
                        portfolio_cost_limit_micro=0):
        role(self.env, MANAGER)
        if (not isinstance(name, str) or not name.strip() or len(name) > LIMITS['text.max_chars']
                or not isinstance(lines, list) or not 1 <= len(lines) <= 20
                or type(interval_seconds) is not int or not INTERVAL['min'] <= interval_seconds <= INTERVAL['max']
                or type(max_tasks) is not int or not MAX_TASKS['min'] <= max_tasks <= MAX_TASKS['max']
                or getattr(worker, '_name', None) != 'res.users' or len(worker) != 1):
            raise ControlError('invalid_monitor_policy', 422)
        # Zero keeps the per-product behavior; a positive value is one ceiling shared by every product.
        shared = money(shared_budget_minor, zero=True)
        if shared > MAX_SHARED_BUDGET:
            raise ControlError('invalid_monitor_policy', 422)
        # A portfolio decision spends the shared budget, so it cannot exist without one.
        limit = portfolio_cost_limit_micro
        if type(limit) is not int or not 0 <= limit <= MAX_PORTFOLIO_COST or (limit and not shared):
            raise ControlError('invalid_monitor_policy', 422)
        worker = worker.sudo()
        if not worker.active or not worker.with_user(worker).has_group(WORKER):
            raise ControlError('monitor_worker_required', 403)
        policies, environments = [], self.env['smb.replenishment.environment']
        for item in lines:
            if not isinstance(item, dict) or set(item) != {'environment_ref', 'reorder_point', 'target_qty', 'budget_minor'}:
                raise ControlError('invalid_monitor_policy', 422)
            environment = environments.search([('public_id', '=', item['environment_ref'])], limit=1)
            if not environment:
                raise ControlError('monitor_environment_scope', 403)
            environment = environment._validate()
            if environment.owner_id != self.env.user:
                raise ControlError('monitor_owner_required', 403)
            if limit and environment.mode != VIRTUAL:
                raise ControlError('invalid_monitor_policy', 422)  # a portfolio decision serves virtual environments only
            reorder, target, budget = quantity(item['reorder_point']), quantity(item['target_qty']), money(item['budget_minor'])
            if reorder > target or budget > LIMITS['replenishment.max_budget_minor']:
                raise ControlError('invalid_monitor_policy', 422)
            if environment in environments:
                raise ControlError('monitor_environment_already_bound')
            environments |= environment
            policies.append((environment, item))
        first = environments[0]
        if any(e.store_id != first.store_id or e.company_id != first.company_id or e.mode != first.mode for e in environments):
            raise ControlError('monitor_environment_scope', 403)
        if worker not in first.store_id.sudo().member_ids or first.company_id not in worker.company_ids:
            raise ControlError('monitor_worker_required', 403)
        # The budget joins the idempotency body only when set, so earlier registrations replay unchanged.
        cached, kh, rh = lookup(self.env, 'replenishment.monitor.register', key,
            [name, lines, interval_seconds, max_tasks, worker.id] + ([shared_budget_minor] if shared else [])
            + ([limit] if limit else []))
        if cached:
            return self.search([('public_id', '=', cached.response_payload['monitor_ref'])], limit=1)._manager_scope()
        if self.env['smb.replenishment.monitor.line'].search_count([('environment_id', 'in', environments.ids)]):
            raise ControlError('monitor_environment_already_bound')
        monitor = self._make(first.store_id, {'name': name.strip(), 'owner_id': self.env.uid, 'worker_id': worker.id,
            'interval_seconds': interval_seconds, 'max_tasks': max_tasks, 'shared_budget_minor': str(shared),
            'portfolio_cost_limit_micro': limit, 'monitor_thread_ref': str(uuid4())})
        if not monitor._owner_authorized():
            raise ControlError('monitor_owner_required', 403)
        for environment, item in policies:
            self.env['smb.replenishment.monitor.line']._make(first.store_id, {'monitor_id': monitor.id,
                'environment_id': environment.id, 'reorder_point': item['reorder_point'],
                'target_qty': item['target_qty'], 'budget_minor': item['budget_minor']})
        remember(self.env, first.store_id, 'replenishment.monitor.register', kh, rh, {'monitor_ref': monitor.public_id})
        monitor._event('replenishment.monitor_registered', {'monitor_ref': monitor.public_id,
            'monitor_thread_ref': monitor.monitor_thread_ref, 'product_count': len(lines), 'max_tasks': max_tasks,
            'shared_budget_minor': str(shared), 'portfolio_cost_limit_micro': limit})
        return monitor

    @atomic
    def _register_customer_monitor(self, environment, *, name, reorder_point, target_qty, budget_minor, interval_seconds, max_tasks, worker):
        """Watch one customer environment and switch the monitor on, or return the monitor that is there with the same policy.

        The caller owns the environment. A monitor of that environment with another policy is refused and nothing is changed."""
        role(self.env, MANAGER)
        environment = environment.with_env(self.env)._validate(mode=CUSTOMER)
        if environment.owner_id != self.env.user:
            raise ControlError('monitor_owner_required', 403)
        line = self.env['smb.replenishment.monitor.line'].search([('environment_id', '=', environment.id)], limit=1)
        if line:
            monitor = line.monitor_id
            # The owner needs no comparing: only the owner of the environment, who is the caller, can have made its monitor.
            if (len(monitor.line_ids), monitor.worker_id, monitor.interval_seconds, monitor.max_tasks, monitor.shared_budget_minor,
                    monitor.portfolio_cost_limit_micro, line.reorder_point, line.target_qty, line.budget_minor) != (
                    1, worker, interval_seconds, max_tasks, '0', 0, reorder_point, target_qty, budget_minor):
                raise ControlError('monitor_exists_with_other_policy')
            if not monitor.enabled:
                monitor._enable()
            return monitor, False
        monitor = self._create_monitor(name, [{'environment_ref': environment.public_id, 'reorder_point': reorder_point,
            'target_qty': target_qty, 'budget_minor': budget_minor}], interval_seconds, max_tasks, worker,
            'register:' + environment.public_id)
        monitor._enable()
        return monitor, True

    @atomic
    def _enable(self):
        monitor = self._manager_scope()
        monitor._lock()
        for line in monitor.line_ids:
            line.environment_id._validate()
        monitor._set({'enabled': True, 'next_scan_at': now(self.env), 'epoch': monitor.epoch + 1,
                      'policy_revision': monitor.policy_revision + (0 if monitor.enabled else 1)})
        return monitor

    @atomic
    def _disable(self):
        monitor = self._manager_scope()
        monitor._lock()
        monitor._set({'enabled': False, 'next_scan_at': False, 'epoch': monitor.epoch + 1})
        return monitor

    def _effect_guard(self):
        monitor = self._scope(active=True)
        monitor._lock()
        if not monitor.enabled or not monitor._owner_authorized():
            raise ControlError('monitor_authorization_revoked', 403)
        # Fence a waiting Repeatable Read request against a concurrent policy stop.
        monitor._set({'epoch': monitor.epoch + 1})
        return monitor

    @api.model
    def _enabled_list(self):
        """The monitors a monitor service has to scan for the calling worker: switched on and assigned to that account. Only reads."""
        role(self.env, WORKER)
        monitors = self.search([('enabled', '=', True), ('worker_id', '=', self.env.uid)], order='id')
        return {'monitors': [{'monitor_ref': monitor.public_id, 'interval_seconds': monitor.interval_seconds} for monitor in monitors]}

    @atomic
    def _scan(self):
        monitor = self._worker_scope()
        monitor._lock()
        current = now(self.env)
        if (not monitor.enabled or not monitor._owner_authorized()
                or (monitor.next_scan_at and monitor.next_scan_at > current)):
            return monitor._as_payload()
        monitor._set({'epoch': monitor.epoch + 1})
        count, products = monitor._task_count(), []
        shared = int(monitor.shared_budget_minor)
        holds = monitor._hold_pairs() if shared else []
        for line in monitor.line_ids.sorted('id'):
            row = line._read_row()
            task = line.current_task_id
            if row['state'] == 'read_failed':
                # One product that cannot be read does not stop the others; it is recorded once for as long as the reason stays the same.
                if (line.observed or {}).get('error') != row['error']:
                    monitor._event('replenishment.monitor_line_failed', {'monitor_ref': monitor.public_id,
                        'monitor_thread_ref': monitor.monitor_thread_ref, 'line_ref': line.public_id, 'error': row['error']})
            elif task and task.run_ids.filtered(lambda r: r.status == 'running'):
                row['state'] = 'recovering'
            elif task and task.run_ids.mapped('call_ids').filtered(lambda c: c.status != 'settled' or c.overrun):
                row['state'] = 'usage_unresolved'
            elif monitor.portfolio_cost_limit_micro and task and (replan := line._replan_view()):
                # A goal whose supplier plan failed: the server records what it may not decide, the model decides the rest.
                blocker_reason = contract.BLOCKER_HOLD.get(replan['blocker'])
                if blocker_reason and line.held_reason != blocker_reason:
                    line._set({'held_reason': blocker_reason})
                elif not blocker_reason and line.held_reason in contract.BLOCKER_HOLD.values():
                    line._set({'held_reason': False})
                row.update(state='portfolio_held' if line.held_reason else 'awaiting_replan',
                           replan={key: replan[key] for key in ('reason', 'blocker', 'task_ref')})
            elif task and task.status in ('active', 'waiting', 'failed', 'cancelled'):
                row['state'] = task.status
                if line.held_reason:
                    line._set({'held_reason': False})
            elif row['inventory']['free'] >= int(line.reorder_point):
                row['state'] = 'healthy'
                if line.held_reason:
                    line._set({'held_reason': False})
            elif self.env['smb.replenishment.task'].search_count([
                    ('environment_id', '=', line.environment_id.id), ('status', 'in', ['active', 'waiting'])]):
                row['state'] = 'external_task'
            elif row['inventory']['incoming']:
                row['state'] = 'external_incoming'
            elif count >= monitor.max_tasks:
                row['state'] = 'limit_reached'
            elif monitor.portfolio_cost_limit_micro:
                row['state'] = 'portfolio_held' if line.held_reason else 'awaiting_portfolio'
            elif shared and not contract.can_reserve(shared, holds, line._reservation_amount(row['inventory'])):
                row['state'] = 'shared_budget_blocked'
            else:
                generation = line.generation + 1
                owner_env = self.with_user(monitor.owner_id).with_context(
                    allowed_company_ids=[monitor.company_id.id]).with_company(monitor.company_id).env
                task = owner_env['smb.replenishment.task']._new(line.environment_id, line.target_qty, line.budget_minor,
                    current + timedelta(hours=line.environment_id._deadline_hours()), 'monitor:' + line.public_id + ':' + str(generation))
                task._set({'monitor_line_id': line.id, 'monitor_generation': generation})
                line._set({'current_task_id': task.id, 'generation': generation})
                if shared:
                    amount = line._reservation_amount(row['inventory'])
                    self.env[HOLD]._reserve(monitor, task, amount)
                    holds.append(('reserved', amount))
                count += 1
                row.update(state='active', task_ref=task.public_id, generation=generation)
                monitor._event('replenishment.monitor_task_discovered', {'monitor_ref': monitor.public_id,
                    'monitor_thread_ref': monitor.monitor_thread_ref, 'line_ref': line.public_id,
                    'generation': generation, 'task_ref': task.public_id, 'goal_thread_ref': task.goal_thread_ref,
                    'inventory': row['inventory'], 'target_qty': line.target_qty})
            line._set({'observed': row})
            products.append(row)
        if monitor.last_snapshot != products:
            monitor._event('replenishment.monitor_scan', {'monitor_ref': monitor.public_id,
                'monitor_thread_ref': monitor.monitor_thread_ref, 'products': products, 'created_tasks': count})
        monitor._set({'last_scan_at': current, 'next_scan_at': current + timedelta(seconds=monitor.interval_seconds),
                      'last_snapshot': products})
        return monitor._as_payload()

    def _as_payload(self):
        monitor = self._scope()
        tasks = monitor.line_ids.mapped('current_task_id')
        queue = tasks.filtered(lambda t: t.status in ('active', 'waiting') or t.run_ids.filtered(lambda r: r.status == 'running'))
        return {'monitor_ref': monitor.public_id, 'monitor_thread_ref': monitor.monitor_thread_ref,
            'enabled': monitor.enabled, 'authorized': monitor._owner_authorized(), 'interval_seconds': monitor.interval_seconds,
            'max_tasks': monitor.max_tasks, 'created_tasks': monitor._task_count(), 'epoch': monitor.epoch,
            'shared_budget': monitor._budget_summary(), 'portfolio': monitor._portfolio_summary(),
            'policy_revision': monitor.policy_revision,
            'maximum_model_exposure_micro_usd': monitor.max_tasks * LIMITS['inference.goal_cost_limit_micro_usd'],
            'last_scan_at': iso(monitor.last_scan_at), 'next_scan_at': iso(monitor.next_scan_at),
            'products': [line.observed or line._read_row() for line in monitor.line_ids.sorted('id')],
            'task_refs': queue.mapped('public_id'), 'boundary': monitor._boundary()}

    def _boundary(self):
        return self.line_ids[:1].environment_id._boundary()

    def action_enable(self):
        self._enable()

    def action_disable(self):
        self._disable()


class ReplenishmentMonitorLine(models.Model):
    _name = 'smb.replenishment.monitor.line'
    _inherit = 'smb.control.record'
    _description = 'Immutable per-product inventory threshold delegated to one monitor'
    _rec_name = 'environment_id'

    monitor_id = fields.Many2one('smb.replenishment.monitor', required=True, readonly=True, check_company=True, ondelete='restrict')
    environment_id = fields.Many2one('smb.replenishment.environment', required=True, readonly=True, check_company=True, ondelete='restrict', string='감시 상품 환경')
    reorder_point = fields.Char(required=True, readonly=True, string='보충 시작 재고')
    target_qty = fields.Char(required=True, readonly=True, string='목표 재고')
    budget_minor = fields.Char(required=True, readonly=True, string='업무별 발주 허용액(KRW)')
    generation = fields.Integer(required=True, readonly=True, default=0, string='업무 차수')
    current_task_id = fields.Many2one('smb.replenishment.task', readonly=True, check_company=True, ondelete='restrict', string='현재 재고 업무')
    task_ids = fields.One2many('smb.replenishment.task', 'monitor_line_id', readonly=True)
    observed = fields.Json(readonly=True)
    held_reason = fields.Selection(HELD_REASONS, readonly=True, string='포트폴리오 보류 사유')
    current_priority = fields.Integer(related='current_task_id.portfolio_priority', string='포트폴리오 우선순위')
    current_supplier_id = fields.Many2one(related='current_task_id.selected_supplier_id', string='고른 공급자')
    current_replan_attempt = fields.Integer(related='current_task_id.replan_attempt', string='재계획 횟수')
    state = fields.Selection(STATES, compute='_compute_observed', string='상품별 상태')
    onhand_qty = fields.Char(compute='_compute_observed', string='현재 재고')
    free_qty = fields.Char(compute='_compute_observed', string='사용 가능한 재고')
    incoming_qty = fields.Char(compute='_compute_observed', string='예정 입고')
    _environment_unique = models.Constraint('UNIQUE(environment_id)', 'This environment is already bound to an inventory monitor.')

    @api.depends('observed')
    def _compute_observed(self):
        for line in self:
            row = line.observed or {}
            inventory = row.get('inventory', {})
            line.state = row.get('state', 'not_scanned')
            line.onhand_qty = str(inventory.get('onhand', ''))
            line.free_qty = str(inventory.get('free', ''))
            line.incoming_qty = str(inventory.get('incoming', ''))

    def _reservation_amount(self, inventory):
        """Value a new task for this product may need, never above its own per-task ceiling."""
        line = self
        needed = max(int(line.target_qty) - inventory['free'] - inventory['incoming'], 0)
        return rule(contract.reservation_amount, needed, int(line.environment_id.unit_price_minor), int(line.budget_minor))

    def _row_base(self):
        """The keys that every product row has, whether the stock of the line could be read or not. The caller has scoped the line."""
        return {'line_ref': self.public_id, 'environment_ref': self.environment_id.public_id,
            'reorder_point': int(self.reorder_point), 'target': int(self.target_qty), 'budget': self.budget_minor,
            'state': 'not_scanned', 'task_ref': self.current_task_id.public_id or None, 'generation': self.generation}

    def _product_row(self):
        line = self._scope(active=True)
        environment = line.environment_id._validate()
        product = environment.product_id.sudo().with_company(line.company_id).with_context(warehouse_id=environment.warehouse_id.id)
        return dict(line._row_base(), product_name=product.display_name, inventory=read_stock(product, environment.mode))

    def _read_row(self):
        """The product row of this line, or a `read_failed` row that names why its stock could not be read.

        A refusal of the module (stock that is not a whole number, a setup the mode does not accept) stays with this line, so the
        other lines of the monitor are still decided. The reading writes nothing, so there is nothing to undo."""
        line = self._scope(active=True)
        try:
            return line._product_row()
        except ControlError as error:
            return dict(line._row_base(), state='read_failed', error=error.code)

    @atomic
    def _reopen(self):
        """The owner lets the line start a goal again after the goal it had ended as failed or cancelled.

        The ended goal stays in the history. The next scan starts a new goal only if the stock is still short, so a reopened line
        never orders by itself: an owner who declined or let a purchase expire decides here that the Agent may ask again."""
        role(self.env, MANAGER)
        line = self._scope(active=True)
        monitor = line.monitor_id._manager_scope()
        monitor._lock()
        task = line.current_task_id
        if task.status not in ('failed', 'cancelled'):
            raise ControlError('monitor_line_not_reopenable', 409)
        line._set({'current_task_id': False, 'held_reason': False})
        monitor._set({'epoch': monitor.epoch + 1, 'next_scan_at': now(self.env)})
        monitor._event('replenishment.monitor_line_reopened', {'monitor_ref': monitor.public_id,
            'monitor_thread_ref': monitor.monitor_thread_ref, 'line_ref': line.public_id, 'task_ref': task.public_id,
            'generation': line.generation})
        return line

    def action_reopen(self):
        self._reopen()


class MonitoredReplenishmentTask(models.Model):
    _inherit = 'smb.replenishment.task'

    monitor_line_id = fields.Many2one('smb.replenishment.monitor.line', readonly=True, check_company=True, ondelete='restrict', string='자동 감시 상품')
    monitor_generation = fields.Integer(readonly=True, default=0, string='자동 업무 차수')
    budget_hold_id = fields.Many2one(HOLD, readonly=True, check_company=True, ondelete='restrict', string='공동 예산 보유')
    selected_supplier_id = fields.Many2one('res.partner', readonly=True, check_company=True, ondelete='restrict',
                                           string='포트폴리오가 고른 공급자')
    selected_unit_price_minor = fields.Char(readonly=True, string='고른 공급자의 단가(KRW)')
    portfolio_run_id = fields.Many2one(RUN, readonly=True, check_company=True, ondelete='restrict', string='포트폴리오 판단')
    portfolio_priority = fields.Integer(readonly=True, string='포트폴리오 우선순위')

    def _supplier(self):
        return self.selected_supplier_id.sudo() or super()._supplier()

    def _unit_price(self):
        return self.selected_unit_price_minor or super()._unit_price()

    def _set(self, values):
        result = super()._set(values)
        if values.get('status') in ('succeeded', 'failed', 'cancelled'):
            # Every terminal path writes through this method, so unspent budget is released in one place.
            self.budget_hold_id._settle()
        return result

    def _commit_budget(self, count):
        hold = self.budget_hold_id
        if hold.state == 'reserved' and count:
            hold._commit(count * int(self._unit_price()))

    def _effect_scope(self):
        task = super()._effect_scope()
        if task.monitor_line_id:
            task.monitor_line_id.monitor_id._effect_guard()
        return task

    def _create_purchase(self, count):
        task = self._guard()
        if not task.environment_id.sudo().approval_required:
            # A purchase that waits for the owner keeps its reservation; the approval commits it (`_approve`).
            task._commit_budget(count)
        return super()._create_purchase(count)

    @atomic
    def _start_run(self, sdk_versions, key, execution_kind='real'):
        if self.monitor_line_id:
            self._scope(active=True)._lock()
            self.monitor_line_id.monitor_id._worker_scope()._effect_guard()
        return super()._start_run(sdk_versions, key, execution_kind)

    def _authorized(self):
        return super()._authorized() and (not self.monitor_line_id or (
            self.monitor_line_id.monitor_id.enabled and self.monitor_line_id.monitor_id._owner_authorized()))

    def _guard(self):
        task = super()._guard()
        if task.monitor_line_id:
            task.monitor_line_id.monitor_id._effect_guard()
        return task

    def _facts(self):
        result = super()._facts()
        if self.monitor_line_id:
            line = self.monitor_line_id
            result['monitor'] = {'monitor_ref': line.monitor_id.public_id,
                'monitor_thread_ref': line.monitor_id.monitor_thread_ref, 'line_ref': line.public_id,
                'generation': self.monitor_generation, 'enabled': line.monitor_id.enabled,
                'policy_revision': line.monitor_id.policy_revision}
        return result

    def _decision_due(self, facts):
        if self.reason == 'question_pending' and self.question_id.state == 'open':
            return False
        if self.monitor_line_id:
            if not self.monitor_line_id.monitor_id.enabled or self.run_ids.mapped('call_ids').filtered(lambda c: c.status != 'settled' or c.overrun):
                return False
            if (self.status in ('active', 'waiting') and facts['purchase']['id']
                    and (facts['purchase']['state'] == 'cancel' or facts['purchase']['outstanding_qty'] == 0)
                    and facts['inventory']['free'] < int(self.target_qty)):
                return True
            if (self.last_basis_hash and self.environment_id.sudo().mode == CUSTOMER
                    and self._purchase_in_force(facts) and facts['purchase']['outstanding_qty']):
                # The purchase waits for the owner or the supplier and the Agent can only wait too, so a sale that
                # changes the stock alone opens no decision; it would use a model call and one of the 8 runs of the goal.
                return self.last_basis_hash != self._basis_digest(facts)
            verified = self.run_ids.filtered(lambda r: r.status == 'verified' and r.effect_receipt).sorted('id', reverse=True)[:1]
            if verified:
                baseline = dict(verified.effect_receipt['facts_after'])
                baseline['monitor'] = dict(baseline['monitor'], policy_revision=facts['monitor']['policy_revision'])
                if baseline == facts:
                    return False
        return super()._decision_due(facts)


class MonitoredReplenishmentRun(models.Model):
    _inherit = 'smb.replenishment.run'

    def _trace_context(self):
        result = super()._trace_context()
        if self.task_id.monitor_line_id:
            line = self.task_id.monitor_line_id
            result.update(monitor_ref=line.monitor_id.public_id, monitor_thread_ref=line.monitor_id.monitor_thread_ref,
                          monitor_line_ref=line.public_id, monitor_generation=self.task_id.monitor_generation,
                          monitor_policy_revision=self.facts.get('monitor', {}).get('policy_revision'))
        return result

    @atomic
    def _finish(self, status, result):
        record = self._owned()
        task = record.task_id
        monitor = task.monitor_line_id.monitor_id
        park = bool(status == 'failed' and record.status == 'running' and not record.effect_receipt
            and task.status in ('active', 'waiting') and monitor
            and (not monitor.enabled or record.facts.get('monitor', {}).get('policy_revision') != monitor.policy_revision)
            and monitor._owner_authorized() and task.authorization_active and task.due_at > now(self.env))
        active_key = task.active_key
        previous_reason = task.reason
        previous_facts_hash = task.last_facts_hash
        finished = super()._finish(status, result)
        if park:
            task._set({'status': 'waiting', 'reason': previous_reason, 'active_key': active_key,
                       'last_facts_hash': previous_facts_hash, 'next_action_at': False})
            record._event('replenishment.monitor_task_parked', {'monitor_ref': monitor.public_id,
                'monitor_thread_ref': monitor.monitor_thread_ref, 'task_ref': task.public_id,
                'run_ref': record.public_id, 'reason': 'monitor_paused',
                'unresolved_calls': record._budget()['unresolved_calls']})
        return finished

    def _before_inference_reserve(self, reserved_micro_usd):
        if self.task_id.monitor_line_id:
            monitor = self.task_id.monitor_line_id.monitor_id._worker_scope()
            monitor._effect_guard()
        return super()._before_inference_reserve(reserved_micro_usd)


class ReplenishmentMonitorIntake(models.TransientModel):
    _name = 'smb.replenishment.monitor.intake'
    _description = 'Delegate one virtual store inventory monitor'

    name = fields.Char(required=True, default='가상 환경 상시 재고 감시', string='재고 감시 이름')
    worker_id = fields.Many2one('res.users', required=True, string='실행 계정')
    interval_seconds = fields.Integer(required=True, default=5, string='확인 주기(초)')
    max_tasks = fields.Integer(required=True, default=10, string='누적 자동 업무 상한')
    shared_budget_minor = fields.Char(required=True, default='0', string='공동 발주 예산(KRW)')
    portfolio_cost_limit_micro = fields.Integer(required=True, default=0,
                                                string='공동 재고 판단의 모델 비용 한도(백만분의 1달러)',
                                                help='0으로 두면 공동 재고 판단을 사용하지 않습니다.')
    request_key = fields.Char(required=True, default=lambda self: str(uuid4()))
    line_ids = fields.One2many('smb.replenishment.monitor.intake.line', 'intake_id', string='감시 상품')

    def action_register(self):
        self.ensure_one()
        lines = [{'environment_ref': line.environment_id.public_id, 'reorder_point': line.reorder_point,
                  'target_qty': line.target_qty, 'budget_minor': line.budget_minor} for line in self.line_ids]
        monitor = self.env['smb.replenishment.monitor']._create_monitor(self.name, lines, self.interval_seconds,
            self.max_tasks, self.worker_id, self.request_key, self.shared_budget_minor,
            self.portfolio_cost_limit_micro)
        return {'type': 'ir.actions.act_window', 'name': '상시 재고 감시', 'res_model': monitor._name,
                'res_id': monitor.id, 'view_mode': 'form'}


class ReplenishmentMonitorIntakeLine(models.TransientModel):
    _name = 'smb.replenishment.monitor.intake.line'
    _description = 'Virtual inventory threshold intake row'

    intake_id = fields.Many2one('smb.replenishment.monitor.intake', required=True, ondelete='cascade')
    environment_id = fields.Many2one('smb.replenishment.environment', required=True, string='감시 상품 환경')
    reorder_point = fields.Char(required=True, default='3', string='보충 시작 재고')
    target_qty = fields.Char(required=True, default='12', string='목표 재고')
    budget_minor = fields.Char(required=True, default='20000', string='업무별 발주 허용액(KRW)')
