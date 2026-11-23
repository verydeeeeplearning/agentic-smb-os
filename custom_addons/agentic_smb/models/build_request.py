from datetime import timedelta
from uuid import uuid4

from odoo import api, fields, models
from odoo.exceptions import AccessError

from .. import build_request_contract as contract, read_rules
from .agent_inference import validate_trace
from .agent_profile import PROFILE, cost_micro
from .control_record import BigEpoch, ControlError, atomic, canonical, digest, identifier, iso, lookup, now, remember, role
from .tool_pack import installed_modules
from .read_handlers import find_read_tool, read_business_tool

_PROFILE = dict(PROFILE, version='build-luna-1', max_calls=contract.MAX_CALLS, max_tool_calls=0,
                prompt_version='build-purpose@1', tool_registry_version='none', max_input_bytes=contract.MAX_INPUT_BYTES)
_LABELS = {'queued': '대기 중', 'running': '실행 중', 'proposed': '제안 준비', 'applied': '적용 완료',
           'failed': '처리하지 못함', 'refused': '이번 달 제작 한도를 다 썼습니다', 'cancelled': '취소됨', 'expired': '기한 지남'}


class BuildRequest(models.Model):
    _name = 'smb.build.request'
    _inherit = 'smb.control.record'
    _description = 'Agent 제작 요청'
    _order = 'id desc'

    owner_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    purpose = fields.Selection([(name, name) for name in contract.PURPOSES], required=True, readonly=True)
    status = fields.Selection([(name, _LABELS[name]) for name in contract.STATES], required=True, readonly=True, index=True)
    packet = fields.Json(required=True, readonly=True, groups='agentic_smb.group_smb_build_worker')
    read_facts = fields.Json(readonly=True, groups='agentic_smb.group_smb_build_worker')
    proposal = fields.Json(readonly=True)
    submitted_hash = fields.Char(readonly=True)
    error_code = fields.Char(readonly=True)
    expires_at = fields.Datetime(required=True, readonly=True)
    requested_at = fields.Datetime(required=True, readonly=True)
    thread_ref = fields.Char(required=True, readonly=True)
    source_ref = fields.Char(readonly=True)
    lease_epoch = BigEpoch(readonly=True)
    lease_expires_at = fields.Datetime(readonly=True)
    call_ids = fields.One2many('smb.build.call', 'request_id', readonly=True)

    def _purpose(self, name):
        service = contract.build_purpose(name, installed_modules(self.env))
        if service is None:
            raise ControlError('build_purpose_unavailable', 422)
        return service

    @api.model
    @atomic
    def _new(self, store, purpose, packet, key, *, source_ref=None):
        role(self.env, 'user')
        store.ensure_one()
        store.check_access('read')
        if not store.active or store.company_id not in self.env.companies or self.env.user not in store.sudo().member_ids:
            raise ControlError('store_unavailable', 403)
        self._purpose(purpose)
        if (not isinstance(packet, dict) or set(packet) != {'system', 'input', 'schema'}
                or not isinstance(packet['system'], str) or not packet['system'].strip() or not isinstance(packet['schema'], dict)
                or len(canonical(packet).encode()) > contract.MAX_INPUT_BYTES):
            raise ControlError('invalid_build_input', 422)
        route = 'build.new:' + store.public_id
        source_ref = identifier(source_ref) if source_ref else False
        replay, kh, rh = lookup(self.env, route, key, [purpose, packet, source_ref])
        if replay:
            return self.search([('public_id', '=', replay.response_payload['request_ref'])], limit=1)._owner()
        at = now(self.env)
        allowance = self.env['smb.build.allowance']._admit(store.company_id, at, purpose)
        rec = self._make(store, {'owner_id': self.env.uid, 'purpose': purpose, 'status': 'queued', 'packet': packet,
                                 'thread_ref': str(uuid4()), 'source_ref': source_ref, 'requested_at': at,
                                 'expires_at': at + contract.REQUEST_LIFETIME})
        rec._audit('requested', {'purpose': purpose, 'input_hash': digest(packet), 'remaining_micro_usd': allowance})
        remember(self.env, store, route, kh, rh, {'request_ref': rec.public_id})
        return rec

    def _owner(self):
        role(self.env, 'user')
        record = self._scope()
        if record.owner_id != self.env.user:
            raise ControlError('build_owner_required', 403)
        return record

    def _worker(self):
        role(self.env, 'build_worker')
        return self._scope(active=True)

    def _audit(self, event, body=None):
        return self._event('build.' + event, dict(body or {}, request_ref=self.public_id, thread_ref=self.thread_ref))

    def _transition(self, target, **updates):
        if target not in contract.TRANSITIONS.get(self.status, ()):
            raise ControlError('build_state_conflict')
        self._set(dict(updates, status=target))
        self._audit(target, {'code': updates['error_code']} if updates.get('error_code') else None)

    def _expire(self, at):
        if self.expires_at <= at and 'expired' in contract.TRANSITIONS.get(self.status, ()):
            self._transition('expired')
            return True
        return self.status == 'expired'

    @api.model
    @atomic
    def _queue(self):
        role(self.env, 'build_worker')
        at = now(self.env)
        visible = self.search([('status', '=', 'queued'), ('store_id.active', '=', True)], order='id asc', limit=32)
        queue = []
        for record in visible:
            if record.expires_at > at:
                queue.append(record.public_id)
                continue
            record._lock()
            record._expire(at)
        return queue

    @atomic
    def _claim(self, epoch):
        record = self._worker()
        record._lock()
        at = now(self.env)
        if type(epoch) is not int or not 1 <= epoch < 2**63 or epoch < record.lease_epoch:
            raise ControlError('build_lease_stale', 409)
        if record._expire(at):
            return record._payload()
        if record.status == 'queued':
            record._transition('running', lease_epoch=epoch, lease_expires_at=at + timedelta(seconds=60))
        elif record.status != 'running' or epoch != record.lease_epoch or record.lease_expires_at <= at:
            raise ControlError('build_lease_stale', 409)
        return record._payload(worker=True)

    def _guard(self, epoch, *, closed=()):
        record = self._worker()
        record._lock()
        at = now(self.env)
        if type(epoch) is not int or epoch != record.lease_epoch or not record.lease_expires_at or record.lease_expires_at <= at:
            raise ControlError('build_lease_stale')
        if record.status not in ('running', *closed) or record.expires_at <= at:
            raise ControlError('build_state_conflict')
        return record

    @atomic
    def _reserve(self, epoch, key):
        record = self._guard(epoch)
        route = 'build.reserve:' + record.public_id
        replay, kh, rh = lookup(self.env, route, key, [epoch])
        if replay:
            return replay.response_payload['call_ref']
        calls = record.call_ids
        if any(call.status in ('held', 'unknown') for call in calls):
            raise ControlError('model_usage_unresolved')
        limit = contract.call_limit(record.purpose)
        if len(calls) >= limit or sum(calls.mapped('actual_micro_usd')) + contract.CALL_CAP_MICRO_USD > limit * contract.CALL_CAP_MICRO_USD:
            raise ControlError('model_budget_exhausted')
        record._set({'lease_expires_at': now(self.env) + timedelta(seconds=60)})
        call = self.env['smb.build.call']._make(record.store_id, {'request_id': record.id, 'status': 'held'})
        record._audit('model.reserved', {'call_ref': call.public_id, 'reserved_micro_usd': contract.CALL_CAP_MICRO_USD})
        remember(self.env, record.store_id, route, kh, rh, {'call_ref': call.public_id})
        return call.public_id

    @atomic
    def _log(self, epoch, kind, payload, key):
        record = self._guard(epoch, closed=('proposed', 'failed', 'refused'))
        validate_trace(kind, payload)
        route = 'build.trace:' + record.public_id
        replay, kh, rh = lookup(self.env, route, key, [kind, payload])
        if replay:
            return replay.response_payload['event_ref']
        event = record._audit(kind, payload).public_id
        remember(self.env, record.store_id, route, kh, rh, {'event_ref': event})
        return event

    @atomic
    def _read_operation_tool(self, epoch, tool_key, args):
        record = self._guard(epoch)
        if record.purpose != 'ops_chat' or not isinstance(tool_key, str):
            raise ControlError('tool_not_in_asset', 403)
        tool = find_read_tool(self.env, tool_key)
        if tool.to_dict() not in record.packet['input']['reads']:
            raise ControlError('tool_not_in_asset', 403)
        self.env['smb.job.function']._require(record.owner_id, record.store_id, [tool.function], 'call')
        try:
            args = tool.checked_arguments(args)
            key, args_hash = read_rules.read_key(tool_key, args)
            facts = record.read_facts or {}
            if key in facts:
                return facts[key]
            index, remaining = read_rules.budget(facts)
            if index > 4:
                raise ValueError('read_limit_exceeded')
        except ValueError as error:
            raise ControlError(str(error), 422) from error
        output = read_business_tool(self.env, record.owner_id, record.store_id, tool_key, args)
        output['evidence_ref'] = f'read:{record.public_id}:{index}'
        size = len(read_rules.json_bytes(output))
        if size > remaining:
            raise ControlError('read_limit_exceeded', 422)
        record._set({'read_facts': dict(facts, **{key: output})})
        record._audit('tool.read', {'tool_key': tool_key, 'arguments_hash': args_hash, 'rows': len(output['rows']),
                                    'bytes': size, 'evidence_ref': output['evidence_ref']})
        return output

    @atomic
    def _propose(self, epoch, proposal):
        record = self._guard(epoch, closed=('proposed', 'failed'))
        if len(canonical(proposal).encode()) > contract.MAX_INPUT_BYTES:
            raise ControlError('invalid_build_proposal', 422)
        submitted = digest(proposal)
        if record.status != 'running':
            if record.submitted_hash != submitted:
                raise ControlError('build_state_conflict')
            return record._payload()
        if not record.call_ids or any(call.status != 'settled' for call in record.call_ids):
            raise ControlError('build_usage_missing')
        try:
            normalized = record._purpose(record.purpose).validate(record, proposal)
        except (ControlError, ValueError):
            record._transition('failed', error_code='build_proposal_invalid', submitted_hash=submitted)
        else:
            record._transition('proposed', proposal=normalized, submitted_hash=submitted)
        return record._payload()

    @atomic
    def _fail(self, epoch, code):
        record = self._guard(epoch, closed=('failed',))
        if record.status == 'running':
            record._transition('failed', error_code=identifier(code))
        return record._payload()

    @atomic
    def _apply(self):
        record = self._owner()
        record._lock()
        if record._expire(now(self.env)) or record.status == 'applied':
            return record._payload()
        if record.status != 'proposed':
            raise ControlError('build_state_conflict')
        record._purpose(record.purpose).apply(record, record.proposal)
        record._transition('applied')
        return record._payload()

    @atomic
    def _cancel(self):
        record = self._owner()
        record._lock()
        if not record._expire(now(self.env)) and record.status != 'cancelled':
            record._transition('cancelled')
        return record._payload()

    def _payload(self, worker=False):
        at = now(self.env)
        status = 'expired' if self.expires_at <= at and 'expired' in contract.TRANSITIONS.get(self.status, ()) else self.status
        payload = {'request_ref': self.public_id, 'thread_ref': self.thread_ref, 'purpose': self.purpose,
                   'status': status, 'label': _LABELS[status], 'error_code': self.error_code or None,
                   'expires_at': iso(self.expires_at), 'proposal': self.proposal or None,
                   'allowance': self.env['smb.build.allowance']._remaining(self.company_id, at)}
        if worker:
            payload.update(packet=self.packet, profile=dict(_PROFILE, max_calls=contract.call_limit(self.purpose)),
                           company_ref=self.company_id.id, lease_epoch=self.lease_epoch)
        return payload


