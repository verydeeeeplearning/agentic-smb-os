"""Reads the plan catalog from a JSON file so plan names and app splits can change without code changes."""

import json
from pathlib import Path

from saas.domain.gateway_account import BuildLimits
from saas.domain.plan import PlanCatalog, PlanTier


class JsonPlanCatalogReader:
    """Implements PlanCatalogPort. File shape: {"plans": [{"name": "starter", "apps": ["sale", ...], "tool_packs": ["sales.settlement"]}, ...]}.

    `tool_packs` is optional. Like the apps, the packs of a plan are added to those of the plans before it."""

    def __init__(self, path: Path):
        self._path = Path(path)

    def load(self) -> PlanCatalog:
        data = json.loads(self._path.read_text(encoding='utf-8'))
        return PlanCatalog(tuple(PlanTier(item['name'], tuple(item['apps']), tuple(item.get('tool_packs', ())),
                                          BuildLimits.from_values(item.get('build_allowance_micro_usd'), item.get('build_cap_micro_usd')))
                                 for item in data['plans']))
