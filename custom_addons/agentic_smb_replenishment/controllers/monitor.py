from odoo import http

from odoo.addons.agentic_smb.controllers.control import ControlController
from odoo.addons.agentic_smb.models.control_record import ControlError
from ..models.replenishment import BOUNDARY


class ReplenishmentMonitorController(ControlController):
    @http.route('/smb/v1/replenishment/monitors/<string:reference>/<string:command>', type='jsonrpc', auth='bearer',
                bearer_scope='smb_replenishment', methods=['POST'])
    def replenishment_monitor(self, reference, command, **body):
        boundary = dict(BOUNDARY)

        def execute():
            self._fields(body, ())
            if (reference, command) == ('enabled', 'list'):  # the same address shape as every other worker route; no monitor is called 'enabled'
                return http.request.env['smb.replenishment.monitor']._enabled_list()
            monitor = self._control_record('smb.replenishment.monitor', reference)._worker_scope()
            boundary.update(monitor._boundary())
            if command == 'read':
                return monitor._as_payload()
            if command == 'scan':
                return monitor._scan()
            raise ControlError('unsupported_action', 404)
        return self._control_call('agentic_smb_replenishment.group_replenishment_worker', execute, boundary=boundary)
