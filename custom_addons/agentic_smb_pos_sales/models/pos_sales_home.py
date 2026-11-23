from datetime import timedelta, timezone

from odoo import models
from odoo.addons.agentic_smb.api.registries import HomeNumber, local_date, register_home_numbers

from .pos_sales import RECONCILE


register_home_numbers('agentic_smb_pos_sales', (
    HomeNumber('pos.yesterday_sales', f'{RECONCILE}._home_yesterday_sales', ('R1', 'R2', 'R3', 'R4', 'R13')),
))


class PosSalesHome(models.Model):
    _inherit = RECONCILE

    def _home_yesterday_sales(self, stores, stamp):
        selected = {}
        for store in stores:
            day = local_date(stamp.replace(tzinfo=timezone.utc), store.timezone) - timedelta(days=1)
            records = self.search([('store_id', '=', store.id), ('business_date', '=', day), ('source_complete', '=', True)],
                                  order='as_of desc, id desc')
            for record in records:
                selected.setdefault(record.connection_id.id, record)
        records = tuple(selected.values())
        if not records:
            return {'value': None}
        return {
            'value': sum(int(record.completed_minor) for record in records),
            'action': {'type': 'ir.actions.act_window', 'name': self.env._('어제 매출'), 'res_model': self._name,
                       'domain': [('id', 'in', [record.id for record in records])], 'views': [(False, 'list'), (False, 'form')],
                       'target': 'current'},
        }
