"""Reads Odoo `__manifest__.py` files from addon folders without importing or running them."""

import ast
from collections.abc import Mapping, Sequence
from pathlib import Path

from saas.domain.plan import ROOT_MODULE, ModuleManifest


def _parse(path: Path) -> ModuleManifest:
    try:
        data = ast.literal_eval(path.read_text(encoding='utf-8'))
    except (ValueError, SyntaxError) as error:
        raise ValueError(f'cannot read manifest {path}: {error}') from error
    name = path.parent.name
    # Odoo (odoo/modules/module.py) gives every module but `base` the dependency `base` when its manifest names none.
    # Without this a module such as base_report_wkhtmltox, which installs itself, would be missing from every computed set.
    depends = () if name == ROOT_MODULE else tuple(data.get('depends') or (ROOT_MODULE,))
    auto_install = data.get('auto_install')
    if auto_install is True:
        triggers = frozenset(depends)
    elif auto_install:
        triggers = frozenset(auto_install)
    else:
        triggers = None
    return ModuleManifest(
        name=name, depends=depends, installable=bool(data.get('installable', True)),
        application=bool(data.get('application', False)), auto_install_on=triggers,
        countries=frozenset(data.get('countries', ())),
    )


class OdooManifestReader:
    """Implements ManifestReaderPort. When a module exists in several folders, the first folder wins, as in Odoo."""

    def __init__(self, addon_paths: Sequence[Path]):
        self._paths = tuple(Path(p) for p in addon_paths)
        self._cache: dict[str, ModuleManifest] | None = None

    def read_all(self) -> Mapping[str, ModuleManifest]:
        if self._cache is None:
            found: dict[str, ModuleManifest] = {}
            for folder in self._paths:
                for manifest_path in sorted(folder.glob('*/__manifest__.py')):
                    found.setdefault(manifest_path.parent.name, _parse(manifest_path))
            self._cache = found
        return self._cache