class BuildCall(models.Model):
    _name = 'smb.build.call'
    _inherit = 'smb.control.record'
    _description = 'Agent 제작 모델 호출'

    request_id = fields.Many2one('smb.build.request', required=True, readonly=True, ondelete='restrict', check_company=True)
    status = fields.Selection([(name, name) for name in contract.CALL_STATES], required=True, readonly=True)
    input_tokens = fields.Integer(readonly=True)
    output_tokens = fields.Integer(readonly=True)
    response_id = fields.Char(readonly=True)
    actual_micro_usd = BigEpoch(readonly=True)

    @atomic
    def _report(self, epoch, status, usage):
        call = self._scope()
        request = call.request_id._guard(epoch, closed=('failed', 'refused', 'cancelled'))
        call._lock()
        if status == 'settled':
            inputs, outputs, response_id = usage
            identifier(response_id)
            if any(type(value) is not int or not 0 <= value <= 2147483647 for value in (inputs, outputs)):
                raise ControlError('invalid_usage', 422)
            actual = cost_micro(inputs, outputs, _PROFILE)
            values = {'input_tokens': inputs, 'output_tokens': outputs, 'response_id': response_id, 'actual_micro_usd': actual}
        else:
            actual, values = 0, {'actual_micro_usd': 0}
        if status == call.status and all(call[name] == value for name, value in values.items()):
            return call.status
        if call.status != 'held' or status not in ('settled', 'unknown', 'refused'):
            raise ControlError('usage_conflict')
        call._set(dict(values, status=status))
        request._audit('model.' + status, dict(values, call_ref=call.public_id))
        if request.status == 'running':
            if status == 'refused':
                request._transition('refused', error_code='model_budget_exhausted')
            elif status == 'unknown' or actual > contract.CALL_CAP_MICRO_USD:
                request._transition('failed', error_code='model_usage_unresolved' if status == 'unknown' else 'model_budget_overrun')
        return call.status


