# 구현 계획: P8a 묶음 자기 선언

**상태**: 초안 (승인 전)
**시작일**: 시작 전
**최종 수정일**: 2026-11-20
**상위 문서**: [구현 설계](../design/b2b-custom-package/implementation-design-20261120.md) 6절 P8a, [보강 계획 목록](PLAN_reinforce-index.md)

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

지금 기능 묶음의 정보는 묶음 모듈 안에 있지 않고, 3개 코드 묶음(control plane `saas/`, Odoo 모듈 `custom_addons/`, 런타임 `dev/smb_os/`)에 나뉘어 고정 목록으로 적혀 있습니다. 따라서 인수 점검, 설치 단계, 상시 service, 준비 단계를 가진 묶음 1개를 더하려면 아래 표의 파일 16개(`composition.py`는 2곳)를 고쳐야 합니다(근거 q6 2.7절의 목록을 이번에 코드에서 다시 확인함, 설계 문서 3절과 5.17절의 '파일 15개 이상'). 묶음 이름과 역할 이름을 domain 상수로 두면 `saas/domain/replenishment.py:11-12` 같은 파일이 1개 더 늘어납니다.

| 코드 묶음 | 고쳐야 하는 곳 | 고치는 내용 |
|---|---|---|
| control plane | `saas/config/bundles.json:1-51` | 묶음 객체 1개 |
| control plane | `saas/config/tool_packs.json:1-31` | 모듈의 도구 묶음 파일을 손으로 복사함(같음 검사 `saas/tests/integration/test_real_plans.py:100-122`) |
| control plane | `saas/domain/package.py:29`, `:32-34`, `:37` | `SETUP_STEPS`, `ACCEPTANCE_CHECKS`, `CROSS_CHECKS` 상수 |
| control plane | `saas/domain/acceptance.py:21`, `:28-29`, `:56-73`, `:251-264` | 역할 상수 import, `ROLE_OF_CHECK`, `StoreFacts`의 이름 있는 항목, 판정표 `_STORE_CHECKS` |
| control plane | `saas/infrastructure/odoo_shell_admin.py:65-67` | 사실 이름 목록을 다시 적음 |
| control plane | `saas/infrastructure/odoo_scripts/acceptance_facts.py:25-33`, `:53-66`, `:83-106`, `:109` | 묶음 2개의 모델 이름과 사실 읽기, 설치 단계 확인 함수 |
| control plane | `saas/infrastructure/odoo_scripts/run_setup.py:6-31` | 설치 단계 실행 함수와 `STEPS` 표 |
| control plane | 새 `*_assignments.py`(예: `saas/application/monitor_assignments.py:13-25`) | 묶음별 service 배정 use case |
| control plane | `saas/infrastructure/composition.py:453-458`, `saas/infrastructure/cli.py:389-392` | 배정 use case 연결과 명령 |
| control plane | `saas/config/service_roles.json:7-8` | service 역할과 필요한 모듈 |
| control plane | `saas/infrastructure/composition.py:122` | `upgrade-cell`의 기본 모듈 목록(`agentic_smb_pos_sales`가 빠져 있음) |
| Odoo 모듈 | `custom_addons/agentic_smb/workflow_contract.py:27` | 준비 단계 이름 `PREPARATIONS` |
| Odoo 모듈 | `custom_addons/agentic_smb/models/pack_schedule.py:68` | 준비 단계의 화면 이름표 |
| 런타임 | `dev/smb_os/schedule_service.py:225-228` | 준비 단계의 수집기 연결 |
| 런타임 | `dev/smb_os/docker/run_tests.py:18-20`, `dev/smb_os/Test-Docker.ps1:3` | Docker 시험의 허용 모듈 목록 |

이 구조에는 3가지 문제가 있습니다. 첫째, 같은 사실이 여러 곳에 복사되어 시험으로만 맞춰집니다. 예를 들어 사실 이름은 `acceptance.py:64-73`, `odoo_shell_admin.py:66-67`, `acceptance_facts.py:99-105`에 3번 적혀 있고, 도구 묶음 정보는 모듈 파일과 `tool_packs.json`에 2번 적혀 있습니다(진단 문서 M5, I4). 둘째, 코어가 묶음을 알고 있습니다. 코어의 `workflow_contract.py:27`과 `pack_schedule.py:68`은 POS 준비 단계 이름 `pos_sales_day`를 고정으로 가집니다. 셋째, `upgrade-cell`의 기본 모듈 목록이 코드에 적혀 있어, 이미 POS 모듈이 빠진 상태입니다(`composition.py:122`, `cli.py:387`).

반면 모듈 안의 JSON 선언을 Odoo 없는 계약 파일이 읽는 방식은 이미 3곳에서 동작합니다. 도구 묶음(`tool_pack_contract.py:1-10`, `:337-339`), 납품 workflow(`workflow_contract.py:160-162`), 공급자(`saas/infrastructure/provider_catalog_json.py:13-27`)입니다. 따라서 이 계획은 같은 방식을 묶음 선언에 적용합니다(설계 5.17절, E16).

### 1.2 목표

- 모듈 묶음은 `<모듈>/bundles/<묶음>.json` 1개로 자기를 선언합니다. 선언은 버전, 코어 API 버전, 모듈, 필요한 묶음, 도구 묶음, 연결, workflow, 설치 단계, service 역할, 상시 service, 사실, 인수 점검(닫힌 규칙 종류 `at_least`, `at_most`, `role_member`, `manager_present`, `both_or_neither`), 교차 점검, 화면 조각, 결정 원본을 적습니다(5.17절 1번).
- Odoo 쪽에서는 모듈이 사실 제공 함수, 설치 단계, 준비 단계를 등록합니다. `acceptance_facts.py`와 `run_setup.py`는 등록부를 부르는 일반 script가 되고, 읽지 못한 사실은 지금처럼 통과하지 못합니다(5.17절 2번).
- 판매 목록 `saas/config/bundles.json`은 판매하는 묶음의 목록으로 남고, 모듈 묶음은 `{"id": ..., "declared_by": "<모듈>"}` 1줄로 가리킵니다. 목록에 없는 선언(실험 모듈의 선언 포함)은 판매되지 않습니다(5.17절 3번).
- `saas/config/tool_packs.json`은 모듈의 도구 묶음 파일에서 만들어 내고, 같음 검사 시험이 만든 결과와 저장된 파일이 같은지 확인합니다(5.17절 3번, 진단 문서 I4).
- 이전은 '선언을 기존 상수 옆에 둠, 비교 시험 통과, 읽는 쪽 바꿈, 상수 삭제' 순서로 하고, 점검 이름은 하나도 바꾸지 않습니다(5.17절 4번, `acceptance.py:43-45`).
- 선언의 `widgets`와 `decision_sources`를 DB마다 설치된 모듈로 걸러 등록하고, 역할 템플릿은 등록된 조각만 고를 수 있게 합니다(5.17절 5번).
- `upgrade-cell`의 기본 모듈 목록은 코드에 적지 않고, 묶음 선언의 `modules`와 그 DB에 설치된 모듈에서 계산합니다. 같은 계산을 P8b의 업그레이드 계획 명령이 씁니다(5.17절 6번, 5.19절 3번).

### 1.3 범위 밖

- 업그레이드 계획 명령 `upgrade-plan`, 모듈 버전 규칙, 묶음 버전을 고객별로 기록하는 일(`DeliverySnapshot`)은 P8b가 합니다. 이 계획은 선언의 `version`을 읽어 `BundleSpec`에 두고, 모듈 목록 계산 함수를 domain에 둘 뿐입니다.
- 진단 양식의 묶음 제안(`suggest_bundles`가 선언의 `covers`를 읽음)과 납품 화면은 P1(진단 양식)과 P8c가 합니다. 이 계획은 선언에 `covers` 항목을 두고 읽을 수 있게만 합니다.
- 화면 조각 등록 구조의 계약(P2)과 첫 조각 4개(P3), 결정 원본 계약과 원본 5개(P1)는 다른 계획이 만듭니다. 이 계획은 그 결과를 선언 파일에 옮겨 적고, 선언과 등록이 같은지 검사합니다.
- 새 기반 묶음(`money.books`, `work.attendance` 등)과 회사 단위 인수 점검은 P6가 합니다(5.15절). 회사 단위 점검에 새 규칙 종류가 필요하면 P6가 control plane 코드에 규칙 종류를 더합니다(5.17절 1번 '새 규칙 종류가 필요할 때만 control plane 코드가 바뀝니다').
- 런타임의 준비 단계 수집기(`dev/smb_os/schedule_service.py:225-228`)는 새 동작 코드이므로 이 계획에서 등록 구조로 바꾸지 않습니다. 이 계획은 코어에 적힌 준비 단계 이름(`workflow_contract.py:27`, `pack_schedule.py:68`)만 없앱니다. 따라서 새 수집기가 필요한 묶음은 그 수집기 코드를 런타임에 더해야 합니다(판단).
- Docker 실행기의 고정 모듈 목록(`run_tests.py:18-20`, `Test-Docker.ps1:3`)은 P0의 CI 작업(5.19절 1번)이 '제품 모듈 폴더의 임의 부분 집합'으로 바꿉니다. P0에서 바뀌지 않았을 때만 이 계획의 5단계에서 바꿉니다(4.2절).
- 묶음 자동 발견(addons 경로의 모든 선언을 판매 목록으로 받기)은 하지 않습니다. 실험 모듈의 선언이 판매되는 것을 막기 위해서입니다(5.17절 3번).

### 1.4 성공 기준

- [ ] 예시 묶음 1개(시험 안의 임시 모듈 폴더 `demo_notes`와 선언 `demo.notes`)를 선언 파일 1개와 판매 목록 1줄로 더했을 때, 패키지 초안, 패키지 검사, 인수 점검 항목과 판정, service 배정, 업그레이드 모듈 계산이 모두 그 묶음을 반영함. 이때 `saas/`, `custom_addons/agentic_smb/`, `dev/smb_os/`의 코드 파일은 바뀌지 않음(시험이 임시 폴더만 씀).
- [ ] 비교 시험이 실제 판매 목록(묶음 6개, 교차 점검 3개)에서 선언으로 만든 인수 점검 항목(owner, check, subject, expects, 순서)과 판정(verdict, detail)이 기존 상수로 만든 것과 같음을 확인한 뒤에만 상수(`SETUP_STEPS`, `ACCEPTANCE_CHECKS`, `CROSS_CHECKS`, `ROLE_OF_CHECK`, `_STORE_CHECKS`, `StoreFacts`의 이름 있는 항목 8개)를 삭제함.
- [ ] 점검 이름과 owner 이름이 바뀌지 않음: 저장된 인수 점검 기록(`AcceptanceRecord.from_dict`, `acceptance.py:121-125`)을 읽어 새 판정과 같은 key로 비교하는 시험이 통과함.
- [ ] 일반 script `acceptance_facts.py`가 같은 가짜 env에서 기존 script와 같은 `stores`, `setup`, `tool_packs`를 돌려줌(`saas/tests/unit/test_acceptance_facts_script.py`의 기존 11개 시험 통과). 사실 제공 함수 1개가 실패하면 그 함수의 사실만 `None`(읽지 못함)이 됨.
- [ ] `saas/config/tool_packs.json`을 만드는 명령의 출력이 저장된 파일과 바이트 단위로 같고, 같음 검사 시험이 이를 확인함. 모듈 파일만 바꾸고 생성하지 않으면 시험이 실패함.
- [ ] `declared_by`가 `agentic_smb_lab`이거나 선언의 `modules`에 `agentic_smb_lab`이 있으면 판매 목록을 읽을 때 거절됨(P2의 거절 규칙과 같은 오류). 판매 목록에 없는 선언 파일은 addons 경로에 있어도 판매 목록에 들어오지 않음.
- [ ] `upgrade-cell`을 `--module` 없이 실행하면, DB마다 '선언된 모듈 가운데 그 DB에 설치된 것'과 그 고객의 맞춤 모듈을 갱신함. `ControlPlaneSettings.upgrade_modules` 상수가 삭제됨.
- [ ] 화면 조각과 결정 원본은 선언에 적힌 것과 모듈이 등록한 것이 같아야 하며, 다르면 Odoo 모듈 시험이 실패함. 설치되지 않은 모듈의 조각은 그 DB에서 고를 수 없음(거절 시험 포함).
- [ ] saas 구조 시험(`saas/tests/unit/test_architecture.py`) 통과, 새 domain 파일이 표준 라이브러리와 `saas.domain`만 import함, `bundle_contract.py`가 Odoo를 import하지 않음.
- [ ] 전체 회귀: Odoo 1042개 이상(Windows와 Docker), `dev/smb_os` 846개 이상, `saas` 1400개 이상이 실패 0건, 오류 0건. 기준 수는 P2가 끝난 뒤의 수로 다시 정함(4.2절).
- [ ] e2e: `stage1/e2e_package.py`, `stage4/e2e_connector.py`(모델 호출 없음)와 `stage8/e2e_replenishment.py`(실제 모델, 사용자 확인 뒤)가 통과함.

