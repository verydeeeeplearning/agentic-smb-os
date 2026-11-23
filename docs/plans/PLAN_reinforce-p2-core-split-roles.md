# 구현 계획: P2 코어 정리와 역할 기반

**상태**: 로컬 완료
**시작일**: 2026-11-21
**최종 수정일**: 2026-11-21
**상위 문서**: [구현 설계](../design/b2b-custom-package/implementation-design-20261120.md) 6절 P2, [보강 계획 목록](PLAN_reinforce-index.md)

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

코어 모듈 `agentic_smb`에는 제품 기능과 실험 기능이 함께 들어 있습니다. 실험 그룹 `group_smb_lab`은 메뉴만 숨기고 접근 권한을 주지 않으므로(`custom_addons/agentic_smb/security/agentic_smb_security.xml:31-35`), 합성 POS, 실험 I2~I7의 모델과 표는 모든 고객 DB에 설치되고 RPC로도 읽을 수 있습니다(`custom_addons/agentic_smb/models/__init__.py:1-48`이 파일 48개를 조건 없이 불러옵니다). 또한 묶음 모듈 2개의 비시험 파일 25개가 코어의 내부 파일(`models/control_record.py`, `controllers/control.py`, `models/pack_handlers.py` 등)을 직접 import합니다. 따라서 코어의 파일 하나를 옮기면 묶음 모듈이 함께 깨집니다.

사람의 역할은 'Store user', 'Store manager', 'Virtual replenishment manager' 3가지뿐이고(`agentic_smb_security.xml:5-15`, `custom_addons/agentic_smb_replenishment/security/groups.xml:2-7`), 직원을 업무 기능 단위로 등록하는 방법이 없습니다. 메뉴는 앱 최상위 아래에 시스템 기준으로 놓여 있고(`custom_addons/agentic_smb/views/agentic_smb_menus.xml:5-22`), POS 메뉴는 실험 I7의 메뉴 `smb_operations_menu` 아래에 있습니다(`custom_addons/agentic_smb_pos_sales/views/pos_sales_views.xml:177-182`). 앱 아이콘은 기본 아이콘입니다(`agentic_smb_menus.xml:5-6`에 `web_icon` 없음).

이 계획은 설계 문서 6절의 P2입니다. 선행 계획은 P1(그룹 이름과 '사업장' 문구, 가상 메뉴 숨김, `agentic_smb_workspace` 모듈과 결정 원본 등록)이고, 다음 계획은 P3(결정함, 위임과 한도, 업무 규칙 층)입니다. P8a, P8b, P8c는 이 계획의 공개 API(1단계)가 생긴 뒤 병행할 수 있습니다.

### 1.2 목표

- **I5-a 공개 API**: 묶음 모듈이 코어의 `api/`만 import하고, API 밖을 import하면 순수 시험이 실패합니다.
- **I5-b 제품 연결 메뉴**: 코어의 '연결' 메뉴 아래로 POS 메뉴를 옮깁니다. 실험 모듈 분리보다 먼저 합니다.
- **I5-c, I5-d 실험 모듈 분리**: 섞인 파일을 나누고, 합성 POS, 실험 I1~I7, `core.synthetic`을 `agentic_smb_lab`으로 옮깁니다. `sales.settlement`는 U14에 따릅니다. 실제 고객이 없으므로(E4) 템플릿과 시험 고객을 다시 만듭니다.
- **I5-e 런타임 패키지**: 제품 worker와 service를 `smb_runtime/`으로 옮기고, 예전 경로의 명령이 그대로 동작하게 합니다.
- **I16, E14 역할 기반**: 업무 기능 13개, 역할 템플릿, 역할 지정, 그룹 맞추기를 코어에 두고, 설치 단계 `owner_role`로 1인 회사가 역할 설정 없이 승인 흐름을 쓰게 합니다. 기존 사용자는 지금 그룹을 재현하는 지정으로 이전합니다(`group_smb_user`만 가진 사용자는 제외, 12절 6번). 권한 검사는 바꾸지 않습니다(5.3절 5번의 1단계).
- **X1, E42, 5.14절 4번 화면 틀**: 1단계 메뉴 7개, '관리 > 직원과 역할' 화면, 브랜드 변수 파일(`prepend`), 앱 아이콘.
- **5.17절 5번**: 화면 조각 선언의 검사와 DB별 등록 함수. 실제 조각과 오늘 화면은 P3입니다.
- **시험으로 고정할 사실**: `platform.core`의 `modules`와 설치 단계를 바꿔도 저장된 패키지 revision이 무효가 되지 않습니다(`saas/domain/package.py:276-288`, 설계 5.15절).

### 1.3 범위 밖

| 항목 | 넘기는 계획 |
|---|---|
| 그룹과 권한 묶음의 이름 바꾸기, 서비스 계정 그룹의 묶음 분리, '사업장' 문구, 가상 메뉴 숨김(5.3절 7번, 5.14절 1번의 숨김) | P1 |
| 한국어 언어팩 설치 단계 `korean_language`(5.3절 8번, E43) | P0 |
| 권한 검사를 업무 기능 표시 그룹으로 바꾸는 2단계, Agent의 업무 기능 범위 검사(5.3절 5번의 2단계, 5.11절 7번) | P7 |
| 결정 한도의 기본값과 위임 기록(5.2절), 역할 템플릿의 결정 한도 항목 | P3 |
| 오늘 화면(Owl), 화면 조각 4개, `/smb/v1/home` 경로, 표시 이름 모델 `smb.display.term`(5.14절 2번, 5.3절 7번 일부) | P3 |
| 대화의 Agent partner와 제작 대화(5.8절) | P5, P7 |
| 묶음 선언 파일, 판매 목록, 업그레이드 모듈 목록 계산(5.17절 1~4번, 6번) | P8a |
| 업그레이드 계획 명령, service 정의, 구성 자료 버전(5.18절, 5.19절) | P8b |
| 외부 사용자의 '자기 자료만 보기'(5.3절 9번) | 첫 고객 이후 |
| 브랜드 색과 제품 이름의 결정(U6, U13) | 사용자 결정. 이 계획은 Odoo 기본 색 `#71639e`과 중립 이름을 씁니다. |

### 1.4 성공 기준

- [ ] 고객 템플릿 4개(`smb_os_tpl_core`, `smb_os_tpl_starter`, `smb_os_tpl_growth`, `smb_os_tpl_full`)에 `agentic_smb_lab`이 설치되어 있지 않고, 실험 모델의 표가 하나도 없습니다(템플릿 내용 시험 통과).
- [ ] 묶음이나 요금제가 `agentic_smb_lab`을 이름으로 가지면 control plane이 거절합니다(domain 시험 통과).
- [ ] 묶음 모듈의 비시험 파일 가운데 `odoo.addons.agentic_smb`의 `api` 밖을 import하는 파일이 0개입니다(순수 감시 시험 통과).
- [ ] 업무 기능 {R2}, {R1}, {R6}의 역할 템플릿으로 만든 계정의 실제 권한(`all_group_ids`에서 업무 기능 표시 그룹을 뺀 것)이, 기존 권한 시험의 사람 계정 3종류(`group_smb_manager`, `group_replenishment_manager`, `group_smb_user`)와 각각 같습니다. 또한 템플릿으로 만든 계정으로 승인, 재고 목표, 상품 대응의 기존 흐름 시험이 통과합니다.
- [ ] 첫 그룹 맞추기 전후로 기존 사용자의 실제 권한이 같습니다(이전 시험 통과).
- [ ] 1인 회사: 새 고객 DB에서 설치 단계 `owner_role`만 실행한 뒤, 역할 화면을 열지 않고 대표가 매장 만들기, 재고 목표 만들기, 발주 승인을 할 수 있습니다(Odoo 시험과 saas 통합 시험 통과). 외부 전송 승인은 외부 전송 효과를 가진 묶음이 실험 모듈에만 있으므로 lab이 설치된 시험 DB에서 확인합니다(시험 6.4).
- [ ] 마지막 R1 보유자의 R1을 뺄 수 없고, R13이 없는 사용자의 역할 지정과 자동 실행 계정의 금지 그룹 지정이 거절됩니다(거절 시험 통과).
- [ ] 메뉴 7개가 대표 계정에서 PC 폭과 375px 폭의 실제 브라우저로 보이고, POS가 없는 고객에게는 '매출'이 보이지 않습니다.
- [ ] 저장된 패키지 revision이 `platform.core`의 `modules`와 설치 단계를 바꾼 뒤에도 같은 digest로 해석됩니다(domain 시험 통과).
- [ ] 브랜드 변수 파일이 `web._assets_primary_variables`에서 Odoo의 `primary_variables.scss`보다 앞에 있습니다(Odoo 시험 통과).
- [ ] 런타임 파일을 옮긴 뒤 납품 절차서의 명령(`docs/implementation/b2b-custom-package/delivery-runbook.md:236,375`)이 예전 경로로 그대로 실행됩니다.
- [ ] Odoo 시험(Windows와 Docker), `dev/smb_os`와 `smb_runtime` 시험, `saas` 시험이 모두 통과하고, 각 시험 수가 기준 수 이상입니다(Odoo 1,042개, `dev/smb_os` 846개, `saas` 1,400개. 옮긴 시험은 옮긴 곳에서 집계합니다).
- [ ] 실제 서버 점검이 통과합니다. 4단계(템플릿을 다시 만든 뒤): stage 1, 2, 3, 4, 8과 phase 4, 5. 7단계(템플릿 갱신 뒤): stage 2, 4, 8과 phase 4, 5.

## 2. 조사한 사실 (2026-11-20)

코드를 직접 읽어 확인한 것만 적습니다. 시험과 Odoo는 실행하지 않았습니다.

