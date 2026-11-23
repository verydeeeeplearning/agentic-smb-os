"""Map the shared platform JSON contract to the SaaS registration limits."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from saas.domain.replenishment import ReplenishmentLimits


def read_replenishment_limits(root: Path) -> ReplenishmentLimits:
    # Load the standard-library reader without executing the Odoo addon's initializer.
    source = root / 'custom_addons' / 'agentic_smb' / 'platform_limits.py'
    spec = spec_from_file_location('_smb_platform_limits', source)
    contract = module_from_spec(spec)
    spec.loader.exec_module(contract)
    limits = contract.LIMITS
    interval, tasks = limits['monitor.interval_seconds'], limits['monitor.max_tasks']
    deadline = limits['replenishment.deadline_hours']
    return ReplenishmentLimits(
        max_quantity=limits['replenishment.max_quantity'], max_unit_price=limits['replenishment.max_unit_price_minor'],
        max_budget=limits['replenishment.max_budget_minor'], max_text=limits['text.max_chars'], max_email=limits['email.max_chars'],
        interval_range=(interval['min'], interval['max']), task_range=(tasks['min'], tasks['max']),
        deadline_hours=(limits['approval.window_hours'] + 1, deadline['default'], deadline['max']))
