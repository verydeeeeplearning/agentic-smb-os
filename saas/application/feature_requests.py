import hashlib
import json
from dataclasses import asdict, replace

from saas.application.dtos import (ChangeFeatureRequestStatusRequest, CollectFeatureRequestsRequest, FeatureCollection,
                                   FeatureRequestView, ListFeatureRequestsRequest, ShowFeatureRequestRequest)
from saas.application.errors import ExternalSystemError, FeatureRequestNotFoundError
from saas.application.ports import ClockPort, FeatureRequestSourcePort, FeatureRequestStorePort, TenantRegistryPort
from saas.application.tenant_support import load_tenant
from saas.domain.feature_request import FeatureStatus, allowed_statuses, change_status, safe_text
from saas.domain.tenant import TenantStatus


class CollectFeatureRequests:
    def __init__(self, registry: TenantRegistryPort, source: FeatureRequestSourcePort, store: FeatureRequestStorePort):
        self._registry, self._source, self._store = registry, source, store

    def execute(self, request: CollectFeatureRequestsRequest) -> tuple[FeatureCollection, ...]:
        tenants = ((load_tenant(self._registry, request.tenant_id),) if request.tenant_id else self._registry.list_all())
        return tuple(self._collect(tenant) for tenant in tenants if tenant.status is TenantStatus.ACTIVE)

    def _collect(self, tenant):
        after = self._store.cursor(tenant.tenant_id)
        try:
            page = self._source.read_feature_requests(tenant.database_name, after)
        except ExternalSystemError as error:
            return FeatureCollection(tenant.tenant_id, 0, type(error).__name__)
        if page.unread:
            return FeatureCollection(tenant.tenant_id, 0, page.unread)
        rows = tuple(replace(row, request_text=safe_text(row.request_text), reason=safe_text(row.reason)) for row in page.records)
        return FeatureCollection(tenant.tenant_id, self._store.collect(tenant.tenant_id, rows))


class ListFeatureRequests:
    def __init__(self, registry: TenantRegistryPort, store: FeatureRequestStorePort):
        self._registry, self._store = registry, store

    def execute(self, request: ListFeatureRequestsRequest):
        tenants = ((load_tenant(self._registry, request.tenant_id),) if request.tenant_id else self._registry.list_all())
        return self._store.list(tuple(tenant.tenant_id for tenant in tenants), FeatureStatus(request.status) if request.status else None)


class ShowFeatureRequest:
    def __init__(self, registry: TenantRegistryPort, store: FeatureRequestStorePort):
        self._registry, self._store = registry, store

    def execute(self, request: ShowFeatureRequestRequest) -> FeatureRequestView:
        if type(request.feature_id) is not int or not 1 <= request.feature_id <= 2**63 - 1:
            raise ValueError('기능 요청 번호는 양의 정수여야 합니다.')
        record = self._store.get(request.feature_id)
        if record is None:
            raise FeatureRequestNotFoundError('기능 요청을 찾을 수 없습니다.')
        load_tenant(self._registry, record.tenant_id)
        return FeatureRequestView(record, self._store.history(record.id), allowed_statuses(record.status))


class ChangeFeatureRequestStatus:
    def __init__(self, show: ShowFeatureRequest, store: FeatureRequestStorePort, clock: ClockPort):
        self._show, self._store, self._clock = show, store, clock

    def execute(self, request: ChangeFeatureRequestStatusRequest):
        if not isinstance(request.request_key, str) or not 1 <= len(request.request_key.strip()) <= 128:
            raise ValueError('요청 키는 128자 이내로 입력하세요.')
        self._show.execute(ShowFeatureRequestRequest(request.feature_id))
        expected, status = FeatureStatus(request.expected), FeatureStatus(request.status)
        fingerprint = hashlib.sha256(json.dumps(asdict(request), sort_keys=True).encode()).hexdigest()
        return self._store.change(request.feature_id, request.request_key, fingerprint,
                                  lambda row: change_status(row, expected, status, request.note, request.resolved_by, self._clock.now()))
