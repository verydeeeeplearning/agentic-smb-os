from odoo import http
from odoo.http import request

from ..models.control_record import ControlError, identifier
from ..api.http import BundleController


class OperationsController(BundleController):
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
            raise ControlError('unsupported_action', 404)
        return self._control_call('operations_worker', execute)
