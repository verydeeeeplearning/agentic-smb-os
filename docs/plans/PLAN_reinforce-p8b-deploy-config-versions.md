# 구현 계획: P8b 배포·운영 자동화와 구성 자료 버전

**상태**: 진행 중
**시작일**: 시작 전
**최종 수정일**: 2026-11-20
**상위 문서**: [구현 설계](../design/b2b-custom-package/implementation-design-20261120.md) 6절 P8b, [보강 계획 목록](PLAN_reinforce-index.md)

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

이 계획은 설계 문서 5.19절 2~4번(모듈 버전 규칙, 업그레이드 순서 판단, service 정의)과 5.18절(고객 구성 자료의 버전, E17)을 구현합니다. 지금 이 4가지는 사람이 기억하거나 손으로 하는 일입니다.

- **모듈 버전.** 커밋 `de8cd22e`는 `custom_addons/agentic_smb_replenishment/models/approval.py`를 바꿨지만 manifest 버전(`__manifest__.py:5`, `20.0.10.0.0`)을 올리지 않았습니다. 버전을 검사하는 코드가 없고, 제품 모듈 3개에 `migrations/` 폴더가 없습니다.
- **업그레이드 순서.** 규칙 3가지가 절차서의 문장으로만 있습니다. `res.partner`나 `res.users`에 저장 항목을 더하면 지금 코드로 먼저 정지해야 하고(`docs/implementation/b2b-custom-package/delivery-runbook.md:114-121`), `website`가 있는 DB에 화면을 더하면 `-u base`가 필요하며(`docs/implementation/saas-agent-platform/operations-runbook.md:208`), 모델이나 화면을 바꾸면 템플릿을 먼저 갱신해야 합니다(`delivery-runbook.md:410`). 반면 `upgrade-cell`은 운영자가 준 모듈 목록을 그대로 실행합니다(`saas/infrastructure/cli.py:385-387`).
- **service.** 저장소에 service 관리자 정의가 없고(`delivery-runbook.md:395`), 예약 백업이 운영체제 스케줄러에 등록되지 않아 36시간 뒤 `backup_missing` 경보가 나옵니다(`operations-runbook.md:202`).
- **구성 자료.** 고객 구성 자료의 목록, revision, 요약이 없습니다. 업그레이드는 데이터 표의 행 손실만 확인합니다(`saas/application/upgrade_cell.py:142-147,167-171`). 따라서 업그레이드 뒤에 구성 자료가 가리키는 항목이 사라져도 업그레이드는 성공으로 끝납니다.

### 1.2 목표

1. **모듈 버전 규칙.** 제품 모듈의 `models/`, `views/`, `data/`, `security/`, `bundles/`가 바뀌었는데 manifest 버전이 오르지 않았거나, 저장 항목이 없어졌는데 `migrations/<새 버전>/`이 없으면 명령 `module-versions-check`와 P0의 CI가 실패합니다.
2. **업그레이드 순서 판단.** 규칙 3가지를 domain 함수 `plan_upgrade`로 적고, git 차이를 읽는 어댑터와 명령 `upgrade-plan`을 둡니다. `upgrade-cell --plan`은 계획대로 고객별 모듈을 갱신하거나 시작 전에 거절합니다.
3. **service 정의.** `cells.json`에 셀별 service를 적고, 명령 `services-render`가 systemd와 Windows 작업 스케줄러 정의를 만들어 냅니다. 설치는 U15 뒤에 합니다.
4. **구성 자료의 버전.** 코어에 `smb.config.item`, 변경할 수 없는 `smb.config.revision`, 검사 함수 등록 구조를 두고, 읽기 전용 script `config_summary.py`의 요약을 control plane이 `delivery_snapshots`에 남깁니다. 업그레이드 전후 비교에서 무효 항목이 생기면 실패합니다.
5. **구조 시험 확장.** saas 구조 시험이 하위 폴더도 검사하게 고칩니다(설계 4.3절). 이번 조사에서 아직 되지 않았음을 확인했습니다(2절).

### 1.3 범위 밖

| 내용 | 맡는 곳 |
|---|---|
| CI 파일 만들기, Docker 실행기의 고정 모듈 목록 바꾸기(설계 5.19절 1번) | P0. 이 계획은 CI에 `versions` 작업만 더합니다. |
| `upgrade-cell`의 기본 모듈 목록을 묶음 선언에서 계산(설계 5.17절 6번) | P8a. `upgrade-plan`은 P8a 결과가 있으면 그 계산을 씁니다(4.2절). |
| service 정의의 설치와 시작, 새 코드를 셀에 두는 배포 명령 | U15 뒤의 별도 작업, 이후 작업. |
| `website` DB의 `-u <모듈>` 실패 원인 조사 | 이후 작업. 그전까지 `-u base`를 규칙으로 씁니다(q6 4.3절). |
| 자료 형식(P4), `smb.flow`(P5), 업무 규칙(P3) 종류의 검사 함수 | 각 계획. 이 계획은 구조와 시작 시점의 종류만 다루고, 더하는 방법을 6절 4단계에 적습니다. |
| 납품 화면에서 업그레이드 계획 보기, 백업 암호화와 원격 복사 | P8c, 이 보강 계획 밖. |

### 1.4 성공 기준

- [ ] 시험용 브랜치에서 `custom_addons/agentic_smb_replenishment/models/` 아래 파일 1개만 바꾸고 버전을 그대로 두면 CI의 `versions` 작업이 실패하고, 버전을 올리면 통과함(시험용 변경은 병합하지 않음).
- [ ] 같은 명령을 `fb46f071..de8cd22e`에 실행하면 `agentic_smb_replenishment`를 '버전을 올리지 않은 변경'으로 보고함.
- [ ] 저장 항목을 지운 변경에 `migrations/<새 버전>/`이 없으면 실패하고, 있으면 통과함.
- [ ] `upgrade-plan`이 3가지 규칙의 경우를 모두 맞게 판단함: `res.users` 저장 항목 추가는 '먼저 정지', `website`가 있는 고객의 화면 추가는 `-u base`, 없는 고객은 `-u <바뀐 모듈>`, 모델이나 화면 변경은 '템플릿 먼저', Python만 바뀐 변경은 템플릿 단계 없음.
- [ ] `upgrade-cell --plan`이 '먼저 정지'가 필요한 고객이 운영 중이면 아무것도 바꾸지 않고 거절함.
- [ ] `services-render`가 systemd와 Windows 두 형식으로 같은 service 목록의 정의를 만들고, 백업 정의가 하루 1회 `scheduled-backups --verify`를 부름(설치하지 않음).
- [ ] 구성 자료의 revision은 고칠 수도 지울 수도 없고, 서비스 함수로만 생기며, 권한이 없는 사용자의 요청은 거절됨.
- [ ] `config_summary.py`가 읽기 전용 transaction에서 종류별 건수, revision 수, 해시 요약, 사용자 정의 항목과 모델 수, 무효 항목 수를 돌려줌.
- [ ] `provision`, `package-apply`, `upgrade-cell`(연습과 실제)이 `delivery_snapshots`에 요약을 남기고, `package-show`가 마지막 요약을 보여 줌.
- [ ] 업그레이드 뒤에 무효 항목이 생기면 연습은 `rehearsal_failed`, 실제는 `rolled_back`이 됨.
- [ ] saas 구조 시험이 하위 폴더도 검사하고 통과함.
- [ ] 전체 회귀 통과: Odoo(시작 시점 기준 수 이상, Windows와 Docker), `dev/smb_os`(846개 이상), `saas`(1400개 이상), ruff(F, E9) 새 오류 0건.
- [ ] 템플릿 4개를 갱신하고, `docs/implementation/saas-agent-platform/phase6/e2e_operations.py`와 `docs/implementation/b2b-custom-package/stage1/e2e_package.py`가 다시 통과하며 두 실행에서 요약 기록이 남음.

## 2. 조사한 사실 (2026-11-20)

