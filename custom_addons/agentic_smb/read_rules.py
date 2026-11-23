"""Bounded arguments and evidence for read tools."""

import hashlib
import json
import re
from datetime import date


MAX_READS = 8
MAX_BYTES = 24 * 1024
READ_INTEGER_MAX = 100_000
_SPEC = {'date': set(), 'period': {'days'}, 'refs': {'count'}, 'choice': {'choices'}, 'integer': {'min', 'max'}}
_PRIVATE = re.compile(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|(?<!\d)0\d{1,2}[- ]?\d{3,4}[- ]?\d{4}(?!\d)|\d{10,}')
_REF = re.compile(r'[A-Za-z0-9_.:-]{1,64}')


def check_schema(schema):
    if not isinstance(schema, dict) or len(schema) > 8:
        raise ValueError('read_schema_invalid')
    for key, rules in schema.items():
        if (not re.fullmatch(r'[a-z][a-z0-9_]{0,31}', key) or not isinstance(rules, dict)
                or not isinstance(kind := rules.get('type'), str) or kind not in _SPEC
                or set(rules) != _SPEC[kind] | {'type'}):
            raise ValueError('read_schema_invalid')
        if kind == 'integer' and (type(rules['min']) is not int or type(rules['max']) is not int
                                  or not 0 <= rules['min'] <= rules['max'] <= READ_INTEGER_MAX):
            raise ValueError('read_schema_invalid')
        if kind in ('period', 'refs'):
            ceiling = 'days' if kind == 'period' else 'count'
            if type(rules[ceiling]) is not int or not 1 <= rules[ceiling] <= (31 if kind == 'period' else 50):
                raise ValueError('read_schema_invalid')
        if kind == 'choice':
            choices = rules['choices']
            if (not isinstance(choices, list) or not 1 <= len(choices) <= 20
                    or any(not isinstance(item, str) or not _REF.fullmatch(item) for item in choices)
                    or len(set(choices)) != len(choices)):
                raise ValueError('read_schema_invalid')
    return schema


def _day(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        raise ValueError('read_arguments_invalid')
    parsed = date.fromisoformat(value)
    if not 1900 <= parsed.year < 9999:
        raise ValueError('read_arguments_invalid')
    return parsed


def _valid(rules, value):
    kind = rules['type']
    if kind == 'date':
        return bool(_day(value))
    if kind == 'period':
        if not isinstance(value, dict) or set(value) != {'from', 'to'}:
            return False
        return 0 <= (_day(value['to']) - _day(value['from'])).days < rules['days']
    if kind == 'refs':
        return (isinstance(value, list) and len(value) <= rules['count']
                and all(isinstance(item, str) and _REF.fullmatch(item) for item in value)
                and len(set(value)) == len(value))
    if kind == 'choice':
        return value in rules['choices']
    return type(value) is int and rules['min'] <= value <= rules['max']


def check_arguments(schema, data):
    try:
        if not isinstance(data, dict) or set(data) != set(schema) or not all(_valid(rules, data[key]) for key, rules in schema.items()):
            raise ValueError
    except (ValueError, TypeError) as error:
        raise ValueError('read_arguments_invalid') from error
    return data


def json_bytes(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()


def data_text(value):
    return {'data_text': _PRIVATE.sub('[가림]', ' '.join((value or '').split()))[:80]}


def read_key(tool, args):
    args_hash = hashlib.sha256(json_bytes(args)).hexdigest()
    return f'{tool}#{args_hash[:16]}', args_hash


def budget(facts):
    chosen = [value for key, value in facts.items() if '#' in key]
    if len(chosen) >= MAX_READS:
        raise ValueError('read_limit_exceeded')
    return len(chosen) + 1, MAX_BYTES - sum(len(json_bytes(value)) for value in chosen)
