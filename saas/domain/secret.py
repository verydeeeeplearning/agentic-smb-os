"""A value that must never be printed, logged, serialised or compared in plain text by accident."""

import hmac


class Secret:
    """Holds a secret string. Only `reveal()` returns it; every other way of turning it into text hides it."""

    __slots__ = ('_value',)

    def __init__(self, value: str):
        if not isinstance(value, str) or not value:
            raise ValueError('a secret needs a non-empty string')
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return 'Secret(<hidden>)'

    __str__ = __repr__

    def __format__(self, spec: str) -> str:
        return repr(self)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Secret) and hmac.compare_digest(self._value.encode(), other._value.encode())

    __hash__ = None  # type: ignore[assignment]  # a secret must not become a dictionary key or set member

    def __reduce__(self):
        raise TypeError('a Secret cannot be pickled')
