"""Proposals contain only the published workflow vocabulary and finite step values."""

from .flow_contract import CATALOG, SCHEMA, catalog, validate


def _object(fields):
    return {'type': 'object', 'properties': fields, 'required': list(fields), 'additionalProperties': False}


def response_schema(*, kinds):
    slots = sorted({key for kind in kinds for key in catalog()[kind]['slots']})
    string = {'type': 'string'}
    integer = {'type': 'integer'}
    value = {'type': ['string', 'number', 'boolean', 'null']}
    text_list = {'type': 'array', 'items': string}
    trigger = _object({'kind': {'type': 'string', 'enum': ['button', 'time', 'upload', 'data']},
        'mode': {'type': ['string', 'null']}, 'minutes': {'type': ['integer', 'null']},
        'at': {'type': ['string', 'null']}, 'weekdays': {'type': 'array', 'items': integer},
        'event': {'type': ['string', 'null']}})
    branch = _object({'when': _object({'step': string, 'field': string, 'op': string, 'value': value}),
                      'then': text_list, 'else': text_list})
    row = _object({'id': string, 'kind': {'type': 'string', 'enum': list(kinds)},
                   'next': {'type': ['string', 'null']},
                   'slots': {'type': 'array', 'items': _object({'key': {'type': 'string', 'enum': slots}, 'value': value})},
                   'branch': {'anyOf': [branch, {'type': 'null'}]}})
    return dict(_object({'status': {'type': 'string', 'enum': ['ready', 'needs_information', 'unsupported']},
        'name': string, 'message': string, 'questions': text_list, 'trigger': trigger, 'steps': {'type': 'array', 'items': row}}),
        title='WorkflowChatProposal', description='A proposed workflow or a brief explanation of missing information.')


def normalize(proposal, kinds):
    status, message = proposal['status'], proposal['message']
    if status not in ('ready', 'needs_information', 'unsupported') or not isinstance(message, str) or not 1 <= len(message.strip()) <= 600:
        raise ValueError('invalid_flow_chat_proposal')
    result = {'status': status, 'message': message.strip()}
    if status == 'needs_information':
        questions = proposal['questions']
        if not isinstance(questions, list) or not 1 <= len(questions) <= 2 or any(
                not isinstance(question, str) or not 1 <= len(question.strip()) <= 400 for question in questions):
            raise ValueError('invalid_flow_chat_questions')
        return dict(result, questions=[question.strip() for question in questions])
    if status == 'unsupported':
        return result
    name = proposal['name']
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
        raise ValueError('invalid_flow_chat_name')
    trigger = {key: value for key, value in proposal['trigger'].items() if value is not None and value != []}
    rows = []
    for row in proposal['steps']:
        if row['kind'] not in kinds:
            raise ValueError('flow_step_not_available')
        values = {entry['key']: entry['value'] for entry in row['slots']}
        if len(values) != len(row['slots']):
            raise ValueError('invalid_flow_chat_slots')
        step = {key: row[key] for key in ('id', 'kind', 'next')}
        step['config'] = values
        if row['kind'] == 'branch':
            step['branch'] = row['branch']
        rows.append(step)
    graph = validate({'schema_version': SCHEMA, 'catalog': CATALOG, 'owner_function': 'R1', 'trigger': trigger, 'steps': rows})
    return dict(result, name=name.strip(), definition=graph)
