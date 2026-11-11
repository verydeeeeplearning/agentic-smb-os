"""Reads the cells of a deployment from a JSON file, so a dedicated cell is added by writing a file and not by changing code."""

import json
from pathlib import Path

from saas.domain.cell import Cell, CellCatalog
from saas.domain.errors import InvalidCellError

_KEYS = {'name', 'title', 'odoo_config', 'odoo_url_template', 'code_version', 'custom_modules_allowed'}


class JsonCellCatalogReader:
    """Implements CellCatalogPort. File shape:

    {"cells": [{"name": "shared", "title": "...", "odoo_config": ".local/smb-os/odoo.conf",
                "odoo_url_template": "http://{tenant_id}.localhost:8069", "code_version": "main", "custom_modules_allowed": false}]}

    Every item is needed, and an item the reader does not know is an error, so a misspelled key cannot be ignored."""

    def __init__(self, path: Path):
        self._path = Path(path)

    def load(self) -> CellCatalog:
        try:
            data = json.loads(self._path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as error:
            raise InvalidCellError(f'{self._path.name} cannot be read as JSON') from error
        if not isinstance(data, dict) or set(data) != {'cells'} or not isinstance(data['cells'], list):
            raise InvalidCellError(f'{self._path.name} must be an object with one list named cells')
        return CellCatalog(tuple(self._cell(item) for item in data['cells']))

    @staticmethod
    def _cell(item: object) -> Cell:
        if not isinstance(item, dict) or set(item) != _KEYS:
            raise InvalidCellError(f'a cell holds exactly {sorted(_KEYS)}: {item!r}')
        return Cell(**item)
