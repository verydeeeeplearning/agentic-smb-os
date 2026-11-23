"""Dependency rule: inner layers import only the standard library and layers inside them."""

import ast
from importlib.util import resolve_name
import sys
import unittest
from pathlib import Path

SAAS = Path(__file__).resolve().parents[2]
ODOO_SCRIPTS = SAAS / 'infrastructure' / 'odoo_scripts'
ALLOWED = {
    'domain': {'saas.domain'},
    'application': {'saas.domain', 'saas.application'},
}


def imported_modules(path):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    package = '.'.join(('saas', *path.relative_to(SAAS).parent.parts))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            name = ('.' * node.level) + (node.module or '')
            base = resolve_name(name, package)
            if not node.module or base == 'saas.infrastructure':
                yield from (base + '.' + alias.name for alias in node.names)
            else:
                yield base


def layer_files(layer):
    return sorted(path for path in (SAAS / layer).rglob('*.py') if not path.is_relative_to(ODOO_SCRIPTS))


class DependencyRuleTest(unittest.TestCase):
    def assert_layer_is_clean(self, layer):
        files = layer_files(layer)
        self.assertTrue(files, f'{layer} has no modules to check')
        for path in files:
            for module in imported_modules(path):
                top = module.split('.')[0]
                if top in sys.stdlib_module_names or top == '__future__':
                    continue
                self.assertTrue(any(module == ok or module.startswith(ok + '.') for ok in ALLOWED[layer]),
                                f'{path.relative_to(SAAS)} imports {module}')

    def test_domain_imports_only_the_standard_library_and_itself(self):
        self.assert_layer_is_clean('domain')

    def test_application_imports_only_domain_and_itself(self):
        self.assert_layer_is_clean('application')


class CompositionRootTest(unittest.TestCase):
    """Adapters are chosen in one place. Everything else in infrastructure sees use cases only through ports and DTOs."""

    INFRASTRUCTURE = SAAS / 'infrastructure'
    ADAPTER_MAY_IMPORT = {'saas.application.errors', 'saas.application.dtos', 'saas.application.ports'}
    # The change of the key of the encrypted store reads and writes the very file format of that store, so it shares its constants and
    # helpers instead of copying them. No other adapter may import the store.
    SHARES_AN_ADAPTER = {
        'secret_rekey': {'encrypted_secret_store'},
        'delivery_console.server': {'delivery_console.pages', 'delivery_console.routes', 'delivery_console.use_cases'},
        'delivery_console.routes': {'delivery_console.pages'},
    }

    def module_name(self, path):
        return '.'.join(path.relative_to(self.INFRASTRUCTURE).with_suffix('').parts)

    def application_imports(self, path):
        return {module for module in imported_modules(path) if module.startswith('saas.application')}

    def test_adapters_import_only_errors_dtos_and_ports_from_the_application_layer(self):
        for path in layer_files('infrastructure'):
            if path.name in ('composition.py', 'cli.py', '__init__.py'):
                continue
            with self.subTest(module=path.name):
                self.assertLessEqual(self.application_imports(path), self.ADAPTER_MAY_IMPORT)

    def test_only_the_composition_root_imports_the_adapters(self):
        adapters = {self.module_name(path) for path in layer_files('infrastructure') if path.name != '__init__'} - {'composition', 'cli'}
        for path in layer_files('infrastructure') + layer_files('application') + layer_files('domain'):
            if path.name in ('composition.py', '__init__.py'):
                continue
            used = {module.removeprefix('saas.infrastructure.') for module in imported_modules(path)
                    if module.startswith('saas.infrastructure.')}
            with self.subTest(module=str(path.relative_to(SAAS))):
                if path.is_relative_to(self.INFRASTRUCTURE):
                    allowed = {'composition', 'postgres_errors', 'postgres_support'} | self.SHARES_AN_ADAPTER.get(self.module_name(path), set())
                    self.assertLessEqual(used, allowed)  # cli uses composition; the PostgreSQL adapters share two helpers; SHARES_AN_ADAPTER names the one other import
                else:
                    self.assertEqual(used & adapters, set())

    def test_odoo_shell_scripts_do_not_import_the_control_plane(self):
        for path in sorted(ODOO_SCRIPTS.rglob('*.py')):
            with self.subTest(module=path.name):
                self.assertFalse(any(name == 'saas' or name.startswith('saas.') for name in imported_modules(path)))


if __name__ == '__main__':
    unittest.main()
