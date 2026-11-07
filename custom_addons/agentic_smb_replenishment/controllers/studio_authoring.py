from odoo import http
from odoo.http import request

from odoo.addons.agentic_smb.controllers.control import ControlController
from odoo.addons.agentic_smb.models.control_record import ControlError, identifier, role
from ..models.studio import WORKER

BOUNDARY = {'mode': 'draft_only', 'publication_allowed': False,
            'external_supplier_contacted': False, 'real_payment': False}


class InventoryAuthoringController(ControlController):
    @http.route('/smb/v1/replenishment/authoring/queue/read', type='jsonrpc', auth='bearer',
                bearer_scope='smb_replenishment', methods=['POST'])
    def inventory_authoring_queue(self, **body):
        def execute():
            self._fields(body, ())
            role(request.env, WORKER)
            records = request.env['smb.authoring.request'].search([
                ('proposal_kind', '=', 'inventory_graph'), ('designated_worker_id', '=', request.env.uid),
                ('status', 'in', ['queued', 'running'])], order='id', limit=100)
            return {'request_refs': records.mapped('public_id')}
        return self._control_call(WORKER, execute, boundary=BOUNDARY)

    @http.route('/smb/v1/replenishment/authoring/requests/<string:reference>/<string:action>', type='jsonrpc',
                auth='bearer', bearer_scope='smb_replenishment', methods=['POST'])
    def inventory_authoring_request(self, reference, action, **body):
        def execute():
            record = self._control_record('smb.authoring.request', reference)
            if record.proposal_kind != 'inventory_graph':
                raise ControlError('inventory_authoring_required', 403)
            # Sealed attempts may record usage and close after the creator's current authority changes.
            sealed_read = action == 'read' and bool(record.worker_id)
            record = record._worker() if sealed_read or action in ('event', 'finish', 'propose') else record._designated()
            key = identifier(request.httprequest.headers.get('Idempotency-Key', ''))
            if action == 'read':
                self._fields(body, ())
                return record._payload()
            if action == 'start':
                self._fields(body, ('instance', 'execution_kind', 'sdk_versions'))
                return record._start(body['instance'], body['execution_kind'], body['sdk_versions'])
            if action == 'event':
                self._fields(body, ('kind', 'payload'))
                return {'event_ref': record._log(body['kind'], body['payload'], key)}
            extra = {'reserve': (), 'draft': (), 'rules': (), 'propose': ('proposal',),
                     'validate': (), 'apply': (), 'finish': ('status', 'result')}
            if action not in extra:
                raise ControlError('unsupported_action', 404)
            self._fields(body, ('lease_epoch', 'lease_token', *extra[action]))
            lease = (body['lease_epoch'], body['lease_token'])
            if action == 'finish':
                return record._finish(body['status'], body['result'], *lease)._payload()
            if action == 'propose':
                patch = record._propose(body['proposal'], *lease)
                return {'patch_ref': patch.public_id if patch else None, 'cancelled': bool(record.cancelled_at)}
            if action in ('validate', 'apply'):
                record.definition_id._lock()
            record._guard(*lease)
            if action == 'reserve':
                return {'call_ref': record._reserve(*lease, key).public_id}
            if action == 'draft':
                return {'base_ref': record.base_revision_id.public_id, 'base_hash': record.base_revision_id.definition_hash,
                        'definition': record.base_revision_id.definition}
            if action == 'rules':
                return record._rules()
            if action in ('validate', 'apply'):
                patch = record.patch_ids
                if not patch:
                    raise ControlError('authoring_proposal_required')
                return (patch._validate() if action == 'validate' else patch._apply(automatic=True))._payload()
            raise ControlError('unsupported_action', 404)
        return self._control_call(WORKER, execute, boundary=BOUNDARY)

    @http.route('/smb/v1/replenishment/authoring/calls/<string:reference>/<string:action>', type='jsonrpc',
                auth='bearer', bearer_scope='smb_replenishment', methods=['POST'])
    def inventory_authoring_call(self, reference, action, **body):
        def execute():
            call = self._control_record('smb.authoring.call', reference)
            if call.request_id.proposal_kind != 'inventory_graph':
                raise ControlError('inventory_authoring_required', 403)
            call.request_id._worker()
            if action == 'settle':
                self._fields(body, ('input_tokens', 'output_tokens', 'response_id'))
                call._settle(body['input_tokens'], body['output_tokens'], body['response_id'])
            elif action == 'unknown':
                self._fields(body, ())
                call._unknown()
            else:
                raise ControlError('unsupported_action', 404)
            return {'call_ref': call.public_id, 'status': call.status}
        return self._control_call(WORKER, execute, boundary=BOUNDARY)
