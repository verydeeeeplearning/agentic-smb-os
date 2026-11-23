from odoo import http
from odoo.http import request

from odoo.addons.agentic_smb.api.http import BundleController
from odoo.addons.agentic_smb.models.control_record import ControlError, identifier, lookup, remember


class ControlController(BundleController):
    @http.route('/smb/v1/runtime/goals/<string:reference>/<string:action>', type='jsonrpc', auth='bearer', bearer_scope='smb_control', methods=['POST'])
    def runtime_goal(self, reference, action, **body):
        def execute():
            goal = self._control_record('smb.goal', reference)
            key = identifier(request.httprequest.headers.get('Idempotency-Key', ''))
            if action == 'read':
                self._fields(body, ())
                return goal._as_payload()
            if action == 'events':
                self._fields(body, ())
                events = request.env['smb.control.event'].search([('goal_id', '=', goal.id)], order='id')
                return [{'event_ref': event.public_id, 'request_id': event.request_id, 'kind': event.kind,
                         'payload': event.payload, 'at': event.observed_at.isoformat() + 'Z'} for event in events]
            if action == 'claim':
                self._fields(body, (), ('ttl',))
                return goal._claim(key, body.get('ttl', 30))
            if action == 'renew':
                self._fields(body, ('lease_epoch', 'lease_token'), ('ttl',))
                return goal._renew(body['lease_epoch'], body['lease_token'], body.get('ttl', 30), key)
            if action in ('prepare', 'dispatch'):
                self._fields(body, ('lease_epoch', 'lease_token', 'expected_revision'), ('operation_ref',))
                if action == 'prepare':
                    operation = goal._prepare(body['lease_epoch'], body['lease_token'], body['expected_revision'], key)
                else:
                    operation = self._control_record('smb.operation', body.get('operation_ref'))
                    operation = goal._authorize(operation, body['lease_epoch'], body['lease_token'], body['expected_revision'], key)
                return operation._as_payload()
            raise ControlError('unsupported_action', 404)
        return self._control_call('worker', execute)

    @http.route('/smb/v1/executor/operations/<string:reference>/<string:action>', type='jsonrpc', auth='bearer', bearer_scope='smb_control', methods=['POST'])
    def executor_operation(self, reference, action, **body):
        def execute():
            key = identifier(request.httprequest.headers.get('Idempotency-Key', ''))
            operation = self._control_record('smb.operation', reference)
            goal = operation.goal_id._chain(operation)
            cached, kh, rh = lookup(request.env, 'executor:' + action + ':' + operation.public_id, key, body)
            if cached and action != 'ticket':
                return operation._as_payload()
            if action == 'ticket':
                self._fields(body, ())
                result = goal._ticket(operation)
            elif action == 'unknown':
                self._fields(body, ())
                result = goal._unknown(operation)._as_payload()
            elif action == 'evidence':
                self._fields(body, ('payload', 'signature'))
                result = goal._receive(operation, body['payload'], body['signature'])._as_payload()
            else:
                raise ControlError('unsupported_action', 404)
            if not cached:
                remember(request.env, goal.store_id, 'executor:' + action + ':' + operation.public_id, kh, rh, result)
            return result
        return self._control_call('executor', execute)

    @http.route('/smb/v1/goals/<string:reference>', type='http', auth='user', methods=['GET'], readonly=True)
    def goal_summary(self, reference, **kwargs):
        def read(request_id):
            self._check_query()
            return self._control_record('smb.goal', reference)._as_payload(), 200
        return self._serve(read, resource=True)
