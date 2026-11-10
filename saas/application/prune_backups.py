"""Use case: destroy the backups that the retention policy no longer needs, and forget their records.

The policy decides (saas.domain.retention); this use case only carries it out. The copy is destroyed before its record is
forgotten, so a failure in between leaves a record that the next run tries again, never a copy nobody knows about."""

import logging
from collections.abc import Mapping

from saas.application.dtos import PrunedBackup, PruneBackupsRequest
from saas.application.errors import UnsupportedBackupKindError
from saas.application.ports import BackupPort, ClockPort, TenantRegistryPort
from saas.application.restore_backup import error_text
from saas.domain.retention import RetentionPolicy, expired_backups

_logger = logging.getLogger(__name__)


class PruneBackups:
    def __init__(self, registry: TenantRegistryPort, backups: Mapping[str, BackupPort], clock: ClockPort, policy: RetentionPolicy):
        self._registry, self._backups, self._clock, self._policy = registry, backups, clock, policy

    def execute(self, request: PruneBackupsRequest) -> list[PrunedBackup]:
        now, results = self._clock.now(), []
        for tenant in self._registry.list_all():
            expired = expired_backups(self._registry.list_backups(tenant.tenant_id), policy=self._policy, now=now,
                                      tenant_status=tenant.status, suspended_at=tenant.suspended_at, deleted_at=tenant.deleted_at)
            for record in expired:
                error = None if request.dry_run else self._remove(tenant.tenant_id, record)
                results.append(PrunedBackup(tenant.tenant_id, record.kind, record.location, record.taken_at,
                                            removed=not request.dry_run and error is None, error=error))
        return results

    def _remove(self, tenant_id, record) -> str | None:
        try:
            port = self._backups.get(record.kind)
            if port is None:
                raise UnsupportedBackupKindError(f'no adapter removes backups of kind {record.kind}')
            port.remove(record)
            self._registry.remove_backup(tenant_id, record.location)
        except Exception as error:  # the record stays, so the next run tries again
            _logger.warning('could not remove backup %s of tenant %s: %s', record.location, tenant_id, error)
            return error_text(error)
        _logger.info('removed backup %s of tenant %s', record.location, tenant_id)
        return None
