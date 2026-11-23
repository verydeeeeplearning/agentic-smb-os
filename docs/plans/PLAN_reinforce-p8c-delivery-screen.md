# 구현 계획: P8c 납품 화면과 기능 요청 목록

**상태**: 로컬 완료
**시작일**: 2026-11-21
**최종 수정일**: 2026-11-20
**상위 문서**: [구현 설계](../design/b2b-custom-package/implementation-design-20261120.md) 6절 P8c, [보강 계획 목록](PLAN_reinforce-index.md)

**중요 지침**: 각 단계를 마칠 때마다 아래 순서를 지킵니다.

1. 완료한 작업의 체크박스를 표시합니다.
2. 품질 게이트의 검증 명령을 모두 실행합니다.
3. 품질 게이트 항목이 모두 통과했는지 확인합니다.
4. '최종 수정일'을 갱신합니다.
5. '메모와 배운 점'에 결과와 계획과 다른 점을 기록합니다.
6. 그 뒤에만 다음 단계로 넘어갑니다.

품질 게이트를 건너뛰거나 실패한 상태로 다음 단계를 시작하지 않습니다.

## 1. 개요

### 1.1 배경

공급사 납품 담당(UX 문서의 P6)은 진단, 패키지 구성, 고객 환경 생성, 인수 점검을 모두 명령줄과 JSON 파일로 합니다(X9, `docs/design/b2b-custom-package/ux-direction-20261120.md:118`, 납품 절차서의 전체 순서 `docs/implementation/b2b-custom-package/delivery-runbook.md:13-21`). control plane의 명령 43개는 `saas/infrastructure/cli.py` 1개 파일에 있고, 진단과 초안 명령과 같은 진입점에 고객 지우기(`cli.py:47`), 복원(`cli.py:41`), 업그레이드(`cli.py:44`), 백업 정리(`cli.py:43`), 비밀 출력(`cli.py:55`)이 함께 있습니다. 따라서 명령 이름이나 인자를 잘못 적는 실수가 위험한 명령으로 이어질 수 있고, 납품 담당이 바뀔 때마다 명령과 JSON 형식을 다시 익혀야 합니다.

설계 문서 5.20절은 납품 화면을 '묶음 선언과 진단 양식이 생긴 뒤, 기존 use case를 부르는 web 어댑터'로 만들고, loopback 주소에서만 접속할 수 있게 하며, 지우기, 복원, 업그레이드, 비밀 보기 같은 위험한 명령은 명령줄에만 남긴다고 정했습니다(`docs/design/b2b-custom-package/implementation-design-20261120.md:545`). 진단 양식 `intake.json`과 `BusinessIntake`, 명령 `intake-validate`와 `package-draft --intake`는 P1에서 만들고(`implementation-design-20261120.md:585`), 묶음 선언은 P8a에서 만듭니다(`implementation-design-20261120.md:639`). 이 계획은 두 결과를 화면으로 제공합니다.

또한 설계 5.8절 4번은 제작 대화에서 제품이 할 수 없는 요구(`unsupported`)를 '공급사 기능 요청 목록 기록'에 남긴다고 정했습니다(`implementation-design-20261120.md:373`). 고객 주도 구성 문서는 공급사가 이 목록을 보고 새 단계 종류, 새 도구, 새 묶음을 추가하고(`docs/design/b2b-custom-package/customer-driven-configuration-20261120.md:196-198`), 공통 기능으로 추가된 수를 분기마다 확인한다고 적었습니다(`customer-driven-configuration-20261120.md:321`). 반면 2026-11-20 코드에는 기능 요청 기록이 없고, 기존 Studio 제작은 `unsupported`를 결과 종류 1개로만 저장합니다(`custom_addons/agentic_smb_replenishment/models/studio_authoring.py:234-235`). 따라서 공급사가 여러 고객의 기능 요청을 한곳에서 보고 처리 상태를 관리하는 화면이 필요합니다.

### 1.2 목표

- 납품 담당이 PC 브라우저에서 진단 양식을 글 상자에 붙여넣어 검사하고, 오류, 묶음 제안, 대응되지 않은 요청, 주당 다시 적는 시간(기준 값)을 확인할 수 있습니다.
- 납품 담당이 같은 화면에서 진단 양식이나 묶음 목록으로 패키지 초안을 만들고, 초안을 검사하고, JSON 파일로 내려받을 수 있습니다.
- 납품 담당이 판매 묶음 목록, 고객 환경 목록과 상세(상태, 패키지 revision, 인수 점검 기록, 백업 목록, 연결 이름, 모델 사용량), 셀 상태를 화면에서 조회하고, 인수 점검을 화면에서 실행할 수 있습니다.
- 공급사가 고객 DB의 기능 요청 기록을 제어 DB로 수집하고, 고객과 상태로 조회하고, 상태를 바꾸고, 변경 기록을 볼 수 있습니다.
- 화면은 127.0.0.1과 ::1에서만 접속할 수 있고, 위험한 명령을 제공하지 않으며, 어떤 응답에도 비밀 값을 넣지 않습니다.
- 화면은 use case만 부르고 업무 규칙을 두지 않습니다. 화면에서 한 일과 명령줄에서 한 일은 같은 use case를 거쳐 같은 기록을 남깁니다.

### 1.3 범위 밖

- **국내 외부 서비스 조사(I23).** 코드를 만들지 않으므로 이 계획에 넣지 않고, 별도 조사 문서 1개로 처리합니다(`implementation-design-20261120.md:643`). 조사 문서는 아직 만들지 않았습니다(`docs/plans/PLAN_reinforce-index.md:34`).
- **위험한 명령의 화면.** 지우기, 복원, 업그레이드, 백업 정리, 비밀 보기, 비밀 키 명령, 정지와 재개, service key 교체는 화면에 두지 않고 명령줄에만 둡니다(3.3절 표). 이 결정은 다음 버전에서도 유지합니다.
- **고객 DB나 비용을 바꾸는 명령의 화면.** 고객 환경 생성(`provision`), 패키지 적용(`package-apply`), 요금제 변경, 연결 등록, 재고 보충 등록, 시험 실행, 백업 만들기, 모델 예산 변경은 이번 계획에서 명령줄에 그대로 둡니다. 화면에 옮길지는 첫 고객 납품 뒤에 따로 정합니다(3.3절 표의 '명령줄 유지').
- **원격 접속과 여러 사용자.** 화면은 loopback 전용이므로, 같은 컴퓨터의 납품 담당 1명만 가정합니다. 사용자별 계정과 권한은 만들지 않습니다.
- **P8b 결과의 화면.** 업그레이드 계획(`upgrade-plan`)과 고객 구성 자료 요약(`config_summary.py`)은 P8b에서 만듭니다(`implementation-design-20261120.md:640`). P8b가 이 계획보다 먼저 끝나면 2단계의 읽기 화면에 더할 수 있고, 그렇지 않으면 다음 버전으로 넘깁니다(4.2절).
- **`intake-seed-rules`.** 진단 양식의 답으로 규칙 값의 제안 revision을 만드는 명령은 P3 뒤에 만들고(`implementation-design-20261120.md:545`), 고객 DB에 기록을 만들므로 명령줄에 둡니다.
- **기능 요청을 만드는 쪽.** 제작 대화의 `unsupported` 항목을 기능 요청 기록으로 만드는 일은 P5의 범위입니다(설계 5.8절 4번과 시험, `implementation-design-20261120.md:373,377`). 다만 이 계획을 시작할 때 P5가 기록을 만들지 않았으면, 4단계에서 최소한의 기록 모델과 기존 Studio 제작의 연결을 만듭니다(4단계 작업 4.8~4.10).
- **기능 요청 상태를 고객에게 알리는 기능.** 공급사의 처리 상태는 제어 DB에만 저장하고 고객 DB에 다시 쓰지 않습니다.

### 1.4 성공 기준

- [ ] 납품 담당이 화면에서 진단 양식(`intake.json`)을 붙여넣어 검사하고, 오류, 묶음 제안, 대응되지 않은 요청, 주당 기준 시간을 확인함. 같은 파일에 대해 화면 결과와 `intake-validate` 출력이 같음(비교 시험).
- [ ] 납품 담당이 화면에서 진단 양식으로 패키지 초안을 만들고 JSON 파일로 내려받음. 내려받은 파일이 `package-validate`를 통과하고, 같은 입력의 `package-draft --intake` 결과와 digest가 같음.
- [ ] 화면이 127.0.0.1, ::1, `localhost` 밖의 주소로는 시작되지 않음(시작 거절 시험). 다른 `Host` 머리글의 요청, 다른 출처(`Origin`)의 POST, 로그인 token이 없는 요청이 모두 거절됨.
- [ ] 위험한 명령(지우기, 복원, 업그레이드, 백업 정리, 비밀 보기, 비밀 키 명령 3개, 정지, 재개, service key 교체)이 화면 경로 목록에도, 화면에 넘기는 use case 목록에도 없음(경로 목록 시험, 주입 목록 시험, 소스 검사 시험).
- [ ] 모든 화면 경로의 응답 본문과 머리글에 비밀 값(관리자 비밀번호, service key, 연결 key, gateway token, 화면 로그인 token)이 나타나지 않음(전체 경로 시험).
- [ ] 고객 DB의 기능 요청 기록이 제어 DB로 수집되고, 다시 수집해도 같은 기록이 2번 생기지 않음.
- [ ] 납품 담당이 기능 요청 목록을 고객과 상태로 조회하고, 상태를 바꾸고(필요한 경우 메모 포함), 변경 기록을 확인함. 같은 요청 키로 2번 보내도 1번만 바뀜.
- [ ] 고객 환경 목록과 상세, 묶음 목록, 셀 상태가 화면에 나오고, 같은 정보의 명령줄 출력과 값이 같음.
- [ ] saas 구조 시험이 `saas/infrastructure`의 하위 폴더까지 검사하고 통과함.
- [ ] 전체 회귀 통과: `saas/` 시험, `dev/smb_os` 시험, Odoo 시험(Windows와 Docker)이 시작 시점의 기준 수 이상(`de8cd22e` 기준 1400개, 846개, 1042개에 P1, P8a의 증가분을 더한 수).
- [ ] 실제 브라우저에서 PC 폭과 375px 폭으로 주요 화면 5개(로그인, 고객 목록, 고객 상세, 진단 양식과 초안, 기능 요청 목록)를 확인함.
- [ ] 납품 절차서(`delivery-runbook.md`)에 화면 시작 방법과 화면으로 하는 단계가 추가됨.

