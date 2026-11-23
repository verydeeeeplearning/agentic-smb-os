from odoo import http
from odoo.http import request

from odoo.addons.agentic_smb.api.http import BundleController
from odoo.addons.agentic_smb.api.records import ControlError
from ..models.replenishment import BOUNDARY


class InventoryStudioController(BundleController):
    @http.route('/smb/v1/replenishment/studio/queue/<string:command>', type='jsonrpc', auth='bearer',
                bearer_scope='smb_replenishment', methods=['POST'])
    def inventory_studio_queue(self, command, **body):
        def execute():
            self._fields(body, ())
            if command != 'read':
                raise ControlError('unsupported_action', 404)
            return request.env['smb.replenishment.task']._studio_queue()
        return self._control_call('agentic_smb_replenishment.group_replenishment_worker', execute, boundary=BOUNDARY)
