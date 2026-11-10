"""BackupPort as a snapshot inside the same PostgreSQL cluster: a clone of the tenant database and its file store.

It can be restored (clone the snapshot back under a tenant name) and it is cheap, but it dies with the cluster.
It is a guard against operator mistakes, not a disaster-recovery copy; the `pg_dump` backup is the one that can leave the cluster."""

from datetime import datetime

from saas.application.errors import BackupRestoreError
from saas.application.ports import TenantDatabasePort
from saas.domain.backup import SNAPSHOT, BackupRecord
from saas.domain.fingerprint import DataFingerprint

KIND = SNAPSHOT
PREFIX = 'smb_os_bk_'


class ClusterSnapshotBackup:
    def __init__(self, databases: TenantDatabasePort):
        self._databases = databases

    def create(self, tenant_id: str, database: str, taken_at: datetime) -> BackupRecord:
        name = f'{PREFIX}{tenant_id}_{taken_at:%Y%m%d%H%M%S}'
        self._databases.clone(database, name, disconnect_source=True)
        return BackupRecord(kind=KIND, location=name, taken_at=taken_at, size_bytes=self._databases.size_bytes(name))

    def restore(self, record: BackupRecord, database: str) -> None:
        try:
            self._databases.clone(record.location, database)
        except ValueError as error:  # the target exists, the snapshot is gone or a name is not allowed
            raise BackupRestoreError(f'the snapshot {record.location} could not be restored as {database}: {error}') from error

    def expected_fingerprint(self, record: BackupRecord) -> DataFingerprint:
        """The snapshot is itself a database, so it tells what a restore of it must give."""
        return self._databases.fingerprint(record.location)

    def remove(self, record: BackupRecord) -> None:
        self._databases.drop(record.location)
