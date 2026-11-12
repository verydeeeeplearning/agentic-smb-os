"""A provider connection as the control plane sees it: which provider, and where its credentials are kept.

The credentials of a connection never enter the customer database. They are one secret of the control plane, named
after the provider and the store reference; the customer database holds the name behind the prefix ``control:``. A
worker receives them with its assignment and nowhere else."""

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass

from saas.domain.errors import DomainError
from saas.domain.secret import Secret

CREDENTIAL_PREFIX = 'connector/'
REFERENCE_PREFIX = 'control:'
COLLECTING_ROLE = 'operations_worker'  # the service role that reads providers; only its workers receive credentials
MODES = ('mock_contract', 'live_readonly')
FULFILMENT = ('immediate', 'deferred')
# The states a registry entry gives a capability. Odoo decides what each state allows; the control plane only needs to know whether
# a provider has been verified against a real account (`available`) for what a connection to a real store reads.
CAPABILITY_STATES = ('available', 'unverified', 'approval_required', 'unsupported')
AVAILABLE = 'available'
LIVE_CAPABILITIES = ('orders', 'catalog')
_PROVIDER_ID = re.compile(r'[a-z][a-z0-9_]{1,31}')
_FIELD = re.compile(r'[a-z][a-z0-9_]{0,31}')
# connector/<provider>/r_<reference> or connector/<provider>/h_<digest>; the part after ``r_`` or ``h_`` is never empty
_NAME = re.compile(re.escape(CREDENTIAL_PREFIX) + _PROVIDER_ID.pattern + r'/[rh]_[a-z0-9_]+')
_MAX_NAME = 64  # the longest secret name a secret store keeps (a letter and at most 63 more in both stores)
_MAX_VALUE = 4096


def _storable(value: str) -> bool:
    """Whether the text can be written as UTF-8. A half surrogate pair, which JSON input may carry, cannot."""
    try:
        value.encode('utf-8')
    except UnicodeEncodeError:
        return False
    return True


def _is_name(name: str) -> bool:
    return len(name) <= _MAX_NAME and _NAME.fullmatch(name) is not None


class InvalidConnectorError(DomainError):
    """A provider, a store reference, a set of credentials or a connection the rules refuse. The message never holds a credential."""


def credential_name(provider_id: str, merchant_ref: str) -> str:
    """The name under which the credentials of one store of one provider are kept.

    The name is ``connector/<provider>/r_<reference>`` when the store reference is made of lower-case letters, digits
    and underscores and the whole name is at most 64 characters, and ``connector/<provider>/h_<digest>`` for any other
    reference, with a digest of its exact text. A provider id has no ``/``, so a provider and a reference never run into
    each other (``toss`` with ``place_42`` and ``toss_place`` with ``42``). The letter after the last ``/`` (``r`` or
    ``h``) tells a reference from a digest, so a reference that looks like a digest does not get the name of another
    reference."""
    if not isinstance(merchant_ref, str):
        raise InvalidConnectorError('a store reference is text')
    if not _storable(merchant_ref):
        raise InvalidConnectorError('a store reference that cannot be written as UTF-8 has no credential name')
    name = f'{CREDENTIAL_PREFIX}{provider_id}/r_{merchant_ref}'
    if not _is_name(name):                       # a character a name does not allow, or a name that is too long
        name = f'{CREDENTIAL_PREFIX}{provider_id}/h_{hashlib.sha256(merchant_ref.encode()).hexdigest()[:16]}'
    if not _is_name(name):                       # a digest name has at most 61 characters: the provider id is not one
        raise InvalidConnectorError(f'no credential name can be made for provider {provider_id!r}')
    return name


def credential_ref(name: str) -> str:
    """What the customer database keeps instead of the credentials."""
    if not isinstance(name, str) or not _is_name(name):
        raise InvalidConnectorError('a credential reference names a connector secret')
    return REFERENCE_PREFIX + name


def unpack(secret: Secret) -> dict[str, str]:
    """The credential fields a stored secret holds."""
    try:
        values = json.loads(secret.reveal())
    except ValueError:
        values = None
    if not isinstance(values, dict) or not values or any(not isinstance(value, str) for value in values.values()):
        raise InvalidConnectorError('the stored connector secret is not a set of credential fields')
    return values


