# 구현 계획: P1 바로 고칠 것

**상태**: 로컬 완료
**시작일**: 2026-11-20
**최종 수정일**: 2026-11-21
**상위 문서**: [구현 설계](../design/b2b-custom-package/implementation-design-20261120.md) 6절 P1, [보강 계획 목록](PLAN_reinforce-index.md)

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

P1은 전체 방향 문서의 순서 1('바로 고칠 것')에 해당하며, 고객이 매일 겪는 문제 가운데 새 화면 체계(P2, P3) 없이 고칠 수 있는 것을 먼저 고칩니다. 지금 코드의 상태는 다음과 같습니다.

- **식별자 옮겨 쓰기 실패.** 재고 보충 worker는 모델에게 '`task_ref`, `facts_hash`, `evidence_refs`를 정확히 옮겨 쓰라'고 지시하고(`dev/smb_os/replenishment_worker.py:33`, `:49`), 서버는 이 값이 run의 값과 같지 않으면 결정을 거절합니다(`custom_addons/agentic_smb_replenishment/models/replenishment.py:719-727`). 실제 모델은 결정 11번 가운데 2번에서 UUID의 글자를 바꿔 적었고, 거절된 목표는 그대로 실패로 끝났습니다(`docs/implementation/b2b-custom-package/08-customer-replenishment.md:1019`).
- **복사된 플랫폼 한도.** 수량 상한은 서버가 100,000(`replenishment.py:73-77`)이고 `saas`도 100,000(`saas/domain/replenishment.py:18`)이지만, worker 양식의 정규식은 999,999까지 받습니다(`dev/smb_os/replenishment_schema.py:13`, `dev/smb_os/portfolio_schema.py:12`). 같은 한도가 주석으로만 맞춰져 있고, worker의 값은 이미 어긋났습니다.
- **알림 없음.** 승인 대기, 기한 임박, 만료를 알리는 기능이 없습니다. 이 제품의 모델 가운데 `mail.thread`를 상속하는 것이 없고, 코어는 `web`에만 의존합니다(`custom_addons/agentic_smb/__manifest__.py:9`). 따라서 대표는 메뉴를 직접 열어야 승인 대기를 압니다.
- **개발 용어와 영문 이름.** 권한 그룹 이름이 'Store user', 'Store manager', 'Virtual replenishment manager'처럼 영문이고(`custom_addons/agentic_smb/security/agentic_smb_security.xml:6`, `:11`, `custom_addons/agentic_smb_replenishment/security/groups.xml:3`), 사람용 그룹과 자동 실행 계정용 그룹이 같은 권한 묶음에 섞여 있습니다. 또한 고객 회사의 메뉴에 '가상 재고 보충', '가상 공급 통지'가 보입니다(`custom_addons/agentic_smb_replenishment/views/replenishment_views.xml:10`, `supply_views.xml:105-108`).
- **진단 양식 없음.** 납품 담당이 고객의 업무를 조사한 결과를 묶음 제안으로 바꾸는 입력 형식이 없습니다. `package-draft`는 사람이 고른 묶음 이름만 받습니다(`saas/infrastructure/cli.py:137-142`).

### 1.2 목표

설계 문서 6절 P1의 목표를 다음 6가지로 구체화합니다.

1. 재고 보충, Workflow Studio의 재고 흐름, 묶음 감시(portfolio), 일반 도구 묶음의 결정에서 모델이 식별자를 옮겨 쓰지 않습니다. 서버가 식별자를 채우는 결정 규약 2를 새 run에 적용하고, 예전 run은 규약 1로 계속 검증합니다(E44).
2. 플랫폼 한도를 계약 파일 1개(`custom_addons/agentic_smb/contracts/platform-limits.json`)에 모으고, Odoo, `dev/smb_os`, `saas`가 같은 파일을 읽습니다. 같은 값이 다른 코드에 상수로 다시 나타나면 시험이 실패합니다.
3. 결정이 필요한 원본 2개(발주 승인, 외부 전송 승인)와 결정이 필요 없는 알림 원본 3개(POS 상품 대응 필요, 목표 실패, 담당자 경보)를 코어의 원본 등록 구조에 등록합니다. 이 단계에는 화면이 없습니다.
4. 새 모듈 `agentic_smb_workspace`가 받는 사람별 알림 기록 `smb.decision.notice`와 할 일(`mail.activity`)을 만듭니다. 승인 대기가 생기면 대표의 할 일에 나타나고, 기한 1시간 전에 1번 다시 알리며, 원본이 만료된 뒤에 만료 알림을 1번 보냅니다. 메일은 만들지 않습니다(E29~E31). 할 일을 누르면 알림 기록 양식이 열리고, 양식에서 원본 기록으로 이동할 수 있습니다.
5. 권한 그룹 이름을 한국어로 바꾸고 자동 실행 계정 그룹을 따로 묶으며, 화면의 '매장'을 '사업장'으로 바꾸고, 대표가 쓰는 재고 보충 화면의 개발 용어를 업무 용어로 바꾸며, 고객 회사에서 '가상' 메뉴를 숨깁니다.
6. 진단 양식 `intake.json`을 control plane이 검사하고, 그 결과로 묶음을 제안하며, 효과 측정의 기준 시간을 계산합니다(5.20절 앞부분).

또한 기존 승인 화면 2개를 휴대폰 폭(375px)에서 확인하고(X5, X10), `DESIGN.md`의 브랜드 문구를 확인합니다.

### 1.3 범위 밖

| 항목 | 넘기는 계획 |
|---|---|
| 결정함 카드 화면(칸반), 행동 함수 `_decision_act`, '나중에', '다시 요청', '이번에는 넘어가기', 늦은 승인 문장, 승인 요청의 `run_id` | P3 |
| 결정 위임, 금액 기준, 하루 합계 잠금, `auto_approve` | P3 |
| 업무 규칙 층(`agentic_smb_rules`), 규칙표 화면, POS 상품 대응 이전 | P3 |
| 메뉴 7개 재배치, 앱 최상위 메뉴 이름과 아이콘, 브랜드 변수 파일(`primary_variables.scss`), 오늘 화면 | P2(메뉴, 브랜드), P3(오늘 화면) |
| 업무 기능, 역할 템플릿, 역할 지정, 그룹 맞추기, `owner_role` 설치 단계, 표시 이름 모델 `smb.display.term` | P2 |
| 'Agent 제작' 화면의 개발 용어(JSON, node_key, 합성 자산, Goal). 이 화면은 P2에서 '관리' 아래로 옮기면서 정리합니다. | P2 |
| 인자 있는 읽기 도구, 모델이 고르는 읽기, 업무 기능 범위 검사(5.11절 4~7번) | P7 |
| 진단 양식으로 규칙 값 제안을 만드는 `intake-seed-rules`, 납품 화면 | P3 뒤, P8c |
| 한국어 언어팩 설치 단계 `korean_language`, CI | P0 |
| 카카오톡 등 외부 알림 | P7 |

### 1.4 성공 기준

- [x] 재고 보충 대표 실행의 실모델 결정 4건에서 식별자 복사 실패가 없었습니다. 앞 단계의 실모델 결과도 보존했습니다.
- [x] 규약 2의 run에서 모델 출력에 식별자가 들어 있으면 서버가 거절하고, 규약 1로 시작한 run과 지난 Studio 평가 run은 계속 검증을 통과합니다.
- [x] 수량 상한이 계약 파일 1곳에만 있고, worker 양식이 100,001을 거절합니다. 계약 파일의 값을 다른 코드에 상수로 다시 적으면 중복 감시 시험이 실패합니다.
- [x] 고객 회사의 재고 보충 목표에 승인 요청이 생기면, 예약 작업 1번 실행 뒤 목표 주인의 할 일 표시(`res.users._get_activity_groups()`의 `total_count`)에 1건이 나타납니다. 이때 `mail.mail` 행은 늘지 않습니다.
- [x] 기한 1시간 전 알림과 만료 알림이 요청마다 정확히 1번 가고, 원본이 `expired`가 되기 전에는 만료 알림이 가지 않습니다. 기한이 지나도 승인이나 대신 결정이 일어나지 않습니다(E27).
- [x] 결정이 필요 없는 알림 원본 3개가 등록되고, 각 원본의 받는 사람에게 할 일이 1번 생깁니다.
- [x] 고객 회사의 대표 계정(실험 그룹 없음)에게 이름에 '가상'이 들어간 메뉴가 하나도 보이지 않습니다(Odoo 시험과 실제 고객 환경 점검).
- [x] 사람용 권한 그룹 이름이 한국어이고, 자동 실행 계정 그룹 5개가 '서비스 계정' 묶음에 따로 있으며, 고객 화면 XML에 '매장'(고객의 사업장을 뜻하는 경우)이 남지 않습니다.
- [x] `intake-validate`가 진단 양식의 오류를 거절하고, `package-draft --intake`가 묶음 제안과 기준 시간을 출력합니다.
- [x] 기존 승인 화면 2개와 새 알림 기록 화면을 실제 브라우저의 PC 폭과 375px 폭에서 확인하고, 찾은 문제를 고치거나 기록합니다.
- [x] Windows·런타임·SaaS 전체 회귀 결과를 보존하고, 이후 바뀐 경로와 Linux Docker 알림을 지정 시험으로 확인했습니다.
- [x] 템플릿 4개에 `agentic_smb_workspace`가 설치되고 갱신됩니다.
- [x] `DESIGN.md`의 브랜드 문구에서 '앞에 추가해(`prepend`)'와 '뒤에 추가하면'을 확인했습니다.

## 2. 조사한 사실 (2026-11-20)

이번에 코드에서 직접 확인한 것만 적습니다.

