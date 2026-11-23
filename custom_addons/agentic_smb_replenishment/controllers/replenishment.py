from odoo import http
from odoo.http import request

from odoo.addons.agentic_smb.api.http import BundleController
from odoo.addons.agentic_smb.api.records import ControlError, identifier
from ..models.replenishment import BOUNDARY


class ReplenishmentController(BundleController):
    @http.route('/smb/v1/replenishment/tasks/<string:reference>/<string:command>', type='jsonrpc', auth='bearer',
                bearer_scope='smb_replenishment', methods=['POST'])
    def replenishment_task(self, reference, command, **body):
        boundary = dict(BOUNDARY)

        def execute():
            key = identifier(request.httprequest.headers.get('Idempotency-Key', ''))
            task = self._control_record('smb.replenishment.task', reference)
            boundary.update(task._boundary())
            if command == 'read':
                self._fields(body, ())
                return task._as_payload()
            if command == 'start':
                self._fields(body, ('sdk_versions',), ('execution_kind',))
                return task._start_run(body['sdk_versions'], key, body.get('execution_kind', 'real'))._as_payload()
            raise ControlError('unsupported_action', 404)
        return self._control_call('agentic_smb_replenishment.group_replenishment_worker', execute, boundary=boundary)

    @http.route('/smb/v1/replenishment/runs/<string:reference>/<string:command>', type='jsonrpc', auth='bearer',
                bearer_scope='smb_replenishment', methods=['POST'])
    def replenishment_run(self, reference, command, **body):
        boundary = dict(BOUNDARY)

        def execute():
            key = identifier(request.httprequest.headers.get('Idempotency-Key', ''))
            record = self._control_record('smb.replenishment.run', reference)._owned()
            boundary.update(record.task_id._boundary())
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
                call = self._control_record('smb.replenishment.call', body['call_ref'])
                if call.run_id != record:
                    raise ControlError('replenishment_call_scope', 403)
                if command == 'settle':
                    call._settle(body['input_tokens'], body['output_tokens'], body['response_id'])
                else:
                    call._unknown()
                return {'call_ref': call.public_id, 'status': call.status}
            if command == 'apply':
                self._fields(body, ('decision',))
                return record._apply(body['decision'])
            if command == 'ask':
                self._fields(body, ('question',))
                return record._ask(body['question'])._as_payload()
            if command == 'finish':
                self._fields(body, ('status', 'result'))
                return record._finish(body['status'], body['result'])._as_payload()
            if command == 'recover':
                self._fields(body, ())
                return record._recover()._as_payload()
            raise ControlError('unsupported_action', 404)
        return self._control_call('agentic_smb_replenishment.group_replenishment_worker', execute, boundary=boundary)