| 항목 | 사실(`경로:줄`) |
|---|---|
| 구조 시험의 범위 | 층의 파일을 `glob('*.py')`로만 읽으므로 하위 폴더를 검사하지 않습니다(`saas/tests/unit/test_architecture.py:26,58,65-66`). 지금 하위 폴더는 `saas/infrastructure/odoo_scripts/` 1개이며, 파일 13개는 Odoo shell 안에서 실행되는 script이고 `__init__.py`가 없습니다. |
| 셀 설정 | 셀 `shared`는 6개 키만 가지고(`saas/config/cells.json:1-12`), 읽는 코드는 정확히 그 키만 받습니다(`saas/infrastructure/cell_catalog_json.py:9,34-35`). `code_version`은 이름표입니다(`saas/domain/cell.py:38`). |
| 업그레이드 실행 | 템플릿은 복사본에서 먼저 갱신한 뒤 제자리에서 갱신하고(`upgrade_cell.py:112-140`), 고객은 id 순서로 정지, 덤프, `-u`, 지문 비교, 재개 또는 복원을 합니다(`upgrade_cell.py:150-200`). 연습은 덤프를 임시 DB에 복원해 갱신합니다(`upgrade_cell.py:203-221`). 고객별 모듈은 요청 모듈과 패키지 전용 모듈의 합입니다(`upgrade_cell.py:87-95`). |
| 업그레이드 요청 | `UpgradeCellRequest`는 `modules`, `tenants`, `rehearse`, `max_failures`, `include_templates`만 가집니다(`saas/application/dtos.py:325-335`). 기본 모듈 목록에 `agentic_smb_pos_sales`가 없습니다(`saas/infrastructure/composition.py:122`). |
| 손실 검사 | 데이터 표 이름 규칙과 행 수만 비교합니다(`saas/domain/fingerprint.py:12-13,74-88`). 포트에 `installed_modules`가 있습니다(`saas/application/ports.py:132-143`). |
| Odoo shell script | `_prelude.py`와 script를 이어 `odoo-bin shell`로 실행하고 표시 줄 뒤의 JSON을 읽습니다(`saas/infrastructure/odoo_shell_admin.py:214-232`). `acceptance_facts.py`는 첫 줄에서 `SET TRANSACTION READ ONLY`를 실행하고, 읽지 못한 부분은 오류 종류만 남깁니다(`saas/infrastructure/odoo_scripts/acceptance_facts.py:1-17`). script 시험은 가짜 `env`로 실행합니다(`saas/tests/unit/test_acceptance_facts_script.py:1-4`). |
| 제어 DB | 표 9개가 있고 `delivery_snapshots`는 없습니다(`saas/infrastructure/postgres_support.py:16-99`). `init-control`이 표를 만듭니다(`cli.py:365-368`). 패키지 명세의 해시는 명세 기록에서 계산되므로(`saas/domain/package.py:158-181`) 요약은 별도 기록에 둡니다(설계 5.18절). |
| manifest와 버전 | `ModuleManifest`에 버전이 없습니다(`saas/domain/plan.py:23-32`). 버전은 `agentic_smb` `20.0.11.0.0`, `agentic_smb_replenishment` `20.0.10.0.0`, `agentic_smb_pos_sales` `20.0.1.3.0`이고(각 `__manifest__.py:5`), 코어의 이벤트용 상수 `VERSION`은 `20.0.10.0.0`으로 manifest와 다릅니다(`custom_addons/agentic_smb/models/control_record.py:19`). |
| `de8cd22e` | 바뀐 Odoo 파일은 `approval_messages.py`, `models/approval.py`, 시험 2개이고, 저장 항목의 변경은 없으며, manifest는 바뀌지 않았습니다(`git show --stat de8cd22e`). |
| Odoo migration | 폴더 이름은 전체 버전(`20.0.1.2.0`)이나 모듈 버전(`1.2.0`)이고, 설치된 버전보다 크고 새 버전 이하인 폴더의 `pre-`, `post-`, `end-` 파일을 실행합니다. `0.0.0`은 갱신마다 실행됩니다(`odoo/modules/migration.py:150-210`). |
| 통제 기록 | `smb.control.record`는 `create`, `write`, `unlink`를 막고 `_make`, `_set`, `_scope`, `_lock`, `_event`를 제공하며 `store_id`가 필수입니다(`control_record.py:125-182`, 필수는 `:132`). 같은 요청 방지는 `lookup`, `remember`입니다(`:105-122`). |
| revision 선례 | `smb.agent.draft.revision`은 `UNIQUE(definition_id, revision)`과 해시를 가지고 `_set`을 거절하며(`custom_addons/agentic_smb/models/agent_builder.py:108-123`), 저장은 `_save`가 revision 비교 후 합니다(`agent_builder.py:42-52`). 제공 workflow는 이 모델을 상속해 `workflow_ref`를 더합니다(`custom_addons/agentic_smb/models/workflow.py:45-54`). |
| 등록 구조 선례 | 도구 묶음 등록부는 process에 하나이고 DB마다 설치 모듈로 거릅니다(`custom_addons/agentic_smb/tool_pack_contract.py:284-335`). |
| service 명령 | 실행 예약(`dev/smb_os/schedule_service.py:282-289`)과 감시(`dev/smb_os/monitor_service.py:74-78`)는 손으로 시작하고, SIGTERM에 정상 종료합니다(`dev/smb_os/tenant_runtime.py:208-211`). gateway, `scheduled-backups`, `prune-backups`, `monitor`는 CLI 명령입니다(`cli.py:42-45,223-239,260-264`). |
| CI | `.github/`에 `workflows/`가 없습니다. CI는 P0에서 만듭니다. |

## 3. 설계 결정 (Clean Architecture 대응)

모듈 버전 규칙, 업그레이드 판단, service 정의, 요약 비교는 control plane(`saas/`)에 두고, 구성 자료 모델과 검사 함수는 코어 모듈에 둡니다.

### 3.1 계층 대응

| 계층 | 구성 요소 | 책임 |
|---|---|---|
| Domain (saas, 표준 라이브러리만) | `saas/domain/module_version.py`(신규), `saas/domain/upgrade_plan.py`(신규, `plan_upgrade`), `saas/domain/cell.py`(변경, `ServiceDefinition`), `saas/domain/config_summary.py`(신규, `ConfigSummary`, `config_differences`) | 버전 규칙, 업그레이드 규칙 3가지, service 허용 값, 요약 비교의 실패 조건. 입출력 없음. |
| Domain (Odoo 모듈 안의 순수 파일) | `custom_addons/agentic_smb/config_contract.py`(신규) | 종류 목록, 내용 해시, 요약 해시, 검사 함수 등록부(설치 모듈로 거름). Odoo를 import하지 않음. |
| Application (saas) | `saas/application/check_module_versions.py`, `plan_upgrade.py`, `render_services.py`, `delivery_snapshots.py`(모두 신규), `upgrade_cell.py`, `provision_tenant.py`, `change_package.py`(변경), 새 port `CodeChangePort`, `ConfigSummaryPort`, `DeliverySnapshotPort`, `ServiceUnitWriterPort` | 순서 조정과 port 호출. git, Odoo shell, 파일 형식을 모름. |
| Application (Odoo) | `smb.config.item`의 서비스 함수 `_track`, `_retire`, `_sync_all`, `_invalid_items`(`custom_addons/agentic_smb/models/config_item.py`, 신규) | 권한 검사, 같은 요청 방지, revision 비교 후 저장, 이벤트. 검사 함수는 등록부로만 부름. |
| Interface Adapters | `saas/infrastructure/git_module_changes.py`, `upgrade_plan_json.py`, `service_units.py`, `odoo_scripts/config_summary.py`(모두 신규), `odoo_shell_admin.py`, `postgres_registry.py`, `cell_catalog_json.py`, `cli.py`, `composition.py`(변경) | 형식 변환만 함. |
| Frameworks & Drivers | git, GitHub Actions, systemd, Windows 작업 스케줄러, Odoo ORM과 shell, PostgreSQL | 바꿔도 domain과 application이 바뀌지 않음. |

### 3.2 주요 결정

