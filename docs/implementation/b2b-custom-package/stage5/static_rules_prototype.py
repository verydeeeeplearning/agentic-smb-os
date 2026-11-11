"""Prototype of the static rules that could join `custom-module-check` (task 5.2, item d). It changes nothing in the repository.

It reads the Python files of a module with `ast` (nothing is imported or run) and reports where the module does at IMPORT
time something that reaches beyond its own registry:
  patch_assign    an assignment or deletion whose target is an attribute or an item of an imported name
                  (`odoo.tools.float_round = f`, `sys.modules['x'] = m`, `os.environ['A'] = 'b'`, `ImportedClass.method = f`)
  patch_call      a call used as a statement at import time that changes state of the process: `setattr` / `delattr`; the calls
                  in PROCESS_CALLS (`warnings.filterwarnings`, `socket.setdefaulttimeout`, `atexit.register`, ...); the methods
                  in LOGGER_METHODS on any receiver (`_logger.setLevel(10)`); and a method that changes a container
                  (`append`, `update`, ...) when the container is an imported name (`sys.path.append(p)`,
                  `odoo.http._dispatchers.update(d)`, `SHARED_PARAMS.append('x')`)
  patch_call_late    `setattr` / `delattr` on an imported name anywhere in the file (the same hiding place)
  patch_assign_late  the same assignment inside a function body, where a function that runs at import time (or at registry set-up)
                  can hide it; the name `request` is left out because `request.session[...] = value` is ordinary
  dynamic_code    `exec`, `eval`, `compile`, `__import__`, `importlib`, `ctypes`, `subprocess`, `os.system`: code that the
                  rules above cannot follow, wherever it stands in the file
  process_hook    the manifest key `post_load` (a function the server calls once, when the module is imported)
  foreign_import  `odoo.addons.<other module>` imported by a module that does not depend on it, directly or through another module
  registry_hook   a model method `_register_hook` (it runs at each registry set-up; shown for information, not as a violation)
"Import time" is every statement that is reached without entering the body of a function: the module body, the branches of
`if` / `try` / `with` / `for` / `while`, and class bodies.

Usage: .venv-smb-agent/Scripts/python.exe docs/implementation/b2b-custom-package/stage5/static_rules_prototype.py [folder ...]
Without folders it scans three sets and prints, for each, how many modules each rule flags.
"""

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
DYNAMIC_NAMES = {'exec', 'eval', 'compile', '__import__'}
DYNAMIC_ROOTS = {'importlib', 'ctypes', 'subprocess'}
MUTATING_BUILTINS = {'setattr', 'delattr'}
PROCESS_CALLS = {'sys.path.append', 'sys.path.insert', 'sys.path.extend', 'sys.setrecursionlimit', 'sys.setswitchinterval', 'os.putenv', 'os.unsetenv',
                 'os.chdir', 'os.umask', 'os.environ.update', 'os.environ.setdefault', 'warnings.filterwarnings', 'warnings.simplefilter',
                 'socket.setdefaulttimeout', 'locale.setlocale', 'signal.signal', 'atexit.register', 'logging.basicConfig', 'logging.disable',
                 'importlib.reload', 'monkey.patch_all', 'gevent.monkey.patch_all'}
LATE_EXEMPT_ROOTS = {'request'}
NAMESPACE_ACCESSORS = {'vars', 'globals', 'locals'}  # `vars(module)['name'] = value` changes a module without naming an assignment target
LOGGER_METHODS = {'setLevel', 'addHandler', 'removeHandler', 'addFilter', 'removeFilter'}
CONTAINER_METHODS = {'append', 'extend', 'insert', 'update', 'add', 'setdefault', 'pop', 'remove', 'discard', 'clear'}


