from odoo import http
from odoo.http import request

from ..models.control_record import ControlError, identifier
from .control import ControlController


class OperationsController(ControlController):
    @http.route('/smb/v1/operations/connections/<string:reference>/<string:command>', type='jsonrpc', auth='bearer',
                bearer_scope='smb_operations', methods=['POST'])
    def operations_connection(self, reference, command, **body):
        def execute():
            key = identifier(request.httprequest.headers.get('Idempotency-Key', ''))
            record = self._control_record('smb.provider.connection', reference)
            if command == 'read':
                self._fields(body, ())
                return record._as_payload()
            if command == 'ingest':
                self._fields(body, ('envelope',))
                return record._ingest(body['envelope'], key)._as_payload()
            if command == 'failure':
                self._fields(body, ('code',))
                return record._failure(body['code'], key)._as_payload()
            if command == 'start':
                self._fields(body, ('sdk_versions',), ('execution_kind',))
                return record._start_run(body['sdk_versions'], key, body.get('execution_kind', 'real'))._as_payload()
            raise ControlError('unsupported_action', 404)
        return self._control_call('operations_worker', execute)

    @http.route('/smb/v1/operations/runs/<string:reference>/<string:command>', type='jsonrpc', auth='bearer',
                bearer_scope='smb_operations', methods=['POST'])
    def operations_run(self, reference, command, **body):
        def execute():
            key = identifier(request.httprequest.headers.get('Idempotency-Key', ''))
            record = self._control_record('smb.operations.run', reference)._owned()
            if command == 'read':
                self._fields(body, ())
                return record._as_payload()
            if command == 'reserve':
                self._fields(body, ())
                return {'call_ref': record._reserve(key).public_id}
            if command == 'event':
                self._fields(body, ('kind', 'payload'))
                return {'event_ref': record._log(body['kind'], body['payload'], key)}
            if command in ('settle', 'unknown'):
                self._fields(body, ('call_ref', 'input_tokens', 'output_tokens', 'response_id') if command == 'settle' else ('call_ref',))
                call = self._control_record('smb.operations.call', body['call_ref'])
                if call.run_id != record:
                    raise ControlError('operations_call_scope', 403)
                if command == 'settle':
                    call._settle(body['input_tokens'], body['output_tokens'], body['response_id'])
                else:
                    call._unknown()
                return {'call_ref': call.public_id, 'status': call.status}
            if command == 'finish':
                self._fields(body, ('status', 'result'))
                return record._finish(body['status'], body['result'])._as_payload()
            raise ControlError('unsupported_action', 404)
        return self._control_call('operations_worker', execute)
