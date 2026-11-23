from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from odoo import models
from odoo.addons.agentic_smb.api.registries import HomeNumber, register_home_numbers

from .. import approval_states
from .approval import APPROVAL


MONITOR_LINE = 'smb.replenishment.monitor.line'
register_home_numbers('agentic_smb_replenishment', (
    HomeNumber('replenishment.planned_today', f'{APPROVAL}._home_planned_today', ('R1', 'R2', 'R7', 'R13')),
    HomeNumber('replenishment.short_items', f'{MONITOR_LINE}._home_short_items', ('R1', 'R2', 'R7', 'R8', 'R10', 'R13')),
))


def _list_action(model, ids, title):
    return {'type': 'ir.actions.act_window', 'name': title, 'res_model': model, 'domain': [('id', 'in', ids)],
            'views': [(False, 'list'), (False, 'form')], 'target': 'current'}


class ApprovalHome(models.Model):
    _inherit = APPROVAL

    def _home_planned_today(self, stores, stamp):
        approvals = self.browse()
        for store in stores:
            zone = ZoneInfo(store.timezone)
            today = stamp.replace(tzinfo=timezone.utc).astimezone(zone).date()
            tomorrow = today + timedelta(days=1)
            since = datetime.combine(today, time.min, zone).astimezone(timezone.utc).replace(tzinfo=None)
            until = datetime.combine(tomorrow, time.min, zone).astimezone(timezone.utc).replace(tzinfo=None)
            approvals |= self.search([('store_id', '=', store.id), ('status', '=', approval_states.PENDING),
                                      ('expires_at', '>', stamp), '|', ('create_date', '>=', since), ('expires_at', '<', until)])
        return {'value': sum(int(approval.amount_minor) for approval in approvals),
                'action': _list_action(self._name, approvals.ids, self.env._('오늘 발주 예정'))}


class MonitorHome(models.Model):
    _inherit = MONITOR_LINE

    def _home_short_items(self, stores, _stamp):
        lines = self.search([('store_id', 'in', stores.ids), ('monitor_id.enabled', '=', True)])
        observed = False
        products, monitors = set(), set()
        for line in lines:
            row = line.observed or {}
            free = (row.get('inventory') or {}).get('free')
            if row.get('state') == 'read_failed' or type(free) is not int:
                continue
            observed = True
            if free < int(line.reorder_point):
                products.add((line.store_id.id, line.environment_id.product_id.id))
                monitors.add(line.monitor_id.id)
        if not observed:
            return {'value': None}
        action = _list_action('smb.replenishment.monitor', sorted(monitors), self.env._('모자란 품목'))
        return {'value': len(products), 'action': action}
