import math

from odoo.addons.agentic_smb.api.records import ControlError

from .flow_handlers import register_reader

MODULE = 'agentic_smb_flow'


def products(env, store, arguments):
    domain = [('company_id', 'in', (False, store.company_id.id))]
    if arguments['filter']:
        domain.append(('default_code', '=', arguments['filter']))
    rows = env['product.product'].search_read(domain, ['name', 'default_code'], limit=50, order='id')
    return {'rows': rows, 'count': len(rows)}


def rule_values(env, store, arguments):
    key = arguments['filter'] or 'intake.word'
    return env['smb.rule.service'].value(store, key)


def compute(env, store, configuration, outputs):
    source = outputs.get(configuration['source'])
    if not isinstance(source, dict):
        raise ControlError('flow_source_unavailable')
    operation, rule = configuration['operation'], configuration['rule']
    if operation == 'interpret_word':
        text = source.get('text', source.get('answer'))
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 100:
            raise ControlError('flow_interpretation_input_invalid', 422)
        return env['smb.rule.service'].interpret(store, text.strip()) | {'term': text.strip()}
    if operation == 'convert':
        try:
            units = env['uom.uom']
            return env['smb.rule.service'].convert(store, source['quantity'], units.browse(source['from_uom']), units.browse(source['to_uom']))
        except (KeyError, TypeError, ValueError) as error:
            raise ControlError('flow_conversion_input_invalid', 422) from error
    if operation == 'explode_recipe':
        product_id = source.get('product_id')
        rows = source.get('rows')
        if product_id is None and isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict):
            product_id = rows[0].get('id')
        quantity = source.get('quantity', '1')
        if type(quantity) in (int, float):
            quantity = str(quantity)
        return env['smb.rule.service'].explode(store, product_id, quantity, source.get('options', ()))
    if operation == 'sum_by':
        values = [row.get(rule) for row in source.get('rows', ())]
        if not all(type(value) in (int, float) and math.isfinite(value) for value in values):
            raise ControlError('flow_aggregation_input_invalid', 422)
        return {'value': sum(values), 'count': len(values)}
    if operation == 'compare_threshold':
        threshold = env['smb.rule.service'].value(store, rule)
        value = source.get('value')
        if type(value) not in (int, float) or type(threshold['value']) not in (int, float):
            raise ControlError('flow_comparison_input_invalid', 422)
        return {'exceeds': value > threshold['value'], **threshold}
    raise ControlError('flow_calculation_unavailable', 422)


register_reader('products', MODULE, products)
register_reader('rules', MODULE, rule_values)
