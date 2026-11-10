"""BackupPort as a pg_dump and a file store archive in a folder, which can leave the cluster.

A backup is the folder <root>/<tenant>/<time>/ with three files:
  database.dump   the output of `pg_dump -Fc`, made from an exported snapshot of the database
  files.zip       the file store of the database
  manifest.json   what was backed up: the SHA-256 and size of both files, the tool version, and the fingerprint of the very
                  snapshot the dump was made from

The fingerprint and the dump come from the same snapshot, so a tenant that keeps working during the backup still restores to
exactly the state the manifest describes. The file store is archived right after the snapshot is taken, and the fingerprint
counts what was archived. Restoring checks both files against the manifest first, creates the database empty under a name the
database port allows, runs pg_restore, unpacks the files, and removes everything it created if any step fails. It never writes
into an existing database. The manifest is not signed: it protects against damage, not against someone who can write the folder."""

import hashlib
import json
import os
import shutil
import subprocess
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from saas.application.errors import BackupRestoreError, DatabaseOperationError
from saas.application.ports import TenantDatabasePort
from saas.domain.backup import PG_DUMP, BackupRecord
from saas.domain.fingerprint import DataFingerprint

DUMP, FILES, MANIFEST = 'database.dump', 'files.zip', 'manifest.json'
FORMAT = 1
_CHUNK = 1 << 20


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        while block := stream.read(_CHUNK):
            digest.update(block)
    return digest.hexdigest()


class PgDumpBackup:
    def __init__(self, databases: TenantDatabasePort, *, root: Path, pg_dump: Path | str, pg_restore: Path | str, host: str, port: int,
                 user: str, timeout: int = 3600):
        self._databases, self._root = databases, Path(root)
        self._pg_dump, self._pg_restore, self._timeout = str(pg_dump), str(pg_restore), timeout
        self._connection = ['-h', host, '-p', str(port), '-U', user, '--no-password']

    # ------------------------------------------------------------------ create
    def create(self, tenant_id: str, database: str, taken_at: datetime) -> BackupRecord:
        location = f'{tenant_id}/{taken_at:%Y%m%d%H%M%S}'
        folder = self._folder(location)
        try:
            folder.mkdir(parents=True)
        except FileExistsError:
            raise BackupRestoreError(f'the backup folder {location} already exists') from None
        try:
            version = self._run([self._pg_dump, '--version'], DatabaseOperationError, 'pg_dump --version').strip()
            with self._databases.consistent_copy(database) as copy:
                self._run([self._pg_dump, *self._connection, '-Fc', f'--snapshot={copy.snapshot}', '-f', str(folder / DUMP), database],
                          DatabaseOperationError, 'pg_dump')
                count, size = self._databases.archive_files(database, folder / FILES)
            fingerprint = replace(copy.fingerprint, file_count=count, file_bytes=size)
            manifest = {'format': FORMAT, 'kind': PG_DUMP, 'tenant_id': tenant_id, 'source_database': database,
                        'taken_at': taken_at.isoformat(), 'tools': {'pg_dump': version},
                        'dump': {'file': DUMP, 'sha256': _sha256(folder / DUMP), 'bytes': (folder / DUMP).stat().st_size},
                        'files': {'file': FILES, 'sha256': _sha256(folder / FILES), 'bytes': (folder / FILES).stat().st_size,
                                  'count': count, 'uncompressed_bytes': size},
                        'fingerprint': fingerprint.to_dict()}
            (folder / MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding='utf-8')
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            self._remove_empty(folder.parent)
            raise
        return BackupRecord(kind=PG_DUMP, location=location, taken_at=taken_at,
                            size_bytes=sum(path.stat().st_size for path in folder.iterdir() if path.is_file()))

    # ------------------------------------------------------------------ restore
    def restore(self, record: BackupRecord, database: str) -> None:
        folder = self._folder(record.location)
        manifest = self._manifest(folder)
        self._verify_files(folder, manifest)
        created = False
        try:
            self._databases.create_empty(database)
            created = True
            self._run([self._pg_restore, *self._connection, '-d', database, '--no-owner', '--exit-on-error', str(folder / DUMP)],
                      BackupRestoreError, 'pg_restore')
            self._databases.unpack_files(database, folder / FILES)
        except Exception as error:
            if created:  # only a database this call created is ever dropped
                self._databases.drop(database)
            if isinstance(error, BackupRestoreError):
                raise
            raise BackupRestoreError(f'the backup {record.location} could not be restored as {database}: {error}') from error

    def expected_fingerprint(self, record: BackupRecord) -> DataFingerprint:
        return DataFingerprint.from_dict(self._manifest(self._folder(record.location))['fingerprint'])

    def remove(self, record: BackupRecord) -> None:
        folder = self._folder(record.location)
        shutil.rmtree(folder, ignore_errors=True)
        self._remove_empty(folder.parent)

    # ------------------------------------------------------------------ helpers
    def _folder(self, location: str) -> Path:
        """The folder of a location, never one outside the backup root."""
        root = self._root.resolve()
        folder = (root / location).resolve()
        if folder == root or root not in folder.parents:
            raise BackupRestoreError(f'the backup location {location!r} is outside the backup folder')
        return folder

    def _remove_empty(self, folder: Path) -> None:
        try:
            if folder != self._root.resolve() and not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            pass  # a folder that is not empty or already gone stays as it is

    @staticmethod
    def _manifest(folder: Path) -> dict:
        try:
            manifest = json.loads((folder / MANIFEST).read_text(encoding='utf-8'))
            if manifest['format'] != FORMAT or manifest['kind'] != PG_DUMP:
                raise ValueError('not a manifest of this control plane')
            manifest['dump']['sha256'], manifest['files']['sha256'], manifest['fingerprint']['table_counts']
            return manifest
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise BackupRestoreError(f'the manifest of the backup in {folder.name} is missing or unreadable: {error}') from error

    @staticmethod
    def _verify_files(folder: Path, manifest: dict) -> None:
        for key, name in (('dump', DUMP), ('files', FILES)):
            path = folder / name
            if not path.is_file() or path.stat().st_size != manifest[key]['bytes'] or _sha256(path) != manifest[key]['sha256']:
                raise BackupRestoreError(f'{name} of the backup in {folder.name} is missing or does not match its manifest')

    def _run(self, command: list[str], error_type, label: str) -> str:
        try:
            completed = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=self._timeout,
                                       env={**os.environ, 'PGCONNECT_TIMEOUT': '10'})
        except (OSError, subprocess.TimeoutExpired) as error:
            raise error_type(f'{label} could not run: {type(error).__name__}') from error
        if completed.returncode:
            first_line = next((line.strip() for line in completed.stderr.splitlines() if line.strip()), 'no message')
            raise error_type(f'{label} exited with {completed.returncode}: {first_line}')
        return completed.stdout
