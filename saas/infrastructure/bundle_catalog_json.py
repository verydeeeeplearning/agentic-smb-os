"""Reads the bundle catalog and customer package files from JSON, so what is sold can change without code changes."""

import json
from pathlib import Path

from saas.domain.errors import InvalidBundleError, InvalidPackageSpecError
from saas.domain.package import BundleCatalog, BundleSpec, CrossCheck, PackageSpec

_LISTS = ('modules', 'tool_packs', 'connectors', 'workflows', 'requires', 'setup', 'checks')
_KEYS = {'id', 'title', 'required', *_LISTS}
_CROSS_KEYS = {'check', 'bundles'}


class JsonBundleCatalogReader:
    """Implements BundleCatalogPort. File shape:

    {"bundles": [{"id": "pos.toss_sales", "title": "...", "modules": ["agentic_smb_pos_sales"], "tool_packs": ["pos.sales"],
                  "connectors": [], "workflows": [], "requires": ["sales.orders"], "setup": ["warehouse"],
                  "checks": ["connection_registered"], "required": false}],
     "cross_checks": [{"check": "pos_replenishment_same_store", "bundles": ["pos.toss_sales", "inventory.replenishment"]}]}

    Only `id` and `title` are needed, and `cross_checks` may be left out. An item the reader does not know is an error, so a
    misspelled key cannot be ignored."""

    def __init__(self, path: Path):
        self._path = Path(path)

    def load(self) -> BundleCatalog:
        data = json.loads(self._path.read_text(encoding='utf-8'))
        if not isinstance(data, dict) or not {'bundles'} <= set(data) <= {'bundles', 'cross_checks'} or not isinstance(data['bundles'], list):
            raise InvalidBundleError(f'{self._path.name} must be an object with a list named bundles, and may have a list named cross_checks')
        links = data.get('cross_checks', [])
        if not isinstance(links, list):
            raise InvalidBundleError(f'{self._path.name}: cross_checks is a list')
        return BundleCatalog(tuple(self._bundle(item) for item in data['bundles']), tuple(self._cross_check(item) for item in links))

    @staticmethod
    def _cross_check(item: object) -> CrossCheck:
        if not isinstance(item, dict) or set(item) != _CROSS_KEYS or not isinstance(item['bundles'], list):
            raise InvalidBundleError(f'a check across bundles is an object with check and a list of bundles: {item!r}')
        return CrossCheck(item['check'], tuple(item['bundles']))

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