| 결정 | 이유 | 감수하는 점 |
|---|---|---|
| 버전 검사는 q6 4.3절의 `tools/` script 대신 saas의 domain 규칙, git 어댑터, CLI 명령으로 만듭니다(판단). | 업그레이드 판단과 git 어댑터를 함께 쓰고, 구조 시험이 이 코드도 검사합니다. | CI가 saas 패키지를 실행합니다. 이 명령은 제어 DB에 접속하지 않습니다. |
| 검사 대상은 `custom_addons/agentic_smb*` 모든 모듈이고, 감시 폴더는 설계의 5개입니다. 버전은 `20.0.a.b.c`의 숫자 순서로 '오름'만 강제하고, 올릴 자리(표나 화면 변경은 부 번호, 코드만은 수정 번호, q6 4.3절)는 권고로 출력합니다(판단). | 새 모듈(`agentic_smb_lab` 등)이 목록 수정 없이 검사됩니다. 설계는 '오르지 않으면 실패'만 정합니다. | 모듈 바로 아래 순수 파일만 바뀌면 버전을 요구하지 않습니다. 이런 파일은 DB를 바꾸지 않습니다. |
| 저장 항목은 AST로 읽습니다. `compute=`나 `related=`가 있고 `store=True`가 없는 항목은 저장 항목이 아닙니다. 항목 삭제, 종류 변경, `_name` 모델 삭제는 `migrations/<새 버전>/`(안에 `pre-`, `post-`, `end-` 파일 1개 이상)을 요구합니다(판단). | Odoo 없이 CI에서 빨리 판단합니다. | 다른 파일의 mixin 항목 등은 놓칠 수 있습니다. 해석하지 못한 파일은 실패(`unreadable`)로 처리합니다. |
| `plan_upgrade`의 규칙은 절차서 그대로입니다. (1) `res.partner`나 `res.users`의 저장 항목 추가: 그 모듈이 설치된 고객은 '지금 코드로 정지, 새 코드 두기, 갱신, 재개'. (2) 새 화면(`ir.ui.view` 기록이나 `<template>`의 새 xml id): `website`가 있는 고객과 템플릿은 `-u base`, 아니면 `-u <바뀐 모듈>`. (3) 모델, 항목, 화면, 데이터, 권한 변경: 템플릿 먼저. | 사람이 기억하던 규칙을 시험할 수 있게 만듭니다(설계 5.19절 3번). | 규칙의 원인은 확인되지 않았습니다(q6 R8). 규칙마다 템플릿 복사본에서 연습합니다. |
| Python만 바뀌고 항목, `models.Constraint`, `_name`, `_inherit`이 그대로인 모듈은 `-u`에서 빼고 '다시 시작만 필요'로 표시합니다(판단). | 업그레이드 시간을 줄입니다(설계 8절). | 판단이 틀리면 `-u`가 빠집니다. 해석하지 못한 파일은 갱신 대상으로 둡니다. |
| 계획 파일에는 git 범위, 변경, 고객별 결과를 적습니다. `upgrade-cell --plan`은 시작할 때 결과를 다시 계산해 파일과 다르면 시작하지 않고, '먼저 정지' 고객이 운영 중이거나 `blockers`가 있어도 시작하지 않습니다(판단). | 계획 뒤에 고객의 모듈이 바뀔 수 있고, 새 코드가 먼저 놓이면 shell이 시작하지 못합니다(`delivery-runbook.md:116`). | 정지, 배포, 재개는 지금처럼 사람이 합니다. |
| `cells.json`의 `services`는 선택 항목이고, `run`은 닫힌 목록(`schedule`, `monitor`, `gateway`, `build`, `backups`, `prune`, `health`)입니다. 정의에는 비밀 값을 넣지 않고 키 파일 경로만 넣습니다. | 기존 셀 파일과 시험을 깨지 않고, 모르는 명령이 정의에 들어가지 않습니다. 설치는 U15와 관리자 권한이 필요합니다. | 새 service 종류는 domain 목록을 고쳐야 합니다. 실제 OS 등록은 U15 뒤에 확인합니다. |
| 구성 자료 모델 2개는 `smb.control.record`를 상속하므로(설계 4.4절 1번) 항목은 사업장 단위입니다. 자기 revision이 있는 종류(제공 workflow, 이후의 규칙, 자료 형식, `smb.flow`)는 내용을 복사하지 않고 원본의 모델, id, revision, 해시만 적습니다. | 원본과 사본이 어긋나지 않고, 요약이 목록과 원본을 대조해 어긋남을 무효로 집계합니다. | 회사 단위 자료(표시 이름)는 사업장 필수와 맞지 않습니다(4.2절, 12절). |
| 항목의 키는 원본의 `public_id`나 코드 이름(예: `workflow_ref`)으로 만들고, 사람 이름, 로그인, 고객이 적은 글을 쓰지 않습니다. 요약은 내용 없이 건수, 해시, 종류, 키, 오류 코드만 돌려줍니다(판단). | 요약은 제어 DB에 남습니다. 고객 자료가 제어 DB로 나가지 않게 합니다(`acceptance_facts.py:1-7`과 같은 원칙). | 운영자는 무효 항목을 고객 DB에서 키로 찾아야 합니다. |
| 기존 자료의 목록은 데이터 파일의 `<function model="smb.config.item" name="_sync_all"/>`로 설치와 갱신 때마다 채우며, 같은 결과를 2번 만들지 않습니다(판단). | 설치와 갱신에서 모두 실행되는 방법입니다. | 갱신 시간이 조금 늘어납니다(5단계에서 측정). |
| 업그레이드 비교의 실패 조건은 무효 수 증가, 항목 수나 revision 수 감소, 갱신 뒤 요약을 읽지 못함입니다. 해시 변경은 기록만 합니다. '전' 요약을 읽지 못하면 마지막 기록을 씁니다. 템플릿은 비교하지 않습니다(판단). | 설계 5.18절의 '무효 항목이 생기면 실패'를 지키고 손실도 막습니다. 해시는 정상적인 이전(P3의 POS 대응 이전)에서도 바뀝니다. 템플릿에는 고객 구성 자료가 없습니다. | 해시만 바뀐 손상은 잡지 못합니다. |
| 고객 환경 생성과 패키지 적용에서 요약을 읽지 못하면 작업은 되돌리지 않고 오류를 담은 기록을 남깁니다(판단). | 요약은 점검 기록이고 생성의 성공 조건이 아닙니다. | 요약 없는 고객 환경이 생길 수 있습니다. |
| 구조 시험은 `rglob`으로 읽고 `saas/infrastructure/odoo_scripts/`만 제외하며, 이 폴더의 파일이 `saas`를 import하지 않는다는 시험을 더합니다(판단). | 이 폴더의 파일은 saas가 import하지 않고 Odoo shell에 넘기는 글입니다. P8c가 하위 폴더를 만듭니다. | 제외 목록이 생깁니다. |

## 4. 의존성

### 4.1 시작 전 확인

- [ ] P2가 완료됨: 공개 API `custom_addons/agentic_smb/api/registries.py`, 역할 지정 모델(설계 5.3절 3번의 `smb.role.assignment`), 제품 런타임 `smb_runtime/`(설계 5.16절 4번)이 있음.
- [ ] P0이 완료됨: `.github/workflows/smb.yml`이 있고 단위 시험과 Docker Odoo 시험이 통과함. 지문이 `x_` 표를 봄.
- [ ] 시작 시점의 시험 기준 수를 집계했음(`de8cd22e`의 Odoo 1042개, `dev/smb_os` 846개, `saas` 1400개에서 P0~P2만큼 늘어남).
- [ ] 격리한 PostgreSQL(포트 54329)이 실행 중임.
- [ ] 사용자 결정 U15는 시작 조건이 아니고 정의 설치 전에 받음. 받기 전에는 설계 추천대로 두 형식을 만들기만 함(설계 10절).
- [ ] 공유 파일 충돌 확인: 이 계획은 `upgrade_cell.py`, `cli.py`, `composition.py`, `ports.py`, `dtos.py`, 코어의 `__manifest__.py`, `api/registries.py`, `models/workflow.py`, P2의 역할 지정 파일을 고침. P8a도 `upgrade_cell.py`, `cli.py`, `composition.py`를 고치므로 병행하면 순서를 정함.

### 4.2 선행 계획의 결과에 따라 다시 확인할 것

| 확인할 것 | 바뀔 수 있는 내용 |
|---|---|
| 시작 시점에 어떤 구성 자료 종류가 있는지(역할 지정 P2, 표시 이름과 업무 규칙 P3, 자료 형식 P4, `smb.flow` P5) | 4단계의 처음 종류. 지금은 제공 workflow(기존 revision)와 역할 지정을 둡니다. P3이 먼저 끝났으면 그 종류도 넣고, 나머지는 각 계획이 '종류 더하기' 방법으로 더합니다. |
| P2의 역할 지정이 자기 revision을 가지는지 | 없으면 `smb.config.revision`에 지정 내용의 해시를 직접 적습니다. |
| 표시 이름 `smb.display.term`이 회사 단위인지(설계 5.3절 7번) | 사업장마다 항목을 만들지, 사업장 없는 항목을 따로 허용할지 정하고 12절에 적습니다. |
| P0의 CI 모양(`versions` 자리, `fetch-depth: 0`)과 지문의 `x_%` 반영 | 1단계의 CI 작업, 요약의 사용자 정의 항목 수를 비교에서 뺄지. |
| P8a의 완료(묶음 선언의 `modules`)와 `bundles/` 폴더 | 끝났으면 고객별 모듈을 '그 고객 묶음의 모듈 가운데 바뀐 것'으로, 아니면 '바뀐 모듈 가운데 설치된 것'으로 계산합니다. |
| P2 뒤의 모듈 이름과 런타임 경로, `upgrade_cell.py`의 변경 | service 정의의 명령 경로, 버전 규칙 대상, 2단계와 5단계의 변경 위치. |
| P3의 첫 `migrations` 작업(설계 5.4절 8번)이 들어갔는지 | 들어갔으면 실제 사례로 시험합니다. 아직이면 P3이 이 규칙을 지켜야 합니다. |
| P4의 `build` worker | `build`는 목록에 처음부터 두지만, `cells.json`에는 worker가 생긴 뒤 적습니다. |

### 4.3 외부

새 Python 패키지는 없습니다. git 명령을 어댑터가 실행하고, systemd와 Windows 작업 스케줄러는 정의 형식으로만 씁니다. Linux나 WSL이 있으면 `systemd-analyze verify`를 쓸 수 있으나 필수가 아닙니다.

## 5. 시험 전략

**TDD 원칙**: 시험을 먼저 쓰고 실패하는 것을 확인한 뒤 구현합니다.

