"""Odoo product module selection for the test runners."""

import re
from pathlib import Path


def product_modules(addons_root: Path) -> list[str]:
    return sorted(manifest.parent.name for manifest in addons_root.glob('agentic_smb*/__manifest__.py')
                  if manifest.is_file() and re.fullmatch(r'agentic_smb(?:_[a-z0-9_]+)?', manifest.parent.name))


def select_modules(text: str, addons_root: Path) -> list[str]:
    modules = text.split(',')
    allowed = set(product_modules(addons_root))
    for module in modules:
        if module not in allowed:
            raise ValueError(f'Not a product addon: {module!r}')
    if 'agentic_smb' not in modules or len(modules) != len(set(modules)):
        raise ValueError('Select agentic_smb and list each test module once')
    return modules


def source_suffixes(modules: list[str]) -> tuple[str, ...]:
    return ('.py', '.xml', '.csv') if len(modules) == 1 else ('.py', '.xml', '.csv', '.js', '.scss')
