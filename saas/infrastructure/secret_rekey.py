"""Changes the key of the encrypted secret store: every value is sealed again under a new key, or nothing is changed.

The new key is a second key file; the key file in use is never edited, so at every moment of the change the old files and the
old key are still there. The change takes the lock of the secrets folder and keeps it to the end, so no other command writes
a value meanwhile (a writer waits and then fails, and nothing it wanted to write is lost silently).

The steps are the following. Every file of a tenant is checked first: it belongs to a tenant, and it was written with the old
key, or with the new key (an earlier run that stopped halfway); a file of any other key stops everything. Then every value of
every file is opened, those of the old key with the old key and those of the new key with the new key, so that a damaged value
stops the change before the first file is touched. The files that still have the old key are sealed under the new key in a
scratch folder and opened again with the new key; any difference stops everything. Only then the old files are copied to a folder
beside the secrets folder and replaced one by one. At last every value is read back from the secrets folder. A run that stopped
between two replacements is finished by running it again: the files that already have the new key are only read.

Every run makes its own folders beside the secrets folder and never trusts what an earlier run left in one. A run that did not
stop in an orderly way may have left a scratch folder (it holds values sealed under the new key); the next real run removes it.

A report never holds a value, and a message never does either. A dry run does everything up to the replacement."""

import glob
import itertools
import json
import os
import shutil
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from saas.application.errors import SecretStoreError
from saas.domain.secret import Secret
from saas.infrastructure.encrypted_secret_store import (FORMAT, KEY_BYTES, LOCK_NAME, SUFFIX, EncryptedFileSecretStore, exclusive, is_tenant_id,
                                                        key_id_of, patiently)


def _replace(source: Path, target: Path) -> None:
    patiently(lambda: os.replace(source, target))


def _copy(source: Path, target: Path) -> None:
    patiently(lambda: shutil.copy2(source, target))


def _file(folder: Path, tenant_id: str) -> Path:
    return folder / f'{tenant_id}{SUFFIX}'


def _stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')


def _new_folder(root: Path, kind: str, stamp: str) -> Path:
    """A folder beside the secrets folder that no earlier run made. A second run in the same second gets the next number."""
    for number in itertools.count(1):
        path = root.parent / f'{root.name}.{kind}-{stamp}{f"-{number}" if number > 1 else ""}'
        try:
            path.mkdir()
        except FileExistsError:
            continue
        return path
    raise AssertionError('unreachable')


def _key_id_of_file(path: Path, tenant_id: str) -> str:
    try:
        document = json.loads(patiently(lambda: path.read_text(encoding='utf-8')))
        if document['format'] != FORMAT or not isinstance(document['values'], dict) or not isinstance(document['key_id'], str):
            raise ValueError('format')
    except (OSError, ValueError, KeyError, TypeError):
        raise SecretStoreError(f'the secret file of tenant {tenant_id} is not a file of this store') from None
    return document['key_id']


def _files_by_key(root: Path, old_id: str, new_id: str) -> dict[str, str]:
    """The tenants that have a file, each with 'old' or 'new' for the key the file was written with. A file that is not the file of
    a tenant, or any other key, stops the change."""
    found = {}
    for path in sorted(root.glob(f'*{SUFFIX}')):
        tenant_id = path.name[:-len(SUFFIX)]
        if not is_tenant_id(tenant_id):
            raise SecretStoreError(f'the file {path.name} is not the secret file of a tenant; nothing was changed')
        key_id = _key_id_of_file(path, tenant_id)
        if key_id not in (old_id, new_id):
            raise SecretStoreError(f'the secret file of tenant {tenant_id} was written with neither the current nor the new key; nothing was changed')
        found[tenant_id] = 'old' if key_id == old_id else 'new'
    return found


def _values_of(store: EncryptedFileSecretStore, tenant_id: str) -> dict[str, Secret]:
    values = {}
    for name in store.names(tenant_id):
        value = store.get(tenant_id, name)
        if value is None:
            raise SecretStoreError(f'the secret {name} of tenant {tenant_id} vanished while it was read')
        values[name] = value
    return values


def _opened(store: EncryptedFileSecretStore, tenant_ids) -> dict[str, dict[str, Secret]]:
    """The values of the tenants, all of them, before anything is changed."""
    try:
        return {tenant_id: _values_of(store, tenant_id) for tenant_id in tenant_ids}
    except SecretStoreError as error:
        raise SecretStoreError(f'{error}; nothing was changed') from None


def _same(store: EncryptedFileSecretStore, tenant_id: str, expected: dict[str, Secret]) -> bool:
    return _values_of(store, tenant_id) == expected