| 항목 | 사실(`경로:줄`) |
|---|---|
| 코어 의존 | 코어는 `web`에만 의존하고(`custom_addons/agentic_smb/__manifest__.py:9`), `static/` 폴더가 없습니다. 지금 모듈은 3개이고 `agentic_smb_workspace`는 아직 없습니다(P1에서 만듦). |
| 코어 내부 import | 묶음 모듈의 비시험 파일 25개(POS 4개, 재고 보충 21개)가 코어 내부를 import합니다(예: `agentic_smb_pos_sales/models/pos_sales.py:15-18`, `agentic_smb_replenishment/models/replenishment.py:7-9`). 그중 controller 6개가 `ControlController`를 상속합니다(`agentic_smb_pos_sales/controllers/pos_sales.py:2`, `agentic_smb_replenishment/controllers/monitor.py:3` 등). 시험 파일 26개도 코어 내부와 `agentic_smb.tests`의 도구를 import합니다. |
| `ControlController` | 묶음이 쓰는 도움 함수 3개(`custom_addons/agentic_smb/controllers/control.py:12-45`)와 실험 I2 경로(`:47`, `:77`, `:102`)를 함께 가집니다. |
| 섞인 파일 | `models/pack_handlers.py`는 등록 구조(`:16-67`)와 `sales.settlement` 처리기(`:70-158`)를 함께 가지고 합성 POS의 `pos_record.BOUNDARY`를 import합니다(`:13-14`). `models/operations.py`는 제품 모델(연결 `:51`, 경보 `:349`)과 실험 I7 모델(결제 `:336`, 진단 실행 `:388`, `:461`, 가상 매장 등록 `:483-497`)을 함께 가집니다. `controllers/foundation.py`는 매장 경로(`:46`)와 기반 진단 경로(`:79`, `:102`)를 함께 가집니다. |
| 제품이 쓰는 I7 모델 | POS 모듈(`agentic_smb_pos_sales/models/pos_sales.py:248`)과 경보 기록(`operations.py:366`)이 `smb.provider.sync`를 씁니다. |
| 실험 모델을 가리키는 제품 파일 | `agent_builder.py:209-212`(`smb.agent.version`의 `evaluation_run_id`), `:232-245`(I4 시험 경로와 `smb.goal` 상속), `knowledge.py:341-342`(`goal_id`, `run_id`). `agent_runtime.py`(I3)와 `release_target.py`(I6)는 파일 전체가 실험이며 `smb.goal`, `smb.agent.version`을 상속합니다(`agent_runtime.py:186`, `release_target.py:381`). |
| 도구 묶음 | `core.synthetic`은 필요 모듈 없이 항상 켜집니다(`custom_addons/agentic_smb/tool_packs/core.synthetic.json:6-7`). 외부 전송 효과를 가진 묶음은 `sales.settlement` 1개뿐입니다(`sales.settlement.json:36`). |
| 코어 시험의 합성 고정 자료 | `PackFixture`가 `sales.settlement`와 합성 POS 모델을 씁니다(`custom_addons/agentic_smb/tests/test_pack_runtime.py:21,44-54`). 이 고정 자료를 쓰는 코어 시험은 9개 파일, 254개입니다(`test_pack_runtime.py` 66, `test_pack_effects.py` 59, `test_pack_effect_ui.py` 38, `test_pack_schedule.py` 24, `test_workflow_install.py` 21, `test_pack_run_ui.py` 14, `test_tool_packs.py` 14, `test_pack_publish.py` 10, `test_pack_effect_expiry.py` 8). |
| 정산 묶음을 쓰는 점검 | phase 4 점검이 요금제의 묶음 목록과 정산 Agent를 확인하고(`docs/implementation/saas-agent-platform/phase4/e2e_tool_packs.py:55,170-173`), phase 5 점검도 이 묶음을 씁니다(`phase5/e2e_live_effects.py:10`). |
| 메뉴 | 실험 메뉴 11개와 업무 메뉴 8개의 목록이 시험에 있고(`tests/test_pack_run_ui.py:18-24`), 두 메뉴 시험이 실험 메뉴 `smb_foundation_check_menu`의 순서와 비교합니다(`test_pack_run_ui.py:124-135`, `test_pack_effect_ui.py:66-69`). POS 메뉴 6개는 실험 I7 메뉴 아래에 있습니다(`pos_sales_views.xml:177-182`, 부모 `smb_operations_views.xml:54`). Odoo는 동작이 있는 메뉴와 그 상위 메뉴만 보여 줍니다(`odoo/addons/base/models/ir_ui_menu.py:69-125`). 최상위 메뉴에 `web_icon`이 없어 기본 아이콘이 보입니다(`agentic_smb_menus.xml:5-6`, `addons/web/static/src/webclient/menus/menu_helpers.js:44-55`). |
| 사람 그룹과 검사 | `group_smb_manager`와 `group_replenishment_manager`는 `admin`을 기본 구성원으로 가지고, 후자는 재고·구매 관리자 권한을 포함합니다(`agentic_smb_security.xml:10-15`, `agentic_smb_replenishment/security/groups.xml:2-7`). 재고 목표는 이 그룹을 가진 환경 주인만 만들고(`replenishment.py:317`), 발주 승인은 목표 주인만 합니다(`approval.py:114-120`). |
| 시험의 사람 계정 | 3개 모듈의 시험 파일은 54개이고, 그룹 xml id를 쓰는 파일은 35개입니다. 사람 계정 조합은 `group_smb_manager`(34곳), `group_smb_user`(6곳), `group_replenishment_manager`(5곳과 `agentic_smb_replenishment/tests/common.py:14`), `base.group_user`와 구매 사용자(1곳)입니다. |
| 서비스 계정 | 역할의 그룹만 `Command.set`으로 받고(`saas/infrastructure/odoo_scripts/_prelude.py:15-24`), 관리자 그룹을 받을 수 없으며(`saas/domain/service_role.py:10`), 시험이 이를 확인합니다(`saas/tests/integration/test_odoo_shell_admin.py:72-80`). |
| 설치 단계 | `SETUP_STEPS = ('company_currency_krw', 'warehouse')`(`saas/domain/package.py:29`)를 시험이 그대로 확인합니다(`saas/tests/unit/domain/test_package.py:61`). 실행 함수는 `run_setup.py:31`, 읽기 함수는 `acceptance_facts.py:109`입니다. 새 고객에서는 서비스 계정을 만드는 `initialize`보다 먼저 실행되고(`saas/application/provision_tenant.py:133-141`), 패키지를 바꿀 때 다시 실행되며(`change_package.py:99-105`), 요금제로 만든 고객에게는 없습니다(`provision_tenant.py:98`). |
| 필수 묶음과 저장된 revision | 패키지 해석은 필수 묶음 포함(`package.py:281-283`)과 `requires`(`:285-288`)만 확인하고, 모듈과 설치 단계는 그때의 목록에서 계산합니다(`:297-303`). `platform.core`는 `modules: ["agentic_smb"]`이고 설치 단계가 없습니다(`saas/config/bundles.json:3-9`). |
| 요금제와 손실 검사 | Starter의 앱에 POS 모듈이 없고 도구 묶음에 `sales.settlement`가 있으며(`saas/config/plans.json:5-6`), 통합 시험이 이 목록을 확인합니다(`saas/tests/integration/test_real_plans.py:107-122`). 업그레이드 뒤 `smb_%` 표가 사라지거나 줄면 손실입니다(`saas/domain/fingerprint.py:12-13,74-88`). |
| 공급자 정의 | control plane은 모든 모듈의 `*/providers/*.json`을 읽고(`saas/infrastructure/provider_catalog_json.py:21`), 연결 모델의 공급자 선택 값은 등록부에서 읽습니다(`operations.py:58,75-77`). 토스 정의는 지금 코어에 있습니다. |
| Docker 시험 | 허용된 모듈 조합 3가지만 실행하고(`dev/smb_os/docker/run_tests.py:17-20`), wrapper는 2가지만 받습니다(`dev/smb_os/Test-Docker.ps1:3`). |
| 런타임 파일 | `dev/smb_os`의 Python 파일 105개가 서로 평면 이름으로 import하고(예: `test_assigned_workers.py:14-19`), 시험은 `patch.object(replenishment_worker, ...)`를 씁니다(`test_replenishment_worker.py:146`). `source_versions`는 고정 목록을 읽고(`replenishment_worker.py:107-118`), `ROOT`는 `parents[2]`입니다(`:29`). 납품 절차서의 service 명령은 `dev/smb_os/schedule_service.py`, `monitor_service.py`를 실행합니다(`delivery-runbook.md:236,375`). |
| 기타 | `auth_signup`은 자동 설치 모듈이고(`addons/auth_signup/__manifest__.py:10`) 재설정 메일 함수가 있습니다(`models/res_users.py:150`). 템플릿 설치 여부는 확인하지 않았습니다. Discuss는 `mail.action_discuss`(`addons/mail/views/discuss_channel_views.xml:217`)입니다. |

## 3. 설계 결정 (Clean Architecture 대응)

### 3.1 계층 대응

| 계층 | 구성 요소 | 책임 |
|---|---|---|
| Domain | `custom_addons/agentic_smb/role_rules.py`(신규): 업무 기능 13개, 그룹 계산, 검사 규칙 4가지, 이전할 템플릿 고르기. `custom_addons/agentic_smb/widget_contract.py`(신규): 화면 조각 선언의 형태와 검사, 설치된 모듈로 거르기. `saas/domain/package.py`, `saas/domain/plan.py`의 실험 모듈 거절 규칙. import 감시 규칙(`dev/smb_os/test_public_api.py`, 신규) | 표준 라이브러리만 import합니다. `dev/smb_os`의 순수 시험이 Odoo 없이 검사합니다. |
| Application | `smb.role.assignment`의 서비스 함수 `_grant`, `_revoke`, `_sync_users`, `_ensure_owner`(설치 단계 `owner_role`), `_adopt_existing_users`(이전), `smb.role.template`의 `_set_functions`, `_set_widgets`. `api/registries.py`의 등록 함수(도구 묶음, workflow, 공급자, 처리기, 결정 원본, 화면 조각) | 순수 규칙을 부르고, 권한 검사 뒤에만 `sudo`로 씁니다. 화면 버튼과 설치 단계 script는 이 함수만 부릅니다. |
| Interface Adapters | `api/http.py`의 `BundleController`(경로 없는 도움 함수), 역할 화면(지정 목록과 양식, 템플릿 목록과 양식, 지정 마법사), `res.users` 양식의 안내(저장하지 않는 계산 항목), 메뉴 XML, `run_setup.py`의 `step_owner_role`, `acceptance_facts.py`의 `setup_owner_role`, 런타임 예전 경로의 wrapper | 업무 규칙을 두지 않고 자료를 바꾸는 일만 합니다. |
| Frameworks & Drivers | Odoo ORM(`res.groups`, `ir.ui.menu`, `ir.asset`), 데이터 파일(업무 기능 13개, 표시 그룹 13개, 기본 역할 템플릿 4개), SCSS 변수 파일, hoot, PostgreSQL | 바꿔도 domain과 application을 고치지 않게 둡니다. |

### 3.2 주요 결정

| 결정 | 이유 | 감수하는 점 |
|---|---|---|
| 저장된 모델 이름과 표 이름은 바꾸지 않고 파일과 소유 모듈만 옮깁니다(5.16절, E4). 공개 API는 처음에 다시 내보내기만 합니다. | 자료 이전 없이 정리하고, 시험 결과가 같으면 변경이 맞다고 판단할 수 있습니다. | `I4_PROFILE` 같은 실험 이름은 새 이름(`MODEL_PROFILE`)과 함께 내보냅니다. |
| import 감시는 비시험 파일이 대상입니다. 시험 파일은 `api`, `agentic_smb.tests`의 도구, 줄여 가기만 하는 허용 목록의 import를 쓸 수 있습니다(판단). | 시험은 내부 동작(예: `pack_compiler.template`)을 확인하기도 합니다. | 허용 목록을 관리해야 합니다. |
| 순서는 I5-a, I5-b, I5-c, I5-d, I5-e, 역할, 메뉴 7개입니다(q6 4.9절). | POS 메뉴가 실험 메뉴 아래에 있어 연결 메뉴가 먼저여야 합니다. 1단계 메뉴의 그룹은 표시 그룹이 있어야 정할 수 있습니다. | '연결' 메뉴를 7단계에서 한 번 더 옮깁니다. |
| 1단계 메뉴 5개('결정함, 맡긴 일, 매출, 자료, 관리')는 코어에, '오늘'과 '대화'는 workspace에 둡니다(판단, 12절 1번). | POS와 재고 보충 모듈은 코어에만 의존합니다(`agentic_smb_pos_sales/__manifest__.py:9-10`, `agentic_smb_replenishment/__manifest__.py:7`). | 설계 4.1절과 다릅니다. |
| P2의 '오늘'은 본인의 할 일 목록 창 동작으로, '대화'는 Discuss로 시작하고, P3이 같은 메뉴 xml id에 오늘 화면을 연결합니다(판단, 12절 9번). | 동작이 없는 메뉴는 보이지 않습니다(`ir_ui_menu.py:69-125`). P1이 승인 대기를 할 일로 만듭니다. | P3 전까지 '오늘'은 목록입니다. |
| 실험 모듈 분리는 업그레이드하지 않고 템플릿과 시험 고객을 다시 만듭니다(E4). | 옮긴 `smb_%` 표가 손실로 보입니다(`fingerprint.py:12-13,74-88`). | 개발 DB는 복사본에서 먼저 연습합니다(q6 R1). |
| 합성 고정 자료를 쓰는 코어 시험 254개는 파일째 lab으로 옮기고, 회귀에 lab을 항상 넣습니다(판단, 12절 4번). | 내용을 바꾸지 않고 옮기면 같은 수가 통과하는지로 분리를 확인할 수 있습니다. | 코어만 설치한 환경에서는 도구 묶음 실행과 외부 전송 승인이 시험되지 않습니다(11절의 후속 과제). |
| `sales.settlement`: 경우 A('뺀다', 설계 추천)는 lab으로 옮깁니다. 경우 B('남긴다')는 묶음을 POS 모듈로 옮기고 처리기를 `smb.pos.sales.reconcile`을 읽게 다시 만듭니다(판단, 12절 2번). | 처리기가 합성 POS를 읽으므로(`pack_handlers.py:13-14,78-90`) 코어에 둔 채로는 '고객 템플릿에 실험 모델 없음'을 지킬 수 없습니다. | 경우 B는 Starter에 POS 모듈이 없어(`plans.json:5`) 추가 사용자 결정과 3~5일이 더 필요합니다. |
| 업무 기능 13개는 XML 자료(`noupdate="0"`)로 두고, 고객이 바꾸는 이름은 XML이 쓰지 않는 `custom_name`에 둡니다(판단). | E15를 지키면서 모듈 갱신이 고객의 이름을 덮어쓰지 않게 합니다. | 화면 이름을 계산 항목으로 보여 줍니다. |
| 맞추기는 지정이 있는 사용자의 관리 대상 그룹만 바꾸고(E11), '그룹이 같다'는 `all_group_ids`에서 표시 그룹을 뺀 집합으로 비교합니다(판단, 12절 7번). | 맞추기가 표시 그룹을 더합니다. 표시 그룹에는 접근 행이 없습니다. | 비교 기준을 시험 이름에 적습니다. |
| 업무 기능별 그룹은 q8 4.1절의 1단계 대응을 따르고, R7은 `group_replenishment_manager`를 받지 않습니다(판단). | 이 그룹은 매장 관리와 재고·구매 관리자 권한을 포함합니다(`groups.xml:5`). | 구매 담당은 지금처럼 재고 목표를 맡길 수 없습니다(P7에서 바꿈). |
| 역할 화면의 접근 행은 새 그룹 `group_smb_role_admin`(R13)에 두고, 지정할 권한은 호출자의 지정에서 계산한 업무 기능으로 검사합니다(판단, q8 4.1절). | 표시 그룹에는 접근 행을 두지 않습니다(5.3절 1번). | 그룹이 1개 늘어납니다. |
| `owner_role`은 회사에 유효한 지정이 없을 때만 사람 계정(`svc_` 제외)마다 대표 지정을 만들고, 그 밖에는 맞추기만 다시 합니다(판단). | 패키지를 바꿀 때 다시 실행되므로(`change_package.py:99-105`) 두 번째 사람이 대표가 되면 안 됩니다. 다시 맞추기는 새 앱의 그룹을 반영합니다. | 요금제로 만든 고객에게는 실행되지 않습니다(`provision_tenant.py:98`). |
| 이전 `_adopt_existing_users`: 사람 계정이 1명이거나 `group_replenishment_manager`이면 대표, `group_smb_manager`만이면 '관리 책임'(R2), `group_smb_user`만이면 지정하지 않고 보고합니다(판단, 12절 6번). | `group_smb_user`만 재현하는 템플릿은 업무 기능 없이 만들 수 없고, 지정이 없으면 맞추지 않습니다. | 지정하지 않은 사용자는 대표가 직접 지정합니다. |
| 런타임 예전 경로에는 `sys.modules`를 새 모듈로 바꾸는 wrapper를 두고, 직접 실행되면 새 모듈의 `main()`을 부릅니다(판단). | 평면 import와 `patch.object`가 같은 모듈 객체를 가리켜야 합니다. | wrapper 약 20개가 남습니다(P8b에서 정리). |
| 브랜드 변수 파일은 workspace에 두고 `prepend`합니다(E42). 색은 `#71639e`입니다. | 뒤에 추가하면 상단 메뉴와 버튼 색이 바뀌지 않습니다(`addons/web/static/src/scss/primary_variables.scss:104-114`). | P2에서는 화면 변화가 없어, 순서 시험과 임시 색 확인 1번으로 검증합니다. |
| 화면 조각은 등록 함수와 검사만 만들고 선언 파일 형식은 P8a가 정합니다(판단). | 형식을 두 번 정하지 않습니다. | P2에는 등록된 조각이 없습니다(P3이 4개를 더함). |
| 실험 모듈 이름은 `BundleSpec`과 `PlanCatalog`에서 거절하고, lab이 필요한 도구 묶음을 요금제가 가지면 통합 시험이 실패합니다(q6 4.1절). | 실험 모듈이 고객에게 설치되는 경로를 control plane에서 막습니다. | 묶음 사본과 요금제를 함께 보는 검사는 통합 시험에 있습니다. |

