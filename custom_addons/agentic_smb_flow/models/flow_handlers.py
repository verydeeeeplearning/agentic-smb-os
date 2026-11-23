from collections import defaultdict

from odoo.addons.agentic_smb.api.records import ControlError, LIMITS
from odoo.addons.agentic_smb.api.registries import flow_effect, installed_modules, register_flow_effect

_READERS = {}


def _register(entries, name, module, handler):
    if name in entries and entries[name] != (module, handler):
        raise ValueError(f'workflow handler already registered for {name}')
    entries[name] = (module, handler)


def register_reader(name, module, handler):
    _register(_READERS, name, module, handler)


register_effect = register_flow_effect


def _of(env, entries, name):
    record = entries.get(name)
    if not record or record[0] not in installed_modules(env):
        raise ControlError('flow_handler_unavailable', 422)
    return record[1]


def read(env, store, arguments):
    return _of(env, _READERS, arguments['source'])(env, store, arguments)

def available_readers(env):
    modules = installed_modules(env)
    return tuple(name for name, (module, _handler) in _READERS.items() if module in modules)


def effect_pair(env, name):
    pair = flow_effect(name, installed_modules(env))
    if pair is None:
        raise ControlError('flow_handler_unavailable', 422)
    return pair


def planned_lines(env, run, step, *, purchase=False):
    source = (run.facts or {}).get(step['config']['source'])
    rows = source.get('rows') if isinstance(source, dict) else None
    if (not isinstance(rows, list) or len(rows) > 50 or (not rows and not purchase)
            or run.company_id.currency_id.name != 'KRW'):
        raise ControlError('flow_order_lines_invalid', 422)
    groups = defaultdict(list)
    for row in rows:
        if not isinstance(row, dict) or not {'partner_id', 'product_id', 'qty', 'price_minor'} <= row.keys():
            raise ControlError('flow_order_lines_invalid', 422)
        partner, product, qty, price = (row[key] for key in ('partner_id', 'product_id', 'qty', 'price_minor'))
        if (any(type(value) is not int for value in (partner, product, qty, price)) or min(partner, product) < 1
                or not 1 <= qty <= LIMITS['replenishment.max_quantity'] or not 0 <= price <= LIMITS['replenishment.max_unit_price_minor']):
            raise ControlError('flow_order_lines_invalid', 422)
        vendor = env['res.partner'].browse(partner).exists()
        item = env['product.product'].browse(product).exists()
        if not vendor or not item or any(not record.active or not record.has_access('read')
                                         or (record.company_id and record.company_id.id != run.company_id.id) for record in (vendor, item)):
            raise ControlError('flow_order_reference_unavailable', 403)
        unit, picking = item.uom_id, 0
        if purchase and ('uom_id' in row or 'picking_type_id' in row):
            if ('stock.picking.type' not in env or type(row.get('uom_id')) is not int
                    or type(row.get('picking_type_id')) is not int):
                raise ControlError('flow_order_lines_invalid', 422)
            unit = env['uom.uom'].browse(row['uom_id']).exists()
            route = env['stock.picking.type'].browse(row['picking_type_id']).exists()
            if (not unit or not unit.has_access('read') or not unit.active
                    or not unit.filtered_domain([('id', 'child_of', item.uom_id.id)])
                    or not route or not route.has_access('read') or not route.active
                    or route.company_id != run.company_id or route.code != 'incoming'):
                raise ControlError('flow_order_reference_unavailable', 403)
            picking = route.id
        groups[partner, picking].append({'product_id': product, 'name': item.display_name, 'qty': qty, 'uom_id': unit.id,
                                         'price_minor': price, 'amount_minor': qty * price})
    if sum(line['amount_minor'] for lines in groups.values() for line in lines) > LIMITS['replenishment.max_budget_minor']:
        raise ControlError('flow_order_amount_limit', 422)
    return [dict(partner_id=partner, lines=lines, amount_minor=sum(line['amount_minor'] for line in lines),
                 **({'picking_type_id': picking} if picking else {})) for (partner, picking), lines in groups.items()]
