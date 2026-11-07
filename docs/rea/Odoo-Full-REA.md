# Odoo Community 20.0 전체 프로젝트 역설계

2026년 11월 5일 · `odoo/odoo` · `20.0` · `f6229ff5157fc3d417d3b326e1abe0dea1bf93a1`

**Odoo의 업무 동작을 결정하는 단위는 한 DB에 설치한 모듈 조합입니다.** 예를 들어 판매주문을 확정하면 재고 상품은 출고 수요로, 주문생산 품목은 생산오더로, 서비스는 프로젝트 작업으로 이어질 수 있습니다. 판매주문 코드는 확정 지점을 제공하고, 재고·생산·프로젝트 모듈이 그 지점에 각자 처리를 붙입니다. 그래서 주문 화면 하나를 이해하려면 그 DB에서 누가 주문 모델을 확장하는지, 어떤 권한으로 실행하는지, 결과가 어느 문서에 남는지를 함께 봐야 합니다.

| 찾으려는 내용 | 열어볼 자료 |
|---|---|
| 특정 모듈의 역할, 의존하는 모듈, 확장 모델, 뷰·권한·테스트 파일 | [663개 전체 모듈 지도](Odoo-Module-Atlas.html) |
| CRM·판매·상점·구매·제조·회계·서비스·인사·마케팅·협업이 이어지는 방식 | [업무 영역별 상세 분석](Odoo-Business-Flows.md) |
| 실제 상품의 판매부터 부분 입고까지 DB 수량과 실패 복구 | [매장 운영 실행 사례](Odoo-REA.md) |
| 조사한 파일·모듈의 원자료, 설치 DB와 시험 결과 | [정적 조사 결과](evidence/full/inventory.json) · [설치 DB 조회](evidence/full/runtime-registry.json) · [실행 로그 발췌](evidence/full/upstream-tests.txt) |

## 1. 프로젝트 전체에서 무엇을 조사했나

