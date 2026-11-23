from odoo import http
from odoo.http import request

from ..api.http import BundleController
from ..models.control_record import ControlError, identifier


class AuthoringController(BundleController):
    @http.route('/smb/v1/authoring/requests/<string:reference>/<string:action>', type='jsonrpc', auth='bearer', bearer_scope='smb_control', methods=['POST'])
    def authoring_worker(self, reference, action, **body):
        def execute():
            record = self._control_record('smb.authoring.request', reference)
            key = identifier(request.httprequest.headers.get('Idempotency-Key', ''))
            if action == 'read':
                self._fields(body, ())
                return record._payload()
            if action == 'start':
                self._fields(body, ('instance', 'execution_kind', 'sdk_versions'))
                return record._start(body['instance'], body['execution_kind'], body['sdk_versions'])
            if action == 'event':
                self._fields(body, ('kind', 'payload'))
                return {'event_ref': record._log(body['kind'], body['payload'], key)}
            extra = {
                'reserve': (), 'draft': (), 'rules': (), 'propose': ('proposal',),
                'validate': (), 'apply': (), 'finish': ('status', 'result'),
            }
            if action not in extra:
                raise ControlError('unsupported_action', 404)
            self._fields(body, ('lease_epoch', 'lease_token', *extra[action]))
            lease = (body['lease_epoch'], body['lease_token'])
            if action == 'finish':
                return record._finish(body['status'], body['result'], *lease)._payload()
            if action == 'propose':
                patch = record._propose(body['proposal'], *lease)
                return {'patch_ref': patch.public_id if patch else None, 'cancelled': bool(record.cancelled_at)}
            if action in ('validate', 'apply'):
                record.definition_id._lock()
            record._guard(*lease)
            if action == 'reserve':
                call = record._reserve(*lease, key)
                return {'call_ref': call.public_id}
            if action == 'draft':
                return {'base_ref': record.base_revision_id.public_id, 'base_hash': record.base_revision_id.definition_hash,
                        'definition': record.base_revision_id.definition}
            if action == 'rules':
                return record._rules()
            if action in ('validate', 'apply'):
                patch = record.patch_ids
                if not patch:
                    raise ControlError('authoring_proposal_required')
                return (patch._validate() if action == 'validate' else patch._apply(automatic=True))._payload()
            raise ControlError('unsupported_action', 404)
        return self._control_call('worker', execute)

    @http.route('/smb/v1/authoring/calls/<string:reference>/<string:action>', type='jsonrpc', auth='bearer', bearer_scope='smb_control', methods=['POST'])
    def authoring_call(self, reference, action, **body):
        def execute():
            call = self._control_record('smb.authoring.call', reference)
            if action == 'settle':
                self._fields(body, ('input_tokens', 'output_tokens', 'response_id'))
                call._settle(body['input_tokens'], body['output_tokens'], body['response_id'])
            elif action == 'unknown':
                self._fields(body, ())
                call._unknown()
            else:
                raise ControlError('unsupported_action', 404)
            return {'call_ref': call.public_id, 'status': call.status}
        return self._control_call('worker', execute)

    @http.route('/smb/v1/authoring_requests/<string:reference>', type='http', auth='user', methods=['GET'], readonly=True)
    def authoring_summary(self, reference, **kwargs):
        def read(request_id):
            self._check_query()
            record = self._control_record('smb.authoring.request', reference)
            payload = record._payload()
            payload['received_model_inputs'] = len(record.event_ids.filtered(lambda e: e.kind == 'authoring.model.input'))
            return payload, 200
        return self._serve(read, resource=True)
