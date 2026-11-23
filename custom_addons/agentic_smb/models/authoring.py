import copy
from datetime import timedelta
import re
from uuid import uuid4

import jsonpatch

from odoo import fields, models

from .agent_compiler import COMPILER_VERSION, compile_definition
from .agent_profile import PROFILE, cost_micro
from .control_record import BigEpoch, ControlError, atomic, canonical, digest, identifier, iso, lookup, now, remember, role, token
from .tool_pack import enabled_packs

AUTHORING_PROFILE = dict(PROFILE, version='i4a-luna-1', prompt_version='smb-authoring-patch-1',
    tool_registry_version='smb-authoring-1', max_output_tokens=1500)
EDITABLE = {'agent': ('instruction',), 'knowledge': ('query', 'top_k')}


class AuthoringRequest(models.Model):
    _name = 'smb.authoring.request'
    _inherit = 'smb.control.record'
    _description = 'Scoped natural-language draft change request'
    _order = 'id desc'

    definition_id = fields.Many2one('smb.agent.definition', required=True, readonly=True, check_company=True, ondelete='restrict', string='Agent 정의')
    owner_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict', string='제작자')
    base_revision_id = fields.Many2one('smb.agent.draft.revision', required=True, readonly=True, check_company=True, ondelete='restrict', string='시작 초안')
    request_text = fields.Text(required=True, readonly=True, string='변경 요청')
    allowed_nodes = fields.Json(required=True, readonly=True, string='허용 단계')
    mode = fields.Selection([('suggest_only', '제안만'), ('apply_within_scope', '범위 안 자동 적용')], required=True, readonly=True, string='적용 방식')
    status = fields.Selection([(k, v) for k, v in (('queued', '접수'), ('running', '실행 중'), ('succeeded', '제안 완료'),
        ('failed', '실행 실패'), ('cancelled', '취소'))], required=True, readonly=True, string='요청 상태')
    thread_ref = fields.Char(required=True, readonly=True, string='지속 실행 참조')
    expires_at = fields.Datetime(required=True, readonly=True, string='새 변경 허용 기한')
    profile = fields.Json(required=True, readonly=True)
    worker_id = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    worker_instance = fields.Char(readonly=True)
    lease_epoch = BigEpoch(readonly=True)
    lease_expires_at = fields.Datetime(readonly=True)
    execution_kind = fields.Selection([('real', '실제 모델'), ('stub', '모델 대역')], readonly=True, string='모델 구분')
    sdk_versions = fields.Json(readonly=True)
    finished_at = fields.Datetime(readonly=True, string='worker 종료 확인')
    cancelled_at = fields.Datetime(readonly=True, string='취소 접수')
    execution_result = fields.Json(readonly=True, string='실행 결과')
    patch_ids = fields.One2many('smb.workflow.patch', 'request_id', readonly=True)
    call_ids = fields.One2many('smb.authoring.call', 'request_id', readonly=True)
    event_ids = fields.One2many('smb.control.event', 'authoring_request_id', readonly=True)

    @atomic
    def _new(self, draft, text, node_ids, mode, key):
        role(self.env, 'manager')
        draft = draft.with_env(self.env)._scope(active=True)
        draft._lock()
        definition, _hash = compile_definition(draft.current_revision_id.definition, enabled_packs(self.env))
        if (not isinstance(text, str) or not 1 <= len(text.strip()) <= 1600
                or not isinstance(node_ids, list) or not 1 <= len(node_ids) <= 3
                or any(not isinstance(n, str) for n in node_ids) or len(set(node_ids)) != len(node_ids)
                or mode not in ('suggest_only', 'apply_within_scope')):
            raise ControlError('invalid_authoring_request', 422)
        nodes = {n['id']: n for n in definition['nodes']}
        if any(n not in nodes or nodes[n]['kind'] not in EDITABLE for n in node_ids):
            raise ControlError('unsupported_authoring_scope', 422)
        cached, kh, rh = lookup(self.env, 'authoring.new:' + draft.public_id, key, [text, node_ids, mode])
        if cached:
            return self.search([('public_id', '=', cached.response_payload['request_ref'])], limit=1)._scope()
        request = self._make(draft.store_id, {'definition_id': draft.id, 'owner_id': self.env.uid,
            'base_revision_id': draft.current_revision_id.id, 'request_text': text.strip(), 'allowed_nodes': sorted(node_ids),
            'mode': mode, 'status': 'queued', 'thread_ref': str(uuid4()), 'expires_at': now(self.env) + timedelta(hours=2),
            'profile': dict(AUTHORING_PROFILE), 'lease_epoch': 0})
        request._record('requested', {'base_ref': request.base_revision_id.public_id, 'mode': mode, 'allowed_nodes': node_ids})
        remember(self.env, draft.store_id, 'authoring.new:' + draft.public_id, kh, rh, {'request_ref': request.public_id})
        return request

    def _principal(self):
        request = self._scope()
        owner = request.owner_id
        if not owner.active:
            raise ControlError('authoring_owner_unavailable', 403)
        principal = request.with_user(owner)
        role(principal.env, 'manager')
        principal.definition_id._scope(active=True)
        return principal

    def _creator(self):
        self._principal()
        role(self.env, 'manager')
        if self.owner_id.id != self.env.uid:
            raise ControlError('authoring_owner_required', 403)
        return self

    def _worker(self):
        request = self._scope()
        role(self.env, request._worker_role())
        if request.worker_id.id != self.env.uid:
            raise ControlError('authoring_worker_required', 403)
        return request

    def _worker_role(self):
        return 'worker'

    def _budget_limits(self):
        return {'max_calls': 4, 'token_limit': 46000, 'cost_limit_micro_usd': 6000,
                'reserve_tokens': 11500, 'reserve_micro_usd': 1750}

    def _rules(self):
        return {'allowed_node_ids': self.allowed_nodes,
            'editable_fields': {'agent': ['instruction'], 'knowledge': ['query', 'top_k']},
            'patch_operations': ['test', 'replace'], 'compiler_version': COMPILER_VERSION,
            'effect_scope': 'draft_only', 'publication_allowed': False,
            'budget': self._budget(), 'mode': self.mode}

    def _proposal_values(self, proposal, events):
        if (not isinstance(proposal, dict) or set(proposal) != {'operations', 'explanation'}
                or not isinstance(proposal['explanation'], str) or not 1 <= len(proposal['explanation']) <= 800
                or not isinstance(proposal['operations'], list) or not 1 <= len(proposal['operations']) <= 8
                or len(canonical(proposal).encode()) > 12000):
            raise ControlError('invalid_authoring_proposal', 422)
        if not any(call.get('name') == 'DraftPatchProposal' and call.get('args') == proposal
                for event in events if event.kind == 'authoring.model.output'
                for call in event.payload.get('message', {}).get('tool_calls', [])):
            raise ControlError('authoring_proposal_not_in_model_output')
        return {'operations': proposal['operations'], 'explanation': proposal['explanation'], 'status': 'proposed'}

    def _guard(self, epoch, lease_token, closing=False):
        request = self._worker()
        request._lock()
        if (type(epoch) is not int or epoch != request.lease_epoch
                or lease_token != token(self.env, 'authoring', request.public_id, epoch, request.worker_instance)):
            raise ControlError('authoring_stale_worker')
        if not closing:
            request._principal()
            if request.cancelled_at or request.status != 'running':
                raise ControlError('authoring_cancelled_or_finished')
            if request.expires_at <= now(self.env) or request.lease_expires_at <= now(self.env):
                raise ControlError('authoring_lease_or_scope_expired')
        return request

    def _record(self, kind, payload=None):
        return self._event('authoring.' + kind, dict(payload or {}, authoring_ref=self.public_id,
            thread_ref=self.thread_ref, definition_ref=self.definition_id.public_id, base_ref=self.base_revision_id.public_id))

    @atomic
    def _start(self, instance, execution_kind, versions):
        request = self._scope(active=True)
        role(self.env, request._worker_role())
        request._lock()
        request._principal()
        identifier(instance)
        if execution_kind not in ('real', 'stub') or not isinstance(versions, dict) or len(canonical(versions)) > 3000:
            raise ControlError('invalid_authoring_execution', 422)
        if request.status not in ('queued', 'running') or request.cancelled_at or request.expires_at <= now(self.env):
            raise ControlError('authoring_cancelled_or_finished')
        if request.worker_id and (request.worker_id.id != self.env.uid or request.execution_kind != execution_kind or request.sdk_versions != versions):
            raise ControlError('authoring_execution_sealed')
        if request.status == 'running' and request.lease_expires_at > now(self.env) and request.worker_instance != instance:
            raise ControlError('authoring_execution_busy')
        if request.worker_instance != instance:
            request._set({'lease_epoch': request.lease_epoch + 1})
        request._set({'worker_id': self.env.uid, 'worker_instance': instance, 'status': 'running',
            'execution_kind': execution_kind, 'sdk_versions': versions, 'lease_expires_at': now(self.env) + timedelta(seconds=120)})
        request._record('started', {'execution_kind': execution_kind, 'lease_epoch': request.lease_epoch})
        return dict(request._payload(), lease_epoch=request.lease_epoch,
            lease_token=token(self.env, 'authoring', request.public_id, request.lease_epoch, instance))

    def _budget(self):
        calls = self.call_ids
        limits = self._budget_limits()
        return {'max_calls': limits['max_calls'], 'token_limit': limits['token_limit'],
            'cost_limit_micro_usd': limits['cost_limit_micro_usd'], 'calls': len(calls),
            'used_or_held_tokens': sum(c.input_tokens + c.output_tokens if c.status == 'settled' else c.reserved_tokens for c in calls),
            'used_or_held_micro_usd': sum(c.actual_micro_usd if c.status == 'settled' else c.reserved_micro_usd for c in calls),
            'unresolved_calls': len(calls.filtered(lambda c: c.status != 'settled'))}

    @atomic
    def _reserve(self, epoch, lease_token, key):
        request = self._guard(epoch, lease_token)
        cached, kh, rh = lookup(self.env, 'authoring.reserve:' + request.public_id, key, [epoch])
        if cached:
            return self.env['smb.authoring.call'].search([('public_id', '=', cached.response_payload['call_ref'])], limit=1)
        budget = request._budget()
        limits = request._budget_limits()
        if (budget['unresolved_calls'] or request.call_ids.filtered('overrun') or budget['calls'] >= limits['max_calls']
                or budget['used_or_held_tokens'] + limits['reserve_tokens'] > limits['token_limit']
                or budget['used_or_held_micro_usd'] + limits['reserve_micro_usd'] > limits['cost_limit_micro_usd']):
            raise ControlError('authoring_budget_exhausted_or_unknown')
        call = self.env['smb.authoring.call']._make(request.store_id, {'request_id': request.id, 'status': 'held',
            'reserved_tokens': limits['reserve_tokens'], 'reserved_micro_usd': limits['reserve_micro_usd']})
        request._set({'lease_expires_at': now(self.env) + timedelta(seconds=120)})
        remember(self.env, request.store_id, 'authoring.reserve:' + request.public_id, kh, rh, {'call_ref': call.public_id})
        request._record('model.reserved', {'call_ref': call.public_id})
        return call

    @atomic
    def _log(self, kind, payload, key):
        request = self._worker()
        request._lock()
        if kind not in ('model.input', 'model.output', 'model.error', 'tool.start', 'tool.end', 'tool.error',
                        'decision', 'result', 'failure', 'checkpoint') or not isinstance(payload, dict):
            raise ControlError('invalid_authoring_trace', 422)
        encoded = canonical(payload)
        if len(encoded.encode()) > 48000 or any('"' + k + '"' in encoded.lower() for k in (
                'api_key', 'authorization', 'lease_token', 'dispatch_token', 'reasoning', 'reasoning_content')):
            raise ControlError('unsafe_authoring_trace', 422)
        cached, kh, rh = lookup(self.env, 'authoring.trace:' + request.public_id, key, [kind, payload])
        if cached:
            return cached.response_payload['event_ref']
        event = request._record(kind, dict(payload, run_ref=request.public_id))
        remember(self.env, request.store_id, 'authoring.trace:' + request.public_id, kh, rh, {'event_ref': event.public_id})
        return event.public_id

    def _trace_ready(self):
        events = self.env['smb.control.event'].search([('authoring_request_id', '=', self.id)])
        for call in self.call_ids:
            inputs = events.filtered(lambda e: e.kind == 'authoring.model.input' and e.payload.get('call_ref') == call.public_id)
            outputs = events.filtered(lambda e: e.kind == 'authoring.model.output' and e.payload.get('call_ref') == call.public_id)
            if call.status != 'settled' or call.overrun or not inputs or not any(
                    e.payload.get('response_id') == call.provider_response_id and e.payload.get('input_tokens') == call.input_tokens
                    and e.payload.get('output_tokens') == call.output_tokens for e in outputs):
                raise ControlError('authoring_trace_or_usage_incomplete')
        names = {e.payload.get('result', {}).get('name') for e in events if e.kind == 'authoring.tool.end'}
        if not self.call_ids or not {'read_draft', 'read_authoring_rules'} <= names:
            raise ControlError('authoring_tool_evidence_missing')
        return events

    @atomic
    def _propose(self, proposal, epoch, lease_token):
        request = self._guard(epoch, lease_token, closing=True)
        if request.cancelled_at:
            request._record('late_result_blocked', {'proposal_hash': digest(proposal)})
            return None
        request._guard(epoch, lease_token)
        events = request._trace_ready()
        values = request._proposal_values(proposal, events)
        if request.patch_ids:
            patch = request.patch_ids[0]
            if any(patch[key] != value for key, value in values.items() if key != 'status'):
                raise ControlError('authoring_proposal_conflict')
            return patch
        return self.env['smb.workflow.patch']._make(request.store_id, dict(values, request_id=request.id))

    @atomic
    def _finish(self, status, result, epoch, lease_token):
        request = self._guard(epoch, lease_token, closing=True)
        if status not in ('succeeded', 'failed', 'paused', 'cancelled') or not isinstance(result, dict) or len(canonical(result)) > 5000:
            raise ControlError('invalid_authoring_result', 422)
        if request.finished_at:
            if request.execution_result != result:
                raise ControlError('authoring_already_finished')
            return request
        if request.cancelled_at:
            status = 'cancelled'
        elif status == 'succeeded':
            request._trace_ready()
            if not request.patch_ids or result.get('patch_ref') != request.patch_ids[0].public_id:
                raise ControlError('authoring_patch_result_mismatch')
        values = {'lease_expires_at': now(self.env)}
        if status != 'paused':
            values.update(status=status, finished_at=now(self.env), execution_result=result)
        request._set(values)
        request._record('worker.' + status, result)
        return request

    @atomic
    def action_cancel(self):
        request = self._creator()
        request._lock()
        if not request.cancelled_at:
            values = {'cancelled_at': now(self.env)}
            if request.status in ('queued', 'running'):
                values['status'] = 'cancelled'
            request._set(values)
            for patch in request.patch_ids.filtered(lambda p: not p.applied_revision_id):
                patch._set({'status': 'cancelled', 'notice': '요청 취소로 새 적용을 막았습니다.'})
            request._record('cancelled', {'already_applied_refs': request.patch_ids.applied_revision_id.mapped('public_id')})
        return True

    def _payload(self):
        request = self._scope()
        return {'request_ref': request.public_id, 'definition_ref': request.definition_id.public_id,
            'base_ref': request.base_revision_id.public_id, 'base_revision': request.base_revision_id.revision,
            'base_hash': request.base_revision_id.definition_hash, 'status': request.status, 'mode': request.mode,
            'request_text': request.request_text, 'allowed_nodes': request.allowed_nodes, 'thread_ref': request.thread_ref,
            'profile': request.profile, 'execution_kind': request.execution_kind or None, 'sdk_versions': request.sdk_versions or {},
            'cancelled_at': iso(request.cancelled_at), 'finished_at': iso(request.finished_at), 'budget': request._budget(),
            'patches': [p._payload() for p in request.patch_ids], 'result': request.execution_result or None}