## 2. 조사한 사실 (2026-11-20)

| 항목 | 사실(`경로:줄`) |
|---|---|
| 명령 수와 위치 | 명령 43개가 `saas/infrastructure/cli.py`의 parser 1개에 있습니다(`cli.py:114-267`). 사용법 설명은 `cli.py:3-55`에 있습니다. |
| 비밀 출력 | 비밀을 출력하는 명령은 `reveal-secret` 1개이고, `main`이 `_run`보다 먼저 따로 처리합니다(`cli.py:60`, `cli.py:458-464`). 연결 key는 명령 인자가 아니라 표준 입력으로만 받고, 암호화 저장소가 아니면 거절합니다(`cli.py:291-309`). |
| CLI의 직접 읽기 | `package-show`, `acceptances`, `list`, `show`, `backups`는 use case를 거치지 않고 `plane.registry`와 `tenant_support`의 도움 함수를 직접 부릅니다(`cli.py:355-364`, `cli.py:379-380`, `cli.py:404`, `cli.py:408`). |
| 패키지 초안 | `package-draft`는 `DraftPackage` use case를 부르고, `--out`이 있을 때만 새 파일을 씁니다(`cli.py:346-350`). 기존 파일은 바꾸지 않습니다(`composition.py:287-290`). `DraftPackage`는 아무것도 저장하지 않습니다(`saas/application/draft_package.py:1-20`). |
| 묶음 목록 | `ListBundles`가 묶음마다 모듈, 도구 묶음, 연결, workflow, 선행 묶음, 설치 단계, 인수 점검 이름을 반환합니다(`draft_package.py:23-31`, `saas/application/dtos.py:379-390`). |
| 기존 HTTP 서버 | model gateway는 표준 라이브러리 `http.server.ThreadingHTTPServer`로 만들었습니다(`saas/infrastructure/model_gateway_server.py:8`, `:46`). loopback 주소가 아니면 `allow_remote=True` 없이는 시작을 거절합니다(`model_gateway_server.py:19`, `:41-44`). 본문 길이를 제한하고(`:119-130`), 기록에는 method와 경로만 남기며(`:160-161`), 예상하지 못한 예외는 원인을 숨긴 일반 문구로 답합니다(`:154-156`). |
| 의존 패키지 | control plane이 실행되는 `.venv-smb-agent`의 의존 목록은 langchain, langgraph, psycopg, requests뿐입니다(`dev/smb_os/requirements-agent.in:1-7`). Jinja2와 Werkzeug는 Odoo의 의존 목록에만 있습니다(`requirements.txt:20`, `:58`). 따라서 화면은 표준 라이브러리로 만들어야 새 패키지가 생기지 않습니다. 이 환경은 Python 3.12.10이고(2026-11-20 확인), 표준 라이브러리 `cgi`는 사용 중단 예고 상태입니다. |
| 구조 시험 | `test_architecture.py`는 `domain`과 `application` 바로 아래 파일(`saas/tests/unit/test_architecture.py:26`)과 `infrastructure` 바로 아래 파일(`test_architecture.py:58`, `:65-66`)만 검사합니다. `cli.py`와 `composition.py`는 어댑터 import 규칙에서 제외됩니다(`test_architecture.py:59`). |
| 하위 폴더 | `saas/infrastructure/odoo_scripts/`가 이미 하위 폴더로 있고, 그 파일은 `odoo`만 import합니다(`saas/infrastructure/odoo_scripts/_prelude.py:6`, `register_connection.py:7`). 구조 시험을 하위 폴더까지 넓혀도 이 파일들은 규칙을 어기지 않습니다(판단, 실행해 확인하지 않음). |
| 조립 위치 | `ControlPlane`이 어댑터를 1번 만들어 use case에 연결하고(`saas/infrastructure/composition.py:125-130`), gateway 서버도 이곳에서 만듭니다(`composition.py:494-500`). |
| 비밀 형식 | `Secret`은 `reveal()`만 값을 반환하고 문자열, 형식화, 직렬화에서 값을 숨깁니다(`saas/domain/secret.py:6-23`). `TenantView`는 비밀을 담지 않고(`dtos.py:101-102`), `WorkerAssignment`는 비밀을 담습니다(`dtos.py:218-228`). |
| 고객 화면 보기 | `to_view`가 `Tenant`를 비밀 없는 `TenantView`로 바꿉니다(`saas/application/tenant_support.py:54-59`). 연결 목록 명령은 비밀의 이름만 반환합니다(`cli.py:28`, `cli.py:322-323`). |
| 고객 DB 읽기 방식 | control plane은 고객 DB를 Odoo shell script로 읽고 결과 1줄을 받습니다(`saas/infrastructure/odoo_shell_admin.py:3`, `:23`, `:214`). 인수 점검 script는 처음에 `SET TRANSACTION READ ONLY`를 실행해 고객 자료를 바꾸지 못하게 합니다(`saas/infrastructure/odoo_scripts/acceptance_facts.py:1-4`). script는 가짜 `env`로 실행하는 단위 시험이 있습니다(`saas/tests/unit/test_acceptance_facts_script.py:1-4`). |
| 제어 DB 표 | 제어 DB의 표는 `CONTROL_SCHEMA` 1곳에 `CREATE TABLE IF NOT EXISTS`로 있고(`saas/infrastructure/postgres_support.py:16-99`), `ensure_schema`가 반복 실행해도 안전합니다(`saas/infrastructure/postgres_registry.py:33-40`). |
| 셀 범위 | `CellRegistry`는 한 셀의 고객만 보여 줍니다(`saas/infrastructure/cell_registry.py:15-41`). |
| 기능 요청 기록 | `custom_addons`, `saas`, `dev/smb_os`에 기능 요청 기록이 없습니다(2026-11-20 검색). 기존 Studio 제작은 `ready`, `unsupported`, `needs_information` 결과와 설명 글(800자 이하)만 저장하고, 할 수 없는 요구의 목록은 저장하지 않습니다(`studio_authoring.py:183-200`, `:234-235`). |
| 대응되지 않은 요청 | 납품 절차서는 묶음에 대응하지 않는 요청을 비워 두지 않고 '제외', '맞춤 개발', '이후 단계' 가운데 하나와 이유를 적게 합니다(`delivery-runbook.md:48`). |
| 사용 포트 | 시험 Odoo는 8070, gateway는 8090을 씁니다(`cli.py:127`, `cli.py:262`). |

## 3. 설계 결정 (Clean Architecture 대응)

이 계획의 코드는 대부분 control plane(`saas/`)에 있습니다. `saas/`는 이미 domain, application, infrastructure로 나뉘어 있고 구조 시험이 있으므로(`implementation-design-20261120.md:140`), 새 코드도 같은 층에 둡니다. Odoo 쪽 코드는 고객 DB를 읽는 shell script 1개이고, P5가 기능 요청 기록을 만들지 않은 경우에만 Odoo 모델 1개가 더해집니다.

### 3.1 계층 대응

| 계층 | 구성 요소 | 책임 |
|---|---|---|
| Domain | `saas/domain/feature_request.py`(신규): `FeatureRequest`, 상태 5개와 전이 표, 메모가 필요한 상태, 글 길이 제한, 연락처 가리기 | 기능 요청의 상태 규칙. 표준 라이브러리만 import합니다. |
| Domain(P1, P8a의 결과) | `saas/domain/intake.py`의 `BusinessIntake`, `suggest_bundles`, `baseline`(P1), 묶음 선언 계약(P8a) | 이 계획에서 바꾸지 않고 부르기만 합니다. |
| Application | `saas/application/tenant_queries.py`(신규): `ListTenants`, `ShowTenant`, `ShowPackageRevisions`, `ListAcceptanceRuns`, `ListBackups`. `saas/application/feature_requests.py`(신규): `CollectFeatureRequests`, `ListFeatureRequests`, `ShowFeatureRequest`, `ChangeFeatureRequestStatus`. `ports.py`에 `FeatureRequestSourcePort`, `FeatureRequestStorePort`, `dtos.py`에 요청과 결과 DTO | 읽기 use case는 지금 `cli.py`에 있는 직접 읽기를 옮긴 것이고 출력은 같습니다. 기능 요청 use case는 domain 규칙을 부르고, 바깥 일은 port로만 합니다. |
| Interface Adapters | `saas/infrastructure/delivery_console/`(신규 하위 package): `server.py`(시작 주소 검사, `Host`와 `Origin` 검사, 로그인과 cookie, 본문 제한), `routes.py`(닫힌 경로 목록과 처리 함수), `pages.py`(HTML 만들기, 모든 값 escape), `use_cases.py`(화면이 부르는 use case의 Protocol과 `DeliveryConsoleUseCases`). `saas/infrastructure/postgres_feature_requests.py`(신규), `odoo_shell_admin.py`의 `read_feature_requests`(변경), `saas/infrastructure/odoo_scripts/feature_requests.py`(신규, 읽기 전용) | 화면 입력을 DTO로, use case 결과를 HTML로 바꿉니다. 업무 규칙을 두지 않습니다. 화면은 `DeliveryConsoleUseCases`에 들어 있는 use case만 부를 수 있습니다. |
| Frameworks & Drivers | 표준 라이브러리 `http.server`, PostgreSQL(제어 DB), Odoo shell, 브라우저. 조립은 `composition.py`의 `ControlPlane.delivery_console(...)`(신규), 시작은 `cli.py`의 `delivery-console` 명령(신규) | 바꿔도 domain과 application을 고치지 않습니다. |
| Odoo(조건부) | P5가 만들지 않았을 때만: `custom_addons/agentic_smb/models/feature_request.py`(신규, `smb.feature.request`, `smb.control.record` 상속), 기존 Studio 제작의 `unsupported` 연결 | 고객 DB 안의 기능 요청 원본. 서비스 함수로만 만들고 바꿀 수 없습니다(설계 4.4절 1번). |

### 3.2 주요 결정