def _stopped(error: OSError, progress: dict) -> str:
    """What to tell when the disk or the permissions stopped the change. The class of the error is named, never its text."""
    if progress.get('replacing'):
        return (f'the change stopped ({type(error).__name__}) after it began to replace files: some files may have the new key already; '
                f'run the same command again; the old files are kept in {progress["backup"]}')
    return f'the change stopped ({type(error).__name__}) before the first file was replaced; the secrets folder was not changed'


def rekey(root: Path, old_key: bytes, new_key: bytes, *, dry_run: bool = False, wait_seconds: float = 30.0,
          clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> dict:
    """Seal every value of the secrets folder under `new_key`. Returns the report: the key identifiers, the folder that holds the
    old files (None for a dry run or when nothing had to change) and, by tenant, how many values were sealed again and how many
    already had the new key. Raises SecretStoreError, with the old files and the old key still valid, when anything is not as it
    should be; when a disk or permission error stops it after the first file was replaced, the message says so and names the folder
    that holds the old files."""
    progress: dict = {}
    try:
        return _rekey(Path(root), old_key, new_key, dry_run, wait_seconds, clock, progress)
    except OSError as error:
        raise SecretStoreError(_stopped(error, progress)) from None


def _rekey(root: Path, old_key: bytes, new_key: bytes, dry_run: bool, wait_seconds: float, clock: Callable[[], datetime],
           progress: dict) -> dict:
    for key in (old_key, new_key):
        if not isinstance(key, bytes) or len(key) != KEY_BYTES:
            raise SecretStoreError(f'the secret store needs keys of {KEY_BYTES * 8} bits')
    old_id, new_id = key_id_of(old_key), key_id_of(new_key)
    if old_id == new_id:
        raise SecretStoreError('the new key has to differ from the current key')
    report = {'dry_run': dry_run, 'old_key_id': old_id, 'new_key_id': new_id, 'backup': None, 'tenants': {}}
    if not root.is_dir():
        return report
    stamp = _stamp(clock())
    with exclusive(root / LOCK_NAME, wait_seconds):
        if not dry_run:  # this run holds the lock, so no other run is using a scratch folder: those that are left belong to runs that stopped
            for stale in root.parent.glob(f'{glob.escape(root.name)}.rekey-staging-*'):
                shutil.rmtree(stale, ignore_errors=True)
        states = _files_by_key(root, old_id, new_id)
        old_store = EncryptedFileSecretStore(root, old_key, wait_seconds=wait_seconds)
        new_store = EncryptedFileSecretStore(root, new_key, wait_seconds=wait_seconds)
        expected = _opened(old_store, [tenant_id for tenant_id, state in states.items() if state == 'old'])
        already = _opened(new_store, [tenant_id for tenant_id, state in states.items() if state == 'new'])
        staging = _new_folder(root, 'rekey-staging', stamp) if expected else None
        try:
            if staging:
                staged = EncryptedFileSecretStore(staging, new_key, wait_seconds=wait_seconds)
                for tenant_id, values in expected.items():
                    if not values:      # a file without values is given the new key too, so that the folder has one key
                        _file(staging, tenant_id).write_text(json.dumps({'format': FORMAT, 'key_id': new_id, 'values': {}}), encoding='utf-8')
                    for name, value in values.items():
                        staged.put(tenant_id, name, value)
                    if not _same(staged, tenant_id, values):
                        raise SecretStoreError(f'the values of tenant {tenant_id} did not read back under the new key; nothing was changed')
            if staging and not dry_run:
                backup = _new_folder(root, 'before-rekey', stamp)
                progress['backup'] = backup
                report['backup'] = str(backup)
                for tenant_id in expected:
                    _copy(_file(root, tenant_id), _file(backup, tenant_id))
                progress['replacing'] = True
                for tenant_id in expected:
                    _replace(_file(staging, tenant_id), _file(root, tenant_id))
            for tenant_id, state in states.items():
                report['tenants'][tenant_id] = ({'rekeyed': 0, 'already_new': len(already[tenant_id])} if state == 'new'
                                                else {'rekeyed': len(expected[tenant_id]), 'already_new': 0})
            if not dry_run:
                for tenant_id, values in expected.items():
                    if not _same(new_store, tenant_id, values):
                        raise SecretStoreError(f'the values of tenant {tenant_id} did not read back after the change; the old files are in {report["backup"]}')
        finally:
            if staging:
                shutil.rmtree(staging, ignore_errors=True)
    return report