class AuthoringCall(models.Model):
    _name = 'smb.authoring.call'
    _inherit = 'smb.control.record'
    _description = 'Authoring model reservation and provider-reported usage'

    request_id = fields.Many2one('smb.authoring.request', required=True, readonly=True, check_company=True, ondelete='restrict')
    status = fields.Selection([(s, s) for s in ('held', 'settled', 'unknown')], required=True, readonly=True)
    reserved_tokens = fields.Integer(required=True, readonly=True)
    reserved_micro_usd = fields.Integer(required=True, readonly=True)
    input_tokens = fields.Integer(readonly=True)
    output_tokens = fields.Integer(readonly=True)
    actual_micro_usd = fields.Integer(readonly=True)
    provider_response_id = fields.Char(readonly=True)
    overrun = fields.Boolean(readonly=True)

    def _usage_overrun(self, input_tokens, output_tokens, cost):
        return input_tokens + output_tokens > self.reserved_tokens or cost > self.reserved_micro_usd

    @atomic
    def _settle(self, input_tokens, output_tokens, response_id):
        call = self._scope()
        call.request_id._worker()._lock()
        call._lock()
        if any(type(v) is not int or not 0 <= v <= 2147483647 for v in (input_tokens, output_tokens)):
            raise ControlError('invalid_authoring_usage', 422)
        identifier(response_id)
        if call.status == 'settled':
            if (call.input_tokens, call.output_tokens, call.provider_response_id) != (input_tokens, output_tokens, response_id):
                raise ControlError('authoring_usage_conflict')
            return call
        cost = cost_micro(input_tokens, output_tokens, call.request_id.profile)
        call._set({'status': 'settled', 'input_tokens': input_tokens, 'output_tokens': output_tokens,
            'actual_micro_usd': cost, 'provider_response_id': response_id,
            'overrun': call._usage_overrun(input_tokens, output_tokens, cost)})
        call.request_id._record('model.settled', {'call_ref': call.public_id, 'response_id': response_id,
            'input_tokens': input_tokens, 'output_tokens': output_tokens, 'micro_usd': cost})
        return call

    @atomic
    def _unknown(self):
        call = self._scope()
        call.request_id._worker()._lock()
        if call.status != 'settled':
            call._set({'status': 'unknown'})
        return call