| 결정 | 이유 | 감수하는 점 |
|---|---|---|
| 화면은 표준 라이브러리 `http.server.ThreadingHTTPServer`와 `html.escape`로 만들고, JS를 쓰지 않습니다. | model gateway가 이미 같은 방식을 씁니다(`model_gateway_server.py:8`, `:46`). `.venv-smb-agent`에는 web framework가 없으므로(`requirements-agent.in:1-7`) 새 패키지를 더하지 않습니다(4.3절). JS가 없으므로 hoot 시험이 필요 없습니다. | HTML template engine이 없으므로 HTML을 Python 함수로 만듭니다. 따라서 화면 기능을 표, 양식, 결과 글로 단순하게 유지해야 합니다. |
| 화면은 `saas/infrastructure/delivery_console/` 하위 package에 둡니다. Odoo 모듈로 만들지 않습니다. | 화면이 control plane use case를 같은 process에서 부를 수 있습니다. Odoo 모듈로 만들면 Odoo에서 control plane으로 가는 두 번째 통신 경로가 필요합니다(q6 4.8절). | 하위 package가 구조 시험을 피하지 않도록 구조 시험을 하위 폴더까지 넓혀야 합니다(1단계). |
| 시작 주소는 127.0.0.1, ::1, `localhost`만 받고, gateway와 달리 원격 허용 선택지를 두지 않습니다. | 설계 5.20절이 loopback 전용으로 정했습니다(`implementation-design-20261120.md:545`). 선택지가 있으면 잘못된 설정으로 화면이 외부에 노출될 수 있습니다. | 다른 컴퓨터에서 화면을 쓰려면 원격 접속 도구로 이 컴퓨터에 접속해야 합니다. |
| 모든 요청의 `Host` 머리글이 `127.0.0.1:<포트>`, `localhost:<포트>`, `[::1]:<포트>` 가운데 하나여야 하고, 모든 POST는 같은 출처의 `Origin`(없으면 `Referer`)과 양식의 CSRF 값이 맞아야 합니다. | loopback 전용이어도 납품 담당의 브라우저가 연 다른 사이트가 DNS rebinding이나 다른 사이트에서 보내는 양식(CSRF)으로 화면에 요청을 보낼 수 있습니다. | 브라우저 확장이나 proxy가 `Origin`을 지우면 POST가 거절됩니다. |
| 로그인 token은 화면 process가 시작할 때마다 `secrets.token_urlsafe(32)`로 만들어 메모리에만 두고, 시작 terminal에 1번 출력합니다. 로그인 양식으로 받은 뒤 `HttpOnly; SameSite=Strict` cookie의 session 값으로 바꾸고, URL에는 넣지 않습니다. | 같은 컴퓨터의 다른 사용자나 process도 loopback 주소에 접속할 수 있습니다. q6 4.8절은 비밀 저장소에 두는 token을 제안했지만, 오래 남는 비밀을 늘리지 않기 위해 시작마다 새 token을 씁니다(판단, 12절). | 다시 시작하면 다시 로그인해야 합니다. 이 출력은 '`reveal-secret`만 비밀을 출력한다'는 규칙(`cli.py:60`)의 예외이므로 사용법 설명에 적습니다. |
| composition은 화면에 `ControlPlane` 전체가 아니라 허용한 use case만 담은 `DeliveryConsoleUseCases`를 넘기고, 화면 경로는 `routes.py`의 닫힌 목록 1개(3.4절)로 정합니다. | 화면 코드가 실수로라도 `delete_tenant`, `restore_backup`, `upgrade_cell`, `secrets`에 접근할 수 없어야 합니다. gateway도 `Relay` 1개만 받습니다(`model_gateway_server.py:25-26`, `:41`). 경로를 더하는 변경은 반드시 시험 변경을 거칩니다. | 화면에 기능을 더할 때마다 `DeliveryConsoleUseCases`, composition, 경로 목록 시험, 주입 목록 시험을 함께 고쳐야 합니다. |
| `cli.py`가 registry를 직접 읽는 명령 5개를 application 읽기 use case로 옮기고, 화면과 명령줄이 같은 use case를 부릅니다. | 화면이 use case만 부른다는 설계 5.20절을 지키려면 읽기도 use case여야 합니다. 같은 읽기 코드를 화면에 복사하면 두 출력이 어긋날 수 있습니다. | 1단계에서 CLI 코드를 고칩니다. 기존 `test_cli.py` 시험이 출력이 바뀌지 않았는지 확인합니다. |
| 패키지 초안은 서버가 파일로 쓰지 않고, 같은 내용을 내려받기 응답(`Content-Disposition: attachment`)으로 줍니다. 화면 입력으로 디스크 경로를 받지 않습니다. | 화면 입력이 디스크 경로가 되면 원하지 않는 위치에 파일이 생길 수 있습니다. 명령줄의 `--out`(`cli.py:142`, `:348-349`)은 그대로 둡니다. | 내려받은 파일을 고객 폴더로 옮기는 일은 사람이 합니다. |
| 진단 양식과 패키지 명세는 글 상자에 붙여넣는 방식으로만 받습니다(본문 256 KB 이하). | 표준 라이브러리 `cgi`는 사용 중단 예고 상태이고, multipart 해석을 직접 만들면 시험할 입력 형식이 늘어납니다. 진단 양식과 명세는 작은 JSON 파일입니다. | 파일 선택 버튼이 없으므로 파일을 열어 내용을 복사해야 합니다. 파일 올리기는 다음 버전에서 정합니다. |
| 기능 요청의 원본은 고객 DB의 기록이고, 제어 DB에는 수집한 사본과 공급사 처리 상태를 둡니다. 처리 상태는 고객 DB에 다시 쓰지 않습니다. | 공급사는 여러 고객의 요청을 한곳에서 봐야 합니다(`customer-driven-configuration-20261120.md:198`). 고객 DB에 공급사의 판단을 쓰면 고객 자료가 되어 업그레이드 전 점검과 백업 비교의 대상이 늘어납니다. | 고객은 공급사의 처리 상태를 화면에서 볼 수 없습니다. |
| 상태는 `new`(접수), `reviewing`(검토 중), `planned`(추가 예정), `done`(추가됨), `declined`(하지 않음) 5개이고, 전이 표는 domain에 둡니다. `done`과 `declined`는 메모가 있어야 하고, `done`에는 해결한 기능(묶음, 단계 종류, 도구의 식별자)을 적습니다(판단). | 고객 주도 구성 문서의 지표 '공통 기능으로 추가된 수'(`customer-driven-configuration-20261120.md:321`)를 `done` 건수와 해결 기능으로 계산할 수 있습니다. | 상태 이름을 바꾸려면 제어 DB 자료의 변환이 필요합니다. |
| 상태 변경 양식은 화면을 만들 때 생성한 요청 키와 현재 상태를 함께 보냅니다. 같은 요청 키의 두 번째 요청은 첫 결과를 반환하고, 현재 상태가 다르면 거절합니다. | 설계 4.4절 3번(같은 요청 방지)을 따릅니다. 두 창에서 같은 요청을 동시에 바꾸는 경우도 거절됩니다. | 거절되면 화면을 다시 불러 현재 상태를 확인해야 합니다. |
| 수집은 고객 1곳마다 Odoo shell script를 1번 실행하고, script는 처음에 `SET TRANSACTION READ ONLY`를 실행합니다. 마지막으로 받은 원본 id 뒤의 기록만 최대 500건 읽습니다. 화면에서는 고객 상세에서 고객 1곳씩, 명령줄에서는 셀 전체를 수집합니다. | 인수 점검과 같은 읽기 방식입니다(`odoo_shell_admin.py:3`, `acceptance_facts.py:1-4`). 셀 전체 수집은 고객 수만큼 Odoo를 시작하므로 화면 요청 1개로 처리하기에 깁니다. | 셀 전체 수집을 정기 실행하는 service 정의는 이 계획에 없습니다. P8b의 service 정의에 더할 수 있습니다(4.2절). |
| 수집한 기능 요청 글은 1,600자 이하로 자르고, 전화번호와 전자우편 주소 형태를 '[연락처]'로 바꿔 저장합니다(판단). | 고객의 요청 글이 제어 DB로 복사되므로, 기능 판단에 필요 없는 개인 연락처를 남기지 않습니다. 1,600자는 기존 자연어 변경 요청의 글 한도와 같습니다(`custom_addons/agentic_smb/models/authoring.py:55`). | 연락처 형태가 아닌 개인정보(이름 등)는 가리지 않습니다. |
| 화면 문구는 한국어로 쓰고, 고객 화면이 아니므로 시안 없이 표준 HTML 양식과 표로 만듭니다. CSS는 고정 경로 1개로 제공하고, 375px 폭에서 가로 이동이 생기지 않게 합니다. | 사용자는 공급사 내부 1명이고 기기는 PC입니다(`ux-direction-20261120.md:43`). | 고객 화면의 디자인 기준(`DESIGN.md`)과 모양이 다릅니다. |
| 규칙 거절(`DomainError`, `ValueError`)의 메시지는 escape해서 보여 주고, 그 밖의 예외는 원인 없는 일반 문구와 로그 기록만 남깁니다. | 명령줄의 종료 코드 규칙(`cli.py:466-471`)과 gateway의 예외 처리(`model_gateway_server.py:154-156`)와 같습니다. 예외 메시지에 내부 정보가 들어 있을 수 있습니다. | 원인을 보려면 화면 process의 로그를 봐야 합니다. |

설계 문서 9절의 결정 가운데 이 계획과 관련된 것은 E45(화면 완료 기준)와 E21(할 수 없는 요구는 기능 요청 목록에 남김, 고객 주도 구성 문서 `customer-driven-configuration-20261120.md:286`)입니다. E45의 서버 view 시험(`get_views`)과 hoot 시험은 Odoo 화면을 위한 것이므로, 이 화면에서는 HTTP 어댑터 시험과 실제 브라우저 확인으로 대신합니다(5절).

### 3.3 화면과 명령줄의 구분

