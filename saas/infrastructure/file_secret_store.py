"""SecretStorePort that keeps one JSON file per tenant. For development only.

The values are stored as plain text, protected only by the file mode (which Windows largely ignores) and by the
folder staying outside the repository. A deployment that holds provider credentials uses EncryptedFileSecretStore
(encrypted_secret_store.py) instead; nothing else changes because use cases see only SecretStorePort."""

import json
import os
import re
import tempfile
import threading
from pathlib import Path

from saas.domain.secret import Secret

_TENANT = re.compile(r'[a-z][a-z0-9]{2,23}')
_NAME = re.compile(r'[a-z][a-z0-9_/]{0,63}')


class FileSecretStore:
    def __init__(self, root: Path):
        self._root = Path(root)
        self._lock = threading.Lock()

    def _path(self, tenant_id: str) -> Path:
        if not _TENANT.fullmatch(tenant_id):
            raise ValueError(f'unsafe tenant id: {tenant_id!r}')
        return self._root / f'{tenant_id}.json'

    def _read(self, tenant_id: str) -> dict[str, str]:
        path = self._path(tenant_id)
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}

    def put(self, tenant_id: str, name: str, secret: Secret) -> None:
        if not _NAME.fullmatch(name):
            raise ValueError(f'unsafe secret name: {name!r}')
        with self._lock:
            values = self._read(tenant_id)
            values[name] = secret.reveal()
            self._root.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(dir=self._root, suffix='.tmp')
            try:
                with os.fdopen(handle, 'w', encoding='utf-8') as stream:
                    json.dump(values, stream)
                os.chmod(temporary, 0o600)
                os.replace(temporary, self._path(tenant_id))
            except BaseException:
                Path(temporary).unlink(missing_ok=True)
                raise

    def get(self, tenant_id: str, name: str) -> Secret | None:
        with self._lock:
            value = self._read(tenant_id).get(name)
        return Secret(value) if value else None

    def names(self, tenant_id: str) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._read(tenant_id)))

    def tenant_ids(self) -> tuple[str, ...]:
        """The tenants that have a file here. Not part of the port: it serves the move to the encrypted store."""
        if not self._root.is_dir():
            return ()
        return tuple(sorted(path.stem for path in self._root.glob('*.json') if _TENANT.fullmatch(path.stem)))

    def delete_all(self, tenant_id: str) -> None:
        with self._lock:
            self._path(tenant_id).unlink(missing_ok=True)
