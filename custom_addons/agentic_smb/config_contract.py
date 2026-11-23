"""Stable names and fingerprints for customer configuration."""

import hashlib
import json
import re


KINDS = frozenset({'data_format', 'workflow', 'business_rule', 'role_assignment', 'display_name'})
KEY = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}')
_VALIDATORS = {}


def check_key(kind, key):
    if not isinstance(kind, str) or kind not in KINDS or not isinstance(key, str) or not KEY.fullmatch(key):
        raise ValueError('config_key_invalid')


def config_hash(payload):
    body = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(body.encode()).hexdigest()


def summary_hash(rows):
    return config_hash(sorted(rows))


def config_validator(kind):
    check_key(kind, 'validator')

    def register(function):
        module = function.__module__.split('.')[2]
        key = (kind, module)
        if key in _VALIDATORS:
            raise ValueError('config_validator_duplicate')
        _VALIDATORS[key] = function
        return function

    return register


def validators_for(installed):
    return {
        kind: tuple(validate for (registered, module), validate in _VALIDATORS.items()
                    if registered == kind and module in installed)
        for kind in sorted(KINDS)
    }
