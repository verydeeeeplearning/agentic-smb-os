"""Which POS providers a database knows, and what each of them can do. No Odoo is needed.

A provider is registered by one JSON file, ``providers/<provider_id>.json``, in an Odoo module. The entry names the
provider, the shape of its store reference, the credential fields an operator registers for it, and one state for each
capability:

- ``available``: verified against a real account. It may be used with a real store.
- ``unverified``: built from the public documentation and tested against a controlled copy only. It may not be used
  with a real store.
- ``approval_required``: the provider has to approve or contract the use first. It may not be used at all.
- ``unsupported``: not built.

Orders and catalog items travel in the common contracts, whatever the provider. Adding a provider therefore needs an
entry here and an adapter on the worker side, and no change to the module that turns orders into sales.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

SCHEMA_VERSION = 1
STATES = ('available', 'unverified', 'approval_required', 'unsupported')
CAPABILITIES = ('orders', 'catalog', 'payments', 'webhook')
DATA_CAPABILITIES = ('orders', 'catalog', 'payments')  # what a connection reads; a webhook alone reads nothing
COMMON_CONTRACTS = {'orders': 'pos-orders@1', 'catalog': 'pos-catalog@1'}
MODES = ('mock_contract', 'live_readonly')
# The states with which a capability may be used in each mode.
USABLE = {'mock_contract': ('available', 'unverified'), 'live_readonly': ('available',)}
REFUSALS = {'unverified': 'provider_not_verified', 'approval_required': 'provider_approval_required',
            'unsupported': 'provider_capability_unsupported'}
STATE_LABELS = {'available': '사용 가능', 'unverified': '시험 환경에서 사용 가능(실제 계정 검증 전)',
                'approval_required': '공급자 승인 필요', 'unsupported': '지원하지 않음'}
CAPABILITY_LABELS = {'orders': '주문', 'catalog': '상품 목록', 'payments': '결제', 'webhook': '웹훅'}
_FIELDS = frozenset({'schema_version', 'provider_id', 'title', 'merchant_ref_pattern', 'credential_fields', 'capabilities'})
_PROVIDER_ID = re.compile(r'[a-z][a-z0-9_]{1,31}')
_FIELD_NAME = re.compile(r'[a-z][a-z0-9_]{0,31}')
_CONTRACT = re.compile(r'[a-z][a-z0-9-]{1,40}@[1-9][0-9]{0,2}')


class ProviderError(ValueError):
    """An entry, a provider or a use the registry refuses. ``code`` is a fixed identifier."""

    def __init__(self, code, detail=''):
        self.code = code
        super().__init__(f'{code}: {detail}' if detail else code)


def _require(condition, detail):
    if not condition:
        raise ProviderError('provider_entry_invalid', detail)


def _capability(name, data):
    _require(isinstance(data, dict) and data.get('state') in STATES, f'{name}: state')
    state = data['state']
    if state == 'unsupported':
        _require(set(data) == {'state'}, f'{name}: an unsupported capability has no contract')
        return state, None
    contract = data.get('contract')
    _require(set(data) == {'state', 'contract'} and isinstance(contract, str) and _CONTRACT.fullmatch(contract), f'{name}: contract')
    _require(COMMON_CONTRACTS.get(name, contract) == contract, f'{name} travels in {COMMON_CONTRACTS.get(name)}')
    return state, contract


@dataclass(frozen=True)
class Provider:
    provider_id: str
    title: str
    merchant_ref_pattern: str
    credential_fields: tuple
    capabilities: tuple  # (name, state, contract or None) for every capability, in the order of CAPABILITIES

    @classmethod
    def from_dict(cls, data):
        _require(isinstance(data, dict) and set(data) == _FIELDS and type(data['schema_version']) is int
                 and data['schema_version'] == SCHEMA_VERSION, 'fields or schema_version')
        provider_id, title, pattern = data['provider_id'], data['title'], data['merchant_ref_pattern']
        _require(isinstance(provider_id, str) and _PROVIDER_ID.fullmatch(provider_id), 'provider_id')
        _require(isinstance(title, str) and title == title.strip() and 1 <= len(title) <= 60, 'title')
        _require(isinstance(pattern, str) and 1 <= len(pattern) <= 100, 'merchant_ref_pattern')
        try:
            re.compile(pattern)
        except re.error as error:
            raise ProviderError('provider_entry_invalid', 'merchant_ref_pattern') from error
        names = data['credential_fields']
        _require(isinstance(names, list) and 1 <= len(names) <= 8 and len(set(map(str, names))) == len(names)
                 and all(isinstance(name, str) and _FIELD_NAME.fullmatch(name) for name in names), 'credential_fields')
        capabilities = data['capabilities']
        _require(isinstance(capabilities, dict) and set(capabilities) == set(CAPABILITIES), 'every capability must state its state')
        return cls(provider_id, title, pattern, tuple(names), tuple((name, *_capability(name, capabilities[name])) for name in CAPABILITIES))

    def to_dict(self):
        return {'schema_version': SCHEMA_VERSION, 'provider_id': self.provider_id, 'title': self.title,
                'merchant_ref_pattern': self.merchant_ref_pattern, 'credential_fields': list(self.credential_fields),
                'capabilities': {name: {'state': state, 'contract': contract} if contract else {'state': state}
                                 for name, state, contract in self.capabilities}}

    def _of(self, capability):
        for name, state, contract in self.capabilities:
            if name == capability:
                return state, contract
        raise ProviderError('provider_capability_unknown', str(capability))

    def state(self, capability):
        return self._of(capability)[0]

    def contract(self, capability):
        return self._of(capability)[1]

    def require(self, capability, mode):
        """Refuse the use of a capability in a mode unless its state allows it."""
        state = self.state(capability)
        if mode not in USABLE:
            raise ProviderError('provider_mode_invalid', str(mode))
        if state not in USABLE[mode]:
            raise ProviderError(REFUSALS[state], f'{self.provider_id} {capability}')

    def allows(self, mode):
        """Whether a connection of this mode can read anything from the provider."""
        return mode in USABLE and any(self.state(name) in USABLE[mode] for name in DATA_CAPABILITIES)

    def check_merchant_ref(self, value):
        if not isinstance(value, str) or not re.fullmatch(self.merchant_ref_pattern, value):
            raise ProviderError('provider_merchant_ref_invalid', self.provider_id)
        return value

    def describe(self):
        """(capability, state) for every capability, in the words of the screen."""
        return [(CAPABILITY_LABELS[name], STATE_LABELS[state]) for name, state, _contract in self.capabilities]


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProviderError('provider_file_invalid', f'duplicate key {key}')
        result[key] = value
    return result


def load_provider_file(path):
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=_unique_pairs)
    except (OSError, ValueError) as error:
        if isinstance(error, ProviderError):
            raise
        raise ProviderError('provider_file_invalid', path.name) from error
    provider = Provider.from_dict(data)
    if path.name != provider.provider_id + '.json':
        raise ProviderError('provider_file_name_mismatch', path.name)
    return provider


def provider_directory(module_file):
    """The ``providers`` folder of the Odoo module that contains ``module_file``."""
    folder = Path(module_file).resolve().parent
    while not (folder / '__manifest__.py').exists():
        if folder == folder.parent:
            raise ProviderError('provider_module_not_found', str(module_file))
        folder = folder.parent
    return folder / 'providers'


class ProviderRegistry:
    def __init__(self):
        self._providers = {}
        self._modules = {}

    def register(self, provider):
        known = self._providers.get(provider.provider_id)
        if known is not None and known != provider:
            raise ProviderError('provider_already_registered', provider.provider_id)
        self._providers[provider.provider_id] = provider
        return provider

    def unregister(self, provider_id):
        self._providers.pop(provider_id, None)

    def load_directory(self, directory, *, module=None):
        directory = Path(directory)
        providers = [self.register(load_provider_file(path)) for path in sorted(directory.glob('*.json'))]
        if module:
            for provider in providers:
                self._modules[provider.provider_id] = module
        return providers

    def get(self, provider_id, installed=None):
        if not isinstance(provider_id, str):
            return None
        module = self._modules.get(provider_id)
        if installed is not None and module and module not in installed:
            return None
        return self._providers.get(provider_id)

    def require(self, provider_id, installed=None):
        provider = self.get(provider_id, installed)
        if provider is None:
            raise ProviderError('provider_unknown', str(provider_id)[:64])
        return provider

    def providers(self, installed=None):
        return [provider for key in sorted(self._providers) if (provider := self.get(key, installed))]


REGISTRY = ProviderRegistry()


def register_module_providers(module_file, registry=None):
    """Register the entries of the module that contains ``module_file``. Returns the providers that were loaded."""
    directory = provider_directory(module_file)
    return (registry or REGISTRY).load_directory(directory, module=directory.parent.name)