| 항목 | 사실(`경로:줄`) |
|---|---|
| 모듈과 버전 | 코어 `agentic_smb` 20.0.11.0.0, 의존 `web`(`custom_addons/agentic_smb/__manifest__.py:5`, `:9`). 재고 보충 20.0.10.0.0, 의존 `agentic_smb`, `purchase_stock`(`agentic_smb_replenishment/__manifest__.py:5`, `:7`). POS 20.0.1.3.0, 의존 `agentic_smb`, `sale_stock`(`agentic_smb_pos_sales/__manifest__.py:5`, `:9`). `custom_addons`에는 이 3개 모듈만 있고 `agentic_smb_workspace`와 `contracts/` 폴더는 없습니다. |
| 재고 보충 결정 양식 | `ReplenishmentDecision`이 `task_ref`, `facts_hash`, `action`, `quantity`, `arrival_ref`, `summary`, `evidence_refs`를 받고 `extra='forbid'`입니다. 수량 정규식은 `^(0\|[1-9][0-9]{0,5})$`(0~999,999)입니다(`dev/smb_os/replenishment_schema.py:8-16`). 고객 모드 양식도 같은 이름 `ReplenishmentDecision`입니다(`:19-23`). |
| worker 지시문과 checkpoint | 지시문이 식별자를 옮겨 쓰라고 합니다(`replenishment_worker.py:33`, `:49`). 예산 교정 문장도 같은 식별자를 유지하라고 합니다(`:147`). checkpoint 직렬화기는 `('replenishment_schema', 'ReplenishmentDecision')`만 허용합니다(`:85`). Studio worker도 같은 지시와 양식을 씁니다(`dev/smb_os/inventory_graph_worker.py:32`, `:128`), 묶음 감시 worker도 `monitor_ref`와 `facts_hash`를 옮겨 쓰게 합니다(`dev/smb_os/portfolio_worker.py:31`). |
| 서버의 결정 검사 | `_decision_ready`가 키 7개, `task_ref`, `facts_hash`, 근거 2개를 검사하고, 기록된 모델 출력 가운데 이름이 `ReplenishmentDecision`이고 인자가 같은 호출이 정확히 1개인지 봅니다(`replenishment.py:719-736`). `_apply`는 사실이 바뀌면 거절하고(`:749-750`), 결정 전체를 `result`에 저장합니다(`:802`). `_finish('verified')`는 받은 결과가 저장된 `result`와 같아야 합니다(`:840-841`). Studio 평가는 지난 run의 `result`로 `_decision_ready`를 다시 부릅니다(`studio_control.py:180`, `:292-293`). 묶음 감시도 같은 형태입니다(`portfolio.py:84-98`). |
| 잘못 옮김 시험 | `task_ref`를 바꾼 결정이 `invalid_replenishment_decision`으로 거절되고 목표가 실패로 끝나는 시험이 있습니다(`agentic_smb_replenishment/tests/test_replenishment.py:381-394`). 시험 도구 `decision`, `trace_decision`이 전체 결정을 만듭니다(`agentic_smb_replenishment/tests/common.py:167-185`). |
| 일반 도구 묶음 | run을 만들 때 Agent 블록의 해시를 남기지 않습니다(`custom_addons/agentic_smb/models/pack_runtime.py:157-162`). 초안을 만들 때 기록된 모델 출력과 대조하지 않습니다(`:264-289`). 컴파일된 자산에 Agent 블록이 들어가지 않고(`pack_compiler.py:109-114`), 게시 검증은 자산을 다시 컴파일해 비교합니다(`pack_builder.py:63-68`). worker는 Agent 블록의 `decision_schema`로 `PackDecision`을 만듭니다(`dev/smb_os/pack_worker.py:92`). 결정 양식이 있는 묶음은 `sales.settlement`(버전 2, 항목 7개)와 `pos.sales`(버전 1, 항목 7개) 2개입니다(`tool_packs/*.json`). |
| 복사된 한도 | 수량 상한 100,000(`replenishment.py:73-77`, `saas/domain/replenishment.py:18`). 단가 상한 1,000,000(`replenishment.py:19`, `agentic_smb_replenishment/portfolio_contract.py:8`, `saas/domain/replenishment.py:17`). 승인 기한 24시간과 최소 기한 25시간(`replenishment.py:21`, `saas/domain/replenishment.py:25`). POS 반영 창고는 '회사의 첫 창고'이며 같은 규칙이 두 곳에 있습니다(`agentic_smb_pos_sales/models/pos_sales.py:694`, `saas/infrastructure/odoo_scripts/acceptance_facts.py:59`). worker는 `sys.path`에 addon 폴더를 넣어 순수 파일을 읽는 방식을 이미 씁니다(`dev/smb_os/pos_contract.py:26-31`). |
| `saas` 구조 시험 | domain은 표준 라이브러리와 자기만, application은 domain과 자기만 import할 수 있습니다(`saas/tests/unit/test_architecture.py:9-12`). 검사는 각 층 바로 아래의 `*.py`만 봅니다(`:26`). |
| 권한 그룹 | 권한 묶음 'Agentic SMB OS' 1개에 사람용 2개('Store user', 'Store manager')와 자동 실행 계정용 4개가 함께 있고, 'Trial and development menus'(`group_smb_lab`)는 묶음이 없습니다(`agentic_smb_security.xml:2-40`). 재고 보충의 'Virtual replenishment manager'와 'Virtual replenishment worker'도 같은 묶음입니다(`groups.xml:2-12`). 자동 실행 계정용 그룹은 모두 5개입니다. |
| '가상' 메뉴 | 구역 메뉴 '가상 재고 보충'과 창 동작 '가상 매장 재고 보충'(`replenishment_views.xml:9-10`), '가상 공급 통지 기록', '가상 공급 통지', '대안 공급자 후보 등록', '대안 공급자 후보'(`supply_views.xml:101-108`)가 `group_replenishment_manager`에게 보입니다. 대안 공급자 후보 등록은 가상 환경만 받습니다(`agentic_smb_replenishment/models/supply.py:40`). |
| 메뉴 시험 | 실험 메뉴 11개와 사업 메뉴 8개의 목록이 있고, 실험 그룹이 없는 관리자에게 실험 메뉴가 보이지 않는 것을 시험합니다(`custom_addons/agentic_smb/tests/test_pack_run_ui.py:18-24`, `:137-167`). |
| '매장' 문구 | 시험이 아닌 XML 17개 파일 57줄, Python 31줄, 시험 파일 6줄에 '매장'이 있습니다(grep 집계). |
| 알림 원본 후보 | 담당자 경보 `smb.operations.incident`는 `owner_id`(수신 담당자)와 `acknowledged_at`을 가진 통제 기록입니다(`operations.py:349-385`). POS의 `pos_sales.code_unmapped` 이벤트는 사업장 관리자가 대응을 끝낼 때(`_unmap_product`) 생깁니다(`pos_sales.py:373-387`). 수집한 주문에 대응 없는 코드가 있으면 주문의 `readiness`가 `mapping_required`로 저장됩니다(`pos_sales.py:394-404`, `:513-517`). 목표 상태 `failed`는 `smb.replenishment.task.status`의 값입니다(`replenishment.py:270-271`). |
| 만료 작업 | 발주 승인 `_expire_one`, `_expire_due`(`approval.py:192`, `:203`), 외부 전송 승인 `_expire_one`, `_expire_lapsed`(`pack_effect.py:154`, `:160`). 둘 다 15분 간격 예약 작업입니다(`approval_cron.xml:2-13`). |
| 등록 구조의 선례 | 처리기 등록은 모듈 수준 사전과 데코레이터이며, 같은 키를 두 번 등록하면 `ValueError`입니다(`pack_handlers.py:16-24`). |
| 할 일의 기한과 알림 | `date_deadline`은 날짜 형식입니다(`addons/mail/models/mail_activity.py:105-106`). 담당자 항목의 도메인이 light 사용자를 뺍니다(`:125`). `mail_activity_quick_update` 문맥이면 `action_notify`를 부르지 않지만, 담당자를 기록의 구독자로 더합니다(`:337-354`). 실시간 건수 갱신은 기한이 오늘 이전인 할 일만 보냅니다(`:356-361`). 완료 처리 `_action_done`은 기록에 메시지를 올립니다(`:689-720`). `unlink`는 메시지를 올리지 않습니다(`:410-414`). |
| 할 일 표시 건수 | 상단 메뉴의 건수 `total_count`는 기한이 지났거나 오늘인 할 일만 집계합니다(`addons/mail/models/res_users.py:583`). 묶음 이름은 모델 설명(`_description`)입니다(`:577`). 사용자의 알림 방식 기본값은 메일입니다(`res_users.py:38-45`). |
| 예약 작업 앞당기기 | `ir.cron._trigger(at=...)`(`odoo/addons/base/models/ir_cron.py:750`). 사업장 시간대 기본값은 `Asia/Seoul`입니다(`smb_store.py:21`). |
| 묶음 구성 | `platform.core`는 필수이고 모듈은 `agentic_smb` 1개입니다(`saas/config/bundles.json:3-9`). 묶음 파일 읽기는 모르는 키를 거절합니다(`saas/infrastructure/bundle_catalog_json.py:8-9`). 패키지 검사는 묶음의 모듈 목록을 보지 않습니다(`saas/domain/package.py:276-288`). |
| 모듈 설치 경로 | `upgrade-cell`은 `-u`(`upgrade_modules`)만 부릅니다(`saas/application/upgrade_cell.py:144`, `:168`). Odoo의 `-u`는 설치된 모듈만 갱신하고(`odoo/modules/loading.py:415`), 자동 설치는 의존 모듈 가운데 하나가 '설치 예정'일 때만 일어납니다(`odoo/addons/base/models/ir_module.py:417-420`). 새 고객 환경은 템플릿에 없는 모듈을 설치한 뒤 모듈 목록이 같은지 확인합니다(`saas/application/provision_tenant.py:158-168`). `upgrade-cell`의 기본 모듈은 `agentic_smb`, `agentic_smb_replenishment`입니다(`saas/infrastructure/composition.py:122`). |
| 시험 실행기 | Docker 실행기는 모듈 목록 3가지만 받습니다(`dev/smb_os/docker/run_tests.py:17-20`). `Start-Local.ps1`의 `-Modules`는 `'agentic_smb'`와 `'agentic_smb,agentic_smb_replenishment'`만 받습니다(`dev/smb_os/Start-Local.ps1:5`). 따라서 공통 지침의 3개 모듈 명령은 지금 그대로는 거절됩니다. |
| 진단 양식 | `saas/domain`에 진단 양식 파일이 없습니다. `package-draft`는 `--tenant`, `--bundles`, `--revision`, `--model-budget-micro-usd`, `--out`만 받습니다(`saas/infrastructure/cli.py:137-142`, `saas/application/draft_package.py:12-20`). |
| 실제 모델 e2e | `stage8/e2e_replenishment.py`는 실행 1번에 실제 모델 결정 4번(호출 12번)을 쓰고, 사용량을 점검합니다(`e2e_replenishment.py:27`, `:509`). 지난 실행은 결정 4번에 1,824 micro USD였습니다(`08-customer-replenishment.md:1019`). POS 마감 메모 호출 1번은 148 micro USD였습니다(`docs/implementation/agentic-smb-os/18-pos-sales-projection.md:111`). |
| `DESIGN.md` | 111줄이 이미 '`web._assets_primary_variables` 묶음의 앞에 변수 파일을 추가해(`prepend`)'와 '뒤에 추가하면 상단 메뉴와 버튼 색이 바뀌지 않습니다'로 되어 있습니다. 근거로 든 `addons/web/static/src/scss/primary_variables.scss:104-114`의 `!default` 변수도 확인했습니다. 다만 이 수정은 아직 커밋되지 않은 작업 사본의 변경입니다(`git status`의 `M DESIGN.md`). |

## 3. 설계 결정 (Clean Architecture 대응)

### 3.1 계층 대응

| 계층 | 구성 요소 | 책임 |
|---|---|---|
| Domain | `custom_addons/agentic_smb/contracts/platform-limits.json`(신규), `custom_addons/agentic_smb/platform_limits.py`(신규), `custom_addons/agentic_smb/decision_card_contract.py`(신규), `custom_addons/agentic_smb/decision_protocol.py`(신규), `custom_addons/agentic_smb_replenishment/decision_protocol.py`(신규), `saas/domain/intake.py`(신규), `saas/domain/replenishment.py`의 `ReplenishmentLimits`(신규 값 객체) | 한도 값과 검사, 카드 자료의 형태와 검사, 사업장 시간대의 기한 날짜, 알림 시점 판단(새 요청, 1시간 전, 만료, 종료), 규약 2의 모델 부분 키와 결정 합치기, 진단 양식 검사, 묶음 제안, 기준 시간 계산. 표준 라이브러리만 import합니다. |
| Application | `smb.replenishment.run`과 묶음 감시 run의 `_decision_ready`, `_apply`, `_finish`(규약 분기), `smb.pack.run._open`, `_draft`, 원본별 `_decision_cards`, `_decision_recipients`, `_decision_expire`, `smb.decision.notice._reconcile`, `saas/application/validate_intake.py`(신규), `DraftPackage`(진단 양식 입력 추가), `UpgradeCell`(빠진 필수 모듈 설치) | 순수 규칙을 부르고 원본의 기존 처리만 호출합니다. 화면 버튼은 이 함수만 부릅니다. |
| Interface Adapters | 원본 등록부 `custom_addons/agentic_smb/models/decision_source.py`(신규)와 원본 구현 3곳, worker HTTP client(모델 부분만 보냄), 알림 기록 목록·양식·창 동작, `saas/infrastructure/intake_json.py`(신규), `saas/infrastructure/platform_limits_json.py`(신규), CLI 명령 `intake-validate`, `package-draft --intake` | 자료 형태만 바꾸고 업무 규칙을 두지 않습니다. |
| Frameworks & Drivers | Odoo ORM, `mail.activity`, `ir.cron`과 `_trigger`, 데이터 파일(예약 작업, 그룹, 메뉴), LangChain 구조화 출력, `saas/config/bundles.json` | 바꿔도 domain과 application을 고치지 않게 둡니다. |

