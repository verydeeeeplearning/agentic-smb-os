"""Closed model outputs for a flow step. The server checks the same limits before freezing a result."""

from math import isfinite

FLOW_NUMBER_MAX = 1_000_000

def output_schema(kind, facts):
    source = next((value for value in reversed(tuple(facts.values())) if isinstance(value, dict)), {})
    if kind == 'choice':
        choices = source.get('choices', ['yes', 'no'])
        if (not isinstance(choices, list) or not 1 <= len(choices) <= 20
                or any(not isinstance(value, str) or not 1 <= len(value) <= 80 for value in choices)
                or len(set(choices)) != len(choices)):
            raise ValueError('flow_choice_bounds_invalid')
        fields = {'choice': {'type': 'string', 'enum': choices}}
    elif kind == 'number':
        minimum, maximum = source.get('minimum', 0), source.get('maximum', FLOW_NUMBER_MAX)
        if type(minimum) is not int or type(maximum) is not int or not -FLOW_NUMBER_MAX <= minimum <= maximum <= FLOW_NUMBER_MAX:
            raise ValueError('flow_number_bounds_invalid')
        fields = {'value': {'type': 'number', 'minimum': minimum, 'maximum': maximum}}
    elif kind == 'text':
        fields = {'text': {'type': 'string', 'minLength': 1, 'maxLength': 600}}
    elif kind == 'item_amounts':
        rows = source.get('rows', [])
        if not isinstance(rows, list) or not 1 <= len(rows) <= 25:
            raise ValueError('flow_item_bounds_invalid')
        limits = {}
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError('flow_item_bounds_invalid')
            ref, cap = row.get('ref'), row.get('max_quantity')
            if not isinstance(ref, str) or not 1 <= len(ref) <= 80 or ref in limits or type(cap) is not int or not 0 <= cap <= FLOW_NUMBER_MAX:
                raise ValueError('flow_item_bounds_invalid')
            limits[ref] = {'type': 'integer', 'minimum': 0, 'maximum': cap}
        fields = {'items': _object(limits)}
    else:
        raise ValueError('flow_output_type_unknown')
    return dict(_object(fields), title='FlowStepResult', description='Use only the supplied facts. Return the requested result.')


def _object(properties):
    return {'type': 'object', 'properties': properties, 'required': list(properties), 'additionalProperties': False}


QUESTION = dict(_object({'question': {'type': 'string', 'minLength': 1, 'maxLength': 600}}),
                title='FlowStepQuestion', description='Ask a single question if an essential fact is missing.')


def accepts(schema, value):
    kind = schema['type']
    if kind == 'object':
        return (isinstance(value, dict) and set(value) == set(schema['required'])
                and all(accepts(rule, value[key]) for key, rule in schema['properties'].items()))
    if kind == 'string':
        return (isinstance(value, str) and schema.get('minLength', 1) <= len(value.strip()) <= len(value) <= schema.get('maxLength', 80)
                and ('enum' not in schema or value in schema['enum']))
    return (type(value) in (int, float) and (kind != 'integer' or type(value) is int)
            and schema['minimum'] <= value <= schema['maximum'] and isfinite(value))
