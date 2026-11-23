"""Closed business functions required by declared tools."""

import re

FUNCTION_KEY = re.compile(r'[a-z][a-z0-9_]{1,31}')


def required(tools):
    keys = set()
    for tool in tools:
        key = tool.function
        if not key:
            raise ValueError('tool_function_undeclared')
        keys.add(key)
    return frozenset(keys)


def missing(required_keys, held_keys):
    return frozenset(required_keys) - frozenset(held_keys)