| 시험 종류 | 목표 | 목적 |
|---|---|---|
| saas 단위 시험(domain) | 4개 domain 파일의 분기 전부, 90% 이상 | 규칙의 모든 경우를 Odoo, git, DB 없이 확인 |
| saas 단위 시험(application, infrastructure) | 새 use case 4개, 바뀐 use case 3개, 정의 만들기, 셀과 계획 파일, CLI, 구조 시험. 80% 이상(CLI 70% 이상) | 가짜 port로 순서와 거절 확인 |
| 순수 시험(`dev/smb_os`) | `config_contract.py`, 90% 이상 | 종류 목록, 해시, 등록부의 거름 |
| Odoo 시험(`TransactionCase`) | 구성 자료 모델, 검사 함수, 목록 채우기, 처음 종류. 80% 이상 | 권한 거절, 같은 요청, revision 충돌, 바꿀 수 없음 |
| saas 통합 시험 | git 어댑터(임시 저장소), `delivery_snapshots`(PostgreSQL), 요약 script(`SAAS_RUN_ODOO=1`) | 실제 도구와 맞는지 |
| 실제 실행 확인과 e2e | `upgrade-plan`(실제 커밋 범위), `upgrade-cell --rehearse --plan`(템플릿 복사본), `services-render`, `phase6/e2e_operations.py`, `stage1/e2e_package.py` | 사람이 결과를 읽음. 두 e2e는 실제 모델을 부르지 않음(각 파일 머리말) |
| 화면, hoot, 실제 모델 e2e | 해당 없음 | 화면과 모델 호출을 만들지 않습니다. |
| 전체 회귀 | Windows `smb_os_test`, Docker, `dev/smb_os`, `saas` | 시작 시점 기준 수 유지 |

시험 파일 경로는 6절의 시험 항목마다 적었습니다. saas와 `dev/smb_os` 시험은 `unittest discover`가 찾으므로 등록이 필요 없고, 가짜 저장소는 `saas/tests/fakes.py`에 더합니다. Odoo 시험 `custom_addons/agentic_smb/tests/test_config_versions.py`(신규)는 `custom_addons/agentic_smb/tests/__init__.py`에 `from . import test_config_versions`를 더해야 실행되고, 새 모델 때문에 `smb_os_test`에 `-u agentic_smb`가 1번 필요합니다. 기준 시험 수는 커밋 `de8cd22e`의 Odoo 1042개(Windows와 Docker), `dev/smb_os` 846개, `saas` 1400개이며, 이 계획은 P2 뒤에 시작하므로 4.1절에서 다시 집계한 수를 기준으로 씁니다. 커버리지 목표는 업무 규칙 90% 이상, 자료 접근 80% 이상, controller 성격의 CLI 70% 이상입니다.

## 6. 구현 단계

단계는 5개이고 추정 합계는 15일(약 3주, 판단)입니다. 설계 문서의 추정은 2~3주입니다. 1~3단계는 control plane만, 4단계는 코어 모듈만 바꾸고, 5단계가 둘을 연결합니다.

공통 명령(저장소 루트 기준):

- saas: `.venv-smb-agent/Scripts/python.exe -m unittest discover -s saas/tests -t .`
- `dev/smb_os`: `dev/smb_os`에서 `../../.venv-smb-agent/Scripts/python.exe -X utf8 -m unittest discover -s . -p "test_*.py"`
- ruff: `C:/Users/aquap/AppData/Local/Programs/Python/Python312/Scripts/ruff.exe check --isolated --select F,E9 <바꾼 경로>`(`__init__.py`와 Odoo shell script는 F821, F401 예외)
- 커버리지: `PYTHONPATH=C:/Users/aquap/AppData/Local/Programs/Python/Python312/Lib/site-packages .venv-smb-agent/Scripts/python.exe -m coverage run --branch --source=saas/domain,saas/application -m unittest discover -s saas/tests/unit -t .`

### 1단계: 구조 시험 확장과 모듈 버전 규칙
**목표**: 구조 시험이 하위 폴더도 검사하고, 버전을 올리지 않은 변경과 `migrations/` 없는 저장 항목 삭제를 명령과 CI가 실패로 잡습니다.
**상태**: 로컬 완료
**추정**: 2.5일(판단)

#### RED
- [ ] 시험 1.1: 구조 시험이 층 아래의 모든 `.py`(하위 폴더 포함)를 검사하고, 제외는 `infrastructure/odoo_scripts` 1개뿐이며, 그 폴더의 파일은 `saas`를 import하지 않음. 파일: `saas/tests/unit/test_architecture.py`
- [ ] 시험 1.2: `version_violations`. (a) `models/` 변경에 버전이 같으면 `version_not_raised`, (b) 오르면 통과, (c) 내려가면 `version_lowered`, (d) `tests/`, `README.md`, 모듈 바로 아래 순수 파일만 바뀌면 통과, (e) `views/`, `data/`, `security/`, `bundles/`도 (a)와 같음, (f) 저장 항목 삭제에 `migrations/<새 버전>/`(전체 버전 이름과 모듈 버전 이름 모두 인정, 안에 `pre-`, `post-`, `end-` 파일 1개 이상)이 없으면 `migration_missing`, (g) 다른 버전이나 `0.0.0` 폴더만 있으면 `migration_missing`, (h) 항목 종류 변경과 `_name` 모델 삭제도 (f)와 같음, (i) 새 모듈은 통과, (j) `20.0.a.b.c` 형식이 아니면 `version_format`, (k) 해석하지 못한 파일은 `unreadable`. 위반마다 모듈, 코드, 근거 경로, 권고 자리를 돌려줌. 파일: `saas/tests/unit/domain/test_module_version.py`(신규)
- [ ] 시험 1.3: git 어댑터가 임시 git 저장소에서 모듈별 바뀐 경로, 두 ref의 manifest 버전, 모델별 저장 항목, `migrations/` 폴더를 읽고, 이름 바뀐 파일, 지운 파일, 새 모듈, 지운 모듈을 처리함(git이 없으면 건너뜀). 실제 저장소의 `fb46f071..de8cd22e`에서는 `agentic_smb_replenishment`만 `version_not_raised`(근거 `models/approval.py`)임(두 커밋이 없으면 건너뜀). 파일: `saas/tests/integration/test_git_module_changes.py`(신규)
- [ ] 시험 1.4: `CheckModuleVersions`가 가짜 `CodeChangePort`로 보고서를 만들고, 기준 ref를 읽지 못하면 통과가 아니라 실패함. 파일: `saas/tests/unit/application/test_check_module_versions.py`(신규)
- [ ] 시험 1.5: `module-versions-check --base <ref> [--head <ref>]`가 JSON을 출력하고 위반이 있으면 종료 코드 4이며, 제어 DB에 접속하지 않음. `-`로 시작하는 ref는 거절하고, ref는 인자 목록으로 git에 넘김(`;`가 들어가도 다른 명령이 실행되지 않음). 파일: `saas/tests/unit/test_cli.py`
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 1.6: 구조 시험을 `rglob`과 제외 상수로 바꿈. 파일: `saas/tests/unit/test_architecture.py`
- [ ] 작업 1.7: 규칙. 파일: `saas/domain/module_version.py`(신규)
- [ ] 작업 1.8: port, DTO, use case. 파일: `saas/application/ports.py`, `saas/application/dtos.py`, `saas/application/check_module_versions.py`(신규)
- [ ] 작업 1.9: `GitModuleChangeReader(root, pattern='custom_addons/agentic_smb*')`(`git diff --name-status -M`, `git show <ref>:<경로>`, manifest는 `ast.literal_eval`, 모델은 `ast`). 파일: `saas/infrastructure/git_module_changes.py`(신규)
- [ ] 작업 1.10: 연결과 명령. 파일: `saas/infrastructure/composition.py`, `saas/infrastructure/cli.py`
- [ ] 작업 1.11: P0의 CI에 `versions` 작업을 더함(`fetch-depth: 0`, 기준은 pull request이면 `git merge-base origin/main HEAD`, push이면 `github.event.before`). 파일: `.github/workflows/smb.yml`
- [ ] 작업 1.12: 로컬 브랜치 `p8b-version-trial`에서 `models/` 파일에 주석 1줄을 더해 실패를, 버전을 올려 통과를 확인한 뒤 브랜치를 지움. GitHub CI에서 확인하려면 push가 필요하므로 사용자 승인 뒤에 하고, 그전에는 로컬 결과만 10절에 적음.

#### REFACTOR
- [ ] 위반 코드와 한국어 설명을 한 표로 모음.
- [ ] 코어 `VERSION` 상수(`control_record.py:19`)를 manifest와 맞추고, 같음을 확인하는 순수 시험을 `dev/smb_os`에 더함(판단, P2의 변경을 먼저 확인).
- [ ] `docs/implementation/saas-agent-platform/operations-runbook.md` 5절에 버전 규칙을 적음.

#### 품질 게이트
- [ ] saas 시험과 `dev/smb_os` 시험 통과(기준 수와 새 시험).
- [ ] ruff(F, E9) 새 오류 0건.
- [ ] 커버리지: `module_version.py` 90% 이상, `check_module_versions.py` 80% 이상.
- [ ] Clean Architecture: 넓힌 구조 시험 통과. `subprocess`는 어댑터에만 있음.
- [ ] 보안: 시험 1.5의 ref 거절 경우 통과.

### 2단계: 업그레이드 순서 판단과 명령 `upgrade-plan`
**목표**: `plan_upgrade`가 규칙 3가지를 판단하고, `upgrade-plan`이 계획 파일을 만들며, `upgrade-cell --plan`이 계획대로 갱신하거나 시작 전에 거절합니다.
**상태**: 로컬 완료
**추정**: 3.5일(판단)

