"""Reads the providers from the registry entries the Odoo modules ship (``<addons>/<module>/providers/<id>.json``).

The customer database loads the same files when the module is loaded, so both sides know a provider by one entry: adding
a provider is adding a module with an entry, not a change here. The capability states of an entry stay with Odoo."""

import json
from collections.abc import Sequence
from pathlib import Path

from saas.domain.connector import ConnectorProvider, InvalidConnectorError


class AddonProviderCatalogReader:
    """Implements ProviderCatalogPort over one or more folders of Odoo addons."""

    def __init__(self, addon_dirs: Sequence[Path]):
        self._addon_dirs = tuple(Path(folder) for folder in addon_dirs)

    def load(self) -> dict[str, ConnectorProvider]:
        providers, sources = {}, {}
        for folder in self._addon_dirs:
            for path in sorted(folder.glob('*/providers/*.json')):
                provider = self._read(path)
                if provider.provider_id in providers:
                    raise InvalidConnectorError(f'the provider {provider.provider_id} is registered twice: {sources[provider.provider_id]} and {path}')
                providers[provider.provider_id], sources[provider.provider_id] = provider, path
        return providers

    @staticmethod
    def _read(path: Path) -> ConnectorProvider:
        try:
            provider = ConnectorProvider.from_entry(json.loads(path.read_text(encoding='utf-8-sig')))  # as Odoo reads it: a BOM is no error
        except (OSError, ValueError, InvalidConnectorError) as error:
            raise InvalidConnectorError(f'{path} is not a provider entry: {error}') from error
        if provider.provider_id != path.stem:
            raise InvalidConnectorError(f'{path} registers {provider.provider_id}; the file of a provider carries its id')
        return provider
