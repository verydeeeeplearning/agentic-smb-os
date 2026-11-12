"""Dependency rule: inner layers import only the standard library and layers inside them."""

import ast
import sys
import unittest
from pathlib import Path

SAAS = Path(__file__).resolve().parents[2]
ALLOWED = {
    'domain': {'saas.domain'},
    'application': {'saas.domain', 'saas.application'},
}


def imported_modules(path):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            yield ('.' * node.level) + (node.module or '')


class DependencyRuleTest(unittest.TestCase):
    def assert_layer_is_clean(self, layer):
        files = sorted((SAAS / layer).glob('*.py'))
        self.assertTrue(files, f'{layer} has no modules to check')
        for path in files:
            for module in imported_modules(path):
                if module.startswith('.'):
                    continue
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
    SHARES_AN_ADAPTER = {'secret_rekey.py': {'encrypted_secret_store'}}

    def application_imports(self, path):
        return {module for module in imported_modules(path) if module.startswith('saas.application')}

    def test_adapters_import_only_errors_dtos_and_ports_from_the_application_layer(self):
        for path in sorted(self.INFRASTRUCTURE.glob('*.py')):
            if path.name in ('composition.py', 'cli.py', '__init__.py'):
                continue
            with self.subTest(module=path.name):
                self.assertLessEqual(self.application_imports(path), self.ADAPTER_MAY_IMPORT)

    def test_only_the_composition_root_imports_the_adapters(self):
        adapters = {path.stem for path in self.INFRASTRUCTURE.glob('*.py')} - {'composition', 'cli', '__init__'}
        for path in sorted(self.INFRASTRUCTURE.glob('*.py')) + sorted((SAAS / 'application').glob('*.py')) + sorted((SAAS / 'domain').glob('*.py')):
            if path.name in ('composition.py', '__init__.py'):
                continue
            used = {module.rsplit('.', 1)[-1] for module in imported_modules(path) if module.startswith('saas.infrastructure.')}
            with self.subTest(module=str(path.relative_to(SAAS))):
                if path.parent.name == 'infrastructure':
                    allowed = {'composition', 'postgres_errors', 'postgres_support'} | self.SHARES_AN_ADAPTER.get(path.name, set())
                    self.assertLessEqual(used, allowed)  # cli uses composition; the PostgreSQL adapters share two helpers; SHARES_AN_ADAPTER names the one other import
                else:
                    self.assertEqual(used & adapters, set())


if __name__ == '__main__':
    unittest.main()