#### RED
- [ ] 시험 2.1: 규칙 1. 모듈 M이 `res.users`나 `res.partner`(`_inherit`이 문자열이든 목록이든)에 저장 항목을 더하면 M이 설치된 고객은 `suspend_first`이고 순서는 '지금 코드로 정지, 새 코드 두기, 갱신, 재개'임. 계산 항목, M 자신의 모델의 항목, M이 없는 고객은 해당하지 않음. 파일: `saas/tests/unit/domain/test_upgrade_plan.py`(신규)
- [ ] 시험 2.2: 규칙 2. 새 화면을 더하면 `website`가 있는 고객과 템플릿은 `('base',)`, 없으면 `('M',)`. 기존 xml id의 내용만 바뀌면 `website`가 있어도 `('M',)`. 파일: 같은 파일
- [ ] 시험 2.3: 규칙 3. 모델, 항목, 화면, 데이터, 권한 변경은 `templates_first`, Python만 바뀐 모듈은 `templates_first` 아님과 '다시 시작만 필요'. 파일: 같은 파일
- [ ] 시험 2.4: 규칙 1과 2의 조합, `migration_missing`이 있으면 `blockers`와 `ok=False`, 바뀐 모듈이 없는 고객은 `skipped`, 운영 중이 아닌 고객은 제외(`saas/domain/upgrade.py:28-41`의 기준). 파일: 같은 파일
- [ ] 시험 2.5: git 어댑터가 화면 추가(`<record model="ir.ui.view">`, `<template>`), 화면 변경, 데이터와 권한 변경, `res.users`와 `res.partner`의 저장 항목 추가, 새 모델, 제약 변경을 변경 종류로 돌려줌. 파일: `saas/tests/integration/test_git_module_changes.py`
- [ ] 시험 2.6: `PlanUpgrade`가 셀의 고객과 템플릿마다 `installed_modules`를 읽어 계획을 만들고 다른 셀의 고객은 넣지 않음. 계획 파일은 읽고 쓴 내용이 같고 모르는 키와 형식 버전을 거절함. 파일: `saas/tests/unit/application/test_plan_upgrade.py`(신규), `saas/tests/unit/test_upgrade_plan_json.py`(신규)
- [ ] 시험 2.7: `UpgradeCell`이 계획의 고객별 모듈로 갱신하고(전용 모듈은 지금처럼 더함, `upgrade_cell.py:87-95`), 다음 경우에는 정지, 덤프, 갱신을 한 번도 부르지 않고 거절함: `suspend_first` 고객이 ACTIVE, `blockers` 있음, 다시 계산한 결과가 파일과 다름, 공유 셀에서 `templates_first`인데 템플릿을 뺌. 이미 정지한 고객은 갱신 뒤에도 정지 상태임. 계획 없는 기존 호출은 그대로 동작함. 파일: `saas/tests/unit/application/test_upgrade_cell.py`
- [ ] 시험 2.8: `upgrade-plan --from <ref> --to <ref> [--out <파일>]`, `upgrade-cell --plan <파일>`, `--plan`과 `--module`을 함께 주면 거절. 파일: `saas/tests/unit/test_cli.py`
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 2.9: 변경 종류, `plan_upgrade`, `UpgradePlan`. 파일: `saas/domain/upgrade_plan.py`(신규)
- [ ] 작업 2.10: 변경 종류 읽기. 파일: `saas/infrastructure/git_module_changes.py`
- [ ] 작업 2.11: use case와 `UpgradeCellRequest.plan`. 파일: `saas/application/plan_upgrade.py`(신규), `dtos.py`, `upgrade_cell.py`
- [ ] 작업 2.12: 계획 파일 형식(`schema: 1`, `from`, `to`, 변경, 결과). 파일: `saas/infrastructure/upgrade_plan_json.py`(신규)
- [ ] 작업 2.13: 연결과 명령. 파일: `composition.py`, `cli.py`

#### REFACTOR
- [ ] 규칙의 근거 줄을 domain docstring에 적고, 절차서에 `upgrade-plan` 사용을 더함(`delivery-runbook.md`의 114~121줄 부근, `operations-runbook.md` 5절과 93줄의 모듈 범위).
- [ ] 1단계와 2단계가 같은 변경 DTO를 쓰게 정리함.

#### 품질 게이트
- [ ] saas 시험 전체 통과(기존 `test_upgrade_cell.py` 포함).
- [ ] ruff(F, E9) 새 오류 0건. 커버리지: `upgrade_plan.py` 90% 이상, `plan_upgrade.py`와 바뀐 `upgrade_cell.py` 80% 이상.
- [ ] Clean Architecture: 구조 시험 통과. `upgrade_cell.py`는 계획 DTO만 받음.
- [ ] 보안: 시험 2.7의 거절 4가지 통과.
- [ ] 실제 확인: 실제 범위(예: `ef6802ea..fb46f071`)의 `upgrade-plan` 결과를 사람이 읽고, 템플릿 복사본에서 `upgrade-cell --rehearse --plan`을 1번 실행함(임시 제어 DB, 약 13~20분). 결과를 10절에 적음.

### 3단계: service 정의 만들어 내기
**목표**: `cells.json`의 service 목록으로 `services-render`가 systemd와 Windows 작업 스케줄러 정의를 만들고, 예약 백업 정의로 `operations-runbook.md:202`의 공백을 해결합니다. 설치는 하지 않습니다.
**상태**: 로컬 완료
**추정**: 2일(판단)

#### RED
- [ ] 시험 3.1: `ServiceDefinition`. 이름 규칙과 셀 안 중복 금지, `run`은 닫힌 목록, 계속 실행하는 종류(`schedule`, `monitor`, `gateway`, `build`)는 `at`과 `every_minutes`가 없고, 주기 종류(`backups`, `prune`, `health`)는 둘 가운데 정확히 1개(`at`은 `HH:MM`, `every_minutes`는 5~1440). `backups`는 하루 1번 이상, `monitor`의 `interval_seconds`는 5 이상(`monitor_service.py:78`). `services` 없는 셀은 유효. 파일: `saas/tests/unit/domain/test_cell.py`
- [ ] 시험 3.2: 셀 파일이 `services`가 없어도 있어도 읽히고, service의 모르는 키는 거절됨. 파일: `saas/tests/unit/test_cell_catalog_json.py`
- [ ] 시험 3.3: `RenderServiceUnits`가 셀과 대상으로 정의 DTO(이름 `smb-<셀>-<service>`, 인자 목록, 다시 시작 방식, 주기)를 돌려주고, 모르는 셀, service 없는 셀, 모르는 대상을 거절함. 파일: `saas/tests/unit/application/test_render_services.py`(신규)
- [ ] 시험 3.4: systemd. 계속 실행하는 종류는 `Restart=always`, `KillSignal=SIGTERM`, 임대 60초보다 긴 `TimeoutStopSec`. 주기 종류는 `Type=oneshot`과 `.timer`(`OnCalendar=*-*-* HH:MM:00`과 `Persistent=true`, 또는 `OnUnitActiveSec`). Windows. XML이 `xml.etree`로 읽히고 이름공간이 `http://schemas.microsoft.com/windows/2004/02/mit/task`이며, 계속 실행하는 종류는 `BootTrigger`, `RestartOnFailure`, `ExecutionTimeLimit` `PT0S`, `MultipleInstancesPolicy` `IgnoreNew`, `at`은 `CalendarTrigger`, `every_minutes`는 `Repetition`. 파일: `saas/tests/unit/test_service_units.py`(신규), 기대 파일 `saas/tests/fixtures/services/`(신규)
- [ ] 시험 3.5: 두 형식에 비밀 값이 없고 키 파일은 경로(`SMB_OS_SECRET_KEY_FILE`, gateway의 `--key-file`, `cli.py:264`)로만 나타남. 출력 폴더의 다른 내용 파일은 덮어쓰지 않음. `services-render --cell --target systemd|windows --out --root --python --run-as`가 OS의 service 관리자를 부르지 않음. 파일: `saas/tests/unit/test_service_units.py`, `saas/tests/unit/test_cli.py`
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 3.6: `ServiceDefinition`, `Cell.services`(기본 빈 목록). 파일: `saas/domain/cell.py`
- [ ] 작업 3.7: 선택 키 읽기. 파일: `saas/infrastructure/cell_catalog_json.py`
- [ ] 작업 3.8: `shared`에 service 6개를 적음(판단한 기본값: `schedule` 60초, `monitor` 10초, `gateway` `127.0.0.1:8090`, `backups` 매일 03:00 `scheduled-backups --interval-hours 24 --verify`, `prune` 매일 04:00, `health` 5분마다 `monitor`). `build`는 P4 worker가 생긴 뒤 적음. 파일: `saas/config/cells.json`
- [ ] 작업 3.9: use case, DTO, `ServiceUnitWriterPort`. 파일: `saas/application/render_services.py`(신규), `dtos.py`, `ports.py`
- [ ] 작업 3.10: 두 형식 만들기와 파일 쓰기. `run`과 실행 명령의 대응은 이 파일에만 두고, script 경로는 P2 뒤의 경로를 씀. 파일: `saas/infrastructure/service_units.py`(신규)
- [ ] 작업 3.11: 연결과 명령. 파일: `composition.py`, `cli.py`

