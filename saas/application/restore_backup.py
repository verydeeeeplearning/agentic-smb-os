"""Use case: create a database from a backup and prove that it equals what was backed up.

A restore never overwrites a database and ends one of two ways: a verified database exists, or nothing was left behind.
Every attempt writes a restore check into the registry, so the monitor can tell a backup that was tested from one that was not."""

import logging
from collections.abc import Mapping

from saas.application.dtos import RestoreBackupRequest, RestoreReport
from saas.application.errors import (BackupNotFoundError, RestoreTargetExistsError, RestoreVerificationError,
                                     UnsupportedBackupKindError)
from saas.application.ports import BackupPort, ClockPort, TenantDatabasePort, TenantRegistryPort
from saas.application.tenant_support import load_tenant
from saas.domain.backup import BackupRecord, RestoreCheck
from saas.domain.fingerprint import restore_differences

_logger = logging.getLogger(__name__)
_MAX_TEXT = 300


def error_text(error: BaseException) -> str:
    text = ' '.join(str(error).split()) or type(error).__name__
    return text if len(text) <= _MAX_TEXT else text[:_MAX_TEXT - 3] + '...'


class RestoreBackup:
    def __init__(self, registry: TenantRegistryPort, backups: Mapping[str, BackupPort], databases: TenantDatabasePort, clock: ClockPort):
        self._registry, self._backups, self._databases, self._clock = registry, backups, databases, clock

    def execute(self, request: RestoreBackupRequest) -> RestoreReport:
        tenant = load_tenant(self._registry, request.tenant_id)
        record = self._choose(tenant.tenant_id, request)
        port = self._backups.get(record.kind)
        if port is None:
            raise UnsupportedBackupKindError(f'no adapter restores backups of kind {record.kind}')
        target = request.target_database or tenant.database_name
        if self._databases.exists(target):
            raise RestoreTargetExistsError(f'database {target} exists; a restore never overwrites one (restore under another name)')
        expected = port.expected_fingerprint(record)
        started = self._clock.now()
        try:
            port.restore(record, target)
        except Exception as error:
            self._record(tenant.tenant_id, record, started, (f'the restore failed: {error_text(error)}',))
            raise
        differences = restore_differences(expected, self._databases.fingerprint(target))
        seconds = self._record(tenant.tenant_id, record, started, differences)
        if differences:
            self._databases.drop(target)  # a restore that is not verified leaves nothing behind
            raise RestoreVerificationError(f'{target} restored from {record.location} differs from the backup: {"; ".join(differences)}',
                                           differences)
        if not request.keep:
            self._databases.drop(target)
        _logger.info('restored %s into %s in %.1f s%s', record.location, target, seconds, '' if request.keep else ' (test only)')
        return RestoreReport(tenant.tenant_id, record.location, target, request.keep, seconds)

    def _choose(self, tenant_id: str, request: RestoreBackupRequest) -> BackupRecord:
        records = self._registry.list_backups(tenant_id)
        if request.location is not None:
            chosen = [record for record in records if record.location == request.location]
        else:
            chosen = [record for record in records if record.kind == request.kind]
        if not chosen:
            wanted = request.location or f'a backup of kind {request.kind}'
            raise BackupNotFoundError(f'tenant {tenant_id} has no {wanted}')
        return chosen[-1]  # the records come oldest first

    def _record(self, tenant_id: str, record: BackupRecord, started, differences: tuple[str, ...]) -> float:
        finished = self._clock.now()
        seconds = (finished - started).total_seconds()
        self._registry.add_restore_check(tenant_id, RestoreCheck(record.location, finished, not differences, tuple(differences), seconds))
        return seconds