| 명령(지금 있는 것과 선행 계획이 만드는 것) | 구분 | 이유 |
|---|---|---|
| `bundles`, `cells`, `list`, `show`, `package-show`, `acceptances`, `backups`(목록), `connectors`(이름만), `model-usage`, `monitor`(gateway 확인 없이) | 화면(읽기) | 아무것도 바꾸지 않고, 결과에 비밀이 없습니다(`dtos.py:101-102`, `cli.py:322-323`). `monitor`는 화면에서 gateway 주소를 받지 않아 외부 연결을 만들지 않습니다. |
| `intake-validate`(P1), `package-draft --intake`와 `--bundles`, `package-validate` | 화면(바꾸는 것 없음) | 납품 첫 단계이며 아무것도 저장하지 않습니다(`draft_package.py:1-6`). 초안은 내려받기로만 줍니다. |
| `acceptance` | 화면(제어 DB에 기록 추가) | 고객 DB를 읽기만 하고 결과를 제어 DB에 추가합니다(`delivery-runbook.md:23`). 2번 실행해도 기록이 1개 더 생길 뿐입니다. |
| `feature-requests`, `feature-request-show`, `feature-request-status`(이 계획), 고객 1곳의 `feature-requests-collect` | 화면(제어 DB에 기록 추가) | 공급사 자료만 바꾸고, 고객 DB는 읽기만 합니다. |
| `provision`, `package-apply`, `change-plan` | 명령줄 유지(이번 범위 밖) | 고객 DB를 만들거나 모듈을 설치하고 잠급니다. 화면에 옮기려면 확인 단계와 요청 키 입력 화면이 필요하므로 첫 고객 납품 뒤에 따로 정합니다. |
| `connector-register` | 명령줄 유지(이번 범위 밖) | 공급자 key를 받습니다. 지금은 key를 표준 입력으로만 받고 암호화 저장소가 아니면 거절합니다(`cli.py:291-309`). 비밀을 화면 양식으로 받는 방식은 이 계획에서 만들지 않습니다. |
| `replenishment-register`, `trial-run`, `set-model-budget`, `backup`, `scheduled-backups` | 명령줄 유지(이번 범위 밖) | 고객 DB에 기록을 만들거나, 모델 비용을 쓰거나, 비용 한도를 바꾸거나, 시간이 오래 걸립니다. |
| `build-template`, `init-control`, `custom-module-check`, `export-usage`, `leases`, `schedule-assignments`, `monitor-assignments`, `gateway`, `plan-closure`, `plan-tool-packs`, 셀 전체의 `feature-requests-collect`, `intake-seed-rules`(P3 뒤) | 명령줄 유지(운영자 작업) | 템플릿과 제어 DB 준비, service 내부용 목록, 별도 service, 디스크 경로 입력, 고객 DB에 제안 기록을 만드는 일처럼 납품 화면의 일이 아닙니다. |
| `delete`, `restore`, `upgrade-cell`, `prune-backups`, `reveal-secret`, `secret-key-new`, `secrets-encrypt`, `secrets-rekey`, `suspend`, `resume`, `rotate-keys` | 명령줄 전용(위험) | 고객 자료나 백업을 지우거나 되돌리거나, 모든 고객의 모듈을 바꾸거나, 비밀을 출력하거나 다시 암호화하거나, service를 멈추거나 worker의 key를 바꿉니다. 설계 5.20절의 '지우기, 복원, 업그레이드, 비밀 보기'를 포함합니다. 화면 경로와 `DeliveryConsoleUseCases`에 넣지 않고, 시험으로 고정합니다. |

### 3.4 화면 경로 목록

경로는 아래 17개로 닫습니다. 경로의 `<tenant>`와 `<id>`는 정해진 형식(고객 식별자 규칙, 양의 정수)만 받고, 형식이 다르면 404로 답합니다.

| 방식 | 경로 | 하는 일 | 부르는 use case |
|---|---|---|---|
| GET | `/login` | 로그인 양식 | 없음 |
| POST | `/login` | token 확인 뒤 session cookie 발급 | 없음 |
| POST | `/logout` | session 삭제 | 없음 |
| GET | `/console.css` | 고정 CSS | 없음 |
| GET | `/` | 고객 환경 목록과 셀 상태 요약 | `ListTenants`, `ReportCellHealth` |
| GET | `/tenants/<tenant>` | 고객 상세: 상태, 패키지 revision, 인수 점검 기록, 백업 목록, 연결 이름, 이번 달 모델 사용량 | `ShowTenant`, `ShowPackageRevisions`, `ListAcceptanceRuns`, `ListBackups`, `ListConnectors`, `ReportModelUsage` |
| POST | `/tenants/<tenant>/acceptance` | 인수 점검 실행 | `RunAcceptance` |
| POST | `/tenants/<tenant>/feature-requests/collect` | 고객 1곳의 기능 요청 수집 | `CollectFeatureRequests` |
| GET | `/bundles` | 판매 묶음 목록 | `ListBundles` |
| GET | `/cell` | 셀 상태와 경고(gateway 확인 없음) | `ReportCellHealth` |
| GET | `/intake` | 진단 양식 붙여넣기 화면 | 없음 |
| POST | `/intake/check` | 진단 양식 검사, 묶음 제안, 기준 시간 | P1의 진단 양식 검사 use case |
| POST | `/package/draft` | 진단 양식 또는 묶음 목록으로 초안 만들기와 검사 결과 | P1의 초안 use case, `DraftPackage`, `ComputePackageClosure` |
| POST | `/package/download` | 같은 입력으로 만든 초안을 JSON 파일로 내려받기 | 위와 같음 |
| GET | `/feature-requests` | 기능 요청 목록(고객, 상태 조건) | `ListFeatureRequests` |
| GET | `/feature-requests/<id>` | 기능 요청 상세와 변경 기록 | `ShowFeatureRequest` |
| POST | `/feature-requests/<id>/status` | 상태 변경 | `ChangeFeatureRequestStatus` |

패키지 명세 검사(`package-validate`)는 `/package/draft`의 결과 화면에 함께 표시하고, 따로 붙여넣는 경로는 두지 않습니다. 이미 만든 명세 파일의 검사는 명령줄로 합니다(판단, 경로 수를 줄이기 위함).

## 4. 의존성

### 4.1 시작 전 확인

- [ ] P2(공개 API)가 끝났음. P8 계획 3개의 공통 선행입니다(`implementation-design-20261120.md:637`).
- [ ] P1이 끝났음: `saas/domain/intake.py`의 `BusinessIntake`, `suggest_bundles`, `baseline`, 명령 `intake-validate`와 `package-draft --intake`, 두 명령이 부르는 use case와 DTO의 실제 이름을 확인함.
- [ ] P8a가 끝났음: 묶음 선언 파일, `covers` 표지, `saas/config/bundles.json`의 `declared_by`, 바뀐 `BundleView` 항목을 확인함.
- [ ] P5의 진행 상태를 확인함: 고객 DB의 기능 요청 기록 모델 이름, 항목(요구 글, 이유, 출처, 사업장, 공개 식별자), 만드는 서비스 함수. 기록이 없으면 4단계의 작업 4.8~4.10을 진행함.
- [ ] P1, P8a 뒤의 기준 시험 수를 `PLAN_reinforce-index.md` 4절에서 확인하고, 1.4절의 회귀 기준 수를 고침.
- [ ] P8b가 진행 중이면 `cli.py`, `composition.py`, `postgres_support.py`, `test_architecture.py`를 고치는 순서를 P8b와 정함(7절의 위험).
- [ ] 로컬 PostgreSQL(포트 54329)이 실행 중임(saas 통합 시험).
- [ ] 화면 기본 포트 8095가 다른 service와 겹치지 않음을 확인함(판단으로 정한 값).
- [ ] 사용자 결정: 이 계획에 필요한 사용자 결정(U 번호)은 없습니다(설계 10절).

### 4.2 선행 계획의 결과에 따라 다시 확인할 것

| 선행 결과 | 이 계획에서 바뀔 수 있는 내용 |
|---|---|
| P1의 진단 양식 use case 이름, 입력과 결과 DTO, 오류 형식 | `use_cases.py`의 Protocol, `/intake/check`와 `/package/draft`의 처리 함수, 화면과 명령줄의 비교 시험(시험 3.1, 3.4) |
| P1이 진단 양식을 제어 DB(`intakes` 표, q6 4.7절)에 저장하는지 | 저장한다면 '저장된 진단 양식 목록' 읽기 경로를 3단계에 더하고 3.4절 경로 목록과 시험을 고칩니다. |
| P8a의 `BundleView` 항목(`covers`, `declared_by`, 버전) | `/bundles` 화면의 열과 시험 2.10 |
| P8a가 `composition.py`의 `upgrade_modules`(`composition.py:122`)를 묶음 선언 계산으로 바꿨는지 | 화면과 직접 관계는 없지만 `composition.py`의 같은 부분을 고칠 때 충돌하지 않는지 확인합니다. |
| P5의 기능 요청 기록 모델과 항목, 공개 식별자 유무 | `odoo_scripts/feature_requests.py`가 읽는 모델과 항목, 중복 방지 키. 공개 식별자가 없으면 P5 계획에 더해 달라고 요청하거나, 이 계획에서 항목을 더합니다(12절에 기록). |
| P5가 기능 요청 기록을 만들지 않았음 | 4단계 작업 4.8~4.10(Odoo 모델, Studio 제작 연결, 템플릿 갱신)을 진행합니다. |
| P8b의 `upgrade-plan`, `config_summary.py`, service 정의 | P8b가 먼저 끝났으면 업그레이드 계획 보기(읽기)와 구성 자료 요약을 2단계 고객 상세에 더할 수 있고, 셀 전체 수집 명령을 P8b의 service 정의에 더할 수 있습니다. |
| P0의 CI(`.github/workflows/smb.yml`) | CI가 있으면 새 saas 시험이 CI에서도 실행되는지 확인합니다. |
| 다른 계획이 구조 시험을 이미 하위 폴더까지 넓혔는지 | 넓혔으면 1단계의 시험 1.1과 작업 1.8을 건너뜁니다. |

### 4.3 외부

새 패키지는 없습니다. 표준 라이브러리 `http.server`, `html`, `secrets`, `hmac`, `http.cookies`, `urllib.parse`, `ipaddress`, `json`, `re`만 씁니다. 구현 중에 template engine 같은 새 패키지가 필요하다고 판단되면, 이 절에 이름과 이유를 적고 사용자의 승인을 받은 뒤에만 더합니다.

## 5. 시험 전략

**TDD 원칙**: 시험을 먼저 쓰고 실패하는 것을 확인한 뒤 구현합니다.