공식 Community 저장소의 위 커밋을 기준으로 작업했습니다. 모든 Git 추적 경로를 열거하고 663개 모듈의 선언 전체를 읽었습니다. 전체 Python 파일은 구문 트리로 분석하고 XML은 파싱했습니다. 그 위에서 공통 런타임과 업무 영역별 상태 변경 코드를 직접 따라갔습니다. 배포 바이너리 디컴파일 대신 공개 소스와 같은 코드의 로컬 실행을 근거로 사용했습니다. [공식 커밋](https://github.com/odoo/odoo/commit/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1) · [집계 스크립트](evidence/full/scan.py)

| 조사 단위 | 확인한 범위와 해석 |
|---|---|
| 추적 파일 | 50,866개입니다. 그중 21,010개가 번역 파일(`.po`, `.pot`)입니다. 경로 수만으로 업무 규모를 추정하면 번역 비중이 크게 반영됩니다. |
| Python·XML·JS | Python 9,529개 전부를 구문 분석했습니다. XML은 6,099개 중 6,095개를 일반 XML 파서로 읽었습니다. 나머지 4개는 모두 테스트 경로에 있는 빈 문서 또는 잘못된 XML 예제입니다. JS/MJS 6,796개는 경로와 소속을 집계하고 웹 클라이언트·POS·시험 도구의 주요 구현을 별도로 읽었습니다. |
| 모듈 | `addons/` 아래 647개, `odoo/addons/` 아래 16개입니다. 선언에 `application=True`가 있는 모듈은 34개, `l10n_`으로 시작하는 현지화 계열은 234개입니다. 이 두 값은 서로 다른 분류 기준입니다. |
| 의존 관계 | 선언된 직접 의존 관계는 1,385개입니다. 대상 이름이 모두 이 커밋 안에서 해석됐고 해당 그래프에 순환이 없었습니다. 외부 Python 패키지·장치·결제사 서비스는 이 그래프의 대상 밖입니다. |
| 자동 설치 | 자동 설치 선언이 406개입니다. 260개는 불리언 `True`, 146개는 설치를 촉발할 의존 모듈 목록을 지정합니다. `iot_drivers`에는 `installable=False`가 선언돼 있습니다. [선언 해석 코드](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/modules/module.py) |
| 시험 규모 | 모듈 안의 `tests/` 경로에서 이름이 `test_`로 시작하는 Python 함수·메서드 18,649개를 셌습니다. JS 시험·브라우저 투어, 동적으로 수집되는 사례와는 집계 방식이 다릅니다. 이번 실행 결과는 6절에 따로 적었습니다. |

**소스 전체와 설치 DB는 규모와 의미가 다릅니다.** 시험 DB에는 의존성을 포함해 모듈 134개가 설치됐고, 모델 메타데이터 642개, 필드 13,610개, 접근 규칙 1,166행, 활성 예약 작업 정의 39개가 등록됐습니다. 같은 DB의 `sale.order`는 필드 161개, `account.move`는 213개, `mrp.production`은 128개였습니다. 시험 중 주기적 cron 스레드는 꺼 두었고 예약 작업은 지정한 시험에서 직접 호출했습니다. [실제 DB 조회 결과](evidence/full/runtime-registry.json)

## 2. 저장소와 의존 구조

| 경로 | 설계에서 맡는 일 |
|---|---|
| `odoo/cli`, `odoo/service`, `odoo/http` | 명령행에서 서버·셸·DB 도구를 시작합니다. HTTP 요청을 올바른 DB와 컨트롤러로 보내고 HTTP·예약 작업 프로세스를 운영합니다. |
| `odoo/modules`, `odoo/orm`, `odoo/api`, `odoo/fields`, `odoo/models`, `odoo/sql_db.py` | 모듈을 순서대로 읽고 레지스트리를 구성합니다. Python 모델 API를 트랜잭션·캐시·PostgreSQL 쿼리와 연결합니다. |
| `odoo/addons/base` | 사용자·회사·접근 규칙·메뉴·뷰·리포트·서버 액션·예약 작업·첨부파일의 기본 모델입니다. `odoo/addons/`의 나머지 15개는 이 커밋에서 모두 `test_` 계열입니다. |
| `addons/` | 회계·판매·재고 같은 업무 앱, 앱 사이를 연결하는 모듈, 웹 프레임워크, 국가별 규칙, 외부 서비스 어댑터와 시험용 모듈이 함께 있습니다. |
| `odoo/tests`, `odoo/upgrade_code`, `setup/`, `debian/` | 시험 실행기와 코드 변환 도구, 배포 패키지·WSGI 예시·IoT 이미지 제작 도구를 포함합니다. 코드 변환 명령과 실제 DB 마이그레이션은 경로가 다릅니다. |
| `doc/`, `skills/`, `.github/` | 이 커밋의 `doc/`에는 기여자 계약 자료가 있고, `skills/`에는 코드·보안·웹 리뷰 등 개발자용 지침이 있습니다. 제품 기능을 파악할 때는 업무 코드와 모듈 선언을 우선했습니다. |

**어느 모듈을 바꾸면 영향 범위가 큰가.** `account`를 직접 의존하는 모듈은 158개, `point_of_sale`은 48개, `mail`은 44개, `account_edi_ubl_cii`는 41개입니다. 모델 확장 대상을 기준으로 세면 양상이 달라집니다. `res.partner`를 상속·확장 대상으로 선언한 모듈은 125개, `account.move`는 121개, `sale.order`는 46개입니다. 전자는 설치 영향 범위, 후자는 같은 데이터와 동작에 개입할 후보를 찾을 때 쓰는 수치입니다. 특정 필드를 변경할 때는 선언 수에서 끝내지 않고 실제 설치 모듈과 호출처를 좁혀야 합니다. [모듈별 정방향·역방향 의존과 모델 집계](evidence/full/inventory.json)

**연결 모듈을 읽으면 앱의 경계가 보입니다.** `sale_stock`은 `sale`과 `stock_account`를, `sale_mrp`는 `mrp`와 `sale_stock`을 직접 요구합니다. `sale_project`는 `sale_management`, `sale_service`, `project_account`를 요구합니다. `website_sale`의 선언에서는 직접 의존 8개가 내부 의존을 따라가면 서로 다른 33개 모듈로 늘어납니다. 한편 매장 POS의 재고 연결인 `pos_stock`은 POS와 재고 회계가 모두 설치되는 경우에 활성화됩니다. [판매·출고 연결](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale_stock/__manifest__.py) · [판매·제조 연결](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale_mrp/__manifest__.py) · [판매·프로젝트 연결](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale_project/__manifest__.py) · [온라인 상점](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/website_sale/__manifest__.py) · [POS 재고](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/pos_stock/__manifest__.py)

### 기술 구성과 의존 경계

서버의 기반은 Python과 PostgreSQL이며 이 버전의 최소 요구 사항은 Python 3.12와 PostgreSQL 16입니다. HTTP·라우팅에는 Werkzeug, PostgreSQL 연결에는 psycopg2, XML 처리에는 lxml, 스타일 빌드에는 libsass가 쓰입니다. 웹 클라이언트는 Owl을 사용합니다. 같은 Python 소스에서도 운영체제와 Python 버전에 따라 설치 라이브러리가 달라져, 이번 재현은 Windows용 요구 사항과 Python 3.12.10으로 고정했습니다. [버전 조건](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/release.py) · [패키지 조건](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/requirements.txt) · [Owl 부팅](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/web/static/src/start.js)

정적 의존 그래프가 답하는 질문은 “무슨 모듈을 먼저 설치해야 하나”입니다. HTTP로 실제 호출된 메서드, ORM 상속으로 실행되는 다음 구현, 공급처 API의 도달 가능성은 각각 별도의 증거가 필요합니다. 예를 들어 링크된 33개 선행 모듈을 알아도 상점 결제 성공을 보장하지 않습니다. 아래에서는 정적 의존, 설치 DB의 메타데이터, 업무 시험과 브라우저 관찰을 나눠 사용했습니다.

## 3. 클릭 한 번이 DB까지 가는 경로

1. **DB에 맞는 모델을 조립합니다.** 레지스트리가 모듈 그래프를 읽고 설치·갱신 상태에 따라 모델 등록, 스키마 초기화, 데이터 적재와 마이그레이션을 진행합니다. `_name`은 모델 이름, `_inherit`은 기존 모델의 동작 확장이나 상속에 쓰입니다. `_inherits`는 연결된 다른 레코드의 필드를 위임해 노출합니다. 이 때문에 소스 파일 하나에 보이는 필드 집합과 실제 DB의 모델 필드 집합이 다를 수 있습니다. [모듈 그래프](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/modules/module_graph.py) · [로더](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/modules/loading.py#L115) · [모델 조립](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/orm/model_classes.py)
2. **요청에 사용할 DB와 인증 규칙을 정합니다.** HTTP 라우터는 정적 파일, DB가 필요 없는 요청, DB 업무 요청을 구분합니다. DB에 연결하는 경로에서는 설치된 `ir.http`의 인증·사전 처리·디스패치·사후 처리를 거칩니다. 웹 클라이언트의 모델 호출은 `/web/dataset/call_kw`, 외부용 JSON-2는 별도 컨트롤러를 통해 공개 메서드를 호출합니다. [라우터](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/http/router.py#L377) · [인증과 디스패치](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/http/router.py#L586) · [웹 RPC](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/web/controllers/dataset.py#L28) · [외부 API](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/rpc/controllers/json2.py#L48)
3. **업무 메서드는 사용자와 문맥이 붙은 레코드 집합에서 실행됩니다.** `Environment`에는 DB 커서, 사용자, 실행 문맥과 권한 상승 여부가 담깁니다. ORM은 필드 조회를 모아서 처리하고, 수정으로 영향받은 계산 필드를 관리합니다. SQL로 중간 값을 대조할 때는 지연된 쓰기와 재계산을 먼저 반영해야 합니다. 앞선 재고 사례에서는 `env.flush_all()` 후 같은 트랜잭션에서 재고 합계를 읽었습니다. [환경·flush](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/orm/environments.py#L387) · [필드 조회](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/orm/models.py#L3098) · [계산 대상 갱신](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/orm/models.py#L6278) · [실행 코드](evidence/store_flow.py)
4. **한 요청의 변경을 커밋하거나 되돌립니다.** HTTP의 재시도 래퍼는 직렬화 충돌 등 정해진 DB 예외에서 롤백하고 다시 시도하며, 기본 시도 상한은 5회입니다. 외부 효과는 별도로 설계해야 합니다. 실제로 버스 알림은 알림 행이 커밋된 뒤 `NOTIFY`를 보내고, 결제 진입점은 같은 주문을 동시에 처리할 때 DB 행 잠금을 사용합니다. [HTTP 재시도](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/http/retrying.py) · [커밋 후 알림](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/bus/models/bus.py#L139) · [결제 진입점의 잠금](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/website_sale/controllers/payment.py#L24)

### 같은 화면에서 서로 다른 사용자가 보는 것

이 버전의 접근 제어 모델은 `ir.access`입니다. 레코드는 대상 모델, 그룹, CRUD 작업과 허용할 레코드 조건을 가집니다. 그룹이 있는 행은 권한을 부여하고, 그룹이 없는 행은 제한을 겁니다. 적용되는 권한 조건은 하나라도 충족하면 되지만, 적용되는 제한 조건은 모두 충족해야 합니다. 모델은 작업별 접근 도메인을 만들고 포털은 문서별 접근 토큰을 검사하는 경로도 제공합니다. 프로젝트 공유 시험에서는 포털 사용자가 접근할 수 있는 작업과 그 작업 담당자의 신원을 볼 수 있는 범위가 달랐습니다. [권한 모델](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/addons/base/models/ir_access.py#L129) · [권한 합성](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/addons/base/models/ir_access.py#L499) · [ORM 접근 도메인](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/orm/models.py#L3603) · [포털 문서 접근](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/portal/controllers/portal.py#L1090) · [공유 시험](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/project/tests/test_project_sharing.py#L556)

DB 선택, 회사 접근, 창고 선택은 별도의 결정입니다. 한 DB에 여러 회사가 있을 수 있고 같은 회사 안에 여러 창고·POS가 있을 수 있습니다. 실제 시험에서 회사 A와 B의 판매주문에는 각각 다른 창고가 선택됐습니다. 이 시험이 모든 권한 조합의 회사 간 격리를 입증하는 것은 아닙니다. [창고 선택 시험](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale_stock/tests/test_sale_stock_multicompany.py#L35) · [창고·위치 규칙](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/stock/security/ir.access.csv)

## 4. 웹·알림·자동화가 업무 모델을 쓰는 방식

| 영역 | 메커니즘과 운영상 의미 |
|---|---|
| 직원용 웹 클라이언트 | `main.js`가 Owl 웹 클라이언트를 시작합니다. 앱은 플러그인 준비를 기다린 뒤 루트 컴포넌트를 붙입니다. 액션·뷰·ORM 호출은 레지스트리로 확장합니다. 화면에 컬럼을 더하거나 버튼의 동작을 찾을 때는 XML 원본 뷰와 상속된 뷰, 액션, 서버 메서드를 이어 확인해야 합니다. [부팅](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/web/static/src/main.js) · [플러그인 준비](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/web/static/src/env.js#L112) · [뷰 합성](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/addons/base/models/ir_ui_view.py#L1063) · [액션 플러그인](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/web/static/src/webclient/actions/action_plugin.js) |
| 공개 사이트·포털·상점 | 공개 상품 페이지와 로그인한 직원 화면은 서로 다른 진입점을 가집니다. 상점에서는 장바구니·가격·결제 단계의 서버 검사를 거칩니다. 링크나 화면의 버튼만으로 금액·주문 유효성을 신뢰할 수 없습니다. [상점](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/website_sale/controllers/main.py#L316) · [결제 직전 검사](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/website_sale/controllers/payment.py#L24) |
| 업무 기록과 알림 | `mail.thread`는 문서 메시지와 수신자를 처리하고 받은편지함·이메일 등으로 분기합니다. `bus.bus`의 실시간 알림은 화면을 갱신하는 경로입니다. 업무 문서에 메시지가 생긴 사실, 클라이언트에 알림을 보낸 사실, 외부 이메일이 전달된 사실은 따로 추적합니다. [메시지 분기](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/mail/models/mail_thread.py#L3484) · [메일 큐](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/mail/models/mail_mail.py#L229) · [실시간 전달](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/bus/models/bus.py#L92) |
| 예약 작업 | `ir.cron`은 DB에서 실행할 작업을 고르고 `SKIP LOCKED`로 다른 작업자가 이미 잡은 행을 건너뜁니다. 처리한 양과 남은 양을 보고하는 경로, 연속 실패 수와 기간에 따라 일정을 비활성화하는 경로가 있습니다. 업무 메서드가 중간 커밋을 했다면 다음 실행은 처리한 범위를 고려해야 합니다. [작업 획득](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/addons/base/models/ir_cron.py#L311) · [실패 처리](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/addons/base/models/ir_cron.py#L574) · [진척 커밋](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/addons/base/models/ir_cron.py#L872) |
| 업무 자동화 | `base_automation`이 레코드 변경·시간·웹훅 조건에서 서버 액션을 실행합니다. 한 실행 문맥에서 같은 규칙이 같은 레코드에 반복 적용되는 것을 막고, 감시 필드 변경 여부를 검사합니다. 등록된 규칙을 읽을 권한과 그 규칙을 발동시키는 업무 권한은 다를 수 있습니다. 이 조합을 실제 회귀 시험에서 확인했습니다. [규칙 실행](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/base_automation/models/base_automation.py#L759) · [제한된 사용자 시험](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/base_automation/tests/test_automation.py#L50) |
| 보고·첨부·가져오기 | QWeb 뷰·보고서, 첨부파일 저장, 스프레드시트가 각자 다른 결과물을 소유합니다. 가져오기는 컬럼 매핑·변환·검증을 거쳐 ORM으로 들어가며 `dryrun` 경로가 있습니다. 보고서 파일, 대시보드 계산 값, 원장 전표 중 어느 것을 대조할지 먼저 정해야 합니다. [보고서](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/addons/base/models/ir_actions_report.py#L677) · [첨부 저장](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/addons/base/models/ir_attachment.py#L145) · [가져오기](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/base_import/models/base_import.py#L1534) · [스프레드시트](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/spreadsheet/models/spreadsheet_mixin.py) |

## 5. 운영과 변경에서 주의할 경계

- **배포 단위와 복구 단위.** 서버는 스레드, prefork, 이벤트 처리용 실행 경로를 갖습니다. 이번 Windows 검증은 단일 소스 서버와 별도 PostgreSQL을 사용했습니다. 첨부파일을 파일 저장소에 쓰는 구성이라면 DB와 파일 저장소를 같은 시점으로 복원해야 합니다. Odoo의 ZIP 복원 경로는 SQL과 `filestore/`를 따로 읽어 복원합니다. [서버 모드](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/service/server.py#L1558) · [백업·복원](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/modules/db.py)
- **업그레이드와 확장 순서.** 모듈 마이그레이션에는 `pre`, `post`, `end` 단계가 있습니다. Python 메서드 확장뿐 아니라 데이터·상속 뷰·보안 정의가 설치 순서에 따라 합쳐집니다. 예를 들어 20.0 트리에는 옛 권한 표현을 변환하는 코드 변환 스크립트도 있습니다. 확장 모듈의 단위 시험과 고객의 설치 조합에서 하는 업그레이드 시험은 서로 다른 위험을 다룹니다. [마이그레이션](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/modules/migration.py#L150) · [접근 규칙 변환](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/upgrade_code/19.4-00-ir-access.py)
- **재시도와 중복 효과.** 같은 POS 주문을 순서대로 다시 보내는 경우, 두 결제 요청이 동시에 들어오는 경우, 공급처에 이미 보냈는데 응답이 끊긴 경우는 각각 다른 문제입니다. 이 프로젝트에서도 UUID 고유 제약, DB 행 잠금, 결제사 응답 검증이 서로 다른 위치에 있습니다. 이번 재전송 시험을 모든 외부 호출의 중복 방지 보장으로 확대할 수 없습니다. [POS 고유 제약](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/point_of_sale/models/pos_order.py#L338) · [상점 결제 잠금](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/website_sale/controllers/payment.py#L24) · [결제 결과 처리](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/payment/models/payment_transaction.py#L961)
- **현지화와 외부 연동.** 한국 모듈에는 증빙 유형·전자문서 번호·계정·세금 템플릿이 있고, 토스페이먼츠에는 실제 승인 API를 호출하는 별도 어댑터가 있습니다. 이번에 확인한 한국 회계 모델 동작, 외부 PG에서 실제로 승인되는지, 고객의 세무 요건이 충족되는지는 별도의 검증 대상입니다. [한국 회계](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/l10n_kr/models/account_move.py) · [한국 판매](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/l10n_kr_sale/models/sale_order.py) · [토스페이먼츠 연결](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/payment_toss_payments/controllers/main.py)
- **판단과 실행을 구분할 때.** 이 조사에서 확인한 보충·제조·휴가·마케팅 자동화는 주로 설정한 규칙, 계산식, 현재 레코드 상태로 분기했습니다. Store OS가 활용할 수 있는 부분은 주문·출고·입고·전표 같은 실제 결과와 상태를 연결하는 방식입니다. 여러 목표 중 무엇을 먼저 할지, 실패했을 때 거래처나 계획을 바꿀지 같은 Agent 판단은 이번 Odoo 시험의 검증 대상 밖입니다. 저장소의 `skills/`와 `setup/sandboxing/`은 개발 보조 자료입니다. [자동화 구현](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/base_automation/models/base_automation.py#L759) · [개발 도구의 용도](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/setup/sandboxing/README.md)

## 6. 직접 실행해 검증한 범위

Windows, Python 3.12.10, 같은 커밋의 Odoo 20.0, 별도 Docker의 PostgreSQL 16.15를 사용했습니다. 예제 DB `odoo_full_rea`에서 대표 회귀 테스트 14개를 선택해 **14개 통과, 실패 0개, 오류 0개**를 확인했습니다. 아래 결과는 Odoo가 제공하는 테스트의 입력과 검증문을 읽고 이번 실행 로그와 대조한 것입니다. 이전 매장 분석에서 통과한 3개는 이번 14개와 별도로 기록했습니다. [이번 실행 로그](evidence/full/upstream-tests.txt) · [지난 매장 시험 로그](evidence/upstream-tests.txt)

| 시험 영역 | 이번 실행이 확인한 것 |
|---|---|
| 예약 작업·자동화 (2) | 예약 작업 직접 실행. 제한된 사용자가 규칙을 읽을 수 없어도 허용된 레코드 변경으로 설정한 액션이 발동하는 경우. |
| CRM·회사별 판매 (2) | CRM 전환에서 거래처를 생성·연결하고 판매주문 입력 액션을 반환. 회사별 판매주문의 기본 창고 선택. |
| 제조 (2) | 단위가 다른 자재를 사용한 주문생산과 상·하위 생산오더 연결. 원자재 로트와 완제품·부산물 로트 사이의 추적. |
| 서비스·포털 (2) | 서비스 상품 설정별 프로젝트·작업 생성과 주문 행 연결. 포털에서 공유 작업의 담당자 정보가 제한되는 경우. |
| 인사 (1) | 한도가 있는 휴가의 신청·승인·거절에 따른 잔여량 변화. |
| 온라인 판매·결제 (2) | 가격표 재계산 후 금액이 0이 되어 판매 조건을 위반하면 결제를 중단하고 장바구니로 복귀. 데모 결제사의 성공 응답이 거래 상태를 `done`으로 변경. |
| 회계·한국 현지화 (3) | 여러 전표 행의 완전 대사. 세금 잠금일 이후 증빙 유형 변경 거절. 복사·역분개 시 원래 전자문서 번호를 재사용하지 않음. |

**두 번째 설치 조합에서 6개를 더 실행했고 모두 통과했습니다.** 같은 DB에 캠페인·근태·경비·설문·수리·데이터 정리 모듈을 추가했습니다. 의존성을 포함해 설치 모듈이 134개에서 160개로 늘었고 모델은 642개에서 691개로 늘었습니다. 근태 시간 중복, 자기 경비 승인 제한, 메일링 연락처 중복, 설문 부분 점수, 수리 상태 전이, 데이터 보관을 확인했습니다. 이번 전체 조사에서 직접 실행한 고유 회귀 시험은 **20개**입니다. [2차 실행 로그](evidence/full/additional-tests.txt) · [2차 DB 조회](evidence/full/runtime-expanded.json)

**브라우저와 DB도 대조했습니다.** 직원 로그인 후 Sales 목록에서 주문 `S00046`을 열었습니다. 화면의 Sales Order 상태와 총액 USD 57,500.00이 같은 주문의 DB 상태·통화·금액과 일치했습니다. 로그인 때 Odoo의 예제 회사 정보 자동 보강 서비스도 한 차례 외부 호출과 응답을 기록했습니다. [주문 화면](evidence/full/demo-sales-order.png) · [DB 기록](evidence/full/browser-order.json) · [서버 로그](evidence/full/browser-http.txt)

재현 입력과 실제·대역의 경계는 [실행 환경 및 화면 기록](evidence/full/verification.md)에 정리했습니다. 이 조사에서는 Community 소스 전체를 구조적으로 조사하고 대표 업무를 실행했습니다. Enterprise 비공개 모듈, 663개 각각의 설치·실행, 전체 테스트 스위트, 동시 접속 부하, 실물 장치·기관·결제사 거래, 운영 환경의 복원 성능은 실측 범위 밖입니다.
