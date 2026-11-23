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


def render_tool_pack_catalog(addon_dirs, target: Path, *, check: bool) -> dict:
    packs = []
    for folder in addon_dirs:
        for path in sorted(Path(folder).glob('*/tool_packs/*.json')):
            try:
                record = json.loads(path.read_text(encoding='utf-8-sig'))
                pack = ToolPackSpec(record['pack_id'], frozenset(record['requires_modules']), record.get('always_on', False))
            except (OSError, KeyError, TypeError, ValueError) as error:
                raise ValueError(f'could not read tool pack declaration {path}') from error
            if path.stem != pack.pack_id:
                raise ValueError(f'{path} declares a different tool pack id')
            packs.append(pack)
    catalog = ToolPackCatalog(tuple(sorted(packs, key=lambda pack: pack.pack_id)))
    rows = [{'pack_id': pack.pack_id, 'requires_modules': sorted(pack.requires_modules), 'always_on': pack.always_on}
            for pack in catalog.packs]
    data = (json.dumps({'packs': rows}, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    current = target.read_bytes() if target.exists() else None
    if not check and current != data:
        target.write_bytes(data)
    return {'file': str(target), 'packs': len(rows), 'matches': not check or current == data}
