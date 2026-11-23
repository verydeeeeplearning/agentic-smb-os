"""Capture release evidence without storing customer configuration payloads."""

import logging

from saas.application.ports import ClockPort, ConfigSummaryPort, DeliverySnapshotPort
from saas.domain.config_summary import DeliverySnapshot

_logger = logging.getLogger(__name__)


class DeliverySnapshots:
    def __init__(self, reader: ConfigSummaryPort, store: DeliverySnapshotPort, clock: ClockPort, code_version: str):
        self._reader, self._store, self._clock, self._code_version = reader, store, clock, code_version

    def capture(self, tenant, event, *, database=None):
        summary, error = None, None
        try:
            summary = self._reader.read_config_summary(database or tenant.database_name)
            error = summary.unread.get('configuration')
        except Exception as failure:
            error = type(failure).__name__
        return DeliverySnapshot(tenant.tenant_id, event, tenant.package_revision, self._code_version,
                                summary, error, self._clock.now())

    def record(self, record):
        try:
            self._store.add_delivery_snapshot(record)
        except Exception as failure:
            _logger.warning('delivery snapshot %s for %s could not be recorded: %s', record.event,
                            record.tenant_id, type(failure).__name__)

    def failed(self, tenant, event, error):
        self.record(DeliverySnapshot(tenant.tenant_id, event, tenant.package_revision, self._code_version,
                                     None, type(error).__name__, self._clock.now()))

    def baseline(self, tenant, event, *, database):
        first = self.capture(tenant, event, database=database)
        self.record(first)
        if not first.error:
            return first.summary
        try:
            previous = self._store.latest_delivery_snapshot(tenant.tenant_id, baseline=True)
        except Exception as failure:
            _logger.warning('delivery baseline for %s could not be read: %s', tenant.tenant_id, type(failure).__name__)
            return None
        return previous.summary if previous else None
