from odoo import http
from odoo.http import request


class IsooneController(http.Controller):
    @http.route('/isoone/ping', type='http', auth='public', methods=['GET'])
    def ping(self):
        notes = request.env['customer.isoone.note'].sudo().search_count([])
        return request.make_json_response({'module': 'customer_isoone_extras', 'database': request.db, 'notes': notes})