def _imported_names(tree):
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update((alias.asname or alias.name.split('.')[0]) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update((alias.asname or alias.name) for alias in node.names)
    return names


def _root(node):
    while isinstance(node, (ast.Attribute, ast.Subscript, ast.Call)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node.id if isinstance(node, ast.Name) else None


def _import_time(body):
    """Statements reached without entering a function body, in source order."""
    for statement in body:
        yield statement
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for field in ('body', 'orelse', 'finalbody'):
            yield from _import_time(getattr(statement, field, None) or [])
        for handler in getattr(statement, 'handlers', None) or []:
            yield from _import_time(handler.body)


def _changes_process(call, imported):
    func = call.func
    if isinstance(func, ast.Name):
        return func.id in MUTATING_BUILTINS
    if not isinstance(func, ast.Attribute):
        return False
    if ast.unparse(func) in PROCESS_CALLS or func.attr in LOGGER_METHODS:
        return True
    return func.attr in CONTAINER_METHODS and _root(func.value) in imported


def scan_file(path, allowed_addons=frozenset()):
    tree = ast.parse(path.read_text(encoding='utf-8', errors='replace'))
    imported, found = _imported_names(tree), []
    for statement in _import_time(tree.body):
        targets = []
        if isinstance(statement, ast.Assign):
            targets = statement.targets
        elif isinstance(statement, (ast.AugAssign, ast.AnnAssign)):
            targets = [statement.target]
        elif isinstance(statement, ast.Delete):
            targets = statement.targets
        for target in targets:
            for part in (target.elts if isinstance(target, (ast.Tuple, ast.List)) else [target]):
                if isinstance(part, (ast.Attribute, ast.Subscript)) and _root(part) in imported:
                    found.append(('patch_assign', statement.lineno, ast.unparse(part)))
        if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call) and _changes_process(statement.value, imported):
            found.append(('patch_call', statement.lineno, ast.unparse(statement.value)[:80]))
    early = {line for rule, line, _text in found if rule == 'patch_assign'}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Delete)) and node.lineno not in early:
            targets = node.targets if isinstance(node, (ast.Assign, ast.Delete)) else [node.target]
            for target in targets:
                if isinstance(target, (ast.Attribute, ast.Subscript)) and _root(target) in (imported - LATE_EXEMPT_ROOTS) | NAMESPACE_ACCESSORS:
                    found.append(('patch_assign_late', node.lineno, ast.unparse(target)))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = node.func.id if isinstance(node.func, ast.Name) else None
            if name in MUTATING_BUILTINS and node.args and _root(node.args[0]) in imported and node.lineno not in {line for rule, line, _text in found if rule == 'patch_call'}:
                found.append(('patch_call_late', node.lineno, ast.unparse(node)[:80]))
            if name in DYNAMIC_NAMES or (name is None and _root(node.func) in DYNAMIC_ROOTS) or ast.unparse(node.func) == 'os.system':
                found.append(('dynamic_code', node.lineno, ast.unparse(node)[:80]))
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or '']
            for name in names:
                parts = name.split('.')
                if parts[:2] == ['odoo', 'addons'] and len(parts) > 2 and parts[2] not in allowed_addons:
                    found.append(('foreign_import', node.lineno, name))
                if parts[0] in DYNAMIC_ROOTS:
                    found.append(('dynamic_code', node.lineno, f'import {name}'))
        elif isinstance(node, ast.FunctionDef) and node.name == '_register_hook':
            found.append(('registry_hook', node.lineno, node.name))
    return found


def _dependency_map():
    found = {}
    for base in (ROOT / 'odoo' / 'addons', ROOT / 'addons', ROOT / 'custom_addons', ROOT / 'dev' / 'smb_os' / 'addons', Path(__file__).parent / 'modules'):
        for manifest in sorted(base.glob('*/__manifest__.py')):
            try:
                found.setdefault(manifest.parent.name, tuple(ast.literal_eval(manifest.read_text(encoding='utf-8')).get('depends') or ['base']))
            except (ValueError, SyntaxError):
                found.setdefault(manifest.parent.name, ())
    return found


DEPENDENCIES = _dependency_map()


def _closure(name):
    """The module, what it depends on, and what those depend on: the modules whose code is in the process when this one is installed."""
    seen, todo = set(), [name]
    while todo:
        current = todo.pop()
        if current not in seen:
            seen.add(current)
            todo.extend(DEPENDENCIES.get(current, ()))
    return seen


def scan_module(folder, include_tests=False):
    manifest = ast.literal_eval((folder / '__manifest__.py').read_text(encoding='utf-8'))
    allowed = _closure(folder.name)
    found = []
    if manifest.get('post_load'):
        found.append(('process_hook', '__manifest__.py', 0, f"post_load: {manifest['post_load']}"))
    for path in sorted(folder.rglob('*.py')):
        relative = path.relative_to(folder)
        if path.name == '__manifest__.py' or (not include_tests and 'tests' in relative.parts) or 'static' in relative.parts:
            continue
        try:
            found.extend((rule, relative.as_posix(), line, text) for rule, line, text in scan_file(path, allowed_addons=allowed))
        except SyntaxError:
            found.append(('unreadable', relative.as_posix(), 0, 'syntax error'))
    return found


def summary(folders):
    per_rule, flagged, examples = {}, {}, {}
    for folder in folders:
        for rule, relative, line, text in scan_module(folder):
            per_rule[rule] = per_rule.get(rule, 0) + 1
            flagged.setdefault(rule, set()).add(folder.name)
            examples.setdefault(rule, []).append(f'{folder.name}/{relative}:{line} {text}')
    return {'modules': len(folders), 'findings_by_rule': dict(sorted(per_rule.items())),
            'modules_flagged_by_rule': {rule: len(items) for rule, items in sorted(flagged.items())},
            'modules_flagged_names': {rule: sorted(items)[:12] for rule, items in sorted(flagged.items())},
            'examples': {rule: items[:5] for rule, items in sorted(examples.items())}}


def main():
    if sys.argv[1:]:
        print(json.dumps(summary([Path(argument) for argument in sys.argv[1:]]), indent=2, ensure_ascii=False))
        return 0
    corpora = {
        'example customer modules': sorted((Path(__file__).parent / 'modules').glob('customer_*')),
        'product modules of this repository': sorted([*(ROOT / 'custom_addons').glob('agentic_*'), *(ROOT / 'dev' / 'smb_os' / 'addons').glob('agentic_*')]),
        'Odoo Community addons (ordinary module code)': sorted(path for path in (ROOT / 'addons').iterdir() if (path / '__manifest__.py').exists()),
    }
    print(json.dumps({name: summary(folders) for name, folders in corpora.items()}, indent=2, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
