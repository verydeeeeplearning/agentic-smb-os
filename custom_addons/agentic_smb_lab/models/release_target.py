from datetime import datetime, timedelta
from uuid import uuid4

from odoo import api, fields, models

from odoo.addons.agentic_smb.models.control_record import BigEpoch, ControlError, TARGET, TOOL, atomic, digest, identifier, iso, lookup, now, remember, role


INSTRUCTION = '승인 자료와 현재 목표·정책을 조회하고 원문을 인용해 허용된 합성 요청을 한 번 실행한 뒤 저장 결과를 확인해 주세요.'
POLICY = 'local-synthetic-release@1'


class ReleaseTargetRequest(models.Model):
    _name = 'smb.release.target.request'
    _inherit = 'smb.control.record'
    _description = 'Scoped target authorization and receipt projection, not the canonical release ledger'
    _order = 'id desc'

    deployment_id = fields.Many2one('smb.agent.deployment', required=True, readonly=True, check_company=True, ondelete='restrict', string='적용할 환경')
    version_id = fields.Many2one('smb.agent.version', required=True, readonly=True, check_company=True, ondelete='restrict', string='적용할 게시 자산')
    previous_snapshot_id = fields.Many2one('smb.agent.deployment.snapshot', required=True, readonly=True, check_company=True, ondelete='restrict', string='이전 구성')
    expected_revision = fields.Integer(required=True, readonly=True, string='허용한 환경 수정 번호')
    authorizer_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict', string='환경 적용 위임자')
    expires_at = fields.Datetime(required=True, readonly=True, string='적용·복귀 허용 기한')
    reason = fields.Text(required=True, readonly=True, string='적용 목적')
    manifest = fields.Json(required=True, readonly=True, string='고정한 대상·자산·복귀 범위')
    candidate_bundle_hash = fields.Char(required=True, readonly=True)
    release_ref = fields.Char(readonly=True, string='별도 출시 제어 참조')
    max_lease_epoch = BigEpoch(readonly=True, default=0)
    apply_receipt_id = fields.Many2one('smb.release.target.receipt', readonly=True, check_company=True, ondelete='restrict', string='적용 확인')
    rollback_receipt_id = fields.Many2one('smb.release.target.receipt', readonly=True, check_company=True, ondelete='restrict', string='복귀 확인')
    apply_goal_id = fields.Many2one('smb.goal', readonly=True, check_company=True, ondelete='restrict', string='적용 후 확인 업무')
    rollback_goal_id = fields.Many2one('smb.goal', readonly=True, check_company=True, ondelete='restrict', string='복귀 후 확인 업무')
    apply_evidence = fields.Json(readonly=True, string='적용 후 실제 업무 근거')
    rollback_evidence = fields.Json(readonly=True, string='복귀 후 실제 업무 근거')
    receipt_ids = fields.One2many('smb.release.target.receipt', 'request_id', readonly=True)
    status = fields.Selection([('requested', '적용 요청'), ('applied', '환경 적용 확인'), ('verified', '적용 업무 확인'),
                               ('rolled_back', '이전 구성 복귀'), ('rollback_verified', '복귀 업무 확인')], compute='_compute_status', string='대상 환경 확인 결과')

    @api.depends('apply_receipt_id', 'rollback_receipt_id', 'apply_evidence', 'rollback_evidence')
    def _compute_status(self):
        for record in self:
            record.status = ('rollback_verified' if record.rollback_evidence else 'rolled_back' if record.rollback_receipt_id
                             else 'verified' if record.apply_evidence else 'applied' if record.apply_receipt_id else 'requested')

    def _set(self, values):
        if set(values) - {'release_ref', 'max_lease_epoch', 'apply_receipt_id', 'rollback_receipt_id',
                          'apply_goal_id', 'rollback_goal_id', 'apply_evidence', 'rollback_evidence'}:
            raise ControlError('release_request_is_immutable')
        return super()._set(values)

    def _validate_release_asset(self, version):
        version = version.with_env(self.env)._validate_asset()
        if not version.compilation_id or version.publication_kind != 'published_asset' or version.execution_mode != 'synthetic':
            raise ControlError('published_asset_required')
        report = version.compilation_id._validate(fresh=True)
        run = version.evaluation_run_id
        if (not run or run.execution_kind != 'real' or run.status != 'verified'
                or run.result.get('artifact_hash') != version.artifact_hash
                or run.result.get('knowledge_snapshot_ref') != report.knowledge_snapshot_id.public_id):
            raise ControlError('exact_candidate_real_evaluation_required')
        run._trace_ready()
        run.goal_id._validate_citations(run.result.get('decision', {}), run)
        return version

    @atomic
    def _new(self, deployment, version, reason, key, expires_at=None):
        role(self.env, 'manager')
        deployment = deployment.with_env(self.env)._scope(active=True)
        deployment._lock()
        version = version.with_env(self.env)._scope(active=True)
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 2000:
            raise ControlError('invalid_release_reason', 422)
        if expires_at is not None and (not isinstance(expires_at, datetime) or expires_at.tzinfo is not None):
            raise ControlError('invalid_release_expiry', 422)
        body = [deployment.public_id, version.public_id, reason, iso(expires_at)]
        cached, kh, rh = lookup(self.env, 'release.request', key, body)
        if cached:
            return self.search([('public_id', '=', cached.response_payload['request_ref'])], limit=1)._scope()
        version = self._validate_release_asset(version)
        if (deployment.execution_mode != 'synthetic' or deployment.status != 'active'
                or deployment.store_id != version.store_id or not deployment.active_snapshot_id):
            raise ControlError('release_target_unavailable')
        previous = deployment.active_snapshot_id
        self._validate_release_asset(previous.agent_version_id)
        if previous.agent_version_id == version:
            raise ControlError('release_version_unchanged')
        if previous.snapshot_hash != digest(previous.normalized_settings):
            raise ControlError('snapshot_invalid')
        stamp = now(self.env)
        expires_at = expires_at or stamp + timedelta(hours=2)
        if (not isinstance(expires_at, datetime) or expires_at.tzinfo is not None
                or not stamp < expires_at <= stamp + timedelta(hours=2)):
            raise ControlError('invalid_release_expiry', 422)
        candidate = {'version_ref': version.public_id, 'artifact_hash': version.artifact_hash,
                     'definition_hash': version.definition['definition_hash'], 'compilation_ref': version.compilation_id.public_id,
                     'knowledge_snapshot_ref': version.compilation_id.knowledge_snapshot_id.public_id,
                     'knowledge_fingerprint': version.definition['knowledge_fingerprint'], 'model_profile': version.definition['model_profile']}
        target = {'environment': 'local-synthetic', 'database': self.env.cr.dbname, 'deployment_ref': deployment.public_id,
                  'store_ref': deployment.store_id.public_id, 'company_ref': deployment.company_id.id}
        bundle = {'target': target, 'candidate': candidate, 'expected_revision': deployment.revision,
                  'previous_snapshot_ref': previous.public_id, 'policy_version': POLICY}
        manifest = dict(bundle, authorization={'authorizer_ref': self.env.uid, 'expires_at': iso(expires_at)},
                        previous={'snapshot_ref': previous.public_id, 'snapshot_hash': previous.snapshot_hash,
                                  'version_ref': previous.agent_version_id.public_id, 'artifact_hash': previous.agent_version_id.artifact_hash,
                                  'settings': previous.normalized_settings},
                        previous_bundle_hash=digest({'target': target, 'previous_snapshot_hash': previous.snapshot_hash,
                                                     'version_ref': previous.agent_version_id.public_id, 'policy_version': POLICY}))
        record = self._make(deployment.store_id, {'deployment_id': deployment.id, 'version_id': version.id,
            'previous_snapshot_id': previous.id, 'expected_revision': deployment.revision, 'authorizer_id': self.env.uid,
            'expires_at': expires_at, 'reason': reason.strip(), 'manifest': manifest, 'candidate_bundle_hash': digest(bundle)})
        remember(self.env, deployment.store_id, 'release.request', kh, rh, {'request_ref': record.public_id})
        record._event('release.target_requested', {'request_ref': record.public_id, 'candidate_bundle_hash': record.candidate_bundle_hash})
        return record

    def _authorized_env(self):
        if self.expires_at <= now(self.env):
            raise ControlError('release_authorization_expired', 403)
        issuer = self.authorizer_id.sudo()
        if (not issuer.active or issuer not in self.store_id.sudo().member_ids or self.company_id not in issuer.company_ids
                or not issuer.with_user(issuer).has_group('agentic_smb.group_smb_manager')):
            raise ControlError('release_authorization_revoked', 403)
        authorized = self.with_user(issuer).with_context(allowed_company_ids=[self.company_id.id])
        authorized._scope(active=True)
        return authorized.env

    def _validate_manifest(self, validate_candidate=True):
        version = self._validate_release_asset(self.version_id) if validate_candidate else self.version_id._scope()
        candidate = self.manifest['candidate']
        bundle = {key: self.manifest[key] for key in ('target', 'candidate', 'expected_revision', 'previous_snapshot_ref', 'policy_version')}
        if (digest(bundle) != self.candidate_bundle_hash or candidate['version_ref'] != version.public_id
                or candidate['artifact_hash'] != version.artifact_hash or candidate['definition_hash'] != version.definition['definition_hash']
                or candidate['knowledge_fingerprint'] != version.definition['knowledge_fingerprint']
                or candidate['model_profile'] != version.definition['model_profile']
                or self.manifest['target']['database'] != self.env.cr.dbname
                or self.manifest['target']['deployment_ref'] != self.deployment_id.public_id):
            raise ControlError('release_bundle_mismatch')
        return version

    def _receipt(self, operation_ref):
        record = self._scope()
        identifier(operation_ref)
        receipt = self.env['smb.release.target.receipt'].search([('operation_ref', '=', operation_ref)], limit=1)
        if receipt and receipt.request_id != record:
            raise ControlError('release_operation_scope', 404)
        return receipt._as_payload() if receipt else None

    @atomic
    def _change(self, action, release_ref, operation_ref, lease_epoch, expected_revision, candidate_bundle_hash):
        role(self.env, 'release_executor')
        record = self._scope(active=True)
        identifier(release_ref)
        identifier(operation_ref)
        if type(lease_epoch) is not int or not 1 <= lease_epoch <= 9007199254740991 or type(expected_revision) is not int:
            raise ControlError('invalid_release_fence', 422)
        body = {'action': action, 'request_ref': record.public_id, 'release_ref': release_ref, 'operation_ref': operation_ref,
                'lease_epoch': lease_epoch, 'expected_revision': expected_revision, 'candidate_bundle_hash': candidate_bundle_hash}
        record._lock()
        existing = self.env['smb.release.target.receipt'].search([('operation_ref', '=', operation_ref)], limit=1)
        if existing:
            if existing.request_id != record or existing.request_hash != digest(body):
                raise ControlError('idempotency_conflict')
            return existing._scope()
        if candidate_bundle_hash != record.candidate_bundle_hash:
            raise ControlError('release_bundle_mismatch')
        if record.release_ref and record.release_ref != release_ref:
            raise ControlError('release_ref_conflict')
        if lease_epoch <= record.max_lease_epoch:
            raise ControlError('release_lease_fenced')
        authorized_env = record._authorized_env()
        authorized = record.with_env(authorized_env)
        authorized._validate_manifest(validate_candidate=action == 'apply')
        deployment = record.deployment_id.with_env(authorized_env)._scope(active=True)
        deployment._lock()
        if deployment.revision != expected_revision:
            raise ControlError('revision_conflict')
        if deployment.status != 'active':
            raise ControlError('release_target_unavailable')
        previous = deployment.active_snapshot_id
        if action == 'apply':
            if record.apply_receipt_id:
                raise ControlError('release_already_applied')
            if expected_revision != record.expected_revision or previous != record.previous_snapshot_id:
                raise ControlError('release_target_changed')
            version, bundle_hash = authorized.version_id, record.candidate_bundle_hash
        else:
            if not record.apply_receipt_id or record.rollback_receipt_id:
                raise ControlError('release_not_rollbackable')
            if previous != record.apply_receipt_id.snapshot_id:
                raise ControlError('release_target_changed')
            original = record.previous_snapshot_id
            if (original.snapshot_hash != digest(original.normalized_settings)
                    or original.normalized_settings != record.manifest['previous']['settings']
                    or original.snapshot_hash != record.manifest['previous']['snapshot_hash']):
                raise ControlError('snapshot_invalid')
            if self.env['smb.operation'].search_count([('goal_id.deployment_id', '=', deployment.id), ('status', 'in', ['dispatched', 'unknown'])]):
                raise ControlError('release_business_reconciliation_required')
            version = authorized._validate_release_asset(record.previous_snapshot_id.agent_version_id)
            bundle_hash = record.manifest['previous_bundle_hash']
        deployment._set({'agent_version_id': version.id})
        snapshot = deployment._activate({'profile': version.definition['model_profile']['version']}, expected_revision,
            release_provenance={'release_request_id': record.id, 'release_ref': release_ref, 'release_operation_ref': operation_ref,
                                'release_bundle_hash': bundle_hash})
        receipt = self.env['smb.release.target.receipt']._make(record.store_id, {
            'request_id': record.id, 'action': action, 'release_ref': release_ref, 'operation_ref': operation_ref,
            'lease_epoch': lease_epoch, 'request_hash': digest(body), 'snapshot_id': snapshot.id,
            'previous_snapshot_id': previous.id, 'received_at': now(self.env), 'executor_id': self.env.uid,
        })
        record._set({'release_ref': release_ref, 'max_lease_epoch': lease_epoch, action + '_receipt_id': receipt.id})
        record._event('release.target_' + action, receipt._as_payload())
        return receipt

    def _apply(self, release_ref, operation_ref, lease_epoch, expected_revision, candidate_bundle_hash):
        return self._change('apply', release_ref, operation_ref, lease_epoch, expected_revision, candidate_bundle_hash)

    def _rollback(self, release_ref, operation_ref, lease_epoch, expected_revision, candidate_bundle_hash):
        return self._change('rollback', release_ref, operation_ref, lease_epoch, expected_revision, candidate_bundle_hash)

    @atomic
    def _new_verification_goal(self, action):
        role(self.env, 'manager')
        if action not in ('apply', 'rollback'):
            raise ControlError('invalid_release_action', 422)
        record = self._scope(active=True)
        record._lock()
        receipt = record[action + '_receipt_id']
        if not receipt:
            raise ControlError('release_receipt_required')
        existing = record[action + '_goal_id']
        if existing:
            return existing._scope()
        deployment = record.deployment_id
        deployment._lock()
        if deployment.active_snapshot_id != receipt.snapshot_id or deployment.status != 'active':
            raise ControlError('release_target_changed')
        budget = self.env['smb.budget.account']._make(record.store_id, {
            'name': 'I6 ' + action + ' 업무 확인', 'currency': 'KRW', 'limit_minor': '50000',
            'committed_minor': '0', 'reserved_minor': '0', 'over_limit_minor': '0', 'revision': 1})
        stamp = now(self.env)
        delegation = self.env['smb.delegation']._make(record.store_id, {
            'grantor_id': self.env.uid, 'budget_id': budget.id, 'permitted_action_keys': [TOOL],
            'allowed_counterparty_refs': [TARGET], 'amount_limit_minor': '50000',
            'valid_from': stamp, 'valid_until': stamp + timedelta(hours=2), 'status': 'active', 'revision': 1})
        goal = self.env['smb.goal']._start(deployment, delegation, 'release-' + uuid4().hex, '10000', stamp + timedelta(hours=2), str(uuid4()))
        goal._configure_agent(INSTRUCTION, cost_usd='0.006')
        record._set({action + '_goal_id': goal.id})
        return goal

    @atomic
    def _verify(self, goal_ref, action):
        role(self.env, 'release_executor')
        if action not in ('apply', 'rollback'):
            raise ControlError('invalid_release_action', 422)
        record = self._scope()
        identifier(goal_ref)
        record._lock()
        receipt, goal = record[action + '_receipt_id'], record[action + '_goal_id']
        if not receipt or not goal or goal.public_id != goal_ref or goal.deployment_snapshot_id != receipt.snapshot_id:
            raise ControlError('release_verification_scope')
        existing = record[action + '_evidence']
        if existing:
            return existing
        deployment = record.deployment_id._scope(active=True)
        deployment._lock()
        snapshot = receipt.snapshot_id
        if (deployment.status != 'active' or deployment.active_snapshot_id != snapshot
                or deployment.agent_version_id != snapshot.agent_version_id or deployment.revision != snapshot.activation_revision
                or snapshot.snapshot_hash != digest(snapshot.normalized_settings)):
            raise ControlError('release_target_changed')
        runs = goal.agent_run_ids.filtered(lambda run: run.status == 'verified' and run.execution_kind == 'real').sorted('id', reverse=True)
        if goal.status != 'succeeded' or not runs or len(goal.operation_ids) != 1:
            raise ControlError('release_business_result_required')
        run, operation = runs[0], goal.operation_ids
        events = run._trace_ready()
        citations = goal._validate_citations(run.result.get('decision', {}), run)
        budget = goal.budget_id
        if (operation.status != 'confirmed' or operation.actual_minor != '10000' or operation.reservation_ids.state != 'committed'
                or budget.committed_minor != '10000' or budget.reserved_minor != '0' or budget.over_limit_minor != '0'
                or run.result.get('artifact_hash') != receipt.snapshot_id.agent_version_id.artifact_hash
                or run.result.get('snapshot_ref') != receipt.snapshot_id.public_id
                or run.result.get('business_budget') != budget._as_payload()
                or run.result.get('operation_refs') != goal.operation_ids.mapped('public_id')
                or not any('10,000' in citation['quote'] for citation in citations)):
            raise ControlError('release_business_result_mismatch')
        evidence = {'verified': True, 'action': action, 'request_ref': record.public_id, 'release_ref': record.release_ref,
            'operation_ref': receipt.operation_ref, 'goal_ref': goal.public_id, 'run_ref': run.public_id,
            'thread_ref': goal.runtime_thread_id, 'snapshot_ref': receipt.snapshot_id.public_id,
            'snapshot_hash': receipt.snapshot_id.snapshot_hash, 'version_ref': goal.agent_version_id.public_id,
            'artifact_hash': goal.agent_version_id.artifact_hash, 'candidate_bundle_hash': record.candidate_bundle_hash,
            'target_bundle_hash': receipt.snapshot_id.candidate_bundle_hash, 'trace_event_refs': events.mapped('public_id'),
            'trace_hash': digest([{'kind': event.kind, 'payload': event.payload} for event in events.sorted('id')]),
            'model_budget': goal._agent_budget(), 'business_budget': budget._as_payload(),
            'operation_refs': goal.operation_ids.mapped('public_id'), 'actual_amount_minor': operation.actual_minor,
            'execution_kind': run.execution_kind, 'verified_at': iso(now(self.env))}
        record._set({action + '_evidence': evidence})
        record._event('release.target_business_verified', {'request_ref': record.public_id, 'action': action,
                                                         'goal_ref': goal.public_id, 'run_ref': run.public_id})
        return evidence

    def _as_payload(self):
        record = self._scope()
        deployment = record.deployment_id
        return {'request_ref': record.public_id, 'environment': 'local-synthetic', 'deployment_ref': deployment.public_id,
            'expected_revision': record.expected_revision, 'previous_snapshot_ref': record.previous_snapshot_id.public_id,
            'previous_version_ref': record.previous_snapshot_id.agent_version_id.public_id, 'version_ref': record.version_id.public_id,
            'artifact_hash': record.version_id.artifact_hash, 'candidate_bundle_hash': record.candidate_bundle_hash,
            'manifest': record.manifest, 'authorizer_ref': record.authorizer_id.id, 'expires_at': iso(record.expires_at),
            'release_ref': record.release_ref or None, 'status': record.status,
            'current': {'deployment_ref': deployment.public_id, 'status': deployment.status, 'revision': deployment.revision,
                        'snapshot_ref': deployment.active_snapshot_id.public_id, 'version_ref': deployment.agent_version_id.public_id,
                        'artifact_hash': deployment.agent_version_id.artifact_hash},
            'apply_receipt': record.apply_receipt_id._as_payload() if record.apply_receipt_id else None,
            'rollback_receipt': record.rollback_receipt_id._as_payload() if record.rollback_receipt_id else None,
            'apply_goal_ref': record.apply_goal_id.public_id or None, 'rollback_goal_ref': record.rollback_goal_id.public_id or None,
            'apply_evidence': record.apply_evidence or None, 'rollback_evidence': record.rollback_evidence or None}

    def action_apply_goal(self):
        goal = self._new_verification_goal('apply')
        return {'type': 'ir.actions.act_window', 'name': '적용 후 업무 확인', 'res_model': 'smb.goal', 'res_id': goal.id, 'view_mode': 'form'}

    def action_rollback_goal(self):
        goal = self._new_verification_goal('rollback')
        return {'type': 'ir.actions.act_window', 'name': '복귀 후 업무 확인', 'res_model': 'smb.goal', 'res_id': goal.id, 'view_mode': 'form'}