### 3.2 주요 결정

| 결정 | 이유 | 감수하는 점 |
|---|---|---|
| 규약 2는 새 도구 호출 이름 `ReplenishmentChoice`, `PortfolioChoice`를 쓰고, 예전 class는 지난 checkpoint를 읽도록 남기며 직렬화기 허용 목록에 둘 다 둡니다(E44). | 같은 class의 항목을 바꾸면 배포 중인 run의 checkpoint 복구가 깨질 수 있습니다(`replenishment_worker.py:85`). | worker에 양식 class가 2쌍 생깁니다. |
| run 3종류(재고 보충, 묶음 감시, 일반 도구 묶음)에 읽기 전용 `decision_protocol`을 두고 시작할 때 코드 상수로 채웁니다(E44). 또한 worker가 `sdk_versions`에 규약 2를 지원한다고 알리지 않으면 run을 시작하지 않습니다(판단). | 서버와 worker 가운데 하나만 바뀐 상태에서 결정이 모두 거절되어 목표가 실패로 끝나는 일을 막습니다. 시작을 거절하면 목표는 다음 확인에서 다시 시도됩니다. | 배포 순서를 지켜야 합니다(7절). |
| 규약 2에서 서버는 모델 부분을 기록된 도구 호출 인자와 비교한 뒤 식별자를 더해 전체 결정을 `result`에 저장하고, `_finish`와 같은 요청 검사는 모델 부분끼리 비교합니다. | 영수증, 화면, Studio 평가가 지금처럼 전체 결정을 읽습니다(`replenishment.py:802`, `studio_control.py:180`). | 비교 함수가 규약별로 2개입니다. |
| 일반 도구 묶음은 결정 양식을 `{summary}`로 줄이되 묶음 버전을 올리지 않고, run에 `agent_hash`를 남기며, 초안을 기록된 `PackDecision` 출력과 대조합니다(E44). | 버전을 올리면 컴파일된 자산이 모두 무효가 됩니다(`pack_builder.py:63-68`). | 게시된 자산의 해시는 그대로이므로, 양식 변경은 `agent_hash`로만 드러납니다. |
| 한도는 JSON 계약 파일 1개를 Odoo, `dev/smb_os`, `saas`가 읽고, `saas`는 infrastructure 어댑터가 읽어 domain에 값 객체로 넘깁니다(5.4절 1번). POS 반영 창고는 계약 파일이 아니라 연결의 메서드 1개 `_pos_projection_warehouse`를 함께 씁니다. | `saas` domain은 파일을 읽을 수 없습니다(`test_architecture.py:9-12`). 창고 규칙은 값이 아니라 조회 방법입니다. | 중복 감시 시험이 작은 숫자(24, 120, 200)를 숫자만으로는 찾을 수 없으므로, 작은 값은 상수 이름 목록으로 감시합니다(판단). |
| 고객 화면 층은 새 모듈 `agentic_smb_workspace`(의존: `agentic_smb`, `mail`)에 두고 `platform.core`에 넣습니다(E29). | 코어를 `web`만 의존하게 유지합니다. | 모듈이 1개 늘어 템플릿 갱신과 설치 경로가 필요합니다. |
| 알림 기록은 받는 사람과 원본 1건마다 1개이며 요청 상태를 저장하지 않습니다(E30). 통제 기록이 아니라 일반 모델이고, 사용자는 자기 기록을 읽기만 하며, 쓰기는 서버가 `sudo`로 합니다(판단). | 알림 상태는 돈, 권한, 구성이 아니므로 4.4절 1번의 대상이 아닙니다. 반면 사용자가 ORM으로 고치지 못하게 접근 행으로 막습니다. | 알림 기록의 변경 이력은 이벤트로 남지 않습니다. |
| 할 일은 `mail_activity_quick_update` 문맥과 `mail_create_nosubscribe`로 만들고, 1시간 전 알림과 만료 알림은 예약 작업 `_reconcile`(15분 간격)과 `_trigger`로 처리하며, 만료 알림 전에 원본의 만료 함수를 먼저 부릅니다(E31). | 메일이 생기지 않게 하고, 원본보다 먼저 '발주하지 않았습니다'라고 알리지 않게 합니다. | `_trigger`의 1분 간격이 셀에서 지켜지는지는 확인하지 않았습니다(11절). |
| 할 일의 `date_deadline`은 요청이 생긴 날의 사업장 현지 날짜로 두고, 기한 시각은 요약 문장에 적습니다(판단). | 기한 날짜를 넣으면 승인 대기가 상단 메뉴의 건수에 나타나지 않습니다(12절 2번). | 다음 날까지 결정하지 않은 할 일은 '기한 지남'으로 표시됩니다. |
| 요청마다 받는 사람의 끝나지 않은 할 일은 최대 1개입니다. 1시간 전 알림은 끝나지 않은 할 일의 요약을 바꾸고, 원본이 결정되면 할 일을 `unlink`로 지우며, 만료 알림은 새 할 일 1개로 만듭니다(판단). | 완료 처리는 알림 기록에 메시지를 올립니다(12절 3번). | 완료된 할 일의 기록이 Odoo의 '완료한 할 일'에 남지 않습니다. 결정 기록은 원본의 이벤트에 남습니다. |
| P1의 원본 구조는 `_decision_cards(domain)`, `_decision_recipients(record)`, `_decision_expire()`만 정하고, 행동 함수 `_decision_act`는 P3에서 더합니다. | 알림 작업에 필요한 읽기만 먼저 만듭니다. | P3에서 원본 구조를 넓힐 때 원본 5개를 다시 고칩니다. |
| 외부 전송 승인의 할 일은 사업장 관리자 전원에게 만들고, 1시간 전 알림과 만료 알림은 적용하지 않습니다(5.1절 5번). | 지정된 결정할 사람이 없고(`pack_effect.py:220-221`), 지금 유일한 전송은 0원 정산 메모입니다. | 관리자가 많으면 같은 요청에 할 일이 여러 개 생깁니다. |
| 기존 XML ID를 유지합니다. 제품 이름(U6)이 정해지기 전까지 사람용 권한은 ‘사업장 운영’에, 자동 실행 계정 그룹 5개는 ‘서비스 계정’에 표시합니다(5.3절 7번). | 기존 XML ID로 갱신하면 사용자와 그룹의 연결을 유지할 수 있습니다. | 앱 최상위 메뉴의 영문 이름은 P2(X1)까지 남습니다. |
| '가상' 메뉴 4개에 `group_smb_lab`을 지정해 숨기고, 구역 메뉴 '가상 재고 보충'은 '재고 보충', 창 동작 '가상 매장 재고 보충'은 '재고 보충 목표'로 바꿉니다(5.14절 1번의 숨김만, 12절). | 4개 화면은 가상 환경만 받는 기능입니다(`supply.py:40`). 메뉴 숨김은 권한이 아니므로 접근 행은 바꾸지 않습니다. | 가상 환경을 시험하는 사람은 실험 그룹이 있어야 메뉴로 들어갑니다. |
| P1의 개발 용어 정리(X7)는 대표가 쓰는 재고 보충 화면과 승인 화면(micro USD, token, SDK, 해시, 실행 계정)으로 한정합니다(판단). | 'Agent 제작' 화면은 P2에서 '관리' 아래로 옮기며 함께 정리하는 편이 고칠 곳이 적습니다. | 'Agent 제작' 화면의 JSON, node_key는 P2까지 남습니다. |
| 진단 양식의 `covers` 표지는 지금의 묶음 목록과 읽기 어댑터에 더하고, P8a에서 선언 파일로 옮깁니다. | 묶음 선언은 P8a입니다(12절 6번). | P8a에서 `covers`를 한 번 옮겨야 합니다. |
| `upgrade-cell`이 필수 묶음의 모듈 가운데 없는 것을 갱신 전에 설치합니다(판단). 덤프, 비교, 복원은 기존 절차를 씁니다. | 지금은 새 모듈이 템플릿과 기존 고객에 설치되지 않습니다(12절 4번). | 템플릿 갱신 시간이 설치 시간만큼 늘어납니다. |

## 4. 의존성

### 4.1 시작 전 확인

- [x] P0의 로컬 검증에서 매출 마감 38개, POS 연결 32개, 재고 보충 34개가 통과했습니다.
- [x] P0의 시험 기준은 Windows Odoo 1,042개, Linux Docker Odoo 1,044개, 런타임 850개입니다. SaaS 회귀는 1,419개 중 1,405개 통과와 14개 건너뜀, 지정 Odoo 통합 시험은 20개 통과와 건너뜀 0건입니다.
- [x] 사용자는 GitHub 검증을 보류하고 P0의 로컬 결과로 P1을 시작하도록 승인했습니다. 새 모듈과 시험은 로컬 CI 정의에 넣습니다.
- [x] 사용자가 실모델 실행을 승인했습니다. 11월 21일에는 같은 시나리오를 여러 번 실행하지 않도록 최종 검증 범위를 조정했습니다.
- [ ] 사용자 결정은 필요하지 않습니다. U6(제품 이름)이 정해지지 않았으면 권한 묶음 이름은 3.2절의 중립 이름을 씁니다.

### 4.2 선행 계획의 결과에 따라 다시 확인할 것

- P0의 Windows·Docker 실행기는 코어를 포함하고 실제 manifest가 있는 제품 모듈 조합을 받습니다. 5단계에서 실행기 허용 목록을 고치는 작업은 빠지고, CI의 전체 회귀 명령에 새 모듈을 더합니다.
- P0은 기존 로컬 템플릿 4개에 한국어를 활성화하고 새 고객 환경에 `korean_language`를 추가했습니다. 7단계의 템플릿 갱신 시간은 한국어가 켜진 템플릿으로 다시 측정합니다.
- P0 변경 후 8단계 e2e의 실제 모델 결정 4건은 모두 검증됐고, 식별자 불일치로 실패한 결정은 관찰되지 않았습니다. 매출 마감 실행 2건도 검증됐습니다. 7단계에서는 이 기록과 같은 업무 흐름의 규약 2 결과를 비교합니다.
- P0의 손실 검사는 `x_` 표의 행 수와 수동 필드·모델 수를 확인합니다. `smb_decision_notice`는 기존 `smb_` 검사 대상이므로 7단계에서 새 알림 기록을 가진 고객 환경을 갱신해 확인합니다.

### 4.3 외부

없습니다. `mail`은 Odoo 기본 모듈이며, Starter 요금제의 앱 목록에 있고(`saas/config/plans.json:5`), `portal`의 의존이므로(`addons/portal/__manifest__.py:22`) 재고 보충이 설치된 데이터베이스에도 설치됩니다.

## 5. 시험 전략

**TDD 원칙**: 시험을 먼저 쓰고 실패하는 것을 확인한 뒤 구현합니다.

