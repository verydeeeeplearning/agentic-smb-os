from odoo import http
from odoo.http import request

from ..api.http import BundleController
from ..models.control_record import ControlError, identifier

_ROLE = 'build_worker'


class BuildController(BundleController):
    @http.route('/smb/v1/build/queue/read', type='jsonrpc', auth='bearer', bearer_scope='smb_build', methods=['POST'])
    def queue(self, **body):
        def execute():
            self._fields(body, ())
            return {'request_refs': request.env['smb.build.request']._queue(), 'company_refs': request.env.companies.ids,
                    'flow_available': 'smb.flow.agent.run' in request.env}
        return self._control_call(_ROLE, execute)

    @http.route('/smb/v1/build/requests/<string:reference>/<string:action>', type='jsonrpc', auth='bearer', bearer_scope='smb_build', methods=['POST'])
    def build_request(self, reference, action, **body):
        def execute():
            record = self._control_record('smb.build.request', reference)
            actions = {
                'claim': ((), lambda: record._claim(body['epoch'])),
                'reserve': ((), lambda: {'call_ref': record._reserve(body['epoch'], key)}),
                'read_tool': (('tool_key', 'args'), lambda: record._read_operation_tool(body['epoch'], body['tool_key'], body['args'])),
                'event': (('kind', 'payload'), lambda: {'event_ref': record._log(body['epoch'], body['kind'], body['payload'], key)}),
                'propose': (('proposal',), lambda: record._propose(body['epoch'], body['proposal'])),
                'fail': (('code',), lambda: record._fail(body['epoch'], body['code'])),
            }
            if action not in actions:
                raise ControlError('unsupported_action', 404)
            fields, handle = actions[action]
            self._fields(body, ('epoch', *fields))
            key = identifier(request.httprequest.headers.get('Idempotency-Key', ''))
            return handle()
        return self._control_call(_ROLE, execute)

    @http.route('/smb/v1/build/calls/<string:reference>/<string:action>', type='jsonrpc', auth='bearer', bearer_scope='smb_build', methods=['POST'])
    def build_call(self, reference, action, **body):
        def execute():
            record = self._control_record('smb.build.call', reference)
            if action not in ('settled', 'unknown', 'refused'):
                raise ControlError('unsupported_action', 404)
            fields = ('input_tokens', 'output_tokens', 'response_id') if action == 'settled' else ()
            self._fields(body, ('epoch', *fields))
            status = record._report(body['epoch'], action, tuple(body[name] for name in fields))
            return {'call_ref': reference, 'status': status, 'request_status': record.request_id.status}
        return self._control_call(_ROLE, execute)

    @http.route('/smb/v1/build/allowance/write', type='jsonrpc', auth='bearer', bearer_scope='smb_build', methods=['POST'])
    def allowance(self, **body):
        def execute():
            fields = ('company_id', 'cap_micro_usd', 'settled_micro_usd', 'held_micro_usd')
            self._fields(body, fields)
            return {'remaining_micro_usd': request.env['smb.build.allowance']._refresh(*(body[name] for name in fields))}
        return self._control_call(_ROLE, execute)

    @http.route('/smb/v1/build_status/<string:reference>', type='http', auth='user', methods=['GET'], readonly=True)
    def status(self, reference, **query):
        def read(request_id):
            self._check_query()
            record = self._control_record('smb.build.request', reference)
            if record.owner_id != request.env.user:
                return {'error': {'code': 'not_found'}}, 404
            return record._payload(), 200
        return self._serve(read, resource=True)
