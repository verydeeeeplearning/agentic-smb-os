from odoo import http
from odoo.http import request

from odoo.addons.agentic_smb.api.http import BundleController
from odoo.addons.agentic_smb.models.control_record import ControlError, identifier


class AgentRuntimeController(BundleController):
    @http.route('/smb/v1/sdk/goals/<string:reference>/<string:action>', type='jsonrpc', auth='bearer', bearer_scope='smb_control', methods=['POST'])
    def sdk_goal(self, reference, action, **body):
        def execute():
            goal = self._control_record('smb.goal', reference)
            key = identifier(request.httprequest.headers.get('Idempotency-Key', ''))
            if action == 'start':
                self._fields(body, ('lease_epoch', 'lease_token', 'execution_kind', 'sdk_versions'))
                return goal._start_agent_run(body['lease_epoch'], body['lease_token'], body['execution_kind'], body['sdk_versions'], key)._as_payload()
            if action == 'policy':
                self._fields(body, ())
                delegation = goal.delegation_id
                return {'evidence_ref': delegation.public_id, 'snapshot_ref': goal.deployment_snapshot_id.public_id,
                        'delegation_status': delegation.status, 'allowed_actions': delegation.permitted_action_keys,
                        'allowed_targets': delegation.allowed_counterparty_refs, 'limit_minor': delegation.amount_limit_minor,
                        'business_budget': goal.budget_id._as_payload(), 'model_budget': goal._agent_budget()}
            raise ControlError('unsupported_action', 404)
        return self._control_call('worker', execute)

    @http.route('/smb/v1/sdk/runs/<string:reference>/<string:action>', type='jsonrpc', auth='bearer', bearer_scope='smb_control', methods=['POST'])
    def sdk_run(self, reference, action, **body):
        def execute():
            run = self._control_record('smb.agent.run', reference)
            key = identifier(request.httprequest.headers.get('Idempotency-Key', ''))
            if action == 'reserve':
                self._fields(body, ('lease_epoch', 'lease_token'))
                return {'call_ref': run._reserve(key, body['lease_epoch'], body['lease_token']).public_id}
            if action == 'event':
                self._fields(body, ('kind', 'payload'))
                return {'event_ref': run._log(body['kind'], body['payload'], key)}
            if action == 'finish':
                self._fields(body, ('status', 'result'))
                return run._finish(body['status'], body['result'])._as_payload()
            if action == 'read':
                self._fields(body, ())
                return run._as_payload()
            raise ControlError('unsupported_action', 404)
        return self._control_call('worker', execute)

    @http.route('/smb/v1/sdk/calls/<string:reference>/<string:action>', type='jsonrpc', auth='bearer', bearer_scope='smb_control', methods=['POST'])
    def sdk_call(self, reference, action, **body):
        def execute():
            call = self._control_record('smb.agent.model.call', reference)
            identifier(request.httprequest.headers.get('Idempotency-Key', ''))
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