def check_connection(*, name: object, mode: object, fulfilment: object) -> None:
    if not isinstance(name, str) or name != name.strip() or not 1 <= len(name) <= 100:
        raise InvalidConnectorError('a connection needs a name of 1 to 100 characters without surrounding blanks')
    if mode not in MODES:
        raise InvalidConnectorError(f'the mode of a connection is one of {MODES}')
    if fulfilment not in FULFILMENT:
        raise InvalidConnectorError(f'the fulfilment policy of a connection is one of {FULFILMENT}')


@dataclass(frozen=True)
class ConnectorProvider:
    """What the control plane needs to know of a registered provider."""
    provider_id: str
    title: str
    merchant_ref_pattern: str
    credential_fields: tuple[str, ...]
    capabilities: tuple[tuple[str, str], ...] = ()  # (capability, state), sorted by capability; an entry that gives none has none

    def __post_init__(self):
        fields, capabilities = self.credential_fields, self.capabilities
        if (not isinstance(self.provider_id, str) or not _PROVIDER_ID.fullmatch(self.provider_id) or not isinstance(self.title, str)
                or not self.title.strip() or not isinstance(self.merchant_ref_pattern, str) or not isinstance(fields, tuple) or not fields
                or len(set(fields)) != len(fields) or any(not isinstance(name, str) or not _FIELD.fullmatch(name) for name in fields)):
            raise InvalidConnectorError('a provider needs an id, a title, a store reference pattern and credential fields')
        if (not isinstance(capabilities, tuple)
                or any(not isinstance(pair, tuple) or len(pair) != 2 or not isinstance(pair[0], str) or not _FIELD.fullmatch(pair[0])
                       or pair[1] not in CAPABILITY_STATES for pair in capabilities)
                or len({name for name, _state in capabilities}) != len(capabilities)):
            raise InvalidConnectorError(f'the capabilities of {self.provider_id} are one known state for each capability name')
        object.__setattr__(self, 'capabilities', tuple(sorted(capabilities)))  # one provider has one form, whatever the order it was given in
        try:
            re.compile(self.merchant_ref_pattern)
        except re.error as error:
            raise InvalidConnectorError(f'the store reference pattern of {self.provider_id} does not compile') from error

    @classmethod
    def from_entry(cls, entry: object) -> 'ConnectorProvider':
        """From the registry entry an Odoo module ships (``providers/<id>.json``). The state of each capability is kept, never
        guessed: a state this version does not know refuses the entry. What a state allows, and the contracts, stay with Odoo."""
        if not isinstance(entry, dict) or not isinstance(entry.get('credential_fields'), list):
            raise InvalidConnectorError('a provider entry is an object with a list of credential fields')
        capabilities = entry.get('capabilities', {})
        if not isinstance(capabilities, dict) or any(not isinstance(data, dict) for data in capabilities.values()):
            raise InvalidConnectorError('the capabilities of a provider entry are an object that gives an object to each capability')
        try:
            return cls(entry['provider_id'], entry['title'], entry['merchant_ref_pattern'], tuple(entry['credential_fields']),
                       tuple((name, data.get('state')) for name, data in capabilities.items()))
        except (KeyError, TypeError) as error:
            raise InvalidConnectorError('a provider entry needs provider_id, title, merchant_ref_pattern and credential_fields') from error

    @property
    def live_ready(self) -> bool:
        """Whether a connection that reads a real store may be made: orders and catalog are verified against a real account."""
        states = dict(self.capabilities)
        return all(states.get(name) == AVAILABLE for name in LIVE_CAPABILITIES)

    def check_merchant_ref(self, value: object) -> str:
        if not isinstance(value, str) or not re.fullmatch(self.merchant_ref_pattern, value):
            raise InvalidConnectorError(f'this is not a store reference of {self.provider_id}')
        return value

    def pack(self, credentials: Mapping[str, Secret]) -> Secret:
        """The credentials of one connection as one secret. Exactly the fields of the provider, each a usable text."""
        if not isinstance(credentials, Mapping) or set(credentials) != set(self.credential_fields):
            raise InvalidConnectorError(f'{self.provider_id} needs exactly the credential fields {list(self.credential_fields)}')
        values = {}
        for name in self.credential_fields:
            secret = credentials[name]
            if not isinstance(secret, Secret):
                raise InvalidConnectorError(f'the credential field {name} must be given as a secret')
            value = secret.reveal()
            if (value != value.strip() or len(value) > _MAX_VALUE or any(ord(character) < 32 for character in value)
                    or not _storable(value)):
                raise InvalidConnectorError(f'the credential field {name} is too long, has blanks around it or holds characters '
                                            f'that cannot be kept')
            values[name] = value
        return Secret(json.dumps(values, ensure_ascii=False))
