import json
import math

LIMIT = 65_536
VERSIONS = ('2025-11-25', '2025-06-18', '2025-03-26')
METHODS = frozenset(('initialize', 'notifications/initialized', 'ping', 'tools/list', 'tools/call'))


class ProtocolError(ValueError):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code, self.status = code, status


def parse(raw):
    if len(raw) > LIMIT:
        raise ProtocolError(-32600, 'request_too_large', 413)
    try:
        value = json.loads(raw.decode('utf-8'), parse_constant=_bad_constant, parse_float=_finite, object_pairs_hook=_unique)
    except (ValueError, RecursionError) as error:
        raise ProtocolError(-32700, 'parse_error') from error
    if (type(value) is not dict or set(value) - {'jsonrpc', 'id', 'method', 'params'}
            or value.get('jsonrpc') != '2.0' or not isinstance(value.get('method'), str)
            or type(value.get('params', {})) is not dict):
        raise ProtocolError(-32600, 'invalid_request')
    method = value['method']
    request_id = value.get('id')
    if method == 'notifications/initialized':
        if 'id' in value:
            raise ProtocolError(-32600, 'invalid_request')
    elif type(request_id) not in (int, str) or not 1 <= len(str(request_id)) <= 128:
        raise ProtocolError(-32600, 'invalid_request')
    return request_id, method, value.get('params', {})


def _bad_constant(_value):
    raise ValueError('non-finite number')


def _finite(value):
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError('non-finite number')
    return parsed


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError('duplicate key')
    return result

def initialize(params):
    if (set(params) - {'protocolVersion', 'capabilities', 'clientInfo', '_meta'}
            or not isinstance(params.get('protocolVersion'), str) or not isinstance(params.get('capabilities'), dict)
            or not isinstance(info := params.get('clientInfo'), dict)
            or not isinstance(info.get('name'), str) or not isinstance(info.get('version'), str)
            or not 1 <= len(info['name']) <= 120):
        raise ProtocolError(-32602, 'invalid_initialize')
    offered = params['protocolVersion']
    return {'protocolVersion': offered if offered in VERSIONS else VERSIONS[0],
            'capabilities': {'tools': {'listChanged': False}},
            'serverInfo': {'name': 'store-os', 'version': '1.0'}}


def result(request_id, value):
    return {'jsonrpc': '2.0', 'id': request_id, 'result': value}


def error(request_id, code, message):
    return {'jsonrpc': '2.0', 'id': request_id, 'error': {'code': code, 'message': message}}
