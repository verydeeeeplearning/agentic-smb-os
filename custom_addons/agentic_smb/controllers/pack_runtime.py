"""Worker and manager routes of the generic pack runtime. The server owns identity, scope and every freeze point."""

from odoo import http
from odoo.http import request

from ..api.http import BundleController
from ..models.control_record import ControlError, identifier


class PackRuntimeController(BundleController):
    @http.route('/smb/v1/packs/runs/<string:reference>/<string:action>', type='jsonrpc', auth='bearer', bearer_scope='smb_control', methods=['POST'])
    def pack_run(self, reference, action, **body):
        def execute():
            run = self._control_record('smb.pack.run', reference)
            key = identifier(request.httprequest.headers.get('Idempotency-Key', ''))
            if action == 'begin':
                self._fields(body, ('execution_kind', 'sdk_versions'))
                return run._begin(body['execution_kind'], body['sdk_versions'], key)._as_payload()
            if action == 'tool':
                self._fields(body, ('tool_key', 'args') if 'args' in body else ('tool_key',))
                return run._read_tool(body['tool_key'], key, body.get('args'))
            if action == 'reserve':
                self._fields(body, ())
                return {'call_ref': run._reserve(key).public_id}
            if action == 'ask':
                self._fields(body, ('question',))
                return run._ask(body['question'])._as_payload()
            if action == 'event':
                self._fields(body, ('kind', 'payload'))
                return {'event_ref': run._log(body['kind'], body['payload'], key)}
            if action == 'draft':
                self._fields(body, ('tool_key', 'payload'))
                return run._draft(body['tool_key'], body['payload'], key)._as_payload()
            if action == 'evaluate':
                self._fields(body, ())
                return run._owned()._evaluate()
            if action == 'finish':
                self._fields(body, ('status', 'result'))
                return run._finish(body['status'], body['result'])._as_payload()
            if action == 'read':
                self._fields(body, ())
                return run._as_payload()
            raise ControlError('unsupported_action', 404)
        return self._control_call('worker', execute)

    @http.route('/smb/v1/packs/calls/<string:reference>/<string:action>', type='jsonrpc', auth='bearer', bearer_scope='smb_control', methods=['POST'])
    def pack_call(self, reference, action, **body):
        def execute():
            call = self._control_record('smb.pack.call', reference)
            identifier(request.httprequest.headers.get('Idempotency-Key', ''))
            if action == 'settle':
                self._fields(body, ('input_tokens', 'output_tokens', 'response_id'))
                call._settle(body['input_tokens'], body['output_tokens'], body['response_id'])
            elif action == 'unknown':
                self._fields(body, ())
                call._unknown()
            elif action == 'refused':
                self._fields(body, ())
                call._refused()
            else:
                raise ControlError('unsupported_action', 404)
            return {'call_ref': call.public_id, 'status': call.status}
        return self._control_call('worker', execute)

    @http.route('/smb/v1/packs/versions/<string:reference>/<string:action>', type='jsonrpc', auth='bearer', bearer_scope='smb_control', methods=['POST'])
    def pack_version(self, reference, action, **body):
        def execute():
            version = self._control_record('smb.agent.version', reference)
            key = identifier(request.httprequest.headers.get('Idempotency-Key', ''))
            if action == 'run':
                self._fields(body, ('subject',))
                return request.env['smb.pack.run']._new(version, body['subject'], key)._as_payload()
            if action == 'schedule':
                self._fields(body, ('subject', 'kind', 'minutes'))
                return request.env['smb.pack.schedule']._new(version, body['subject'], body['kind'], body['minutes'], '', key)._as_payload()
            raise ControlError('unsupported_action', 404)
        return self._control_call('manager', execute)

    @http.route('/smb/v1/schedules/<string:reference>/<string:action>', type='jsonrpc', auth='bearer', bearer_scope='smb_control', methods=['POST'])
    def schedule(self, reference, action, **body):
        def execute():
            if (reference, action) == ('due', 'list'):  # the same address shape as every other worker route; no schedule is called 'due'
                self._fields(body, ())
                return {'due': request.env['smb.pack.schedule']._due(), 'intake_available': 'smb.intake.batch' in request.env,
                        'flow_available': 'smb.flow.agent.run' in request.env}
            schedule = self._control_record('smb.pack.schedule', reference)
            key = identifier(request.httprequest.headers.get('Idempotency-Key', ''))
            if action == 'start':
                self._fields(body, ('target',))
                return schedule._start(body['target'], key)._as_payload()
            raise ControlError('unsupported_action', 404)
        return self._control_call('worker', execute)