| 시험 종류 | 목표 | 목적 |
|---|---|---|
| saas domain 순수 시험 | `saas/tests/unit/domain/test_feature_request.py`(신규) | 상태 전이, 메모 규칙, 글 자르기, 연락처 가리기 |
| saas application 시험 | `saas/tests/unit/application/test_tenant_queries.py`(신규), `saas/tests/unit/application/test_feature_requests.py`(신규) | 읽기 use case의 출력이 지금 CLI와 같음, 수집의 중복 방지, 상태 변경의 같은 요청 방지 |
| saas HTTP 어댑터 시험 | `saas/tests/unit/test_delivery_console_security.py`, `test_delivery_console_pages.py`, `test_delivery_console_intake.py`, `test_delivery_console_feature_requests.py`(모두 신규, `saas/tests/unit/`) | 실제 `ThreadingHTTPServer`를 포트 0으로 시작하고 가짜 use case로 요청합니다(`test_model_gateway_server.py:20-46`와 같은 방식). 시작 주소, `Host`, `Origin`, CSRF, 로그인, 경로 목록, 비밀 없음, escape, 본문 제한, 화면 내용 |
| 구조 시험 | `saas/tests/unit/test_architecture.py`(변경) | 하위 폴더 검사, `delivery_console`이 composition과 다른 어댑터를 import하지 않음 |
| CLI와 조립 시험 | `saas/tests/unit/test_cli.py`, `saas/tests/unit/test_composition.py`(변경) | 기존 출력 유지, 새 명령의 출력과 종료 코드, `ControlPlane.delivery_console`이 연결 없이 만들어짐 |
| Odoo shell script 시험 | `saas/tests/unit/test_feature_requests_script.py`(신규) | 가짜 `env`로 script를 실행합니다(`test_acceptance_facts_script.py` 방식). 읽기 전용 문장, 읽는 범위 |
| saas 통합 시험(PostgreSQL) | `saas/tests/integration/test_postgres_feature_requests.py`(신규) | 표 만들기 반복, 유일 조건, 동시 상태 변경 |
| Odoo 시험(조건부) | P5가 기록을 만들지 않았을 때만 `custom_addons/agentic_smb/tests/test_feature_request.py`, `custom_addons/agentic_smb_replenishment/tests/test_studio_feature_request.py`(신규, 각 `tests/__init__.py`에 import) | 서비스 함수로만 만들어짐, 직접 `create`·`write`·`unlink` 거절, Studio 제작의 `unsupported`가 기록 1개를 만듦 |
| hoot 시험 | 없음 | 화면에 JS가 없습니다. |
| 실제 브라우저 확인 | 4단계, PC 폭(1280px)과 375px 폭 | 로그인, 고객 목록, 고객 상세, 진단 양식과 초안, 기능 요청 목록의 표시와 가로 이동 |
| 실제 모델 e2e | `docs/implementation/b2b-custom-package/stage3/e2e_delivery_rehearsal.py` 다시 실행 1번 | 1단계에서 바꾼 `acceptances`와 P1이 바꾼 `package-draft`를 실제 흐름으로 확인합니다. 이 script는 실제 모델을 1번 부르므로(`e2e_delivery_rehearsal.py:27`) 비용 상한을 1,000 micro USD로 정하고(판단), 실행 전에 사용자 확인을 받습니다. |
| 전체 회귀 | 각 단계의 품질 게이트, 마지막은 4단계 | `saas/` 전체, `dev/smb_os` 전체, Odoo 3개 모듈(Windows와 Docker) |

saas 시험은 `unittest discover`가 `test_*.py` 이름으로 찾으므로, 이미 있는 폴더(`saas/tests/unit/`, `unit/application/`, `unit/domain/`, `integration/`)에 파일을 두면 등록 작업이 필요 없습니다. 기준 시험 수는 `de8cd22e` 기준 Odoo 1042개(Windows와 Docker), `dev/smb_os` 846개, `saas/` 1400개이며, 시작할 때 P1과 P8a의 결과로 다시 정합니다(4.1절).

커버리지 목표는 `saas/domain/feature_request.py`와 두 application 파일 90% 이상, `postgres_feature_requests.py`와 `odoo_shell_admin.read_feature_requests` 80% 이상, `delivery_console/` 70% 이상입니다.

명령(저장소 최상위 폴더 기준):

- saas 전체: `.venv-smb-agent/Scripts/python.exe -m unittest discover -s saas/tests -t .`
- saas 시험 파일 1개: `.venv-smb-agent/Scripts/python.exe -m unittest saas.tests.unit.test_delivery_console_security -v`
- `dev/smb_os`: `dev/smb_os`에서 `../../.venv-smb-agent/Scripts/python.exe -X utf8 -m unittest discover -s . -p "test_*.py"`
- ruff: `C:/Users/aquap/AppData/Local/Programs/Python/Python312/Scripts/ruff.exe check --isolated --select F,E9 saas/`
- 커버리지: `PYTHONPATH=C:/Users/aquap/AppData/Local/Programs/Python/Python312/Lib/site-packages .venv-smb-agent/Scripts/python.exe -m coverage run --branch --source=saas.domain.feature_request,saas.application.feature_requests,saas.application.tenant_queries,saas.infrastructure.delivery_console,saas.infrastructure.postgres_feature_requests -m unittest discover -s saas/tests -t .` 뒤에 `coverage report`
- Windows Odoo 회귀: `.\dev\smb_os\Start-Local.ps1 -Mode test -Modules 'agentic_smb,agentic_smb_replenishment,agentic_smb_pos_sales' -HttpPort 8070`(DB `smb_os_test`만 씀). 결과는 로그의 `0 failed, 0 error(s) of N tests` 줄이나 `.local/smb-os/test-<시각>.summary.json`으로 판단합니다.
- Docker Odoo 회귀: `docker compose -f dev/smb_os/docker/compose.yaml run --rm --env "SMB_TEST_MODULES=agentic_smb,agentic_smb_replenishment,agentic_smb_pos_sales" test`(마지막 JSON 줄의 `passed`, `tests`, `failed`, `errors`). 이 계획은 새 Odoo 모듈을 만들지 않으므로 `dev/smb_os/docker/run_tests.py:17-20`의 허용 목록을 고치지 않습니다.

## 6. 구현 단계

추정 기간은 설계 문서 6절의 1~2주입니다. 단계별 추정 시간은 판단이며, 조건부 Odoo 작업(4단계 작업 4.8~4.10)을 하면 약 1일이 늘어납니다.

### 1단계: 구조 시험 확장과 읽기 use case
**목표**: 구조 시험이 `saas/infrastructure`의 하위 폴더까지 검사하고, CLI가 registry를 직접 읽던 명령 5개가 application 읽기 use case를 부릅니다. CLI 출력은 바뀌지 않습니다.
**상태**: 대기
**추정**: 6~8시간

#### RED
- [ ] 시험 1.1: 구조 시험이 검사하는 파일 목록에 `saas/infrastructure/odoo_scripts/_prelude.py`가 들어 있고, 어댑터 이름 목록이 하위 package 모듈을 점 경로(예: `delivery_console.server`)로 가짐. 파일: `saas/tests/unit/test_architecture.py`
- [ ] 시험 1.2: `ListTenants`가 셀의 고객을 `TenantView`로, 고객 식별자 순서로 반환함. `ShowTenant`는 없는 고객과 다른 셀의 고객에 `TenantNotFoundError`. 파일: `saas/tests/unit/application/test_tenant_queries.py`(신규)
- [ ] 시험 1.3: `ShowPackageRevisions`가 revision마다 번호, digest, 명세 기록을 오래된 순으로 적용 revision과 함께 반환하고, 요금제 고객은 빈 목록과 `None`. 같은 파일
- [ ] 시험 1.4: `ListAcceptanceRuns`가 인수 점검 기록을 `report_of` 결과로 오래된 순으로 반환하고, `ListBackups`가 `BackupView`를 오래된 순으로 반환함. 없는 고객은 거절. 같은 파일
- [ ] 시험 1.5: `test_cli.py`의 `list`, `show`, `package-show`, `acceptances`, `backups` 시험(`test_cli.py:205-216`, `:313`, `:494-513`, `:603`)을 고치지 않은 채 통과함(회귀 기준). 파일: `saas/tests/unit/test_cli.py`
- 예상: 시험 1.1~1.4는 실패합니다(새 use case와 하위 폴더 검사가 아직 없음). 시험 1.5는 처음부터 통과하고, 구현 뒤에도 통과해야 합니다.

#### GREEN
- [ ] 작업 1.6: `ListTenants`, `ShowTenant`, `ShowPackageRevisions`, `ListAcceptanceRuns`, `ListBackups`와 결과 DTO(`PackageRevisionView`, `PackageRevisionsView`). 파일: `saas/application/tenant_queries.py`(신규), `saas/application/dtos.py`
- [ ] 작업 1.7: `ControlPlane`에 5개 use case를 더하고 `cli.py`의 5개 명령이 use case를 부르게 바꿈. 파일: `saas/infrastructure/composition.py`, `saas/infrastructure/cli.py`, 시험 조립 `saas/tests/wiring.py`, `test_cli.py`의 `FakePlane`
- [ ] 작업 1.8: 구조 시험의 `glob('*.py')`를 하위 폴더까지 보는 `rglob('*.py')`로 바꾸고, 어댑터 이름을 점 경로로 비교함. 파일: `saas/tests/unit/test_architecture.py`

#### REFACTOR
- [ ] `cli.py`의 `_run`에 남은 `plane.registry` 사용이 `init-control`의 `ensure_schema`뿐인지 확인함.
- [ ] `tenant_support.py`의 도움 함수가 새 use case와 겹치면 한쪽으로 모음.

#### 품질 게이트
- [ ] saas 전체 시험 통과(기준 수 이상), 새 시험 통과
- [ ] ruff(F, E9) 오류 0건(`saas/`)
- [ ] Clean Architecture: saas 구조 시험이 하위 폴더까지 검사하고 통과함. 새 application 파일이 domain, application만 import함
- [ ] CLI의 JSON 출력이 바뀌지 않음(시험 1.5)

### 2단계: 화면 골격, 보안, 고객 환경 상태 보기
**목표**: `delivery-console` 명령으로 loopback 화면을 시작하고, 로그인 뒤 고객 목록, 고객 상세, 묶음 목록, 셀 상태를 보며, 인수 점검을 실행합니다. 보안 시험을 화면 기능보다 먼저 통과시킵니다.
**상태**: 대기
**추정**: 16~20시간

