import json
from pathlib import Path

from odoo.addons.agentic_smb.api.records import LIMITS

from ..rule_logic import validate_declaration


DECLARATIONS = {}
OBSERVERS = {}


def register_rule_declarations(module_file):
    root = Path(module_file).resolve().parent
    while not (root / '__manifest__.py').exists():
        if root == root.parent:
            raise ValueError('rule_module_not_found')
        root = root.parent
    pending = {}
    for path in sorted((root / 'rules').glob('*.json')):
        for item in json.loads(path.read_text(encoding='utf-8')):
            declaration = validate_declaration(item, LIMITS)
            key = declaration['key']
            if key in DECLARATIONS or key in pending:
                raise ValueError(f'rule_key_duplicate: {key}')
            pending[key] = (root.name, declaration)
    DECLARATIONS.update(pending)


def rule_observer(module, source_kind):
    def register(callback):
        observers = OBSERVERS.setdefault(source_kind, {})
        if module in observers:
            raise ValueError(f'rule_observer_duplicate: {source_kind}/{module}')
        observers[module] = callback
        return callback
    return register


register_rule_declarations(__file__)