#### REFACTOR
- [ ] 절차서의 '등록하지 않았습니다' 문장(`operations-runbook.md:45-48,202`, `delivery-runbook.md:395`)을 '`services-render`로 만들고 U15 뒤에 설치'로 바꿈.
- [ ] 두 형식의 공통 부분을 DTO에서 한 번만 만듦.

#### 품질 게이트
- [ ] saas 시험 전체 통과(기존 `test_cell.py`, `test_cell_catalog_json.py`, `test_list_cells.py` 포함).
- [ ] ruff(F, E9) 새 오류 0건. 커버리지: `cell.py` 90% 이상, `render_services.py`와 `service_units.py` 80% 이상.
- [ ] Clean Architecture: 정의 형식은 infrastructure에만 있음.
- [ ] 보안: 시험 3.5 통과.
- [ ] 실제 확인: 두 형식을 `.local/smb-os/services/`에 만들어 사람이 읽음. Linux나 WSL이 있으면 `systemd-analyze verify`를 실행하고, 없으면 그 사실을 10절에 적음.

### 4단계: 구성 자료 모델과 요약 script
**목표**: 코어에 구성 자료 모델 2개와 검사 함수 등록 구조를 두고, 시작 시점의 종류(제공 workflow, 역할 지정, 4.2절에서 확인한 종류)의 목록을 채우며, `config_summary.py`가 요약을 돌려줍니다.
**상태**: 로컬 완료
**추정**: 3.5일(판단)

#### RED
- [ ] 시험 4.1: 순수 계약. 종류는 `data_format`, `workflow`, `business_rule`, `role_assignment`, `display_name` 5개이고 다른 값은 거절. 키 형식 검사. 키 순서가 달라도 같은 내용이면 같은 해시. 요약 해시는 항목 순서와 무관. 등록부는 같은 종류와 모듈의 두 번째 등록을 거절하고 설치 모듈로 거름. 파일: `dev/smb_os/test_config_contract.py`(신규, `test_tool_pack_contract.py:11`처럼 `sys.path`에 모듈 폴더를 넣음)
- [ ] 시험 4.2: `_track(store, kind, key, payload, schema_version, reason, expected_revision, request_key)`가 revision 1, 2를 만들고 `config.revised` 이벤트를 남김. 오래된 `expected_revision`은 `config_revision_conflict`. 같은 요청 키는 첫 결과를 돌려줌. 같은 내용은 새 revision을 만들지 않음. `_retire`는 revision을 지우지 않음. 파일: `custom_addons/agentic_smb/tests/test_config_versions.py`(신규)
- [ ] 시험 4.3: 거절. 두 모델의 직접 `create`, `write`, `unlink`는 `AccessError`, revision의 `_set`은 `ControlError`. `group_smb_user`만 있는 사용자, 사업장 구성원이 아닌 사용자, 다른 회사 사용자의 `_track`은 거절. 다른 사업장 항목은 사용자 권한의 `search`에 보이지 않음. 파일: 같은 파일
- [ ] 시험 4.4: 검사 함수. 등록한 시험용 함수의 결과가 `_invalid_items()`에 종류, 키, 코드로 나옴. 설치되지 않은 모듈의 함수는 불리지 않음. 예외를 낸 함수의 항목은 `validator_failed`이고 다른 항목은 계속 검사됨. 파일: 같은 파일
- [ ] 시험 4.5: 처음 종류. (a) 제공 workflow를 설치하면(`test_workflow_install.py`의 방식) `workflow` 항목이 생기고 고객 수정의 새 revision마다 항목 revision이 오르며, 원본 해시가 다르거나 `workflow_ref`가 등록부(`workflow_contract.REGISTRY`)에 없거나 도구 묶음이 꺼져 있으면 무효. (b) 역할 지정을 만들면 `role_assignment` 항목이 생기고, 사용자 비활성, 템플릿 없음, 그룹 xml id를 찾을 수 없음, 사업장 비활성이면 무효. 파일: 같은 파일
- [ ] 시험 4.6: `_sync_all()`이 기존 자료의 항목을 만들고 2번 실행해도 새 revision이 없으며, 한 항목이 실패해도 나머지를 처리함. 파일: 같은 파일
- [ ] 시험 4.7: 요약 script를 가짜 `env`로 실행(`test_acceptance_facts_script.py`의 방식). 첫 문장은 `SET TRANSACTION READ ONLY`. 종류별 항목 수, revision 수, 요약 해시, 무효 수와 무효 항목의 종류, 키, 코드, 사용자 정의 항목과 모델 수(`state = 'manual'`), 제품 모듈의 설치 버전을 돌려줌. 구성 자료 모델이 없는 DB는 `unread`에 오류 종류만 적고, 내용 JSON은 어떤 경우에도 출력하지 않음. 파일: `saas/tests/unit/test_config_summary_script.py`(신규)
- [ ] 시험 4.8: 어댑터가 결과를 `ConfigSummary`로 바꾸고 틀린 형식을 거절함. 파일: `saas/tests/unit/test_odoo_shell_admin_unit.py`, `saas/tests/unit/domain/test_config_summary.py`(신규)
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 4.9: 순수 계약. 파일: `custom_addons/agentic_smb/config_contract.py`(신규)
- [ ] 작업 4.10: `smb.config.item`(사업장, 회사, 종류, 키, 상태, 현재 revision 번호와 해시, 원본 모델과 id)과 `smb.config.revision`(항목, 번호, 내용 JSON, 해시, 형식 버전, 작성자, 이유, 시각, `UNIQUE(item_id, number)`), 둘 다 `smb.control.record` 상속. 파일: `custom_addons/agentic_smb/models/config_item.py`(신규), `models/__init__.py`
- [ ] 작업 4.11: `config_validator(kind)` 등록 함수. 파일: `custom_addons/agentic_smb/api/registries.py`
- [ ] 작업 4.12: 읽기는 `group_smb_user`, 쓰기 행 없음, 사업장 구성원과 회사 기록 규칙. 파일: `security/ir.access.csv`, `security/agentic_smb_security.xml`
- [ ] 작업 4.13: 제공 workflow. `DeliveredWorkflowDefinition`에서 `_save`(`agent_builder.py:42`)를 확장해 `workflow_ref`가 있는 정의의 새 revision마다 `_track`을 부름. 처음 설치 경로는 `_save` 뒤에 `workflow_ref`를 정하므로(`workflow.py:72-77`) `_set` 다음에 부름. 검사 함수 등록. 파일: `custom_addons/agentic_smb/models/workflow.py`
- [ ] 작업 4.14: 역할 지정. P2의 지정 서비스 함수가 `_track`을 부르고 검사 함수를 등록함. 파일: P2의 역할 지정 모델 파일
- [ ] 작업 4.15: 목록 채우기와 버전. 파일: `custom_addons/agentic_smb/data/config_backfill.xml`(신규), `__manifest__.py`(데이터 목록과 버전 올림, 1단계 규칙 적용)
- [ ] 작업 4.16: 요약 script, 어댑터, port. 파일: `saas/infrastructure/odoo_scripts/config_summary.py`(신규), `odoo_shell_admin.py`(`read_config_summary`), `ports.py`(`ConfigSummaryPort`), `saas/domain/config_summary.py`(신규)
- [ ] 작업 4.17: `custom_addons/agentic_smb/tests/__init__.py`에 `from . import test_config_versions`를 더함.

#### REFACTOR
- [ ] '구성 자료 종류 더하기'를 `custom_addons/agentic_smb/README.md`에 적음. P3, P4, P5는 이 순서를 따릅니다.
  1. 종류가 계약의 5개 안이면 계약을 고치지 않습니다. 밖이면 계약과 순수 시험을 먼저 고칩니다.
  2. 자기 revision을 만드는 서비스 함수 끝에서 `smb.config.item._track(...)`을 부르고, 내용에는 원본의 모델, id, revision, 해시만 적습니다. 자기 revision이 없는 자료는 내용을 직접 적습니다.
  3. `@config_validator('<종류>')`로 검사 함수를 등록합니다. 검사 함수는 오류 코드만 돌려주고 자료를 바꾸지 않습니다.
  4. 모듈 데이터 파일에 목록 채우기 호출을 더하고 2번 실행 시험을 둡니다.
  5. Odoo 시험에 '기록됨', '무효가 되는 경우', '권한 없는 사용자 거절'을 더합니다.
  6. 모듈 버전을 올리고, `test_config_summary_script.py`에 그 종류의 경우를 더합니다.
- [ ] `_track`의 오류 코드를 `agent_builder.py:51-52`의 revision 충돌 방식과 맞춤.

