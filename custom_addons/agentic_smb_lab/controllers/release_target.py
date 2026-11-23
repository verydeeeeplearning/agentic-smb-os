from odoo import http
from odoo.http import request

from odoo.addons.agentic_smb.models.control_record import ControlError, identifier
from odoo.addons.agentic_smb.api.http import BundleController


class ReleaseTargetController(BundleController):
    @http.route('/smb/v1/release-target/requests/<string:reference>/<string:command>', type='jsonrpc', auth='bearer',
                bearer_scope='smb_release', methods=['POST'])
    def release_target(self, reference, command, **body):
        def execute():
            identifier(request.httprequest.headers.get('Idempotency-Key', ''))
            record = self._control_record('smb.release.target.request', reference)
            if command == 'read':
                self._fields(body, ())
                return record._as_payload()
            if command == 'read-receipt':
                self._fields(body, ('operation_ref',))
                return record._receipt(body['operation_ref'])
            if command in ('apply', 'rollback'):
                self._fields(body, ('release_ref', 'operation_ref', 'lease_epoch', 'expected_revision', 'candidate_bundle_hash'))
                method = record._apply if command == 'apply' else record._rollback
                return method(**body)._as_payload()
            if command == 'verify':
                self._fields(body, ('goal_ref', 'action'))
                return record._verify(body['goal_ref'], body['action'])
            raise ControlError('unsupported_action', 404)
        return self._control_call('release_executor', execute)