## 2. 조사한 사실 (2026-11-20)

기준 코드는 커밋 `de8cd22e`입니다. 아래는 이번에 코드에서 직접 확인한 것만 적었습니다. P0~P2가 끝나면 줄 번호가 바뀔 수 있으므로, 시작 전에 4.2절의 항목을 다시 확인합니다.

| 항목 | 사실(`경로:줄`) |
|---|---|
| 판매 목록 | 묶음 6개(`platform.core` 필수, `sales.orders`, `inventory.stock`, `purchase.orders`, `pos.toss_sales`, `inventory.replenishment`)와 교차 점검 3개가 있습니다(`saas/config/bundles.json:3-50`). 이 가운데 `sales.orders`, `inventory.stock`, `purchase.orders`는 Odoo 표준 모듈만 가지므로, 선언할 이 제품의 모듈이 없습니다(`bundles.json:10-25`). |
| 판매 목록 읽기 | 모르는 key는 오류입니다(`saas/infrastructure/bundle_catalog_json.py:9-11`, `:45-46`). 교차 점검은 `{"check", "bundles"}` 2개 key만 받습니다(`:11`, `:39-41`). |
| 묶음 검사 | `BundleSpec`은 `setup`을 `SETUP_STEPS`로, `checks`를 `ACCEPTANCE_CHECKS`로 검사하고(`saas/domain/package.py:77-88`), `CrossCheck`는 `CROSS_CHECKS`로 검사합니다(`:98-104`). 묶음에는 버전 항목이 없습니다(`:56-67`). |
| 패키지 해시 | 패키지 해시는 `PackageSpec.as_record()`로 계산하므로 묶음의 내용은 해시에 들어가지 않습니다(`package.py:178-181`). 패키지 검사는 필수 묶음의 포함과 `requires`만 봅니다(`:276-288`). |
| 설치 단계 순서 | 설치 단계는 묶음 순서가 아니라 `SETUP_STEPS`의 순서로 실행됩니다(`package.py:298`, `:303`). 판매 목록 순서대로 읽으면 `inventory.stock`의 `warehouse`가 `pos.toss_sales`의 `company_currency_krw`보다 먼저 나오므로(`bundles.json:19`, `:34`), 묶음 순서만으로는 지금 순서를 다시 만들 수 없습니다. |
| 점검 항목 순서 | 묶음의 선언 점검은 묶음에 적힌 순서가 아니라 `ACCEPTANCE_CHECKS`의 순서로 나옵니다(`saas/domain/acceptance.py:150-152`). 교차 점검은 `CROSS_CHECKS`의 순서로 나오고, owner는 판매 목록 순서로 이은 묶음 이름입니다(`:169-173`). 시험이 이 순서를 고정합니다(`saas/tests/unit/domain/test_acceptance.py:72`). |
| 점검 key | 저장된 결과는 `owner:check[:subject]` key로 비교합니다(`acceptance.py:43-45`). 기록은 `from_dict`로 다시 읽습니다(`:121-125`). |
| 판정 | 역할 점검 3개는 `ROLE_OF_CHECK`로(`acceptance.py:28-29`, `:280-285`), 매장 점검 10개는 `_STORE_CHECKS`로 판정합니다(`:251-264`, `:286-288`). `store_ready`는 매장 관리자 수가 1 이상인지(`:252`), `pos_replenishment_same_store`는 연결 수와 환경 수가 둘 다 0이거나 둘 다 0보다 큰지(`:227-232`) 판정합니다. 모르는 점검은 `unknown`입니다(`:294`). |
| 사실의 형태 | `StoreFacts`는 이름 있는 항목 8개(`connections`부터 `pos_product_faults`까지)를 가지며, 값이 `None`이면 읽지 못한 것입니다(`acceptance.py:56-73`). 같은 이름이 `odoo_shell_admin.py:65-67`과 `acceptance_facts.py:92-105`에 다시 적혀 있습니다. |
| 사실 script | 모든 부분을 savepoint 안에서 따로 읽고, 실패하면 `None`으로 보고합니다(`saas/infrastructure/odoo_scripts/acceptance_facts.py:11-17`). 재고 보충 사실 2개는 모듈이 직접 계산하고(`acceptance_facts.py:83-84`, `custom_addons/agentic_smb_replenishment/models/replenishment.py:190-193`), POS 연결 사실 2개는 POS 대응 모델과 재고 보충 환경을 함께 읽습니다(`acceptance_facts.py:53-66`, `:85`). 이 script는 묶음 요청과 관계없이 모든 사실을 읽습니다(`:118-120`). |
| 사실 script 시험 | 가짜 `env`로 script를 실제로 실행하는 시험 11개가 있습니다(`saas/tests/unit/test_acceptance_facts_script.py:1-4`, `:152-251`). |
| 설치 단계 script | 실행 함수 2개와 `STEPS` 표가 있고, 모르는 단계면 아무것도 하지 않고 오류를 냅니다(`saas/infrastructure/odoo_scripts/run_setup.py:6-35`). 확인 함수는 사실 script에 따로 있습니다(`acceptance_facts.py:25-33`, `:109-117`). |
| 사실 읽기 요청 | `RunAcceptance`는 설치 단계, workflow, 공급자만 넘깁니다(`saas/application/run_acceptance.py:52`). |
| service 배정 | 실행 예약 배정은 workflow가 있는 패키지, 감시 배정은 `inventory.replenishment` 묶음이 있는 패키지를 고릅니다(`saas/application/schedule_assignments.py:14-28`, `saas/application/monitor_assignments.py:15-25`). 런타임은 이 use case를 같은 process에서 부릅니다(`dev/smb_os/schedule_service.py:275`, `dev/smb_os/monitor_service.py:67`). |
| service 역할 | 역할 5개 가운데 `replenishment_worker`만 필요한 모듈을 적습니다(`saas/config/service_roles.json:3-8`). 역할은 설치된 모듈로 고릅니다(`saas/application/tenant_support.py:71`, `provision_tenant.py:139`, `change_package.py:148`). |
| 도구 묶음 복사본 | `saas/config/tool_packs.json`은 4개 묶음의 `pack_id`, `requires_modules`, `always_on`만 가집니다(`tool_packs.json:2-30`). 모듈 파일은 4개입니다(`custom_addons/agentic_smb/tool_packs/core.synthetic.json`, `sales.settlement.json`, `custom_addons/agentic_smb_pos_sales/tool_packs/pos.sales.json`, `custom_addons/agentic_smb_replenishment/tool_packs/inventory.replenishment.json`). 같음 검사는 모듈 파일을 읽어 세 값을 비교합니다(`saas/tests/integration/test_real_plans.py:100-122`). |
| 모듈 JSON 읽기 방식 | 공급자는 control plane이 `*/providers/*.json`을 직접 읽습니다(`saas/infrastructure/provider_catalog_json.py:19-27`). 읽는 폴더는 설정 `provider_addon_dirs`(기본 `custom_addons`)입니다(`saas/infrastructure/composition.py:99`, `:232-234`). |
| Odoo 쪽 등록 | 도구 묶음 등록부는 process 전체에서 1개이고, DB마다 설치된 모듈로 거릅니다(`custom_addons/agentic_smb/tool_pack_contract.py:7-9`, `:319-334`). 모듈은 `models/__init__.py`에서 등록합니다(`custom_addons/agentic_smb_pos_sales/models/__init__.py:1-5`, `custom_addons/agentic_smb_replenishment/models/__init__.py:1-3`). 순수 계약 시험은 `sys.path`에 모듈 폴더를 넣어 import합니다(`dev/smb_os/test_tool_pack_contract.py:10-13`). |
| 준비 단계 | 코어가 `PREPARATIONS = ('pos_sales_day',)`와 화면 이름표를 가집니다(`custom_addons/agentic_smb/workflow_contract.py:25-27`, `custom_addons/agentic_smb/models/pack_schedule.py:68`). |
| 업그레이드 모듈 | 기본 목록은 `('agentic_smb', 'agentic_smb_replenishment')`이고 `--module`이 없을 때 씁니다(`composition.py:122`, `saas/infrastructure/cli.py:233`, `:387`). 패키지 고객에게는 맞춤 모듈을 더합니다(`saas/application/upgrade_cell.py:87-95`). 요청의 모듈 목록이 비면 오류입니다(`saas/application/dtos.py:332-334`). |
| 업그레이드 전 상태 | 템플릿과 고객 DB 모두 갱신 직전에 지문을 읽고(`upgrade_cell.py:142-144`, `:163-168`), 지문은 설치된 모듈 목록을 가집니다(`saas/infrastructure/postgres_tenant_database.py:199-200`). |
| 구조 시험 | 구조 시험은 각 층의 바로 아래 파일만 봅니다(`saas/tests/unit/test_architecture.py:26`, `:58`, `:65-66`). |
| 상수를 쓰는 시험 | `SETUP_STEPS`, `ACCEPTANCE_CHECKS`, `CROSS_CHECKS`를 고정하거나 쓰는 시험이 5개 파일에 있습니다(`saas/tests/unit/domain/test_package.py:9`, `:61`, `:64`, `:328-329`, `saas/tests/unit/domain/test_acceptance.py:11`, `:444-477`, `saas/tests/unit/test_bundle_catalog_json.py:11`, `:175`, `:234`, `saas/tests/unit/application/test_run_acceptance.py:12`, `:305`, `:314`, `saas/tests/unit/test_odoo_shell_admin_unit.py:15`, `:147`). |
| 묶음 목록 명령 | `bundles` 명령의 `BundleView.checks`는 점검 이름의 tuple입니다(`saas/application/dtos.py:379-389`, `saas/application/draft_package.py:28-31`). |
| 아직 없는 것 | `custom_addons/agentic_smb/api/`, `decision_card_contract.py`, 화면 조각 계약, `agentic_smb_lab`, `*/bundles/` 폴더는 아직 없습니다. 각각 P2, P1, P2, P2, 이 계획이 만듭니다. |
| 지키는 시험의 수 | `test_package.py` 53개, `test_acceptance.py` 59개, `test_bundle_catalog_json.py` 28개, `test_acceptance_facts_script.py` 11개, `test_upgrade_cell.py` 42개, `test_schedule_assignments.py` 10개, `test_monitor_assignments.py` 9개, `test_odoo_shell_admin_unit.py` 41개, `test_real_plans.py` 15개, `dev/smb_os/test_tool_pack_contract.py` 53개, `dev/smb_os/test_workflow_contract.py` 18개(`def test_`의 수). |

## 3. 설계 결정 (Clean Architecture 대응)

### 3.1 계층 대응

이 계획은 Odoo 쪽과 control plane 쪽에 같은 선언 파일을 읽는 부분을 각각 둡니다. control plane은 이미 domain, application, infrastructure로 나뉘어 있고 구조 시험이 있으므로(`saas/tests/unit/test_architecture.py:9-12`), 새 부분도 같은 층에 넣습니다.

| 계층 | 구성 요소 | 책임 |
|---|---|---|
| Domain (Odoo 쪽) | `custom_addons/agentic_smb/bundle_contract.py`(신규, Odoo import 없음) | 선언 파일의 형태 검사, 등록부(사실 제공 함수, 설치 단계, 준비 단계, 화면 조각, 결정 원본), DB마다 설치된 모듈로 거르는 규칙. `dev/smb_os`의 순수 시험이 Odoo 없이 검사합니다. |
| Domain (control plane) | `saas/domain/bundle_declaration.py`(신규), `saas/domain/package.py`(변경), `saas/domain/acceptance.py`(변경), `saas/domain/upgrade.py`(변경) | 선언 기록을 `BundleSpec`으로 바꾸는 검사, 점검 명세 `CheckSpec`과 `CrossCheckSpec`, 닫힌 규칙 종류 5개의 판정 함수 `RULES`, service 명세, 업그레이드 모듈 계산 `modules_to_update`. 표준 라이브러리와 `saas.domain`만 import합니다. |
| Application (Odoo 쪽) | P2의 공개 API `custom_addons/agentic_smb/api/registries.py`의 등록 함수(`register_module_bundle` 등) | 모듈이 자기 선언과 제공 함수를 등록하는 유일한 경로입니다. 다른 모듈은 이 API만 import합니다(P2의 import 감시 시험). |
| Application (control plane) | `saas/application/service_assignments.py`(신규), `schedule_assignments.py`와 `monitor_assignments.py`(얇은 wrapper로 변경), `upgrade_cell.py`(변경), `run_acceptance.py`(변경) | 선언된 service로 배정을 계산하고, 갱신 직전의 설치 모듈로 갱신할 모듈을 계산합니다. port만 씁니다. |
| Interface Adapters (Odoo 쪽) | `custom_addons/agentic_smb/bundle_facts.py`, `custom_addons/agentic_smb/bundle_setup.py`, `custom_addons/agentic_smb_pos_sales/bundle_facts.py`, `custom_addons/agentic_smb_replenishment/bundle_facts.py`(모두 신규, Odoo import 없음, `env`를 인자로 받음), 각 모듈의 `models/__init__.py` | 사실을 읽고 설치 단계를 실행하는 함수입니다. 업무 규칙(판정)을 두지 않고 개수만 돌려줍니다. |
| Interface Adapters (control plane) | `saas/infrastructure/addon_bundle_declarations.py`(신규), `bundle_catalog_json.py`(변경), `odoo_shell_admin.py`(변경), `odoo_scripts/acceptance_facts.py`와 `odoo_scripts/run_setup.py`(일반 script로 변경), `tool_pack_catalog_json.py`(생성 함수 추가), `service_roles_json.py`(변경), `cli.py`와 `composition.py`(연결) | 파일과 Odoo shell의 자료를 domain 형태로 바꿉니다. 연결은 composition root에서만 합니다. |
| Frameworks & Drivers | Odoo ORM과 `odoo-bin shell`, 모듈 폴더의 JSON 파일, PostgreSQL(control DB) | 바꾸지 않습니다. |

