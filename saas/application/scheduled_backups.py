"""Use case: take a pg_dump of every tenant in service whose newest dump is older than the interval.

The command is meant to be called by an operating-system scheduler (or by hand); it keeps no timer of its own. One tenant
that cannot be backed up never stops the others, and the result says for each tenant what happened."""

import logging
from datetime import timedelta

from saas.application.backup_tenant import BackupTenant
from saas.application.dtos import RestoreBackupRequest, ScheduledBackupItem, ScheduledBackupRequest, TenantRequest
from saas.application.ports import ClockPort, TenantRegistryPort
from saas.application.restore_backup import RestoreBackup, error_text
from saas.domain.backup import PG_DUMP
from saas.domain.tenant import Tenant, TenantStatus

_logger = logging.getLogger(__name__)


class RunScheduledBackups:
    def __init__(self, registry: TenantRegistryPort, backup: BackupTenant, restore: RestoreBackup, clock: ClockPort):
        self._registry, self._backup, self._restore, self._clock = registry, backup, restore, clock

    def execute(self, request: ScheduledBackupRequest) -> list[ScheduledBackupItem]:
        return [self._one(tenant, request) for tenant in self._registry.list_all()
                if tenant.status in (TenantStatus.ACTIVE, TenantStatus.SUSPENDED)]

    def _one(self, tenant: Tenant, request: ScheduledBackupRequest) -> ScheduledBackupItem:
        tenant_id, now = tenant.tenant_id, self._clock.now()
        dumps = [record for record in self._registry.list_backups(tenant_id) if record.kind == PG_DUMP]
        if dumps and now - dumps[-1].taken_at < timedelta(hours=request.interval_hours):
            return ScheduledBackupItem(tenant_id, 'fresh', dumps[-1].location, None, None)
        try:
            location = self._backup.execute(TenantRequest(tenant_id)).location
        except Exception as error:  # one tenant must not stop the others
            _logger.warning('backup of tenant %s failed: %s', tenant_id, error)
            return ScheduledBackupItem(tenant_id, 'failed', None, None, error_text(error))
        if not request.verify:
            return ScheduledBackupItem(tenant_id, 'backed_up', location, None, None)
        scratch = f'smb_os_bk_chk_{tenant_id}_{now:%Y%m%d%H%M%S}'
        try:
            self._restore.execute(RestoreBackupRequest(tenant_id, location=location, kind=PG_DUMP, target_database=scratch, keep=False))
        except Exception as error:
            _logger.warning('the restore test of the new backup of tenant %s failed: %s', tenant_id, error)
            return ScheduledBackupItem(tenant_id, 'backed_up', location, False, error_text(error))
        return ScheduledBackupItem(tenant_id, 'backed_up', location, True, None)
