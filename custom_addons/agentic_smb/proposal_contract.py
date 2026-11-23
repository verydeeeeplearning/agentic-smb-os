import re
from datetime import datetime

if __package__:
    from .platform_limits import LIMITS
else:
    from platform_limits import LIMITS

KINDS = {
    'replenishment.goal': {'environment_ref', 'target_qty', 'deadline'},
    'pack.run': {'version_ref', 'subject'},
}
_REFERENCE = re.compile(r'[a-zA-Z0-9_.:@/-]{1,128}')


def validate(kind, payload):
    if not isinstance(kind, str) or kind not in KINDS or not isinstance(payload, dict) or set(payload) != KINDS[kind]:
        raise ValueError('agent_proposal_invalid')
    if kind == 'pack.run':
        _ref(payload['version_ref'])
        subject = payload['subject']
        if not isinstance(subject, dict) or not 1 <= len(subject) <= 4:
            raise ValueError('agent_proposal_invalid')
        for key, value in subject.items():
            _ref(key)
            _ref(value)
    else:
        _ref(payload['environment_ref'])
        if type(payload['target_qty']) is not int or not 1 <= payload['target_qty'] <= LIMITS['replenishment.max_quantity']:
            raise ValueError('agent_proposal_invalid')
        deadline(payload['deadline'])
    return payload


def _ref(value):
    if not isinstance(value, str) or not _REFERENCE.fullmatch(value):
        raise ValueError('agent_proposal_invalid')


def deadline(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z', value):
        raise ValueError('agent_proposal_invalid')
    return datetime.fromisoformat(value[:-1])