### 3.2 주요 결정

| 결정 | 이유 | 감수하는 점 |
|---|---|---|
| D1. 선언 파일은 `<모듈>/bundles/<bundle_id>.json`이고, 파일 이름과 `bundle_id`가 같아야 합니다. `schema_version: 1`로 시작합니다(E16, 5.17절 1번). | 도구 묶음과 공급자가 같은 규칙으로 동작하고 있습니다(`provider_catalog_json.py:35-36`). | 묶음 이름을 바꾸려면 파일 이름도 바꿔야 합니다. |
| D2. 같은 파일을 읽는 parser를 2개 둡니다. Odoo 쪽은 `bundle_contract.py`, control plane 쪽은 domain의 `bundle_declaration.py`입니다. 거절 견본 파일을 `saas/tests/fixtures/bundle_declarations/`(신규) 1곳에 두고 두 parser의 시험이 함께 읽습니다(판단). | control plane domain은 표준 라이브러리와 `saas.domain`만 import할 수 있고(`test_architecture.py:9-12`), 공급자도 domain이 모듈 파일을 직접 해석합니다(`ConnectorProvider.from_entry`, `provider_catalog_json.py:32`). | 같은 형태 검사가 2벌입니다. 실제 선언 파일과 거절 견본을 두 parser에 넣는 시험으로 어긋남을 막습니다. |
| D3. 두 parser는 모두 전체 key 목록을 알고 모르는 key를 거절하며, 자기 쪽에 필요한 부분만 해석합니다. 공통 key는 `schema_version`, `bundle_id`, `title`입니다. control plane은 `version`, `modules`, `requires`, `tool_packs`, `connectors`, `workflows`, `setup`, `provides_setup`, `service_roles`, `services`, `facts`, `checks`, `cross_checks`, `covers`를, Odoo 쪽은 `core_api`, `modules`, `facts`, `provides_setup`, `preparations`, `widgets`, `decision_sources`를 해석합니다. | 판매 목록 읽기와 같은 규칙입니다(`bundle_catalog_json.py:22-23`). 철자가 틀린 key가 조용히 무시되지 않습니다. | 새 key를 더할 때 두 parser를 함께 고쳐야 합니다. |
| D4. 점검의 규칙 종류는 `at_least`, `at_most`, `role_member`, `manager_present`, `both_or_neither` 5개로 닫습니다. 점검마다 `lacking` 문장을 선언에 적고, 문장은 지금 `_STORE_CHECKS`의 문장과 같게 옮깁니다(5.17절 1번). 자동 점검(`modules_installed`, `tool_packs_enabled`, `setup_done`, workflow 점검 3개, `live_connection_registered`)은 바꾸지 않습니다. | 지금 판정 13개가 5가지 모양으로 나뉩니다(`acceptance.py:219-264`). 문장이 같아야 저장된 결과와 화면의 설명이 그대로입니다. | 새 모양의 점검(예: 회사 단위 점검, P6)은 control plane 코드에 규칙 종류를 더해야 합니다. |
| D5. 점검 순서는 선언에 적힌 순서입니다. 이전할 때 선언 파일을 지금 `ACCEPTANCE_CHECKS` 순서로 적어 결과를 같게 합니다. 교차 점검은 판매 목록에서 뒤에 오는 묶음의 선언에 `with`로 적고, 순서는 그 묶음의 판매 목록 순서와 선언 안의 순서입니다. owner 규칙(판매 목록 순서로 이은 이름, `acceptance.py:172-173`)은 바꾸지 않습니다. | 지금 순서가 상수에서 나오므로(`acceptance.py:150-152`, `:169`), 상수를 지우면 순서의 기준이 선언이어야 합니다. 점검 이름과 owner가 같으면 저장된 기록과 key가 같습니다(`acceptance.py:43-45`). | 선언 파일의 점검 순서를 바꾸면 보고서의 순서가 바뀝니다(key는 같음). |
| D6. 점검이 쓰는 사실은 그 묶음, 그 묶음이 `requires`로 닫힌 묶음, `with` 묶음, `platform.core` 가운데 하나의 선언이 `facts`로 제공해야 합니다. 판매 목록을 읽을 때 검사합니다. | 읽을 수 없는 사실을 가리키는 점검은 언제나 `unknown`이 되어 인수 점검이 끝나지 않습니다(근거 q10 5.4절). | 사실 이름이 묶음 사이의 공용 이름이 됩니다(예: 코어의 `connections`). |
| D7. 설치 단계는 단계를 구현하는 모듈의 선언이 `provides_setup`으로 적고, 묶음은 지금처럼 `setup`으로 필요한 단계를 적습니다. 실행 순서는 구현 선언의 판매 목록 순서, 그다음 `provides_setup` 안의 순서입니다. 표준 묶음이 쓰는 `company_currency_krw`, `warehouse`는 코어가 구현합니다. | 묶음 순서만으로는 지금 순서(`company_currency_krw`, `warehouse`)를 다시 만들 수 없습니다(2절 '설치 단계 순서'). 표준 묶음에는 선언할 모듈이 없습니다(`bundles.json:15-20`). | 코어 선언이 표준 묶음의 단계를 대신 가집니다. |
| D8. 사실 제공 함수 1개는 지금 script의 `reading()` 1번과 같은 단위입니다. 함수가 실패하면 그 함수의 사실만 `None`이 됩니다. 함수는 Odoo를 import하지 않는 `<모듈>/bundle_facts.py`에 두고 `env`와 매장을 인자로 받습니다(판단). | 지금 '둘 다 함께 읽지 못함'의 단위가 `reading()`입니다(`acceptance_facts.py:81-85`). Odoo import가 없으면 saas의 가짜 env 시험(`test_acceptance_facts_script.py`)이 같은 함수를 계속 검사할 수 있습니다. | 모듈 파일이 ORM 호출을 하지만 Odoo를 import하지 않는다는 규칙을 시험으로 지켜야 합니다. |
| D9. `StoreFacts`의 이름 있는 항목 8개를 `counts: Mapping[str, int \| None]`로 바꿉니다. 코어가 늘 읽는 `managers`, `members`, `workflows`, `live_connections`는 이름 있는 항목으로 남깁니다. | 8개는 묶음의 사실이고, 4개는 자동 점검과 `manager_present`, `role_member`가 쓰는 코어 사실입니다(`acceptance.py:60-69`). | `odoo_shell_admin._store_facts`(`odoo_shell_admin.py:55-70`)의 해석 규칙이 바뀝니다. |
| D10. 판매 목록의 모듈 묶음 줄은 `{"id", "declared_by"}`와 선택 항목 `required`만 허용합니다. 제목과 내용은 선언에서 읽습니다. 표준 묶음 3개는 지금처럼 판매 목록 안에 적습니다(5.17절 3번). | `required`는 판매 결정이므로 판매 목록에 둡니다. E53에 따라 기존 묶음의 `requires`와 `required`는 이 계획에서 바꾸지 않습니다(`package.py:281-288`). | 참조 줄에서 제목을 바꿀 수 없습니다. |
| D11. 판매 목록은 선언을 자동으로 찾지 않습니다. 참조 줄의 `declared_by`가 `agentic_smb_lab`이면, 그리고 선언의 `modules`에 `agentic_smb_lab`이 있으면 거절합니다. 거절은 P2가 만든 규칙(묶음과 요금제가 lab을 이름으로 가지면 거절, 5.16절 2번)과 같은 오류를 씁니다. | 자동 발견은 addons 경로의 모든 선언을 판매하게 됩니다(근거 q6 4.2절 'Catalog'). | 새 묶음마다 판매 목록 1줄이 필요합니다. 이 1줄이 완료 기준의 '판매 목록 1줄'입니다. |
| D12. service 역할과 상시 service를 선언에 적습니다. 코어 역할 4개(`control_worker`, `effect_executor`, `operations_worker`, `release_executor`)는 `saas/config/service_roles.json`에 남깁니다. 일반 use case `ListServiceAssignments`가 배정을 계산하고, 기존 `schedule_assignments`, `monitor_assignments`와 명령 2개는 얇은 wrapper로 남깁니다. | 진단 문서 I12가 '상시 서비스 배정'을 선언으로 옮기라고 합니다(`diagnosis-20261120.md:180`). wrapper를 남기면 런타임(`schedule_service.py:275`, `monitor_service.py:67`)을 고치지 않습니다. 런타임은 P2가 `smb_runtime/`으로 옮기므로 같은 파일을 고치지 않는 것이 안전합니다. | 새 workload의 service 자체(런타임 process)는 코드가 필요합니다. |
| D13. 준비 단계는 선언의 `preparations`(이름, 화면 이름표)를 모듈이 등록하고, 코어 상수 `PREPARATIONS`와 이름표를 지웁니다. 모듈은 workflow보다 묶음 선언을 먼저 등록합니다. 일정 저장 때의 검사(`pack_schedule.py:169`)는 그 DB에 설치된 모듈의 준비 단계만 받습니다(판단). | workflow 파일은 불러올 때 준비 단계 이름을 검사합니다(`workflow_contract.py:58`). 설치되지 않은 모듈의 준비 단계로 일정을 만들 이유가 없습니다. | POS가 없는 DB에서 `pos_sales_day` 일정 저장이 지금보다 엄격하게 거절됩니다(오류 코드는 같은 `schedule_rule_invalid`로 둠). |
| D14. 화면 조각과 결정 원본은 선언에 적힌 목록과 모듈이 등록한 목록이 같아야 하고, 등록부는 DB마다 설치된 모듈로 거릅니다. 역할 템플릿이 조각을 고를 때 서비스 함수가 이 거른 목록으로 검사합니다(5.17절 5번). | 도구 묶음과 같은 방식입니다(`tool_pack_contract.py:319-331`). process 1개가 여러 DB를 처리하므로 거르기가 필요합니다(근거 q6 R5). | 조각을 더할 때 선언과 등록을 함께 고쳐야 합니다(시험이 확인함). |
| D15. Odoo 쪽은 선언의 `core_api`가 P2의 `API_VERSION`과 다르면 등록을 거절합니다. control plane은 값을 읽어 두기만 합니다. 묶음 `version`은 정수이고, 표준 묶음은 1로 봅니다. 패키지 해시에는 들어가지 않습니다(`package.py:178-181`). 고객별 기록은 P8b가 합니다. | 코어 API를 바꾼 뒤 예전 묶음 모듈이 조용히 동작하는 것을 막습니다. 패키지 해시가 바뀌지 않아야 저장된 revision이 유효합니다. | 잘못된 선언은 모듈 import 오류가 됩니다(도구 묶음 파일과 같은 동작). |
| D16. `upgrade-cell`은 `--module`이 있으면 지금처럼 그 목록과 맞춤 모듈을 갱신합니다. `--module`이 없으면 '판매 목록이 가리키는 선언의 `modules`' 가운데 '갱신 직전 지문의 설치 모듈'에 있는 것을 판매 목록 순서로, 그리고 맞춤 모듈을 갱신합니다. 계산 함수 `modules_to_update`는 domain에 두고 P8b의 `upgrade-plan`이 같은 함수를 씁니다(5.17절 6번, 5.19절 3번). | 템플릿과 고객 DB 모두 갱신 직전에 설치 모듈을 읽으므로(`upgrade_cell.py:142-144`, `:163-168`, `postgres_tenant_database.py:199-200`), 묶음을 뺐지만 모듈이 잠긴 채 남은 고객(`saas/application/change_package.py:1-4`)도 설치된 모듈을 빠짐없이 갱신합니다. | 설치 모듈은 늘 갱신하므로, 전에는 빠졌던 `agentic_smb_pos_sales`가 갱신 대상에 들어갑니다. 'website' DB의 `-u` 실패 위험은 지금과 같습니다(7절). |
| D17. `saas/config/tool_packs.json`은 생성 함수가 모듈의 `*/tool_packs/*.json`에서 만들고, 명령 `tool-packs-render [--check]`로 쓰거나 비교합니다. 출력은 `pack_id` 순서와 지금 파일의 형식(2칸 들여쓰기, key 순서 `pack_id`, `requires_modules`, `always_on`)을 따릅니다. 같음 검사 시험은 생성 결과와 저장 파일이 바이트 단위로 같은지 봅니다(5.17절 3번). | 지금 파일이 이미 `pack_id` 순서와 같은 형식입니다(`tool_packs.json:1-31`). 손으로 맞추는 복사를 없앱니다(진단 문서 I4). | 모듈 파일을 바꾼 사람이 명령을 1번 실행해야 합니다. 시험이 잊은 경우를 잡습니다. |
| D18. control plane이 선언을 읽는 폴더는 공급자와 같은 설정 `provider_addon_dirs`입니다(`composition.py:99`, 판단). | 모듈이 함께 내보내는 JSON을 읽는 방식이 이미 1개 있습니다. | 전용 셀이 다른 모듈 폴더를 쓰는 경우의 동작은 확인하지 않았습니다(11절). |

