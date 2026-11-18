from odoo import http
from odoo.http import request

from odoo.addons.agentic_smb.models.control_record import ControlError, identifier
from .replenishment import ReplenishmentController
from ..models.replenishment import BOUNDARY
from ..models.studio import WORKER
from ..models.studio_control import controlled


class InventoryControlController(ReplenishmentController):
    @http.route()
    def replenishment_task(self, reference, command, **body):
        if command not in ('start', 'recheck'):
            return super().replenishment_task(reference, command, **body)
        boundary = dict(BOUNDARY)

        def execute():
            self._fields(body, ('sdk_versions',), ('execution_kind',))
            key = identifier(request.httprequest.headers.get('Idempotency-Key', ''))
            task = self._control_record('smb.replenishment.task', reference)
            boundary.update(task._boundary())
            if not controlled(task):
                if command == 'recheck':
                    raise ControlError('inventory_control_required', 422)
                return task._start_run(body['sdk_versions'], key, body.get('execution_kind', 'real'))._as_payload()
            return task._start_or_observe(body['sdk_versions'], key, body.get('execution_kind', 'real'))
        return self._control_call(WORKER, execute, boundary=boundary)

    @http.route()
    def replenishment_run(self, reference, command, **body):
        if command not in ('park', 'supersede'):
            return super().replenishment_run(reference, command, **body)

        def execute():
            run = self._control_record('smb.replenishment.run', reference)._owned()
            if not controlled(run.task_id):
                raise ControlError('inventory_control_required', 422)
            key = identifier(request.httprequest.headers.get('Idempotency-Key', ''))
            if command == 'park':
                self._fields(body, ('node_ref',))
                return run._park(body['node_ref'], key)
            self._fields(body, ())
            return run._supersede()._as_payload()
        return self._control_call(WORKER, execute, boundary=BOUNDARY)