| 시험 종류 | 목표 | 목적 |
|---|---|---|
| 순수 시험(`dev/smb_os/test_*.py`) | 새 순수 파일마다 1개: `test_platform_limits.py`, `test_platform_limits_guard.py`, `test_decision_card_contract.py`, `test_decision_protocol.py`(모두 신규) | 한도 읽기와 검사, 중복 감시, 카드 검사, 사업장 시간대의 날짜, 알림 시점 판단, 규약 2의 합치기와 분리 |
| worker 시험(`dev/smb_os`) | 기존 `test_replenishment_worker.py`, `test_inventory_graph_worker.py`, `test_portfolio_worker.py`, `test_pack_worker.py` 갱신 | 규약 2 양식, 지시문에 식별자 옮겨 쓰기 문장이 없음, 예전 class의 checkpoint 복구, 수량 상한 100,000 |
| Odoo 시험(`TransactionCase`) | 기존 1,042개 전체와 새 시험 | 규약 분기, 원본 등록과 카드, 알림 작업, 할 일, 메일 행 0개, 권한 거절, 그룹과 메뉴 |
| 화면 정의 시험(`get_views`) | 알림 기록 목록, 양식, 검색 | 화면 정의 오류를 모듈 갱신 전에 찾음(`test_pack_effect_ui.py:21-40` 방식) |
| hoot 시험 | 없음 | P1은 JS를 더하지 않습니다(E45는 JS가 있는 화면에만 hoot 시험을 요구함). |
| `saas` 시험(`saas/tests/unit`) | `domain/test_intake.py`, `test_intake_json.py`, 기존 `test_upgrade_cell.py`, `test_bundle_catalog_json.py`, `test_cli.py`, `test_architecture.py` 갱신 | 진단 양식, 묶음 제안, 기준 시간, 한도 어댑터, 빠진 필수 모듈 설치와 실패 시 복원 |
| `saas` 통합 시험 | 기존 `saas/tests/integration/test_real_packages.py`, `test_real_plans.py` | `platform.core`에 새 모듈이 들어가도 가장 작은 패키지에 업무 앱이 없고, 묶음을 더해도 모듈이 빠지지 않음 |
| 실제 브라우저 확인 | 기존 승인 화면 2개, 알림 기록 목록과 양식, 상단 할 일 표시. PC 폭과 375px 폭 | 시험이 찾지 못하는 화면 문제(X5, X10) |
| 실제 모델 e2e | 알림을 포함한 재고 보충과 POS 마감 대표 흐름을 각각 한 번 확인합니다. 2단계에서 받은 기존 매출 마감 trace를 다시 사용합니다. | 수신 trace의 모델 출력, 도구 결과와 Odoo에 저장된 결정·알림을 대조합니다. |
| 전체 회귀 | Windows(포트 8070, DB `smb_os_test`)와 Docker의 4개 모듈, `dev/smb_os`, `saas` | 기준 수 이상 통과 |

**시험 파일 등록.** Odoo 시험 파일은 각 모듈의 `tests/__init__.py`에 import해야 실행됩니다. 새 모듈 `custom_addons/agentic_smb_workspace/tests/__init__.py`(신규)는 `test_decision_notice.py`, `test_decision_notice_replenishment.py`, `test_decision_notice_pos.py`(모두 신규)를 import합니다. 재고 보충과 POS의 원본 알림 시험은 `agentic_smb_workspace`가 그 모듈에 의존하지 않으므로 `post_install` 시험으로 두고, 해당 모델이 없으면 건너뜁니다. 따라서 4개 모듈을 함께 시험하는 회귀의 로그에서 이 2개 class가 실제로 실행되었는지 확인합니다(판단). 기존 모듈의 새 시험은 `custom_addons/agentic_smb/tests/test_decision_source.py`, `custom_addons/agentic_smb_replenishment/tests/test_decision_protocol.py`, `test_replenishment_decision_source.py`(모두 신규)이며 각 모듈의 `tests/__init__.py`에 더합니다.

**커버리지 목표.** 순수 파일(한도, 카드 계약, 규약, 진단 양식 domain)은 90% 이상, `smb.decision.notice._reconcile`과 원본 구현(자료 접근)은 80% 이상, CLI와 화면 동작(controller에 해당)은 70% 이상입니다. 순수 파일과 `saas`는 `coverage run --branch`로 측정하고, Odoo 모델 코드는 시험 시나리오 목록으로 대신 확인합니다(판단).

## 6. 구현 단계

단계별 추정 시간은 판단입니다. 합계 약 94시간(약 12일)으로, 설계 문서의 추정 2주보다 2일쯤 길 수 있습니다. 1단계, 3단계, 6단계는 서로 독립이며, 4단계는 5단계보다 먼저 해야 합니다.

### 1단계: 플랫폼 계약 파일과 중복 감시 (I4, 약 8시간)
**목표**: 플랫폼 한도를 계약 파일 1곳에 모으고, 수량 상한의 어긋남(q9 D4)과 POS 반영 창고 규칙의 복사(q9 D1)를 고칩니다.
**상태**: 완료

#### RED
- [x] 시험 1.1: 계약 파일의 버전과 필수 키, 범위의 순서, 변경 방지를 확인합니다. 파일: `dev/smb_os/test_platform_limits.py`
- [x] 시험 1.2: 제품 Python 코드에 1,000 이상 공통 한도의 숫자를 다시 쓰거나, 작은 공통 한도를 지정한 상수에 직접 대입하면 실패합니다. 통화 단위, 로그 크기처럼 숫자가 같은 별도 용도는 경로와 표현을 지정했습니다. 파일: `dev/smb_os/test_platform_limits_guard.py`
- [x] 시험 1.3: 재고 보충과 묶음 감시 worker 양식은 수량 100,000을 받고 100,001을 거절합니다. 파일: `dev/smb_os/test_replenishment_worker.py`, `dev/smb_os/test_portfolio_worker.py`
- [x] 시험 1.4: Odoo 서버에서 수량과 단가의 상한을 허용하고 상한보다 1 큰 값을 거절합니다. 파일: `custom_addons/agentic_smb_replenishment/tests/test_replenishment.py`
- [x] 시험 1.5: SaaS 어댑터가 계약 파일을 읽어 `ReplenishmentLimits`를 만들고, `check_terms`가 받은 값으로 검사합니다. 파일: `saas/tests/unit/domain/test_replenishment.py`와 등록 흐름
- [x] 시험 1.6: POS 반영과 인수 점검이 연결 모델의 `_pos_projection_warehouse`를 씁니다. 파일: `custom_addons/agentic_smb_pos_sales/tests/test_projection.py`, `saas/tests/unit/test_acceptance_facts_script.py`
- 변경 전 worker 두 종류가 100,001을 받았고, 인수 점검은 연결 모델을 부르지 않았습니다. 중복 검사에서 실제 사본도 찾아냈습니다. 근거는 `.local/smb-os/p1/platform-red.log`, `saas-platform-red.log`, `limits-guard-red.log`입니다.

#### GREEN
- [x] 작업 1.7: q9 4.6절의 한도를 `custom_addons/agentic_smb/contracts/platform-limits.json`에 두고 `platform_limits.py`에서 읽습니다.
- [x] 작업 1.8: Odoo의 재고 보충, 감시, 공급자, 외부 전송 기한, 일정을 공통 한도에 연결했습니다. 공급자 검사의 순수 함수는 서버가 받은 단가 한도를 인자로 받습니다.
- [x] 작업 1.9: worker 두 양식의 수량 정규식을 같은 한도에서 만듭니다. 기존 결정 클래스와 저장 형식은 사용합니다.
- [x] 작업 1.10: SaaS의 `ReplenishmentLimits`를 인프라 어댑터가 읽어서 등록 서비스에 넘깁니다. CLI에서 감시 횟수와 기한을 생략하면 계약의 기본 동작을 적용합니다.
- [x] 작업 1.11: POS 반영과 인수 점검이 연결 모델의 `_pos_projection_warehouse`에서 회사의 첫 창고를 찾습니다.

#### REFACTOR
- [x] 재고 보충 등록의 설명을 공통 계약 기준에 맞췄습니다.

#### 품질 게이트
- [x] 런타임 855개와 실제 Odoo 지정 시험 78개가 통과했습니다. SaaS 전체 회귀는 1,422개 중 1,408개가 통과했고, 선택 실행 항목 14개를 건너뛰었습니다.
- [x] Ruff(F, E9) 오류 0건
- [x] `platform_limits.py`는 표준 라이브러리로 읽습니다. SaaS 구조 시험과 기존 순수 포트폴리오 검사도 통과했습니다.
- [x] 서버, worker 두 종류, SaaS에서 수량 100,000을 허용하고 100,001을 거절하는 시험이 통과했습니다. Odoo의 단가 상한 시험도 통과했습니다.
- [x] 시험 고객의 재고 보충 e2e 34개와 가상 회사의 실제 모델 공동 예산 검증 12개를 통과했습니다. 수신 trace, 게이트웨이 원장과 Odoo 발주를 대조하고 시험 고객 환경을 정리했습니다.

### 2단계: 결정 규약 2 (I1, 약 20시간)
**목표**: 새 run에서 모델은 모델만 정할 수 있는 값만 내고, 서버가 식별자를 채웁니다. 예전 run은 규약 1로 계속 검증합니다(E44).
**상태**: 완료

#### RED
- [x] 시험 2.1~2.4: 규약이 고정되고, 수신 모델 출력에 서버 식별자를 더합니다. 호출 이름, 모델 입력의 키와 내용, 반복 적용과 복구를 검사합니다. 파일: `custom_addons/agentic_smb_replenishment/tests/test_decision_protocol.py`
- [x] 시험 2.5: 기존 규약 1의 검증과 Studio 평가에서 규약 1·2의 기록을 함께 읽는 경우를 확인했습니다. 파일: `test_replenishment.py`, `test_studio_control.py`
- [x] 시험 2.6~2.7: 구버전 worker의 새 실행을 막고, 묶음 감시도 별도의 `PortfolioChoice`를 받아 반복 적용과 복구를 처리합니다. 파일: `test_decision_protocol.py`, `test_portfolio_run.py`
- [x] 시험 2.8~2.9: 도구 묶음의 요약을 수신 응답과 확인하고 서버에서 대사 값을 붙입니다. Agent 블록이 바뀐 평가로는 게시할 수 없습니다. 오래된 실행은 보존한 전체 초안 양식을 받습니다. 파일: `custom_addons/agentic_smb/tests/test_pack_runtime.py`, `test_pack_publish.py`
- [x] 시험 2.10~2.11: 기존·신규 체크포인트를 읽고, 규약 2 worker의 출력, 적용, 교정, Studio 그래프가 필요한 내용만 전달하는지 확인합니다. 파일: `dev/smb_os/test_decision_protocol.py`, `test_replenishment_worker.py`, `test_inventory_graph_worker.py`, `test_portfolio_worker.py`, `test_pack_worker.py`
- 결정 규약 시험은 새 계약이 없을 때 실패했습니다. 첫 Odoo 시험에서 Studio 확장이 받은 결과를 돌려주지 않아 적용이 중단됐습니다. 두 확장과 Studio 평가에서 규약별 제출 내용을 쓰도록 고친 뒤 회귀를 통과했습니다.

#### GREEN
- [x] 작업 2.12~2.13: 세 실행 종류에 규약을 기록합니다. 순수 계약으로 수신 응답을 확인하고 서버에서 식별자를 채웁니다. 도구 묶음의 게시 근거에 `agent_hash`를 추가했습니다.
- [x] 작업 2.14: 두 도구 묶음은 새 실행에 `summary`만 받습니다. 기존 자산과 실행을 위해 묶음 버전을 유지하고 기존 Agent 양식을 `legacy_agent`에 보존했습니다.
- [x] 작업 2.15~2.16: worker, 체크포인트, Studio와 기존 검증기에 규약 분기를 넣고 시험 자료를 연결했습니다.
- [x] 작업 2.17: 코어 `20.0.11.1.0`, 재고 보충 `20.0.10.1.0`, POS 판매 `20.0.1.4.0`으로 올렸습니다.

#### REFACTOR
- [x] 재고 보충과 묶음 감시가 받은 모델 출력 확인을 공통 함수로 묶었습니다. 규약 1에 쓰던 양식과 호출 이름을 보존했습니다.

#### 품질 게이트
- [x] Odoo 지정 회귀 197개와 응답 일치 검사 재시험 24개가 통과했습니다. 런타임 전체 시험은 861개가 통과했습니다.
- [x] Ruff(F, E9) 오류 0건입니다.
- [x] 두 `decision_protocol.py`는 표준 라이브러리만 씁니다. 구조 시험을 통과했습니다.
- [x] 서버가 채울 식별자가 넘어온 경우, 수신 응답과 다른 경우, 이전 호출 이름, 구버전 worker의 거절을 확인했습니다.
- [x] 실제 모델 매출 마감 38개, 재고 보충 34개, 공동 예산 13개를 확인했습니다. 수신 trace와 저장된 초안·발주서·원장을 대조하고 시험 DB와 템플릿을 정리했습니다.

