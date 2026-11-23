"""Read the same platform contract as the Odoo addons from a worker process."""

from pathlib import Path
import sys

_ADDON = str(Path(__file__).resolve().parents[1] / 'custom_addons' / 'agentic_smb')
if _ADDON not in sys.path:
    sys.path.insert(0, _ADDON)

from platform_limits import LIMITS  # noqa: E402,F401
import decision_protocol as protocol  # noqa: E402,F401


def bounded_quantity_pattern(maximum):
    """Match canonical nonnegative decimal quantities up to the inclusive limit."""
    limit = str(maximum)
    branches = ['0']
    if len(limit) > 1:
        branches.append(r'[1-9][0-9]{0,%d}' % (len(limit) - 2))
    for index, digit in enumerate(limit):
        first, last = (1 if index == 0 else 0), int(digit) - 1
        if first <= last:
            branches.append(r'%s[%d-%d][0-9]{%d}' % (limit[:index], first, last, len(limit) - index - 1))
    branches.append(limit)
    return '^(' + '|'.join(branches) + ')$'


QUANTITY_PATTERN = bounded_quantity_pattern(LIMITS['replenishment.max_quantity'])
