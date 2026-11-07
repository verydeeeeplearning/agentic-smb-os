from odoo import http
from odoo.http import request

from odoo.addons.agentic_smb.controllers.control import ControlController
from odoo.addons.agentic_smb.models.control_record import ControlError
from ..models.replenishment import BOUNDARY


class InventoryStudioController(ControlController):
    @http.route('/smb/v1/replenishment/studio/queue/<string:command>', type='jsonrpc', auth='bearer',
                bearer_scope='smb_replenishment', methods=['POST'])
    def inventory_studio_queue(self, command, **body):
        def execute():
            self._fields(body, ())
            if command != 'read':
                raise ControlError('unsupported_action', 404)
            return request.env['smb.replenishment.task']._studio_queue()
        return self._control_call('agentic_smb_replenishment.group_replenishment_worker', execute, boundary=BOUNDARY)
