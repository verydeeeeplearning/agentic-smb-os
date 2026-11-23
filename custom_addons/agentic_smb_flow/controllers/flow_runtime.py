from odoo import http
from odoo.http import request

from odoo.addons.agentic_smb.api.http import BundleController
from odoo.addons.agentic_smb.api.records import ControlError, identifier


class FlowRuntimeController(BundleController):
    @http.route('/smb/v1/flow/agent-runs/<string:reference>/<string:action>', type='jsonrpc', auth='bearer',
                bearer_scope='smb_control', methods=['POST'])
    def live_flow(self, reference, action, **body):
        return self._control_call('worker', lambda: self._agent_run('live', reference, action, body))

    @http.route('/smb/v1/build/flow-agent-runs/<string:reference>/<string:action>', type='jsonrpc', auth='bearer',
                bearer_scope='smb_build', methods=['POST'])
    def trial_flow(self, reference, action, **body):
        return self._control_call('build_worker', lambda: self._agent_run('trial', reference, action, body))

    @http.route('/smb/v1/flow/agent-calls/<string:reference>/<string:action>', type='jsonrpc', auth='bearer',
                bearer_scope='smb_control', methods=['POST'])
    def live_calls(self, reference, action, **body):
        return self._control_call('worker', lambda: self._call('live', reference, action, body))

    @http.route('/smb/v1/build/flow-agent-calls/<string:reference>/<string:action>', type='jsonrpc', auth='bearer',
                bearer_scope='smb_build', methods=['POST'])
    def trial_calls(self, reference, action, **body):
        return self._control_call('build_worker', lambda: self._call('trial', reference, action, body))

    def _call(self, mode, reference, action, body):
        call = self._control_record('smb.flow.agent.call', reference)
        if call.run_id.sudo().flow_id.mode != mode:
            raise ControlError('flow_worker_mode', 403)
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
        return {'status': call.status}

    def _agent_run(self, mode, reference, action, body):
        model = request.env['smb.flow.agent.run']
        if (reference, action) == ('due', 'list'):
            self._fields(body, ())
            return {'due': model._queue(mode)}
        key = identifier(request.httprequest.headers.get('Idempotency-Key', ''))
        if action == 'begin':
            self._fields(body, ('execution_kind', 'sdk_versions'))
            return model._begin(reference, mode, body['execution_kind'], body['sdk_versions'])._payload()
        run = self._control_record('smb.flow.agent.run', reference)
        if run.flow_id.sudo().mode != mode:
            raise ControlError('flow_worker_mode', 403)
        if action == 'reserve':
            self._fields(body, ())
            return {'call_ref': run._reserve(key).public_id}
        if action == 'event':
            self._fields(body, ('kind', 'payload'))
            return {'event_ref': run._log(body['kind'], body['payload'], key)}
        if action == 'complete':
            self._fields(body, ('result', 'confirmed'))
            return run._complete(body['result'], body['confirmed'])._payload()
        if action == 'read':
            self._fields(body, ())
            return run._owned()._payload()
        if action == 'fail':
            self._fields(body, ())
            return run._fail()._payload()
        raise ControlError('unsupported_action', 404)
