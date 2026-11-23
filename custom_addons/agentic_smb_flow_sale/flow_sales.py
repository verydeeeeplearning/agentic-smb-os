from datetime import timedelta

from odoo import Command

from odoo.addons.agentic_smb.api.records import now
from odoo.addons.agentic_smb_flow.models.flow_handlers import planned_lines, register_effect, register_reader


def sales(env, store, config):
    floor = now(env) - timedelta(days=config['days'])
    domain = [('company_id', '=', store.company_id.id), ('order_id.date_order', '>=', floor), ('order_id.state', '=', 'sale')]
    if config['filter']:
        domain.append(('product_id.default_code', '=', config['filter']))
    rows = env['sale.order.line'].search_read(domain, ['product_id', 'product_uom_qty', 'price_subtotal'], limit=50, order='id')
    return {'rows': rows, 'count': len(rows)}


register_reader('sales', 'agentic_smb_flow_sale', sales)


def preview_draft(env, run, step):
    return {'sale_orders': planned_lines(env, run, step)}


def create_drafts(env, run, step):
    orders = env['sale.order'].with_context(mail_create_nosubscribe=True, mail_notify_force_send=False, tracking_disable=True)
    refs = []
    for document in planned_lines(env, run, step):
        order = orders.create({'partner_id': document['partner_id'], 'company_id': run.company_id.id,
            'order_line': [Command.create({'product_id': line['product_id'], 'name': line['name'], 'product_uom_qty': line['qty'],
                'product_uom_id': line['uom_id'], 'price_unit': line['price_minor']}) for line in document['lines']]})
        refs.append({'order_id': order.id, 'amount_minor': document['amount_minor']})
    return {'sale_orders': refs}


register_effect('sale_order', 'agentic_smb_flow_sale', preview_draft, create_drafts)
