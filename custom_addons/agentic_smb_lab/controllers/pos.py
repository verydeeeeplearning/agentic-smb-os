import re

from werkzeug.exceptions import Forbidden

from odoo import http
from odoo.exceptions import MissingError, ValidationError
from odoo.http import request

from odoo.addons.agentic_smb.controllers.foundation import FoundationController


class PosController(FoundationController):
    """Authenticated synthetic ingress, not a public supplier webhook."""

    def _pos_form(self, required):
        self._check_query()
        if request.httprequest.mimetype != 'application/x-www-form-urlencoded':
            raise ValidationError('A CSRF-protected form is required.')
        if request.httprequest.headers.get('Origin') != request.httprequest.host_url.rstrip('/'):
            raise Forbidden('A same-origin request is required.')
        form = request.httprequest.form
        if set(form) - {*required, 'csrf_token'} or any(len(form.getlist(key)) != 1 for key in required):
            raise ValidationError('Unexpected, repeated or missing fields.')
        return form

    def _pos_key(self):
        key = request.httprequest.headers.get('Idempotency-Key', '')
        if not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', key):
            raise ValidationError('A valid Idempotency-Key is required.')
        return key

    def _pos_record(self, model_name, reference):
        record = request.env[model_name].search([('public_id', '=', reference)], limit=1)
        if not record:
            raise MissingError('Resource unavailable.')
        return record

    def _pos_read(self, model_name, reference):
        def read_record(request_id):
            self._check_query()
            return self._pos_record(model_name, reference)._as_payload(), 200

        return self._serve(read_record, resource=True)

    @http.route(
        '/smb/v1/connector_connections/<string:reference>',
        type='http', auth='user', methods=['GET'], readonly=True,
    )
    def pos_connection(self, reference, **kwargs):
        return self._pos_read('smb.connector.connection', reference)

    @http.route('/smb/v1/synthetic_pos/events', type='http', auth='user', methods=['POST'])
    def synthetic_event(self, **kwargs):
        def ingest(request_id):
            form = self._pos_form(('connection_ref', 'raw_body', 'delivery_id'))
            connection = self._pos_record('smb.connector.connection', form['connection_ref'])
            result = connection._ingest(form['raw_body'], form['delivery_id'], request_id, self._pos_key())
            return result, 200 if result.get('http_replayed') else 201

        return self._serve(ingest, resource=True)

    @http.route(
        '/smb/v1/source_events/<string:reference>',
        type='http', auth='user', methods=['GET'], readonly=True,
    )
    def source_event(self, reference, **kwargs):
        return self._pos_read('smb.source.event', reference)

    @http.route(
        '/smb/v1/external_orders/<string:reference>',
        type='http', auth='user', methods=['GET'], readonly=True,
    )
    def external_order(self, reference, **kwargs):
        return self._pos_read('smb.external.order', reference)

    @http.route(
        '/smb/v1/projection_receipts/<string:reference>',
        type='http', auth='user', methods=['GET'], readonly=True,
    )
    def projection_receipt(self, reference, **kwargs):
        return self._pos_read('smb.projection.receipt', reference)

    @http.route('/smb/v1/reconcile_jobs', type='http', auth='user', methods=['POST'])
    def reconcile_job(self, **kwargs):
        def reconcile(request_id):
            form = self._pos_form(('connection_ref',))
            connection = self._pos_record('smb.connector.connection', form['connection_ref'])
            job = connection._reconcile(self._pos_key(), request_id)
            return job._as_payload(), 200

        return self._serve(reconcile, resource=True)

    @http.route(
        '/smb/v1/reconcile_jobs/<string:reference>',
        type='http', auth='user', methods=['GET'], readonly=True,
    )
    def reconcile_result(self, reference, **kwargs):
        return self._pos_read('smb.reconcile.job', reference)