## 4. 의존성

### 4.1 시작 전 확인

- [ ] P2(코어 정리와 역할 기반)가 완료되었습니다. 특히 다음을 확인합니다. 공개 API `custom_addons/agentic_smb/api/registries.py`와 `API_VERSION`이 있음, 다른 모듈이 API 밖을 import하면 실패하는 시험이 있음, `agentic_smb_lab`이 있고 control plane이 lab 이름을 가진 묶음과 요금제를 거절함, `core.synthetic.json`의 변경과 `saas/config/tool_packs.json`의 갱신(근거 q6 4.1절 4번), 화면 조각 등록 구조의 계약(5.17절 5번).
- [ ] P1의 결정 원본 계약 `decision_card_contract.py`와 원본 5개의 등록이 완료되었습니다(2단계 작업 2.6의 전제).
- [ ] P3의 화면 조각 4개가 완료되었습니다. 완료되지 않았으면 2단계 작업 2.6의 화면 조각 부분과 시험 2.6의 조각 시험만 P3 완료 뒤로 미루고, 나머지 단계를 진행합니다(결정 원본 부분은 P1 결과로 진행).
- [ ] P0의 CI가 동작합니다. 이 계획의 모든 단계 시험을 CI가 실행합니다.
- [ ] 기준 시험 수를 P2가 끝난 커밋에서 다시 측정하고 9절에 적습니다(Odoo Windows와 Docker, `dev/smb_os`, `saas`).
- [ ] 같은 기간에 진행 중인 다른 계획(P3~P7, P8b)을 확인하고, 7절의 '같은 파일 수정' 대응을 그 계획 담당과 맞춥니다.
- [ ] 이 계획에 필요한 새 사용자 결정은 없습니다. 다만 U14(`sales.settlement`를 Starter에서 뺄지)의 결과가 P2에 반영된 모습(도구 묶음 파일의 위치, `plans.json:6`)을 확인합니다.

### 4.2 선행 계획의 결과에 따라 다시 확인할 것

| 선행 계획 | 이 계획에서 바뀔 수 있는 것 |
|---|---|
| P0 | `korean_language` 설치 단계(E43)가 `SETUP_STEPS`와 `run_setup.py`에 더해졌으면, 코어 선언의 `provides_setup`과 `platform.core`의 `setup`에 같은 순서로 넣습니다. `run_tests.py:18-20`, `Test-Docker.ps1:3`이 이미 바뀌었는지 확인하고, 바뀌었으면 5단계의 해당 작업을 뺍니다. |
| P1 | 플랫폼 계약 파일(I4, 5.4절 1번)이 도구 묶음 정보도 다루게 되었는지 확인합니다. 다루면 4단계의 생성 방식을 그 계약 파일과 맞춥니다. 결정 원본 5개의 이름과 등록 함수 이름을 선언의 `decision_sources`에 그대로 씁니다. 진단 양식이 읽으려는 `covers`의 형태를 확인합니다. |
| P2 | 등록 함수 이름(`register_module_bundle`, `fact_provider`, `setup_step`, `register_preparation`, `widget`, `decision_source`)과 위치, lab 거절 오류의 종류와 위치(`BundleSpec.__post_init__` 또는 판매 목록 읽기), `owner_role` 설치 단계, `platform.core`의 `modules` 변화(`agentic_smb_rules`, `agentic_smb_workspace`, E53 예외), `sales.settlement`와 `core.synthetic`의 위치, `toss_place.json`의 위치, 런타임이 `smb_runtime/`으로 옮겨진 경로, 역할 템플릿 모델과 조각 선택 항목의 이름을 확인합니다. 2절의 줄 번호를 다시 확인합니다. |
| P3 | 첫 조각 4개('결정할 것', '아침 숫자', 'Agent가 한 일', '내 할 일')의 키와 소유 모듈(`agentic_smb_workspace`), 역할 템플릿이 등록된 조각만 고르게 하는 검사가 이미 있는지 확인합니다. 이미 있으면 2단계는 그 검사가 '선언과 같고 설치 모듈로 거른 목록'을 쓰게 바꾸기만 합니다. `agentic_smb_rules`, `agentic_smb_workspace`가 `platform.core`의 모듈에 들어갔는지 확인합니다. |
| P4, P5, P6 | 이 계획보다 먼저 끝나면, 새 모듈(`agentic_smb_data_format`, `agentic_smb_flow`, `agentic_smb_flow_purchase`, `agentic_smb_flow_sale`, `agentic_smb_accountant`)과 새 묶음, 설치 단계(예: `chart_of_accounts_kr`, `work_calendar_seoul`), 점검이 상수 방식으로 더해졌을 수 있습니다. 그 경우 1단계의 선언 파일과 비교 시험에 함께 넣어 옮깁니다. 이 계획이 먼저 끝나면, 그 계획들은 선언 방식으로 더합니다(7절). P6의 회사 단위 점검에 새 규칙 종류가 필요한지 확인합니다. |
| P8b | `modules_to_update`의 인자와 결과 형태를 P8b의 `upgrade-plan`과 맞춥니다. 묶음 `version`을 P8b가 기록하는 방식과 맞춥니다. `saas/domain/upgrade.py`, `saas/application/upgrade_cell.py`를 두 계획이 함께 고치므로 순서를 정합니다(7절). |
| P8c | 납품 화면이 판매 목록과 선언의 어떤 항목(`covers`, `title`, 점검 목록)을 보여 주는지 확인하고, `BundleView`에 필요한 항목을 더할지 정합니다. |

### 4.3 외부

없습니다. 새 패키지를 쓰지 않습니다.

## 5. 시험 전략

**TDD 원칙**: 단계마다 시험을 먼저 쓰고(RED), 시험을 통과하는 최소 구현을 하고(GREEN), 시험이 계속 통과하는 상태에서 정리합니다(REFACTOR). 이 계획은 화면과 표를 바꾸지 않으므로 hoot 시험, 실제 브라우저 확인, 템플릿 갱신은 완료 기준에 넣지 않습니다(4.4절 8번은 화면이나 표를 바꾸는 계획에 적용). 다만 구현 중에 모델, 화면, 데이터 파일을 바꾸게 되면 그 단계의 품질 게이트에 템플릿 갱신(`upgrade-cell --module base`)을 더합니다.

| 시험 종류 | 목표 | 목적 |
|---|---|---|
| 순수 시험(`dev/smb_os`) | `bundle_contract.py`의 시험 범위 90% 이상 | 선언 해석, 거절 견본, 등록부, DB별 거르기, `core_api` 검사, 준비 단계 등록, 사실 제공 함수 파일이 Odoo를 import하지 않음 |
| 순수 시험(`saas/tests/unit`) | `bundle_declaration.py`, `acceptance.py`, `package.py`, `upgrade.py`의 시험 범위 90% 이상, 판매 목록 읽기와 선언 읽기 80% 이상, CLI 70% 이상 | 규칙 판정 5개, 사실 제공 검사, 점검 순서, 참조 줄 해석, lab 거절, 일반 service 배정, 업그레이드 모듈 계산, 도구 묶음 생성, 가짜 env로 일반 script 실행 |
| saas 통합 시험(`saas/tests/integration`, 저장소 파일 읽기, PostgreSQL 불필요) | 실제 판매 목록과 실제 선언 전부 | 기존 상수 방식과의 비교, 두 parser 같음, 예시 묶음 추가, 도구 묶음 생성 결과와 저장 파일의 바이트 같음 |
| Odoo 시험(`TransactionCase`) | 3개 모듈, Windows와 Docker | 설치된 모듈의 선언 등록, 사실 제공 함수와 기존 script의 같은 결과(실제 기록), 설치 단계의 `run`과 `holds`, 준비 단계와 일정 저장 검사, 화면 조각과 결정 원본의 선언 대조, 역할 템플릿의 조각 거절 |
| hoot 시험 | 해당 없음 | 화면 JS를 바꾸지 않습니다. |
| 실제 브라우저 확인 | 해당 없음 | 화면을 바꾸지 않습니다. |
| 실제 모델 e2e | `stage8/e2e_replenishment.py` 1번 | 재고 보충 점검 3개와 교차 점검 3개가 실제 고객 DB에서 선언 방식으로 판정되는지 확인합니다. 호출 상한 20회, 비용 상한 5,000 micro USD로 둡니다(지난 통과 기록 12회, 1,818 micro USD, `08-customer-replenishment.md:865`). 사용자의 키와 비용이 드는 일이므로 실행 전에 사용자 확인을 받습니다. |
| 모델 없는 e2e | `stage1/e2e_package.py`, `stage4/e2e_connector.py` | 패키지 설치, 설치 단계, 인수 점검, 연결 등록이 실제 Odoo에서 그대로 동작하는지 확인합니다(두 script 모두 모델을 부르지 않음, `stage1/e2e_package.py:24`, `stage4/e2e_connector.py:8`). |
| 전체 회귀 | 기준 수 이상, 실패 0건, 오류 0건 | Odoo(Windows와 Docker), `dev/smb_os`, `saas` 전체 |

**시험 파일과 등록**

| 묶음 | 파일 | 등록 |
|---|---|---|
| `dev/smb_os` | `test_bundle_contract.py`(신규), `test_workflow_contract.py`(변경) | `unittest discover`가 `test_*.py`를 찾으므로 등록이 필요 없습니다. |
| `saas/tests/unit` | 신규: `domain/test_bundle_declaration.py`, `test_addon_bundle_declarations.py`, `application/test_service_assignments.py`. 변경: `domain/test_acceptance.py`, `domain/test_package.py`, `domain/test_upgrade.py`, `test_bundle_catalog_json.py`, `test_odoo_shell_admin_unit.py`, `test_acceptance_facts_script.py`, `test_tool_pack_catalog_json.py`, `test_cli.py`, `application/test_upgrade_cell.py`, `application/test_run_acceptance.py` | 폴더마다 `__init__.py`가 있어 discover가 찾습니다. |
| `saas/tests/integration` | 신규: `test_real_bundles.py`. 변경: `test_real_plans.py`, `test_real_packages.py` | 같음 |
| `saas/tests/fixtures` | 신규: `bundle_declarations/`(거절 견본 JSON), `acceptance_parity.json`(1단계에서 기존 코드의 결과를 기록) | 시험이 경로로 읽습니다. |
| Odoo 모듈 | 신규: `custom_addons/agentic_smb/tests/test_bundle_registry.py`, `custom_addons/agentic_smb_replenishment/tests/test_bundle_facts.py`, `custom_addons/agentic_smb_pos_sales/tests/test_bundle_facts.py` | 각 모듈의 `tests/__init__.py`에 import를 더해야 실행됩니다. |

**기준 시험 수**: 커밋 `de8cd22e` 기준 Odoo 1042개(Windows와 Docker), `dev/smb_os` 846개, `saas` 1400개입니다. P0~P2가 시험을 더하므로, 시작 전에 P2 완료 커밋에서 다시 측정한 수를 기준으로 씁니다(4.1절).

**커버리지 명령**: 저장소 루트에서 `PYTHONPATH=C:/Users/aquap/AppData/Local/Programs/Python/Python312/Lib/site-packages .venv-smb-agent/Scripts/python.exe -m coverage run --branch --source=saas/domain,saas/infrastructure -m unittest discover -s saas/tests -t .` 뒤에 `coverage report`. `bundle_contract.py`는 `dev/smb_os`에서 `--source=../../custom_addons/agentic_smb`로 같은 방식으로 측정합니다.

## 6. 구현 단계

