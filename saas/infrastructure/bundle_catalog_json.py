"""Reads the bundle catalog and customer package files from JSON, so what is sold can change without code changes."""

import json
from pathlib import Path

from saas.domain.errors import InvalidBundleError, InvalidPackageSpecError
from saas.domain.package import BundleCatalog, BundleSpec, PackageSpec

_LISTS = ('modules', 'tool_packs', 'connectors', 'workflows', 'requires', 'setup', 'checks')
_KEYS = {'id', 'title', 'required', *_LISTS}


class JsonBundleCatalogReader:
    """Implements BundleCatalogPort. File shape:

    {"bundles": [{"id": "pos.toss_sales", "title": "...", "modules": ["agentic_smb_pos_sales"], "tool_packs": ["pos.sales"],
                  "connectors": [], "workflows": [], "requires": ["sales.orders"], "setup": ["warehouse"],
                  "checks": ["connection_registered"], "required": false}]}

    Only `id` and `title` are needed. An item the reader does not know is an error, so a misspelled key cannot be ignored."""

    def __init__(self, path: Path):
        self._path = Path(path)

    def load(self) -> BundleCatalog:
        data = json.loads(self._path.read_text(encoding='utf-8'))
        if not isinstance(data, dict) or set(data) != {'bundles'} or not isinstance(data['bundles'], list):
            raise InvalidBundleError(f'{self._path.name} must be an object with one list named bundles')
        return BundleCatalog(tuple(self._bundle(item) for item in data['bundles']))

    @staticmethod
    def _bundle(item: object) -> BundleSpec:
        if not isinstance(item, dict) or set(item) - _KEYS or not {'id', 'title'} <= set(item):
            raise InvalidBundleError(f'a bundle needs id and title and may only hold {sorted(_KEYS)}: {item!r}')
        lists = {}
        for name in _LISTS:
            value = item.get(name, [])
            if not isinstance(value, list):
                raise InvalidBundleError(f'bundle {item["id"]}: {name} is a list')
            lists[name] = tuple(value)
        return BundleSpec(item['id'], item['title'], required=item.get('required', False), **lists)


def write_package_spec(path: Path, spec: PackageSpec) -> None:
    """Write a package as a JSON file a person can read and edit. A file that exists is never replaced."""
    path = Path(path)
    text = json.dumps(spec.as_record(), ensure_ascii=False, indent=2) + '\n'
    try:
        with path.open('x', encoding='utf-8', newline='\n') as handle:
            handle.write(text)
    except FileExistsError:
        raise ValueError(f'{path.name} already exists; a draft never replaces a file') from None
    except OSError as error:
        raise ValueError(f'{path.name} cannot be written: {error.strerror or error}') from error


def read_package_spec(path: Path) -> PackageSpec:
    """One customer package from a JSON file written by a person."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except OSError as error:
        raise InvalidPackageSpecError(f'{path.name} cannot be read: {error.strerror or error}') from error
    except (ValueError, RecursionError) as error:  # not UTF-8 text, not JSON, or nested deeper than the parser follows
        raise InvalidPackageSpecError(f'{path.name} is not JSON in UTF-8: {error}') from error
    return PackageSpec.from_record(data)
