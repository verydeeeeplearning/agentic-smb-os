from datetime import date

from werkzeug.exceptions import Forbidden

from odoo import http
from odoo.http import request
from odoo.http.stream import content_disposition
from odoo.addons.agentic_smb.api.records import ControlError
from odoo.addons.portal.controllers.portal import CustomerPortal


class AccountantPortal(CustomerPortal):
    def _prepare_home_portal_values(self, counters):
        values = super()._prepare_home_portal_values(counters)
        if 'accountant_count' in counters:
            values['accountant_count'] = len(request.env['smb.accountant.grant']._portal_grants())
        return values

    @http.route('/my/accountant', auth='user', type='http', website=True)
    def accountant_portal(self, **query):
        grants = request.env['smb.accountant.grant']._portal_grants()
        return request.render('agentic_smb_accountant.portal_accountant', {'grants': grants}) if grants else request.not_found()

    @http.route('/my/accountant/<string:reference>/download', auth='user', type='http', website=True, methods=['GET'])
    def accountant_download(self, reference, **query):
        if set(query) - {'start', 'end', 'scope'}:
            raise Forbidden()
        try:
            start = date.fromisoformat(query['start']) if query.get('start') else None
            end = date.fromisoformat(query['end']) if query.get('end') else None
            data = request.env['smb.accountant.grant']._download(reference, start, end, query.get('scope', 'accounting'))
        except ControlError as error:
            if error.status == 404:
                return request.not_found()
            raise Forbidden() from None
        except ValueError:
            raise Forbidden() from None
        return request.make_response(data['content'], [
            ('Content-Type', 'application/zip'), ('Content-Disposition', content_disposition(data['filename'])),
            ('Cache-Control', 'no-store'), ('X-Content-Type-Options', 'nosniff')])
