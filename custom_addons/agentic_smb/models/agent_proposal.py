from datetime import timedelta

from odoo import api, fields, models

from ..proposal_contract import KINDS, validate
from .control_record import ControlError, atomic, identifier, lookup, now, remember, role
from .decision_source import DecisionSource, decision_source
from .pack_runtime import check_pack_admission

_OPERATIONS = {}


def register_proposal(kind, model, validate_record, apply):
    if kind not in KINDS or kind in _OPERATIONS:
        raise ValueError('agent_proposal_kind_invalid')
    _OPERATIONS[kind] = (model, validate_record, apply)


class AgentProposal(models.Model):
    _name = 'smb.agent.proposal'
    _inherit = 'smb.control.record'
    _description = 'Agent가 맡아 할 일의 제안'
    _rec_name = 'name'

    name = fields.Char(required=True, readonly=True)
    kind = fields.Selection([(key, key) for key in KINDS], required=True, readonly=True)
    payload = fields.Json(required=True, readonly=True)
    requested_by_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    source_ref = fields.Char(readonly=True)
    status = fields.Selection([('open', '확인 대기'), ('accepted', '맡김'), ('declined', '거절'), ('expired', '기한 지남')],
                              required=True, readonly=True, index=True)
    expires_at = fields.Datetime(required=True, readonly=True, index=True)
    result_ref = fields.Char(readonly=True)
    result_model = fields.Char(readonly=True)
    result_id = fields.Integer(readonly=True)

    @api.model
    def _operation(self, kind):
        registered = _OPERATIONS.get(kind)
        if not registered or registered[0] not in self.env:
            raise ControlError('agent_proposal_kind_unavailable', 422)
        return registered[1:]

    @api.model
    @atomic
    def _new(self, store, kind, payload, key, *, source_ref=False):
        store = store.with_env(self.env)
        store.check_access('read')
        if store.company_id not in self.env.companies:
            raise ControlError('store_unavailable', 403)
        self.env['smb.job.function']._require(self.env.user, store, (), 'admit')
        try:
            validate(kind, payload)
        except ValueError as error:
            raise ControlError(str(error), 422) from error
        check, _apply = self._operation(kind)
        source = identifier(source_ref) if source_ref else False
        route = 'agent.proposal:' + store.public_id
        cached, kh, rh = lookup(self.env, route, key, [kind, payload, source])
        if cached:
            return self.search([('public_id', '=', cached.response_payload['proposal_ref'])], limit=1)._scope()
        name = check(self.env, store, payload)
        record = self._make(store, {'name': name, 'kind': kind, 'payload': payload, 'requested_by_id': self.env.uid,
            'source_ref': source, 'status': 'open', 'expires_at': now(self.env) + timedelta(hours=2)})
        remember(self.env, store, route, kh, rh, {'proposal_ref': record.public_id})
        record._event('agent.proposal.opened', {'proposal_ref': record.public_id, 'kind': kind, 'source_ref': source})
        return record

    @atomic
    def _decide(self, accept, key):
        record = self._scope(active=True)
        identifier(key)
        if record.requested_by_id != self.env.user:
            raise ControlError('agent_proposal_owner_required', 403)
        self.env['smb.job.function']._require(self.env.user, record.store_id, (), 'decide')
        record._lock()
        target = 'accepted' if accept else 'declined'
        if record.status == target:
            return record
        if record.status != 'open' or record.expires_at <= now(self.env):
            raise ControlError('agent_proposal_unavailable', 409)
        values = {'status': target}
        if accept:
            check, run = record._operation(record.kind)
            if check(self.env, record.store_id, record.payload) != record.name:
                raise ControlError('agent_proposal_changed', 409)
            result = run(self.env, record.store_id, record.payload, record.public_id)
            values.update(result_ref=result.public_id, result_model=result._name, result_id=result.id)
        record._set(values)
        record._event('agent.proposal.' + target, {'proposal_ref': record.public_id, 'result_ref': record.result_ref})
        return record

    @api.model
    def _expire_lapsed(self):
        if not self.env.su:
            raise ControlError('role_forbidden', 403)
        count = 0
        for record in self.search([('status', '=', 'open'), ('expires_at', '<=', now(self.env))], limit=100):
            record._lock()
            if record.status == 'open':
                record._set({'status': 'expired'})
                record._event('agent.proposal.expired', {'proposal_ref': record.public_id})
                count += 1
        return count

    def action_accept(self):
        record = self._decide(True, self.public_id)
        return {'type': 'ir.actions.act_window', 'res_model': record.result_model, 'res_id': record.result_id,
                'view_mode': 'form', 'views': [(False, 'form')], 'target': 'current'}

    def action_decline(self):
        self._decide(False, self.public_id)
        return True


def _pack_subject(env, store, payload):
    role(env, 'manager')
    version = env['smb.agent.version'].search([('public_id', '=', payload['version_ref']),
        ('publication_kind', '=', 'published_asset'), ('store_id', '=', store.id)], limit=1)
    if not version:
        raise ControlError('agent_proposal_target_unavailable', 404)
    return version._validate_pack_asset()


def _validate_pack(env, store, payload):
    version = _pack_subject(env, store, payload)
    pack, _store = env['smb.pack.run']._checked_subject(version, payload['subject'])
    check_pack_admission(env, env.user, store, pack, version)
    return env._('%s 실행을 맡길까요?', version.name)


def _start_pack(env, store, payload, key):
    return env['smb.pack.run']._new(_pack_subject(env, store, payload), payload['subject'], key)


register_proposal('pack.run', 'smb.pack.run', _validate_pack, _start_pack)


@decision_source('agent.proposal')
class ProposalSource(DecisionSource):
    model = 'smb.agent.proposal'
    domain = [('status', '=', 'open')]

    def _decision_recipients(self, record):
        return {user.id: 'requester' for user in self._people(record.store_id) & record.requested_by_id}

    def _card(self, record):
        pending = record.expires_at > now(self.env)
        return self._make_card(record, question=record.name, status='pending' if pending else 'expired',
            actions=('open', 'approve', 'decline') if pending and record.requested_by_id == self.env.user else ('open',),
            expires_at=record.expires_at, expiry_text='확인하지 않으면 기한이 지나 제안이 닫힙니다.',
            evidence=(record.source_ref,) if record.source_ref else ())

    def _decision_expire(self):
        return self._expire('_expire_lapsed')

    def _act_record(self, record, action, values, key):
        if action == 'approve':
            return record.action_accept()
        if action == 'decline':
            return record.action_decline()
        return super()._act_record(record, action, values, key)