전체 추정은 설계 문서 6절과 같은 2~3주입니다. 단계별 추정은 판단이며 1단계 4일, 2단계 4일, 3단계 4~5일, 4단계 2일, 5단계 2~3일입니다. 단계마다 커밋 1개 이상으로 나누어, 단계별로 되돌릴 수 있게 합니다.

### 1단계: 선언 계약과 선언 파일을 기존 상수 옆에 둠

**목표**: 선언 파일 3개와 두 parser를 만들고, 선언으로 만든 인수 점검 항목과 판정이 기존 상수로 만든 것과 같음을 비교 시험으로 확인합니다. 읽는 쪽은 아직 바꾸지 않습니다.
**상태**: 대기

#### RED
- [ ] 시험 1.1: 실제 선언 3개(`platform.core`, `pos.toss_sales`, `inventory.replenishment`)를 읽고, 거절 견본을 모두 거절합니다. 거절 견본은 파일 이름과 `bundle_id`가 다름, `schema_version`이 1이 아님, 모르는 key, 같은 이름이 2번, 모르는 규칙 종류, 규칙에 맞지 않는 인자(`at_least`에 `fact` 없음, `role_member`에 `role` 없음, `both_or_neither`의 `facts`가 2개가 아님), 음수 `value`, 빈 `lacking`, `core_api`가 1 이상의 정수가 아님, `version`이 1~1000의 정수가 아님입니다. 파일: `dev/smb_os/test_bundle_contract.py`(신규), 견본 `saas/tests/fixtures/bundle_declarations/`(신규).
- [ ] 시험 1.2: 같은 실제 파일과 같은 거절 견본을 control plane parser가 같은 결과(통과 또는 거절)로 처리합니다. 파일: `saas/tests/unit/domain/test_bundle_declaration.py`(신규).
- [ ] 시험 1.3: 규칙 판정 5개가 매장마다 통과, 실패, 읽지 못함(`None`이면 `unknown`)을 판정합니다. 매장을 읽지 못하면 `unknown`, 매장이 없으면 `failed`(`NO_STORE`), 실패한 매장이 읽지 못한 매장보다 우선합니다. `role_member`는 고객 환경에 그 역할이 없으면 `failed`입니다. 파일: `saas/tests/unit/domain/test_bundle_declaration.py`.
- [ ] 시험 1.4: 선언 목록 검사. 점검이 쓰는 사실을 그 묶음, `requires`로 닫힌 묶음, `with` 묶음, `platform.core`의 선언이 제공하지 않으면 거절, `with`가 판매 목록에 없는 묶음이면 거절, 같은 점검 이름이 두 묶음에 있으면 거절, 교차 점검 이름이 일반 점검 이름과 같으면 거절(`test_package.py:329`와 같은 규칙), 묶음이 필요한 설치 단계를 구현하는 선언이 없으면 거절. 파일: 같은 파일.
- [ ] 시험 1.5: 비교 시험. 기존 방식(지금 `bundles.json`과 상수)과 새 방식(선언 3개와 표준 묶음 3개)으로 만든 목록에서, 필수 묶음과 `requires`를 채운 모든 묶음 조합의 패키지에 대해 `acceptance_items`(owner, check, subject, expects, 순서), `resolve`의 설치 단계와 순서, `BundleView`가 같습니다. `test_acceptance.py`의 사실 견본(통과, 실패, `None`, 매장 없음, 역할 없음)으로 만든 `judge` 결과(verdict, detail)도 같습니다. 기존 방식의 결과를 `saas/tests/fixtures/acceptance_parity.json`(신규)에 기록하고, 시험은 두 방식과 기록을 모두 비교합니다. 파일: `saas/tests/integration/test_real_bundles.py`(신규).
- [ ] 시험 1.6: 실제 선언 파일을 두 parser로 읽은 공통 항목(`modules`, `facts`, `provides_setup`, 점검 이름)이 같습니다. control plane 시험이 `sys.path`에 `custom_addons/agentic_smb`를 넣어 `bundle_contract`를 import합니다(`dev/smb_os/test_tool_pack_contract.py:10-13`과 같은 방식). 파일: `saas/tests/integration/test_real_bundles.py`.
- [ ] 시험 1.7: 선언 읽기 adapter가 `*/bundles/*.json`을 폴더 순서대로 읽고, 같은 `bundle_id`가 두 모듈에 있으면 두 경로를 적어 거절합니다(`provider_catalog_json.py:24-25`와 같은 규칙). 파일: `saas/tests/unit/test_addon_bundle_declarations.py`(신규).
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 1.1: `custom_addons/agentic_smb/bundle_contract.py`(신규)에 `load_bundle_file`, `BundleDeclaration`, 형태 검사, `BundleError`(오류 코드)를 둡니다. Odoo를 import하지 않습니다(3시간).
- [ ] 작업 1.2: 선언 파일 3개(신규)를 만듭니다. `custom_addons/agentic_smb/bundles/platform.core.json`, `custom_addons/agentic_smb_pos_sales/bundles/pos.toss_sales.json`, `custom_addons/agentic_smb_replenishment/bundles/inventory.replenishment.json`입니다. 값은 `bundles.json:4-43`과 상수에서 옮기고, 점검은 `ACCEPTANCE_CHECKS` 순서로, `lacking` 문장은 `_STORE_CHECKS`의 문장 그대로 적습니다. 교차 점검 3개는 `inventory.replenishment`에 `with: ["pos.toss_sales"]`로 적습니다. 코어 선언은 `provides_setup: ["company_currency_krw", "warehouse"]`(P0, P2가 더한 단계를 지금 순서로 포함)와 `facts: ["connections"]`를, POS 선언은 `catalog_collections`, `order_collections`, `reconciled_days`를, 재고 보충 선언은 `replenishment_environments`, `replenishment_monitors`, `pos_warehouse_mismatches`, `pos_product_faults`를 가집니다(3시간).
- [ ] 작업 1.3: `saas/domain/bundle_declaration.py`(신규)에 `CheckSpec`, `CrossCheckSpec`, `ServiceRoleSpec`, `ServiceSpec`, `RULES`, 선언 기록 해석, 목록 검사를 둡니다. 이 단계에서는 `acceptance.py`의 기존 함수를 바꾸지 않고, 새 함수 `declared_items`, `judge_declared`를 따로 둡니다(4시간).
- [ ] 작업 1.4: `saas/infrastructure/addon_bundle_declarations.py`(신규) 선언 읽기 adapter를 만듭니다. composition에는 아직 연결하지 않습니다(2시간).
- [ ] 작업 1.5: 기존 방식의 결과 기록 파일을 만드는 시험 보조 함수와 `acceptance_parity.json`을 만듭니다(2시간).

#### REFACTOR
- [ ] 새 판정 함수가 `acceptance.py`의 매장 순회 규칙(`_across`, `:203-216`)을 복사하지 않고 같은 함수를 씁니다.
- [ ] 두 parser의 오류 코드 이름을 맞추고, 거절 견본 파일 이름을 오류 코드 이름으로 정합니다.

#### 품질 게이트
- [ ] 새 시험과 기존 시험 통과: `dev/smb_os`에서 `../../.venv-smb-agent/Scripts/python.exe -X utf8 -m unittest discover -s . -p "test_*.py"`, 저장소 루트에서 `.venv-smb-agent/Scripts/python.exe -m unittest discover -s saas/tests -t .`. Odoo 코드는 아직 바뀌지 않으므로 Odoo 회귀는 하지 않습니다(선언 JSON 파일만 더함).
- [ ] ruff(F, E9) 오류 0건: `C:/Users/aquap/AppData/Local/Programs/Python/Python312/Scripts/ruff.exe check --isolated --select F,E9 custom_addons/agentic_smb/bundle_contract.py saas dev/smb_os/test_bundle_contract.py`.
- [ ] Clean Architecture: `bundle_contract.py`가 Odoo, LangChain, HTTP를 import하지 않음(순수 시험의 `ast` 검사), `saas/domain/bundle_declaration.py`가 표준 라이브러리와 `saas.domain`만 import함, `saas/tests/unit/test_architecture.py` 통과.
- [ ] 보안: 이 단계에는 새 권한 경로가 없습니다. 판매 목록에 들어가지 않은 선언은 아직 읽지 않습니다.
- [ ] 시험 범위: `bundle_contract.py`, `bundle_declaration.py` 90% 이상.

### 2단계: Odoo 쪽 등록(사실 제공 함수, 설치 단계, 준비 단계, 화면 조각과 결정 원본)

**목표**: 모듈이 자기 선언과 사실 제공 함수, 설치 단계, 준비 단계를 등록하고, 등록부를 부르는 일반 script를 기존 script 옆에 둡니다. 두 script의 결과가 같음을 확인합니다.
**상태**: 대기

#### RED
- [ ] 시험 2.1: 등록부 규칙. 선언의 `facts`와 제공 함수가 돌려주는 사실 이름이 다르면 등록 거절, 두 모듈이 같은 사실이나 같은 설치 단계나 같은 준비 단계를 등록하면 거절, 선언 없이 제공 함수만 등록하면 거절, `core_api`가 `API_VERSION`과 다르면 거절, 설치되지 않은 모듈의 제공 함수, 설치 단계, 준비 단계, 조각, 결정 원본은 `enabled(installed_modules)`에서 빠짐. 사실 제공 함수 파일과 설치 단계 파일이 Odoo를 import하지 않음(`ast` 검사). 파일: `dev/smb_os/test_bundle_contract.py`.
- [ ] 시험 2.2: 일반 script `acceptance_facts_declared.py`(임시)를 기존 `acceptance_facts.py`와 같은 가짜 env로 실행하면 `stores`, `setup`, `tool_packs`가 같습니다. 사실 제공 함수 1개가 실패하면 그 함수의 사실만 `None`이고 나머지는 같습니다. 모듈이 설치되지 않은 DB에서는 그 모듈의 사실이 모두 `None`입니다. 시험은 `bundle_contract.py`와 각 모듈의 `bundle_facts.py`를 경로로 불러 가짜 등록부를 채웁니다. 파일: `saas/tests/unit/test_acceptance_facts_script.py`(기존 11개 유지, 비교 시험 추가).
- [ ] 시험 2.3: 일반 script `run_setup_declared.py`(임시)가 모르는 단계를 받으면 아무것도 바꾸지 않고 오류를 내고, 알려진 단계는 요청 순서대로 실행해 `changed` 또는 `unchanged`를 돌려줍니다(`run_setup.py:31-37`과 같음). 파일: `saas/tests/unit/test_odoo_shell_admin_unit.py`(script 원문 검사 부분).
- [ ] 시험 2.4: Odoo에서 설치된 3개 모듈의 선언이 등록되고, `enabled(env)`가 그 DB의 설치 모듈로 거릅니다. 코어 설치 단계 2개의 `holds`와 `run`이 기존 함수와 같은 결과입니다. POS 모듈이 준비 단계 `pos_sales_day`와 이름표를 등록하고, 등록 순서가 workflow 등록보다 앞입니다. 일정 저장 검사가 설치된 모듈의 준비 단계만 받습니다(설치 모듈을 바꾼 등록부로 거절 확인, 오류 코드 `schedule_rule_invalid`). 파일: `custom_addons/agentic_smb/tests/test_bundle_registry.py`(신규, `tests/__init__.py`에 등록).
- [ ] 시험 2.5: 실제 기록(고객 모드 환경, 켜진 감시, 다른 창고의 환경, POS 대응 상품)에서 새 사실 제공 함수의 결과가 기존 script의 결과와 같습니다. 기존 script는 첫 줄(`SET TRANSACTION READ ONLY`)을 뺀 원문을 `env`, `DATA`, `emit`으로 실행합니다. POS 모듈이 없는 실행(Docker의 2개 모듈 실행)에서는 POS 연결 사실 2개만 `None`입니다. 파일: `custom_addons/agentic_smb_replenishment/tests/test_bundle_facts.py`(신규), `custom_addons/agentic_smb_pos_sales/tests/test_bundle_facts.py`(신규, 수집 사실 3개).
- [ ] 시험 2.6: 화면 조각과 결정 원본. 선언의 `widgets`와 `decision_sources`가 모듈이 등록한 것과 같습니다. 선언에 없는 조각을 등록하면 거절합니다. 역할 템플릿의 서비스 함수가 등록되지 않은 조각이나 그 DB에 설치되지 않은 모듈의 조각을 고르면 거절합니다(화면 숨김이 아니라 서버 거절). 파일: `custom_addons/agentic_smb/tests/test_bundle_registry.py`, 조각을 소유한 모듈(P3 결과, `agentic_smb_workspace`)의 시험 파일.
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 2.1: `bundle_contract.py`에 등록부와 DB별 거르기를 더하고, P2의 `api/registries.py`가 `register_module_bundle`과 등록 함수를 다시 내보내게 합니다(3시간).
- [ ] 작업 2.2: 사실 제공 함수 파일(신규, Odoo import 없음)을 만듭니다. `custom_addons/agentic_smb/bundle_facts.py`(관리자 수, 구성원, `connections`, 공급자별 실제 연결, workflow 사실), `custom_addons/agentic_smb_pos_sales/bundle_facts.py`(수집 사실 3개), `custom_addons/agentic_smb_replenishment/bundle_facts.py`(등록 수 2개는 `_registration_counts`를 부르고, POS 연결 사실 2개는 `'smb.pos.sales.mapping' in env`가 아니면 `None`). 본문은 `acceptance_facts.py:36-106`에서 옮깁니다(4시간).
- [ ] 작업 2.3: 설치 단계 파일 `custom_addons/agentic_smb/bundle_setup.py`(신규, Odoo import 없음)에 `company_currency_krw`, `warehouse`의 `run`과 `holds`를 옮깁니다(`run_setup.py:6-28`, `acceptance_facts.py:25-33`). P0, P2가 더한 단계도 함께 옮깁니다(2시간).
- [ ] 작업 2.4: 일반 script `saas/infrastructure/odoo_scripts/acceptance_facts_declared.py`, `run_setup_declared.py`(신규, 3단계에서 기존 이름으로 바꿈)를 만듭니다. 첫 줄의 읽기 전용 설정, 부분마다 savepoint, `unread`에 오류 종류만 적는 규칙은 그대로 둡니다(3시간).
- [ ] 작업 2.5: 각 모듈의 `models/__init__.py`에서 `register_module_bundle(__file__, ...)`를 도구 묶음과 workflow 등록보다 먼저 부릅니다. POS 선언에 `preparations: [{"name": "pos_sales_day", "label": "POS 주문 수집, 판매 주문 반영, 일 매출 대조"}]`를 적습니다. `PREPARATIONS` 상수는 아직 지우지 않고, 등록부의 이름 목록과 같다는 시험을 둡니다(2시간).
- [ ] 작업 2.6: P1의 결정 원본 5개와 P3의 조각 4개를 소유 모듈의 선언에 적고, 등록 함수가 선언과 비교하게 합니다. 역할 템플릿의 조각 선택 검사가 거른 등록부를 쓰게 합니다. P3가 끝나지 않았으면 조각 부분은 P3 뒤로 미룹니다(4.1절)(4시간).

