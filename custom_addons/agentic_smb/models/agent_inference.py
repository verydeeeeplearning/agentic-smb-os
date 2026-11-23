import json

from odoo import api, fields, models

from .. import decision_protocol as protocol
from .agent_profile import cost_micro
from .control_record import ControlError, atomic, identifier, lookup, remember


def validate_trace(kind, payload):
    if kind not in ('model.input', 'model.output', 'model.error', 'tool.start', 'tool.end', 'tool.error',
                    'decision', 'result', 'failure', 'checkpoint') or not isinstance(payload, dict):
        raise ControlError('invalid_trace', 422)
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    if len(encoded.encode()) > 48000 or any('"' + k + '"' in encoded.lower() for k in (
            'api_key', 'authorization', 'lease_token', 'dispatch_token', 'reasoning', 'reasoning_content',
            'x-secret-key', 'x-access-key', 'secret_key', 'access_key')):
        raise ControlError('unsafe_trace', 422)


class SmbInferenceRun(models.AbstractModel):
    _name = 'smb.inference.run'
    _inherit = 'smb.control.record'
    _description = 'Shared scoped inference budget and acknowledged trace'

    _inference_call_model = None
    _inference_namespace = None
    _inference_trace_field = None
    _inference_required_tools = frozenset()
    _decision_model_keys = frozenset()

    actor_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    requested_by_id = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    thread_ref = fields.Char(required=True, readonly=True)
    execution_kind = fields.Selection([('real', '실제 모델'), ('stub', '모델 대역')], required=True, readonly=True)
    status = fields.Selection([(s, s) for s in ('running', 'verified', 'blocked', 'failed')], required=True, readonly=True)
    profile = fields.Json(required=True, readonly=True)
    sdk_versions = fields.Json(required=True, readonly=True)
    decision_protocol = fields.Integer(required=True, readonly=True, default=protocol.LEGACY)
    started_at = fields.Datetime(required=True, readonly=True)
    finished_at = fields.Datetime(readonly=True)
    result = fields.Json(readonly=True)
    inference_epoch = fields.Integer(required=True, readonly=True, default=0)

    def _owned(self):
        raise NotImplementedError('The domain run must check its current actor and authority.')

    def _requester(self):
        return self.sudo().requested_by_id

    def _set(self, values):
        if 'decision_protocol' in values:
            raise ControlError('decision_protocol_is_immutable')
        return super()._set(values)

    def _trace_context(self):
        return {}

    def _before_inference_reserve(self, reserved_micro_usd):
        return None

    @api.model
    def _new_decision_protocol(self):
        return protocol.CURRENT

    @api.model
    def _admit_decision_protocol(self, sdk_versions):
        selected = self._new_decision_protocol()
        if selected == protocol.CURRENT and not protocol.supports_current(sdk_versions):
            raise ControlError('decision_protocol_unsupported')
        return selected

    def _submitted_result(self):
        if self.decision_protocol == protocol.CURRENT:
            return protocol.model_part(self.result, self._decision_model_keys)
        return self.result

    def _require_received_decision(self, name, payload):
        kind = self._inference_namespace + '.agent.model.output'
        messages = (event.payload.get('message') for event in self._trace_ready() if event.kind == kind)
        if protocol.tool_matches(messages, name, payload) != 1 or self.call_ids.filtered(lambda call: call.status != 'settled' or call.overrun):
            raise ControlError(self._inference_namespace + '_decision_not_received')

    def _budget(self):
        return {'max_calls': 4, 'calls': len(self.call_ids), 'cost_limit_micro_usd': 6000,
            'used_or_held_micro_usd': sum(c.actual_micro_usd if c.status == 'settled' else c.reserved_micro_usd for c in self.call_ids),
            'unresolved_calls': len(self.call_ids.filtered(lambda c: c.status != 'settled'))}

    @atomic
    def _reserve(self, key):
        record = self._owned()
        route = record._inference_namespace + '.reserve:' + record.public_id
        cached, kh, rh = lookup(self.env, route, key, [])
        if cached:
            return self.env[record._inference_call_model].search([('public_id', '=', cached.response_payload['call_ref'])], limit=1)
        if record.status != 'running' or record.call_ids.filtered(lambda c: c.status != 'settled' or c.overrun):
            raise ControlError('model_usage_unresolved')
        reserve = cost_micro(record.profile['max_input_tokens'], record.profile['max_output_tokens'], record.profile)
        if len(record.call_ids) >= 4 or record._budget()['used_or_held_micro_usd'] + reserve > 6000:
            raise ControlError('model_budget_exhausted')
        record._before_inference_reserve(reserve)
        # Updating the locked row fences a waiting Repeatable Read transaction.
        record._set({'inference_epoch': record.inference_epoch + 1})
        call = self.env[record._inference_call_model]._make(record.store_id, {
            'run_id': record.id, 'status': 'held', 'reserved_micro_usd': reserve})
        remember(self.env, record.store_id, route, kh, rh, {'call_ref': call.public_id})
        return call

    @atomic
    def _log(self, kind, payload, key):
        record = self._owned()
        validate_trace(kind, payload)
        route = record._inference_namespace + '.trace:' + record.public_id
        cached, kh, rh = lookup(self.env, route, key, [kind, payload])
        if cached:
            return cached.response_payload['event_ref']
        context = dict(payload)
        context.update(record._trace_context(), run_ref=record.public_id, thread_ref=record.thread_ref)
        event = record._event(record._inference_namespace + '.agent.' + kind, context)
        remember(self.env, record.store_id, route, kh, rh, {'event_ref': event.public_id})
        return event.public_id

    def _trace_ready(self):
        prefix = self._inference_namespace + '.agent.'
        events = self.env['smb.control.event'].search([(self._inference_trace_field, '=', self.id)], order='id')
        for call in self.call_ids:
            inputs = events.filtered(lambda e: e.kind == prefix + 'model.input' and e.payload.get('call_ref') == call.public_id)
            outputs = events.filtered(lambda e: e.kind == prefix + 'model.output' and e.payload.get('call_ref') == call.public_id)
            if not inputs or not any(e.payload.get('response_id') == call.response_id and e.payload.get('input_tokens') == call.input_tokens
                                     and e.payload.get('output_tokens') == call.output_tokens for e in outputs):
                raise ControlError('trace_not_received')
        names = {e.payload.get('result', {}).get('name') for e in events if e.kind == prefix + 'tool.end'}
        if not self.call_ids or not self._inference_required_tools or not self._inference_required_tools <= names:
            raise ControlError('tool_evidence_missing')
        return events


