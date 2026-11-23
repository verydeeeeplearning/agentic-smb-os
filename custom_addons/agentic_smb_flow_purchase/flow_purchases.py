from datetime import timedelta

from odoo.addons.agentic_smb.api.records import ControlError, LIMITS, now
from odoo.addons.agentic_smb_flow.models.flow_handlers import register_reader


def purchases(env, store, config):
    floor = now(env) - timedelta(days=config['days'])
    domain = [('company_id', '=', store.company_id.id), ('order_id.date_order', '>=', floor), ('order_id.state', '=', 'purchase')]
    if config['filter']:
        domain.append(('product_id.default_code', '=', config['filter']))
    rows = env['purchase.order.line'].search_read(domain, ['product_id', 'product_qty', 'price_subtotal'], limit=50, order='id')
    return {'rows': rows, 'count': len(rows)}


def inventory(env, store, config):
    if 'stock.quant' not in env:
        raise ControlError('flow_handler_unavailable', 422)
    domain = [('company_id', '=', store.company_id.id), ('location_id.usage', '=', 'internal')]
    if config['filter']:
        domain.append(('product_id.default_code', '=', config['filter']))
    rows = env['stock.quant'].search_read(domain, ['product_id', 'quantity', 'reserved_quantity'], limit=50, order='id')
    return {'rows': rows, 'count': len(rows)}


def replenishment(env, store, config):
    from odoo.addons.agentic_smb_replenishment.replenishment_terms import order_range

    env['smb.job.function']._require(env.user, store, ['stock', 'purchasing'], 'call')
    domain = [('store_id', '=', store.id), ('environment_id.active', '=', True)]
    if config['filter']:
        domain.append(('environment_id.product_id.default_code', '=', config['filter']))
    lines = env['smb.replenishment.monitor.line'].search(domain, limit=51, order='id')
    if len(lines) > 50:
        raise ControlError('flow_step_output_limit', 422)
    rows = []
    for line in lines:
        binding = line.environment_id
        observed = line._product_row()['inventory']
        if observed['free'] >= int(line.reorder_point):
            continue
        needed = int(line.target_qty) - observed['free'] - observed['incoming']
        if needed <= 0:
            continue
        picking = binding.warehouse_id.in_type_id
        pending = env['purchase.order.line'].search_count([
            ('company_id', '=', store.company_id.id), ('product_id', '=', binding.product_id.id),
            ('order_id.picking_type_id', '=', picking.id), ('order_id.flow_run_id.store_id', '=', store.id),
            ('order_id.state', 'in', ('draft', 'sent', 'to approve')),
        ], limit=1)
        if pending:
            continue
        terms = binding._frozen_terms(now(env))
        price = int(terms.get('unit_price_minor', binding.unit_price_minor))
        try:
            quantity, _ = order_range(needed, terms.get('factor', 1), terms.get('minimum', 0),
                                      terms.get('overshoot_percent', 0), int(line.budget_minor), price,
                                      maximum_units=LIMITS['replenishment.max_quantity'])
        except ValueError as error:
            raise ControlError(str(error), 422) from error
        rows.append({'partner_id': binding.supplier_id.id, 'product_id': binding.product_id.id,
                     'qty': quantity, 'price_minor': price, 'picking_type_id': picking.id,
                     'uom_id': terms.get('purchase_uom_ref', binding.product_id.uom_id.id)})
    return {'rows': rows, 'count': len(rows)}


register_reader('purchases', 'agentic_smb_flow_purchase', purchases)
register_reader('inventory', 'agentic_smb_flow_purchase', inventory)
register_reader('replenishment', 'agentic_smb_replenishment', replenishment)