#### 품질 게이트
- [ ] Odoo 시험 클래스: `.venv-smb\Scripts\python.exe odoo-bin -c .local/smb-os/odoo.conf --http-port 8070 --without-demo=true -d smb_os_test --db-filter '^smb_os_test$' -u agentic_smb --test-tags '/agentic_smb:TestConfigVersions' --stop-after-init --logfile <log>`. 로그의 `0 failed, 0 error(s) of N tests`로 판단함.
- [ ] Windows Odoo 회귀: `.\dev\smb_os\Start-Local.ps1 -Mode test -Modules 'agentic_smb,agentic_smb_replenishment,agentic_smb_pos_sales' -HttpPort 8070`(P2 뒤 모듈이 늘었으면 그 목록), 기준 수 이상, 실패 0.
- [ ] `dev/smb_os`와 saas 시험 통과. ruff(F, E9) 새 오류 0건. 커버리지: `config_contract.py` 90% 이상.
- [ ] Clean Architecture: `config_contract.py`가 Odoo를 import하지 않고, 검사 함수는 등록부로만 불림.
- [ ] 보안: 시험 4.3과 4.7 통과.
- [ ] 실제 확인: `SAAS_RUN_ODOO=1`로 `saas/tests/integration/test_odoo_shell_admin.py`의 새 경우(템플릿 복사본의 요약이 항목 0개, `unread` 없음)를 실행함. 템플릿이 아직 이 버전이 아니면 5단계의 갱신 뒤 실행하고 그 사실을 적음.

### 5단계: 요약 기록, 업그레이드 비교, 전체 회귀
**목표**: 고객 환경 생성, 패키지 적용, 업그레이드(연습과 실제)에서 요약을 `delivery_snapshots`에 남기고, 무효 항목이 생기거나 항목이 줄면 업그레이드를 실패로 처리합니다. 템플릿 갱신, 전체 회귀, e2e를 다시 실행합니다.
**상태**: 구현 및 검증 중
**추정**: 3.5일(판단, 갱신과 회귀 시간 포함)

#### RED
- [ ] 시험 5.1: `config_differences`. 무효 수 증가, 항목 수나 revision 수 감소, 갱신 뒤 구성 자료 부분 `unread`는 실패. 해시만 바뀜과 새 종류는 기록만. '전'이 없으면 비교하지 않았다고 돌려줌. 파일: `saas/tests/unit/domain/test_config_summary.py`
- [ ] 시험 5.2: 고객 환경 생성(계획 방식과 패키지 방식) 뒤 `provision` 기록 1개(고객, 패키지 revision, 셀의 `code_version`, 모듈 버전, 요약). 같은 요청 키의 반복은 기록을 더하지 않음. 요약을 읽지 못하면 환경은 그대로 두고 오류 기록을 남김. 파일: `saas/tests/unit/application/test_provision_package.py`, `test_provision_tenant.py`
- [ ] 시험 5.3: 패키지 적용 뒤 `package_apply` 기록, 적용이 실패해 되돌리면 기록 없음. 파일: `saas/tests/unit/application/test_change_package.py`
- [ ] 시험 5.4: 실제 업그레이드는 고객마다 `upgrade_before`, `upgrade_after`를 남기고, 무효가 늘면 복원해 `rolled_back`이며 차이에 `config: workflow invalid 0 -> 1` 같은 문장이 있음. '전'을 읽지 못하면 마지막 기록을 씀. 템플릿은 요약을 읽지 않음. 연습은 같은 비교로 `rehearsal_failed`가 되고 실제 DB는 바뀌지 않으며 `rehearsal_before`, `rehearsal_after`를 남김. 파일: `saas/tests/unit/application/test_upgrade_cell.py`
- [ ] 시험 5.5: `init-control`이 표를 만들고 2번 실행해도 오류가 없으며, 기록의 추가, 목록, 마지막 기록이 맞고 `event`는 허용 값만 받음. `package-show`가 마지막 기록을 출력함. 기록에 고객 자료 내용이 없음. 파일: `saas/tests/integration/test_postgres_registry.py`, `saas/tests/fakes.py`, `saas/tests/unit/test_cli.py`
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 5.6: `delivery_snapshots`(id, 고객, `event`, 패키지 revision, 코드 버전, 모듈 버전 JSON, 요약 JSON, 오류, 시각)와 저장. 파일: `saas/infrastructure/postgres_support.py`, `postgres_registry.py`, `ports.py`(`DeliverySnapshotPort`)
- [ ] 작업 5.7: 기록 도우미와 비교. 파일: `saas/application/delivery_snapshots.py`(신규), `saas/domain/config_summary.py`
- [ ] 작업 5.8: use case 3개에 연결. 파일: `provision_tenant.py`, `change_package.py`, `upgrade_cell.py`
- [ ] 작업 5.9: 연결과 명령. 파일: `composition.py`, `cli.py`

#### REFACTOR
- [ ] 지문 비교와 요약 비교가 같은 실패 경로(`_DataLost` 방식)를 쓰게 정리함.
- [ ] 절차서에 요약 기록, 무효 구성 자료로 인한 되돌리기와 조치, 기존 제어 DB의 `init-control` 1회 실행을 적음(`delivery-runbook.md`, `operations-runbook.md` 5절).

#### 품질 게이트
- [ ] saas 단위와 통합 시험 통과, `SAAS_RUN_ODOO=1` 통합 시험 통과.
- [ ] 템플릿 갱신: 템플릿 4개를 `pg_dump`로 `.local/smb-os/p8b-backup/templates-<시각>/`에 백업한 뒤 임시 제어 DB로 `upgrade-cell --module base`(약 13~20분). 시간을 10절에 적음.
- [ ] Windows Odoo 회귀(4단계 명령)와 Docker 회귀(`docker compose -f dev/smb_os/docker/compose.yaml run --rm --env "SMB_TEST_MODULES=agentic_smb,agentic_smb_replenishment,agentic_smb_pos_sales" test`, 마지막 JSON 줄로 판단, 모듈 목록은 P0 뒤의 목록), `dev/smb_os` 시험 통과.
- [ ] e2e: `phase6/e2e_operations.py`와 `stage1/e2e_package.py`가 통과하고 `delivery_snapshots` 기록이 남음(두 script에 기록 확인을 더함). 실제 모델은 쓰지 않음.
- [ ] 측정: 요약 읽기로 늘어난 고객 1개의 업그레이드 시간(`TenantUpgrade.seconds`)을 10절에 적음.
- [ ] ruff(F, E9) 새 오류 0건. 커버리지: `config_summary.py` 90% 이상, 바뀐 use case 80% 이상.
- [ ] Clean Architecture: 구조 시험 통과, use case는 port로만 요약과 기록에 접근함.
- [ ] 보안: 시험 5.5의 '고객 자료 내용 없음' 통과.

## 7. 위험 평가

| 위험 | 확률 | 영향 | 대응 |
|---|---|---|---|
| AST 판단이 저장 항목을 놓침(다른 파일의 mixin, 실행 중에 만든 항목) | 중 | 중 | 해석 실패는 실패로 처리하고, 템플릿 복사본 연습과 지문 비교(`upgrade_cell.py:142-147`)가 한 번 더 잡습니다. |
| `plan_upgrade`의 규칙이 실제 원인과 다름(q6 R8) | 중 | 높음 | 근거 줄을 코드에 적고 규칙마다 복사본에서 연습합니다. 계획은 사람이 읽고 실행합니다. |
| `-u base`로 업그레이드가 길어짐(템플릿 4개 773~1,227초, `operations-runbook.md:208-212`) | 높음 | 중 | `website`가 있는 곳에만 쓰고 Python만 바뀐 모듈은 뺍니다(설계 8절의 대응). |
| CI가 기준 커밋을 찾지 못함 | 중 | 낮음 | `fetch-depth: 0`, 찾지 못하면 실패로 처리합니다. |
| 계획 뒤에 고객의 설치 모듈이 바뀜 | 낮음 | 높음 | 시작할 때 다시 계산하고 다르면 거절합니다. |
| 새 코드가 이미 놓였는데 '먼저 정지'가 필요함 | 중 | 높음 | 계획이 거절 사유로 보여 주고, 절차서 순서(`delivery-runbook.md:116-121`)를 따릅니다. |
| 정의가 실제 OS에서 등록되지 않음(설치하지 않음) | 중 | 중 | U15 뒤 설치 작업에서 1번 등록해 확인합니다. |
| Windows 작업 종료는 SIGTERM을 보내지 않아 임대가 반납되지 않음 | 높음 | 낮음 | 임대는 60초 뒤에 해제됩니다(`delivery-runbook.md:390`의 5번). 절차서에 적습니다. |
| 요약 읽기(고객마다 shell 2번)로 업그레이드가 길어짐 | 높음 | 중 | 고객만 비교하고 5단계에서 측정합니다. 크면 '전'을 마지막 기록으로 대신하는 방법을 검토합니다. |
| 다른 계획이 `_track`을 빠뜨려 목록과 원본이 어긋남 | 중 | 중 | 요약이 어긋남을 무효로 집계합니다. README의 순서와 종류별 시험을 요구합니다. |
| 목록 채우기나 검사 함수의 실패가 모듈 갱신을 막음 | 낮음 | 중 | 항목마다 savepoint를 쓰고 실패 항목은 무효로 남깁니다. |
| 회사 단위 표시 이름과 사업장 필수가 맞지 않음 | 높음(P3 뒤) | 낮음 | 그 종류를 더할 때 정합니다(4.2절, 12절). |
| P8a와 같은 파일을 함께 고침 | 중 | 중 | 병행할 때 단계 순서를 정하고 두 계획의 시험을 모두 실행합니다. |
| 고객 자료가 제어 DB로 나감 | 낮음 | 높음 | 요약에 건수, 해시, 종류, 키, 코드만 넣고 시험 4.7, 5.5로 확인합니다. |

