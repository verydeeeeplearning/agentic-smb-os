"""Owner and executor routes of the live effects of tool packs. The server owns identity, scope and every re-check."""

from odoo import http
from odoo.exceptions import MissingError
from odoo.http import request

from ..api.http import BundleController
from ..models.control_record import ControlError, identifier

LIVE_BOUNDARY = {'execution_mode': 'live_effect', 'approval_required': True}


class PackEffectController(BundleController):
    def _key(self):
        return identifier(request.httprequest.headers.get('Idempotency-Key', ''))

    @http.route('/smb/v1/packs/stores/<string:reference>/<string:action>', type='jsonrpc', auth='bearer', bearer_scope='smb_control', methods=['POST'])
    def pack_store(self, reference, action, **body):
        """A manager opens a budget and a delegation for a store."""
        def execute():
            identifier(reference)
            store = request.env['smb.store'].search([('public_id', '=', reference)], limit=1)
            if not store:
                raise MissingError('Resource unavailable.')
            key = self._key()
            if action == 'budget':
                self._fields(body, ('name', 'currency', 'limit_minor'))
                return request.env['smb.budget.account']._new(store, body['name'], body['currency'], body['limit_minor'], key)._as_payload()
            if action == 'delegation':
                self._fields(body, ('budget_ref', 'action_keys', 'counterparties', 'amount_limit_minor', 'hours'))
                budget = self._control_record('smb.budget.account', body['budget_ref'])
                return request.env['smb.delegation']._grant(store, budget, body['action_keys'], body['counterparties'],
                                                           body['amount_limit_minor'], body['hours'], key)._as_payload()
            raise ControlError('unsupported_action', 404)
        return self._control_call('manager', execute, boundary=LIVE_BOUNDARY)

    @http.route('/smb/v1/packs/drafts/<string:reference>/<string:action>', type='jsonrpc', auth='bearer', bearer_scope='smb_control', methods=['POST'])
    def pack_draft(self, reference, action, **body):
        def execute():
            draft = self._control_record('smb.tool.draft', reference)
            key = self._key()
            if action == 'propose':
                self._fields(body, ())
                return request.env['smb.pack.effect']._propose(draft, key)._as_payload()
            raise ControlError('unsupported_action', 404)
        return self._control_call('manager', execute, boundary=LIVE_BOUNDARY)

    @http.route('/smb/v1/packs/effects/<string:reference>/<string:action>', type='jsonrpc', auth='bearer', bearer_scope='smb_control', methods=['POST'])
    def pack_effect(self, reference, action, **body):
        """The owner reads an effect request and approves, declines or withdraws it."""
        def execute():
            effect = self._control_record('smb.pack.effect', reference)
            key = self._key()
            if action == 'read':
                self._fields(body, ())
                return effect._as_payload()
            if action == 'approve':
                self._fields(body, ('delegation_ref',))
                delegation = self._control_record('smb.delegation', body['delegation_ref'])
                return effect._approve(delegation, key)._as_payload()
            if action in ('decline', 'withdraw'):
                self._fields(body, ('reason',))
                change = effect._decline if action == 'decline' else effect._withdraw
                return change(body['reason'], key)._as_payload()
            raise ControlError('unsupported_action', 404)
        return self._control_call('manager', execute, boundary=LIVE_BOUNDARY)

    @http.route('/smb/v1/executor/effects/<string:reference>/<string:action>', type='jsonrpc', auth='bearer', bearer_scope='smb_control', methods=['POST'])
    def executor_effect(self, reference, action, **body):
        """The executor asks to send, reports that it does not know the result, or reports a signed result."""
        def execute():
            effect = self._control_record('smb.pack.effect', reference)
            self._key()
            if action == 'authorize':
                self._fields(body, ())
                return effect._authorize()
            if action == 'unknown':
                self._fields(body, ())
                return effect._unknown()._as_payload()
            if action == 'receipt':
                self._fields(body, ('payload', 'signature'))
                return effect._receive(body['payload'], body['signature'])._as_payload()
            if action == 'read':
                self._fields(body, ())
                return effect._as_payload()
            raise ControlError('unsupported_action', 404)
        return self._control_call('executor', execute, boundary=LIVE_BOUNDARY)
