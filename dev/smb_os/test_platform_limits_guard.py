"""Catch copies of shared platform limits in product Python code."""

import ast
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / 'custom_addons/agentic_smb/contracts/platform-limits.json'
SMALL_LIMIT_NAMES = {'APPROVAL_WINDOW_HOURS', 'DEFAULT_DEADLINE_HOURS', 'MIN_DEADLINE_HOURS', 'MAX_TEXT', 'MAX_EMAIL', 'SUMMARY_LIMIT'}

# The same numerals also represent currency units, log sizes, and independent POS or portfolio limits.
OTHER_UNITS = {
    'custom_addons/agentic_smb/read_rules.py': ('READ_INTEGER_MAX =',),
    'custom_addons/agentic_smb_flow/flow_schema.py': ('FLOW_NUMBER_MAX =',),
    'custom_addons/agentic_smb_lab/models/agent_runtime.py': ('cost = Decimal(cost_usd)',),
    'custom_addons/agentic_smb/pack_run_view.py': ("return f'${micro_usd",),
    'custom_addons/agentic_smb_pos_sales/pos_sales_rules.py': ('COLLECT_MINUTES =', "_require(1 <= _amount(line['quantity'])"),
    'custom_addons/agentic_smb_replenishment/models/monitor.py': ('MAX_PORTFOLIO_COST =',),
    'smb_runtime/monitor_service.py': ('_logger.addHandler(RotatingFileHandler',),
    'smb_runtime/monitor_worker.py': ('maxBytes=',),
    'smb_runtime/pos_contract.py': ('def count(value, minimum=',),
    'smb_runtime/studio_worker.py': ('logger.addHandler(RotatingFileHandler',),
}


class PlatformLimitsGuardTest(unittest.TestCase):
    def test_product_code_uses_the_contract_for_shared_limits(self):
        limits = json.loads(CONTRACT.read_text(encoding='utf8'))['limits']
        large = {number for value in limits.values() for number in (value.values() if isinstance(value, dict) else (value,))
                 if number >= 1000}
        copied = []
        for folder in ('custom_addons', 'dev/smb_os', 'saas', 'smb_runtime'):
            for path in (ROOT / folder).rglob('*.py'):
                relative = path.relative_to(ROOT)
                if 'tests' in relative.parts or path.name.startswith(('test_', 'verify_')):
                    continue
                source = path.read_text(encoding='utf8')
                lines = source.splitlines()
                exceptions = OTHER_UNITS.get(relative.as_posix(), ())
                for node in ast.walk(ast.parse(source, filename=str(relative))):
                    if isinstance(node, ast.Constant) and type(node.value) is int and node.value in large:
                        if not lines[node.lineno - 1].lstrip().startswith(exceptions):
                            copied.append(f'{relative}:{node.lineno}: {node.value}')
                    if isinstance(node, ast.Assign):
                        names = {target.id for target in ast.walk(node) if isinstance(target, ast.Name) and isinstance(target.ctx, ast.Store)}
                        if names & SMALL_LIMIT_NAMES and any(isinstance(value, ast.Constant) and type(value.value) is int for value in ast.walk(node.value)):
                            copied.append(f'{relative}:{node.lineno}: {sorted(names & SMALL_LIMIT_NAMES)}')
        self.assertFalse(copied, '\n'.join(copied))
