from datetime import timedelta

from odoo import fields, models

from odoo.addons.agentic_smb.models.control_record import BOUNDARY, TARGET, TOOL, ControlError, atomic, digest, lookup, money, now, remember, role
from odoo.addons.agentic_smb.models.agent_profile import PROFILE, PROFILE_KEY


class SmbAgentDeployment(models.Model):
    _name = 'smb.agent.deployment'
    _inherit = 'smb.control.record'
    _description = 'I2 synthetic deployment binding'
    _rec_name = 'name'

    name = fields.Char(required=True, readonly=True)
    agent_version_id = fields.Many2one('smb.agent.version', required=True, readonly=True, ondelete='restrict', check_company=True)
    active_snapshot_id = fields.Many2one('smb.agent.deployment.snapshot', readonly=True, ondelete='restrict', check_company=True)
    status = fields.Selection([('active', '시험 환경 활성'), ('paused', '중지')], required=True, readonly=True)
    revision = fields.Integer(required=True, readonly=True)
    execution_mode = fields.Selection([('synthetic', '합성 실행')], required=True, readonly=True)

    @atomic
    def _setup(self, store, name, limit_minor, key, agent_version=None):
        role(self.env, 'manager')
        store = store.with_user(self.env.user)
        store.ensure_one()
        store.check_access('read')
        if not store.active or store.company_id not in self.env.companies or not isinstance(name, str) or not name.strip() or len(name) > 100:
            raise ControlError('invalid_setup', 422)
        limit = money(limit_minor)
        body = [store.public_id, name, limit_minor]
        if agent_version is not None:
            agent_version = agent_version.with_env(self.env)._validate_asset()
            if agent_version.store_id != store:
                raise ControlError('version_store_mismatch', 403)
            body.append(agent_version.public_id)
        cached, kh, rh = lookup(self.env, 'setup', key, body)
        if cached:
            return cached.response_payload
        version = agent_version or self.env['smb.agent.version']._make(store, {
            'name': name, 'definition': {'mode': 'synthetic', 'tool_key': TOOL, 'target': TARGET, 'policy_version': 'i2-1'},
            'artifact_hash': digest(['i2-1', TOOL, TARGET]), 'execution_mode': 'synthetic', 'publication_kind': 'builtin_test_fixture',
        })
        deployment = self._make(store, {'name': name, 'agent_version_id': version.id, 'status': 'active', 'revision': 1, 'execution_mode': 'synthetic'})
        deployment._activate({'profile': 'i2-1'})
        budget = self.env['smb.budget.account']._make(store, {
            'name': name, 'currency': 'KRW', 'limit_minor': str(limit),
            'committed_minor': '0', 'reserved_minor': '0', 'over_limit_minor': '0', 'revision': 1,
        })
        stamp = now(self.env)
        delegation = self.env['smb.delegation']._make(store, {
            'grantor_id': self.env.uid, 'budget_id': budget.id, 'permitted_action_keys': [TOOL],
            'allowed_counterparty_refs': [TARGET], 'amount_limit_minor': str(limit),
            'valid_from': stamp, 'valid_until': stamp + timedelta(days=1), 'status': 'active', 'revision': 1,
        })
        result = {'deployment_ref': deployment.public_id, 'snapshot_ref': deployment.active_snapshot_id.public_id,
                  'budget_ref': budget.public_id, 'delegation_ref': delegation.public_id, 'boundary': dict(BOUNDARY)}
        remember(self.env, store, 'setup', kh, rh, result)
        deployment._event('synthetic.setup_created', result)
        return result

    @atomic
    def _activate(self, settings, expected_revision=None, release_provenance=None):
        role(self.env, 'manager')
        deployment = self._scope(active=True)
        if not isinstance(settings, dict) or set(settings) - {'profile'} or not isinstance(settings.get('profile'), str) or len(settings['profile']) > 80:
            raise ControlError('invalid_synthetic_settings', 422)
        deployment._lock()
        if expected_revision is not None and (type(expected_revision) is not int or deployment.revision != expected_revision):
            raise ControlError('revision_conflict')
        revision = deployment.revision + 1
        normalized = {'execution_mode': 'synthetic', 'provider_adapter': 'sqlite-idempotent-v1',
                      'tool_key': TOOL, 'target': TARGET, 'profile': settings['profile'],
                      'agent_asset_hash': deployment.agent_version_id.artifact_hash,
                      'store_ref': deployment.store_id.public_id, 'activation_revision': revision}
        if settings['profile'] == PROFILE_KEY:
            normalized['model_profile'] = dict(PROFILE)
        if deployment.agent_version_id.compilation_id:
            version = deployment.agent_version_id._validate_asset()
            report = version.compilation_id
            normalized.update(model_profile=version.definition['model_profile'], compilation_ref=report.public_id,
                              knowledge_snapshot_ref=report.knowledge_snapshot_id.public_id,
                              asset_stage=version.publication_kind, profile=version.definition['model_profile']['version'])
        provenance = release_provenance or {}
        if provenance:
            if (set(provenance) != {'release_request_id', 'release_ref', 'release_operation_ref', 'release_bundle_hash'}
                    or type(provenance['release_request_id']) is not int
                    or not self.env['smb.release.target.request'].browse(provenance['release_request_id']).exists()):
                raise ControlError('invalid_release_provenance')
            normalized.update(release_ref=provenance['release_ref'], release_operation_ref=provenance['release_operation_ref'],
                              release_bundle_hash=provenance['release_bundle_hash'])
        snapshot = self.env['smb.agent.deployment.snapshot']._make(deployment.store_id, {
            'deployment_id': deployment.id, 'agent_version_id': deployment.agent_version_id.id,
            'activation_revision': revision, 'normalized_settings': normalized,
            'snapshot_hash': digest(normalized), 'candidate_bundle_hash': provenance.get('release_bundle_hash') or (deployment.agent_version_id.artifact_hash if deployment.agent_version_id.compilation_id else digest([normalized, 'builtin_test_fixture'])),
            'activated_at': now(self.env),
            **provenance,
        })
        deployment._set({'active_snapshot_id': snapshot.id, 'revision': revision, 'status': 'active'})
        deployment._event('synthetic.snapshot_activated', {'snapshot_ref': snapshot.public_id, 'snapshot_hash': snapshot.snapshot_hash})
        return snapshot

    def _as_payload(self):
        record = self._scope()
        return {'deployment_ref': record.public_id, 'status': record.status, 'revision': record.revision,
                'snapshot_ref': record.active_snapshot_id.public_id, 'boundary': dict(BOUNDARY)}

    @atomic
    def action_pause(self):
        role(self.env, 'manager')
        deployment = self._scope()
        deployment._lock()
        if deployment.status != 'paused':
            deployment._set({'status': 'paused', 'revision': deployment.revision + 1})
            deployment._event('deployment.paused', {'deployment_ref': deployment.public_id, 'revision': deployment.revision})
        return True

    def action_new_snapshot(self):
        self.ensure_one()
        self._activate({'profile': 'i2-profile-' + str(self.revision + 1)}, self.revision)
        return True