#### RED
- [ ] 시험 2.1(loopback): `0.0.0.0`, `::`, `192.168.0.10`, `example.com`으로는 생성자가 `ValueError`, `127.0.0.1`, `::1`, `localhost`로는 시작됨. 생성자에 원격 허용 인자가 없음(`inspect.signature`). 파일: `saas/tests/unit/test_delivery_console_security.py`(신규)
- [ ] 시험 2.2(Host): `Host`가 `evil.example:<포트>`, `127.0.0.1:<다른 포트>`, 없음이면 400이고 본문에 고객 자료가 없음. 같은 파일
- [ ] 시험 2.3(로그인): 로그인 전에는 `/login`과 `/console.css`만 200, 다른 GET은 `/login`으로 303, POST는 403. 틀린 token은 403. 맞는 token이면 session cookie가 `HttpOnly`, `SameSite=Strict`, `Path=/`를 가지고, cookie 값과 URL 어디에도 로그인 token이 없음. `/logout` 뒤의 cookie는 거절됨. 같은 파일
- [ ] 시험 2.4(CSRF): 로그인한 POST라도 `Origin`이 다르거나, `Origin`과 `Referer`가 모두 없거나, 양식의 CSRF 값이 없거나 다르면 403이고 use case가 불리지 않음. 같은 파일
- [ ] 시험 2.5(경로 목록): `routes.ROUTES`가 기대 목록과 정확히 같음. 2단계의 기대 목록은 3.4절 가운데 9개(`/login` 2개, `/logout`, `/console.css`, `/`, `/tenants/<tenant>`, `/tenants/<tenant>/acceptance`, `/bundles`, `/cell`)이고, 3단계에서 4개, 4단계에서 4개를 더해 17개가 됩니다. 목록에 없는 경로는 404, `PUT`, `DELETE`, `PATCH`는 405. 같은 파일
- [ ] 시험 2.6(위험 명령 없음): `DeliveryConsoleUseCases`의 항목 이름이 허용 집합과 같고, `delete_tenant`, `restore_backup`, `upgrade_cell`, `prune_backups`, `secrets`, `rekey_secrets`, `encrypt_secrets`, `new_secret_key`, `suspend_tenant`, `resume_tenant`, `rotate_service_keys`, `register_connector`, `provision_tenant`, `change_package`, `change_plan`과 겹치지 않음. `delivery_console/`의 모든 파일을 AST로 읽어 이 이름의 속성 접근, `reveal` 호출, `saas.infrastructure.composition` import가 없음. 같은 파일
- [ ] 시험 2.7(비밀 없음): 가짜 세계에 고객 2곳(관리자 비밀번호, service key), 연결 key, gateway token을 만들고, 로그인을 포함한 모든 경로의 응답 본문과 머리글에 그 값들과 로그인 token, 문자열 `Secret(`이 없음. `pages.py`의 함수에 `Secret`을 넘기면 `TypeError`. 같은 파일
- [ ] 시험 2.8(escape와 머리글): 고객의 실패 글과 묶음 제목에 `<script>`가 있어도 escape되어 나옴. 모든 응답에 `Content-Security-Policy: default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`, `Referrer-Policy: no-referrer`. 같은 파일
- [ ] 시험 2.9(본문과 기록): `Content-Length`가 없으면 411, 256 KB를 넘으면 413이고 use case가 불리지 않음. 처리 기록(`assertLogs`)에 method와 경로만 있고 query, 본문, cookie가 없음. 예상하지 못한 예외는 원인 없는 500. 같은 파일
- [ ] 시험 2.10(화면 내용): `/`의 고객 식별자와 상태가 같은 세계의 `list` 출력과 같음. `/tenants/<tenant>`가 패키지 revision, 인수 점검 기록, 백업 목록, 연결 이름, 모델 사용량을 보여 주고, 없는 고객과 다른 셀의 고객은 404. `/bundles`, `/cell`의 값이 `bundles`, `monitor` 출력과 같음. 파일: `saas/tests/unit/test_delivery_console_pages.py`(신규)
- [ ] 시험 2.11(인수 점검): `/tenants/<tenant>/acceptance`가 `accepted`, `rejected`, `incomplete`를 표시하고 기록을 1개 더함. Odoo가 응답하지 않으면 `incomplete`로 표시함(`test_cli.py:617` 방식). 요금제 고객은 거절 문장. 같은 파일
- [ ] 시험 2.12(명령과 조립): `delivery-console --host 0.0.0.0`은 종료 코드 2. 기본 주소는 `127.0.0.1:8095`. 시작하면 listen 주소와 로그인 token을 1번 출력하고, 중단 신호에도 서버를 닫음(`test_cli.py:258-273` 방식). `ControlPlane.delivery_console(...)`이 DB에 연결하지 않고 만들어짐(`test_composition.py:23` 방식). 파일: `saas/tests/unit/test_cli.py`, `saas/tests/unit/test_composition.py`
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 2.13: 화면이 부르는 use case의 Protocol과 `DeliveryConsoleUseCases`. 파일: `saas/infrastructure/delivery_console/__init__.py`, `use_cases.py`(신규)
- [ ] 작업 2.14: 시작 주소 검사, `Host`와 `Origin` 검사, 로그인 token과 session, CSRF 값, 본문 제한, 보안 머리글, 처리 기록. 파일: `saas/infrastructure/delivery_console/server.py`(신규)
- [ ] 작업 2.15: 닫힌 경로 목록과 이 단계의 처리 함수(로그인, 목록, 상세, 인수 점검, 묶음, 셀), HTML 화면과 CSS. 파일: `saas/infrastructure/delivery_console/routes.py`, `pages.py`(신규)
- [ ] 작업 2.16: `ControlPlane.delivery_console(host, port)`와 `delivery-console [--host] [--port]` 명령, 사용법 설명에 로그인 token 출력 예외를 적음. 파일: `saas/infrastructure/composition.py`, `saas/infrastructure/cli.py`

#### REFACTOR
- [ ] gateway와 같은 본문 읽기 코드가 생기면, 공용 도움 모듈로 옮길지 판단함. 옮기면 구조 시험의 허용 목록(`test_architecture.py:72`)에 이유와 함께 더함.
- [ ] HTML을 만드는 함수에서 같은 표 모양을 함수 1개로 모음.

#### 품질 게이트
- [ ] saas 전체 시험 통과, 새 보안 시험과 화면 시험 통과
- [ ] ruff(F, E9) 오류 0건
- [ ] Clean Architecture: `delivery_console/`이 application의 `dtos`, `errors`, `ports`만 import하고 composition과 다른 어댑터를 import하지 않음(구조 시험). 처리 함수에 업무 규칙이 없음(검토)
- [ ] 보안: 새 경로마다 로그인 없음, 다른 출처, CSRF 없음의 거절 시험이 있음(시험 2.3~2.5). 위험 명령이 경로와 주입 목록에 없음(시험 2.6). 비밀 없음(시험 2.7)
- [ ] 화면 확인: 빈 시험 제어 DB로 화면을 시작해 PC 폭에서 로그인과 목록이 보이는지 1번 확인(최종 확인은 4단계)

### 3단계: 진단 양식 검사와 패키지 초안
**목표**: 납품 담당이 화면에서 진단 양식을 검사하고, 진단 양식이나 묶음 목록으로 패키지 초안을 만들어 검사 결과를 보고 JSON 파일로 내려받습니다.
**상태**: 대기
**추정**: 10~12시간

#### RED
- [ ] 시험 3.1: `/intake/check`에 P1 시험 자료의 올바른 진단 양식을 보내면 묶음 제안, 대응되지 않은 요청과 결정, 주당 기준 시간(분)이 나오고, 값이 같은 파일의 `intake-validate` 출력과 같음. 파일: `saas/tests/unit/test_delivery_console_intake.py`(신규)
- [ ] 시험 3.2: 잘못된 JSON, 모르는 항목, 필수 항목이 없는 양식은 400과 P1의 오류 문장을 보여 주고, 붙여넣은 글은 escape되어 글 상자에 남음. 대응되지 않은 요청에 결정과 이유가 없으면 오류(`delivery-runbook.md:48`). 같은 파일
- [ ] 시험 3.3: `/package/draft`가 진단 양식 입력과 쉼표로 구분한 묶음 입력 모두에서 초안의 묶음, 더해진 묶음(`added_bundles`), 설치될 모듈(`ComputePackageClosure` 결과)을 보여 줌. 같은 파일
- [ ] 시험 3.4: `/package/download`의 응답이 `Content-Type: application/json`, `Content-Disposition: attachment; filename="<tenant>-r<revision>.json"`이고, 본문을 `read_package_spec`으로 읽을 수 있으며, `package-validate`를 통과하고, 같은 입력의 `package-draft --intake` 결과와 digest가 같음. 같은 파일
- [ ] 시험 3.5: 초안 경로는 어떤 파일도 만들지 않음(`write_package`가 불리지 않음, 작업 폴더 파일 목록이 전후 같음). 같은 파일
- [ ] 시험 3.6: 규칙에 맞지 않는 고객 식별자(따옴표, 줄바꿈, `/` 포함)나 팔지 않는 묶음은 400과 domain 오류 문장이고, 내려받기 머리글에 그 값이 들어가지 않음. 또한 시험 2.5의 기대 목록에 이 단계의 경로 4개를 더하고, 새 POST 3개를 시험 2.3, 2.4, 2.7의 대상에 더함. 같은 파일과 `test_delivery_console_security.py`
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 3.7: 진단 양식 글과 명세를 DTO로 바꾸는 함수는 composition이 `DeliveryConsoleUseCases`에 넣어 줌. 화면이 P1의 JSON 읽기 어댑터나 `bundle_catalog_json.py`를 직접 import하지 않게 하기 위함입니다. 명세를 파일과 같은 JSON 글로 만드는 함수가 없으면 `bundle_catalog_json.py`에 더함. 파일: `saas/infrastructure/delivery_console/use_cases.py`, `saas/infrastructure/composition.py`, `saas/infrastructure/bundle_catalog_json.py`
- [ ] 작업 3.8: `/intake`, `/intake/check`, `/package/draft`, `/package/download`의 처리 함수와 화면. 파일: `saas/infrastructure/delivery_console/routes.py`, `pages.py`

#### REFACTOR
- [ ] 화면과 CLI가 진단 양식 글을 같은 함수로 읽는지 확인하고, 다르면 하나로 모음.
- [ ] 결과 화면의 오류, 제안, 초안 표시를 2단계의 표 함수로 다시 씀.

#### 품질 게이트
- [ ] saas 전체 시험 통과, 화면과 CLI 비교 시험(3.1, 3.4) 통과
- [ ] ruff(F, E9) 오류 0건
- [ ] Clean Architecture: 화면이 다른 어댑터를 import하지 않음(구조 시험), 진단 양식 규칙이 화면에 없음(검토)
- [ ] 보안: 새 POST 3개 모두 로그인, 출처, CSRF 거절 시험과 비밀 없음 시험의 대상임(시험 3.6). 본문 제한 시험(시험 2.9)이 새 POST 경로에도 적용됨