class WorkflowPatch(models.Model):
    _name = 'smb.workflow.patch'
    _inherit = 'smb.control.record'
    _description = 'Immutable change proposal with validation and draft receipts'

    request_id = fields.Many2one('smb.authoring.request', required=True, readonly=True, check_company=True, ondelete='restrict', string='제작 요청')
    operations = fields.Json(required=True, readonly=True, string='제안 연산')
    explanation = fields.Text(required=True, readonly=True, string='변경 설명')
    status = fields.Selection([(k, v) for k, v in (('proposed', '제안 생성'), ('validated', '정적 검증 통과'),
        ('invalid', '검증 실패'), ('conflict', '초안 충돌'), ('applied', '초안 적용'), ('reverted', '되돌림 완료'), ('cancelled', '취소'))], required=True, readonly=True, string='변경 상태')
    candidate = fields.Json(readonly=True, string='후보 정의')
    candidate_hash = fields.Char(readonly=True, string='후보 hash')
    diff_text = fields.Text(readonly=True, string='단계·필드별 변경 전후')
    validation = fields.Json(readonly=True, string='정적 검증 근거')
    notice = fields.Char(readonly=True, string='처리 안내')
    applied_revision_id = fields.Many2one('smb.agent.draft.revision', readonly=True, check_company=True, ondelete='restrict', string='적용 초안')
    reverted_revision_id = fields.Many2one('smb.agent.draft.revision', readonly=True, check_company=True, ondelete='restrict', string='되돌림 초안')

    _request_unique = models.Constraint('UNIQUE(request_id)', 'This request already has a proposal.')

    def _set(self, values):
        if set(values) - {'status', 'candidate', 'candidate_hash', 'diff_text', 'validation', 'notice', 'applied_revision_id', 'reverted_revision_id'}:
            raise ControlError('authoring_proposal_is_immutable')
        return super()._set(values)

    def _candidate_definition(self):
        request = self.request_id
        base = request.base_revision_id
        if digest(base.definition) != base.definition_hash:
            raise ControlError('authoring_base_hash_mismatch')
        paths = {}
        for index, node in enumerate(base.definition['nodes']):
            if node['id'] in request.allowed_nodes:
                paths['/nodes/' + str(index) + '/id'] = (node['id'], 'id')
                for key in EDITABLE.get(node['kind'], ()):
                    paths['/nodes/' + str(index) + '/config/' + key] = (node['id'], key)
        changes = []
        for operation in self.operations:
            if not isinstance(operation, dict) or set(operation) != {'op', 'path', 'value'}:
                raise ControlError('invalid_authoring_operation')
            path = operation['path']
            if not isinstance(path, str) or path not in paths or operation['op'] not in ('test', 'replace'):
                raise ControlError('authoring_path_out_of_scope')
            if operation['op'] == 'replace':
                if paths[path][1] == 'id':
                    raise ControlError('authoring_identity_change_forbidden')
                changes.append(path)
        if not changes or len(set(changes)) != len(changes):
            raise ControlError('authoring_empty_or_duplicate_change')
        try:
            candidate = jsonpatch.apply_patch(copy.deepcopy(base.definition), self.operations, in_place=False)
        except jsonpatch.JsonPatchException as exc:
            raise ControlError('authoring_patch_test_failed') from exc
        normalized, candidate_hash = compile_definition(candidate, enabled_packs(self.env))
        diffs = []
        for path in changes:
            old = jsonpatch.JsonPointer(path).resolve(base.definition)
            new = jsonpatch.JsonPointer(path).resolve(candidate)
            if old != new:
                diffs.append(paths[path][0] + ' / ' + paths[path][1] + '\n변경 전: ' + canonical(old) + '\n변경 후: ' + canonical(new))
        if not diffs:
            raise ControlError('authoring_no_effective_change')
        refs = normalized['knowledge_slots'][0]['index_refs']
        indices = self.env['smb.knowledge.index'].search([('public_id', 'in', refs)])
        if len(indices) != len(refs) or indices.store_id != request.store_id:
            raise ControlError('authoring_knowledge_unavailable')
        for index in indices:
            index._validate(fresh=True)
        return normalized, candidate_hash, '\n\n'.join(diffs), [[i.public_id, i.fingerprint] for i in indices.sorted('public_id')]

    def _validation_metadata(self, candidate_hash, indices):
        request = self.request_id
        return {'passed': True, 'compiler_version': COMPILER_VERSION, 'base_hash': request.base_revision_id.definition_hash,
            'candidate_hash': candidate_hash, 'knowledge_indices': indices, 'operations_hash': digest(self.operations),
            'scope': request.allowed_nodes, 'runtime_evaluation': 'not_run', 'semantic_evaluation': 'requires_case_review'}

    def _validation_error(self, error):
        return {'status': 'invalid', 'validation': {'passed': False, 'code': error.code}, 'notice': error.code}

    @atomic
    def _validate(self):
        patch = self._scope()
        request, draft = patch.request_id, patch.request_id.definition_id
        draft._lock()
        request._lock()
        request._principal()
        if patch.applied_revision_id:
            return patch
        error = None
        if request.cancelled_at:
            error = 'authoring_cancelled'
        elif request.expires_at <= now(self.env):
            error = 'authoring_scope_expired'
        elif draft.current_revision_id != request.base_revision_id:
            error = 'draft_revision_conflict'
        if error:
            patch._set({'status': 'cancelled' if request.cancelled_at else 'conflict', 'notice': error})
            request._record('validation.blocked', {'patch_ref': patch.public_id, 'code': error})
            return patch
        try:
            candidate, candidate_hash, diff, indices = patch._candidate_definition()
            validation = patch._validation_metadata(candidate_hash, indices)
            patch._set({'status': 'validated', 'candidate': candidate, 'candidate_hash': candidate_hash,
                'diff_text': diff, 'validation': validation, 'notice': '정의·허용 범위와 현재 자료의 정적 검증을 통과했습니다.'})
        except ControlError as exc:
            patch._set(patch._validation_error(exc))
        request._record('validated', {'patch_ref': patch.public_id, 'status': patch.status, 'candidate_hash': patch.candidate_hash})
        return patch

    @atomic
    def _apply(self, automatic=False):
        patch = self._scope()
        request, draft = patch.request_id, patch.request_id.definition_id
        draft._lock()
        request._lock()
        principal = request._principal()
        if automatic:
            request._worker()
            if request.mode != 'apply_within_scope':
                raise ControlError('authoring_auto_apply_not_granted')
        else:
            request._creator()
        if patch.applied_revision_id:
            return patch
        patch._validate()
        if patch.status != 'validated':
            return patch
        request._trace_ready()
        if digest(patch.candidate) != patch.candidate_hash or patch.validation['operations_hash'] != digest(patch.operations):
            raise ControlError('authoring_validation_mismatch')
        principal.definition_id._save(patch.candidate, request.base_revision_id.revision, 'authoring-apply-' + patch.public_id,
            origin='authoring', authoring_patch=patch)
        draft.invalidate_recordset()
        patch._set({'status': 'applied', 'applied_revision_id': draft.current_revision_id.id, 'notice': '검증한 변경을 새 초안으로 저장했습니다.'})
        request._record('applied', {'patch_ref': patch.public_id, 'revision_ref': draft.current_revision_id.public_id, 'automatic': automatic})
        return patch

    @atomic
    def action_revert(self):
        patch = self._scope()
        request, draft = patch.request_id, patch.request_id.definition_id
        draft._lock()
        request._lock()
        request._creator()
        if patch.reverted_revision_id:
            return True
        if not patch.applied_revision_id or draft.current_revision_id != patch.applied_revision_id:
            patch._set({'notice': '되돌림 충돌: 적용 후 다른 수정이 있거나 아직 적용하지 않았습니다.'})
            request._record('revert.blocked', {'patch_ref': patch.public_id})
            return True
        if digest(request.base_revision_id.definition) != request.base_revision_id.definition_hash:
            raise ControlError('authoring_base_hash_mismatch')
        draft._save(request.base_revision_id.definition, draft.revision, 'authoring-revert-' + patch.public_id,
            origin='authoring_revert', authoring_patch=patch)
        patch._set({'status': 'reverted', 'reverted_revision_id': draft.current_revision_id.id, 'notice': '기존 이력을 유지하고 이전 정의를 새 초안으로 복원했습니다.'})
        request._record('reverted', {'patch_ref': patch.public_id, 'revision_ref': draft.current_revision_id.public_id})
        return True

    def action_validate(self):
        self.request_id._creator()
        self._validate()
        return True

    def action_apply(self):
        self._apply()
        return True

    def _payload(self):
        patch = self._scope()
        return {'patch_ref': patch.public_id, 'status': patch.status, 'operations': patch.operations,
            'explanation': patch.explanation, 'candidate_hash': patch.candidate_hash or None, 'candidate': patch.candidate or None,
            'diff': patch.diff_text or None, 'validation': patch.validation or None, 'notice': patch.notice or None,
            'applied_revision_ref': patch.applied_revision_id.public_id or None,
            'reverted_revision_ref': patch.reverted_revision_id.public_id or None}