### 3단계: 그룹 이름, '사업장' 문구, 개발 용어, '가상' 메뉴 숨김 (I2, I24, X7, 약 10시간)
**목표**: 고객이 보는 권한 이름과 화면 문구를 한국어 업무 용어로 바꾸고, 고객 회사에서 '가상' 메뉴를 숨깁니다.
**상태**: 완료

#### RED
- [x] 시험 3.1~3.2: 기존 XML ID의 한국어 권한 이름, 서비스 권한 묶음, 시험용 메뉴 4개의 표시와 기록 접근을 확인합니다. 파일: `test_pack_run_ui.py`, `test_customer_menus.py`
- [x] 시험 3.3: 고객 화면과 안내 문구의 업무 용어를 검사합니다. 공급자 용어 '공급자 매장 참조'와 시험용 기술 항목을 허용합니다. 역할별 실제 브라우저 확인을 사용합니다.
- [x] 시험 3.4 단위 시험: 새 계정과 기존 계정의 이름을 '자동 실행 계정: <역할>'로 설정하고 역할의 그룹만 직접 지정합니다. 실제 Odoo 계정 검사를 별도로 다시 실행합니다.
- 변경 전 Odoo의 메뉴·권한 시험 3개와 문구·계정 단위 시험 2개가 실패했습니다. 근거는 `.local/smb-os/p1/odoo-wording-red.log`와 `wording-red.log`입니다.

#### GREEN
- [x] 작업 3.5: 제품명이 정해질 때까지 사람 권한의 묶음 이름으로 '사업장 운영'을 쓰고, 자동 실행 계정 5개는 '서비스 계정'에 표시합니다.
- [x] 작업 3.6: 대안 공급자와 가상 공급 통지 메뉴 4개를 시험·개발 그룹에 연결했습니다. 기본 메뉴와 창 이름은 '재고 보충 목표'입니다.
- [x] 작업 3.7: 고객 화면과 Studio의 '매장' 명칭을 '사업장'으로 바꾸고, `store_id`의 기본 표시 이름도 지정했습니다.
- [x] 작업 3.8: 모델 비용의 단위를 '백만분의 1달러'로 표시해 현재 수치의 단위를 유지했습니다. 토큰·SDK 정보와 영수증 해시는 시험·개발 그룹의 기술 정보에 표시합니다.
- [x] 작업 3.9: 계정 이름과 납품 절차서를 갱신했습니다. 기존 템플릿의 영문 그룹 이름에서도 계정의 한국어 이름을 만들 수 있습니다.
- [x] 작업 3.10: 문구와 메뉴의 시험을 갱신했습니다.

#### REFACTOR
- [x] 승인·전송·POS에서 쓰는 사업장 명칭을 맞췄습니다.

#### 품질 게이트
- [x] Windows Odoo 전체 1,052개, `dev/smb_os` 862개, `saas` 단위 1,245개가 통과했습니다. UTF-8 수정 뒤 관련 `saas` 단위 43개를 다시 통과했습니다. workspace는 5단계에서 설치합니다.
- [x] Ruff(F, E9) 오류 0건입니다.
- [x] 메뉴·권한과 영향을 받는 Odoo 화면 시험 23개가 통과했습니다.
- [x] Clean Architecture: 메뉴 숨김만 바꾸고 접근 행은 바꾸지 않았습니다(시험 3.2).
- [x] 보안: 시험 권한이 없어도 기존 접근 규칙에 따라 화면이 열리는지 Odoo 시험으로 확인했습니다.

### 4단계: 결정 원본 계약 파일과 원본 5개 등록 (I3, 약 12시간)
**목표**: 코어에 Odoo 없는 카드 계약과 원본 등록부를 두고, 승인 원본 2개와 알림 원본 3개를 등록합니다. 화면은 만들지 않습니다(5.1절 1번).
**상태**: 완료

#### RED
- [x] 시험 4.1: 카드 검사(필수 항목, 원본 종류, 원본별 허용 행동, 금액은 원 단위 문자열, 기한은 알림 원본만 없음), 사업장 시간대의 날짜(`Asia/Seoul`에서 `14:59Z`와 `15:00Z`의 날짜가 다름), 알림 시점 판단표(새 요청은 만들기, 기한 1시간 안이고 다시 알리지 않았으면 다시 알리기, 원본이 `expired`이고 만료 알림 전이면 만료 알림, 결정되면 닫기, 알림 원본은 1번만 만들기). 파일: `dev/smb_os/test_decision_card_contract.py`(신규)
- [x] 시험 4.2: 중복 원본 등록과 모르는 원본 조회를 거절합니다. 두 코어 카드가 계약을 통과하고 다른 사업장에서는 보이지 않습니다. 사람 관리자에게만 알림이 갈 대상을 돌려줍니다. 파일 `custom_addons/agentic_smb/tests/test_decision_source.py`
- [x] 시험 4.3: 발주 승인 카드의 질문, 금액, 기한, 사업장과 중복 없는 받는 사람을 확인합니다. 기존 만료 처리로 실제 초안이 취소됩니다. 승인 만료로 실패한 목표는 실패 카드에 포함하지 않습니다. 파일 `custom_addons/agentic_smb_replenishment/tests/test_replenishment_decision_source.py`
- [x] 시험 4.4: 같은 코드의 주문이 여러 건이어도 연결과 코드마다 카드 한 건을 만들고, 코드를 대응하면 카드를 없앱니다. 시험 `custom_addons/agentic_smb_workspace/tests/test_decision_notice_pos.py`에 합쳤습니다.
- [x] 시험 4.5: 원본 모듈이 원본 기록에 직접 쓰지 않고 코어는 재고 보충이나 POS 모델 이름을 참조하지 않는지 검사합니다.
- 예상: 모두 실패합니다.

#### GREEN
- [x] 작업 4.6: `custom_addons/agentic_smb/decision_card_contract.py`에 카드 계약, 날짜 계산, 알림 시점 판단을 구현했습니다.
- [x] 작업 4.7: `custom_addons/agentic_smb/models/decision_source.py`에 공통 등록부와 코어 원본 2개를 구현했습니다.
- [x] 작업 4.8: 재고 보충 원본 2개와 POS 원본 1개를 각 모듈에 등록했습니다.

#### REFACTOR
- [x] 외부 전송 카드에 기존 요청 요약과 본문을 쓰고 발주 카드에 기존 원 단위 표시 함수를 사용했습니다.

#### 품질 게이트
- [x] Windows Odoo 전체 1,060개, 원본 지정 시험 8개, 런타임 전체 867개가 통과했습니다.
- [x] Ruff(F, E9) 오류 0건입니다.
- [x] 카드 계약은 표준 라이브러리만 사용합니다. 원본은 이미 있는 만료 함수를 부릅니다.
- [x] 다른 사업장의 사용자가 Odoo 권한에 따라 빈 목록을 받습니다. 점주는 예약 작업 전용 만료를 실행할 수 없습니다.

### 5단계: 새 모듈 `agentic_smb_workspace`의 알림 기록과 할 일 (E29~E31, 약 20시간)
**목표**: 승인 대기가 생기면 받는 사람에게 할 일이 생기고, 1시간 전 알림과 만료 알림이 1번씩 가며, 메일은 만들지 않습니다. 새 모듈이 `platform.core`에 들어가고 템플릿과 기존 고객에 설치될 수 있게 합니다.
**상태**: 완료

#### RED
- [x] 시험 5.1: 작업 1번 실행으로 받는 사람마다 알림 기록 1개와 할 일 1개가 생기고, 할 일의 담당자, 사업장 현지 날짜의 기한, 기한 시각이 든 요약이 맞으며, 받는 사람의 `_get_activity_groups()`에 이 모델이 `total_count` 1로 나타남. `mail.mail` 행 수가 그대로임. 두 번째 실행은 아무것도 만들지 않음. 파일: `custom_addons/agentic_smb_workspace/tests/test_decision_notice.py`(신규, 시험용 원본을 등록해 씀)
- [x] 시험 5.2: 기한 59분 전에는 다시 알림 1번(`reminded_at`, 요약 변경), 다시 실행해도 그대로, 61분 전에는 없음. 원본이 `expired`가 되면 결정할 사람과 만든 사람에게 만료 할 일 1개씩(같은 사람이면 1개). 기한이 지났어도 원본의 만료 함수가 아직 만료시키지 않았으면 만료 알림이 없음. 같은 파일
- [x] 시험 5.3: 원본이 결정되면 끝나지 않은 할 일이 지워지고, 알림 기록에 메시지가 올라가지 않음. 외부 전송 승인은 사업장 관리자 전원에게 할 일이 생기고 1시간 전 알림과 만료 알림이 없음. 같은 파일
- [x] 시험 5.4: 한 건의 실패가 다른 건을 막지 않고 기록되며 다음 실행이 다시 처리함. 실행 끝에 다음 알림 시각과 다음 만료 시각으로 `_trigger`를 부름. 예약 작업 기록이 있고 15분 간격, `base.user_root`, `model._reconcile()`임. 같은 파일
- [x] 시험 5.5(거절, E27): 기한이 지난 뒤 승인, 대신 결정, 다른 사람에게 넘기기가 일어나지 않고, 이 모듈의 소스에 `_approve`, `_grant`, 결정용 `with_user(`가 없음. 같은 파일
- [x] 시험 5.6(거절): 받는 사람만 자기 알림 기록을 읽고, 같은 사업장의 다른 사용자와 다른 회사 사용자는 읽지 못하며, 사용자는 알림 기록을 만들거나 고치거나 지우지 못함. '원본 열기'를 원본을 읽을 수 없는 사용자가 부르면 거절됨. 같은 파일
- [x] 시험 5.7: 고객 회사의 재고 보충 목표에 승인 요청이 생기면 목표 주인에게 할 일 1개, 승인하면 지워짐, SQL로 기한을 앞당겨 실행하면 원본이 먼저 만료되고(초안 취소, 목표 `approval_expired`) 만료 할 일 1개, `goal_failed` 알림은 없음. 다른 이유로 실패한 목표는 `goal_failed` 할 일 1개. 메일 행 0개. 파일: `custom_addons/agentic_smb_workspace/tests/test_decision_notice_replenishment.py`(신규, `post_install`)
- [x] 시험 5.8: 대응 없는 POS 코드가 생기면 사업장 관리자에게 할 일이 생기고, 대응하면 지워짐. 파일: `custom_addons/agentic_smb_workspace/tests/test_decision_notice_pos.py`(신규, `post_install`)
- [x] 시험 5.9: 읽기 전용 권한은 알림 권한 시험에서 확인했습니다. 목록, 양식과 '원본 열기'는 7단계 브라우저 시험에 합쳤습니다.
- [x] 시험 5.10: `upgrade-cell`이 필수 묶음의 모듈 가운데 없는 것을 갱신 전에 설치하고, 설치가 실패하면 기존 절차대로 복원하고 정지 상태로 두며, 연습 실행은 복사본에만 설치함. 파일: `saas/tests/unit/application/test_upgrade_cell.py`
- [x] 시험 5.11: 실제 묶음 파일에서 `platform.core`가 `agentic_smb_workspace`를 갖고, 가장 작은 패키지에 업무 앱이 없음. 파일: `saas/tests/unit/test_bundle_catalog_json.py`, `saas/tests/integration/test_real_packages.py:39-42`(기존 시험 유지)
- 예상: 5.1~5.11이 실패합니다(5.11의 기존 시험은 통과 상태 유지).

