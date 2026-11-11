"""Reads the folder of a customer module without importing or running anything in it.

Implements CustomModuleReaderPort. The manifest is read as a literal, the tests and the code are read as syntax, and the files
are only listed: a module that is not yet trusted must not run during the check that decides whether it is."""

import ast
import io
import os
import re
import tokenize
from collections.abc import Iterator
from pathlib import Path

from saas.application.errors import CustomModuleUnreadableError
from saas.domain.custom_module import CustomModuleFacts, ProcessEffect

__all__ = ['CustomModuleFolderReader', 'CustomModuleUnreadableError']

_DRIVE = re.compile(r'[A-Za-z]:')
_BASE = ('base',)  # Odoo gives a module without dependencies the dependency base
_DYNAMIC_NAMES = {'exec', 'eval', 'compile', '__import__'}
_DYNAMIC_ROOTS = {'importlib', 'ctypes', 'subprocess'}
_MUTATING_BUILTINS = {'setattr', 'delattr'}
_PROCESS_CALLS = {'sys.path.append', 'sys.path.insert', 'sys.path.extend', 'sys.setrecursionlimit', 'sys.setswitchinterval', 'os.putenv',
                  'os.unsetenv', 'os.chdir', 'os.umask', 'os.environ.update', 'os.environ.setdefault', 'warnings.filterwarnings',
                  'warnings.simplefilter', 'socket.setdefaulttimeout', 'locale.setlocale', 'signal.signal', 'atexit.register',
                  'logging.basicConfig', 'logging.disable', 'importlib.reload', 'monkey.patch_all', 'gevent.monkey.patch_all'}
_LATE_EXEMPT_ROOTS = {'request'}  # what a request object holds belongs to the request
_NAMESPACE_ACCESSORS = {'vars', 'globals', 'locals'}  # `vars(module)['name'] = value` changes a module without an assignment target
_LOGGER_METHODS = {'setLevel', 'addHandler', 'removeHandler', 'addFilter', 'removeFilter'}
_CONTAINER_METHODS = {'append', 'extend', 'insert', 'update', 'add', 'setdefault', 'pop', 'remove', 'discard', 'clear'}
_COLLECTIONS = (list, tuple, set)
_ASSIGNING = (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Delete)
_SKIPPED_PARTS = frozenset({'tests', 'static', '__pycache__'})
_SNIPPET_WIDTH = 80


def _unreadable(folder: Path, reason: str) -> CustomModuleUnreadableError:
    return CustomModuleUnreadableError(f'{folder.name}: {reason}')


def _texts(value: object) -> bool:
    return isinstance(value, (list, tuple)) and all(isinstance(item, str) for item in value)


def _manifest(folder: Path) -> dict:
    try:
        data = ast.literal_eval((folder / '__manifest__.py').read_text(encoding='utf-8'))
    except (OSError, ValueError, SyntaxError, RecursionError) as error:  # UnicodeDecodeError is a ValueError
        raise _unreadable(folder, 'the manifest __manifest__.py cannot be read as a literal') from error
    if not isinstance(data, dict):
        raise _unreadable(folder, 'the manifest is not a dictionary')
    if data.get('depends') is not None and not _texts(data['depends']):
        raise _unreadable(folder, 'depends is not a list of module names')
    for key in ('data', 'demo'):
        if data.get(key) is not None and not _texts(data[key]):
            raise _unreadable(folder, f'{key} is not a list of file names')
    if data.get('assets') is not None and (not isinstance(data['assets'], dict) or not all(
            isinstance(items, _COLLECTIONS) for items in data['assets'].values())):  # Odoo modules write a bundle as a list or a set
        raise _unreadable(folder, 'assets is not a dictionary of lists')
    return data


def _leaves_the_folder(entry: str) -> bool:
    text = entry.replace('\\', '/')
    return text.startswith('/') or _DRIVE.match(text) is not None or '..' in text.split('/')


