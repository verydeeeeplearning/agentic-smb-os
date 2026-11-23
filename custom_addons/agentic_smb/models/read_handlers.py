from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .. import read_rules
from .control_record import ControlError, digest
from .pack_handlers import READ_HANDLERS, handler, read_handler
from .tool_pack import enabled_packs


def find_read_tool(env, key):
    for pack in enabled_packs(env).packs:
        if pack.kind == 'reads' and (tool := pack.tool(key)):
            return tool
    raise ControlError('tool_pack_not_enabled', 403)


def _range(store, values, field, *, dates=False):
    start = date.fromisoformat(values['from'])
    end = date.fromisoformat(values['to']) + timedelta(days=1)
    if dates:
        return [(field, '>=', start), (field, '<', end)]
    zone = ZoneInfo(store.timezone)
    return [(field, operator, datetime.combine(day, time.min, zone).astimezone(timezone.utc).replace(tzinfo=None))
            for operator, day in (('>=', start), ('<', end))]


def _rows(env, user, store, tool, args, model, domain, order, project):
    env['smb.job.function']._require(user, store, [tool.function], 'call')
    try:
        args = tool.checked_arguments(args)
    except ValueError as error:
        raise ControlError(str(error), 422) from error
    records = env[model].with_user(user).with_context(allowed_company_ids=[store.company_id.id])
    local = [('company_id', 'in', (False, store.company_id.id))] if model == 'res.partner' else [('company_id', '=', store.company_id.id)]
    selected = local + domain(args)
    found = records.search(selected, order=order, limit=tool.max_rows)
    count = records.search_count(selected)
    return {'rows': [project(record) for record in found], 'total_count': count, 'truncated': count > len(found),
            'scope_hash': digest([store.public_id, user.id, tool.key, args])}


def _document(link, date_field):
    return {'id': link.id, 'reference': read_rules.data_text(link.name), 'status': link.state,
            'date': str(link[date_field]), 'amount_total': link.amount_total, 'currency': link.currency_id.name}


@read_handler('read_sale_orders')
def sale_orders(env, user, store, tool, args):
    return _rows(env, user, store, tool, args, 'sale.order',
        lambda values: _range(store, values['period'], 'date_order') + [('state', '=', values['state'])],
        'date_order desc,id desc', lambda record: _document(record, 'date_order'))


@read_handler('read_partners')
def partners(env, user, store, tool, args):
    return _rows(env, user, store, tool, args, 'res.partner',
        lambda values: [('ref', 'in', values['references']), ('active', '=', True)], 'ref,id',
        lambda row: {'id': row.id, 'reference': read_rules.data_text(row.ref), 'name': read_rules.data_text(row.name),
                     'company': bool(row.is_company)})


@read_handler('read_stock_levels')
def stock_levels(env, user, store, tool, args):
    return _rows(env, user, store, tool, args, 'stock.quant',
        lambda values: [('location_id.usage', '=', 'internal'), ('product_id.default_code', 'in', values['products'])],
        'product_id,location_id,id', lambda row: {'product': read_rules.data_text(row.product_id.default_code),
            'location': read_rules.data_text(row.location_id.complete_name), 'quantity': row.quantity,
            'available': row.available_quantity, 'unit': read_rules.data_text(row.uom_id.name)})


@read_handler('read_purchase_orders')
def purchase_orders(env, user, store, tool, args):
    return _rows(env, user, store, tool, args, 'purchase.order',
        lambda values: _range(store, values['period'], 'date_order') + [('state', '=', values['state'].replace('_', ' '))],
        'date_order desc,id desc', lambda record: _document(record, 'date_order'))


@read_handler('read_invoices')
def invoices(env, user, store, tool, args):
    return _rows(env, user, store, tool, args, 'account.move',
        lambda values: _range(store, values['period'], 'invoice_date', dates=True) +
            [('state', '=', 'posted'), ('move_type', '=', values['kind'])],
        'invoice_date desc,id desc', lambda record: _document(record, 'invoice_date'))


def read_business_tool(env, user, store, key, args):
    tool = find_read_tool(env, key)
    return handler(READ_HANDLERS, tool.key)(env, user, store, tool, args)
