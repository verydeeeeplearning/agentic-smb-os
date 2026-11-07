import hashlib
import hmac
from datetime import datetime, timedelta
from uuid import uuid4

from odoo import fields, models
from odoo.exceptions import AccessError

from .control_record import BOUNDARY, TARGET, TOOL, BigEpoch, ControlError, atomic, digest, identifier, iso, lookup, money, now, remember, role, signature, token


class SmbGoal(models.Model):
    _name = 'smb.goal'
    _inherit = 'smb.control.record'
    _description = 'I2 durable synthetic goal'
    _order = 'id desc'

    title = fields.Char(required=True, readonly=True)
    intent_ref = fields.Char(required=True, readonly=True)
    input_hash = fields.Char(required=True, readonly=True)
    objective = fields.Json(required=True, readonly=True)
    acceptance_spec = fields.Json(required=True, readonly=True)
    amount_minor = fields.Char(required=True, readonly=True)
    due_at = fields.Datetime(required=True, readonly=True)
    deployment_id = fields.Many2one('smb.agent.deployment', required=True, readonly=True, ondelete='restrict', check_company=True)
    deployment_snapshot_id = fields.Many2one('smb.agent.deployment.snapshot', required=True, readonly=True, ondelete='restrict', check_company=True)
    agent_version_id = fields.Many2one('smb.agent.version', required=True, readonly=True, ondelete='restrict', check_company=True)
    delegation_id = fields.Many2one('smb.delegation', required=True, readonly=True, ondelete='restrict', check_company=True)
    budget_id = fields.Many2one('smb.budget.account', required=True, readonly=True, ondelete='restrict', check_company=True)
    runtime_thread_id = fields.Char(required=True, readonly=True)
    status = fields.Selection([(s, label) for s, label in [
        ('active', '진행'), ('waiting', '대기'), ('succeeded', '시험 목표 달성'),
        ('failed', '실패'), ('cancelled', '중지'),
    ]], required=True, readonly=True)
    waiting_reason = fields.Selection([(s, s) for s in (
        'data_pending', 'external_confirmation', 'budget_exhausted', 'delegation_required',
        'user_input', 'scheduled', 'goal_conflict', 'manual_review', 'trace_unavailable',
    )], readonly=True)
    revision = fields.Integer(required=True, readonly=True)
    lease_owner_id = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    lease_claim_ref = fields.Char(readonly=True)
    lease_epoch = BigEpoch(required=True, readonly=True, default=0)
    lease_expires_at = fields.Datetime(readonly=True)
    review_required = fields.Boolean(readonly=True)
    operation_ids = fields.One2many('smb.operation', 'goal_id', readonly=True)

    _intent_unique = models.Constraint('UNIQUE(store_id, intent_ref)', 'This store intent already has a goal.')
    _thread_unique = models.Constraint('UNIQUE(runtime_thread_id)', 'The goal thread must be unique.')
    _epoch_check = models.Constraint('CHECK(lease_epoch >= 0)', 'Lease epoch must be nonnegative.')

    @atomic
    def _start(self, deployment, delegation, intent_ref, amount_minor, due_at, key):
        role(self.env, 'manager')
        deployment = deployment.with_env(self.env)._scope(active=True)
        deployment._lock()
        delegation = delegation.with_env(self.env)._scope(active=True)
        if deployment.status != 'active' or deployment.store_id != delegation.store_id or not deployment.active_snapshot_id:
            raise ControlError('deployment_unavailable')
        amount = money(amount_minor)
        identifier(intent_ref)
        if not isinstance(due_at, datetime) or due_at.tzinfo is not None or due_at <= now(self.env):
            raise ControlError('invalid_deadline', 422)
        body = [deployment.public_id, delegation.public_id, intent_ref, amount_minor, iso(due_at)]
        cached, kh, rh = lookup(self.env, 'goal.start', key, body)
        if cached:
            return self.search([('public_id', '=', cached.response_payload['goal_ref'])], limit=1)._scope()
        existing = self.search([('store_id', '=', deployment.store_id.id), ('intent_ref', '=', intent_ref)], limit=1)
        if existing:
            if existing.input_hash != digest(body):
                raise ControlError('intent_conflict')
            goal = existing
        else:
            snapshot = deployment.active_snapshot_id
            if snapshot.snapshot_hash != digest(snapshot.normalized_settings) or snapshot.normalized_settings.get('execution_mode') != 'synthetic':
                raise ControlError('snapshot_invalid')
            goal = self._make(deployment.store_id, {
                'title': '합성 요청 ' + intent_ref[:60], 'intent_ref': intent_ref, 'input_hash': digest(body),
                'objective': {'amount_minor': amount_minor, 'target': TARGET},
                'acceptance_spec': {'evaluator': 'synthetic_effect_confirmed@1', 'amount_minor': amount_minor},
                'amount_minor': str(amount), 'due_at': due_at,
                'deployment_id': deployment.id, 'deployment_snapshot_id': snapshot.id,
                'agent_version_id': snapshot.agent_version_id.id, 'delegation_id': delegation.id,
                'budget_id': delegation.budget_id.id, 'runtime_thread_id': str(uuid4()),
                'status': 'active', 'revision': 1, 'lease_epoch': 0,
            })
            goal._event('goal.created', {'snapshot_ref': snapshot.public_id, 'thread_ref': goal.runtime_thread_id}, goal=goal)
        remember(self.env, goal.store_id, 'goal.start', kh, rh, {'goal_ref': goal.public_id})
        return goal

    def _chain(self, operation=None):
        goal = self._scope()
        goal._lock()
        goal.delegation_id._lock()
        goal.budget_id._lock()
        if operation:
            operation._scope()
            if operation.goal_id != goal:
                raise ControlError('operation_scope', 404)
            operation._lock()
        return goal

    def _lease_guard(self, epoch, lease_token, expected_revision=None):
        if type(epoch) is not int or epoch != self.lease_epoch or self.lease_owner_id.id != self.env.uid:
            raise ControlError('lease_fenced')
        expected = token(self.env, 'lease', self.public_id, epoch, self.lease_claim_ref, self.env.uid)
        if not isinstance(lease_token, str) or not hmac.compare_digest(expected, lease_token):
            raise ControlError('lease_fenced')
        if not self.lease_expires_at or self.lease_expires_at <= now(self.env):
            raise ControlError('lease_expired')
        if expected_revision is not None and (type(expected_revision) is not int or expected_revision != self.revision):
            raise ControlError('revision_conflict')

    def _new_guard(self):
        if self.status not in ('active', 'waiting') or self.review_required:
            raise ControlError('goal_not_executable')
        if self.due_at <= now(self.env):
            raise ControlError('deadline_passed')
        if not self.store_id.active:
            raise ControlError('store_unavailable', 403)
        delegation = self.delegation_id
        stamp = now(self.env)
        if delegation.status != 'active' or not delegation.valid_from <= stamp < delegation.valid_until:
            raise ControlError('delegation_required', 403)
        grantor = delegation.grantor_id.sudo()
        if (not grantor.active or grantor not in self.store_id.sudo().member_ids
                or self.company_id not in grantor.company_ids
                or not grantor.with_user(grantor).has_group('agentic_smb.group_smb_manager')):
            raise ControlError('grantor_permission_revoked', 403)
        try:
            self.store_id.with_user(grantor).with_context(allowed_company_ids=[self.company_id.id]).check_access('read')
        except AccessError as exc:
            raise ControlError('grantor_permission_revoked', 403) from exc
        if TOOL not in delegation.permitted_action_keys or TARGET not in delegation.allowed_counterparty_refs:
            raise ControlError('delegation_scope', 403)
        if int(self.amount_minor) > int(delegation.amount_limit_minor):
            raise ControlError('delegation_limit', 403)
        snapshot = self.deployment_snapshot_id
        if snapshot.snapshot_hash != digest(snapshot.normalized_settings) or snapshot.normalized_settings.get('tool_key') != TOOL:
            raise ControlError('snapshot_invalid')

    @atomic
    def _claim(self, key, ttl=30):
        role(self.env, 'worker')
        goal = self._scope(active=True)
        if type(ttl) is not int or not 1 <= ttl <= 120:
            raise ControlError('invalid_ttl', 422)
        goal._lock()
        cached, kh, rh = lookup(self.env, 'claim:' + goal.public_id, key, [ttl])
        if cached:
            result = dict(cached.response_payload)
        else:
            if goal.status not in ('active', 'waiting'):
                raise ControlError('goal_terminal')
            stamp = now(self.env)
            if goal.lease_expires_at and goal.lease_expires_at > stamp:
                raise ControlError('lease_busy')
            if goal.lease_epoch >= 9007199254740991:
                raise ControlError('lease_epoch_exhausted')
            goal._set({'lease_owner_id': self.env.uid, 'lease_claim_ref': str(uuid4()),
                       'lease_epoch': goal.lease_epoch + 1, 'lease_expires_at': stamp + timedelta(seconds=ttl)})
            # An old authorized request is uncertain, never a new send permission.
            for operation in goal.operation_ids.filtered(lambda op: op.status == 'dispatched'):
                operation._set({'status': 'unknown', 'revision': operation.revision + 1})
                goal._event('operation.recovery_required', {'epoch': goal.lease_epoch}, goal=goal, operation=operation)
            if goal.operation_ids.filtered(lambda op: op.status == 'unknown'):
                goal._set({'status': 'waiting', 'waiting_reason': 'external_confirmation', 'revision': goal.revision + 1})
            result = {'goal_ref': goal.public_id, 'lease_epoch': goal.lease_epoch,
                      'lease_claim_ref': goal.lease_claim_ref, 'lease_expires_at': iso(goal.lease_expires_at)}
            remember(self.env, goal.store_id, 'claim:' + goal.public_id, kh, rh, result)
            goal._event('lease.acquired', {'epoch': goal.lease_epoch, 'claim_ref': goal.lease_claim_ref}, goal=goal)
        result['lease_token'] = token(self.env, 'lease', goal.public_id, result['lease_epoch'], result['lease_claim_ref'], self.env.uid)
        return result

    @atomic
    def _renew(self, epoch, lease_token, ttl=30, key=None):
        role(self.env, 'worker')
        goal = self._scope(active=True)
        goal._lock()
        goal._lease_guard(epoch, lease_token)
        cached, kh, rh = lookup(self.env, 'renew:' + goal.public_id, key or str(uuid4()), [epoch, digest(lease_token), ttl])
        if cached:
            return cached.response_payload
        if goal.status not in ('active', 'waiting') or type(ttl) is not int or not 1 <= ttl <= 120:
            raise ControlError('renew_not_allowed')
        goal._set({'lease_expires_at': now(self.env) + timedelta(seconds=ttl)})
        goal._event('lease.renewed', {'epoch': epoch}, goal=goal)
        result = {'lease_epoch': epoch, 'lease_expires_at': iso(goal.lease_expires_at)}
        remember(self.env, goal.store_id, 'renew:' + goal.public_id, kh, rh, result)
        return result

    @atomic
    def _prepare(self, epoch, lease_token, expected_revision, key):
        role(self.env, 'worker')
        goal = self._chain()
        goal._lease_guard(epoch, lease_token, expected_revision)
        cached, kh, rh = lookup(self.env, 'prepare:' + goal.public_id, key, [goal.intent_ref, goal.amount_minor, epoch, expected_revision, digest(lease_token)])
        semantic = digest([goal.store_id.public_id, TOOL, TARGET, goal.intent_ref])
        existing = self.env['smb.operation'].search([('semantic_key', '=', semantic)], limit=1)
        if existing and existing.status != 'prepared':
            if not cached:
                remember(self.env, goal.store_id, 'prepare:' + goal.public_id, kh, rh, {'operation_ref': existing.public_id})
            return existing
        goal._new_guard()
        budget = goal.budget_id
        if existing:
            existing._lock()
            existing._set({'expected_goal_revision': goal.revision, 'delegation_revision': goal.delegation_id.revision, 'lease_epoch': epoch})
            operation = existing
        else:
            amount = int(goal.amount_minor)
            if int(budget.committed_minor) + int(budget.reserved_minor) + amount > int(budget.limit_minor):
                raise ControlError('budget_exhausted')
            payload = {'tool_key': TOOL, 'target_ref': TARGET, 'currency': 'KRW', 'amount_minor': goal.amount_minor,
                       'snapshot_hash': goal.deployment_snapshot_id.snapshot_hash}
            operation = self.env['smb.operation']._make(goal.store_id, {
                'goal_id': goal.id, 'delegation_id': goal.delegation_id.id, 'budget_id': budget.id,
                'semantic_key': semantic, 'tool_key': TOOL, 'payload': payload, 'payload_hash': digest(payload),
                'status': 'prepared', 'revision': 1, 'expected_goal_revision': goal.revision,
                'delegation_revision': goal.delegation_id.revision, 'lease_epoch': epoch,
            })
            self.env['smb.operation.reservation']._make(goal.store_id, {
                'operation_id': operation.id, 'budget_id': budget.id, 'amount_minor': goal.amount_minor, 'state': 'held',
            })
            budget._set({'reserved_minor': str(int(budget.reserved_minor) + amount), 'revision': budget.revision + 1})
            goal._event('operation.prepared', {'amount_minor': goal.amount_minor, 'payload_hash': operation.payload_hash}, goal=goal, operation=operation)
        if not cached:
            remember(self.env, goal.store_id, 'prepare:' + goal.public_id, kh, rh, {'operation_ref': operation.public_id})
        return operation

    @atomic
    def _authorize(self, operation, epoch, lease_token, expected_revision, key):
        role(self.env, 'worker')
        goal = self._chain(operation)
        goal._lease_guard(epoch, lease_token, expected_revision)
        cached, kh, rh = lookup(self.env, 'authorize:' + operation.public_id, key, [operation.payload_hash, epoch, expected_revision, digest(lease_token)])
        if operation.status != 'prepared':
            if operation.dispatch_ref:
                return operation
            raise ControlError('operation_not_prepared')
        goal._new_guard()
        if operation.expected_goal_revision != goal.revision or operation.lease_epoch != epoch or operation.delegation_revision != goal.delegation_id.revision:
            raise ControlError('operation_context_stale')
        budget = goal.budget_id
        if int(budget.committed_minor) + int(budget.reserved_minor) > int(budget.limit_minor):
            raise ControlError('budget_exhausted')
        dispatch_ref = str(uuid4())
        dispatch_token = token(self.env, 'dispatch', operation.public_id, dispatch_ref)
        operation._set({'status': 'dispatched', 'dispatch_ref': dispatch_ref,
                        'dispatch_token_hash': hashlib.sha256(dispatch_token.encode()).hexdigest(),
                        'dispatch_authorized_at': now(self.env), 'revision': operation.revision + 1})
        if not cached:
            remember(self.env, goal.store_id, 'authorize:' + operation.public_id, kh, rh, {'operation_ref': operation.public_id})
        goal._event('operation.dispatch_authorized', {'dispatch_ref': dispatch_ref, 'goal_revision': goal.revision, 'epoch': epoch}, goal=goal, operation=operation)
        return operation

    @atomic
    def _ticket(self, operation):
        role(self.env, 'executor')
        goal = self._chain(operation)
        if operation.status not in ('dispatched', 'unknown') or not operation.dispatch_ref:
            raise ControlError('dispatch_unavailable')
        first = not operation.ticket_issued_at
        if first:
            operation._set({'ticket_issued_at': now(self.env)})
            goal._event('executor.ticket_issued', {'dispatch_ref': operation.dispatch_ref}, goal=goal, operation=operation)
        return {'operation_ref': operation.public_id, 'dispatch_ref': operation.dispatch_ref,
                'payload': operation.payload, 'payload_hash': operation.payload_hash,
                'dispatch_token': token(self.env, 'dispatch', operation.public_id, operation.dispatch_ref),
                'send_allowed': first, 'same_request_retry_supported': True, 'boundary': dict(BOUNDARY)}

    @atomic
    def _unknown(self, operation):
        role(self.env, 'executor')
        goal = self._chain(operation)
        if operation.status not in ('dispatched', 'unknown'):
            raise ControlError('operation_not_dispatched')
        if operation.status != 'unknown':
            operation._set({'status': 'unknown', 'revision': operation.revision + 1})
            goal._event('operation.unknown', {'dispatch_ref': operation.dispatch_ref}, goal=goal, operation=operation)
        if goal.status in ('active', 'waiting') and goal.waiting_reason != 'external_confirmation':
            goal._set({'status': 'waiting', 'waiting_reason': 'external_confirmation', 'revision': goal.revision + 1})
        return operation

    @atomic
    def _receive(self, operation, payload, receipt_signature):
        role(self.env, 'executor')
        goal = self._chain(operation)
        keys = {'operation_ref', 'dispatch_ref', 'payload_hash', 'outcome', 'actual_amount_minor', 'provider_request_id'}
        if not isinstance(payload, dict) or set(payload) != keys:
            raise ControlError('invalid_evidence', 422)
        actual = money(payload['actual_amount_minor'], zero=True)
        identifier(payload['provider_request_id'])
        if payload['outcome'] not in ('confirmed', 'rejected') or (payload['outcome'] == 'rejected' and actual != 0):
            raise ControlError('invalid_evidence', 422)
        if payload['operation_ref'] != operation.public_id or payload['dispatch_ref'] != operation.dispatch_ref or payload['payload_hash'] != operation.payload_hash:
            raise ControlError('evidence_scope', 403)
        if not isinstance(receipt_signature, str) or not hmac.compare_digest(signature(self.env, payload), receipt_signature):
            raise ControlError('evidence_signature', 403)
        evidence_hash = digest(payload)
        prior = self.env['smb.operation.evidence'].search([('operation_id', '=', operation.id), ('evidence_hash', '=', evidence_hash)], limit=1)
        if prior:
            return operation
        if operation.status not in ('dispatched', 'unknown', 'confirmed', 'rejected'):
            raise ControlError('evidence_without_authorization')
        self.env['smb.operation.evidence']._make(goal.store_id, {
            'operation_id': operation.id, 'evidence_hash': evidence_hash, 'payload': payload, 'received_at': now(self.env),
        })
        if operation.status in ('confirmed', 'rejected'):
            operation._set({'policy_violation': 'conflicting_evidence'})
            goal._set({'review_required': True})
            if goal.status != 'cancelled':
                goal._set({'status': 'waiting', 'waiting_reason': 'manual_review', 'revision': goal.revision + 1})
            goal._event('evidence.conflict', {'evidence_hash': evidence_hash}, goal=goal, operation=operation)
            return operation
        reservation = operation.reservation_ids
        reservation.ensure_one()
        if reservation.state != 'held':
            raise ControlError('reservation_corrupt')
        budget = goal.budget_id
        held = int(reservation.amount_minor)
        violation = 'actual_amount_mismatch' if payload['outcome'] == 'confirmed' and actual != int(operation.payload['amount_minor']) else False
        committed = int(budget.committed_minor) + actual
        budget._set({'reserved_minor': str(int(budget.reserved_minor) - held), 'committed_minor': str(committed),
                     'over_limit_minor': str(max(0, committed - int(budget.limit_minor))), 'revision': budget.revision + 1})
        reservation._set({'state': 'committed' if payload['outcome'] == 'confirmed' else 'released', 'settled_minor': str(actual)})
        operation._set({'status': payload['outcome'], 'actual_minor': str(actual), 'policy_violation': violation,
                        'revision': operation.revision + 1})
        if goal.status in ('active', 'waiting'):
            if violation or committed > int(budget.limit_minor) or goal.due_at < now(self.env):
                goal._set({'status': 'waiting', 'waiting_reason': 'manual_review', 'review_required': True, 'revision': goal.revision + 1})
            elif payload['outcome'] == 'confirmed':
                goal._set({'status': 'succeeded', 'waiting_reason': False, 'revision': goal.revision + 1})
            else:
                goal._set({'status': 'failed', 'waiting_reason': False, 'revision': goal.revision + 1})
        goal._event('operation.' + payload['outcome'], {'actual_minor': str(actual), 'evidence_hash': evidence_hash}, goal=goal, operation=operation)
        return operation

    def _abort_prepared(self, operation):
        if operation.status != 'prepared' or operation.dispatch_ref:
            raise ControlError('reconciliation_required')
        reservation = operation.reservation_ids
        budget = self.budget_id
        budget._set({'reserved_minor': str(int(budget.reserved_minor) - int(reservation.amount_minor)), 'revision': budget.revision + 1})
        reservation._set({'state': 'released', 'settled_minor': '0'})
        operation._set({'status': 'aborted', 'revision': operation.revision + 1})
        self._event('operation.aborted', {}, goal=self, operation=operation)

    @atomic
    def _cancel(self, expected_revision):
        role(self.env, 'manager')
        goal = self._chain()
        if goal.status == 'cancelled':
            return goal
        if type(expected_revision) is not int or expected_revision != goal.revision or goal.status not in ('active', 'waiting'):
            raise ControlError('revision_conflict')
        for operation in goal.operation_ids.sorted('public_id'):
            operation._lock()
            if operation.status == 'prepared':
                goal._abort_prepared(operation)
        goal._set({'status': 'cancelled', 'waiting_reason': False, 'revision': goal.revision + 1})
        goal._event('goal.cancelled', {}, goal=goal)
        return goal

    def action_cancel(self):
        self.ensure_one()
        self._cancel(self.revision)
        return True

    def action_revise(self):
        self.ensure_one()
        role(self.env, 'manager')
        goal = self._scope()
        return {'type': 'ir.actions.act_window', 'name': '기한 수정', 'res_model': 'smb.goal.revision',
                'view_mode': 'form', 'target': 'new', 'context': {
                    'default_goal_id': goal.id, 'default_expected_revision': goal.revision, 'default_due_at': goal.due_at,
                }}

    @atomic
    def _revise_deadline(self, due_at, expected_revision):
        role(self.env, 'manager')
        goal = self._chain()
        if type(expected_revision) is not int or expected_revision != goal.revision or goal.status not in ('active', 'waiting'):
            raise ControlError('revision_conflict')
        if not isinstance(due_at, datetime) or due_at.tzinfo is not None or due_at <= now(self.env):
            raise ControlError('invalid_deadline', 422)
        goal._set({'due_at': due_at, 'revision': goal.revision + 1})
        goal._event('goal.revised', {'due_at': iso(due_at)}, goal=goal)
        return goal

    def _as_payload(self):
        goal = self._scope()
        return {'goal_ref': goal.public_id, 'title': goal.title, 'status': goal.status,
                'waiting_reason': goal.waiting_reason or None, 'review_required': goal.review_required,
                'revision': goal.revision, 'amount_minor': goal.amount_minor, 'due_at': iso(goal.due_at),
                'runtime_thread_id': goal.runtime_thread_id, 'deployment_snapshot_ref': goal.deployment_snapshot_id.public_id,
                'snapshot_hash': goal.deployment_snapshot_id.snapshot_hash, 'settings': goal.deployment_snapshot_id.normalized_settings,
                'delegation_ref': goal.delegation_id.public_id, 'budget': goal.budget_id._as_payload(),
                'lease_epoch': goal.lease_epoch, 'lease_expires_at': iso(goal.lease_expires_at),
                'operations': [op._as_payload() for op in goal.operation_ids], 'boundary': dict(BOUNDARY)}