def _manifest_escapes(data: dict) -> list[str]:
    found = [f'{key}: {entry}' for key in ('data', 'demo') for entry in data.get(key) or () if _leaves_the_folder(entry)]
    for items in (data.get('assets') or {}).values():
        ordered = sorted(items, key=repr) if isinstance(items, set) else items  # a set has no order of its own
        found.extend(f'assets: {item}' for item in ordered if isinstance(item, str) and _leaves_the_folder(item))
    return found


def _file_escapes(folder: Path) -> list[str]:
    """Links (symbolic links, junctions) whose target is outside the folder. A link that stays inside is not one."""
    root = Path(os.path.realpath(folder))
    found = []
    for current, directories, files in os.walk(folder, followlinks=False):
        directories[:] = [name for name in directories if name != '__pycache__']
        for name in (*directories, *files):
            path = Path(current) / name
            target = Path(os.path.realpath(path))
            if not target.is_relative_to(root):
                found.append(path.relative_to(folder).as_posix())
    return found


def _imported(init: Path) -> set[str]:
    """The modules the tests package imports; Odoo runs a test file only when the package imports it."""
    try:
        tree = ast.parse(init.read_text(encoding='utf-8'))
    except (OSError, SyntaxError, ValueError, RecursionError):
        return set()
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 1:
            names.update([node.module] if node.module else [alias.name for alias in node.names])
        elif isinstance(node, ast.Import):
            names.update(alias.name.split('.')[0] for alias in node.names)
    return names


def _test_cases(folder: Path) -> int:
    tests = folder / 'tests'
    if not tests.is_dir():
        return 0
    imported, total = _imported(tests / '__init__.py'), 0
    for path in sorted(tests.glob('test_*.py')):
        if path.stem not in imported:
            continue
        try:
            tree = ast.parse(path.read_text(encoding='utf-8'))
        except (OSError, SyntaxError, ValueError, RecursionError):
            continue
        total += sum(1 for node in ast.walk(tree) if isinstance(node, ast.ClassDef) and node.bases  # a test case has a base class
                     for item in node.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith('test'))
    return total