## 8. 롤백 전략

| 단계 | 되돌릴 파일 | 되돌릴 자료와 백업 |
|---|---|---|
| 1단계 | `test_architecture.py`, `module_version.py`, `check_module_versions.py`, `git_module_changes.py`, `ports.py`, `dtos.py`, `cli.py`, `composition.py`의 해당 부분, CI의 `versions` 작업, 1단계 시험 | 자료 변경 없음. 시험용 브랜치는 지움. |
| 2단계 | `upgrade_plan.py`, `plan_upgrade.py`, `upgrade_plan_json.py`, `upgrade_cell.py`와 `dtos.py`의 계획 부분, 절차서 문장, 2단계 시험 | 연습은 복사본에서만 하므로 자료 변경 없음. 계획 파일은 지움. |
| 3단계 | `cell.py`의 service 부분, `cell_catalog_json.py`, `cells.json`의 `services`, `render_services.py`, `service_units.py`, `saas/tests/fixtures/services/`, 절차서 문장 | 설치하지 않으므로 OS에 남는 것 없음. `.local/smb-os/services/`를 지움. |
| 4단계 | `config_contract.py`, `models/config_item.py`, `models/__init__.py`, `models/workflow.py`, P2 역할 지정 파일의 호출, `api/registries.py`의 등록 함수, 권한 파일 2개, `data/config_backfill.xml`, `__manifest__.py`, `config_summary.py`, `odoo_shell_admin.py`, 시험 | `smb_os_test`의 새 표는 시험 DB를 다시 만들어 없앰. `smb_os_dev`에는 `-u`하지 않음. |
| 5단계 | `postgres_support.py`, `postgres_registry.py`, `delivery_snapshots.py`, `provision_tenant.py`, `change_package.py`, `upgrade_cell.py`의 요약 부분, `config_summary.py`의 비교, `cli.py`, e2e의 기록 확인, 절차서 문장 | `delivery_snapshots`는 옛 코드가 읽지 않으므로 남겨도 됨(지우려면 임시 제어 DB에서만 `DROP TABLE`). 템플릿은 `.local/smb-os/p8b-backup/templates-<시각>/`의 백업으로 복원. |

## 9. 진행 현황

| 단계 | 진행률 |
|---|---|
| 1단계: 구조 시험 확장과 모듈 버전 규칙 | 로컬 완료 |
| 2단계: 업그레이드 순서 판단과 명령 `upgrade-plan` | 로컬 완료 |
| 3단계: service 정의 만들어 내기 | 로컬 완료 |
| 4단계: 구성 자료 모델과 요약 script | 로컬 완료 |
| 5단계: 요약 기록, 업그레이드 비교, 전체 회귀 | 로컬 완료 |

전체 5단계를 로컬에서 확인했습니다.

## 10. 메모와 배운 점

- 1단계에서 중첩 폴더까지 구조 시험이 확인하도록 고쳤습니다. Git 커밋에서 저장 항목의 형식 변경과 새 버전의 이전 파일 누락을 검출했습니다. GitHub 실행은 보류했습니다.
- 2단계에서 실제 커밋 범위 `ef6802ea..fb46f071`를 읽어 재고 보충 모듈의 버전 미상승을 찾았습니다. 해당 파일을 적용했을 때 아무 갱신 없이 종료 코드 2를 받았습니다. `3664210b..3da556fe`는 당시 코드로 만든 코어 템플릿 복사본에서 리허설을 통과했고 원본 지문도 일치했습니다. 준비와 리허설에 44.1초가 걸렸습니다. 결과는 `.local/smb-os/p8b/rehearse.log`에 있습니다.
- 3단계에서 공유 셀 정의 6개의 Linux 파일 9개와 Windows 파일 6개를 생성했습니다. WSL Ubuntu의 `systemd-analyze verify`와 Microsoft Task Scheduler XML 스키마 검사를 통과했습니다. 정의는 `.local/smb-os/services/`의 검증 폴더에 저장했습니다. Windows 등록과 실제 서비스 시작은 U15 이후 확인합니다.
- 4단계에서 가상 계정의 역할 지정·철회·재요청과 제공 workflow 편집을 확인했습니다. 해당 Odoo 시험 3개와 7개가 통과했습니다. 코어 복제본의 요약은 기록 0개와 읽기 오류 0개를 반환했고 DB 지문은 그대로였습니다. 근거는 `.local/smb-os/p8b/config-summary-empty.json`에 있습니다. 사업장 범위의 역할 지정은 설치된 모듈의 그룹을 검증합니다. 선택 모듈의 미설치는 오류로 세지 않습니다.
- 2~3단계 이후 SaaS 회귀에서 1,438개를 실행했고 12개가 건너뛰어졌습니다. 4~5단계는 기존 시험과 실제 DB 경로를 중심으로 확인합니다.
- 5단계에서 템플릿 4개를 덤프하고 목차를 확인한 뒤 갱신했습니다. 갱신 시간은 약 780초입니다. 패키지 검증 32개가 통과했고, 실패해 복원된 개정에는 기록이 남지 않았습니다. 운영 검증에서는 템플릿과 고객 복사본의 리허설을 통과했고, 가상 고객에 넣은 구성 오류를 발견해 해당 DB를 복원했습니다. 같은 실행에서 다른 고객이 갱신되는 동안 ‘오늘’ 메뉴 파일과 모듈 정의를 차례로 수정해 임시로 외부 ID를 읽지 못했습니다. 이후 검증은 갱신할 Odoo 소스의 복사본을 고정해 진행합니다.
- 마지막 운영 검증 59개가 통과했습니다. 템플릿 4개와 가상 고객 3곳의 복사본으로 예행했고 원본 지문을 확인했습니다. 잘못된 역할 지정이 생긴 가상 고객 한 곳을 복원하고 원인 제거 뒤 재갱신했습니다. 따로 장애를 만든 가상 고객의 백업을 복원해 Odoo에서 고객 자료를 읽었습니다. 근거는 `.local/smb-os/p8b/e2e-operations-verified.json`입니다.

## 11. 미확인 항목

- 이 계획은 코드 읽기만으로 썼고, 시험, Odoo, 업그레이드를 실행하지 않았습니다(설계 11절 첫 항목).
- `website` DB의 `-u <모듈>` 실패 원인과, `<template>`으로 더한 화면도 같은지, 화면 내용만 바꾸면 실패하지 않는지(`operations-runbook.md:208`).
- Odoo shell이 시작할 때 저장 열을 읽는 모델이 `res.partner`와 `res.users`뿐인지(`delivery-runbook.md:116`). 다른 모델은 규칙에 넣지 않았습니다.
- 데이터 파일의 `<function>`이 `-u base`의 전체 갱신에서도 실행되는지(실행된다고 판단하지만 확인하지 않음).
- `systemd-analyze verify`와 Windows의 `schtasks /Create /XML` 등록. 등록에는 관리자 권한과 U15가 필요합니다.
- 요약 script의 고객당 실행 시간, CI의 실행 시간과 한도(q6 R11).
- P0의 CI 모양, P2의 역할 지정 모델 이름과 경로, revision 유무, 실험 모듈과 런타임 경로. 이 계획은 설계 문서의 이름으로 썼습니다.
- `x_` 항목의 유지 여부(P0에서 시험). 요약의 사용자 정의 항목 수의 의미가 이 결과에 따라 달라질 수 있습니다.

## 12. 설계 문서와 다른 점

- **구성 자료 항목의 단위.** 설계 5.18절은 `smb.config.item`에 '회사, 사업장'을 두고 4.4절 1번은 통제 기록 상속을 정하는데, 이 mixin은 `store_id`가 필수입니다(`control_record.py:132`). 계획은 항목을 사업장 단위로 만들고, 회사 단위인 표시 이름(설계 5.3절 7번)의 처리는 그 종류를 더할 때 정합니다. 설계 5.18절에 이 점을 더하는 것이 맞습니다.
- **구조 시험 수정의 담당.** 설계 4.3절은 담당 계획을 정하지 않았고, 수정은 아직 되지 않았습니다(`test_architecture.py:26,58,65-66`). 이 계획의 1단계에 넣었으며, P8c는 이 수정 뒤에 시작해야 합니다. `infrastructure/odoo_scripts/`를 제외해야 한다는 점도 설계 4.3절에 더하는 것이 맞습니다.
- **코어 버전 상수의 불일치.** 설계 문서에 없는 사실입니다. 이벤트의 `module_version`이 `20.0.10.0.0`으로 기록되지만 manifest는 `20.0.11.0.0`입니다(`control_record.py:19`, `__manifest__.py:5`). 1단계 REFACTOR에서 맞춥니다.
- **판단으로 더한 세부.** 버전 검사의 위치(q6의 `tools/` 대신 saas CLI), Python만 바뀐 모듈의 갱신 제외, 계획 파일의 재계산과 거절, 규칙 2의 템플릿 적용, 요약 비교의 실패 조건은 설계가 정하지 않은 부분을 판단으로 채운 것이며 설계 문장과 충돌하지 않습니다(3.2절).