### 4단계: 공급사 기능 요청 목록과 전체 확인
**목표**: 고객 DB의 기능 요청 기록을 제어 DB로 수집하고, 화면과 명령줄에서 조회하고 상태를 바꿉니다. 마지막으로 실제 브라우저 확인, 전체 회귀, 납품 절차서 갱신을 합니다.
**상태**: 대기
**추정**: 18~24시간(조건부 작업 4.8~4.10을 하면 6~8시간 추가)

#### RED
- [ ] 시험 4.1: 허용 전이(`new→reviewing`, `new→declined`, `reviewing→planned`, `reviewing→declined`, `planned→done`, `planned→declined`, `planned→reviewing`, `declined→reviewing`)는 통과하고 나머지(`done`에서 나가는 전이, 같은 상태로의 전이 등)는 거절. `done`과 `declined`는 메모가 없으면 거절, `done`은 해결 기능이 없으면 거절. 글 1,600자 자르기, 전화번호(`010-1234-5678`, `01012345678`, `02-123-4567`)와 전자우편 가리기, 빈 글 거절. 파일: `saas/tests/unit/domain/test_feature_request.py`(신규)
- [ ] 시험 4.2: `CollectFeatureRequests`가 새 기록만 저장하고, 다시 실행해도 중복이 없으며, 마지막 원본 id를 갱신함. 정지되거나 지워진 고객은 건너뛰고, 다른 셀의 고객은 거절. Odoo가 응답하지 않으면 그 고객만 실패로 보고하고 다음 고객을 계속 처리함. `ListFeatureRequests`는 고객과 상태 조건, 최신순. `ChangeFeatureRequestStatus`는 허용 전이와 변경 기록을 저장하고, 같은 요청 키의 두 번째 요청은 첫 결과를 반환하며, 보낸 현재 상태가 실제와 다르면 거절. 파일: `saas/tests/unit/application/test_feature_requests.py`(신규)
- [ ] 시험 4.3: 가짜 `env`로 script를 실행하면 첫 문장이 `SET TRANSACTION READ ONLY`이고, `after_id` 뒤의 기록만 최대 500건 읽으며, 모델이 없으면 `unread`에 오류 종류만 남김. 파일: `saas/tests/unit/test_feature_requests_script.py`(신규)
- [ ] 시험 4.4: 표 만들기 반복이 안전하고, (고객, 원본 식별자)와 요청 키가 유일하며, 같은 기능 요청의 동시 상태 변경 2개 가운데 1개만 성공함. 파일: `saas/tests/integration/test_postgres_feature_requests.py`(신규, PostgreSQL이 없으면 건너뜀)
- [ ] 시험 4.5: `/feature-requests`의 조건 조회, `/feature-requests/<id>`의 상세와 변경 기록, 상태 변경 양식의 요청 키와 현재 상태, CSRF가 없는 변경의 403, 고객 글의 `<script>` escape, 고객 상세의 수집 버튼 결과(새 건수, 실패). 또한 시험 2.5의 기대 목록에 이 단계의 경로 4개를 더해 17개로 맞추고, 새 POST 2개를 시험 2.3, 2.4, 2.7의 대상에 더함. 파일: `saas/tests/unit/test_delivery_console_feature_requests.py`(신규), `test_delivery_console_security.py`
- [ ] 시험 4.6: `feature-requests-collect [--tenant]`, `feature-requests [--tenant] [--status]`, `feature-request-show --id`, `feature-request-status --id --status --expected --request-key [--note] [--resolved-by]`의 출력과 종료 코드(규칙 거절 2, Odoo 실패 1, 일부 고객 수집 실패 4). 파일: `saas/tests/unit/test_cli.py`
- [ ] 시험 4.7(조건부, P5가 기록을 만들지 않았을 때): `smb.feature.request`는 서비스 함수로만 만들어지고 직접 `create`, `write`, `unlink`는 거절됨. 같은 요청 키의 두 번째 요청은 첫 기록을 반환함. 공개 식별자가 생김. Studio 제작의 `unsupported` 결과가 기록 1개를 만들고 `ready`와 `needs_information`은 만들지 않음. 파일: `custom_addons/agentic_smb/tests/test_feature_request.py`, `custom_addons/agentic_smb_replenishment/tests/test_studio_feature_request.py`(신규, 각 `tests/__init__.py`에 import)
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 4.8(조건부): `smb.feature.request` 모델(`smb.control.record` 상속, 공개 식별자, 글, 이유, 출처 종류와 출처 기록, 회사, 사업장), 접근 행, manifest 버전 올림. 파일: `custom_addons/agentic_smb/models/feature_request.py`(신규), `custom_addons/agentic_smb/models/__init__.py`, `custom_addons/agentic_smb/security/ir.access.csv`, `custom_addons/agentic_smb/__manifest__.py`
- [ ] 작업 4.9(조건부): Studio 제작의 `unsupported` 결과를 저장할 때 기능 요청 기록을 만듦. 파일: `custom_addons/agentic_smb_replenishment/models/studio_authoring.py`, `custom_addons/agentic_smb_replenishment/__manifest__.py`
- [ ] 작업 4.10(조건부): 템플릿 갱신. 임시 control DB를 만들고 `.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli --control-database <임시 DB> upgrade-cell --module base`(템플릿 4개, 약 13~20분). `website`가 있는 DB가 있으므로 `-u agentic_smb`가 아니라 `-u base`를 씁니다.
- [ ] 작업 4.11: domain, ports, DTO, use case 3개. 파일: `saas/domain/feature_request.py`, `saas/application/feature_requests.py`(신규), `saas/application/ports.py`, `saas/application/dtos.py`
- [ ] 작업 4.12: 제어 DB 표 `feature_requests`, `feature_request_events`, `feature_request_cursors`와 저장 어댑터, 시험용 메모리 구현. 파일: `saas/infrastructure/postgres_support.py`, `saas/infrastructure/postgres_feature_requests.py`(신규), `saas/tests/fakes.py`, `saas/tests/wiring.py`
- [ ] 작업 4.13: 읽기 전용 script와 shell 어댑터의 `read_feature_requests`. 파일: `saas/infrastructure/odoo_scripts/feature_requests.py`(신규), `saas/infrastructure/odoo_shell_admin.py`
- [ ] 작업 4.14: composition, CLI 명령 4개, 화면 경로 4개. 파일: `saas/infrastructure/composition.py`, `saas/infrastructure/cli.py`, `saas/infrastructure/delivery_console/routes.py`, `pages.py`, `use_cases.py`
- [ ] 작업 4.15: 납품 절차서에 '납품 화면' 절(시작 명령, 로그인, 화면으로 하는 단계, 명령줄에만 있는 명령)과 기능 요청 처리 순서를 추가하고, 운영 절차서에 `init-control` 다시 실행(새 표)을 적음. 파일: `docs/implementation/b2b-custom-package/delivery-runbook.md`, `docs/implementation/saas-agent-platform/operations-runbook.md`

#### REFACTOR
- [ ] 수집 결과와 인수 점검 결과의 화면 표시를 같은 표 함수로 씀.
- [ ] 연락처 가리기의 정규식을 domain 1곳에만 둠.

#### 품질 게이트
- [ ] saas 전체 시험과 통합 시험 통과(PostgreSQL 실행 중), 새 시험 통과, 커버리지 목표(5절) 달성
- [ ] `dev/smb_os` 전체 시험 통과(기준 수 이상)
- [ ] Odoo 전체 회귀 통과: Windows(`Start-Local.ps1 -Mode test`, 3개 모듈)와 Docker. 조건부 작업을 했으면 새 시험 클래스를 먼저 `--test-tags '/agentic_smb:FeatureRequestTest'`와 `-u agentic_smb`로 1번 실행함
- [ ] ruff(F, E9) 오류 0건(`saas/`, 조건부 작업의 Odoo 파일)
- [ ] Clean Architecture: `saas/domain/feature_request.py`가 표준 라이브러리만 import함, use case가 port만 부름, saas 구조 시험 통과
- [ ] 보안: 상태 변경과 수집 경로의 로그인, 출처, CSRF 거절 시험. 수집 script가 읽기 전용임(시험 4.3). 2단계의 비밀 없음 시험을 새 경로까지 포함해 다시 통과함
- [ ] 실제 확인: 임시 control DB에 시험 고객 1곳을 `provision --package`로 만들고, 그 고객 DB에 기능 요청 1건(P5의 경로 또는 조건부 작업의 Studio 경로)을 만든 뒤, 화면을 시작해 로그인, 고객 목록, 고객 상세, 인수 점검, 진단 양식 검사, 초안 내려받기와 `package-validate`, 기능 요청 수집, 상태 변경을 순서대로 확인함. 같은 컴퓨터의 LAN 주소(`http://<LAN IP>:8095/`)로는 접속되지 않음을 확인함
- [ ] 실제 브라우저: 주요 화면 5개를 PC 폭(1280px)과 375px 폭에서 확인하고, 375px에서 가로 이동이 없음. Browser 창이 숨겨져 확인할 수 없으면 `get_page_text`로 본문을 확인하고 그 사실을 10절에 적음
- [ ] e2e: 사용자 확인 뒤 `stage3/e2e_delivery_rehearsal.py`를 1번 실행해 통과함(모델 호출 1번, 상한 1,000 micro USD)
- [ ] 조건부 작업을 했으면 템플릿 갱신(작업 4.10)이 끝났음

## 7. 위험 평가

