from odoo import http
from odoo.http import request
from odoo.addons.agentic_smb.api.http import SessionController


class HomeController(SessionController):
    @http.route('/smb/v1/home', type='http', auth='user', methods=['GET'], readonly=True)
    def home(self, **kwargs):
        def read(_request_id):
            self._check_query()
            return request.env['smb.home']._for_user(), 200

        return self._serve(read)