#### GREEN
- [x] 작업 5.12: 모듈 뼈대를 만듭니다. 파일: `custom_addons/agentic_smb_workspace/__manifest__.py`, `__init__.py`, `models/__init__.py`, `models/decision_notice.py`, `security/ir.access.csv`, `data/decision_notice_cron.xml`, `views/decision_notice_views.xml`, `tests/__init__.py`(모두 신규)
- [x] 작업 5.13: `smb.decision.notice`(받는 사람, 원본 종류, 원본 참조, 사업장, 받는 이유, `reminded_at`, `expiry_notified_at`, `snoozed_until`, `acknowledged_at`)와 `_reconcile`(요청마다 잠금과 savepoint, 원본 만료 함수 먼저, 할 일 만들기와 바꾸기와 지우기, `_trigger`), '원본 열기' 동작, `_systray_view='list'`를 만듭니다. `snoozed_until`, `acknowledged_at`은 P3가 쓰며 P1에서는 저장 항목만 둡니다.
- [x] 작업 5.14: `platform.core`에 모듈을 더하고 `upgrade-cell`의 기본 모듈과 빠진 모듈 설치를 고칩니다. 파일: `saas/config/bundles.json:7`, `saas/infrastructure/composition.py:122`, `saas/application/upgrade_cell.py`
- [x] 작업 5.15: 새 모듈을 포함한 4개 모듈 실행을 검증하고, 로컬 CI 정의의 전체 회귀 명령에 새 모듈을 더합니다. 파일: `.github/workflows/smb.yml`

#### REFACTOR
- [x] 알림 시점 판단은 `decision_card_contract.py`의 순수 함수만 부르고, 모델에는 기록 읽기와 쓰기만 남깁니다.

#### 품질 게이트
- [x] Windows 4개 제품 모듈 전체 1,072개와 SaaS 1,428개를 실행했습니다. SaaS는 1,414개가 통과하고 별도 환경 시험 14개를 건너뛰었습니다. POS와 재고 보충의 `post_install` 시험도 실행됐습니다.
- [x] Ruff(F, E9) 오류 0건입니다.
- [x] Clean Architecture: 코어 `__manifest__.py`의 의존이 `web` 그대로임, 알림 작업이 원본 등록부만 부르고 재고 보충과 POS를 import하지 않음
- [x] 보안: 알림 기록의 읽기, 쓰기, '원본 열기' 거절 시험이 있음, 메일 행 0개 시험이 할 일 만들기, 바꾸기, 지우기, 만료 할 일에 각각 있음

### 6단계: 업무 진단 양식 (I15, 약 10시간)
**목표**: 진단 양식 `intake.json`을 control plane이 검사하고, 묶음 제안과 기준 시간을 계산합니다(5.20절 앞부분).
**상태**: 완료

#### RED
- [x] 시험 6.1: 올바른 양식(업종 유형, 종사자 수, 직원별 업무, 같은 내용을 다시 적는 곳, 주당 횟수, 소요 시간(분), 수식 시트, 아침 숫자, 멈출 지점(결정, 사람, 기준), 쓰는 외부 서비스, 기존 요청 목록)을 읽음. 모르는 키, 음수 시간, 0 이하의 주당 횟수, 기준 없는 멈출 지점은 거절함. `suggest_bundles`가 `covers` 표지로 묶음을 고르고 필요한 묶음을 더하며 맞는 묶음이 없는 업무를 따로 보고함. `baseline`은 '주당 횟수 × 분'의 합임. 파일: `saas/tests/unit/domain/test_intake.py`(신규)
- [x] 시험 6.2: 검사 use case가 사용자 오류를 목록으로 돌려주고, `DraftPackage`가 진단 양식을 받으면 제안 묶음, 패키지 초안, 기준 시간을 돌려주며, `--bundles`와 함께 주면 합집합을 씀. 파일 `saas/tests/unit/test_cli.py`
- [x] 시험 6.3: 파일 어댑터가 객체가 아닌 파일, 모르는 키, 너무 큰 파일(예: 256KB 초과, 판단)을 거절함. 묶음 파일의 `covers`를 받고 다른 모르는 키는 계속 거절함. 파일: `saas/tests/unit/test_intake_json.py`(신규), `test_bundle_catalog_json.py`
- [x] 시험 6.4: `intake-validate --file`과 `package-draft --tenant <id> --intake <file>`의 출력과 종료 코드, 예시 파일의 검사 통과. 파일: `saas/tests/unit/test_cli.py`
- 예상: 모두 실패합니다.

#### GREEN
- [x] 작업 6.5: 파일: `saas/domain/intake.py`(신규), `saas/application/validate_intake.py`(신규), `saas/application/draft_package.py`, `saas/application/dtos.py`, `saas/application/ports.py`, `saas/infrastructure/intake_json.py`(신규), `bundle_catalog_json.py`, `composition.py`, `cli.py`, `saas/config/bundles.json`(`covers`), `saas/config/intake.example.json`(신규)

#### REFACTOR
- [x] 양식의 한국어 입력 오류를 공통 검증에서 반환합니다.

#### 품질 게이트
- [x] 양식, 묶음, CLI, 구조와 갱신의 변경 경로 21개를 통과했습니다.
- [x] Ruff(F, E9) 오류 0건입니다.
- [x] Clean Architecture: `saas/domain/intake.py`가 표준 라이브러리와 `saas.domain`만 import함
- [x] 보안: 진단 양식은 명령줄 입력이며 고객 DB를 바꾸지 않음(시험 6.4에서 쓰기 경로가 없음을 확인)

### 7단계: 화면 확인, 템플릿 갱신, 전체 회귀, 실제 모델 e2e (약 14시간)
**목표**: 완료 기준을 실제 환경에서 확인합니다.
**상태**: 완료

#### RED
- [x] 시험 7.1: 실제 고객 환경 점검에 '승인 대기 수만큼 대표의 할 일 건수가 있음', '대표에게 이름에 가상이 들어간 메뉴가 없음', '결정 거절 `invalid_replenishment_decision` 0건'을 더합니다. 파일: `docs/implementation/b2b-custom-package/stage8/shell_replenishment.py`, `stage8/e2e_replenishment.py`
- 기존 템플릿 4개에는 알림 모듈이 없었습니다. 모듈 설치와 갱신 뒤 대표 흐름에서 확인했습니다.

#### GREEN
- [x] 작업 7.2: Edge에서 1440px와 375px로 외부 전송과 발주 승인의 목록·양식·결정 창을 열었습니다. 알림 목록·양식, 원본 링크, 상단 할 일 3건 표시를 확인했습니다.
- [x] 작업 7.3: 임시 control DB로 `saas.infrastructure.cli --control-database <임시 DB> upgrade-cell --module base`를 실행해 템플릿 4개에 새 모듈을 설치하고 갱신합니다(측정 기준 773~1,227초, 설치 시간 추가). 실행 전 템플릿 백업 경로를 기록합니다.
- [x] 작업 7.4: 5단계 전체 회귀를 사용했습니다. 변경 경로 시험 21개, Windows 지정 시험 15개, Linux Docker 지정 시험 11개가 통과했습니다.
- [x] 작업 7.5: 재고 보충 실제 결정 4건과 POS 마감 1건을 실행했습니다. 입력·응답·도구·저장 결과를 수신 trace에서 대조했습니다.
- [x] 작업 7.6: `DESIGN.md:111`에서 앞에 추가하는 설정 설명을 확인했습니다.

#### REFACTOR
- [x] 화면과 실모델 결과를 10절에 기록했습니다. 설계 문서 11절에 할 일 건수와 식별자 검증을 반영했으며 운영 셀 예약 간격은 확인 항목에 남겼습니다.

#### 품질 게이트
- [x] 앞선 Windows 전체 결과와 변경 부분의 로컬 검사, Linux Docker 알림 시험이 통과했습니다.
- [x] Ruff(F, E9) 오류 0건입니다.
- [x] 변경 호환 경로와 SaaS 구조 시험이 통과했습니다.
- [x] 로컬 시험 고객의 직원 계정에서 점주 알림 조회가 거절됐습니다.
- [x] 실제 브라우저(PC와 375px), 실모델 대표 실행의 수신 trace, 템플릿 4개 갱신을 확인했습니다.

## 7. 위험 평가

| 위험 | 확률 | 영향 | 대응 |
|---|---|---|---|
| 할 일이 메일을 보냄(설계 8절) | 중 | 높음 | `mail_activity_quick_update`, `mail_create_nosubscribe`, 완료 처리 대신 `unlink`를 쓰고, 만들기, 바꾸기, 지우기, 만료 할 일마다 `mail.mail` 0개 시험을 둡니다. 실제 고객 환경 점검에서도 메일 행 수를 비교합니다. |
| 서버와 worker 가운데 하나만 배포되어 규약 2 결정이 모두 거절됨 | 중 | 높음 | worker가 규약 지원을 알리지 않으면 run을 시작하지 않습니다(시험 2.6). 업그레이드는 service를 멈춘 상태에서 모듈과 worker를 함께 바꿉니다. |
| 배포 중 진행되던 run의 checkpoint 복구가 깨짐 | 낮음 | 중 | 예전 class를 직렬화기 허용 목록에 남기고, 예전 checkpoint 읽기 시험을 둡니다(시험 2.10). |
| 일반 도구 묶음의 양식 변경이 게시된 workflow의 동작을 바꿈 | 중 | 중 | 서버가 계산 항목을 채우므로 초안 모양은 그대로입니다. `agent_hash`로 변경을 기록하고, 묶음마다 실제 모델 run 1번으로 확인합니다(7단계). |
| 할 일 건수가 상단 메뉴에 나타나지 않음(설계 11절) | 중 | 중 | 기한을 오늘 날짜로 두고 `_get_activity_groups()` 시험과 실제 브라우저 확인을 합니다. |
| `_trigger`의 1분 간격이 셀의 Odoo 실행 방식에서 지켜지지 않음(설계 11절) | 중 | 낮음 | 15분 간격 예약 작업이 남으므로 알림은 최대 15분 늦습니다. 실제 서버에서 1번 측정해 10절에 적습니다. |
| 새 모듈이 템플릿과 기존 고객에 설치되지 않음 | 높음(대응 전) | 높음 | `upgrade-cell`에 빠진 필수 모듈 설치를 더하고(시험 5.10), 7단계에서 템플릿 4개를 확인합니다. |
| 메뉴 이름과 그룹 이름 변경이 기존 시험과 e2e 점검을 깨뜨림 | 중 | 낮음 | xml id를 유지하고, 문구를 확인하는 시험 6줄과 메뉴 목록을 같은 변경에서 고칩니다. |
| 중복 감시 시험의 오탐(같은 숫자가 다른 뜻으로 쓰임) | 중 | 낮음 | 1,000 이상의 값만 숫자로 찾고, 작은 값은 상수 이름으로 찾으며, 허용 목록에 이유를 적습니다. |
| 알림이 너무 많음(관리자가 여러 명, 대응 없는 코드가 많음) | 중 | 중 | 원본 1건과 받는 사람 1명마다 기록 1개, POS는 연결과 코드마다 1개로 제한합니다. 묶어 보여 주기는 P3 결정함에서 합니다. |
| 템플릿 갱신 시간 증가(설계 8절) | 높음 | 낮음 | 설치와 갱신을 1번에 묶고 시간을 기록합니다. |
| 실제 모델 비용 초과 | 낮음 | 낮음 | 대표 시나리오마다 실모델 실행을 한 번으로 줄이고, 승인된 실행의 사용량을 기록합니다. |
| 규약 2로도 실제 모델의 결정 실패가 남음(예: 수량 형식) | 낮음 | 중 | 실패 코드를 모두 기록하고, 식별자 실패와 다른 실패를 나눠 10절에 적습니다. |

## 8. 롤백 전략

