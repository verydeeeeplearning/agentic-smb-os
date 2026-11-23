"""Inspect committed addon changes without changing the checkout."""

import ast
import re
import subprocess
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from saas.domain.module_version import ModuleChange


def _class_assignments(cls):
    for statement in cls.body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name):
                    yield target.id, statement.value
        elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name) and statement.value:
            yield statement.target.id, statement.value


def _literal(node, constants):
    if isinstance(node, ast.Name):
        return constants[node.id]
    return ast.literal_eval(node)


def _model_storage(source):
    tree = ast.parse(source)
    constants = {}
    for entry in tree.body:
        if not isinstance(entry, ast.Assign) or len(entry.targets) != 1:
            continue
        try:
            value = _literal(entry.value, constants)
        except (ValueError, SyntaxError, KeyError):
            continue
        target = entry.targets[0]
        if isinstance(target, ast.Name):
            constants[target.id] = value
        elif isinstance(target, ast.Tuple) and isinstance(value, (tuple, list)) and len(target.elts) == len(value):
            constants.update((item.id, field) for item, field in zip(target.elts, value, strict=True) if isinstance(item, ast.Name))
    models = set()
    constraints = set()
    for declaration in tree.body:
        if not isinstance(declaration, ast.ClassDef):
            continue
        values = dict(_class_assignments(declaration))
        named = values.get('_name')
        owner = named or values.get('_inherit')
        if owner is None:
            continue
        try:
            names = _literal(owner, constants)
        except (ValueError, SyntaxError, KeyError):
            continue
        names = [names] if isinstance(names, str) else names
        if not isinstance(names, (list, tuple)) or not all(isinstance(name, str) for name in names):
            continue
        if any(ast.unparse(base).endswith('TransientModel') for base in declaration.bases):
            continue
        if named:
            models.update((name, '', 'model') for name in names)
        for field, value in values.items():
            if not isinstance(value, ast.Call):
                continue
            func = ast.unparse(value.func)
            if func in ('models.Constraint', 'models.Index', 'models.UniqueIndex'):
                constraints.update((name, field, ast.dump(value, include_attributes=False)) for name in names)
                continue
            if func == 'BigEpoch':
                field_type = 'BigEpoch'
            elif func.startswith('fields.'):
                field_type = func.removeprefix('fields.')
            else:
                continue
            options = {argument.arg: argument.value for argument in value.keywords}
            store = options.get('store')
            explicitly_stored = isinstance(store, ast.Constant) and store.value is True
            explicitly_not_stored = isinstance(store, ast.Constant) and store.value is False
            if explicitly_not_stored or field_type == 'One2many' or (
                    not explicitly_stored and ('compute' in options or 'related' in options)):
                continue
            models.update((name, field, field_type) for name in names)
    return frozenset(models), frozenset(constraints)


def _view_names(source):
    root = ElementTree.fromstring(source)
    return {item.attrib['id'] for item in root.iter() if item.get('id') and
            (item.tag == 'template' or item.tag == 'record' and item.get('model') == 'ir.ui.view')}


class GitModuleChangeReader:
    def __init__(self, root: Path):
        self.root = root

    def _git(self, *args):
        try:
            result = subprocess.run(['git', *args], cwd=self.root, capture_output=True, check=False)
        except OSError as error:
            raise ValueError('Git is required to compare addon revisions.') from error
        if result.returncode:
            raise ValueError(result.stderr.decode('utf-8', errors='replace').strip() or 'Git could not read the requested revision.')
        return result.stdout.decode('utf-8-sig')

    def _commit(self, ref):
        if not isinstance(ref, str) or not ref or ref.startswith('-') or not ref.isprintable():
            raise ValueError('Invalid Git revision.')
        return self._git('rev-parse', '--verify', '--end-of-options', ref + '^{commit}').strip()

    def _paths(self, ref):
        listing = self._git('ls-tree', '-r', '-z', '--name-only', ref, '--', 'custom_addons/')
        return {path for path in listing.split('\0') if path}

    @staticmethod
    def _module(path):
        parts = PurePosixPath(path).parts
        return parts[1] if len(parts) >= 3 and parts[0] == 'custom_addons' and re.fullmatch(r'agentic_smb(?:_[a-z0-9_]+)?', parts[1]) else None

    def _changed_paths(self, base, head):
        listing = self._git('diff', '--name-status', '-z', '-M', base, head, '--', 'custom_addons/')
        words = iter(listing.rstrip('\0').split('\0')) if listing else iter(())
        for status in words:
            yield next(words)
            if status.startswith(('R', 'C')):
                yield next(words)

    def _snapshot(self, commit, files, manifest):
        errors = []
        storage = set()
        constraints = set()
        views = set()
        version = None
        if manifest not in files:
            return version, frozenset(storage), errors, views, constraints
        try:
            value = ast.literal_eval(self._git('show', f'{commit}:{manifest}'))
            version = value.get('version', '') if isinstance(value, dict) else ''
            if not isinstance(version, str):
                version = ''
        except (SyntaxError, ValueError):
            errors.append(manifest)
        prefix = manifest.rsplit('/', 1)[0] + '/'
        for path in sorted(files):
            try:
                if path.startswith(prefix + 'models/') and path.endswith('.py'):
                    fields, checks = _model_storage(self._git('show', f'{commit}:{path}'))
                    storage.update(fields)
                    constraints.update(checks)
                elif path.startswith((prefix + 'views/', prefix + 'data/')) and path.endswith('.xml'):
                    views.update(_view_names(self._git('show', f'{commit}:{path}')))
            except (SyntaxError, ValueError, ElementTree.ParseError):
                errors.append(path)
        return version, frozenset(storage), errors, views, constraints

    def read(self, base, head='HEAD'):
        before, after = self._commit(base), self._commit(head)
        old_files, new_files = self._paths(before), self._paths(after)
        changed = {}
        for path in self._changed_paths(before, after):
            module = self._module(path)
            if module:
                changed.setdefault(module, set()).add(path)
        rows = []
        for module, paths in sorted(changed.items()):
            prefix = f'custom_addons/{module}/'
            manifest = prefix + '__manifest__.py'
            if manifest not in old_files and manifest not in new_files:
                continue
            previous, old_storage, old_errors, old_views, old_checks = self._snapshot(before, old_files, manifest)
            current, new_storage, new_errors, views, checks = self._snapshot(after, new_files, manifest)
            migrations = tuple(sorted(path for path in new_files if path.startswith(prefix + 'migrations/')))
            rows.append(ModuleChange(module, previous, current, tuple(sorted(paths)), old_storage, new_storage,
                                     migrations, tuple(sorted(set(old_errors + new_errors))), tuple(sorted(views - old_views)),
                                     checks != old_checks))
        return before, after, tuple(rows)