#### REFACTOR
- [ ] 기존 script의 `reading()` 규칙을 일반 script 1곳에 모으고, 제공 함수에는 savepoint 처리를 두지 않습니다.
- [ ] 제공 함수 이름과 `unread` 이름을 '모듈 이름: 제공 함수 이름'으로 맞춥니다(control plane은 `unread`의 이름을 쓰지 않음, `odoo_shell_admin.py:97-103`).

#### 품질 게이트
- [ ] 새 시험과 기존 시험 통과: 위 순수 시험 2종, Odoo 시험 클래스 실행(`.venv-smb\Scripts\python.exe odoo-bin -c .local/smb-os/odoo.conf --http-port 8070 --without-demo=true -d smb_os_test --db-filter '^smb_os_test$' --test-tags '/agentic_smb:BundleRegistryTest,/agentic_smb_replenishment:BundleFactsTest,/agentic_smb_pos_sales:BundleFactsTest' --stop-after-init --logfile <log>`, 새 시험 파일을 처음 불러올 때는 `-u agentic_smb,agentic_smb_replenishment,agentic_smb_pos_sales`), Windows Odoo 회귀(`.\dev\smb_os\Start-Local.ps1 -Mode test -Modules 'agentic_smb,agentic_smb_replenishment,agentic_smb_pos_sales' -HttpPort 8070`, 로그의 `0 failed, 0 error(s) of N tests` 줄로 판단).
- [ ] Docker Odoo 회귀: `docker compose -f dev/smb_os/docker/compose.yaml run --rm --env "SMB_TEST_MODULES=agentic_smb,agentic_smb_replenishment,agentic_smb_pos_sales" test`와 2개 모듈 실행(POS 없는 경우의 `None` 확인). 마지막 JSON 줄의 `failed`, `errors`가 0.
- [ ] ruff(F, E9) 오류 0건: 바꾼 파일 전부(`__init__.py`와 Odoo shell script는 F821, F401 예외).
- [ ] Clean Architecture: `bundle_contract.py`, `bundle_facts.py` 3개, `bundle_setup.py`가 Odoo를 import하지 않음, 묶음 모듈이 `agentic_smb`의 `api/` 밖을 import하지 않음(P2의 감시 시험 통과).
- [ ] 보안: 역할 템플릿의 조각 선택에 거절 시험이 있음(등록되지 않은 조각, 설치되지 않은 모듈의 조각). 사실 script는 여전히 첫 문장으로 읽기 전용을 설정함(원문 검사 시험).

### 3단계: 읽는 쪽 바꾸기와 상수 삭제

**목표**: control plane이 판매 목록의 참조 줄로 선언을 읽고, 선언의 규칙으로 판정하고, 선언된 service로 배정합니다. Odoo 쪽 script를 일반 script로 바꿉니다. 비교 시험이 통과한 뒤 상수를 지웁니다.
**상태**: 대기

#### RED
- [ ] 시험 3.1: 판매 목록 읽기. `{"id", "declared_by"}` 줄이 선언으로 해석되고 `required`는 판매 목록 값을 씁니다. 참조 줄에 다른 key(`title`, `modules` 등)가 있으면 거절, `declared_by` 모듈에 선언 파일이 없으면 거절, 선언의 `bundle_id`와 `id`가 다르면 거절, `declared_by`가 `agentic_smb_lab`이면 P2의 거절 오류, 선언 파일이 addons 폴더에 있어도 참조 줄이 없으면 목록에 없음, `cross_checks` key가 남아 있으면 거절(교차 점검은 선언으로 옮김). 파일: `saas/tests/unit/test_bundle_catalog_json.py`.
- [ ] 시험 3.2: 인수 점검 시험을 상수 대신 선언 견본으로 바꿉니다. 점검 순서는 선언 순서입니다(`test_acceptance.py:72`의 뜻을 '선언에 적힌 순서'로 바꿈). 지금 형식의 저장된 기록 JSON을 `AcceptanceRecord.from_dict`로 읽어, 새 판정과 key가 모두 같습니다. 파일: `saas/tests/unit/domain/test_acceptance.py`, `test_package.py`, `saas/tests/unit/application/test_run_acceptance.py`.
- [ ] 시험 3.3: shell adapter가 사실을 `counts`로 읽고, 정수가 아닌 값이 오면 지금처럼 매장 전체를 읽지 못한 것으로 둡니다(`odoo_shell_admin.py:88-94`). 파일: `saas/tests/unit/test_odoo_shell_admin_unit.py`.
- [ ] 시험 3.4: 일반 배정 `ListServiceAssignments`가 기존 두 use case와 같은 결과를 냅니다(workflow가 있는 패키지와 없는 패키지, 역할이 있는 고객과 없는 고객, 수집 역할이 있는 고객, 정지 고객, revision이 저장되지 않은 고객). `schedule_assignments`, `monitor_assignments`의 DTO와 명령 출력이 그대로입니다. 선언과 `service_roles.json`을 합친 역할 목록이 지금 5개와 같습니다. 파일: `saas/tests/unit/application/test_service_assignments.py`(신규), 기존 `test_schedule_assignments.py` 10개, `test_monitor_assignments.py` 9개 유지.
- [ ] 시험 3.5: 등록되지 않은 준비 단계를 가진 workflow 파일을 거절하고, `pos_sales_day`를 등록한 뒤에는 통과합니다. 파일: `dev/smb_os/test_workflow_contract.py`.
- [ ] 시험 3.6: 실제 판매 목록 시험(`test_real_packages.py`, `test_real_plans.py`)이 선언 읽기 폴더를 받아 지금과 같은 결과를 냅니다. 파일: `saas/tests/integration/test_real_packages.py`.
- 예상: 모두 실패합니다. 3.2와 3.6은 시험이 선언 방식의 판매 목록을 쓰도록 바뀌므로, 작업 3.1~3.3이 끝날 때까지 실패합니다.

#### GREEN
- [ ] 작업 3.1: `JsonBundleCatalogReader`가 참조 줄을 선언 읽기 adapter로 해석하게 하고, composition root에서 `provider_addon_dirs`로 연결합니다(3시간).
- [ ] 작업 3.2: `acceptance.py`가 선언의 `CheckSpec`과 `RULES`로 판정하고, `StoreFacts`에 `counts`를 둡니다. `odoo_shell_admin._store_facts`를 `counts`로 바꿉니다(4시간).
- [ ] 작업 3.3: `saas/config/bundles.json`을 참조 줄 3개와 표준 묶음 3개로 바꾸고 `cross_checks`를 지웁니다(1시간).
- [ ] 작업 3.4: `acceptance_facts.py`, `run_setup.py`의 내용을 2단계의 일반 script로 바꾸고 임시 파일 2개를 지웁니다. script 이름은 그대로 둡니다(`odoo_shell_admin.py:162`, `:148`이 이름으로 부름)(2시간).
- [ ] 작업 3.5: `saas/application/service_assignments.py`(신규)와 wrapper, 선언의 `service_roles`를 읽는 `service_roles_json.py` 변경, `service_roles.json`에서 `replenishment_worker` 삭제를 합니다. `saas/domain/replenishment.py:11-12`의 상수는 재고 보충 등록 use case가 계속 쓰므로 남기고, `acceptance.py:21`의 import만 지웁니다(4시간).
- [ ] 작업 3.6: `workflow_contract.py`의 `Schedule` 검사와 `pack_schedule.py`의 이름표, 일정 저장 검사(`:169`)가 준비 단계 등록부를 읽게 합니다(2시간).
- [ ] 작업 3.7: 1단계의 비교 시험이 바뀐 읽기 경로에서도 통과한 것을 확인한 뒤 상수를 지웁니다. 대상은 `package.py:29-37`의 `SETUP_STEPS`, `ACCEPTANCE_CHECKS`, `CROSS_CHECKS`, `acceptance.py:28-29`의 `ROLE_OF_CHECK`, `:64-73`의 이름 있는 항목 8개, `:251-264`의 `_STORE_CHECKS`, `workflow_contract.py:27`의 `PREPARATIONS`, `pack_schedule.py:68`의 이름표입니다. 비교 시험은 `acceptance_parity.json` 기록과 비교하는 시험으로 남깁니다(3시간).

#### REFACTOR
- [ ] 상수를 설명하던 문장을 고칩니다(`saas/application/ports.py:186`, `saas/domain/acceptance.py:1-13`, `saas/domain/package.py:1-10`, `bundle_catalog_json.py:15-23`).
- [ ] 1단계의 임시 함수 `declared_items`, `judge_declared`를 `acceptance_items`, `judge`로 합치고 중복을 지웁니다.

#### 품질 게이트
- [ ] 새 시험과 기존 시험 통과: `saas` 전체, `dev/smb_os` 전체, Windows Odoo 회귀와 Docker Odoo 회귀(3개 모듈).
- [ ] 비교 시험(`saas/tests/integration/test_real_bundles.py`)이 상수 삭제 전과 후에 모두 통과함.
- [ ] ruff(F, E9) 오류 0건.
- [ ] Clean Architecture: `saas/tests/unit/test_architecture.py` 통과, 새 use case가 port만 씀, adapter가 `errors`, `dtos`, `ports`만 import함.
- [ ] 보안: lab 참조 줄 거절 시험, 참조 줄의 모르는 key 거절 시험, 읽지 못한 사실이 통과하지 못하는 시험이 있음.
- [ ] 명령 출력 확인: `bundles`, `package-draft`, `package-validate`, `schedule-assignments`, `monitor-assignments`의 출력이 바뀌기 전과 같음(`test_cli.py`).

### 4단계: 도구 묶음 정보 생성과 업그레이드 모듈 계산

**목표**: `saas/config/tool_packs.json`을 모듈 파일에서 만들고, `upgrade-cell`의 기본 모듈 목록을 선언과 설치 모듈에서 계산합니다.
**상태**: 대기

