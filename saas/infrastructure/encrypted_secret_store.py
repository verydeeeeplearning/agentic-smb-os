"""SecretStorePort that keeps one file per tenant with every value encrypted. For operation.

Each value is sealed with AES-256-GCM under one key. The tenant id and the name of the value are bound into the seal,
so a value copied to another name or another tenant is refused. The file shows the names (they say what is kept) and
never a value. The key is read from a key file that is kept outside the secrets folder; whoever holds both can read
the secrets, so the key file belongs on a medium with its own access control. Where and how it is kept in production
is not decided here.

A file written with another key is an error, never an empty answer: a wrong key must not look like "nothing stored".

A write reads the file of the tenant, adds one value and replaces the file. Two processes of the control plane doing
that at the same time would each keep only their own value, so every write holds the lock file of the folder for its
length. Reading does not wait: the file is replaced in one step and a reader sees the old or the new one."""

import base64
import binascii
import hashlib
import json
import os
import re
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TypeVar

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from saas.application.errors import SecretStoreError
from saas.domain.secret import Secret

FORMAT = 'smb-os-secrets@1'
SUFFIX = '.secrets.json'
LOCK_NAME = '.lock'
KEY_BYTES = 32
_TENANT = re.compile(r'[a-z][a-z0-9]{2,23}')
_NAME = re.compile(r'[a-z][a-z0-9_/]{0,63}')
_T = TypeVar('_T')


def is_tenant_id(value: object) -> bool:
    """Whether the text can name a tenant: it is the part of a secret file name before the suffix."""
    return isinstance(value, str) and _TENANT.fullmatch(value) is not None


if os.name == 'nt':
    import msvcrt

    def _lock(descriptor: int) -> None:
        os.lseek(descriptor, 0, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)

    def _unlock(descriptor: int) -> None:
        os.lseek(descriptor, 0, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock(descriptor: int) -> None:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(descriptor: int) -> None:
        fcntl.flock(descriptor, fcntl.LOCK_UN)


@contextmanager
def exclusive(path: Path, seconds: float) -> Iterator[None]:
    """Hold the lock file at ``path`` for the length of the block: one holder at a time, in this process and in others.
    Whoever does not get it within ``seconds`` fails; the lock ends with the block or with the process."""
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + seconds
        while True:
            try:
                _lock(descriptor)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise SecretStoreError('the secret store is being written by another process; nothing was changed') from None
                time.sleep(0.02)
        try:
            yield
        finally:
            _unlock(descriptor)
    finally:
        os.close(descriptor)


def patiently(action: Callable[[], _T], seconds: float = 2.0) -> _T:
    """Windows refuses to open or to replace a file for the moment another process has it open. That moment passes."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            return action()
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


def key_id_of(key: bytes) -> str:
    """What a file of the store says about the key it was written with: a digest of the key, never the key."""
    return hashlib.sha256(b'smb-os-secret-store-key-id:' + key).hexdigest()[:16]


def new_key_file(path: Path) -> None:
    """Write a new random key. An existing file is never replaced: its secrets would be lost with it."""
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'x', encoding='ascii') as stream:
            stream.write(base64.b64encode(os.urandom(KEY_BYTES)).decode('ascii') + '\n')
        os.chmod(path, 0o600)
    except FileExistsError:
        raise SecretStoreError(f'the key file {path} exists and is never replaced') from None
    except OSError as error:
        raise SecretStoreError(f'the key file {path} cannot be written: {error.strerror or type(error).__name__}') from None


def read_key_file(path: Path) -> bytes:
    """The key of a key file. The message of a failure names the file and never its content."""
    try:
        text = Path(path).read_text(encoding='ascii').strip()
        key = base64.b64decode(text, validate=True)
    except (OSError, ValueError, binascii.Error):
        raise SecretStoreError(f'the key file {path} cannot be read as a secret store key') from None
    if len(key) != KEY_BYTES:
        raise SecretStoreError(f'the key file {path} does not hold a key of {KEY_BYTES * 8} bits')
    return key


class EncryptedFileSecretStore:
    def __init__(self, root: Path, key: bytes, *, wait_seconds: float = 30.0):
        if not isinstance(key, bytes) or len(key) != KEY_BYTES:
            raise SecretStoreError(f'the secret store needs a key of {KEY_BYTES * 8} bits')
        self._root = Path(root)
        self._wait_seconds = wait_seconds
        self._cipher = AESGCM(key)
        self._key_id = key_id_of(key)
        self._lock = threading.Lock()

    def _path(self, tenant_id: str) -> Path:
        if not is_tenant_id(tenant_id):
            raise ValueError(f'unsafe tenant id: {tenant_id!r}')
        return self._root / f'{tenant_id}{SUFFIX}'

    def _read(self, tenant_id: str) -> dict[str, dict]:
        path = self._path(tenant_id)
        if not path.exists():
            return {}
        try:
            document = json.loads(patiently(lambda: path.read_text(encoding='utf-8')))
            values = document['values']
            if document['format'] != FORMAT or not isinstance(values, dict):
                raise ValueError('format')
        except (OSError, ValueError, KeyError, TypeError):
            raise SecretStoreError(f'the secret file of tenant {tenant_id} is not a file of this store') from None
        if document.get('key_id') != self._key_id:
            raise SecretStoreError(f'the secret file of tenant {tenant_id} was written with another key')
        return values

    @staticmethod
    def _bound(tenant_id: str, name: str) -> bytes:
        return f'{FORMAT}\x00{tenant_id}\x00{name}'.encode()

    def put(self, tenant_id: str, name: str, secret: Secret) -> None:
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise ValueError(f'unsafe secret name: {name!r}')
        target = self._path(tenant_id)
        self._root.mkdir(parents=True, exist_ok=True)
        with self._lock, exclusive(self._root / LOCK_NAME, self._wait_seconds):
            values = self._read(tenant_id)
            nonce = os.urandom(12)
            sealed = self._cipher.encrypt(nonce, secret.reveal().encode('utf-8'), self._bound(tenant_id, name))
            values[name] = {'nonce': base64.b64encode(nonce).decode('ascii'), 'data': base64.b64encode(sealed).decode('ascii')}
            handle, temporary = tempfile.mkstemp(dir=self._root, suffix='.tmp')
            try:
                with os.fdopen(handle, 'w', encoding='utf-8') as stream:
                    json.dump({'format': FORMAT, 'key_id': self._key_id, 'values': values}, stream)
                os.chmod(temporary, 0o600)
                patiently(lambda: os.replace(temporary, target))
            except BaseException:
                Path(temporary).unlink(missing_ok=True)
                raise

    def get(self, tenant_id: str, name: str) -> Secret | None:
        with self._lock:
            entry = self._read(tenant_id).get(name)
        if entry is None:
            return None
        try:
            opened = self._cipher.decrypt(base64.b64decode(entry['nonce'], validate=True), base64.b64decode(entry['data'], validate=True),
                                          self._bound(tenant_id, name))
            return Secret(opened.decode('utf-8'))
        except (InvalidTag, ValueError, KeyError, TypeError, binascii.Error):
            raise SecretStoreError(f'the secret {name} of tenant {tenant_id} cannot be opened: it was changed, moved or sealed with another key') from None

    def names(self, tenant_id: str) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._read(tenant_id)))

    def delete_all(self, tenant_id: str) -> None:
        target = self._path(tenant_id)
        if not self._root.is_dir():
            return
        with self._lock, exclusive(self._root / LOCK_NAME, self._wait_seconds):
            patiently(lambda: target.unlink(missing_ok=True))