| 위험 | 확률 | 영향 | 대응 |
|---|---|---|---|
| 같은 컴퓨터의 다른 사용자, 다른 process, 브라우저가 연 다른 사이트가 화면에 요청을 보냄 | 중간 | 높음 | 로그인 token, `HttpOnly; SameSite=Strict` cookie, `Host` 검사(DNS rebinding), `Origin`과 CSRF 검사, 보안 머리글. 각각 거절 시험(시험 2.2~2.5)을 둡니다. |
| 화면이 실수로 외부 주소에서 listen함 | 낮음 | 높음 | 생성자가 loopback 밖의 주소를 거절하고 원격 허용 선택지가 없습니다(시험 2.1). 4단계에서 LAN 주소 접속 실패를 실제로 확인합니다. |
| 나중에 누군가 화면에 위험한 명령을 더함 | 중간 | 높음 | 닫힌 경로 목록 시험, 주입 목록 시험, 소스 검사 시험(시험 2.5, 2.6)이 실패하므로, 시험을 고치지 않고는 더할 수 없습니다. 3.3절의 '명령줄 전용' 표를 납품 절차서에도 적습니다. |
| 화면 응답에 비밀 값이 섞임 | 낮음 | 높음 | 화면에 비밀을 가진 객체(`secrets`, `WorkerAssignment`)를 넘기지 않고, `pages.py`가 `Secret`을 거절하며, 모든 경로의 응답을 비밀 값으로 검사합니다(시험 2.7). |
| 고객이 쓴 글(실패 글, 기능 요청 글, 진단 양식의 답)이 화면에서 script로 실행됨 | 중간 | 중간 | 모든 값을 `html.escape`로 바꾸고, CSP가 script를 허용하지 않습니다(시험 2.8, 3.2, 4.5). |
| 로그인 token이 terminal 기록 파일에 남음 | 중간 | 낮음 | token은 process가 끝나면 쓸 수 없습니다. 납품 절차서에 화면을 service로 실행하지 않고 사람이 시작한다고 적습니다. |
| P8b와 같은 파일(`cli.py`, `composition.py`, `postgres_support.py`, `test_architecture.py`)을 동시에 고쳐 충돌함 | 중간 | 중간 | 설계 6절 P8은 같은 파일을 수정하지 않는 범위에서만 병행하게 합니다(`implementation-design-20261120.md:637`). 시작 전에 P8b와 순서를 정하고(4.1절), 겹치면 차례로 진행합니다. |
| P1, P5, P8a의 실제 이름과 형식이 이 계획의 가정과 다름 | 높음 | 낮음 | 4.2절의 표로 시작 전에 비교하고, 바뀐 내용을 계획에 반영합니다. |
| P5가 기능 요청 기록을 만들지 않아 이 계획의 범위가 늘어남 | 중간 | 중간 | 조건부 작업 4.8~4.10을 미리 적었고, 추정 시간에 6~8시간을 더했습니다. |
| 셀 전체 수집이 고객 수만큼 Odoo를 시작해 오래 걸림 | 높음 | 낮음 | 화면에서는 고객 1곳씩만 수집하고, 셀 전체는 명령줄로 합니다. 실제 시간은 4단계에서 측정해 10절에 적습니다. |
| 구조 시험을 하위 폴더까지 넓히면 `odoo_scripts/`의 파일이 규칙을 어김 | 낮음 | 낮음 | 그 파일들은 `odoo`만 import한다고 판단합니다(2절). 어기면 1단계에서 예외와 이유를 시험에 적습니다. |
| 설계 8절의 '업그레이드 시간 증가' | 낮음 | 낮음 | 조건부 작업을 하지 않으면 Odoo 화면과 표를 바꾸지 않으므로 템플릿 갱신이 필요 없습니다(`implementation-design-20261120.md:673`). |

## 8. 롤백 전략

- **1단계를 되돌릴 때:** `saas/application/tenant_queries.py`를 지우고, `saas/application/dtos.py`, `saas/infrastructure/composition.py`, `saas/infrastructure/cli.py`, `saas/tests/wiring.py`, `saas/tests/unit/test_cli.py`, `saas/tests/unit/test_architecture.py`의 변경을 되돌립니다. 자료 변경은 없습니다.
- **2단계를 되돌릴 때:** `saas/infrastructure/delivery_console/` 폴더와 2단계의 새 시험 파일을 지우고, `composition.py`와 `cli.py`의 `delivery-console` 부분을 되돌립니다. 자료 변경은 없습니다. 화면 process를 멈추면 다른 service에 영향이 없습니다.
- **3단계를 되돌릴 때:** `routes.py`, `pages.py`, `use_cases.py`의 진단 양식과 초안 부분, `bundle_catalog_json.py`에 더한 함수, `test_delivery_console_intake.py`를 되돌립니다. 자료 변경은 없습니다.
- **4단계를 되돌릴 때:** 기능 요청의 domain, application, 어댑터, script, 화면 경로, CLI 명령, 시험 파일을 되돌립니다. 제어 DB의 새 표 3개는 다른 표가 참조하지 않으므로 그대로 두어도 기존 기능에 영향이 없고, 지우려면 운영자가 백업 뒤에 `DROP TABLE feature_request_events, feature_request_cursors, feature_requests`를 실행합니다. 조건부 작업을 했으면 `custom_addons/agentic_smb/models/feature_request.py`와 Studio 연결을 되돌리고, 작업 4.10 전에 만든 템플릿 백업(`.local/smb-os/backups/` 아래, 작업 4.10에서 경로를 기록함)으로 템플릿을 복원합니다. 고객 DB의 기능 요청 표는 실제 고객이 없는 동안에는 템플릿과 시험 고객을 다시 만드는 방식으로 정리합니다(E4).

## 9. 진행 현황

- 1단계: 고객 조회를 CLI와 화면이 함께 쓰는 용도로 분리했습니다.
- 2단계: 로컬 로그인, 고객 목록·상세, 인수 점검, 판매 묶음과 셀 상태를 연결했습니다.
- 3단계: 진단 양식 검사, 대응하지 못한 업무의 처리 방법과 이유 입력, 패키지 초안 내려받기를 구현했습니다.
- 4단계: 기능 요청 수집, 상태 전이, 변경 이력과 CLI를 확인했습니다. 운영 절차서에 기존 제어 DB 갱신 방법을 적었습니다.

전체: 4/4단계 로컬 확인

## 10. 메모와 배운 점

- 통합 HTTP 검사 한 건에서 로그인, 쿠키, 요청 출처와 CSRF, 요청 크기, 차단된 경로, 인수 점검을 확인했습니다. 구조 시험은 새 하위 폴더의 의존 관계도 검사합니다.
- Edge에서 빈 제어 DB의 고객 목록과 판매 묶음을 확인했습니다. 예시 양식의 주당 기준 시간은 160분이었고, 대응하지 못한 업무의 처리 방법과 이유가 빠졌을 때 양식이 거절됐습니다. 이유를 적은 뒤 패키지 초안을 내려받았고 CLI에서 82개 설치 예정 모듈을 계산했습니다. 375px 폭에서 가로 넘침 없이 화면을 사용할 수 있었습니다.
- 가상 매장의 냉장고 센서 조회 요구로 기존 Studio 제작 경로를 실행했습니다. `gpt-6-luna`의 `unsupported` 결과에서 원본 기능 요청이 생겼습니다. Odoo에 수신된 이벤트 32개와 모델 추적 파일의 내용을 대조했습니다. 실제 모델은 3회 호출됐으며 사용액은 1,477마이크로달러였습니다. 첫 수집은 1건, 다시 수집했을 때는 0건입니다. 실제 제어 DB에서 최초 상태를 ‘검토 중’으로 바꾸고 375px 화면의 이력을 확인했습니다. 근거는 `.local/smb-os/p3-release-20261121/p8c-studio-e2e-verified.json`과 `p8c-feature-browser.log`입니다.
- 최종 조립 코드의 SaaS 시험 1,447개를 실행했고, 환경이 필요한 12개를 건너뛰었습니다. 새 기능 요청 모델이 포함된 템플릿 네 개를 갱신했습니다.

## 11. 미확인 항목

- 설계 문서 11절의 '이 문서는 코드 읽기만으로 썼습니다'는 이 계획에도 그대로 해당합니다. 2026-11-20에 코드와 문서를 읽기만 했고, 시험, Odoo, 화면을 실행하지 않았습니다.
- P1, P5, P8a, P8b는 아직 계획 문서만 있거나 작성 중입니다. 따라서 진단 양식 use case의 이름과 DTO, 기능 요청 기록의 모델 이름과 항목, `BundleView`의 새 항목은 이 계획의 가정입니다(4.2절).
- 구조 시험을 `rglob`로 바꿨을 때 `odoo_scripts/`의 파일이 모두 통과하는지 실행해 확인하지 않았습니다.
- `ThreadingHTTPServer`가 Windows에서 `::1`로 시작되는지, 브라우저가 `localhost`를 `::1`로 해석할 때 `Host` 검사가 기대대로 동작하는지 확인하지 않았습니다.
- 앱의 Browser 창이 loopback 주소의 화면을 표시할 수 있는지 확인하지 않았습니다. Odoo web client는 창이 숨겨지면 비어 보인다는 기록이 있으나, 이 화면은 JS가 없으므로 영향을 받지 않을 것으로 판단합니다.
- 고객 1곳의 기능 요청 수집에 Odoo shell을 1번 시작하는 데 걸리는 시간을 측정하지 않았습니다.
- 기능 요청 글에서 전화번호와 전자우편 외의 개인정보가 얼마나 나오는지 알 수 없습니다.

## 12. 설계 문서와 다른 점

- **화면 로그인 token의 보관.** 근거 조사 q6 4.8절은 화면의 운영자 token을 비밀 저장소에 두자고 제안했습니다. 이 계획은 process 시작마다 새 token을 만들고 메모리에만 둡니다(3.2절). 설계 문서 본문(5.20절)은 token 방식을 정하지 않았으므로 설계 결정(E 번호)과 충돌하지 않습니다. 설계 문서 5.20절에 '화면은 시작마다 만드는 로그인 token과 같은 출처 검사로 보호한다'는 문장을 더하는 것을 제안합니다.
- **화면의 범위.** q6 4.8절은 고객 환경 생성, 연결 등록, 재고 보충 등록도 화면에 두는 안을 적었습니다. 이 계획은 1~2주 추정과 완료 기준에 맞춰 이 명령들을 명령줄에 남깁니다(3.3절). 설계 문서 본문은 화면에 둘 명령의 목록을 정하지 않았으므로, 5.20절에 3.3절 표의 구분을 참조로 더하는 것을 제안합니다.
- **기능 요청 기록의 위치.** 설계 문서 5.8절 4번은 '공급사 기능 요청 목록 기록'의 위치를 정하지 않았습니다. 이 계획은 원본을 고객 DB에, 공급사 처리 상태를 제어 DB에 둡니다(3.2절). 5.8절 4번에 이 구분을 적는 것을 제안합니다.
- **CLI의 직접 읽기.** 설계 5.20절은 화면이 '기존 use case'를 부른다고 적었지만, `list`, `show`, `package-show`, `acceptances`, `backups`는 지금 use case가 없습니다(`cli.py:355-364`, `:379-380`, `:404`, `:408`). 따라서 1단계에서 읽기 use case를 새로 만듭니다.
