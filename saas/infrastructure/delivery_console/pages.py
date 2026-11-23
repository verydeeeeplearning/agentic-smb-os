from datetime import datetime
from html import escape
from uuid import uuid4


def value(item):
    if item is None:
        return '—'
    if isinstance(item, datetime):
        return escape(item.isoformat(sep=' ', timespec='seconds'))
    if type(item) not in (str, int, bool, float):
        raise TypeError('표에 표시할 수 없는 값입니다.')
    return escape(str(item))


def table(headings, rows):
    heading = ''.join(f'<th scope="col">{value(label)}</th>' for label in headings)
    body = ''.join('<tr>' + ''.join(f'<td>{value(cell)}</td>' for cell in row) + '</tr>' for row in rows)
    if not body:
        return '<p>기록이 없습니다.</p>'
    return f'<table><thead><tr>{heading}</tr></thead><tbody>{body}</tbody></table>'


def csrf_field(csrf):
    return f'<input type="hidden" name="csrf" value="{value(csrf)}">'


def form(action, label, csrf, fields=''):
    return (f'<form method="post" action="{value(action)}">{csrf_field(csrf)}{fields}'
            f'<button type="submit">{value(label)}</button></form>')


def layout(title, body, csrf=None):
    nav = ''
    if csrf:
        nav = ('<nav aria-label="납품 메뉴"><a href="/">고객 환경</a><a href="/bundles">판매 묶음</a>'
               '<a href="/cell">셀 상태</a><a href="/intake">진단과 패키지 초안</a>'
               '<a href="/feature-requests">기능 요청</a>'
               + form('/logout', '로그아웃', csrf) + '</nav>')
    return ('<!doctype html><html lang="ko"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            # Native form posts must carry their same-origin Origin header.
            '<meta name="referrer" content="same-origin">'
            f'<title>{value(title)} | 내 가게 매니저</title><link rel="stylesheet" href="/console.css">'
            f'<header><span>내 가게 매니저 · 납품 관리</span>{nav}</header>'
            f'<main><h1>{value(title)}</h1>{body}</main></html>')


def login(csrf):
    fields = ('<label for="token">시작 터미널에 표시된 로그인 토큰</label>'
              '<input type="password" id="token" name="token" required autocomplete="off">')
    return layout('납품 관리 로그인', form('/login', '로그인', csrf, fields))


def tenants(rows, health, csrf):
    links = ''.join(f'<li><a href="/tenants/{value(row.tenant_id)}">{value(row.tenant_id)}</a> '
                    f'<span>{value(row.status)} · {value(row.plan_name)}</span></li>' for row in rows)
    listing = f'<ul class="tenants">{links}</ul>' if links else '<p>등록된 고객 환경이 없습니다.</p>'
    return layout('고객 환경', f'<p><a href="/cell">셀 상태</a> · 경고 {len(health.alerts)}건</p>{listing}', csrf)


def acceptance(report):
    return (f'<p>{value(report.outcome)} · 통과 {report.passed}건 · 실패 {report.failed}건 · 미확인 {report.unknown}건</p>'
            + table(('묶음', '점검', '대상', '판정', '내용'),
                    ((item.owner, item.check, item.subject, item.verdict, item.detail) for item in report.items)))


def tenant(view, package, runs, backups, connectors, usage, csrf):
    body = f'<p>상태 {value(view.status)} · 요금제 {value(view.plan_name)} · 셀 {value(view.cell)}</p>'
    if view.failure:
        body += f'<p>{value(view.failure)}</p>'
    body += f'<h2>패키지 리비전</h2><p>적용 리비전 {value(package.applied_revision)}</p>'
    body += table(('리비전', '식별 해시'), ((row.revision, row.digest) for row in package.revisions))
    snapshot = package.delivery_snapshot
    if snapshot:
        body += f'<p>구성 자료 {len(snapshot.summary.counts) if snapshot.summary else 0}종</p>'
    body += '<h2>인수 점검</h2>' + form(f'/tenants/{view.tenant_id}/acceptance', '인수 점검 실행', csrf)
    body += table(('실행 시간', '리비전', '결과', '통과', '실패', '미확인'),
                  ((row.checked_at, row.revision, row.outcome, row.passed, row.failed, row.unknown) for row in runs))
    body += '<h2>백업</h2>' + table(('종류', '시간', '크기(바이트)'),
                                    ((row.kind, row.taken_at, row.size_bytes) for row in backups))
    body += '<h2>연결 이름</h2>' + table(('이름',), ((name,) for name in connectors))
    body += '<h2>이번 달 모델 사용량</h2>'
    if usage is None:
        body += '<p>모델 사용 계정이 없습니다.</p>'
    else:
        body += table(('월', '호출', '사용(마이크로달러)', '예약(마이크로달러)', '한도(마이크로달러)'),
                      [(usage.period, usage.calls, usage.used_micro_usd, usage.held_micro_usd, usage.monthly_limit_micro_usd)])
    body += '<h2>기능 요청</h2>' + form(f'/tenants/{view.tenant_id}/feature-requests/collect', '기능 요청 수집', csrf)
    return layout(view.tenant_id, body, csrf)


def bundles(rows, csrf):
    return layout('판매 묶음', table(('코드', '이름', '포함 모듈'),
                                    ((row.bundle_id, row.title, ', '.join(row.modules)) for row in rows)), csrf)