| 단계 | 되돌릴 파일 | 되돌릴 자료나 템플릿 |
|---|---|---|
| 1단계 | 계약 파일, `platform_limits.py`, 상수를 바꾼 파일, worker 양식, `saas` 어댑터 | 없음(저장 항목 변경 없음) |
| 2단계 | 규약 파일 2개, run 모델 3종류, 도구 묶음 JSON 2개, worker 파일, 시험 도구 | 새 항목 `decision_protocol`, `agent_hash`는 지우지 않고 남겨도 예전 코드가 무시합니다. 진행 중 run이 있으면 service를 멈추고 끝난 뒤 되돌립니다. |
| 3단계 | 보안 XML 2개, 메뉴와 화면 XML, 문구 사전, `_prelude.py`, 절차서 | 모듈 갱신 1번으로 원래 이름이 됩니다. xml id를 바꾸지 않으므로 사용자와 그룹 연결은 그대로입니다. |
| 4단계 | 카드 계약, 원본 등록부, 원본 구현 3곳 | 없음(저장 항목 없음) |
| 5단계 | `agentic_smb_workspace` 폴더 전체, `bundles.json`, `composition.py`, `upgrade_cell.py`, 시험 실행기 | 모듈을 제거하면 승인 동작은 그대로입니다(설계 8절). 템플릿은 7단계 전에 백업합니다(`.local/smb-os/backups/templates/<시각>/`). |
| 6단계 | `saas`의 진단 양식 파일과 CLI, `bundles.json`의 `covers` | 없음 |
| 7단계 | 점검 script 변경 | 템플릿 백업으로 복원합니다. 점검이 덮어쓴 결과 파일(`result-e2e-*.json`)은 실행 전 사본으로 되돌립니다. |

## 9. 진행 현황

- 1단계: 완료
- 2단계: 완료
- 3단계: 완료
- 4단계: 완료
- 5단계: 완료
- 6단계: 완료
- 7단계: 완료

전체: 7단계 중 7단계 로컬 완료

## 10. 메모와 배운 점

- 2026-11-20 P1 1단계의 로컬 회귀 근거는 `.local/smb-os/p1/runtime-platform-full.log`, `saas-platform-full.log`, `odoo-platform-focused.log`입니다. SaaS의 선택 실행 14개는 P0과 같은 조건입니다.
- 실제 재고 보충은 `gpt-6-luna`로 34개를 통과했습니다. 실행 중 Odoo에 실시간으로 도착한 모델 입력·출력과 도구 이벤트를 조회했습니다. 입고 뒤 재고가 12개로 돌아와 목표가 종료됐고, 거절과 만료에는 초안이 취소됐습니다. 네 실행(`3977f750-56b5-46b0-9f3c-58488568780d`, `eba85c8f-0f23-4b72-8142-018adcbce7f8`, `b0a849a4-f489-44b7-ab8f-1c24f0438dca`, `e2f2b453-7bd8-43db-b2a2-fb264a022586`)의 수신 자료를 발주·목표와 대조했습니다. 모델 호출 12회의 사용액은 1,806 micro USD였고 보류액은 0입니다. 응답 ID와 토큰은 게이트웨이 원장과 일치했습니다. 근거는 `.local/smb-os/p1/stage8-platform-20261120T225558+0900.json`과 `.trace.json`입니다. 고객 자료와 POS 공급자는 시험용입니다.
- 가상 회사의 묶음 감시 `cca2a08c-2624-4451-8825-37172e2418e8` 실행 `3ec62f41-73c8-42d1-9118-9fa0df0bf04e`에서는 모델의 첫 제안이 공동 예산 12,000원을 넘어 서버가 효과를 내기 전에 거절했습니다. 모델이 제안을 고쳐 품목 하나를 보류하고 원두 10개와 컵 7개에 9,700원을 예약했습니다. 첫 검증기는 같은 감시 차례에 발주를 기대했지만, 제품은 예약한 업무를 다음 차례에 처리합니다. 같은 감시를 계속 실행해 연결된 두 업무(`840c7b5b-be63-49c5-a513-8522ba538c1e`, `2e09f6bf-267f-4477-aec5-3b8a0bcc7a7f`)의 검증, 발주서 `P00004`·`P00005`와 9,700원 확정을 확인했습니다. 묶음 판단과 두 연결 업무는 10회 호출에 1,928 micro USD를 썼습니다. 모델 입력·응답, 도구, 정산과 checkpoint는 `.local/smb-os/p1/portfolio-platform.json`, `portfolio-platform.trace.json`, `portfolio-platform-linked.trace.json`에 있습니다.
- 검증 코드는 `de8cd22e` 위에 P0과 P1 1단계를 적용한 로컬 작업본입니다. Windows에서 `gpt-6-luna`, LangChain 1.4.9, LangGraph 1.2.20, `langchain-openai` 1.7.4로 실행했습니다. 실제 거래처에 발주를 보내거나 결제하지 않았습니다.
- P1 2단계에서 Odoo 지정 회귀 197개와 응답 일치 검사 후 재시험 24개가 각각 통과했습니다. 로컬 매출 마감 e2e 38개도 통과했습니다. 실제 모델은 수동 인수와 예약 실행(`69d543aa-0c2b-417c-bb21-17e89b046476`, `efbc1c1e-fe8b-49ee-967b-03b68b0fcd5a`)에서 `summary`만 보냈습니다. 두 초안에는 서버가 계산한 11,800원, 9,800원, 2,000원과 근거가 저장됐고, 실행 ID의 `agent_hash`와 두 호출의 응답 ID·토큰·정산액을 확인했습니다. 두 호출의 사용액은 204 micro USD입니다. 결과와 수신 trace는 `.local/smb-os/p1/stage2-protocol-20261120T231012+0900.json`과 `.trace.json`입니다.
- 첫 재고 보충 규약 2 시험에서는 실제 모델 결정 3건이 검증됐습니다. 점주 승인용 로컬 Odoo shell이 동시에 진행된 재고 감시와 충돌해 PostgreSQL이 승인 트랜잭션을 롤백했습니다. 첫 시도의 9개 모델 호출은 1,171 micro USD로 정산됐습니다. 로컬 시험 도구에서 롤백이 확인된 승인·입고·만료 트랜잭션만 다시 시도하도록 하고 새 시험 환경에서 흐름을 다시 확인합니다. 근거는 `.local/smb-os/p1/stage8-protocol-20261120T231013+0900.trace.json`과 `.local/smb-os/e2e-replenishment/c27419/shell-approve-water.stderr.log`입니다.
- 두 번째 재고 보충 규약 2 시험은 34개가 통과했습니다. `ReplenishmentChoice`의 네 모델 항목을 저장된 전체 결정과 대조했습니다. 발주 초안 3건, 확정과 입고 뒤 목표 종료, 거절과 만료를 확인했습니다. 실행 ID는 `4b2627b4-771b-4259-b709-f8f2f37b1d25`, `edd2aac9-e6df-489e-b0a4-015a3ce85eac`, `d4acea02-e15e-4eb6-ab3e-29f47932365f`, `ac3956ca-6b4d-4715-9071-cb47e8e5c7b3`입니다. 실제 모델 호출 12회, 1,526 micro USD 정산, 보류 0입니다. 결과는 `.local/smb-os/p1/stage8-protocol-20261120T231451+0900.json`과 `.trace.json`입니다.
- 묶음 감시 실행 `238ba8f6-5d3a-4baf-8a75-263a45903d47`의 실제 `PortfolioChoice`는 `lines`와 `summary`만 보냈습니다. 모델이 공동 한도를 넘긴 첫 제안을 고친 뒤 두 시험 발주의 공동 예산 9,700원이 확정됐습니다. 연결된 두 업무 `a1bdb911-612e-4385-b692-6b8e73dd89d3`, `d60c785e-bc2f-4c8d-998a-a663808cd984`도 규약 2로 검증했습니다. 실제 모델 호출 10회, 1,599 micro USD이며 Odoo 기록과 원장이 일치했습니다. 근거는 `.local/smb-os/p1/portfolio-protocol.json`, `portfolio-protocol.trace.json`, `portfolio-protocol-linked.trace.json`입니다. 재시험까지 포함한 2단계의 실제 모델 호출은 33회, 4,500 micro USD입니다.

- P1 3단계에서 Edge의 1440×900과 375×812 화면을 각각 점검했습니다. 두 계정에서 ‘우리 사업장’과 ‘재고 보충 목표’가 표시됐습니다. 일반 관리자는 가상 공급 관련 메뉴 4개가 숨겨졌고, 시험·개발 권한이 있는 관리자는 메뉴 4개가 표시됐습니다. 화면은 `.local/smb-os/p1/browser/wording-*.png`에 있습니다.
- 한국어 서비스 계정 이름을 받아들이는 실제 복제 환경 시험에서 Windows Odoo 셸의 입출력 인코딩이 서로 달랐습니다. 자식 프로세스의 입출력도 UTF-8로 지정한 뒤 같은 시험을 통과했습니다. 이름 2개와 기존 권한 제한을 확인했습니다. 근거는 `.local/smb-os/p1/saas-wording-live-accounts-retry.log`입니다.
- Windows Odoo 전체 1,052개가 실패와 오류 없이 통과했습니다. 실행 요약은 `.local/smb-os/test-20261120T142425841Z-536880-4ce17045.summary.json`입니다. 런타임과 SaaS 단위 로그는 `.local/smb-os/p1/runtime-wording.log`와 `saas-wording-unit.log`입니다.
- P1 4단계는 카드 계약 5개, Odoo 원본 8개를 먼저 실행했습니다. 구현 전에는 원본 모듈과 계약이 없어 실패했고 구현 뒤 통과했습니다. 외부 전송 승인, 운영 경보, 발주 승인, 목표 미달, POS 상품 연결을 확인했습니다. POS 주문 두 건에 같은 코드가 있어도 카드가 한 건이고, 코드를 연결하면 사라졌습니다. 승인 기한이 지난 발주는 기존 만료 처리로 취소됐습니다. Windows Odoo 전체 1,060개와 런타임 867개가 통과했습니다. 근거는 `.local/smb-os/p1/odoo-decision-source-red.log`, `odoo-decision-source-final.log`, `runtime-decision-source-full.log`와 `.local/smb-os/test-20261120T143544421Z-488048-17d46c66.summary.json`입니다.
- P1 5단계의 지정 시험에서 원본에 대한 할 일이 받는 사람에게 한 건만 생기고, 기한 임박 알림과 만료 알림이 한 번씩 표시되는 것을 확인했습니다. 발주가 승인되면 할 일이 사라집니다. POS 상품을 연결했을 때도 대응 할 일이 사라집니다. 알림 처리로 메일이 생기지 않았습니다. 구현 전 Odoo 지정 시험 12개가 실패했고, 구현 뒤 이 12개와 웹 시작 점검 2개가 통과했습니다. 실행 근거는 `.local/smb-os/p1/odoo-notice-red.log`와 `odoo-notice-green2.log`입니다.
- Growth 템플릿 복제본에는 알림 모듈 1개만 새로 설치됐습니다. 보호 자료의 손실이 없고 목록, 양식, 검색 화면이 등록됐습니다. 원래 템플릿은 복제에만 쓰고 시험 복제본은 확인 뒤 정리했습니다. 새 요금제 템플릿에도 알림을 포함하도록 Starter 계획에 설치 모듈을 추가했습니다. 기존 설치 근거 파일은 보존하고 시험에서 새 모듈 1개 차이를 확인합니다.
- Windows Odoo 전체 1,072개가 통과했습니다. POS와 재고 보충 알림의 실제 Odoo 시험을 포함합니다. 최종 로그는 `.local/smb-os/test-20261120T144641246Z-522544-e6b0c420.summary.json`과 `.local/smb-os/p1/saas-notice-full-final.log`입니다. 새로 발견하는 종료 원본은 최근 24시간을 조회하며, 아직 할 일이 남은 원본은 마지막 상태를 따로 확인합니다.

