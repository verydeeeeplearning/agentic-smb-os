"""The model's decision and the context supplied by the server."""

import json

LEGACY = 1
CURRENT = 2
SDK_KEY = 'decision_protocol'


def supports_current(sdk_versions):
    version = sdk_versions.get(SDK_KEY)
    return type(version) is int and version == CURRENT


def with_context(payload, keys, context):
    if not isinstance(payload, dict) or set(payload) != keys or keys & context.keys():
        raise ValueError('invalid model decision fields')
    return {**payload, **context}


def model_part(decision, keys):
    return {key: decision[key] for key in keys}


def tool_matches(messages, name, payload):
    expected = json.dumps(payload, sort_keys=True)
    matches = 0
    for message in messages:
        calls = message.get('tool_calls') if isinstance(message, dict) else None
        if isinstance(calls, list):
            matches += sum(1 for call in calls if isinstance(call, dict) and call.get('name') == name
                           and json.dumps(call.get('args'), sort_keys=True) == expected)
    return matches
