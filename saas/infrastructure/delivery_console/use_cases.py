from dataclasses import dataclass
from collections.abc import Callable
from typing import Protocol, TypeVar

from saas.application.dtos import (AcceptanceReport, AcceptanceRequest, BackupView, BundleView, CellHealthReport,
                                   CellHealthRequest, DraftPackageRequest, IntakeReview, IntakeReviewRequest,
                                   ModelUsageRequest, ModelUsageView, PackageClosure, PackageClosureRequest, PackageDraft,
                                   PackageRevisionsView, PackageSpec, TenantRequest, TenantView, CollectFeatureRequestsRequest,
                                   FeatureCollection, ListFeatureRequestsRequest, FeatureRequestView, ShowFeatureRequestRequest,
                                   ChangeFeatureRequestStatusRequest)
from saas.application.dtos import FeatureEvent, FeatureRequest

_Request = TypeVar('_Request', contravariant=True)
_Result = TypeVar('_Result', covariant=True)


class Query(Protocol[_Result]):
    def execute(self) -> _Result: ...


class UseCase(Protocol[_Request, _Result]):
    def execute(self, request: _Request) -> _Result: ...


@dataclass(frozen=True)
class DeliveryConsoleUseCases:
    list_tenants: Query[tuple[TenantView, ...]]
    show_tenant: UseCase[TenantRequest, TenantView]
    show_package_revisions: UseCase[TenantRequest, PackageRevisionsView]
    list_acceptance_runs: UseCase[TenantRequest, tuple[AcceptanceReport, ...]]
    list_backups: UseCase[TenantRequest, tuple[BackupView, ...]]
    list_connectors: UseCase[TenantRequest, tuple[str, ...]]
    report_model_usage: UseCase[ModelUsageRequest, ModelUsageView]
    run_acceptance: UseCase[AcceptanceRequest, AcceptanceReport]
    list_bundles: Query[tuple[BundleView, ...]]
    cell_health: UseCase[CellHealthRequest, CellHealthReport]
    review_intake: UseCase[IntakeReviewRequest, IntakeReview]
    draft_package: UseCase[DraftPackageRequest, PackageDraft]
    compute_package_closure: UseCase[PackageClosureRequest, PackageClosure]
    format_package: Callable[[PackageSpec], str]
    intake_decisions: tuple[str, ...]
    collect_feature_requests: UseCase[CollectFeatureRequestsRequest, tuple[FeatureCollection, ...]]
    list_feature_requests: UseCase[ListFeatureRequestsRequest, tuple[FeatureRequest, ...]]
    show_feature_request: UseCase[ShowFeatureRequestRequest, FeatureRequestView]
    change_feature_request_status: UseCase[ChangeFeatureRequestStatusRequest, FeatureEvent]