## 4. 의존성

### 4.1 시작 전 확인

- [x] P0 로컬 완료. GitHub Actions 실행은 사용자의 결정에 따라 보류했습니다.
- [x] P1 로컬 완료. `agentic_smb_workspace`와 `platform.core`에 반영했고 템플릿 4개를 갱신했습니다.
- [x] P1 전체 실행 결과는 [P1 계획 10절](PLAN_reinforce-p1-quick-fixes.md#10-메모와-배운-점)에 있습니다. 중복 시험을 줄인 뒤 영향 범위를 다시 확인했습니다.
- [x] **사용자 결정 U14**. `sales.settlement`를 시험 모듈로 옮기고 Starter에서 뺍니다(경우 A).
- [x] **사용자 결정 U16의 검증 범위**. 가상 대표 계정을 직접 만들어 역할과 업무 흐름을 확인합니다. 외부 메일 발송과 실제 대표의 계정 전달 방식은 운영 적용 전 확인 사항입니다.
- [x] 개발·시험 DB와 템플릿 4개의 백업을 만들었습니다. 계획에 적힌 `smb_os_control`은 로컬에 없었습니다. 백업 경로는 10절에 있습니다.

### 4.2 선행 계획의 결과에 따라 다시 확인할 것

| 선행 결과 | 이 계획에서 다시 확인할 내용 |
|---|---|
| P1이 만든 `agentic_smb_workspace`의 이름, 의존, `platform.core` 포함 여부 | 7단계의 '오늘', '대화' 메뉴와 브랜드 변수 파일의 위치. workspace가 없으면 두 메뉴와 브랜드 파일을 이 계획에서 만들 모듈을 다시 정합니다. |
| P1의 권한 묶음 구조(`category_id`, 서비스 계정 묶음) | 6단계의 표시 그룹 13개를 둘 분류와 권한 묶음. q8 4.4절의 '기능마다 권한 묶음 1개'를 P1 구조에 맞춥니다. |
| P1의 결정 원본 등록 함수의 위치와 이름 | 1단계 `api/registries.py`의 다시 내보내기 목록. |
| P1의 가상 메뉴 숨김 방식 | 4단계의 lab 분리 목록(가상 공급 통지 메뉴는 재고 보충 모듈에 남음)과 7단계의 메뉴 이동표. |
| P1의 '사업장' 문구와 메뉴 이름 | 7단계 메뉴 이름과 메뉴 시험의 문자열. |
| P1의 할 일 생성 | 7단계 '오늘'의 할 일 목록 동작이 보여 줄 내용. |
| P0의 `SETUP_STEPS` 순서와 `test_package.py:61` | 6단계에서 `owner_role`을 넣을 위치(`korean_language` 뒤). |
| P0의 CI | 품질 게이트의 실행 위치. Docker 모듈 목록을 CI 설정과 함께 고칩니다. |
| P0의 e2e 기준 결과 | 4단계와 7단계에서 다시 실행할 e2e의 기준 결과. |

### 4.3 외부

새 패키지는 없습니다. hoot는 Odoo `web`에 포함되어 있습니다(`addons/web/__manifest__.py:459-464`).

## 5. 시험 전략

**검증 범위**: 변경 경로의 기존 시험과 실제 실행을 우선합니다. 공개 API의 우회 import처럼 기존 시험이 다루지 않는 회귀에만 새 시험을 둡니다. 1~3단계는 기존 관련 시험을 재사용하고, Windows와 Docker 전체 회귀는 실험 모듈을 분리하는 4단계에 모읍니다. 시험 개수와 커버리지 수치는 기록에 사용합니다.

| 시험 종류 | 목표 | 목적 |
|---|---|---|
| 순수 시험(`dev/smb_os`) | `test_public_api.py`, `test_role_rules.py`, `test_widget_contract.py`(모두 신규). 업무 규칙 파일(`role_rules.py`, `widget_contract.py`)의 시험 범위 90% 이상 | import 감시, 그룹 계산, 검사 규칙, 조각 선언 검사를 Odoo 없이 확인 |
| Odoo 시험(`TransactionCase`) | 코어 `tests/test_role_assignment.py`, `test_role_migration.py`, `test_role_ui.py`, `test_menus.py`, `test_public_api_reexports.py`(모두 신규). 재고 보충 `tests/test_owner_role_flow.py`(신규). POS `tests/test_pos_menus.py`, `test_role_accounts.py`(신규, 경우 B는 `test_settlement_pack.py` 추가). workspace `tests/test_workspace_shell.py`(신규). lab `tests/test_lab_boundary.py`, `test_role_accounts_effects.py`(신규)와 옮긴 시험. 서비스 함수의 시험 범위 80% 이상 | 지정, 맞추기, 거절, 이전, 1인 회사 흐름, 메뉴의 부모와 순서와 보이는 조건, 화면 정의(`get_views`), 브랜드 파일 순서 |
| Odoo HTTP 시험(`HttpCase`) | 기존 `test_pos_sales_http.py`, `test_replenishment_http.py`, `test_portfolio_http.py`, `test_control_http.py`(lab으로 이동). controller 시험 범위 70% 이상 | 기반 클래스를 바꾼 뒤의 경로 등록(q6 R3) |
| hoot 시험(신규 실행 구조) | `agentic_smb_workspace/static/tests/brand.test.js`(신규)를 `web.assets_unit_tests`에 등록, desktop과 mobile 실행 | 주요 버튼과 상단 메뉴의 계산된 색이 브랜드 변수 값과 같음. P3 이후의 JS 시험이 같은 실행 구조를 씀 |
| saas 단위 시험 | `saas/tests/unit/domain/test_package.py`, `test_plan_catalog.py`, `saas/tests/unit/test_odoo_shell_admin_unit.py`, `test_acceptance_facts_script.py`(추가) | 실험 모듈 거절, 저장된 revision 유지, `owner_role` 단계의 전달 자료와 읽기 |
| saas 통합 시험 | `saas/tests/integration/test_real_plans.py`(고침), `test_odoo_shell_admin.py`(추가, `SAAS_RUN_ODOO=1`), `test_template_contents.py`(신규, `SAAS_RUN_ODOO=1`) | 요금제의 도구 묶음, `owner_role` 단계가 다시 실행되어도 같은 결과, 템플릿에 실험 모델 없음 |
| 런타임 시험 | `smb_runtime/tests/`(옮긴 시험), `dev/smb_os`(남은 시험) | 옮긴 뒤 두 곳의 합이 기준 수 이상 |
| 실제 브라우저 확인 | 대표 계정과 현장 직원 계정으로 PC 폭과 375px 폭 | 메뉴 7개, '직원과 역할' 화면, 사용자 양식의 안내, 앱 아이콘, 임시 색으로 바꾼 브랜드 |
| 실제 서버 점검 | stage 1, 2, 3, 4, 8과 phase 4, 5 | 템플릿을 다시 만든 뒤 고객 생성과 흐름이 그대로인지 |
| 전체 회귀 | Windows `smb_os_test`, Docker | 기준 수 이상, 실패 0건 |

**시험 파일 등록.** 새 시험 파일은 각 모듈의 `tests/__init__.py`에 import해야 실행됩니다. `agentic_smb_lab/tests/__init__.py`와 `agentic_smb_workspace`의 시험 등록은 새로 만듭니다. 새 모델, 화면, 자료 파일은 `-u <모듈>`이 1번 필요합니다.

**기준 수.** Odoo 1,042개(Windows와 Docker, 커밋 `de8cd22e`), `dev/smb_os` 846개, `saas` 1,400개입니다. P0, P1 뒤의 수가 있으면 그 수를 씁니다(4.1절). 옮긴 시험은 옮긴 곳에서 집계하고, 모듈별 수의 합이 옮기기 전의 수 이상이어야 합니다.

**회귀 모듈 목록.** 4단계 뒤의 Windows 회귀는 `-Modules 'agentic_smb,agentic_smb_lab,agentic_smb_workspace,agentic_smb_replenishment,agentic_smb_pos_sales'`로 실행합니다. Docker는 `run_tests.py:17-20`의 허용 목록에 같은 조합을 더해야 실행됩니다.

**명령.** 품질 게이트의 '회귀'와 '시험'은 다음 명령을 뜻합니다(저장소 루트 기준).
- Windows Odoo 회귀: `.\dev\smb_os\Start-Local.ps1 -Mode test -Modules '<모듈 목록>' -HttpPort 8070`(DB `smb_os_test`만 씀). 결과는 로그의 `0 failed, 0 error(s) of N tests` 줄이나 `.local/smb-os/test-<시각>.summary.json`으로 판단합니다.
- 시험 클래스 1개: `.venv-smb\Scripts\python.exe odoo-bin -c .local/smb-os/odoo.conf --http-port 8070 --without-demo=true -d smb_os_test --db-filter '^smb_os_test$' -u <모듈> --test-tags '/<모듈>:<Class>' --stop-after-init --logfile <log>`.
- Docker Odoo 회귀: `docker compose -f dev/smb_os/docker/compose.yaml run --rm --env "SMB_TEST_MODULES=<모듈 목록>" test`(마지막 JSON 줄의 `passed`, `tests`, `failed`, `errors`). 새 조합은 `run_tests.py:17-20`에 더해야 합니다.
- `dev/smb_os`: `dev/smb_os`에서 `../../.venv-smb-agent/Scripts/python.exe -X utf8 -m unittest discover -s . -p "test_*.py"`. `smb_runtime`: 루트에서 `.venv-smb-agent/Scripts/python.exe -X utf8 -m unittest discover -s smb_runtime/tests -t .`.
- `saas`: `.venv-smb-agent/Scripts/python.exe -m unittest discover -s saas/tests -t .`(Odoo 통합 시험은 `SAAS_RUN_ODOO=1`).
- ruff: `C:/Users/aquap/AppData/Local/Programs/Python/Python312/Scripts/ruff.exe check --isolated --select F,E9 <경로>`.
- 커버리지: `PYTHONPATH=C:/Users/aquap/AppData/Local/Programs/Python/Python312/Lib/site-packages .venv-smb-agent/Scripts/python.exe -m coverage run --branch --source=<대상> -m unittest discover ...`.

**실제 모델 사용.** stage 2, stage 8 `e2e_replenishment.py`, stage 8 `e2e_monitor_service.py`가 실제 모델을 씁니다. 변경을 확인할 수 있는 대표 경로를 실행하고 실제 사용량과 trace 근거를 10절에 기록합니다. 비용에 관한 확인은 보강 계획 목록 4절의 사용자 결정을 따릅니다.

## 6. 구현 단계

단계별 추정 시간은 판단입니다. 합계는 약 21~27일(3~4주)이며, 설계 6절의 추정과 같습니다.

### 1단계: 공개 API와 import 감시 (I5-a)
**목표**: 묶음 모듈의 비시험 파일이 `odoo.addons.agentic_smb.api`만 import하고, API 밖을 import하면 순수 시험이 실패합니다. 동작은 바뀌지 않습니다.
**상태**: 로컬 완료
**추정**: 2~3일

#### RED
- [x] 시험 1.1: `dev/smb_os/test_public_api.py`가 묶음 모듈의 비시험 파일과 시험의 허용 목록 밖 import를 찾습니다. 변경 전 실패하고 변경 후 통과했습니다.
- [x] 확인 1.2: Odoo shell에서 API 버전과 원래 객체를 가리키는 별칭을 확인했습니다.
- [x] 확인 1.3: Odoo shell에서 `BundleController`와 묶음 컨트롤러 6개의 상속 관계를 확인했습니다. 기존 HTTP 시험으로 실제 경로를 확인했습니다.

#### GREEN
- [x] 작업 1.4: `custom_addons/agentic_smb/api/`를 만들고 기존 이름을 다시 내보냅니다.
- [x] 작업 1.5: 도움 함수 3개를 `api/http.py`의 `BundleController`로 옮깁니다. 경로가 없는 `SessionController`를 공통 기반으로 씁니다.
- [x] 작업 1.6: 묶음 모듈의 import를 `api`로 바꾸고, 컨트롤러 6개가 `BundleController`를 직접 상속하도록 바꿉니다.

#### REFACTOR
- [x] `api/__init__.py`에 상속할 수 있는 모델과 공개 XML ID를 적었습니다.
- [x] 시험 1.1의 허용 목록을 실제로 쓰는 내부 항목으로 줄였습니다.

#### 품질 게이트
- [x] Windows Odoo의 기존 HTTP 시험 29개가 통과했습니다. 기존 권한 거절 시험이 포함됩니다.
- [x] import 감시 시험과 변경 파일의 ruff 검사가 통과했습니다.
- Windows와 Docker 전체 회귀는 4단계에서 실행합니다.

### 2단계: 제품 연결 메뉴 (I5-b)
**목표**: 코어의 제품 메뉴 '연결' 아래에 POS 메뉴 6개와 제품 연결 메뉴 2개를 옮겨, 실험 I7 메뉴 `smb_operations_menu` 아래에 제품 메뉴가 남지 않게 합니다. 이 단계는 3단계와 4단계보다 먼저 합니다.
**상태**: 로컬 완료
**추정**: 1일

#### RED
- [x] 기존 `CustomerMenuTest`에서 '연결'과 공급자 메뉴 2개의 가시성, 상위 메뉴, 순서와 실험 메뉴 분리를 확인합니다. 변경 전에는 '연결'의 XML ID를 찾지 못해 실패했습니다.
- [x] Odoo shell에서 POS 메뉴 6개의 XML ID와 순서, '연결' 아래 배치와 관리자 가시성을 확인했습니다.

#### GREEN
- [x] '연결' 메뉴를 추가해 공급자 메뉴 2개와 POS 메뉴 6개를 옮겼습니다. 실험 그룹에만 가상 연결 등록 메뉴를 표시합니다.

#### REFACTOR
- [x] '자료·복구 상태'와 '담당자 경보 수신함'의 이름 변경은 최종 메뉴를 정리하는 7단계에 둡니다.

#### 품질 게이트
- [x] 로컬 모듈 갱신(`-u agentic_smb,agentic_smb_pos_sales`)과 기존 메뉴·POS HTTP 시험 9개가 통과했습니다. 권한 검사가 포함됩니다.
- Windows와 Docker 전체 회귀는 4단계, 브라우저는 최종 메뉴 배치를 적용하는 7단계에서 확인합니다.

### 3단계: 옮기기 전의 파일 나누기 (I5-c)
**목표**: 같은 모듈 안에서 파일만 나눠, 코어에 남는 파일이 실험 파일을 import하거나 실험 모델 이름을 쓰지 않게 합니다. 동작과 표는 바뀌지 않습니다.
**상태**: 로컬 완료
**추정**: 3~4일

#### 구현과 검증
- [x] 코어와 실험 파일을 분류하고, 코어에서 실험 모델이나 내부 파일을 가져오는 경로를 검사합니다. 이동 목록은 `dev/smb_os/test_public_api.py`에 있습니다.
- [x] 공급자 연결·동기화 구간·결제 상태·경보와 실험 진단 실행·가상 연결 등록을 분리했습니다. 수집 기능이 현재 결제 상태를 읽고 갱신하므로 해당 모델은 코어에 둡니다.
- [x] 처리기 등록부와 합성 정산 처리기, 매장 조회와 기반 진단, 제품 Agent 자산과 합성 실행을 나눴습니다. 기존 검사 코드와 권한 검사를 옮겼습니다.
- [x] 토스 공급자 정의를 POS 모듈로 옮겼습니다. 같은 Odoo 프로세스에서도 현재 DB가 설치한 모듈을 기준으로 공급자를 표시합니다.
- [x] 변경 범위의 기존 Windows Odoo 시험과 control plane의 공급자·요금제 시험을 실행했습니다. 시험을 새로 복제하지 않고 제품과 실험용으로 나눴습니다.
- Windows와 Docker 전체 회귀는 4단계에 모읍니다.

### 4단계: 실험 모듈 `agentic_smb_lab`과 템플릿 다시 만들기 (I5-d)
**목표**: 3단계의 분류표대로 실험 기능을 `agentic_smb_lab`으로 옮기고, control plane이 실험 모듈을 고객에게 설치하지 못하게 하며, 템플릿 4개와 시험 고객을 다시 만듭니다.
**상태**: 로컬 완료
**추정**: 4~5일

#### RED
- [ ] 시험 4.1: `BundleSpec`의 `modules`에 `agentic_smb_lab`이 있으면 `InvalidBundleError`, `PlanCatalog`의 앱에 있으면 오류가 납니다. 파일: `saas/tests/unit/domain/test_package.py`(추가), `saas/tests/unit/domain/test_plan_catalog.py`(추가)
- [ ] 시험 4.2: 요금제의 도구 묶음 가운데 필요 모듈에 `agentic_smb_lab`이 있는 것이 없습니다. 고객 요금제의 항상 켜진 묶음은 없습니다(`core.synthetic`이 lab을 필요로 함). 경우 A: Starter의 도구 묶음은 `('inventory.replenishment',)`입니다. 경우 B: 10절에 적은 결정대로 바꿉니다. 모듈의 묶음 파일과 사본의 같음 검사가 lab의 묶음 파일도 포함합니다. 파일: `saas/tests/integration/test_real_plans.py`(고침, `:107-122`)
- [ ] 시험 4.3: 실험 모델(분류표의 모델 전부)의 `ir.model.data` 소유 모듈이 `agentic_smb_lab`이고, 코어의 `ir.access` 행에 실험 모델이 없습니다. 실험 메뉴 11개(xml id는 `agentic_smb_lab.*`로 바뀜)는 실험 그룹에만 보입니다. 파일: `custom_addons/agentic_smb_lab/tests/test_lab_boundary.py`(신규)
- [ ] 시험 4.4: 템플릿 4개에 `agentic_smb_lab`이 설치되지 않았고 실험 모델의 표가 없습니다. 파일: `saas/tests/integration/test_template_contents.py`(신규, `SAAS_RUN_ODOO=1`일 때만)
- [ ] 시험 4.5: [U14] 경우 A: `sales.settlement` 처리기와 묶음 파일이 lab에 있고 코어에 없습니다. 경우 B: `sales.settlement` 처리기가 `smb.pos.sales.reconcile`만 읽고 합성 POS 모델을 읽지 않으며, 묶음의 필요 모듈이 `agentic_smb_pos_sales`입니다(`agentic_smb_pos_sales/tests/test_settlement_pack.py`, 신규).
- 예상: 모듈과 거절 규칙이 없어 모두 실패합니다.

#### GREEN
- [ ] 작업 4.6: `custom_addons/agentic_smb_lab/`(신규)을 만듭니다. `__manifest__.py`(의존 `agentic_smb`, 분류 'Hidden', `application: False`), `models/`, `controllers/`, `views/`, `security/ir.access.csv`, `tests/`. 분류표의 파일, 화면 파일, 접근 행, 실험 메뉴 11개, 실험 그룹 메뉴를 옮깁니다. 그룹 `group_smb_lab`의 xml id는 코어에 남깁니다(재고 보충의 가상 메뉴가 씀, P1).
- [ ] 작업 4.7: `core.synthetic.json`을 lab으로 옮기고 `requires_modules: ["agentic_smb_lab"]`로 바꿉니다(바꾸지 않으면 모든 DB에서 켜짐, `tool_pack_contract.py:319-330`).
- [ ] 작업 4.8: [U14] 경우 A: `sales.settlement.json`과 `pack_handlers_settlement.py`를 lab으로 옮기고 필요 모듈을 `agentic_smb_lab`으로 바꿉니다. 경우 B: 묶음과 처리기를 `agentic_smb_pos_sales`로 옮기고 처리기를 POS 대조 기록을 읽게 다시 만듭니다. 결정 전에는 시작하지 않습니다.
- [ ] 작업 4.9: 코어 시험 가운데 합성 고정 자료를 쓰는 9개 파일(2절, 254개)과 3단계에서 나눈 실험 시험 파일을 `agentic_smb_lab/tests/`로 옮기고, import 경로만 고칩니다. 경우 B에서는 지금의 합성 정산 처리기를 새 묶음 id(`lab.settlement`)로 lab에 남겨 시험 고정 자료로 쓰고, POS 모듈의 `sales.settlement`는 실제 자료용으로 새로 만듭니다. `core.synthetic`에는 외부 전송 효과가 없어 효과 시험 105개(`test_pack_effects.py` 59, `test_pack_effect_ui.py` 38, `test_pack_effect_expiry.py` 8)의 고정 자료가 될 수 없기 때문입니다(판단).
- [ ] 작업 4.10: 코어 `__manifest__.py`의 자료 목록, `models/__init__.py`, `controllers/__init__.py`, `security/ir.access.csv`, `tests/__init__.py`에서 옮긴 항목을 지웁니다.
- [ ] 작업 4.11: control plane: `saas/domain/package.py`와 `saas/domain/plan.py`에 실험 모듈 거절 규칙, `saas/config/tool_packs.json`의 묶음 2개 고침, [U14] 경우 A에서 `saas/config/plans.json:6`의 `sales.settlement` 제거.
- [ ] 작업 4.12: 시험 실행 도구: `dev/smb_os/docker/run_tests.py:17-20`에 `agentic_smb_lab`과(P1 결과에 따라) `agentic_smb_workspace`를 포함한 조합을 더하고, `Test-Docker.ps1:3`의 선택지를 같게 고칩니다. 실험 script(`dev/smb_os/prepare_*.py`, `verify_*.py`)가 쓰는 DB에는 `agentic_smb_lab`을 설치하게 고칩니다.
- [ ] 작업 4.13: [U14] 정산 묶음을 쓰는 점검 script를 고칩니다. phase 4 점검은 요금제의 묶음 목록에 `sales.settlement`가 있다고 확인하고 정산 Agent를 컴파일하며(`docs/implementation/saas-agent-platform/phase4/e2e_tool_packs.py:55,170-173`), phase 5 점검(`phase5/e2e_live_effects.py:10`)과 점주 승인 확인 도구(`docs/implementation/agentic-smb-os/owner-approval/shell_setup.py`)도 이 묶음을 씁니다. 경우 A에서는 control plane이 lab을 거절하므로, 점검용 고객에 Odoo 명령으로 lab을 직접 설치하거나 점검을 lab이 있는 시험 DB로 옮깁니다(판단). 어느 방법을 썼는지 10절에 적습니다.
- [ ] 작업 4.14: 시험 DB와 템플릿을 새 이름으로 만든 다음 로컬 점검 뒤 기존 이름으로 전환합니다. 원본 이름과 자료는 보관 이름으로 옮겨 복구할 수 있게 합니다. (1) 시험 DB `smb_os_test`를 백업한 뒤 지우고 새로 만듭니다. (2) 개발 DB `smb_os_dev`는 백업하고 복사본에서 `-u agentic_smb -i agentic_smb_lab`을 연습해 표와 행이 유지되는지 `restore_differences`로 비교합니다(q6 R1). 유지되면 개발 DB에 같은 명령을 적용하고, 유지되지 않으면 백업으로 되돌린 뒤 다시 만듭니다. 결과를 10절에 적습니다. (3) 템플릿 4개를 백업하고 지운 뒤 `build-template`으로 다시 만듭니다(`.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli build-template --bundles platform.core --database smb_os_tpl_core`, `--plan starter|growth|full --database smb_os_tpl_<plan>`). 걸린 시간을 적습니다.

#### REFACTOR
- [ ] 코어 `README.md`와 `__manifest__.py`의 설명에서 합성 POS와 실험 문구를 지우고, 버전을 올립니다(`20.0.11.0.0` 다음).
- [ ] 옮긴 시험의 공통 도구(`tests/http_case.py`, `pack_settings.py`)가 코어에 남는지 확인하고, lab 시험은 코어의 시험 도구를 `odoo.addons.agentic_smb.tests`에서 import합니다.

#### 품질 게이트
- [ ] Windows 회귀(5개 모듈: `agentic_smb,agentic_smb_lab,agentic_smb_workspace,agentic_smb_replenishment,agentic_smb_pos_sales`)와 Docker 회귀가 실패 0건이고, 모듈별 시험 수의 합이 기준 수 이상입니다. Docker 코어만 실행이 실패 0건입니다.
- [ ] `saas` 단위와 통합 시험, `test_template_contents.py`(`SAAS_RUN_ODOO=1`)가 통과합니다.
- [ ] `dev/smb_os` 시험이 통과합니다.
- [ ] ruff(F, E9) 오류 0건(`custom_addons/agentic_smb_lab`, 바꾼 saas 파일).
- [ ] Clean Architecture: 코어가 lab을 import하지 않습니다(시험 3.1). saas 구조 시험(`saas/tests/unit/test_architecture.py`)이 통과합니다.
- [ ] 보안: 실험 경로(`/smb/v1/runtime/goals/...` 등)가 lab이 없는 DB에서 404이고, lab의 접근 행이 옮기기 전과 같습니다(`test_lab_boundary.py`).
- [ ] 실제 서버 점검(5절의 실행 근거 기준): stage 1, 2, 3, 4, 8(`e2e_replenishment.py`)과 phase 4, 5가 다시 만든 템플릿에서 통과합니다.

### 5단계: 런타임 패키지 `smb_runtime` (I5-e)
**목표**: 제품 worker와 service를 `smb_runtime/`으로 옮기고, 예전 경로의 명령과 import가 그대로 동작합니다.
**상태**: 로컬 완료
**추정**: 2~3일

#### RED
- [ ] 시험 5.1: `smb_runtime/`의 파일이 `dev/smb_os`의 실험 파일(`i2_worker`, `i3_worker`, `i4a_worker`, `i7_worker`, `prepare_*`, `verify_*`, `mock_*`, `synthetic_provider`, `release_control`)을 import하지 않습니다(`ast` 검사). 파일: `smb_runtime/tests/test_runtime_boundary.py`(신규)
- [ ] 시험 5.2: `dev/smb_os`를 경로에 둔 상태에서 `import replenishment_worker`가 `smb_runtime.replenishment_worker`와 같은 모듈 객체를 돌려줍니다(옮긴 파일 전부). `dev/smb_os/schedule_service.py --help`와 `dev/smb_os/monitor_service.py --help`가 종료 코드 0과 같은 사용법 문장을 냅니다. 파일: `dev/smb_os/test_runtime_wrappers.py`(신규)
- [ ] 시험 5.3: `source_versions()`가 읽는 파일이 모두 있고(`replenishment_worker.py:107-118`), 옮긴 파일의 `ROOT`(`replenishment_worker.py:29`의 `parents[2]` 등)가 저장소 루트를 가리킵니다. 파일: `smb_runtime/tests/test_replenishment_worker.py`(옮긴 뒤 추가)
- 예상: 폴더와 wrapper가 없어 모두 실패합니다.

#### GREEN
- [ ] 작업 5.4: `dev/smb_os` 안에서 먼저 `control_client.py`(지금 `i2_worker.ControlClient`, `dev/smb_os/i2_worker.py:14`)와 `inference_budget.py`(지금 `i3_worker.InferenceBudget`, `load_model_key`, `dev/smb_os/i3_worker.py:103,254`)를 꺼내고, `i2_worker`, `i3_worker`는 이 이름을 다시 내보냅니다. 제품 파일(`replenishment_worker.py`, `sync_pos_sales.py`, `pack_worker.py`, `portfolio_worker.py`, `inventory_graph_worker.py`)이 새 파일을 import하게 바꿉니다.
- [ ] 작업 5.5: q6 4.1절 표의 제품 파일 19개와 꺼낸 파일 2개를 `smb_runtime/`(신규, `__init__.py` 포함)으로 옮기고, 각 파일의 `ROOT` 계산을 고칩니다. 파일끼리의 import는 패키지 import(`from smb_runtime import tenant_runtime`)로 바꿉니다.
- [ ] 작업 5.6: 예전 경로마다 wrapper를 둡니다. wrapper는 `sys.modules`의 자기 이름을 새 모듈로 바꾸고, 직접 실행되면 새 모듈의 `main()`을 부릅니다(3.2절).
- [ ] 작업 5.7: 옮긴 파일의 시험(`test_tenant_runtime.py`, `test_schedule_service.py`, `test_monitor_service.py`, `test_replenishment_worker.py`, `test_pack_worker.py`, `test_sync_pos_sales.py` 등)을 `smb_runtime/tests/`로 옮깁니다. `dev/smb_os/test_assigned_workers.py`처럼 실험 파일과 제품 파일을 함께 보는 시험은 `dev/smb_os`에 남깁니다.
- [ ] 작업 5.8: `source_versions()`의 파일 목록을 새 경로로 고칩니다(같은 변경, q6 R4).

#### REFACTOR
- [ ] `tenant_runtime.py`의 control plane 직접 import(`dev/smb_os/tenant_runtime.py:177,188`)를 어댑터 파일 1개 뒤로 옮깁니다(q6 4.1절 5번). 동작은 바꾸지 않습니다.

#### 품질 게이트
- [ ] `dev/smb_os` 시험(`../../.venv-smb-agent/Scripts/python.exe -X utf8 -m unittest discover -s . -p "test_*.py"`)과 `smb_runtime` 시험(저장소 루트에서 `.venv-smb-agent/Scripts/python.exe -X utf8 -m unittest discover -s smb_runtime/tests -t .`)이 통과하고, 두 수의 합이 기준 수 이상입니다.
- [ ] `saas` 시험이 통과합니다(`tenant_runtime`이 control plane을 부르는 경로).
- [ ] ruff(F, E9) 오류 0건(`smb_runtime/`, wrapper 파일).
- [ ] Clean Architecture: 시험 5.1이 통과합니다.
- [ ] 실제 서버 점검: stage 8 `e2e_monitor_service.py`, `e2e_replenishment.py`, stage 2 `e2e_delivered_workflow.py`, stage 4 `e2e_connector.py`가 통과하고, 납품 절차서의 명령(`delivery-runbook.md:236,375`)을 손으로 1번 실행해 시작과 종료를 확인합니다.

### 6단계: 업무 기능, 역할 템플릿, 역할 지정, 그룹 맞추기 (I16, E14)
**목표**: 업무 기능 13개, 역할 템플릿, 역할 지정, 그룹 맞추기, 설치 단계 `owner_role`, 기존 사용자 이전을 만듭니다. 기존 권한 검사는 바꾸지 않습니다(5.3절 5번의 1단계).
**상태**: 로컬 완료
**추정**: 5~6일

#### RED
- [ ] 시험 6.1(순수, `dev/smb_os/test_role_rules.py` 신규): (1) R1~R13의 코드와 키가 겹치지 않음. (2) 원하는 그룹 = 지정된 기능의 그룹과 표시 그룹의 합, 관리하는 그룹 = 13개 기능의 그룹과 표시 그룹과 기존 3개 그룹의 합, 새 그룹 = (지금 - 관리) ∪ 원하는 그룹. (3) 관리하지 않는 그룹은 남고, 지정이 없는 사용자는 바뀌지 않음. (4) 설치되지 않은 모듈의 그룹은 건너뛰고 보고함. (5) 거절: R13 없는 호출자의 지정, R1 없는 호출자의 R1·R13 템플릿 지정과 변경, 마지막 R1 회수, 금지 그룹(`base.group_system`, `base.group_erp_manager`), `svc_` 계정, P2가 지원하지 않는 범위(`own`, `external`). (6) 이전할 템플릿 고르기(3.2절의 규칙).
- [ ] 시험 6.2(Odoo, `custom_addons/agentic_smb/tests/test_role_assignment.py` 신규): (1) 업무 기능 13개(`agentic_smb.function_r1`~`function_r13`)와 표시 그룹 13개가 있고 표시 그룹에 `ir.access` 행이 없음. 업무 기능의 `create`, `unlink`, `custom_name` 밖의 `write` 거절. (2) `_grant`가 그룹과 매장 구성원을 더하고, 같은 요청 키의 두 번째 호출은 첫 결과를 돌려줌. `_revoke`는 자기가 더한 매장(`linked_store_ids`)만 뺌. (3) 거절: R13 없는 사용자, R1 없는 R13 보유자의 대표 템플릿 지정, 마지막 R1 회수, `svc_` 계정, 포털 사용자, 지정 기록의 ORM `create`, `write`, `unlink`. (4) 템플릿의 기능을 바꾸면 보유자가 다시 맞춰짐. (5) 범위 `company`는 나중에 만든 매장에도 연결됨. (6) 업무 기능 {R2}, {R1}, {R6} 템플릿 계정의 실제 권한이 각각 `group_smb_manager`, `group_replenishment_manager`, `group_smb_user` 시험 계정과 같음.
- [ ] 시험 6.3(Odoo, `custom_addons/agentic_smb/tests/test_role_migration.py` 신규): (1) `_ensure_owner`는 지정이 없는 회사의 사람 계정마다 대표 지정을 만들고, 두 번째 실행은 'unchanged'이며, 지정이 있는 회사에서는 맞추기만 함. (2) `_ensure_owner` 전후로 `admin`의 실제 권한이 같음(다르면 10절에 적고 대응표를 다시 정함). (3) `_adopt_existing_users`가 규칙대로 지정하고, 지정하지 않은 사용자를 보고하며, 전후 실제 권한이 같음. (4) `base.group_user`만 가진 새 계정이 대표 지정을 받으면 앱 메뉴를 보고 매장을 만듦.
- [ ] 시험 6.4(흐름): 템플릿 계정으로 기존 흐름. 재고 보충: 대표가 환경 등록, 재고 목표, 발주 승인을 하고, '관리 책임' 계정의 목표 만들기는 지금처럼 `replenishment_owner_required`로 거절(`custom_addons/agentic_smb_replenishment/tests/test_owner_role_flow.py` 신규). POS: '관리 책임' 계정의 상품 대응(`custom_addons/agentic_smb_pos_sales/tests/test_role_accounts.py` 신규). 외부 전송 승인: 대표 계정의 승인(`custom_addons/agentic_smb_lab/tests/test_role_accounts_effects.py` 신규).
- [ ] 시험 6.5(saas): (1) `SETUP_STEPS`에 `owner_role`이 `korean_language` 뒤에 있고 `platform.core`가 이 단계를 가짐(`test_package.py:61` 고침). (2) **저장된 revision 유지**: 예전 `platform.core`(`modules: ["agentic_smb"]`, 단계 없음)로 만든 `PackageSpec`이 새 묶음 목록에서 오류 없이 해석되고, digest가 같으며, 해석 결과에 새 모듈과 단계가 들어 있음(`saas/tests/unit/domain/test_package.py` 추가). (3) 단계 전달 자료와 사실 읽기(`test_odoo_shell_admin_unit.py`, `test_acceptance_facts_script.py` 추가). (4) `SAAS_RUN_ODOO=1`: 코어 템플릿 복사본에서 `owner_role`을 2번 실행해도 같고, `admin`이 대표 지정을 받으며, 서비스 계정은 지정과 관리자 그룹이 없음(`saas/tests/integration/test_odoo_shell_admin.py` 추가).
- 예상: 모델, 순수 파일, 단계 이름이 없어 모두 실패합니다.

#### GREEN
- [x] 작업 6.6: `custom_addons/agentic_smb/role_rules.py`(신규). 1단계 그룹 대응은 q8 4.1절을 따릅니다.
- [x] 작업 6.7. 업무 기능, 역할 템플릿, 역할 지정을 만들었습니다. 회사 전체에 적용할 수 있는 요청 키를 역할 지정 기록에 보관합니다.
- [x] 작업 6.8. 업무 기능 13개, 화면 표시 그룹 13개, 역할 관리 그룹과 기본 템플릿 4개를 등록했습니다.
- [x] 작업 6.9. 직원은 본인의 역할을 읽고 역할 관리자는 회사 안의 역할을 읽을 수 있습니다. 지정과 회수는 권한을 검사하는 서비스를 거칩니다.
- [x] 작업 6.10. 전체 사업장 역할을 받은 직원은 이후 추가하는 사업장에도 연결됩니다.
- [x] 작업 6.11. 고객 생성의 `platform.core` 설정 단계에 `owner_role`을 추가했습니다. 인수 점검에서는 회사마다 유효한 대표 지정이 있는지 봅니다.
- [x] 작업 6.12(U16). 가상 대표와 직원 계정을 로컬에서 직접 만들고 역할 지정과 권한을 확인했습니다. 실제 계정 전달과 초대 메일은 운영 적용 전에 정합니다.

#### REFACTOR
- [ ] `role_rules.py`와 `saas/domain/service_role.py:10`의 금지 그룹 상수가 같은지 보는 중복 감시 시험을 둡니다.
- [ ] 같은 조건식이 순수 규칙과 서비스 함수 두 곳에 없게 정리합니다.

#### 품질 게이트
- [ ] Windows와 Docker 회귀(5개 모듈) 실패 0건, 시험 수가 기준 수 이상. `dev/smb_os`, `smb_runtime`, `saas` 단위 시험과 `SAAS_RUN_ODOO=1` 통합 시험 통과.
- [ ] 커버리지: `role_rules.py` 90% 이상.
- [ ] ruff(F, E9) 오류 0건.
- [ ] Clean Architecture: `role_rules.py`가 Odoo를 import하지 않고, 설치 단계 script는 서비스 함수만 부릅니다.
- [ ] 보안: 새 경로(`_grant`, `_revoke`, `_invite_user`, `_ensure_owner`, 템플릿 변경)마다 거절 시험이 있고, `test_odoo_shell_admin.py:72-80`이 통과합니다.

### 7단계: 메뉴 7개, 역할 화면, 브랜드, 앱 아이콘, 화면 조각 계약, 마무리
**목표**: 1단계 메뉴 7개와 '관리 > 직원과 역할' 화면, 브랜드 변수 파일, 앱 아이콘, 화면 조각 등록 계약을 만들고, 템플릿 갱신, 전체 회귀, 실제 서버 점검, 실제 브라우저 확인으로 계획을 마칩니다.
**상태**: 로컬 완료
**추정**: 4~5일

#### RED
- [ ] 시험 7.1(`custom_addons/agentic_smb/tests/test_menus.py` 추가): (1) 1단계 메뉴 5개(`agentic_smb.menu_decisions`, `menu_tasks`, `menu_sales`, `menu_data`, `menu_admin`, 신규)가 순서 20, 40, 50, 60, 70으로 있음. (2) 기존 메뉴가 아래 이동표의 부모를 가지고 xml id는 그대로임. (3) 1단계 메뉴의 `groups` = 이동표의 표시 그룹 ∪ 지금 그 하위 메뉴를 보는 기존 그룹(5.14절 1번). (4) 옮기기 전과 뒤에 시험의 사람 계정(관리자, 매장 사용자, 재고 보충 관리자)마다 보이는 동작 메뉴 집합이 같음(실험 메뉴와 새 메뉴 제외). (5) 최상위의 `web_icon`이 `agentic_smb,static/description/icon.png`이고 `web_icon_data`가 있음. (6) 비게 된 `replenishment_menu`가 없음.
- [ ] 시험 7.2: POS 모듈이 없는 DB(Docker 코어만 실행)에서는 '매출'이 보이지 않고 POS 모듈이 있으면 보임(`test_menus.py`, `agentic_smb_pos_sales/tests/test_pos_menus.py`). 기존 메뉴 시험(`test_pack_run_ui.py:124-135`, `test_pack_effect_ui.py:66-69,100-107`, `test_replenishment_approval.py`의 메뉴 시험)을 새 부모에 맞게 고칩니다.
- [ ] 시험 7.3(`custom_addons/agentic_smb_workspace/tests/test_workspace_shell.py` 신규): (1) '오늘'(`agentic_smb_workspace.menu_today`, 순서 10)은 본인 할 일 목록을, '대화'(`menu_chat`, 순서 30)는 `mail.action_discuss`를 열고 `group_smb_user`에게 보임. (2) `ir.asset._get_asset_paths('web._assets_primary_variables', ...)`에서 브랜드 파일이 `web/static/src/scss/primary_variables.scss`보다 앞에 있음(E42).
- [ ] 시험 7.4(hoot, `custom_addons/agentic_smb_workspace/static/tests/brand.test.js` 신규, `web.assets_unit_tests` 등록): 주요 버튼과 상단 메뉴의 계산된 배경색이 브랜드 파일의 색과 같음. desktop과 mobile(`375x667`).
- [ ] 시험 7.5(`custom_addons/agentic_smb/tests/test_role_ui.py` 신규): (1) 지정과 템플릿의 목록·양식, 지정 마법사, [U16] 직원 초대 마법사가 `get_views`로 열리고 화면 항목이 모두 모델에 있음. (2) 화면 버튼은 허용 목록의 서비스 함수만 부름(소스 검사). (3) 템플릿을 고르면 주는 Odoo 그룹과 매장을 문장으로 보여 줌. (4) 지정이 있는 사용자의 사용자 양식에만 덮어쓰기 안내가 보임(저장하지 않는 계산 항목). (5) 거절: `group_smb_role_admin`이 없으면 역할 메뉴가 보이지 않고 마법사 실행을 서버가 거절함.
- [ ] 시험 7.6(순수, `dev/smb_os/test_widget_contract.py` 신규): 조각 선언(키, 제목, 종류 `count`·`list`·`number`·`decision_cards`, Owl 컴포넌트, 서버 함수 이름, 고를 수 있는 업무 기능)의 형식 검사, 같은 키 거절, 설치된 모듈로 거르기, 역할 템플릿 검사(등록되지 않은 키와 템플릿 기능과 겹치지 않는 조각 거절). Odoo 쪽은 `_set_widgets`의 거절(`test_role_assignment.py` 추가).
- 예상: 메뉴, 화면, 파일, 계약이 없어 모두 실패합니다.

**메뉴 이동표** (`parent`와 `sequence`만 바꿉니다. 업무 기능은 q8 4.5절을 따릅니다.)

| 1단계 메뉴(업무 기능) | 하위 메뉴 xml id(바꿀 이름) |
|---|---|
| 오늘(모두) | `agentic_smb_workspace.menu_today`(신규 동작 메뉴) |
| 결정함(R1, R2) | `agentic_smb.smb_pack_effect_menu`(외부 전송 승인), `agentic_smb_replenishment.replenishment_approval_menu`(발주 승인), `agentic_smb.smb_operations_incident_menu`(확인할 경보) |
| 대화(모두) | `agentic_smb_workspace.menu_chat`(신규 동작 메뉴) |
| 맡긴 일(R1, R2, R7, R8) | `replenishment_task_menu`(재고 목표), `replenishment_intake_menu`, `monitor_menu`, `monitor_intake_menu`, `agentic_smb.smb_pack_schedule_menu`(정해진 시간에 하는 일) |
| 매출(R1~R5) | `pos_sales_reconcile_menu`, `pos_sales_order_menu`, `pos_sales_receipt_menu`, `pos_sales_sync_menu` |
| 자료(R1, R2, R3, R7, R13) | `pos_sales_item_menu`(상품 대응), `pos_sales_mapping_menu`, `agentic_smb.smb_knowledge_menu`(가게 자료, 하위 묶음), `supplier_option_menu`, `supplier_option_intake_menu` |
| 관리(R1, R13) | `agentic_smb.smb_store_menu`(사업장), `agentic_smb.menu_roles`(직원과 역할, 신규), `smb_pack_run_menu`, `smb_connections_menu`(2단계의 '연결'), `smb_agent_builder_menu`(하위 묶음) |
| 고객 회사에서 숨김(P1) | `supply_notice_intake_menu`, `supply_notice_menu` |

#### GREEN
- [ ] 작업 7.7: 1단계 메뉴 5개와 '직원과 역할' 메뉴를 `agentic_smb_menus.xml`에 더하고, 코어, POS, 재고 보충 메뉴의 `parent`와 `sequence`를 이동표대로 바꿉니다. 비게 된 `replenishment_menu`(`replenishment_views.xml:10`)는 지우고, 실험 메뉴는 lab에서 '시험·개발' 묶음으로 모읍니다.
- [ ] 작업 7.8: workspace: '오늘'의 창 동작(신규, `mail.activity`, 본인 필터)과 메뉴, '대화' 메뉴, `static/src/scss/primary_variables.scss`(`$o-community-color: #71639e;`), manifest의 `('prepend', ...)`와 `web.assets_unit_tests` 등록.
- [ ] 작업 7.9. 역할 목록과 양식, 기존 직원에게 역할을 지정하는 마법사, 사용자 양식의 권한 변경 안내를 연결합니다. U16 검증은 직접 만든 가상 계정으로 진행합니다.
- [ ] 작업 7.10: 앱 아이콘 `custom_addons/agentic_smb/static/description/icon.png`(신규, 중립 도안, U13 뒤 교체)와 최상위 메뉴의 `web_icon`.
- [ ] 작업 7.11: `custom_addons/agentic_smb/widget_contract.py`(신규)와 `api/registries.py`의 `register_module_widgets`, `widgets_for(env)`(DB마다 설치된 모듈로 거름, q6 R5).
- [ ] 작업 7.12: 브랜드 구조 확인 1번: 시험 DB 복사본에서 색을 임시 값으로 바꿔 상단 메뉴와 주요 버튼 색이 PC 폭과 375px 폭에서 바뀌는 것을 본 뒤 되돌립니다(10절).

#### REFACTOR
- [ ] 메뉴 이름의 개발 용어를 바꿉니다('자료·복구 상태'는 '연결 상태', '담당자 경보 수신함'은 '확인할 경보', '진행·입고·결과'는 '재고 목표', 'Agent 실행 예약'은 '정해진 시간에 하는 일'). 메뉴 시험의 문자열을 함께 고칩니다.

#### 마무리(이 계획의 완료 기준)
- [ ] 작업 7.13: 템플릿 갱신: 임시 control DB를 만들고 `saas.infrastructure.cli --control-database <임시 DB> upgrade-cell --module base`(템플릿 4개, 약 13~20분). 걸린 시간을 적습니다.
- [ ] 작업 7.14: 전체 회귀: Windows(5개 모듈, 포트 8070)와 Docker, `dev/smb_os`, `smb_runtime`, `saas`(단위, 통합, `SAAS_RUN_ODOO=1`).
- [ ] 작업 7.15: 실제 서버 점검(실행 전에 사용자 확인, 5절의 상한): stage 2, 4, 8(`e2e_replenishment.py`, `e2e_monitor_service.py`)과 phase 4, 5.
- [ ] 작업 7.16: 실제 브라우저 확인(PC 폭과 375px 폭): 대표 계정(메뉴 7개, '직원과 역할', 사용자 양식의 안내, 앱 아이콘), '현장 직원' 템플릿 계정, POS 없는 고객의 '매출' 숨김. Browser 창이 숨겨져 있으면 창을 보이게 한 뒤 확인하고, 할 수 없으면 web client RPC(`/web/session/authenticate`, `get_views`, 메뉴 읽기)로 대신 확인하고 그 사실을 적습니다.

#### 품질 게이트
- [ ] Windows와 Docker 회귀(5개 모듈) 실패 0건, 시험 수가 기준 수 이상. `dev/smb_os`, `smb_runtime`, `saas` 통과. hoot 시험이 desktop과 mobile에서 통과(실행 명령은 10절에 적음).
- [ ] 커버리지: `widget_contract.py` 90% 이상. ruff(F, E9) 오류 0건.
- [ ] Clean Architecture: `widget_contract.py`가 Odoo를 import하지 않고, 화면 버튼과 마법사는 서비스 함수만 부릅니다(시험 7.5).
- [ ] 보안: 역할 화면의 모든 쓰기 경로에 거절 시험이 있습니다. 메뉴 숨김은 권한이 아니므로 권한 시험이 그대로 통과합니다.
- [ ] 실제 브라우저 확인(작업 7.16)과 템플릿 갱신(작업 7.13)을 마쳤습니다.

## 7. 위험 평가

| 위험 | 확률 | 영향 | 대응 |
|---|---|---|---|
| 실험 모듈 분리로 손실 검사가 고객과 템플릿을 되돌림(설계 8절) | 높음(업그레이드할 때) | 높음 | 업그레이드하지 않고 다시 만듭니다(E4). 실제 고객이 생기면 이 방법을 쓸 수 없으므로 4단계를 첫 고객 전에 마칩니다. |
| 소유 모듈이 바뀐 표의 유지 여부를 모름(q6 R1) | 중간 | 중간 | 개발 DB 복사본에서 연습하고, 나쁘면 백업으로 되돌립니다(작업 4.14). |
| 코어 시험 254개가 합성 고정 자료에 의존함 | 확실 | 중간 | 파일째 lab으로 옮기고 회귀에 lab을 넣습니다. 코어 전용 고정 묶음은 후속 과제입니다(11절). |
| 정산 묶음을 쓰던 점검(phase 4, 5, 점주 승인 확인)이 경우 A에서 깨짐 | 확실(경우 A) | 중간 | 작업 4.13에서 점검 방식을 바꾸고, 같은 사실을 확인하는지 점검 항목을 대조합니다. |
| U14 경우 B의 처리기 다시 만들기 | 중간 | 중간 | 결정 전에는 [U14] 작업을 시작하지 않습니다. |
| controller 기반 클래스 변경 뒤 경로 등록이 달라짐(q6 R3) | 낮음 | 높음 | HTTP 시험과 시험 1.3. 1단계를 따로 되돌릴 수 있게 둡니다. |
| 토스 정의 이동 뒤 공급자 선택 값 검사 실패(q6 R6) | 중간 | 중간 | 시험 3.3과 Docker 코어만 실행. 실패하면 정의를 코어에 남기고 12절에 적습니다. |
| 역할 맞추기가 그룹을 지움(설계 8절) | 중간 | 높음 | 지정이 있는 사용자의 관리 대상 그룹만 바꾸고, 전후가 같다는 시험 6.3을 둡니다. |
| 대표 템플릿이 `admin`에게 앱 그룹을 더함 | 중간 | 낮음 | 시험 6.3 (2)에서 차이를 확인하고 10절에 적습니다. |
| 사용자 양식에서 직접 바꾼 관리 대상 그룹을 맞추기가 덮어씀(q8 5.3) | 중간 | 중간 | 사용자 양식의 안내와 템플릿이 주는 그룹의 문장(시험 7.5). |
| 서비스 계정이 사람 그룹을 받음 | 낮음 | 높음 | `svc_` 지정 거절, 표시 그룹은 다른 그룹을 포함하지 않음, `test_odoo_shell_admin.py:72-80`. |
| wrapper 때문에 patch가 실제 코드에 적용되지 않음 | 중간 | 중간 | `sys.modules` wrapper, 시험 5.2, e2e 다시 실행. |
| `source_versions`가 없는 경로를 읽음(q6 R4) | 높음(잊으면) | 중간 | 같은 변경에서 고치고 시험 5.3으로 고정합니다. |
| 프로세스 전체 등록부가 다른 DB의 조각을 보여 줌(q6 R5) | 중간 | 중간 | DB마다 설치된 모듈로 거르고 시험 7.6으로 고정합니다. |
| 템플릿 다시 만들기의 시간과 실패 | 중간 | 중간 | 백업 뒤 진행하고 시간을 적습니다. |
| 메뉴 이동이 메뉴 시험과 문자열 시험을 깸(q8 5.1) | 높음 | 낮음 | 같은 변경에서 고치고, 보이는 메뉴 집합이 같다는 시험 7.1 (4)를 둡니다. |
| hoot 실행 명령과 Chrome 유무를 모름(q4 6.4) | 중간 | 낮음 | 첫 실행에서 확인하고, 안 되면 시험 7.3과 작업 7.13으로 대신합니다. |
| P1 결과가 가정과 다름 | 중간 | 중간 | 4.2절을 시작 전에 확인합니다. |
| 실제 모델 점검의 재실행이 늘어남 | 중간 | 낮음 | 5절의 상한에 도달하면 멈춥니다. |

## 8. 롤백 전략

각 단계는 커밋 1개로 묶어(커밋은 사용자 요청 때) 단계별로 되돌릴 수 있게 합니다. 백업은 시작 전에 `.local/smb-os/backups/p2/<시각>/`(신규 폴더)에 `pg_dump`로 만들고(`pg_dump`는 `.local/smb-os/pg-client`), 경로를 10절에 적습니다.

| 단계 | 되돌릴 파일 | 되돌릴 자료나 템플릿 | 백업 |
|---|---|---|---|
| 1단계 | `custom_addons/agentic_smb/api/`, `controllers/control.py`, 묶음 모듈 25개 파일, `dev/smb_os/test_public_api.py` | 없음(표 변경 없음) | 없음 |
| 2단계 | `agentic_smb_menus.xml`, `smb_operations_views.xml`, `pos_sales_views.xml`, 메뉴 시험 | `-u agentic_smb,agentic_smb_pos_sales`로 메뉴 부모를 되돌림 | 없음 |
| 3단계 | 나눈 파일(`provider_connection.py`, `operations_lab.py`, `pack_handlers_settlement.py`, `agent_builder_lab.py`, `knowledge_lab.py`, `foundation_lab.py`), 옮긴 `toss_place.json`, 나눈 시험 파일 | 표 변경 없음. `-u`로 화면만 되돌림 | 없음 |
| 4단계 | `custom_addons/agentic_smb_lab/` 전체, 코어의 manifest와 `__init__.py`와 접근 행, `saas/domain/package.py`, `saas/domain/plan.py`, `saas/config/tool_packs.json`, `saas/config/plans.json`, `run_tests.py`, `Test-Docker.ps1` | 템플릿 4개, `smb_os_test`, `smb_os_dev`를 백업으로 복원합니다. 다시 만든 시험 고객은 지웁니다. | 템플릿 4개, `smb_os_test`, `smb_os_dev`, 개발 control DB |
| 5단계 | `smb_runtime/`, `dev/smb_os`의 wrapper와 꺼낸 파일 2개, 옮긴 시험 | 없음 | 없음 |
| 6단계 | `role_rules.py`, `models/role.py`, `data/job_functions.xml`, `data/role_templates.xml`, 접근 행, `smb_store.py`의 연결, saas의 `SETUP_STEPS`, `run_setup.py`, `acceptance_facts.py`, `bundles.json` | 코드를 되돌리고 `-u agentic_smb`를 하면 새 모델과 표시 그룹이 지워집니다. 맞추기가 바꾼 사용자 그룹은 표시 그룹을 빼면 같으므로(시험 6.3), 다르면 백업에서 `res_groups_users_rel`을 복원합니다. 저장된 패키지 revision은 `owner_role` 단계를 지워도 해석됩니다(시험 6.5 (2)와 같은 이유). | 6단계 시작 전 `smb_os_dev`, 개발 control DB |
| 7단계 | 메뉴 XML(코어, POS, 재고 보충, workspace), `smb_role_views.xml`, 마법사, `res.users` 양식 상속, `widget_contract.py`, 브랜드 파일과 manifest, 아이콘, hoot 시험 | `-u`로 메뉴를 되돌리고, 템플릿은 `upgrade-cell --module base`로 다시 갱신합니다. | 7단계 시작 전 템플릿 4개 |

## 9. 진행 현황

- 1~7단계 로컬 완료.

## 10. 메모와 배운 점

- 2026-11-21 시작 점검. P1의 workspace는 코어와 `mail`에 의존하며 `platform.core`의 필수 모듈입니다. 코어는 `web`에 의존합니다. 사람과 서비스 권한 묶음 ID와 재고 보충 가상 메뉴 4개의 실험 그룹을 확인했습니다. 결정 원본 등록 함수는 1단계 API에 포함했습니다. Windows와 Docker의 모듈 조합은 P0에서 동적으로 바뀌었습니다.
- 2026-11-21 PostgreSQL 백업. `.local/smb-os/backups/p2/20261120T153654Z/`의 개발·시험 DB와 템플릿 4개 덤프에 `pg_restore --list`가 통과했습니다. 개발 control DB `smb_os_control`은 로컬에 없습니다.
- 2026-11-21 1단계. `FoundationController`가 매장과 진단 경로를 가지고 있어 `SessionController`를 분리했습니다. 공개 API는 기존 객체와 공통 호출 방식을 그대로 씁니다. `.local/smb-os/p2/odoo-public-api-http.log`에 기존 HTTP 29개 통과를 기록했습니다. 로컬 Windows의 종료 시점에 시험용 첨부 파일 정리에서 권한 메시지가 남았습니다. 모델 실행 경로는 이 단계에서 바뀌지 않았습니다.
- 2026-11-21 2단계. 모듈 갱신과 기존 메뉴·POS HTTP 시험 9개가 통과했습니다(`.local/smb-os/p2/odoo-connections.log`). 메뉴를 기준으로 역할별 표시 여부를 확인했고, 접근 권한과 API는 유지했습니다.
- 2026-11-21 3단계. 연결과 수집 기록, 알림, 현재 결제 상태는 코어에 둡니다. 기존 연결 수집 기능은 현재 결제 상태를 읽고 갱신합니다. 모델 진단 실행과 호출, 실험용 연결 등록, 합성 정산 처리기, 기반 진단 경로, 자료 검색의 실험 실행 연결은 분리했습니다. 공통 trace 검증 함수는 제품과 실험이 함께 사용합니다. 이동 대상 파일은 `dev/smb_os/test_public_api.py`에 있습니다.
- 3단계 로컬 검증. 파일 이동 후 처음 실행에서 다른 회사의 기반 진단 거절 시험을 옮기지 않아 실패했고, 기존 진단 시험으로 해당 검사를 옮겼습니다. 관련 Odoo 시험 64개가 재실행에서 통과했습니다(`.local/smb-os/p2/odoo-file-boundary-followup.log`). 관리 범위, 공급자 자료 계약, 호출 한도와 게시 흐름을 기존 시험으로 확인했습니다. Odoo shell에서 같은 프로세스의 POS DB와 코어 전용 DB를 열어 공급자 선택 값과 코어 연결 양식을 확인했습니다.
- 4단계 진행 중. `agentic_smb_lab`에 실험 모델 35개와 해당 접근 행 90개, 실험 경로·화면, 합성 도구 묶음 2개를 옮겼습니다. 새 코어와 새 시험 DB에서 모델·표·경로·묶음의 경계를 확인했습니다. 신규 Core 템플릿 후보 `smb_os_tpl_p2_core_20261121`에 30개 모듈을 설치하고 화면 자료 3개를 준비했습니다. 기존 고객 템플릿은 보존했습니다.
- control plane에서 실험용 모듈을 직접 묶음과 요금제에 넣거나 다른 모듈의 의존성으로 넣으면 거절합니다. Starter에는 재고 보충 묶음이 남습니다. SaaS 시험 1,434개를 실행했고 12개는 환경 조건에 따라 건너뛰었습니다. 런타임 전체 시험에서 이전 파일 경로를 가리키던 정적 검사 1건을 고친 뒤 관련 76개 검사를 통과했습니다.
- 개발 DB 복제본에 남은 이전 화면 정의와 Odoo 기본 스키마를 확인했습니다. 승격 전에 화면 상속 수정과 복제본의 자료 보존 여부를 검증합니다. 기존 DB와 p2 입구에서 만든 덤프를 유지했습니다.
- 복제본에서 Odoo 기본 스키마와 두 추가 기능을 함께 갱신했습니다. 보호 대상 표와 행의 손실이 없었습니다. 지문이 달라진 업무 표 8개의 기존 열과 행 값을 대조했고, 차이는 새 열 추가로 설명됐습니다. 개발 DB 파일 저장소 612개를 추가 백업한 뒤 같은 명령을 적용했습니다. 개발 DB에서도 보호 대상 손실 0건을 확인했습니다. 근거는 `.local/smb-os/p2/dev-shadow-business-comparison.json`과 `.local/smb-os/p2/dev-upgrade-summary.json`에 있습니다.
- Core, Starter, Growth, Full 템플릿 후보의 설치 모듈 수는 각각 30개, 108개, 185개, 238개입니다. 네 후보에서 한국어가 활성이고, 시험 모듈과 실험 모델·표가 없습니다. 결과는 `.local/smb-os/p2/template-candidates.json`에 있습니다.
- 템플릿 4개와 시험 DB를 원래 이름으로 전환했습니다. 이전 DB와 파일 저장소는 `smb_os_p2_prior_*` 이름으로 보존했습니다. 전환 기록은 `.local/smb-os/p2/template-and-test-promotion.json`에 있습니다.
- Windows 전체 시험 1,065개에서 기존 fixture의 XML ID와 묶음 의존성 기대값 3건을 고쳤습니다. 변경을 포함한 관련 Windows 시험 29개가 통과했습니다. Linux Docker에서는 변경을 포함한 전체 시험 1,065개가 통과했습니다(`.local/smb-os/i5/docker-output/20261120T161611Z-9425af18.summary.json`).

- 새 Core 템플릿의 가상 고객에서 POS 일 매출 마감 기존 점검 38개가 통과했습니다. 수동 실행과 예약 실행에서 실제 모델 호출 2회, 총 214 마이크로달러를 기록했습니다. Worker 이벤트 34개씩이 Odoo에서 수신됐고, 모델 사용량과 읽기 도구 2개, 마감 메모 도구 1개, 저장된 결과를 대조했습니다. `.local/smb-os/p2/stage2/`에 결과와 trace 비교를 보관했습니다.
- 새 Core 템플릿의 가상 고객 재고 보충에서 기존 점검 38개와 인수 항목 24개가 통과했습니다. 보충 3건과 입고 후 확인 1건에 실제 모델을 12회 호출했고, 총 1,510 마이크로달러를 기록했습니다. 실행 4건의 모델 호출, 재고·정책 조회와 적용 도구, Odoo의 실제 결과 기록을 대조했습니다. `.local/smb-os/p2/stage8/`에 결과와 trace 비교를 보관했고, 기존 기준 결과 파일은 유지했습니다.
- 패키지 생성·변경·복원 점검 29개가 통과했습니다. 설치 뒤 실패를 재현했을 때 덤프 복원으로 이전 개정과 자료 지문을 회복했습니다.
- 합성 정산의 묶음·재개 점검 23개와 승인·전송 경계 점검 27개가 통과했습니다. 첫 점검은 대역 모델, 둘째는 실제 모델 호출 1회와 로컬 대역 수신함을 사용했습니다. 모델은 요약을 만들고 서버는 수집 근거와 금액을 채웠습니다. 미승인 전송과 중복 전송이 각각 0건이었습니다. 결과는 `.local/smb-os/p2/phase4/`와 `.local/smb-os/p2/phase5/`에 있습니다.
- 납품 리허설 점검 22개와 연결·복구 점검 32개가 통과했습니다. 단계 3의 최종 인수 항목 18개가 모두 통과했고 인수 조회 전후의 자료 지문이 같았습니다. 최초 실행은 한국어 설정을 포함하지 않은 기대 개수로 중단됐습니다. 두 번의 리허설에서 각각 실제 모델을 1회 호출했고 97·101 마이크로달러를 기록했습니다. 최종 실행의 worker 이벤트와 Odoo 수신 기록을 대조했습니다. 단계 4는 가상 공급자 2개, 연속 수집 실패와 복구, 새 주문만 이어 읽는 흐름을 확인했습니다.
- 시험 모듈 없는 Linux Docker 새 설치에서 기존 코어 시험 41개가 통과했습니다. 임시 Docker DB와 볼륨을 정리했습니다. GitHub Actions 실행은 보류했습니다.
- 5단계. 제품 worker와 service를 `smb_runtime`으로 옮겼습니다. I2의 합성 실행 부분은 기존 개발 파일에 남겼습니다. 제품에서 쓰는 자연어 제작 worker와 공통 한도 읽기는 새 패키지에 포함했습니다. 기존 import 21개가 같은 객체를 가리키고 예전 예약·감시 명령이 동작합니다. 재고 보충과 공동예산 실행의 기존 체크포인트 형식과 이름을 보존했습니다. 런타임 시험 212개, 개발 도구 시험 656개, 관련 SaaS 시험 174개가 통과했습니다.
- 5단계 실제 검증. 기존 실행 명령으로 POS 마감과 재고 보충 점검이 각각 38개 통과했습니다. 실제 모델 호출은 POS 2회(205 마이크로달러), 재고 보충 12회(1,533 마이크로달러)였고 모든 확인 대상 이벤트를 Odoo 수신 기록과 대조했습니다. 가상 공급자 포트가 겹친 재고 보충 첫 실행은 모델 호출 전에 중단했습니다. 재실행에서는 전용 포트를 사용했습니다. 근거는 `.local/smb-os/p2/runtime-pos/`와 `.local/smb-os/p2/runtime-stock/`에 있습니다.
- 6단계. 가상 대표가 사업장을 만들고 가상 직원에게 역할을 지정했습니다. 중복 요청, 겹치는 사업장의 역할 회수, 직원과 서비스 계정의 권한 거절을 포함한 관련 Odoo 시험 13개가 통과했습니다(`.local/smb-os/p2/odoo-role-fictional.log`). 새 Core 템플릿 복사본의 초기화는 첫 실행에서 `changed`, 두 번째에서 `unchanged`를 반환했습니다. 대표 지정은 한 건이고 서비스 계정에는 역할 관리 그룹이 없습니다(`.local/smb-os/p2/role-setup-result.json`). 기존 계정은 업무 그룹이 유지되는 경우만 옮깁니다. 전체 회귀는 7단계에서 묶어 실행합니다.
- 7단계. 가상 대표로 메뉴 7개와 역할 지정 창을 열었습니다. 화면 폭 1,440px과 375px에서 상단 메뉴 및 주요 버튼의 색은 `#71639e`였고 가로 넘침은 없었습니다. 가상 현장 직원과 POS가 없는 고객의 메뉴를 로그인 상태에서 조회했습니다. 근거는 `.local/smb-os/p2/role-rpc-result.json`과 `role-desktop.png`, `role-mobile.png`입니다.
- 가상 대표의 실제 모델 재고 보충 점검에서 38개가 통과했습니다. 모델 호출 12회에 1,531 마이크로달러를 사용했습니다. 가상 대표가 발주를 승인하고 직원이 입고를 완료했습니다. 거절과 만료는 각각 발주 초안을 취소했습니다. 실행 중 확인한 모델 호출, 도구 결과와 Odoo 수신 건수는 `.local/smb-os/p2/role-e2e-recovered/`에 있습니다. 첫 실행은 로컬 PostgreSQL이 중단되어 고객 설정 중에 종료됐습니다. 복구 뒤 새 가상 고객으로 다시 실행했습니다.
- 로컬 템플릿 Core, Starter, Growth, Full을 복사본에서 먼저 확인한 뒤 갱신했습니다. 873.7초가 걸렸고 고객 DB는 갱신 대상에 없었습니다(`.local/smb-os/p2/templates-recovered/result.json`). Linux Docker에서는 소스 복사본으로 전체 검사를 한 번 실행해 1,070개가 통과했습니다(`.local/smb-os/i5/docker-output/20261120T231031Z-55fdd412.summary.json`). PostgreSQL 중단으로 Windows 전체 검사는 끝나지 않았습니다. 재시작 뒤 Windows에서는 바뀐 역할과 화면을 확인했습니다.

## 11. 미확인 항목

- 이 계획은 코드 읽기만으로 썼습니다. Odoo, 시험, worker, 모델을 실행하지 않았습니다.
- 같은 `-u`에서 소유 모듈이 바뀐 모델의 표와 행이 유지되는지(q6 R1, 작업 4.14).
- controller 기반 클래스를 바꾼 뒤의 경로 등록(q6 R3), POS 모듈 없는 DB의 공급자 선택 값 검사(q6 R6).
- 템플릿에 `auth_signup`이 설치되어 있는지(U16).
- hoot 시험을 고르는 정확한 시험 태그와 Windows, Docker의 Chrome 유무(q4 6.4).
- Odoo 20 사용자 양식이 업무 기능 권한 묶음 13개를 보여 주는 방식(q8 5.4), 메뉴 7개의 375px 폭 모양(설계 11절).
- `lookup`, `remember`(`control_record.py:105-123`)를 매장이 없는 기록에 쓸 수 있는지, `ir.asset._get_asset_paths`(`ir_asset.py:119`)가 돌려주는 값의 모양.
- `sys.modules` wrapper가 직접 실행할 때도 같은 모듈을 쓰는지.
- 템플릿 4개를 다시 만드는 시간(갱신은 773~1,227초로 기록됨), 실제 고객 DB의 사용자별 메뉴 수(q8 5.4).
- 코어만 설치한 환경을 위한 코어 전용 고정 묶음을 만들 수 있는지(후속 과제).
- 5절의 실제 모델 비용은 지난 기록으로 계산한 추정입니다.

## 12. 설계 문서와 다른 점

1. **1단계 메뉴의 위치.** 설계 4.1절과 E29는 1단계 메뉴를 workspace에 두지만, POS와 재고 보충 모듈은 코어에만 의존하므로 workspace의 메뉴를 부모로 쓸 수 없습니다. 이 계획은 5개를 코어에, '오늘'과 '대화'를 workspace에 둡니다. 설계 4.1절 표를 고쳐야 합니다.
2. **U14의 '남긴다'.** 설계 5.16절 2번의 '코어에 두고 처리기만 정리'는, 처리기가 lab으로 가는 합성 POS를 읽으므로(`pack_handlers.py:13-14,78-90`) 할 수 없습니다. 경우 B는 묶음을 POS 모듈로 옮기고 처리기를 다시 만들며, Starter에 POS 모듈이 없어(`plans.json:5`) 추가 사용자 결정이 필요합니다. 5.16절 2번과 10절 U14에 더해야 합니다.
3. **`smb.provider.sync`.** q6 4.1절은 실험으로 분류하지만, POS 모듈(`pos_sales.py:248`)과 경보 기록(`operations.py:366`)이 쓰므로 코어에 남깁니다.
4. **코어 시험의 합성 고정 자료.** 설계 5.16절은 코어 시험 254개가 `sales.settlement`와 합성 POS를 쓴다는 사실(`test_pack_runtime.py:21,44-54`)과 phase 4, 5 점검이 정산 묶음을 쓴다는 사실을 다루지 않습니다. 5.16절 2번과 8절에 더해야 합니다.
5. **시험 파일 수.** 설계 5.3절의 '접근 시험 57개 파일'과 달리, 이번 집계는 시험 파일 54개, 그룹 xml id를 쓰는 파일 35개입니다.
6. **기존 사용자 이전.** 설계 5.3절 6번의 '지금 그룹을 그대로 재현하는 지정'은 `group_smb_user`만 가진 사용자에게는 만들 수 없으므로, 지정하지 않고 보고합니다.
7. **'그룹이 같다'의 기준.** 맞추기는 표시 그룹을 더하므로 5.3절 6번의 '바뀌는 것이 없고'는 `all_group_ids`에서 표시 그룹을 뺀 집합의 뜻으로 읽어야 합니다.
8. **R13의 그룹.** 설계에 없는 `group_smb_role_admin`을 둡니다(q8 4.1절). 표시 그룹에 접근 행을 두지 않는 5.3절 1번을 지키기 위함입니다.
9. **P2의 '오늘'과 '대화'.** 오늘 화면은 P3, 대화는 P5이지만, P2의 완료 기준(메뉴 7개가 보임)에는 동작이 필요하므로 할 일 목록과 Discuss로 시작합니다.
10. **메뉴가 업무 기능으로 줄어드는 시점.** 5.14절 1번대로 1단계 메뉴에 기존 그룹을 함께 두면, 모든 업무 기능이 `group_smb_user`를 주므로 P2에서는 보이는 메뉴가 줄지 않습니다. 메뉴를 줄이는 일은 기존 그룹을 빼는 P7의 일이며, 6절 P2의 '메뉴를 사람의 일 기준으로 바꿉니다'는 '일 기준으로 다시 묶는다'는 뜻입니다.
11. **작은 차이.** 5.16절 1번의 '묶음 파일 19개와 controller 6개'는 합계 25개로 같지만, 이번 집계는 비시험 파일 25개 가운데 `ControlController`를 상속하는 controller 6개입니다. q6가 적은 `delivery-runbook.md:237`은 236번 줄입니다.