class BuildAllowance(models.Model):
    _name = 'smb.build.allowance'
    _description = '회사별 제작 잔여 한도 사본'

    company_id = fields.Many2one('res.company', required=True, readonly=True, index=True, ondelete='cascade')
    cap_micro_usd = BigEpoch(required=True, readonly=True)
    settled_micro_usd = BigEpoch(required=True, readonly=True)
    held_micro_usd = BigEpoch(required=True, readonly=True)
    checked_at = fields.Datetime(required=True, readonly=True)

    _company_unique = models.Constraint('UNIQUE(company_id)', 'One build allowance per company.')

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError(self.env._('Use the build worker to refresh the allowance.'))

    def write(self, vals):
        raise AccessError(self.env._('Use the build worker to refresh the allowance.'))

    def unlink(self):
        raise AccessError(self.env._('Build allowance cannot be deleted.'))

    @api.model
    @atomic
    def _refresh(self, company_id, cap, settled, held):
        role(self.env, 'build_worker')
        if type(company_id) is not int or company_id not in self.env.companies.ids:
            raise ControlError('company_unavailable', 403)
        if any(type(value) is not int or not 0 <= value < 2**63 for value in (cap, settled, held)):
            raise ControlError('invalid_build_allowance', 422)
        model = self.sudo()
        record = model.search([('company_id', '=', company_id)], limit=1)
        values = {'cap_micro_usd': cap, 'settled_micro_usd': settled, 'held_micro_usd': held, 'checked_at': now(self.env)}
        if record:
            super(BuildAllowance, record).write(values)
        else:
            super(BuildAllowance, model).create(dict(values, company_id=company_id))
        return contract.remaining(cap, settled, held, 0)

    def _admit(self, company, at, purpose=None):
        left = self._remaining(company, at, serialize=True)
        if left is not None and left < contract.call_limit(purpose) * contract.CALL_CAP_MICRO_USD:
            raise ControlError('build_allowance_exhausted')
        return left

    def _remaining(self, company, at, *, serialize=False):
        allowance = self.sudo().search([('company_id', '=', company.id)], limit=1)
        if not allowance or at - allowance.checked_at > contract.FRESHNESS:
            return None
        if serialize:
            # Conflicting admissions restart against a fresh repeatable-read snapshot.
            self.env.cr.execute('UPDATE smb_build_allowance SET cap_micro_usd = cap_micro_usd WHERE id = %s', [allowance.id])
        requests = self.env['smb.build.request'].sudo()
        domain = [('company_id', '=', company.id), ('status', '=', 'queued'), ('expires_at', '>', at)]
        return contract.remaining(allowance.cap_micro_usd, allowance.settled_micro_usd, allowance.held_micro_usd,
                                  requests.search_count(domain), requests.search_count(domain + [('purpose', '=', 'ops_chat')]))