def cell(health, csrf):
    body = f'<p>조회 시간 {value(health.generated_at)} · 사용량 기준 월 {value(health.period)}</p>'
    body += table(('상태', '고객 수'), sorted(health.status_counts.items()))
    body += '<h2>경고</h2>' + table(('등급', '코드', '대상', '내용'),
                                     ((row.severity, row.code, row.subject, row.message) for row in health.alerts))
    return layout('셀 상태', body, csrf)


def intake(csrf, inputs=None, options=(), review=None, errors=(), draft=None, closure=None):
    inputs = inputs or {}
    body = '<p>업무 진단 양식이나 판매 묶음 코드로 설치 예정 기능을 확인하고 초안을 내려받을 수 있습니다.</p>'
    if errors:
        body += '<ul role="alert">' + ''.join(f'<li>{value(error)}</li>' for error in errors) + '</ul>'
    body += '<form method="post" action="/intake/check">' + csrf_field(csrf)
    body += ('<label for="intake">업무 진단 양식(JSON)</label><textarea id="intake" name="intake" rows="8">'
             f'{value(inputs.get("intake", ""))}</textarea>')
    if review and review.suggestion:
        suggestion = review.suggestion
        body += f'<p>주당 기준 시간 {value(suggestion.weekly_baseline_minutes)}분</p>'
        body += '<h2>제안 묶음</h2>' + table(('묶음',), ((bundle,) for bundle in suggestion.suggested_bundles))
        if suggestion.unmatched_tasks:
            body += '<h2>대응하는 묶음이 없는 업무</h2>'
        for index, task in enumerate(suggestion.unmatched_tasks):
            selected = inputs.get(f'decision_{index}')
            choices = ''.join(f'<option{" selected" if selected == option else ""}>{value(option)}</option>' for option in options)
            body += (f'<fieldset><legend>{value(task)}</legend><label for="decision_{index}">처리 방법</label>'
                     f'<select id="decision_{index}" name="decision_{index}"><option value="">선택</option>{choices}</select>'
                     f'<label for="reason_{index}">이유</label><input id="reason_{index}" name="reason_{index}" '
                     f'value="{value(inputs.get(f"reason_{index}", ""))}"></fieldset>')
    body += ('<button type="submit">진단 양식 검사</button><h2>패키지 초안</h2>'
             '<label for="tenant">고객 식별자</label>'
             f'<input id="tenant" name="tenant" value="{value(inputs.get("tenant", ""))}">'
             '<label for="bundles">추가 판매 묶음 코드(쉼표로 구분)</label>'
             f'<input id="bundles" name="bundles" value="{value(inputs.get("bundles", ""))}">'
             '<button type="submit" formaction="/package/draft">초안 만들기</button> '
             '<button type="submit" formaction="/package/download">JSON 내려받기</button></form>')
    if draft:
        body += '<h2>패키지 구성</h2>' + table(('묶음', '자동 추가'),
                                                ((name, '예' if name in draft.added_bundles else '—') for name in draft.spec.bundles))
        body += '<h2>설치 예정 모듈</h2>' + table(('모듈',), ((name,) for name in closure.modules))
    return layout('진단과 패키지 초안', body, csrf)


_STATE = {'new': '접수', 'reviewing': '검토 중', 'planned': '추가 예정', 'done': '추가됨', 'declined': '하지 않음'}


def _status_options(values, selected=''):
    return ''.join(f'<option value="{value(code)}"{" selected" if code == selected else ""}>{value(_STATE[code])}</option>'
                   for code in values)


def feature_requests(rows, tenant, status, csrf):
    filters = (f'<form method="get" action="/feature-requests"><label for="filter-tenant">고객 식별자</label>'
               f'<input id="filter-tenant" name="tenant" value="{value(tenant or "")}"><label for="filter-status">상태</label>'
               f'<select id="filter-status" name="status"><option value="">전체</option>{_status_options(_STATE, status)}</select>'
               '<button type="submit">조회</button></form>')
    listing = ''.join(f'<li><a href="/feature-requests/{row.id}">{value(row.source.request_text)}</a> '
                      f'<span>{value(row.tenant_id)} · {value(_STATE[row.status.value])}</span></li>' for row in rows)
    return layout('기능 요청', filters + (f'<ul class="tenants">{listing}</ul>' if listing else '<p>수집한 요청이 없습니다.</p>'), csrf)


def feature_request(view, csrf):
    row = view.request
    body = (f'<h2>{value(row.source.request_text)}</h2><p>{value(row.source.reason)}</p>'
            f'<p>고객 {value(row.tenant_id)} · 상태 {value(_STATE[row.status.value])} · {value(row.source.observed_at)}</p>')
    if view.available:
        options = _status_options(tuple(state.value for state in view.available))
        fields = (f'<input type="hidden" name="expected" value="{value(row.status.value)}">'
                  f'<input type="hidden" name="request_key" value="{uuid4()}">'
                  f'<label for="status">다음 상태</label><select name="status" id="status">{options}</select>'
                  '<label for="note">이유</label><textarea id="note" name="note" maxlength="1600" rows="3"></textarea>'
                  '<label for="resolved-by">해결한 기능의 식별자</label><input id="resolved-by" name="resolved_by" maxlength="1600">')
        body += form(f'/feature-requests/{row.id}/status', '상태 변경', csrf, fields)
    body += '<h2>변경 이력</h2>' + table(('변경 시간', '이전 상태', '새 상태', '이유', '해결 기능'),
                                       ((event.changed_at, _STATE[event.previous.value], _STATE[event.status.value],
                                         event.note, event.resolved_by) for event in view.history))
    return layout(f'기능 요청 {row.id}', body, csrf)