- 11월 21일 요청에 따라 중복 검사를 줄였습니다. POS의 원본 중복·권한 검사는 알림 시험에 합쳤고, 승인 뒤 할 일·메시지 확인은 실제 발주 승인 시험에 남겼습니다. 진단 양식은 CLI에서 오류 목록, 묶음 합집합, 고객 DB 미접속을 한 흐름으로 확인합니다. P0 사용자 정의 자료 시험은 복제 뒤 값 확인과 손실 감지를 한 번에 검사합니다. 업그레이드는 Starter의 제품 모듈 갱신과 Growth의 전체 갱신으로 확인합니다. 이전 전체 실행 수는 이 정리 전의 기록입니다.
- P1 6단계에서 예시 업무 진단 양식을 검사해 주당 160분을 계산했습니다. POS 마감·재고 보충과 필요한 묶음을 제안했고, 대응하는 묶음이 없는 업무 한 건을 표시했습니다. 존재하지 않는 control DB 이름으로 검사와 초안 명령을 실행해 고객 DB 없이 동작함을 확인했습니다. 대상 검사 21개와 줄인 Odoo 시험 15개가 통과했습니다. 근거는 `.local/smb-os/p1/saas-intake-final.log`와 `odoo-notice-trimmed.log`입니다.
- P1 최종 POS 마감은 27개 점검이 통과했습니다. `gpt-6-luna` 실제 실행 `0c53940d-4801-4887-936e-19db3e4802ed`에서 Odoo가 받은 모델 도구 호출은 `summary`만 담았습니다. 정책 읽기와 대사 읽기 뒤 서버가 초안에 11,800원, 9,800원, 2,000원과 근거를 붙였습니다. 모델 호출 1회에 123 micro USD를 정산했고, 이후 자료가 바뀐 예는 모델 호출 전에 거절됐습니다. POS 공급자는 시험 대역입니다. 결과와 수신 trace는 `.local/smb-os/p1/pos-notice-20261120T150252Z.json`과 `.trace.json`입니다. 시험 보관 도구의 열 이름 오류는 DB에서 수신 trace를 직접 조회하고 남은 시험 DB를 정리해 복구했습니다.
- 최종 재고 보충은 갱신한 코어 복제본으로 실행했습니다. 먼저 갱신 전 코어에서 시도했을 때 새 서비스 권한 묶음이 없어 고객 준비에서 중단됐고, 모델 호출은 없었습니다. 갱신한 복제본에서는 모델 출력, 도구 결과, 발주 초안 4·3·3개와 입고 뒤 재고 12개를 대조했습니다. 실행 `b34ed528-ffae-464c-8b23-d10a40bac679`, `3e0fd020-a2e3-4f68-aa55-1253fe658f10`, `f3143df5-8e39-4533-8fc0-3eea97c7071d`, `2fb22898-3847-4a30-84ac-2d7fef5c0313`의 모델 호출 12회는 1,512 micro USD로 정산됐습니다. 식별자 오류와 보류액은 0입니다. 수신 trace와 대조 자료는 `.local/smb-os/p1/stage8-notice-20261121T000743+0900.trace.json`과 `.audit.json`입니다.
- Edge의 1440px와 375px에서 알림의 목록·양식·원본 열기와 상단 할 일 3건을 확인했습니다. 두 폭에서 발주 승인과 외부 전송 승인의 목록·양식·결정 창을 열었습니다. 외부 전송은 시험 데이터를 사용했습니다. 이미지와 실행 결과는 `.local/smb-os/p1/browser`에 있습니다.
- 발주 흐름에서 실행한 32개 점검 가운데 31개가 통과했습니다. 같은 시험 DB에 추가한 외부 전송 화면용 사업장이 묶음 인수 검사에 포함돼 9개 항목이 거절됐습니다. 인수 검사는 사업장별로 설정과 자료를 확인합니다. 화면에 쓴 사업장 없이 준비한 고객 환경에서 같은 묶음의 인수 24개가 모두 통과했습니다. 이 검사는 모델을 다시 호출하지 않았고, 음수 재고를 Agent가 0으로 읽는 것도 확인했습니다. 원래 실행과 분리한 인수 근거는 각각 `.local/smb-os/p1/stage8-notice-20261121T000743+0900.json`, `stage8-isolated-acceptance.json`입니다.
- Linux Docker에서는 알림 지정 시험 11개가 통과했습니다. 재고 보충과 POS가 설치된 환경에서 두 원본의 통과를 확인했습니다. 실제 운용 셀의 예약 실행 간격은 아직 확인하지 않았습니다.

- Starter, Growth, Full, Core 4개를 각각 백업했습니다. 임시 control DB에서 `upgrade-cell --module base`로 갱신해 모든 템플릿의 결과가 `upgraded`였습니다. 모듈 수는 각각 108, 185, 238, 30개입니다. 네 곳에서 결정 알림의 화면 3개, 한국어 활성, 15분 예약 작업을 확인했고 보호 데이터 손실 검사에 차이가 없었습니다. 백업 목록과 비교 결과는 `.local/smb-os/p1/template-notice-preflight.json`, `template-notice-postflight.json`에 있습니다. 구동한 임시 DB와 시험 키를 정리했습니다.
- 운영 경보 원본에서 담당자 할 일 한 건과 원본 열기를 확인했습니다. 같은 작업을 다시 실행해도 할 일 수와 메일 수가 같았습니다. 이 확인에 쓴 시험 자료는 트랜잭션을 되돌려 정리했습니다.

## 11. 미확인 항목

- `mail_activity_quick_update`로 만든 할 일이 실제 화면의 상단 할 일 표시에 건수로 나타나는지(설계 11절). 코드로는 기한이 오늘 이전이면 건수에 들어간다는 것만 확인했습니다(`res_users.py:583`).
- Odoo의 light 사용자 제외 규칙(`mail_activity.py:125`)이 `sudo`로 만든 할 일에도 적용되는지, 이 제품의 사용자 가운데 light 사용자가 있는지(설계 11절).
- 받는 사람을 알림 기록의 구독자로 더한 뒤(`mail_activity.py:347-354`), 다른 경로로 그 기록에 메시지가 올라가면 메일이 나가는지. 이 계획은 메시지를 올리지 않는 것으로 대응하며, 시험은 이 계획의 경로만 봅니다.
- `ir.cron._trigger`의 1분 단위 실행이 셀의 Odoo 실행 방식에서 지켜지는지(설계 11절).
- 서버가 식별자를 채우면 실제 모델의 잘못 옮김 실패가 사라지는지(설계 11절, 7단계에서 확인).
- 2026-11-23에 `de8cd22e` worker가 실제 PostgreSQL에 남긴 규약 1 체크포인트를 `ee1ac750`의 worker로 재개했습니다. 추가 모델 호출 없이 발주 초안 한 건을 만들었고, 복구를 반복해도 초안은 한 건으로 유지됐습니다. [후속 로컬 검증](PLAN_reinforce-index.md#ee1ac750-후속-로컬-검증)
- 기존 승인 화면 2개와 알림 기록 화면이 375px 폭에서 어떻게 보이는지(7단계).
- 담당자 경보의 받는 사람을 사업장 관리자 전원으로 하는 설계와, 경보가 이미 가진 수신 담당자(`operations.py:359`)의 관계. 이 계획은 설계대로 관리자 전원에게 보내고, 경보의 확인 기능(`action_acknowledge`)은 바꾸지 않습니다.
- 템플릿 4개에 새 모듈을 설치하는 시간과 `website`가 있는 템플릿에서 설치가 통과하는지.
- 진단 양식의 실제 항목이 첫 고객의 조사에 맞는지. 양식은 설계 5.20절의 항목으로 시작합니다.

## 12. 설계 문서와 다른 점

1. **POS 알림 원본의 근거.** 설계 5.1절 1번은 대응 없는 상품 코드의 근거로 이벤트 `pos_sales.code_unmapped`(`pos_sales.py:387`)를 듭니다. 그러나 이 이벤트는 사업장 관리자가 대응을 끝낼 때(`_unmap_product`, `pos_sales.py:373-387`) 생깁니다. 수집한 주문에 대응 없는 코드가 있다는 사실은 주문의 `readiness='mapping_required'`(`pos_sales.py:394-404`, `:513-517`)에 저장됩니다. 따라서 이 계획은 주문의 준비 상태로 원본을 만듭니다. 설계 문서의 근거 문장을 고쳐야 합니다.
2. **할 일의 기한 날짜.** 설계 5.1절 3번과 E31은 할 일의 `date_deadline`에 기한 날짜를 넣는다고 씁니다. 그러나 상단 메뉴의 건수는 기한이 오늘 이전인 할 일만 집계합니다(`res_users.py:583`, `mail_activity.py:356-361`). 24시간 기한은 대개 다음 날이므로 승인 대기가 건수에 나타나지 않습니다. 따라서 이 계획은 요청이 생긴 날의 사업장 현지 날짜를 넣고 기한 시각은 요약에 적습니다.
3. **할 일을 끝내는 방법.** 설계 문서는 원본이 결정된 뒤 할 일을 어떻게 끝낼지 정하지 않았습니다. 완료 처리(`_action_done`)는 기록에 메시지를 올리므로(`mail_activity.py:689-720`), 이 계획은 `unlink`로 지웁니다.
4. **새 모듈의 설치 경로.** 설계 4.4절 8번과 6절은 템플릿 갱신을 `upgrade-cell --module base`로 적습니다. 그러나 `upgrade-cell`은 `-u`만 부르고(`upgrade_cell.py:144`, `:168`), Odoo의 `-u`와 자동 설치는 설치되지 않은 새 모듈을 설치하지 않습니다(`loading.py:415`, `ir_module.py:417-420`). 따라서 이 계획은 `upgrade-cell`이 필수 묶음의 빠진 모듈을 먼저 설치하게 합니다. 같은 문제가 `agentic_smb_rules`를 더하는 P3에도 있으므로, 설계 문서에 이 경로를 적어야 합니다.
5. **'가상' 메뉴의 범위.** 설계 5.14절 1번은 숨길 메뉴를 '가상 공급 통지, 가상 공급자 후보'로 적습니다. 코드의 이름은 '가상 공급 통지 기록', '가상 공급 통지', '대안 공급자 후보 등록', '대안 공급자 후보'이고(`supply_views.xml:101-108`), q8 조사 표는 대안 공급자 후보를 남깁니다. 대안 공급자 후보 등록은 가상 환경만 받으므로(`supply.py:40`), 이 계획은 4개를 숨깁니다. 또한 구역 메뉴 '가상 재고 보충'과 창 동작 '가상 매장 재고 보충'에도 '가상'이 있어 이름을 바꿉니다. 이 두 가지가 없으면 완료 기준('가상' 메뉴가 보이지 않음)을 지킬 수 없습니다.
6. **`covers` 표지의 위치.** 설계 5.20절은 묶음 선언의 `covers`로 묶음을 제안한다고 씁니다. 묶음 선언은 P8a이므로, 이 계획은 지금의 묶음 목록(`saas/config/bundles.json`)과 읽기 어댑터(`bundle_catalog_json.py:8-9`)에 `covers`를 더하고, P8a에서 선언 파일로 옮깁니다.
7. **규약 2의 배포 보호.** E44는 유지하고, worker가 규약 2 지원을 알리지 않으면 run을 시작하지 않는 검사를 더합니다(3.2절).
8. **q9 조사의 class 이름.** q9 4.6절은 양식 이름이 `ReplenishmentDecision`이어야 한다고 씁니다. 이유는 직렬화기 허용 목록(`replenishment_worker.py:85`)이므로, 새 이름을 목록에 더하면 E44와 함께 쓸 수 있습니다.
9. **시험 명령.** 공통 지침의 Windows 회귀 명령(`Start-Local.ps1 -Modules 'agentic_smb,agentic_smb_replenishment,agentic_smb_pos_sales'`)은 `Start-Local.ps1:5`의 허용 값에 없어 거절됩니다. 이 계획은 5단계에서 4개 모듈 값을 더합니다. 또한 `upgrade-cell`의 기본 모듈(`composition.py:122`)에 POS 모듈이 없습니다.
