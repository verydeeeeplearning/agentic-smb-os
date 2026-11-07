from uuid import uuid4
from psycopg2.errors import UniqueViolation

from odoo import http
from odoo.exceptions import AccessError, ConcurrencyError, MissingError, ValidationError
from odoo.http import request

from ..models.control_record import BOUNDARY, REQUEST_REF, ControlError, identifier, lookup, remember, role
from .foundation import FoundationController


class ControlController(FoundationController):
    def _control_call(self, group, callback, *, boundary=None):
        request_id = str(uuid4())
        context_token = REQUEST_REF.set(request_id)
        try:
            # Odoo's bearer authenticator permits a browser fallback; these service routes do not.
            if not request.httprequest.headers.get('Authorization', '').lower().startswith('bearer '):
                raise ControlError('bearer_required', 401)
            role(request.env, group)
            with request.env.cr.savepoint():
                data = callback()
            return {'ok': True, 'data': data, 'request_id': request_id,
                    'boundary': dict(BOUNDARY if boundary is None else boundary)}
        except UniqueViolation as exc:
            raise ConcurrencyError('Concurrent control API request requires retry.') from exc
        except ControlError as exc:
            return {'ok': False, 'error': {'code': exc.code, 'status': exc.status}, 'request_id': request_id}
        except (AccessError, MissingError):
            return {'ok': False, 'error': {'code': 'not_found', 'status': 404}, 'request_id': request_id}
        except (ValidationError, TypeError, ValueError):
            return {'ok': False, 'error': {'code': 'invalid_request', 'status': 422}, 'request_id': request_id}
        finally:
            REQUEST_REF.reset(context_token)

    def _control_record(self, model, reference):
        identifier(reference)
        record = request.env[model].search([('public_id', '=', reference)], limit=1)
        if not record:
            raise MissingError('Resource unavailable.')
        return record._scope()

    def _fields(self, body, required, optional=()):
        if set(body) - set(required) - set(optional) or not set(required) <= set(body):
            raise ControlError('invalid_fields', 422)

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