class ReleaseTargetReceipt(models.Model):
    _name = 'smb.release.target.receipt'
    _inherit = 'smb.control.record'
    _description = 'Immutable target effect receipt; canonical operation remains in external release control'

    request_id = fields.Many2one('smb.release.target.request', required=True, readonly=True, check_company=True, ondelete='restrict')
    action = fields.Selection([('apply', '환경 적용'), ('rollback', '이전 구성 복귀')], required=True, readonly=True)
    release_ref = fields.Char(required=True, readonly=True)
    operation_ref = fields.Char(required=True, readonly=True, index=True)
    lease_epoch = BigEpoch(required=True, readonly=True)
    request_hash = fields.Char(required=True, readonly=True)
    snapshot_id = fields.Many2one('smb.agent.deployment.snapshot', required=True, readonly=True, check_company=True, ondelete='restrict')
    previous_snapshot_id = fields.Many2one('smb.agent.deployment.snapshot', required=True, readonly=True, check_company=True, ondelete='restrict')
    received_at = fields.Datetime(required=True, readonly=True)
    executor_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')

    _operation_unique = models.Constraint('UNIQUE(operation_ref)', 'This release effect is already recorded.')
    _action_unique = models.Constraint('UNIQUE(request_id, action)', 'This target request already has this effect.')

    def _set(self, values):
        raise ControlError('release_receipt_is_immutable')

    def _as_payload(self):
        record = self._scope()
        snapshot = record.snapshot_id
        return {'status': 'confirmed', 'action': record.action, 'request_ref': record.request_id.public_id,
            'release_ref': record.release_ref, 'operation_ref': record.operation_ref, 'lease_epoch': record.lease_epoch,
            'request_hash': record.request_hash, 'bundle_hash': record.request_id.candidate_bundle_hash,
            'candidate_bundle_hash': record.request_id.candidate_bundle_hash, 'target_bundle_hash': snapshot.candidate_bundle_hash,
            'snapshot_ref': snapshot.public_id, 'snapshot_hash': snapshot.snapshot_hash,
            'version_ref': snapshot.agent_version_id.public_id, 'artifact_hash': snapshot.agent_version_id.artifact_hash,
            'deployment_revision': snapshot.activation_revision, 'previous_snapshot_ref': record.previous_snapshot_id.public_id,
            'received_at': iso(record.received_at), 'execution_mode': 'synthetic'}


