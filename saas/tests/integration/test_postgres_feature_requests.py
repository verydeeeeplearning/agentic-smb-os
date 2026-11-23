import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from saas.application.dtos import (ChangeFeatureRequestStatusRequest, CollectFeatureRequestsRequest, FeatureSourcePage,
                                   ListFeatureRequestsRequest, ShowFeatureRequestRequest)
from saas.application.feature_requests import ChangeFeatureRequestStatus, CollectFeatureRequests, ListFeatureRequests, ShowFeatureRequest
from saas.domain.errors import DomainError
from saas.domain.feature_request import FeatureSource, FeatureStatus
from saas.infrastructure.postgres_feature_requests import PostgresFeatureRequests
from saas.infrastructure.postgres_registry import PostgresTenantRegistry
from saas.tests.integration.pg_scratch import HOST, PORT, USER, scratch_control_database
from saas.tests.lease_contract import register_active


class PostgresFeatureRequestTest(unittest.TestCase):
    def test_collection_status_history_and_stale_write(self):
        database = scratch_control_database(self)
        registry = PostgresTenantRegistry(database=database)
        register_active(registry)
        registry.ensure_schema()
        store = PostgresFeatureRequests(database=database, host=HOST, port=PORT, user=USER)
        now = datetime(2026, 11, 21, tzinfo=timezone.utc)
        row = FeatureSource(1, 'record', 'studio_authoring', 'authoring', 'store',
                            '필요한 기능 <script> 연락처 01012345678', '가상 문의 shop@example.com', now)
        after_ids = []

        def read(_db, after):
            after_ids.append(after)
            return FeatureSourcePage((row,) if not after else ())

        collect = CollectFeatureRequests(registry, SimpleNamespace(read_feature_requests=read), store)
        self.assertEqual(collect.execute(CollectFeatureRequestsRequest())[0].added, 1)
        self.assertEqual(collect.execute(CollectFeatureRequestsRequest())[0].added, 0)
        self.assertEqual(after_ids, [0, 1])
        [entry] = ListFeatureRequests(registry, store).execute(ListFeatureRequestsRequest('cafe1', 'new'))
        self.assertEqual(entry.source.request_text, '필요한 기능 <script> 연락처 [연락처]')
        self.assertEqual(entry.source.reason, '가상 문의 [연락처]')
        show = ShowFeatureRequest(registry, store)
        update = ChangeFeatureRequestStatus(show, store, SimpleNamespace(now=lambda: now))
        command = ChangeFeatureRequestStatusRequest(entry.id, 'reviewing', 'new', 'same')
        event = update.execute(command)
        self.assertEqual(update.execute(command), event)
        with self.assertRaises(DomainError):
            update.execute(ChangeFeatureRequestStatusRequest(entry.id, 'declined', 'new', 'other', '시기 미정'))
        view = show.execute(ShowFeatureRequestRequest(entry.id))
        self.assertEqual(view.request.status, FeatureStatus.REVIEWING)
        self.assertEqual(view.history, (event,))
