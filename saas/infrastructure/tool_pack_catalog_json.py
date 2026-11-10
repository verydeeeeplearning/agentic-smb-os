"""Reads the tool pack catalog from a JSON file, so the packs a deployment offers can change without code changes."""

import json
from pathlib import Path

from saas.domain.tool_pack import ToolPackCatalog, ToolPackSpec


class JsonToolPackCatalogReader:
    """Implements ToolPackCatalogPort. File shape: {"packs": [{"pack_id": "sales.settlement", "requires_modules": ["agentic_smb"], "always_on": false}]}.

    The Odoo modules declare the same facts in their own tool_packs/*.json files; a test compares the two."""

    def __init__(self, path: Path):
        self._path = Path(path)

    def load(self) -> ToolPackCatalog:
        data = json.loads(self._path.read_text(encoding='utf-8'))
        return ToolPackCatalog(tuple(ToolPackSpec(item['pack_id'], frozenset(item['requires_modules']), item.get('always_on', False))
                                     for item in data['packs']))
