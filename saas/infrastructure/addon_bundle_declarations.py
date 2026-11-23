"""Read addon bundle declarations from configured addon directories."""

import json
from dataclasses import replace
from pathlib import Path

from saas.domain.bundle_declaration import BundleDeclaration
from saas.domain.errors import DomainError, InvalidBundleError


class AddonBundleDeclarationReader:
    def __init__(self, folders):
        self._folders = tuple(Path(folder) for folder in folders)

    def load(self):
        entries, sources = {}, {}
        for folder in self._folders:
            for path in sorted(folder.glob('*/bundles/*.json')):
                try:
                    entry = BundleDeclaration.from_record(json.loads(path.read_text(encoding='utf-8-sig')), filename=path.stem)
                except (OSError, ValueError, DomainError) as error:
                    raise InvalidBundleError(f'{path}: {error}') from error
                name = entry.bundle_id
                if name in entries:
                    raise InvalidBundleError(f'bundle {name} is declared twice: {sources[name]} and {path}')
                entries[name], sources[name] = replace(entry, declared_by=path.parents[1].name), path
        return entries
