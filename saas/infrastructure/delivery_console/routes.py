import re
from dataclasses import dataclass
from functools import partial
from urllib.parse import parse_qs

from saas.application.dtos import (AcceptanceRequest, CellHealthRequest, ChangeFeatureRequestStatusRequest,
                                   CollectFeatureRequestsRequest, DraftPackageRequest, IntakeReviewRequest,
                                   ListFeatureRequestsRequest, ModelUsageRequest, PackageClosureRequest,
                                   ShowFeatureRequestRequest, TenantRequest)
from saas.application.errors import AcceptanceNotApplicableError, DomainError, GatewayAccountNotFoundError
from . import pages


def _tenant(cases, csrf, tenant):
    request = TenantRequest(tenant)
    view = cases.show_tenant.execute(request)
    try:
        usage = cases.report_model_usage.execute(ModelUsageRequest(tenant))
    except GatewayAccountNotFoundError:
        usage = None
    return pages.tenant(view, cases.show_package_revisions.execute(request), cases.list_acceptance_runs.execute(request),
                        cases.list_backups.execute(request), cases.list_connectors.execute(request), usage, csrf)


def _acceptance(cases, csrf, tenant, form):
    try:
        report = cases.run_acceptance.execute(AcceptanceRequest(tenant))
    except AcceptanceNotApplicableError:
        raise ValueError('인수 점검은 판매 묶음으로 만든 고객 환경에서 실행할 수 있습니다.') from None
    return pages.layout(f'{tenant} 인수 점검', pages.acceptance(report) +
                        f'<p><a href="/tenants/{pages.value(tenant)}">고객 상세로 돌아가기</a></p>', csrf)


@dataclass(frozen=True)
class Response:
    status: int
    body: str
    headers: tuple[tuple[str, str], ...] = ()
    content_type: str = 'text/html; charset=utf-8'


def _review(cases, csrf, form, *, action):
    inputs = {name: values[0] for name, values in form.items() if len(values) == 1}
    text = inputs.get('intake', '')
    decisions = {int(name[9:]): (choice, inputs.get(f'reason_{name[9:]}', '')) for name, choice in inputs.items()
                 if re.fullmatch(r'decision_[0-9]{1,5}', name)}
    review = cases.review_intake.execute(IntakeReviewRequest(text, decisions)) if text.strip() or action == 'check' else None
    errors = review.errors if review else ()
    draft, closure = None, None
    if action != 'check' and not errors:
        try:
            bundles = tuple(name.strip() for name in inputs.get('bundles', '').split(',') if name.strip())
            draft = cases.draft_package.execute(DraftPackageRequest(inputs.get('tenant', ''), bundles,
                                                                   intake=review.intake if review else None))
            closure = cases.compute_package_closure.execute(PackageClosureRequest(draft.spec, frozenset({'KR'})))
        except (DomainError, ValueError) as error:
            errors = (str(error),)
            draft = None
        if action == 'download' and not errors:
            filename = f'{draft.spec.tenant_id}-r{draft.spec.revision}.json'
            return Response(200, cases.format_package(draft.spec),
                            (('Content-Disposition', f'attachment; filename="{filename}"'),), 'application/json')
    return Response(400 if errors else 200, pages.intake(csrf, inputs, cases.intake_decisions, review, errors, draft, closure))


def _collect(cases, csrf, tenant, form):
    results = cases.collect_feature_requests.execute(CollectFeatureRequestsRequest(tenant))
    if not results:
        message = '서비스 중인 고객 환경에서 기능 요청을 수집할 수 있습니다.'
    elif results[0].error:
        message = f'기능 요청을 읽지 못했습니다. {results[0].error}'
    else:
        message = f'새 기능 요청 {results[0].added}건을 수집했습니다.'
    return pages.layout('기능 요청 수집', f'<p>{pages.value(message)}</p><a href="/feature-requests">기능 요청 목록</a>', csrf)


def _list_features(cases, csrf, query):
    fields = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=2)
    if set(fields) - {'tenant', 'status'} or any(len(values) != 1 for values in fields.values()):
        raise ValueError('고객과 상태 조건을 한 번씩 입력하세요.')
    tenant, status = (fields.get(name, [''])[0] or None for name in ('tenant', 'status'))
    rows = cases.list_feature_requests.execute(ListFeatureRequestsRequest(tenant, status))
    return pages.feature_requests(rows, tenant, status, csrf)


def _change_feature(cases, csrf, feature_id, form):
    fields = ('status', 'expected', 'request_key', 'note', 'resolved_by')
    if any(len(values) != 1 for values in form.values()):
        raise ValueError('양식 항목을 한 번씩 입력하세요.')
    cases.change_feature_request_status.execute(ChangeFeatureRequestStatusRequest(
        int(feature_id), **{name: form.get(name, [''])[0] for name in fields}))
    return Response(303, '', (('Location', f'/feature-requests/{feature_id}'),))


ROUTES = {
    ('GET', '/login'): None,
    ('POST', '/login'): None,
    ('POST', '/logout'): None,
    ('GET', '/console.css'): None,
    ('GET', '/'): lambda cases, csrf: pages.tenants(cases.list_tenants.execute(), cases.cell_health.execute(CellHealthRequest()), csrf),
    ('GET', '/tenants/<tenant>'): _tenant,
    ('POST', '/tenants/<tenant>/acceptance'): _acceptance,
    ('GET', '/bundles'): lambda cases, csrf: pages.bundles(cases.list_bundles.execute(), csrf),
    ('GET', '/cell'): lambda cases, csrf: pages.cell(cases.cell_health.execute(CellHealthRequest()), csrf),
    ('GET', '/intake'): lambda cases, csrf: pages.intake(csrf),
    ('POST', '/intake/check'): partial(_review, action='check'),
    ('POST', '/package/draft'): partial(_review, action='draft'),
    ('POST', '/package/download'): partial(_review, action='download'),
    ('POST', '/tenants/<tenant>/feature-requests/collect'): _collect,
    ('GET', '/feature-requests'): _list_features,
    ('GET', '/feature-requests/<id>'): lambda cases, csrf, feature_id: pages.feature_request(
        cases.show_feature_request.execute(ShowFeatureRequestRequest(int(feature_id))), csrf),
    ('POST', '/feature-requests/<id>/status'): _change_feature,
}

_TENANT = r'(?P<tenant>[a-z][a-z0-9]{2,23})'
_ID = r'(?P<feature_id>[1-9][0-9]{0,18})'
_MATCHERS = [(method, re.compile(re.escape(path).replace('<tenant>', _TENANT).replace('<id>', _ID)), handler)
             for (method, path), handler in ROUTES.items()]


def match(method, path):
    for expected_method, pattern, handler in _MATCHERS:
        if method == expected_method and (found := pattern.fullmatch(path)):
            return handler, found.groupdict()
    return None