def _imported_names(tree: ast.AST) -> set[str]:
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update((alias.asname or alias.name.split('.')[0]) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update((alias.asname or alias.name) for alias in node.names)
    return names


def _root(node: ast.AST) -> str | None:
    """The name an attribute, item or call chain starts from: `a` in `a.b[c].d(e)`."""
    while isinstance(node, (ast.Attribute, ast.Subscript, ast.Call)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node.id if isinstance(node, ast.Name) else None


def _import_time(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    """The statements Python runs when it imports the file: everything that is reached without entering a function body."""
    for statement in body:
        yield statement
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for field in ('body', 'orelse', 'finalbody'):
            yield from _import_time(getattr(statement, field, None) or [])
        for handler in getattr(statement, 'handlers', None) or []:
            yield from _import_time(handler.body)


def _changes_process(call: ast.Call, imported: set[str]) -> bool:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id in _MUTATING_BUILTINS
    if not isinstance(func, ast.Attribute):
        return False
    if ast.unparse(func) in _PROCESS_CALLS or func.attr in _LOGGER_METHODS:
        return True
    return func.attr in _CONTAINER_METHODS and _root(func.value) in imported


def _targets(node: ast.AST) -> list[ast.expr]:
    if isinstance(node, (ast.Assign, ast.Delete)):
        parts = node.targets
    elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
        parts = [node.target]
    else:
        return []
    return [part for target in parts for part in (target.elts if isinstance(target, (ast.Tuple, ast.List)) else [target])]


def _patched(node: ast.AST, roots: set[str]) -> list[ast.expr]:
    """The targets of an assignment or deletion that are an attribute or an item of something that starts from one of `roots`."""
    return [target for target in _targets(node) if isinstance(target, (ast.Attribute, ast.Subscript)) and _root(target) in roots]


def _builds_code(call: ast.Call) -> bool:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id in _DYNAMIC_NAMES
    return _root(func) in _DYNAMIC_ROOTS or ast.unparse(func) == 'os.system'


def _snippet(node: ast.AST) -> str:
    return ast.unparse(node)[:_SNIPPET_WIDTH]


def _file_effects(source: bytes) -> list[tuple[int, str, str]]:
    """(line, rule, code) for what the file does to the process. The bytes are decoded the way Python decodes a source file (UTF-8,
    or the encoding the file declares). Raises SyntaxError, ValueError or RecursionError when the file does not parse."""
    encoding, _lines = tokenize.detect_encoding(io.BytesIO(source).readline)
    tree = ast.parse(source.decode(encoding))  # parsing the bytes would not check the bytes of a comment, and Python's import does
    imported, found, early_lines = _imported_names(tree), [], set()
    late_roots = (imported - _LATE_EXEMPT_ROOTS) | _NAMESPACE_ACCESSORS
    for statement in _import_time(tree.body):
        for target in _patched(statement, imported):
            found.append((statement.lineno, 'patch_assign', ast.unparse(target)))
            early_lines.add(statement.lineno)
        if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call) and _changes_process(statement.value, imported):
            found.append((statement.lineno, 'patch_call', _snippet(statement.value)))
            early_lines.add(statement.lineno)
    for node in ast.walk(tree):
        if isinstance(node, _ASSIGNING) and node.lineno not in early_lines:
            found.extend((node.lineno, 'patch_assign_late', ast.unparse(target)) for target in _patched(node, late_roots))
        elif isinstance(node, ast.Call):
            name = node.func.id if isinstance(node.func, ast.Name) else None
            if name in _MUTATING_BUILTINS and node.args and _root(node.args[0]) in imported and node.lineno not in early_lines:
                found.append((node.lineno, 'patch_call_late', _snippet(node)))
            if _builds_code(node):
                found.append((node.lineno, 'dynamic_code', _snippet(node)))
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or '']
            found.extend((node.lineno, 'dynamic_code', f'import {name}') for name in names if name.split('.')[0] in _DYNAMIC_ROOTS)
    return sorted(found)


def _process_effects(folder: Path, data: dict) -> tuple[ProcessEffect, ...]:
    """What the code of the module does to the process, file by file in the order of their paths. The tests and the static files are
    not read: the tests run when someone asks for them, and static files are not code."""
    effects = []
    if data.get('post_load'):
        effects.append(ProcessEffect('process_hook', f"__manifest__.py post_load: {data['post_load']}"))
    for path in sorted(folder.rglob('*.py')):
        relative = path.relative_to(folder)
        if relative.parts == ('__manifest__.py',) or not _SKIPPED_PARTS.isdisjoint(relative.parts):
            continue
        where = relative.as_posix()
        try:
            found = _file_effects(path.read_bytes())
        except (OSError, SyntaxError, ValueError, RecursionError):  # a file that cannot be read as code is reported, not skipped
            effects.append(ProcessEffect('unreadable_code', where))
            continue
        effects.extend(ProcessEffect(rule, f'{where}:{line} {code}') for line, rule, code in found)
    return tuple(effects)


class CustomModuleFolderReader:
    def read(self, folder: Path) -> CustomModuleFacts:
        folder = Path(os.path.abspath(folder))  # `.` and `..` have no name of their own; a link keeps the name it is given
        if not folder.is_dir():
            raise _unreadable(folder, 'it is not a folder')
        data = _manifest(folder)
        return CustomModuleFacts(
            folder=folder.name, name=folder.name,  # Odoo names a module after its folder
            depends=tuple(data.get('depends') or _BASE), installable=bool(data.get('installable', True)),
            escaping_paths=(*_manifest_escapes(data), *_file_escapes(folder)), test_cases=_test_cases(folder),
            process_effects=_process_effects(folder, data))
