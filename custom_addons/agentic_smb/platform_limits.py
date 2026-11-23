"""Shared platform limits, usable without importing Odoo."""

import json
from pathlib import Path
from types import MappingProxyType

CONTRACT = Path(__file__).with_name('contracts') / 'platform-limits.json'
SCALARS = {'replenishment.max_unit_price_minor', 'replenishment.max_quantity', 'replenishment.max_budget_minor',
           'replenishment.max_overshoot_percent',
           'approval.window_hours', 'text.max_chars', 'email.max_chars', 'note.summary_max_chars', 'note.difference_sample',
           'inference.goal_cost_limit_micro_usd'}
RANGES = {'replenishment.deadline_hours': ('default', 'max'), 'monitor.interval_seconds': ('min', 'max'),
          'monitor.max_tasks': ('min', 'max'), 'schedule.business_day_close_minutes': ('min', 'max'),
          'schedule.interval_minutes': ('min', 'max')}


def load_limits(path=CONTRACT):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if (not isinstance(data, dict) or set(data) != {'schema_version', 'limits'}
            or type(data['schema_version']) is not int or data['schema_version'] != 1):
        raise ValueError(f'{path}: expected a platform limits contract with schema_version 1')
    limits = data['limits']
    if not isinstance(limits, dict) or set(limits) != SCALARS | RANGES.keys():
        raise ValueError(f'{path}: missing or unknown platform limit key')
    for key in SCALARS:
        if type(limits[key]) is not int or limits[key] <= 0:
            raise ValueError(f'{path}: {key} must be a positive integer')
    for key, bounds in RANGES.items():
        values = limits[key]
        if (not isinstance(values, dict) or set(values) != set(bounds)
                or any(type(value) is not int or value < 0 for value in values.values())
                or values[bounds[0]] > values[bounds[1]]):
            raise ValueError(f'{path}: {key} must contain ordered integer bounds {bounds}')
        limits[key] = MappingProxyType(values)
    if limits['replenishment.deadline_hours']['default'] <= limits['approval.window_hours']:
        raise ValueError(f'{path}: default replenishment deadline must outlast approval')
    return MappingProxyType(limits)


LIMITS = load_limits()
