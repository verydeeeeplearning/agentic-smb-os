from odoo import http
from odoo.addons.agentic_smb.controllers.control import ControlController
from odoo.addons.agentic_smb.models.control_record import ControlError, identifier
from odoo.http import request


class PosSalesController(ControlController):
    @http.route('/smb/v1/pos_sales/connections/<string:reference>/<string:command>', type='jsonrpc', auth='bearer',
                bearer_scope='smb_operations', methods=['POST'])
    def pos_sales_connection(self, reference, command, **body):
        def execute():
            key = identifier(request.httprequest.headers.get('Idempotency-Key', ''))
            if (reference, command) == ('due', 'list'):
                self._fields(body, ())
                return {'due': request.env['smb.provider.connection']._pos_collections_due()}
            record = self._control_record('smb.provider.connection', reference)
            if command == 'read':
                self._fields(body, ())
                return record._pos_sales_payload()
            if command == 'ingest_orders':
                self._fields(body, ('envelope',))
                return record._ingest_orders(body['envelope'], key)._as_payload()
            if command == 'ingest_catalog':
                self._fields(body, ('envelope',))
                return record._ingest_catalog(body['envelope'], key)._as_payload()
            if command == 'collect_begin':
                self._fields(body, ('slot',))
                return record._begin_pos_collection(body['slot'], key)
            if command == 'project':
                self._fields(body, (), ('limit',))
                return record._project_ready(key, body.get('limit', 50))
            if command == 'reconcile':
                self._fields(body, ('business_date',))
                return record._reconcile_pos_sales(body['business_date'], key)._as_payload()
            raise ControlError('unsupported_action', 404)
        return self._control_call('operations_worker', execute)
