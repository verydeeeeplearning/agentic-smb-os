"""Keep product addons on the published core API."""

import ast
from importlib.util import resolve_name
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2] / 'custom_addons'
CORE = 'odoo.addons.agentic_smb'

LAB_FILES = {
    'models': {
        'smb_foundation_check', 'smb_synthetic_pos_scenario', 'pos_record', 'pos_source_event', 'pos_source_delivery',
        'pos_external_order', 'pos_external_payment', 'pos_external_refund', 'pos_projection', 'pos_projection_receipt',
        'pos_consumer_inbox', 'pos_outbox_event', 'pos_idempotency_record', 'pos_reconcile_job', 'pos_connector_connection',
        'control_snapshot', 'control_deployment', 'control_reservation', 'control_operation', 'control_evidence',
        'control_goal', 'control_scenario', 'control_goal_revision', 'control_event_lab', 'agent_runtime',
        'agent_builder_lab', 'knowledge_lab', 'improvement', 'release_target', 'operations_lab', 'pack_handlers_settlement',
    },
    'controllers': {'foundation_lab', 'pos', 'control', 'agent_runtime', 'knowledge', 'release_target', 'operations_lab'},
}

# These tests exercise internal compiler behavior or temporarily replace a registry.
INTERNAL_TEST_IMPORTS = {
    'models.agent_compiler.template',
    'models.decision_source._SOURCES',
    'models.pack_compiler',
    'models.pack_handlers',
    'models.pack_schedule',
    'models.tool_pack',
    'tool_pack_contract',
    'workflow_contract',
}


def imports(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                yield node.lineno, f'{node.module}.{alias.name}'
        elif isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name


class PublicApiTest(unittest.TestCase):
    def test_control_events_record_the_current_core_manifest_version(self):
        addon = ROOT / 'agentic_smb'
        manifest = ast.literal_eval((addon / '__manifest__.py').read_text(encoding='utf-8'))
        model = ast.parse((addon / 'models/control_record.py').read_text(encoding='utf-8'))
        version = next(ast.literal_eval(statement.value) for statement in model.body if isinstance(statement, ast.Assign)
                       and any(isinstance(target, ast.Name) and target.id == 'VERSION' for target in statement.targets))
        self.assertEqual(version, manifest['version'])

    def test_product_addons_use_public_exports(self):
        violations = []
        for addon in sorted(ROOT.glob('agentic_smb_*')):
            if addon.name == 'agentic_smb_lab' or not (addon / '__manifest__.py').is_file():
                continue
            for path in sorted(addon.rglob('*.py')):
                relative = path.relative_to(ROOT)
                for line, name in imports(ast.parse(path.read_text(encoding='utf-8'), filename=str(relative))):
                    if name != CORE and not name.startswith(CORE + '.'):
                        continue
                    target = name.removeprefix(CORE).lstrip('.')
                    if target == 'api' or target.startswith('api.'):
                        continue
                    if 'tests' in relative.parts and (target.startswith('tests.') or target in INTERNAL_TEST_IMPORTS):
                        continue
                    violations.append(f'{relative}:{line}: {name}')
        self.assertFalse(violations, '\n'.join(violations))

    def test_core_can_load_without_lab_models_and_routes(self):
        moved = {f'{CORE}.{folder}.{stem}' for folder, stems in LAB_FILES.items() for stem in stems}
        lab_models = set()
        for stem in LAB_FILES['models']:
            path = ROOT / 'agentic_smb_lab' / 'models' / f'{stem}.py'
            if not path.is_file():
                path = ROOT / 'agentic_smb' / 'models' / path.name
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
                    if any(isinstance(target, ast.Name) and target.id == '_name' for target in node.targets):
                        lab_models.add(node.value.value)

        violations = []
        for folder in ('api', 'models', 'controllers'):
            for path in sorted((ROOT / 'agentic_smb' / folder).glob('*.py')):
                name = f'{CORE}.{folder}.{path.stem}'
                if name in moved or path.stem == '__init__':
                    continue
                for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                    if isinstance(node, ast.ImportFrom):
                        module = node.module or ''
                        if node.level:
                            module = resolve_name('.' * node.level + module, f'{CORE}.{folder}')
                        names = {module, *(f'{module}.{alias.name}' for alias in node.names)}
                        if names & moved or module.startswith(CORE + '_lab'):
                            violations.append(f'{path.name}:{node.lineno}: {module}')
                    elif isinstance(node, ast.Import):
                        for alias in node.names:
                            if alias.name in moved or alias.name.startswith(CORE + '_lab'):
                                violations.append(f'{path.name}:{node.lineno}: {alias.name}')
                    elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in lab_models:
                        violations.append(f'{path.name}:{node.lineno}: {node.value}')
        self.assertFalse(violations, '\n'.join(violations))

    def test_the_product_runtime_does_not_import_development_workers(self):
        forbidden = {'i2_worker', 'i3_worker', 'i4a_worker', 'i7_worker', 'sample_pos', 'synthetic_provider', 'release_control'}
        violations = []
        for path in (ROOT.parent / 'smb_runtime').glob('*.py'):
            for line, name in imports(ast.parse(path.read_text(encoding='utf-8'))):
                module = name.split('.', 1)[0]
                if name.startswith('dev.smb_os') or module in forbidden or module.startswith(('prepare_', 'verify_', 'mock_')):
                    violations.append(f'{path.name}:{line}: {name}')
        self.assertFalse(violations, '\n'.join(violations))
