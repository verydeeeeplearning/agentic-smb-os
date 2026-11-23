from .data_format_rules import CREATE_FIELD_TYPES

MAX_QUESTIONS = 10
ACTIONS = ('map', 'new_field', 'resolve_value', 'ignore')
HINT_KINDS = ('month_end', 'approximate_day', 'won')


def validate_mapping(proposal, positions, fields):
    if not isinstance(proposal, dict) or set(proposal) != {'columns'} or not isinstance(proposal['columns'], list):
        raise ValueError('mapping proposal must contain a column list')
    seen, destinations = set(), set()
    questions = 0
    for row in proposal['columns']:
        if not isinstance(row, dict) or set(row) != {'position', 'action', 'field', 'field_type', 'question'}:
            raise ValueError('invalid mapping row')
        position, action = row['position'], row['action']
        name, kind, question = row['field'], row['field_type'], row['question']
        if (type(position) is not int or position not in positions or position in seen or action not in ACTIONS
                or not isinstance(name, str) or len(name) > 63 or not isinstance(kind, str)
                or not isinstance(question, str) or len(question) > 240):
            raise ValueError('invalid mapping column')
        if action in ('map', 'resolve_value') and (name not in fields or kind):
            raise ValueError('unknown destination field')
        if name and name in destinations:
            raise ValueError('destination field is already connected')
        if action == 'new_field' and (kind not in CREATE_FIELD_TYPES or name):
            raise ValueError('invalid new field')
        if action == 'ignore' and (name or kind):
            raise ValueError('invalid ignored column')
        questions += bool(question)
        seen.add(position)
        if name:
            destinations.add(name)
    if not seen or questions > MAX_QUESTIONS:
        raise ValueError('invalid number of mapping questions')
    return proposal


def validate_hints(proposal, terms):
    if not isinstance(proposal, dict) or set(proposal) != {'values'} or not isinstance(proposal['values'], list):
        raise ValueError('invalid interpretation proposal')
    seen = set()
    for value in proposal['values']:
        if not isinstance(value, dict) or set(value) != {'term', 'kind', 'number'}:
            raise ValueError('invalid interpretation')
        term, kind, number = value['term'], value['kind'], value['number']
        if (not isinstance(term, str) or term not in terms or term in seen or kind not in HINT_KINDS
                or type(number) is not int or not 0 <= number <= 10**9
                or (kind == 'approximate_day' and not 1 <= number <= 31)
                or (kind == 'month_end' and number != 0)):
            raise ValueError('invalid interpretation choice')
        seen.add(term)
    if not seen:
        raise ValueError('interpretation proposal is empty')
    return proposal
