import re

from odoo import http
from odoo.exceptions import MissingError, ValidationError
from odoo.http import request

from odoo.addons.agentic_smb.controllers.foundation import SessionController


class FoundationLabController(SessionController):
    @http.route('/smb/v1/foundation_checks', type='http', auth='user', methods=['POST'])
    def run_check(self, **kwargs):
        # Form encoding keeps Odoo's built-in session CSRF validation enabled.
        def create_check(request_id):
            self._check_query()
            if request.httprequest.mimetype != 'application/x-www-form-urlencoded':
                raise ValidationError('Use a CSRF-protected form request.')
            if request.httprequest.headers.get('Origin') != request.httprequest.host_url.rstrip('/'):
                return {'error': {'code': 'origin_forbidden'}}, 403
            form = request.httprequest.form
            if set(form) - {'store_ref', 'csrf_token'} or len(form.getlist('store_ref')) != 1:
                raise ValidationError('Unexpected fields or missing store.')
            key = request.httprequest.headers.get('Idempotency-Key', '')
            if not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', key):
                raise ValidationError('A valid Idempotency-Key is required.')
            store = request.env['smb.store'].search([('public_id', '=', form['store_ref'])], limit=1)
            if not store:
                raise MissingError('Store unavailable.')
            check, replayed = request.env['smb.foundation.check']._run_for_store(store, key, request_id)
            return {'check': check._as_payload(), 'replayed': replayed}, 200 if replayed else 201

        return self._serve(create_check, resource=True)

    @http.route(
        '/smb/v1/foundation_checks/<string:check_ref>',
        type='http', auth='user', methods=['GET'], readonly=True,
    )
    def read_check(self, check_ref, **kwargs):
        def read_result(request_id):
            self._check_query()
            check = request.env['smb.foundation.check'].search([('public_id', '=', check_ref)], limit=1)
            if not check:
                raise MissingError('Check unavailable.')
            return {'check': check._as_payload()}, 200

        return self._serve(read_result, resource=True)