#### RED
- [ ] 시험 4.1: 생성 함수가 모듈 폴더의 도구 묶음 파일에서 정해진 형식(`pack_id` 순서, 2칸 들여쓰기, key 순서, 끝 줄바꿈)의 글을 만듭니다. 같은 `pack_id`가 두 모듈에 있거나 파일 이름과 `pack_id`가 다르면 거절합니다. 파일: `saas/tests/unit/test_tool_pack_catalog_json.py`.
- [ ] 시험 4.2: 같음 검사 시험이 생성 결과와 `saas/config/tool_packs.json`이 바이트 단위로 같은지 확인합니다. 임시 폴더에서 모듈 파일 1개의 `always_on`만 바꾸면 시험이 실패합니다. 파일: `saas/tests/integration/test_real_plans.py`(`:100-122`의 시험을 바꿈).
- [ ] 시험 4.3: 명령 `tool-packs-render --check`는 다르면 0이 아닌 종료 코드와 다른 `pack_id`를 출력하고 파일을 쓰지 않습니다. `--check` 없이 실행하면 파일을 씁니다. 파일: `saas/tests/unit/test_cli.py`.
- [ ] 시험 4.4: `modules_to_update(declared, installed, custom, requested)`. 요청 목록이 있으면 그 목록과 맞춤 모듈, 없으면 선언 모듈 가운데 설치된 것(판매 목록 순서)과 맞춤 모듈입니다. 설치되지 않은 선언 모듈과 선언되지 않은 모듈(`agentic_smb_lab` 포함)은 빠지고, 결과가 비면 오류입니다. 파일: `saas/tests/unit/domain/test_upgrade.py`.
- [ ] 시험 4.5: `UpgradeCell`이 모듈 목록 없는 요청에서 템플릿과 고객마다 갱신 직전 지문의 설치 모듈로 계산합니다. POS 모듈이 설치된 고객은 `agentic_smb_pos_sales`도 갱신합니다(지금 빠지는 문제의 회귀 시험). 맞춤 모듈 추가, rehearsal, 템플릿 복사본 갱신도 같은 계산을 씁니다. 파일: `saas/tests/unit/application/test_upgrade_cell.py`(기존 42개 유지).
- [ ] 시험 4.6: `upgrade-cell`을 `--module` 없이 부르면 요청의 모듈 목록이 비어 있고 use case가 계산합니다. `test_cli.py:375-379`의 기대 값을 고정 목록 대신 가짜 환경의 설치 모듈로 계산한 목록으로 바꿉니다. 파일: `saas/tests/unit/test_cli.py`.
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 4.1: `saas/infrastructure/tool_pack_catalog_json.py`에 생성 함수를 더하고, `cli.py`에 명령 `tool-packs-render [--check]`, `composition.py`에 연결을 더합니다. 첫 실행 결과가 지금 파일과 같은지 확인합니다(3시간).
- [ ] 작업 4.2: `saas/domain/upgrade.py`에 `modules_to_update`를 두고, `UpgradeCellRequest.modules`가 비어도 되게 바꿉니다(`dtos.py:332-334`). `UpgradeCell`이 판매 목록 port를 받아 계산합니다(4시간).
- [ ] 작업 4.3: `ControlPlaneSettings.upgrade_modules`(`composition.py:122`)를 지우고, `cli.py:233`의 도움말과 `cli.py:387`의 기본값을 바꿉니다(1시간).

#### REFACTOR
- [ ] 생성 함수와 기존 읽기 함수가 같은 key 목록을 쓰게 합니다.
- [ ] `upgrade_cell.py`의 모듈 문서 문장(`:11-12`)을 새 계산에 맞게 고칩니다.

#### 품질 게이트
- [ ] 새 시험과 기존 시험 통과: `saas` 전체, `dev/smb_os` 전체. Odoo 코드는 바뀌지 않으므로 Odoo 회귀는 5단계에서 합니다.
- [ ] ruff(F, E9) 오류 0건.
- [ ] Clean Architecture: `modules_to_update`가 domain에 있고 `UpgradeCell`은 port만 씀, 구조 시험 통과.
- [ ] 보안: 이 단계에는 새 권한 경로가 없습니다. 생성 명령은 `saas/config/tool_packs.json` 1개만 씁니다(시험으로 확인).
- [ ] 실제 확인: 임시 control DB를 만들고 `upgrade-cell --rehearse`를 `--module` 없이 1번 실행합니다. rehearsal은 템플릿 4개의 복사본만 갱신하고 템플릿 자체는 바꾸지 않습니다(`upgrade_cell.py:125-135`). 템플릿마다 계산된 모듈 목록과 결과(특히 `website`가 있는 growth 템플릿)를 9절에 적습니다. 시간은 템플릿 갱신과 비슷한 13~20분으로 봅니다(memory 기록, 판단).

### 5단계: 예시 묶음 시험, 전체 회귀, e2e, 문서

**목표**: 새 묶음 1개를 선언 파일 1개와 판매 목록 1줄로 더할 수 있음을 시험으로 고정하고, 전체 회귀와 e2e를 통과합니다.
**상태**: 대기

#### RED
- [ ] 시험 5.1: 예시 묶음 시험. 임시 폴더에 실제 `custom_addons/*/bundles/*.json`을 복사하고 `demo_notes/bundles/demo.notes.json`(사실 1개 `notes_written`, 점검 1개 `notes_written_once`(`at_least` 1), `requires: ["sales.orders"]`, 상시 service 1개, 코어 설치 단계 `company_currency_krw` 사용)을 더합니다. 실제 판매 목록에 참조 줄 1개를 더한 임시 판매 목록으로 다음을 확인합니다. 목록 읽기, 패키지 초안(`sales.orders`가 더해짐), 패키지 검사, 인수 점검 항목(owner `demo.notes`), 판정(1이면 통과, 0이면 실패, `None`이면 `unknown`), service 배정, `modules_to_update`에 `demo_notes`가 설치된 DB에서만 들어감. 시험은 임시 폴더만 쓰고, 저장소의 `saas/`, `custom_addons/`, `dev/smb_os/` 파일을 바꾸지 않습니다. 파일: `saas/tests/integration/test_real_bundles.py`.
- [ ] 시험 5.2: Odoo 쪽 예시. 새 등록부 객체에 예시 선언과 제공 함수를 등록하면 일반 사실 읽기 함수가 `notes_written`을 돌려주고, 제공 함수가 실패하면 `None`입니다. 파일: `custom_addons/agentic_smb/tests/test_bundle_registry.py`.
- [ ] 시험 5.3: 실험 모듈. 임시 폴더의 `agentic_smb_lab/bundles/lab.demo.json`은 참조 줄이 없으면 목록에 없고, 참조 줄이 있으면 거절됩니다. 파일: `saas/tests/integration/test_real_bundles.py`.
- 예상: 1~4단계가 맞게 구현되었으면 통과할 수 있습니다. 실패하면 1~4단계의 빠진 부분을 고칩니다.

#### GREEN
- [ ] 작업 5.1: 예시 시험에서 드러난 빠진 부분을 1~4단계 파일에서 고칩니다(4시간).
- [ ] 작업 5.2: P0가 `dev/smb_os/docker/run_tests.py:18-20`과 `dev/smb_os/Test-Docker.ps1:3`을 바꾸지 않았으면, 제품 모듈 폴더의 부분 집합을 받게 바꿉니다(2시간).
- [ ] 작업 5.3: 문서를 고칩니다. `docs/implementation/b2b-custom-package/01-package-model.md`에 '새 묶음을 더하는 방법'(선언 파일, 판매 목록 1줄, `tool-packs-render`, 사실 제공 함수 등록), `docs/implementation/b2b-custom-package/delivery-runbook.md:106`에 `--module`이 없을 때의 계산 규칙을 적습니다(3시간).

#### REFACTOR
- [ ] 예시 묶음 시험과 비교 시험이 같은 보조 함수(임시 addons 폴더 만들기)를 씁니다.

#### 품질 게이트
- [ ] 전체 회귀: Windows Odoo(`.\dev\smb_os\Start-Local.ps1 -Mode test -Modules 'agentic_smb,agentic_smb_replenishment,agentic_smb_pos_sales' -HttpPort 8070`, `0 failed, 0 error(s) of N tests` 줄 또는 `.local/smb-os/test-<시각>.summary.json`), Docker Odoo(3개 모듈), `dev/smb_os` 전체, `saas` 전체가 기준 수 이상이고 실패 0건, 오류 0건.
- [ ] 모델 없는 e2e: `docs/implementation/b2b-custom-package/stage1/e2e_package.py`, `stage4/e2e_connector.py` 통과.
- [ ] 실제 모델 e2e(실행 전에 사용자 확인): `docs/implementation/b2b-custom-package/stage8/e2e_replenishment.py` 34개 점검 통과, 모델 호출 20회 이하, 5,000 micro USD 이하. 결과를 9절과 10절에 적습니다.
- [ ] ruff(F, E9) 오류 0건(`custom_addons/agentic_smb*`, `saas`, `dev/smb_os`).
- [ ] Clean Architecture: 순수 파일이 Odoo, LangChain, HTTP를 import하지 않음, 묶음 모듈이 공개 API만 import함, saas 구조 시험 통과.
- [ ] 보안: lab 거절, 참조 줄 모르는 key 거절, 역할 템플릿 조각 거절, 읽지 못한 사실의 `unknown` 시험이 모두 통과함.
- [ ] 시험 범위: 업무 규칙 90% 이상(`bundle_contract.py`, `bundle_declaration.py`, `acceptance.py`, `upgrade.py`), 자료 접근 80% 이상(선언 읽기, 판매 목록 읽기, shell adapter), 명령 70% 이상.

## 7. 위험 평가

| 위험 | 확률 | 영향 | 대응 |
|---|---|---|---|
| 비교 시험이 놓친 차이로 인수 점검 결과가 바뀜(점검 이름, owner, 순서, detail 문장) | 중간 | 높음 | 기존 코드의 결과를 `acceptance_parity.json`에 기록하고 모든 묶음 조합을 비교합니다. 저장된 기록 형식의 견본을 읽어 key를 비교합니다(`acceptance.py:43-45`, 근거 q6 R14). 마지막에 `stage8/e2e_replenishment.py`로 실제 DB에서 확인합니다. |
| 같은 파일을 읽는 두 parser가 어긋남 | 중간 | 중간 | 거절 견본을 1곳에 두고 두 parser 시험이 함께 읽습니다. 실제 선언 파일의 공통 항목이 같다는 시험을 둡니다(D2). |
| process 전체 등록부가 다른 DB의 모듈 정보를 섞음 | 중간 | 높음 | 새 등록부 5개(사실, 설치 단계, 준비 단계, 조각, 결정 원본)를 모두 설치된 모듈로 거르고, 등록부마다 순수 시험을 둡니다(근거 q6 R5, `tool_pack_contract.py:319-331`). |
| 다른 계획(P3~P7, P8b)과 같은 파일을 함께 고쳐 충돌함 | 높음 | 중간 | 아래 '같은 파일 수정의 순서'를 따릅니다. |
| 계산된 업그레이드 목록에 `agentic_smb_pos_sales`가 들어가 `website`가 있는 DB에서 `-u`가 실패함 | 중간 | 중간 | 이 실패는 모듈이 새 화면을 더할 때 생깁니다(`docs/implementation/saas-agent-platform/operations-runbook.md:208`). 따라서 화면을 더한 배포는 지금 규칙대로 `--module base`를 씁니다. `upgrade-cell`은 실패한 고객을 덤프에서 복원하고(`upgrade_cell.py:1-9`), 템플릿은 복사본에서 먼저 갱신합니다. 4단계의 rehearsal로 계산 결과를 먼저 봅니다. |
| 잘못된 선언 파일이 모듈 import 오류가 되어 Odoo가 그 DB를 불러오지 못함 | 중간 | 높음 | 도구 묶음 파일과 같은 동작입니다. 순수 시험과 CI가 실제 선언 파일을 모두 읽으므로 배포 전에 잡힙니다. |
| 실험 모듈의 선언이 판매됨 | 낮음 | 높음 | 자동 발견을 하지 않고, 참조 줄과 선언 모두에서 lab 이름을 거절합니다(D11). |
| 사실 제공 함수 1개의 실패가 여러 사실을 함께 `None`으로 만듦 | 낮음 | 중간 | 제공 함수의 단위를 지금 `reading()`의 단위와 같게 둡니다(D8). 결과는 지금과 같습니다. |
| 준비 단계 검사가 엄격해져 POS 없는 DB의 일정 저장이 거절됨 | 낮음 | 낮음 | POS 없는 DB에는 POS 준비 단계를 쓰는 workflow가 없습니다. 오류 코드는 그대로 둡니다(D13). |
| `tool_packs.json`을 생성하지 않고 모듈 파일만 바꿈 | 중간 | 낮음 | 같음 검사 시험이 CI에서 실패합니다(D17). |
| 업그레이드 시간 증가(설계 8절) | 중간 | 낮음 | 계산 목록은 설치된 선언 모듈만 갱신하므로 불필요한 모듈은 갱신하지 않습니다. 필요한 모듈만 고르는 일은 P8b의 `upgrade-plan`이 같은 계산 함수 위에서 합니다. |

**같은 파일 수정의 순서(판단).** 이 계획은 아래 파일을 다른 계획과 함께 고칩니다.