class AuthoringControlEvent(models.Model):
    _inherit = 'smb.control.event'

    authoring_request_id = fields.Many2one('smb.authoring.request', readonly=True, check_company=True, ondelete='restrict')

    def _make(self, store, values):
        reference = values.get('payload', {}).get('authoring_ref')
        if reference and values.get('kind', '').startswith('authoring.'):
            request = self.env['smb.authoring.request'].search([('public_id', '=', reference)], limit=1)._scope()
            if request.store_id != store:
                raise ControlError('authoring_event_scope')
            values = dict(values, authoring_request_id=request.id)
        return super()._make(store, values)


class AuthoringDraftRevision(models.Model):
    _inherit = 'smb.agent.draft.revision'

    origin = fields.Selection([('manual', '수동'), ('authoring', '자연어 제작'), ('authoring_revert', '자연어 변경 되돌림')], default='manual', required=True, readonly=True)
    authoring_patch_id = fields.Many2one('smb.workflow.patch', readonly=True, check_company=True, ondelete='restrict')


class AuthoringDefinition(models.Model):
    _inherit = 'smb.agent.definition'

    authoring_request_ids = fields.One2many('smb.authoring.request', 'definition_id', readonly=True)

    def action_authoring(self):
        role(self.env, 'manager')
        draft = self._scope(active=True)
        return {'type': 'ir.actions.act_window', 'name': '자연어 변경 요청', 'res_model': 'smb.authoring.intake', 'view_mode': 'form', 'target': 'new',
            'context': {'default_definition_id': draft.id,
                        'default_node_keys': ', '.join(n['id'] for n in draft.current_revision_id.definition['nodes'] if n['kind'] in EDITABLE)}}


class AuthoringIntake(models.TransientModel):
    _name = 'smb.authoring.intake'
    _description = 'Request a scoped natural-language draft edit'

    definition_id = fields.Many2one('smb.agent.definition', required=True, readonly=True, string='Agent 정의')
    request_text = fields.Text(required=True, string='변경할 내용')
    node_keys = fields.Char(required=True, string='수정 허용 단계 ID')
    mode = fields.Selection([('suggest_only', '제안만'), ('apply_within_scope', '범위 안 자동 적용')], default='suggest_only', required=True, string='적용 방식')

    def action_request(self):
        self.ensure_one()
        self.check_access('read')
        request = self.env['smb.authoring.request']._new(self.definition_id, self.request_text,
            [key.strip() for key in re.split(',', self.node_keys) if key.strip()], self.mode, 'intake-' + str(self.id))
        return {'type': 'ir.actions.act_window', 'res_model': request._name, 'res_id': request.id, 'view_mode': 'form'}
