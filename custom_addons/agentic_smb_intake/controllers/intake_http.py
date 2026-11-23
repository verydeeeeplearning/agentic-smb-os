from odoo import http
from odoo.http import request

from odoo.addons.agentic_smb.api.http import BundleController
from odoo.addons.agentic_smb.api.records import now


class IntakeController(BundleController):
    @http.route(['/smb/v1/intake/queued', '/smb/v1/intake/queued/list'], auth='bearer', type='jsonrpc',
                bearer_scope='smb_control', methods=['POST'])
    def intake_queued(self, **body):
        def execute():
            self._fields(body, ())
            batches = request.env['smb.intake.batch'].sudo().search([
                ('store_id.member_ids', 'in', [request.env.uid]), ('store_id.active', '=', True),
                ('company_id', 'in', request.env.companies.ids), ('status', '=', 'waiting'),
                ('expires_at', '>', now(request.env)), ('pack_run_id.status', 'in', ('pending', 'running')),
            ], order='id', limit=20)
            return {'due': batches.mapped('pack_run_id.public_id')}
        return self._control_call('worker', execute)