| 파일 | 함께 고치는 계획 | 순서와 범위 |
|---|---|---|
| `saas/domain/package.py`, `saas/domain/acceptance.py`, `saas/config/bundles.json`, `saas/infrastructure/odoo_scripts/acceptance_facts.py`, `run_setup.py` | P0(`korean_language`), P2(lab 거절, `owner_role`), P6(기반 묶음, 설치 단계, 회사 단위 점검) | P8a는 P2가 끝난 직후, P6가 묶음을 더하기 전에 시작합니다. 3단계(읽는 쪽 바꾸기)를 시작해서 합칠 때까지 약 1주 동안 다른 계획은 이 파일들을 고치지 않고, 필요한 변경을 P8a 담당에게 넘기거나 기다립니다. 3단계가 합쳐진 뒤의 새 묶음과 설치 단계, 점검은 선언 방식으로만 더합니다. |
| `saas/config/tool_packs.json` | P2(`core.synthetic`), P6(`intake.paste` 도구 묶음, 5.21절), P5와 P7(새 도구 묶음이 있으면) | 4단계가 합쳐지기 전에는 지금처럼 손으로 고치고 같음 검사를 통과시킵니다. 합쳐진 뒤에는 `tool-packs-render`로만 만듭니다. |
| `saas/config/service_roles.json`, 배정 use case | P4(`build` workload), P5(`flow_worker`) | 3단계가 합쳐지기 전에 새 역할이 필요하면 지금처럼 더하고, P8a가 3단계에서 함께 옮깁니다. |
| `saas/domain/upgrade.py`, `saas/application/upgrade_cell.py`, `saas/infrastructure/cli.py`, `saas/infrastructure/composition.py` | P8b(`upgrade-plan`, 모듈 버전), P8c(납품 화면), P1(진단 양식 명령), P4(gateway 용도) | P8a 4단계를 P8b의 업그레이드 계획 단계보다 먼저 합칩니다. `cli.py`와 `composition.py`는 명령과 연결을 1개씩 더하는 작은 변경으로 나누고, 단계 시작마다 main에 맞춰 다시 정렬합니다. |
| `custom_addons/*/models/__init__.py`, `workflow_contract.py`, `pack_schedule.py` | P2(API import), P3~P5(새 모듈과 workflow) | P8a는 등록 줄 1개와 준비 단계 검사만 바꿉니다. 새 모듈은 P8a 2단계가 합쳐진 뒤 같은 등록 줄을 씁니다. |
| 역할 템플릿의 조각 선택 서비스 함수 | P2(역할 템플릿), P3(조각 4개) | P3가 끝난 뒤 P8a 2단계의 조각 작업을 합니다(4.1절). 서비스 함수의 검사 1곳만 바꿉니다. |

## 8. 롤백 전략

이 계획은 DB 표, 화면, 데이터 파일, 템플릿을 바꾸지 않습니다. 따라서 되돌릴 고객 자료와 템플릿이 없고, 단계마다 커밋을 되돌리면 됩니다. control DB의 표도 바꾸지 않으며, 저장된 인수 점검 기록은 key가 같으므로 되돌린 뒤에도 그대로 읽힙니다.

| 단계 | 되돌릴 파일 | 되돌릴 자료와 템플릿 | 백업 |
|---|---|---|---|
| 1단계 | 신규 파일 삭제: `custom_addons/agentic_smb/bundle_contract.py`, `custom_addons/*/bundles/*.json` 3개, `saas/domain/bundle_declaration.py`, `saas/infrastructure/addon_bundle_declarations.py`, 새 시험과 견본 폴더 | 없음 | 필요 없음 |
| 2단계 | `custom_addons/*/models/__init__.py`의 등록 줄, `bundle_facts.py` 3개, `bundle_setup.py`, 임시 script 2개, 새 Odoo 시험과 `tests/__init__.py`의 import, 역할 템플릿 조각 검사의 변경 | 없음(모델과 화면을 바꾸지 않으므로 `-u`가 필요 없음) | 필요 없음 |
| 3단계 | 3단계 커밋 전체: `saas/config/bundles.json`, `service_roles.json`, `package.py`, `acceptance.py`, `odoo_shell_admin.py`, 일반 script로 바꾼 `acceptance_facts.py`와 `run_setup.py`, `service_assignments.py`와 wrapper, `workflow_contract.py`, `pack_schedule.py` | 없음. 상수와 예전 형식의 판매 목록이 복원됩니다. | 필요 없음 |
| 4단계 | `tool_pack_catalog_json.py`의 생성 함수, `cli.py`의 명령, `upgrade.py`의 `modules_to_update`, `upgrade_cell.py`, `dtos.py`, `composition.py`의 `upgrade_modules` 설정 복원 | 없음. `tool_packs.json`의 내용은 생성 전후가 같습니다. | rehearsal은 복사본에서만 실행하므로 필요 없음 |
| 5단계 | 예시 시험, 문서 2개, Docker 허용 목록 변경 | 없음 | e2e는 임시 DB만 만들고 끝나면 지웁니다. |

## 9. 진행 현황

- 1단계 선언 계약과 선언 파일: 로컬 완료
- 2단계 Odoo 쪽 등록: 로컬 완료
- 3단계 읽는 쪽 바꾸기와 상수 삭제: 로컬 완료. 기존 파일 형식용 판정과 설치 경로를 유지했습니다.
- 4단계 도구 묶음 정보 생성과 업그레이드 모듈 계산: 로컬 완료
- 5단계 예시 묶음 시험, e2e, 문서: 로컬 완료
- 전체 5단계를 로컬에서 확인했습니다.
- 기준 시험 수(P2 완료 커밋에서 측정): 시작 전

## 10. 메모와 배운 점

- 1단계에서 코어, POS, 재고 보충의 묶음 선언 3개를 만들었습니다. 가능한 패키지 13가지와 매장 상태 7가지에서 기존 방식과 새 방식의 점검 항목, 판정, 문구가 일치했습니다. 비교 값은 `saas/tests/fixtures/acceptance_parity.json`에 저장했습니다.
- 2단계에서 P3의 POS 대응 이전을 검증한 합성 DB로 사업장 2곳의 사실 8개를 비교했습니다. 두 읽기 방식의 결과와 실행 전후 DB 지문이 같았습니다. 대표 역할 설치를 두 번 요청해도 중복 기록이 없었고, 모르는 설치 단계는 거절했습니다. ‘오늘’의 화면 조각도 모듈 선언에 연결했습니다.
- 3단계에서 판매 목록을 묶음 ID와 선언 모듈을 참조하는 형식으로 바꿨습니다. 가상 재고 보충의 실제 모델 검증 때 그 선언으로 계산한 인수 점검도 통과했습니다. 이전 인라인 목록이 쓰는 상수와 판정 경로 일부는 호환용으로 남아 있습니다.
- 4단계에서 `tool-packs-render --check`로 도구 묶음 파일이 생성 결과와 바이트 단위로 같은지 확인했습니다. 갱신은 DB에 이미 설치된 판매 묶음의 모듈을 계산합니다. CLI와 갱신 검사 147개가 통과했습니다.
- 추가 구성 뒤 패키지 1,512가지와 상태 7가지에서 기존 방식과 선언 방식의 판정이 일치했습니다. 실제 로컬 Odoo에서 세무사 자료 전달 묶음이 돈 관리 묶음을 포함했고, 두 읽기 방식의 한국 장부 사실과 설치 결과가 일치했습니다. 한국 기본 세금과 세무사 자료 시험 생성의 인수 점검이 통과했습니다. 묶음 추가와 갱신 절차를 납품 문서에 적었습니다.

## 11. 미확인 항목

설계 문서 11절 가운데 이 계획과 관련된 것은 다음과 같습니다.

- 설계 문서와 이 계획은 코드 읽기만으로 썼습니다. Odoo, 시험, worker, 모델을 실행하지 않았습니다.
- 6절의 기간 추정과 실제 모델 비용 추정은 측정 값이 아닙니다.

이번 조사에서 확인하지 못한 것은 다음과 같습니다.

- P0~P3가 만들 이름(등록 함수 이름, `API_VERSION`의 위치, lab 거절 오류의 종류와 위치, 역할 템플릿의 조각 항목, 조각 4개의 키, 결정 원본 5개의 이름)은 아직 코드에 없습니다. 이 계획의 이름은 설계 문서와 근거 q6 4.1절, 4.2절, 4.4절의 제안을 따랐습니다(4.2절에서 다시 확인).
- 사실 script에서 첫 줄(`SET TRANSACTION READ ONLY`)을 뺀 원문을 `TransactionCase` 안에서 실행할 때, savepoint 처리와 오류 보고가 `odoo-bin shell`에서와 같게 동작하는지(시험 2.5의 전제).
- 전용 셀이 공유 셀과 다른 모듈 폴더를 쓸 때, `provider_addon_dirs`로 읽은 선언이 그 셀의 모듈과 같은지(D18). 지금 셀 목록에는 공유 셀 1개만 있습니다(`saas/config/cells.json:2-11`).
- `website`가 있는 growth 템플릿에서 계산된 목록(`agentic_smb_pos_sales` 포함)으로 `-u`를 실행할 때 실패하는지. 알려진 실패는 모듈이 새 화면을 더할 때의 `visibility` 열 문제이므로(`docs/implementation/saas-agent-platform/operations-runbook.md:208`), 새 화면이 없는 이 계획에서는 실패하지 않을 것으로 판단하며, 4단계의 rehearsal로 확인합니다.
- P2가 런타임을 `smb_runtime/`으로 옮긴 뒤, 같은 process에서 control plane을 부르는 경로(`dev/smb_os/tenant_runtime.py:177-188`, 근거 q6 2.4절)가 wrapper `schedule_assignments`, `monitor_assignments`를 그대로 부르는지.
- 실제 고객이 없으므로, 저장된 인수 점검 기록과의 비교는 시험 견본과 e2e의 임시 DB에서만 확인합니다.

## 12. 설계 문서와 다른 점

1. **판매 목록의 참조 줄.** 설계 5.17절 3번은 참조 줄을 `{"id": ..., "declared_by": "<모듈>"}`로 적습니다. 이 계획은 선택 항목 `required`를 참조 줄에 더 허용합니다(D10). `platform.core`의 필수 여부는 판매 결정이므로 선언이 아니라 판매 목록에 두는 것이 맞다고 판단했습니다(`bundles.json:6`). 설계 문서 5.17절 3번에 '필수 여부는 판매 목록에 남는다'를 더하기를 제안합니다.
2. **설치 단계의 순서.** 근거 q6 4.2절은 '판매 목록의 묶음 순서, 그다음 선언 순서'가 지금 `SETUP_STEPS` 순서를 다시 만든다고 적었습니다. 그러나 `bundles.json:19`, `:34`의 순서로는 `warehouse`가 `company_currency_krw`보다 먼저 나오고, 지금 실행 순서는 `SETUP_STEPS` 순서입니다(`package.py:29`, `:303`). 따라서 이 계획은 단계를 구현하는 선언의 `provides_setup` 순서를 씁니다(D7). 설계 문서 5.17절 1번의 '설치 단계'를 '필요한 설치 단계(`setup`)와 구현하는 설치 단계(`provides_setup`)'로 나눠 적기를 제안합니다.
3. **업그레이드 모듈 계산의 기준.** 설계 5.17절 6번은 '그 고객에게 설치된 묶음 선언의 `modules`에서 계산'한다고 적습니다. 템플릿과 요금제 고객에게는 패키지가 없고(`upgrade_cell.py:87-92`), 패키지에서 뺀 묶음의 모듈은 지우지 않고 잠근 채 남기므로(`change_package.py:1-4`), 이 계획은 '판매 목록이 가리키는 선언의 `modules` 가운데 갱신 직전 DB에 설치된 모듈'로 계산합니다(D16). 설계 문서의 문장을 이 기준으로 고치기를 제안합니다.
4. **상시 service 배정.** 설계 6절의 P8a 항목에는 service 배정이 없지만, 5.17절 1번의 선언 항목(자동 실행 역할, 상시 service)과 진단 문서 I12('상시 서비스 배정', `diagnosis-20261120.md:180`)에 있어 이 계획에 넣었습니다(D12). 6절 P8a 항목에 '상시 service 배정의 일반화'를 더하기를 제안합니다.
5. **런타임 준비 단계 수집기.** 근거 q6 4.2절은 런타임 쪽 등록부(`smb_runtime/preparations.py`)도 제안하지만, 이 계획은 런타임 수집기를 바꾸지 않습니다(1.3절). 수집기는 새 동작 코드이고, P2가 같은 파일을 `smb_runtime/`으로 옮기기 때문입니다. 설계 문서 5.17절에는 이 내용이 없어 고칠 문장은 없습니다.
6. **같음 검사 시험의 줄 번호.** 설계 5.17절 3번은 `saas/tests/integration/test_real_plans.py:102-124`를 가리키지만, 실제 시험은 `:100-122`(클래스 `ToolPackConfigTest`, `:90-136`)입니다. 설계 문서의 줄 번호를 고치기를 제안합니다.