class SmbInferenceCall(models.AbstractModel):
    _name = 'smb.inference.call'
    _inherit = 'smb.control.record'
    _description = 'Shared inference reservation and reported usage'

    status = fields.Selection([(s, s) for s in ('held', 'settled', 'unknown')], required=True, readonly=True)
    reserved_micro_usd = fields.Integer(required=True, readonly=True)
    input_tokens = fields.Integer(readonly=True)
    output_tokens = fields.Integer(readonly=True)
    actual_micro_usd = fields.Integer(readonly=True)
    response_id = fields.Char(readonly=True)
    overrun = fields.Boolean(readonly=True)

    @atomic
    def _settle(self, input_tokens, output_tokens, response_id):
        record = self._scope()
        record.run_id._owned()
        record._lock()
        if any(type(n) is not int or not 0 <= n <= 2147483647 for n in (input_tokens, output_tokens)):
            raise ControlError('invalid_usage', 422)
        identifier(response_id)
        if record.status == 'settled':
            if (input_tokens, output_tokens, response_id) != (record.input_tokens, record.output_tokens, record.response_id):
                raise ControlError('usage_conflict')
            return record
        profile = record.run_id.profile
        actual = cost_micro(input_tokens, output_tokens, profile)
        record._set({'status': 'settled', 'input_tokens': input_tokens, 'output_tokens': output_tokens,
            'response_id': response_id, 'actual_micro_usd': actual,
            'overrun': input_tokens > profile['max_input_tokens'] or output_tokens > profile['max_output_tokens'] or actual > record.reserved_micro_usd})
        return record

    @atomic
    def _unknown(self):
        record = self._scope()
        record.run_id._owned()
        record._lock()
        if record.status != 'settled':
            record._set({'status': 'unknown'})
        return record
