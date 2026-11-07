from odoo import http

from odoo.addons.agentic_smb.controllers.control import ControlController
from odoo.addons.agentic_smb.models.control_record import ControlError
from ..models.replenishment import BOUNDARY


class ReplenishmentMonitorController(ControlController):
    @http.route('/smb/v1/replenishment/monitors/<string:reference>/<string:command>', type='jsonrpc', auth='bearer',
                bearer_scope='smb_replenishment', methods=['POST'])
    def replenishment_monitor(self, reference, command, **body):
        def execute():
            self._fields(body, ())
            monitor = self._control_record('smb.replenishment.monitor', reference)._worker_scope()
            if command == 'read':
                return monitor._as_payload()
            if command == 'scan':
                return monitor._scan()
            raise ControlError('unsupported_action', 404)
        return self._control_call('agentic_smb_replenishment.group_replenishment_worker', execute, boundary=BOUNDARY)