class ReleaseDeploymentSnapshot(models.Model):
    _inherit = 'smb.agent.deployment.snapshot'

    release_request_id = fields.Many2one('smb.release.target.request', readonly=True, check_company=True, ondelete='restrict')
    release_ref = fields.Char(readonly=True)
    release_operation_ref = fields.Char(readonly=True)
    release_bundle_hash = fields.Char(readonly=True)


class ReleaseDeployment(models.Model):
    _inherit = 'smb.agent.deployment'

    def action_new_snapshot(self):
        self._scope()
        if self.env['smb.release.target.receipt'].search_count([('request_id.deployment_id', '=', self.id)]):
            raise ControlError('release_control_required')
        return super().action_new_snapshot()


class ReleaseAgentVersion(models.Model):
    _inherit = 'smb.agent.version'

    def action_request_release(self):
        role(self.env, 'manager')
        self._scope()
        return {'type': 'ir.actions.act_window', 'name': '합성 환경 적용 요청', 'res_model': 'smb.release.target.intake',
                'view_mode': 'form', 'target': 'new', 'context': {'default_version_id': self.id, 'default_store_id': self.store_id.id}}


class ReleaseTargetIntake(models.TransientModel):
    _name = 'smb.release.target.intake'
    _description = 'Authorize one published asset for one local synthetic target'

    store_id = fields.Many2one('smb.store', required=True, readonly=True, string='사업장')
    version_id = fields.Many2one('smb.agent.version', required=True, readonly=True, string='적용할 게시 자산')
    deployment_id = fields.Many2one('smb.agent.deployment', required=True, string='적용할 합성 환경')
    reason = fields.Text(required=True, string='적용 목적')
    request_key = fields.Char(default=lambda self: str(uuid4()), required=True, readonly=True)

    def action_register(self):
        self.ensure_one()
        record = self.env['smb.release.target.request']._new(self.deployment_id, self.version_id, self.reason, self.request_key)
        return {'type': 'ir.actions.act_window', 'name': '환경 적용·복귀', 'res_model': record._name, 'res_id': record.id, 'view_mode': 'form'}
