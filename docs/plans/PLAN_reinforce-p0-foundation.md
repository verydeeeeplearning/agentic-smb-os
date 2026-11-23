# 구현 계획: P0 기반 점검

**상태**: 로컬 대표 경로 확인, GitHub Actions 통과
**시작일**: 2026-11-20
**최종 수정일**: 2026-11-23
**상위 문서**: [구현 설계](../design/b2b-custom-package/implementation-design-20261120.md) 6절 P0, [보강 계획 목록](PLAN_reinforce-index.md)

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

보강 계획 P1~P8은 두 가지 사실에 의존합니다. 첫째, 고객이 실행 중에 만드는 `x_` 항목과 모델이 업그레이드, 템플릿 복제, 백업과 복원에서 유지되어야 합니다(설계 5.5절, E40). 둘째, 커밋 `de8cd22e` 뒤의 시험 기준이 e2e까지 통과해야 합니다. 그런데 두 사실 모두 아직 확인되지 않았고, 확인 결과를 앞으로 계속 지켜 줄 자동 실행 환경(CI)도 없습니다. 또한 고객 DB에는 한국어 언어팩이 없어서 Odoo 기본 화면이 영어로 보입니다. 따라서 P0은 새 기능을 만들기 전에 이 기반을 시험으로 고정합니다.

현재 상태(사실)는 다음과 같습니다.

- 저장소에는 실행 중에 만든 `x_` 항목을 다루는 통합 시험이 없습니다(설계 3절, 11절, 근거 q6 4.6절). Odoo는 사용자 정의 모델과 항목을 행으로 저장하고 registry를 불러올 때 다시 만들므로(근거 q3 2.5절), 업그레이드와 복원에서 유지될 것으로 추론하지만 실행해 본 적은 없습니다.
- 업그레이드 손실 검사의 표 목록에 `x_%`가 없습니다(`saas/domain/fingerprint.py:12-13`). 또한 손실 검사는 행 수만 비교하므로(`fingerprint.py:74-88`), 표준 표에 추가한 사용자 정의 항목의 열이 사라져도 행 수가 같으면 손실로 보고하지 않습니다.
- 템플릿은 `-i base`로 만들고 `--load-language`를 쓰지 않습니다(`saas/infrastructure/odoo_runner.py:37-38`). 설치 단계는 `company_currency_krw`, `warehouse` 2개뿐입니다(`saas/domain/package.py:29`, `saas/infrastructure/odoo_scripts/run_setup.py:31`).
- CI 정의가 없습니다. `.github/`에는 Odoo 원본의 `ISSUE_TEMPLATE/`과 `PULL_REQUEST_TEMPLATE.md`만 있습니다. Docker 실행기는 모듈 조합 3개만 받습니다(`dev/smb_os/docker/run_tests.py:17-20`).
- 커밋 `de8cd22e`의 메시지는 8단계 점검 34개, 2단계 38개, 4단계 32개를 다시 실행하지 않았다고 적습니다. 다만 작업 트리에는 커밋하지 않은 8단계 재실행 기록이 있습니다(2절).

실제 고객은 아직 없습니다(E4). 따라서 이 계획에서 템플릿과 시험 고객을 다시 만들어도 되돌려야 할 고객 자료가 없습니다.

### 1.2 목표

1. `x_` 항목과 모델이 6가지 경우(`-u agentic_smb`, `-u base`, 템플릿 복제, `pg_dump` 백업과 복원, 손실 검사, growth 템플릿)에서 유지되는지를 통합 시험 `saas/tests/integration/test_custom_fields_survive.py`(신규, `SAAS_RUN_ODOO=1`일 때만)로 확인합니다. 결과는 P4(자료 형식 조정)의 설계 입력이 됩니다.
2. 업그레이드 손실 검사가 `x_` 표의 행 감소와 사용자 정의 항목·모델 수의 감소를 손실로 보고하게 지문(`saas/domain/fingerprint.py`)을 고칩니다.
3. 모든 계획의 시험을 자동으로 실행하는 CI `.github/workflows/smb.yml`(신규)을 만들고, Docker 실행기가 제품 모듈 폴더의 임의 부분 집합을 받게 합니다(설계 5.19절 1번).
4. 설치 단계 `korean_language`를 `platform.core`에 추가하고, 템플릿을 만들 때 한국어 언어팩을 불러와, 고객 환경의 Odoo 기본 화면을 한국어로 보이게 합니다(E43, 설계 5.3절 8번).
5. `de8cd22e` 코드의 e2e 기준(8단계 34개, 2단계 38개, 4단계 32개)을 확정하고, P0 변경 뒤에 같은 e2e를 다시 통과시킵니다.

### 1.3 범위 밖

- CI의 모듈 버전 검사 job, 업그레이드 순서 판단 `upgrade-plan`, service 정의(설계 5.19절 2~4번): P8b. 설계 6절 P8b가 버전 규칙을 P8b에 둡니다.
- 실제 모델 e2e를 GitHub에서 수동 실행하는 job(`workflow_dispatch`): P8b 후보(판단). 이 job은 GitHub 비밀 설정과 CI 안의 템플릿 생성이 필요하므로 P0의 1주에 넣지 않습니다(12절).
- `x_` 항목을 만드는 스키마 서비스와 자료 형식 화면: P4. P0은 Odoo의 기본 동작만 시험하며, 시험용 항목은 시험 DB에서만 만듭니다.
- 그룹 이름, 영문 `env._()` 문구, '사업장' 문구의 한국어화(설계 5.3절 7번): P1.
- 확인 대화 상자의 버튼 이름을 속성으로 직접 적는 일(E43 뒷부분): 새 확인 대화 상자를 만드는 계획(P3, P4, P5).
- 설치 단계 `owner_role`, `role_sync`: P2. 계정과목표 단계: P6.
- 패키지 변경이 모듈을 뺄 때 그 모듈 모델의 `x_` 항목(근거 q6 R10): 패키지 변경이 모듈을 뺄 수 있게 하는 계획(아직 없음, 11절).
- `website`가 있는 DB에서 `-u <모듈>`이 실패하는 원인 조사(I13): P8b.
- 모델이 식별자를 잘못 옮겨 적는 문제: P1(설계 5.11절).

### 1.4 성공 기준

- [ ] `test_custom_fields_survive.py`의 6가지 경우가 `SAAS_RUN_ODOO=1`로 실행되어 모두 통과함(건너뜀 0건). 통과하지 못한 경우가 있으면 그 경우의 증상, 원인, 대응이 P4 계획 문서에 적혀 있음.
- [x] `x_` 표의 행 감소와 사용자 정의 항목·모델 수의 감소를 보고합니다. 실제 Odoo에서 행과 항목 삭제를 감지했습니다. 예전 백업 manifest로도 복원 비교가 통과했습니다.
- [x] Docker에서 기존 세 모듈 조합과 코어·POS 판매 조합을 각각 새 DB로 실행했습니다. 빈 목록, 중복, 코어 누락과 제품 밖 이름을 거절하는 시험도 통과했습니다.
- [x] 사용자 요청으로 별도 브랜치에 올려 CI 4개 작업(`lint`, `saas`, `runtime`, `odoo-docker`)이 통과했습니다. `763bafa6` 기준으로 로컬 실행과 검사 수와 판정이 같습니다. P8b의 `versions`도 GitHub에서 통과했습니다. [검증 기록](PLAN_reinforce-index.md#2026-11-23-github-검증)
- [x] Core 복제본에서 `ko_KR`이 활성이고 관리자 언어와 시간대가 `ko_KR`, `Asia/Seoul`임을 확인했습니다. 인수 점검이 통과했고 두 번째 설치 실행은 `unchanged`를 반환했습니다.
- [x] Core, Starter, Growth, Full의 한국어 활성 상태와 표준 메뉴의 한국어 이름을 확인했습니다.
- [ ] 템플릿에서 만든 고객 환경의 Odoo 기본 화면(앱 메뉴, 설정 화면, 확인 대화 상자)이 실제 브라우저의 PC 폭과 375px 폭에서 한국어로 보임.
- [ ] e2e 기준: `de8cd22e` 코드에서 2단계 38개와 4단계 32개가 통과해야 합니다. 8단계 34개는 사용자 결정에 따라 기존 두 파일을 보존하고 로컬 기준으로 사용합니다. P0 변경 뒤 8단계, 2단계, 4단계가 다시 통과해야 합니다. 실제 모델 비용 합계는 10,000 micro USD 이하입니다.
- [ ] 기존 시험 통과: Odoo 1042개(Windows와 Docker), `dev/smb_os` 846개, `saas` 1400개, 그리고 새 시험.
- [ ] 재실행으로 덮어쓴 추적 결과 파일이 의도한 버전으로 남아 있음(`git status`로 확인).

## 2. 조사한 사실 (2026-11-20)

이번에 코드와 저장소에서 직접 확인한 것만 적습니다. 코드, 시험, Odoo는 실행하지 않았습니다. 다만 ruff는 `--no-cache`로 1번 실행해 지적 수를 집계했습니다(파일을 바꾸지 않음).

| 항목 | 사실(`경로:줄`) |
|---|---|
| 기준 코드 | `HEAD`가 `de8cd22e`이고, `custom_addons`, `saas`, `dev` 아래에 커밋하지 않은 코드 변경이 없습니다(`git diff --stat HEAD`). |
| 지문의 표 목록 | 손실 검사 목록은 `smb_%`, `res_partner`, `res_users`, `res_company`, `sale_%`, `account_%`, `stock_%`, `purchase_%`, `pos_%`, `product_%`이고 `x_%`가 없습니다(`saas/domain/fingerprint.py:12-13`). 내용 비교 목록에도 없습니다(`:15`). |
| 지문의 값 | `DataFingerprint`는 표별 행 수, 내용 해시, 설치 모듈, 파일 수와 크기만 가집니다(`fingerprint.py:29-34`). `from_dict`는 5개 키를 모두 요구합니다(`:41-43`). |
| 손실 판정 | `loss_differences`는 목록에 맞는 표의 행 감소, 표 사라짐, 모듈 제거만 보고합니다(`fingerprint.py:74-88`). 열 삭제는 보지 않습니다. |
| 지문 읽기 | `_describe`가 `public`의 모든 표의 행 수를 읽고, 내용 해시는 목록에 맞는 표만 계산합니다(`saas/infrastructure/postgres_tenant_database.py:190-204`). |
| 지문 사용처 | 백업 manifest에 `fingerprint.to_dict()`를 저장하고(`saas/infrastructure/pg_dump_backup.py:69`), 복원 때 `from_dict`로 읽습니다(`:98`). 업그레이드는 템플릿 사본과 고객 DB에서 `loss_differences`를 씁니다(`saas/application/upgrade_cell.py:142-145`, `:164-169`). 복원은 `restore_differences`를 씁니다(`saas/application/restore_backup.py:46`). |
| 복제 | `clone`은 `CREATE DATABASE ... TEMPLATE`과 파일 저장소 복사입니다(`postgres_tenant_database.py:59-96`). 만들고 지울 수 있는 이름은 `smb_os_t_`, `smb_os_bk_`로 시작해야 합니다(`:33`, `:43-47`). |
| 설치 단계 이름 | `SETUP_STEPS = ('company_currency_krw', 'warehouse')`(`saas/domain/package.py:29`). 모르는 단계는 묶음 검사에서 거절합니다(`:78-80`). 실행 순서는 `SETUP_STEPS`의 순서입니다(`:298`, `:303`). |
| 설치 단계 실행 | `STEPS` 대응표(`run_setup.py:31`), 모르는 단계는 오류(`:32-34`), 단계는 다시 실행해도 바뀌지 않아야 함(`:1-3`). |
| 인수 점검의 단계 읽기 | `SETUP` 대응표(`saas/infrastructure/odoo_scripts/acceptance_facts.py:109`), 모르는 단계는 `unread`(`:111-117`). 설치 단계가 있는 묶음마다 `setup_done` 항목이 생깁니다(`saas/domain/acceptance.py:148-149`). |
| 코어 묶음 | `platform.core`는 `modules: ["agentic_smb"]`와 점검 2개만 있고 `setup`이 없습니다(`saas/config/bundles.json:3-9`). |
| 패키지 해시 | 패키지 revision의 해시는 묶음 id 목록 등 명세 기록으로만 계산합니다(`package.py:146-156`, `:178-181`). 따라서 `platform.core`의 `setup`을 바꿔도 저장된 revision의 해시는 바뀌지 않습니다. |
| 설치 단계 실행 시점 | 고객 환경 생성은 빠진 모듈을 설치하고 모듈 구성을 확인한 뒤 설치 단계를 실행하고, 그 뒤에 관리자 비밀번호와 서비스 계정을 만듭니다(`saas/application/provision_tenant.py:133-141`). 패키지 변경도 설치 단계를 다시 실행합니다(`saas/application/change_package.py:98-105`). |
| 템플릿 생성 순서 | `initialize_base`, 회사 국가 설정, 모듈 설치, 모듈 확인, asset 준비 순서입니다(`saas/application/build_plan_template.py:34-38`). 템플릿 이름 목록은 core와 요금제별 템플릿입니다(`saas/infrastructure/composition.py:107`, `:260-262`, `saas/config/plans.json:4,9,13`). |
| Odoo 언어 불러오기 | 모듈을 설치하거나 갱신할 때 설치된 모든 언어의 번역을 불러옵니다(`odoo/modules/loading.py:230-232`). `--load-language`는 `load_language`를 부르고(`loading.py:390-397`), 이 함수는 언어 설치 마법사의 `lang_install`을 실행합니다(`odoo/tools/translate.py:2400-2413`). `lang_install`은 언어를 활성화하고, 설치된 모듈의 번역과 설치되지 않은 모듈의 manifest 문구를 불러옵니다(`odoo/addons/base/wizard/base_language_install.py:35-40`). `_activate_lang`은 활성화만 합니다(`odoo/addons/base/models/res_lang.py:201-209`). |
| 새 사용자의 언어 | 거래처의 언어는 부모, `ir.default`, 환경 언어 순서로 정해집니다(`odoo/addons/base/models/res_partner.py:498-500`). 사용자 문맥의 언어가 설치되지 않은 언어이면 회사 거래처의 언어로 대신합니다(`odoo/addons/base/models/res_users.py:802-813`). |
| 기존 단계 시험 | `RunSetupTest`가 실제 복제본에서 단계를 2번 실행해 확인하고(`saas/tests/integration/test_odoo_shell_admin.py:146-186`), 시험용 shell script는 임시 폴더에 `_prelude.py`와 함께 두고 `SCRIPTS`를 바꿔 실행합니다(`:188-198`). 이 시험들은 `SAAS_RUN_ODOO=1`일 때만 실행되고 Starter 템플릿 이름은 `smb_os_tpl_starter`입니다(`:1-8`, `:27`, `:43`). `SETUP_STEPS`의 값 자체를 확인하는 단위 시험이 있습니다(`saas/tests/unit/domain/test_package.py:61`). |
| 백업 시험 | `pg_dump`와 `pg_restore`는 PATH와 `.local/smb-os/pg-client`에서 찾고, 없으면 건너뜁니다(`saas/tests/integration/test_backup_adapters.py:26-31`, `:160-169`). PostgreSQL은 `127.0.0.1:54329`, 사용자 `smb_os`이며 꺼져 있으면 건너뜁니다(`saas/tests/integration/pg_scratch.py:10`, `:21-29`). |
| Docker 실행기 | 모듈 조합 3개만 허용하고(`run_tests.py:17-20`), 1개일 때와 여러 개일 때 원본 지문의 파일 종류와 기준 폴더가 다릅니다(`:21`, `:25-29`). 여러 모듈이면 모듈별 시험 수를 보고합니다(`:41-45`). PowerShell 실행기는 2개 조합만 받습니다(`dev/smb_os/Test-Docker.ps1:3-4`). 시험 컨테이너는 uid 1000의 `smb` 사용자로 실행되고(`dev/smb_os/docker/Dockerfile`), 출력 폴더 `.local/smb-os/i5/docker-output`만 쓸 수 있으며 내부 망만 씁니다(`dev/smb_os/docker/compose.yaml`). |
| ruff | `--isolated --select F,E9`로 제품 경로 5곳을 검사하면 지적이 259건입니다. 이 가운데 143건은 Odoo shell script(`saas/infrastructure/odoo_scripts/`의 F821 142건, `_prelude.py`의 F401 1건), 112건은 `__init__.py`의 F401입니다. 나머지 4건은 `dev/smb_os/test_inventory_expression.py:12,15`(3건), `dev/smb_os/test_monitor_worker.py:268`(1건)의 쓰지 않는 import입니다. 로컬 ruff 버전은 0.15.0입니다. |
| 의존성 파일 | `requirements.txt`, `dev/smb_os/requirements-addon.lock`, `dev/smb_os/requirements-agent.lock`(Windows 가상 환경에서 `uv pip compile --generate-hashes`로 생성)이 있습니다. |
| 원격 저장소 | `origin`이 GitHub 저장소이고 `upstream`이 Odoo 원본입니다(`git remote -v`). 공개 여부는 확인하지 않았습니다. |
| e2e 결과 파일 | 8단계, 2단계, 4단계 script는 결과를 추적되는 파일에 씁니다(`docs/implementation/b2b-custom-package/stage8/e2e_replenishment.py:77`, `stage2/e2e_delivered_workflow.py:84`, `stage4/e2e_connector.py:67`). |
| 8단계 재실행 기록 | `stage8/result-e2e-replenishment.json`과 `08-customer-replenishment.md`가 커밋되지 않은 채 바뀌어 있습니다(`git status`). 바뀐 8.10절은 보안 수정과 보강 뒤 3번 실행해 3번째에 34개가 모두 통과했고(결정 4회, 호출 12회, 1,824 micro USD), 앞의 2번은 모델이 업무 참조(UUID)를 틀리게 옮겨 적어 실패했다고 적습니다. 결정 11번 가운데 2번에서 이 오류가 있었습니다. |
| e2e 비용 | 8단계는 실제 모델 결정 4회(호출 12회)를 쓰고 결과 파일의 사용액은 1,824 micro USD입니다. 2단계는 실제 모델 run 2번을 쓰고 사용액은 327 micro USD입니다. 4단계는 모델을 부르지 않습니다(각 script의 첫 설명문과 결과 파일). 감시 service 점검 28개는 `de8cd22e` 뒤에 이미 다시 실행해 통과했습니다(`de8cd22e` 커밋 메시지). |
| e2e 전제 | 세 script 모두 `smb_os_tpl_core`를 복제하고, 2단계와 4단계는 그 템플릿이 현재 모듈 코드여야 합니다(각 script 첫 설명문). `de8cd22e`는 Python만 바꾸고 항목이나 화면을 바꾸지 않았습니다(`git show de8cd22e`의 변경 파일에 `fields.` 추가가 없음). |

## 3. 설계 결정 (Clean Architecture 대응)

P0은 Odoo 애드온을 바꾸지 않습니다. 바뀌는 코드는 `saas/`(control plane), `dev/smb_os/`(Docker 시험 실행기, 모듈 선택 규칙, ruff 지적 4건), CI 정의, 시험 파일입니다. `saas/`의 층 규칙은 구조 시험(`saas/tests/unit/test_architecture.py`)이 검사합니다.

### 3.1 계층 대응

| 계층 | 구성 요소 | 책임 |
|---|---|---|
| Domain | `saas/domain/fingerprint.py`(`DataFingerprint`의 새 값 `custom_counts`, `loss_differences`, `restore_differences`), `saas/domain/package.py`(`SETUP_STEPS`), `dev/smb_os/docker_modules.py`(신규, 표준 라이브러리만) | 손실과 복원 판정, 설치 단계 이름의 닫힌 목록, Docker 시험 모듈 선택 규칙 |
| Application | `UpgradeCell`, `RestoreBackup`, `ProvisionTenant`, `ChangePackage`, `BuildPlanTemplate`(모두 바꾸지 않음) | 지문과 설치 단계 목록을 받아 지금 순서대로 실행합니다. port도 바꾸지 않습니다. |
| Interface Adapters | `PostgresTenantDatabase._describe`(사용자 정의 항목·모델 수 읽기), `SubprocessOdooRunner.initialize_base`(`--load-language`), Odoo shell script `run_setup.py`와 `acceptance_facts.py`, `bundles.json`, `dev/smb_os/docker/run_tests.py` | DB와 Odoo의 값을 domain 값으로 바꾸고, domain이 정한 단계를 실행합니다. 판정 규칙을 두지 않습니다. |
| Frameworks & Drivers | Odoo `res.lang`, `base.language.install`, `ir.model`, `ir.model.fields`, PostgreSQL, `pg_dump`, Docker compose, GitHub Actions | 실행 환경. 언어 코드 `ko_KR`은 composition root(`saas/infrastructure/composition.py`)에서 runner에 넘깁니다. |

### 3.2 주요 결정

| 결정 | 이유 | 감수하는 점 |
|---|---|---|
| `x_` 유지 시험은 Odoo 모듈 시험이 아니라 `saas` 통합 시험으로 둡니다. | 업그레이드, 복제, 백업은 control plane 어댑터가 하는 일입니다. 반면 Odoo `TransactionCase`는 트랜잭션을 되돌리므로 `-u`와 DB 복제를 시험할 수 없습니다(근거 q6 4.6절). | 느립니다(Odoo 시작마다 약 1분, `-u base`는 수 분, 판단). CI에서는 실행하지 않습니다(`SAAS_RUN_ODOO` 꺼짐). |
| 시험용 `x_` 기록은 x2many 명령 없이 `create()`를 하나씩 불러 만들고 모듈 xml id를 지정하지 않습니다(E40). | P4의 스키마 서비스가 쓸 방식과 같아야 시험 결과를 P4에 그대로 적용할 수 있습니다. 모듈 xml id가 있으면 업그레이드에서 지워집니다(근거 q3 2.5절). | 관리자가 아닌 사용자의 생성 경로는 P0이 시험하지 않고 P4가 시험합니다(11절). |
| 경우 1, 2, 6은 `x_` 기록이 없는 대조 복제본에서 같은 갱신을 함께 실행합니다(판단). | growth 템플릿에는 `website`가 있어 `-u`가 `x_` 기록과 관계없이 실패할 수 있습니다(memory 'Odoo update fails with website'). 대조 결과가 있어야 실패 원인을 `x_`와 나눌 수 있습니다. | 경우 1, 2, 6의 실행 시간이 약 2배가 됩니다. |
| 지문에 새 값 `custom_counts`(`fields`, `models`: `state='manual'` 행 수)를 두고, 값이 없으면 `None`으로 읽어 비교하지 않습니다. `x_%`를 손실 목록과 내용 비교 목록에 더합니다. | 표준 표의 사용자 정의 열이 사라져도 행 수는 같으므로 행 수만으로는 손실을 찾지 못합니다(`fingerprint.py:74-88`). 기존 백업 manifest에는 새 값이 없으므로(`pg_dump_backup.py:69`, `:98`) 없을 때 비교하지 않아야 복원이 깨지지 않습니다. | 열은 남고 값만 지워진 경우는 손실 검사가 찾지 못합니다. 복원 비교는 `x_` 표의 내용 해시로 찾아냅니다. |
| `korean_language`를 `SETUP_STEPS`의 마지막에 둡니다(판단). | 기존 단계의 실행 순서와 기존 시험의 기대값(`test_package.py:61`, `test_acceptance.py:88`)을 바꾸지 않습니다. 단계 사이에 의존이 없습니다. | `test_package.py:61`의 기대값 1개는 바꿔야 합니다. |
| 설치 단계는 `ko_KR`을 새로 활성화할 때만 번역을 불러오고(`base.language.install.lang_install`, `--load-language`와 같은 경로, `translate.py:2410-2413`), 이미 활성이면 사용자 설정과 기본값만 설정합니다. | 템플릿에 언어가 있으면 고객 환경 생성 시간이 늘지 않습니다(설계 5.3절 8번). | 활성이지만 번역이 비어 있는 DB는 단계가 고치지 않습니다. 그런 DB는 인수 점검 사실(표준 메뉴의 한국어 이름 확인)로 찾아냅니다. |
| 새 사용자의 기본 언어는 `ir.default`(`res.partner`의 `lang='ko_KR'`, `tz='Asia/Seoul'`)와 회사 거래처의 언어로 정합니다. | 서비스 계정과 나중에 만드는 사람 계정은 설치 단계 뒤에 생깁니다(`provision_tenant.py:135-141`). 거래처 언어는 `ir.default`를 따르고(`res_partner.py:498-500`), 사용자 문맥은 회사 거래처의 언어로 대신합니다(`res_users.py:802-813`). | 고객이 다른 언어를 쓰는 사용자를 만들면 그 사용자의 언어를 직접 바꿔야 합니다. |
| 기존 템플릿 4개는 다시 만들지 않고, 백업한 뒤 `--load-language=ko_KR`을 1번 실행합니다. 새 템플릿은 `initialize_base`가 같은 옵션을 씁니다. | `-u base`는 설치된 언어의 번역만 갱신하므로(`loading.py:230-232`) 새 언어를 불러오지 않습니다. 반면 `--load-language`는 설치된 모든 모듈의 번역을 불러옵니다(`translate.py:2400-2413`). 다시 만들기보다 빠르고 모듈 구성이 그대로입니다. | 템플릿마다 사람이 명령을 1번 실행해야 하므로, 명령과 확인 쿼리를 runbook에 적습니다. |
| Docker 실행기의 모듈 선택 규칙을 순수 파일 `dev/smb_os/docker_modules.py`로 분리합니다. 기존 3개 조합의 원본 지문 계산(`run_tests.py:21`, `:25-29`)은 바꾸지 않습니다. | 컨테이너 없이 `dev/smb_os` 단위 시험으로 규칙을 검사할 수 있고, 이전 Docker 기록과 지문을 비교할 수 있습니다. 새 묶음을 더해도 실행기를 고치지 않게 됩니다(설계 5.19절 1번). | 파일 1개가 늘어납니다. |
| CI는 GitHub Actions의 Linux runner로 만들고, action은 commit SHA로 고정하며, `permissions: contents: read`로 두고 비밀을 쓰지 않습니다(판단). | `origin`이 GitHub에 있습니다. 비밀이 없으면 외부 PR의 코드가 실행되어도 빼낼 값이 없습니다. | Windows에서만 생기는 문제는 CI가 찾지 못합니다. Windows 회귀는 계속 로컬에서 실행합니다. |
| lint는 ruff 0.15.0, `F`와 `E9` 규칙으로 하고, `__init__.py`의 F401과 `odoo_scripts/` 폴더의 F821, F401만 예외로 둡니다. 남은 4건은 P0에서 고칩니다. | 공통 지침의 ruff 규칙과 같습니다. Odoo shell script는 실행할 때 `env`, `DATA`, `emit`이 주어지므로 F821이 정상입니다(2절 ruff 행). | 예외 폴더 안의 진짜 오류는 ruff가 찾지 못합니다. 그 script들은 통합 시험이 실행해 확인합니다. |
| e2e 기준은 P0 변경 전(1단계)과 후(6단계)에 확인합니다. 새 결과의 출력 경로는 처음부터 `.local/smb-os/p0/e2e/`로 지정합니다. | 변경 전 기준과 비교해 P0 변경의 영향을 확인할 수 있습니다. 단계 문서가 가리키는 기존 결과도 보존할 수 있습니다. | 실제 모델 비용이 듭니다(상한 10,000 micro USD, 5절). |
| 사용자의 결정에 따라 8단계의 기존 재실행 기록(`de8cd22e`에서 34개 통과)을 1단계의 로컬 기준으로 씁니다. | 같은 코드에서 통과한 기록이 이미 있고, 재실행에는 모델 비용이 듭니다. | 비교 기준은 현재 작업 트리의 두 파일에 있습니다. |
| `platform.core`의 `setup`만 바꾸고 `modules`와 다른 묶음은 바꾸지 않습니다(E53의 예외 범위). | 패키지 revision의 해시는 묶음 id로만 계산되므로 저장된 revision이 무효가 되지 않습니다(`package.py:146-156`, `:178-181`). | 이미 만든 시험 고객은 다음 `package-apply` 전까지 새 인수 점검 항목에서 실패합니다. 실제 고객이 없으므로(E4) 이전 작업을 만들지 않습니다. |

## 4. 의존성

### 4.1 시작 전 확인

- [x] 선행 계획이 없습니다(설계 6절). `de8cd22e`에서 시작했습니다. `git status`에서 `custom_addons`, `saas`, `dev`, `.github`의 변경은 없었습니다.
- [x] 로컬 PostgreSQL(`127.0.0.1:54329`)에서 템플릿 4개를 조회했습니다. 설치된 `agentic_smb`와 `agentic_smb_replenishment`의 버전은 현재 모듈 명세와 같습니다.
- [x] `.local/smb-os/pg-client`에 `pg_dump`와 `pg_restore` 18.0이 있습니다.
- [x] Docker Desktop이 실행 중입니다. Docker 서버 버전은 29.9.2입니다.
- [x] 모델 키 파일 `.local/smb-os/i3/model.env`가 있습니다. 파일 내용은 읽지 않았습니다. 1단계의 실제 모델 실행은 사용자 확인을 받았습니다.
- [x] 작업 트리의 8단계 기록(`08-customer-replenishment.md`, `stage8/result-e2e-replenishment.json`) 두 파일을 보존하고 로컬 기준으로 사용하기로 했습니다.
- [ ] **사용자 결정** U1(첫 업종), U8(영업 대상 규모)을 P0 진행 중에 받음(설계 10절). P0의 작업은 두 결정에 의존하지 않습니다(판단). 이유는 다음과 같습니다. `x_` 시험은 업종과 관계없는 시험용 항목을 쓰고, 경우 6은 `website`가 있는 growth 템플릿을 쓰므로 업종 선택과 관계가 없습니다. 한국어 언어팩은 모든 고객이 한국 고객이라는 사업 모델에 근거하므로(E43) 업종과 규모에 따라 달라지지 않습니다. CI와 e2e 기준은 코드에만 의존합니다. 따라서 결정을 받기 전에도 P0을 시작하고 마칠 수 있습니다. 두 결정은 P0 뒤의 계획(예를 들어 P4의 예시 엑셀, P2의 1인 회사 흐름)에 쓰입니다.
- [ ] GitHub에 push하고 Actions를 실행하는 일, GitHub 설정(Actions 허용, 필수 검사 지정)을 바꾸는 일은 5단계에서 사용자 승인을 받은 뒤에 함. CI 정의를 push하는 순간 workflow 정의와 시험 기록이 GitHub에 남으므로 외부에 공개되는 작업으로 다룹니다.

### 4.2 선행 계획의 결과에 따라 다시 확인할 것

선행 계획이 없으므로 다시 확인할 내용이 없습니다. 반대로 P0의 결과가 바꿀 수 있는 다른 계획의 내용은 다음과 같습니다.

- P4: 6가지 경우 가운데 통과하지 못한 경우가 있으면 P4의 스키마 서비스 설계(E40)와 업그레이드 전 점검을 바꿔야 합니다. P0은 그 결과를 P4 계획 문서([PLAN_reinforce-p4-data-format.md](PLAN_reinforce-p4-data-format.md))의 4.2절(P0 결과별 대응 표)에 적습니다.
- P1~P8: CI가 생기면 모든 계획의 품질 게이트에 'CI 통과'를 더합니다. 새 묶음 모듈은 Docker 실행기를 고치지 않고 `SMB_TEST_MODULES`로 실행합니다.
- 템플릿을 갱신하는 모든 계획: 템플릿에 `ko_KR`이 활성이므로, 이후 `-u base`가 한국어 번역도 함께 갱신합니다. 갱신 시간이 늘 수 있으므로 P0에서 측정한 시간을 기준으로 씁니다.
- P8b: CI 위에 모듈 버전 검사 job(`versions`)을 더합니다. P0의 job은 얕은 checkout(`fetch-depth: 1`)을 쓰므로, 기준 커밋이 필요한 `versions` job은 자기 checkout에서 `fetch-depth: 0`을 씁니다(P8b 계획의 작업 1.12).

### 4.3 외부

새 Python 패키지는 없습니다. CI에서 쓰는 외부 구성은 다음과 같습니다.

- GitHub Actions: `actions/checkout`, `actions/setup-python`(commit SHA로 고정).
- PostgreSQL 18 이미지: `dev/smb_os/docker/compose.yaml`과 같은 digest.
- PostgreSQL 공식 apt 저장소의 `postgresql-client-18`: 서버가 18이므로 같은 버전의 `pg_dump`가 필요합니다(7절).
- ruff 0.15.0(pip, 로컬과 같은 버전).

## 5. 시험 전략

**TDD 원칙**: 시험을 먼저 쓰고 실패하는 것을 확인한 뒤 구현합니다. 다만 2단계의 경우 1~4, 6은 Odoo의 지금 동작을 확인하는 시험이므로 처음부터 통과할 수 있습니다. 그 경우에는 실패를 먼저 확인하는 대신, 대조 복제본과 의도적으로 지운 기록으로 시험이 실패를 찾을 수 있음을 확인합니다(경우 5).

| 시험 종류 | 목표 | 목적 |
|---|---|---|
| 순수 시험(`saas/tests/unit`) | `test_fingerprint.py`, `test_package.py`, `test_acceptance.py`, `test_odoo_runner_unit.py`, `test_odoo_shell_admin_unit.py`, `test_acceptance_facts_script.py`에 시험 추가 | 손실과 복원 판정, 설치 단계 이름, 인수 점검 항목, runner 명령 |
| 순수 시험(`dev/smb_os`) | `dev/smb_os/test_docker_modules.py`(신규) | Docker 시험 모듈 선택 규칙과 거절 |
| Odoo 시험 | 새 시험 없음(애드온을 바꾸지 않음). 기존 1042개를 Windows와 Docker에서 실행 | 회귀 확인 |
| hoot 시험 | 해당 없음(화면 JS 없음) | 없음 |
| saas 통합 시험(PostgreSQL) | `saas/tests/integration/test_backup_adapters.py`의 `FingerprintTest`에 시험 추가 | 사용자 정의 항목·모델 수 읽기 |
| saas 통합 시험(`SAAS_RUN_ODOO=1`) | `saas/tests/integration/test_custom_fields_survive.py`(신규, 6가지 경우), `test_odoo_shell_admin.py`의 `RunSetupTest`와 `AcceptanceFactsTest`에 언어 시험 추가 | 실제 Odoo와 실제 복제, 백업, 갱신에서의 유지와 언어 설치 |
| 실제 브라우저 확인 | 템플릿에서 만든 고객 환경 1개, PC 폭과 375px 폭 | Odoo 기본 화면의 한국어 표시 |
| 실제 모델 e2e | 1단계는 2단계 e2e 최대 3번과 4단계 e2e 1번입니다. 6단계는 8단계 e2e 최대 3번, 2단계 e2e 최대 2번, 4단계 e2e 1번입니다. 4단계 e2e는 모델을 부르지 않습니다. P0 전체 호출 상한은 44회이고 비용 상한은 10,000 micro USD입니다. | `de8cd22e` 기준과 P0 변경 뒤의 흐름을 확인합니다. 사용자 지시에 따라 비용 관련 추가 확인 없이 진행하고 실제 사용량을 기록합니다. |
| CI | GitHub run 1번 이상, 4개 job 통과 | 로컬과 같은 시험 수가 자동으로 실행됨 |
| 전체 회귀 | Odoo 1042개(Windows와 Docker), `dev/smb_os` 846개, `saas` 1400개 이상과 새 시험 | 기존 동작 유지 |

**시험 파일 등록.** `saas` 시험은 `unittest discover`가 찾으므로 등록 파일이 필요 없습니다(`saas/tests/integration/__init__.py`가 이미 있음). `dev/smb_os` 시험은 `-p "test_*.py"`로 찾습니다. Odoo `tests/__init__.py`는 바꾸지 않습니다. 통합 시험의 Odoo shell script는 `saas/tests/integration/odoo_scripts/`(신규 폴더)에 두어 ruff 예외 규칙(`odoo_scripts/`)에 포함되게 합니다.

**커버리지 목표.** 업무 규칙(`saas/domain/fingerprint.py`, `dev/smb_os/docker_modules.py`) 90% 이상, 자료 접근(`PostgresTenantDatabase._describe`의 새 코드) 80% 이상입니다. controller는 없습니다. 명령은 다음과 같습니다.

```
PYTHONPATH=C:/Users/aquap/AppData/Local/Programs/Python/Python312/Lib/site-packages .venv-smb-agent/Scripts/python.exe -m coverage run --branch --include=saas/domain/fingerprint.py -m unittest saas.tests.unit.domain.test_fingerprint
```

**기준 시험 수.** Odoo 1042개(Windows와 Docker, 커밋 `de8cd22e`), `dev/smb_os` 846개, `saas` 1400개입니다(memory 기록, 이번에 다시 실행하지 않음).

## 6. 구현 단계

단계는 6개이고 추정 합계는 37시간(약 1주, 설계 6절의 추정과 같음)입니다. 단계별 시간은 판단입니다. 커밋은 단계마다 사용자 승인을 받은 뒤에 합니다.

### 1단계: `de8cd22e` 코드의 e2e 기준 확정
**목표**: P0의 코드를 바꾸기 전에 8단계 e2e 34개, 2단계 e2e 38개, 4단계 e2e 32개의 통과를 기준으로 확정합니다. 이 문서에서 '8단계 e2e'처럼 'e2e'를 붙인 것은 기존 구현 단계의 점검 script이고, '1단계'~'6단계'만 쓴 것은 이 계획의 단계입니다.
**상태**: 완료
**추정**: 3시간

#### RED
- 새 시험을 쓰지 않습니다. 이 단계는 기존 점검을 다시 실행해 기준을 정합니다.
- [x] 시험 1.1: 기존 8단계 결과 JSON에서 34개 통과를 확인했습니다. 사용자는 문서와 결과 JSON을 보존하고 `de8cd22e`의 로컬 비교 기준으로 쓰기로 했습니다.
- 예상: 기존 점검이므로 통과가 예상됩니다. 실패하면 그 원인이 이 단계의 결과입니다.

#### GREEN
- [x] 작업 1.2: 사용자가 모델 키 사용과 2단계 e2e 실행을 승인했습니다. 추가 실행도 승인받아 최대 3번 실행하고, 모델은 4회까지 호출합니다. 로컬 시험의 누적 비용 상한은 2,000 micro USD로 적용합니다.
- [x] 작업 1.3: `e2e_delivered_workflow.py`는 38개 모두 통과했습니다. 결과는 `.local/smb-os/p0/e2e/stage2-20261120T211114+0900.json`에 저장했습니다.
- [x] 작업 1.4: `e2e_connector.py`는 5분 수집 구간의 경계 두 번을 기다려 32개 모두 통과했습니다. 결과는 `.local/smb-os/p0/e2e/stage4-20261120T210303+0900.json`에 저장했습니다.
- [x] 작업 1.5: 통과 수, 시간, 모델 사용액과 재실행 사유를 10절에 기록했습니다.

#### REFACTOR
- [x] e2e의 결과 경로 지정과 기존 파일 보존 확인 절차를 10절에 적었습니다.

#### 품질 게이트
- [x] 2단계 e2e 38개와 4단계 e2e 32개가 모두 통과했습니다. 8단계 e2e 기록은 사용자 결정에 따라 로컬 기준으로 보존했습니다.
- [x] `git status`에서 2단계와 4단계의 기존 결과 파일에 변경이 없음을 확인했습니다. 8단계 두 파일의 SHA-256도 실행 전과 같습니다.
- [x] 게이트웨이 원장 기준 누적 3회, 485 micro USD로 이 단계의 상한 이내입니다.
- [x] ruff와 구조 시험은 이 단계의 제품 코드 변경이 없어 해당하지 않습니다.
- [x] 두 e2e의 비밀 값 노출 점검이 모두 통과했습니다. 실행 후 시험 DB와 시험 전용 키 파일을 정리했습니다.

### 2단계: `x_` 항목 유지 통합 시험 6가지
**목표**: 시험용 `x_` 항목, 모델, 선택 값, 접근 행, 상속 화면, 기록이 6가지 경우에 유지되는지 실제 Odoo로 확인합니다. 경우 5는 3단계 전까지 실패해야 합니다.
**상태**: 완료
**추정**: 8시간

#### RED
- [x] 시험 2.1: `saas/tests/integration/odoo_scripts/custom_fields_create.py`에서 항목과 모델을 각각 `create()`로 만들고 모듈 XML ID를 지정하지 않습니다(E40). `res.partner`에 `x_smb_probe_note`(char)와 `x_smb_probe_kind`(selection, 선택 값 2개)를 만듭니다. `sale.order`에 `x_smb_probe_flag`(boolean)를 만듭니다. `x_smb_probe` 모델에는 `x_name`, `x_amount`(float), `x_partner_id`(`res.partner`를 가리키는 many2one)와 기록 3개를 만듭니다. Odoo 20의 `ir.access`에 `base.group_user` 접근 행 1개를 만듭니다. `res.partner` 양식의 `//notebook` 안에 페이지를 추가하고 목록의 `//list` 안에 `optional="show"` 열을 추가합니다. 만든 기록의 ID를 돌려줍니다.
- [x] 시험 2.2: `saas/tests/integration/odoo_scripts/custom_fields_read.py`는 `SET TRANSACTION READ ONLY`로 시작합니다. 사용자 정의 항목의 모델, 이름, 형식과 `state`, 사용자 정의 모델, 선택 값의 ID·값·라벨과 표시 순서, 접근 행, 상속 화면의 활성 여부, 기록 값을 읽습니다. `get_views`로 합쳐진 양식과 목록에 `x_smb_probe_note`가 표시되는지 확인합니다. 시험 자료를 만든 직후에는 연결된 XML ID가 0개여야 합니다. 갱신 뒤에도 XML ID를 읽어 바뀐 항목을 확인합니다.
- [x] 시험 2.3(경우 1): Starter의 시험용 복제본과 대조 복제본에서 `-u agentic_smb`가 통과했습니다. 새 Odoo shell에서 읽은 사용자 정의 항목, 값과 화면이 갱신 전과 같습니다.
- [x] 시험 2.4(경우 2): Starter의 시험용 복제본과 대조 복제본에서 `-u base`를 실행했습니다. 항목, 값과 화면은 유지됐습니다. 시험용 `sale.order` 항목에 `sale` XML ID 1개가 생겼습니다.
- [x] 시험 2.5(경우 3): 시험 자료가 있는 복제본을 다시 복제했습니다. Odoo에서 읽은 자료와 두 DB의 지문이 일치했습니다.
- [x] 시험 2.6(경우 4): `PgDumpBackup`으로 새 DB에 복원했습니다. 백업에 저장된 지문과 복원본의 지문이 일치했고, Odoo에서 읽은 자료도 같았습니다.
- [x] 시험 2.7(경우 5): 시험 복제본의 행 1개와 사용자 정의 항목 1개를 삭제했습니다. 기존 지문이 행 감소를 보고하지 않아 예상대로 실패했습니다.
- [x] 시험 2.8(경우 6): `website`가 설치된 Growth의 대조 복제본과 시험용 복제본에서 `-u agentic_smb`와 `-u base`를 실행했습니다. 항목, 값과 화면이 유지됐습니다. `-u base`에서 Starter와 같은 XML ID가 생겼습니다.
- [x] 시험 2.9: 복구 후 재실행 전과 후 Starter와 Growth 템플릿의 지문에 차이가 없었습니다.
- 예상: 경우 5는 실패합니다(지문이 `x_` 표와 사용자 정의 수를 보지 않음, `fingerprint.py:12-13`). 경우 1~4와 경우 6은 Odoo의 지금 동작을 확인하므로 통과할 수 있습니다. 통과하지 못하면 그 결과가 이 계획의 핵심 사실이므로, Odoo를 고치지 않고 작업 2.12대로 P4에 넘깁니다.

#### GREEN
- [x] 작업 2.10: `saas/tests/integration/test_custom_fields_survive.py`에서 기존 Odoo shell 어댑터를 사용합니다. 시험마다 임시 폴더에 스크립트를 두고 `smb_os_t_ut<hex>` DB와 파일 저장소를 만들어 실행 후 정리합니다. `SAAS_RUN_ODOO=1`일 때 실행합니다.
- [x] 작업 2.11: 실제 Odoo 시험의 결과와 시간을 10절에 기록했습니다.
- [x] 작업 2.12: `-u base`에서 생긴 XML ID와 대응을 P4 4.2절에 기록했습니다. 두 실제 실행의 전후 결과를 새 비교 함수에 다시 넣어, 알려진 XML ID의 차이만 허용하는 것을 확인했습니다. 최종 회귀에서는 새 비교 함수까지 실제 Odoo에 연결해 6가지 경우를 다시 실행합니다.

#### REFACTOR
- [x] 파일 저장소와 템플릿 경로는 기존 시험의 상수를 재사용합니다. 이 시험의 스크립트 입력과 정리 확인은 시험 파일에 둡니다.

#### 품질 게이트
- [x] `SAAS_RUN_ODOO=1`에서 여섯 사례를 실행했습니다. 경우 5는 예상대로 실패했습니다. `-u base`의 두 결과는 알려진 XML ID를 제외한 기록이 모두 같았고, 나머지 보존 사례는 통과했습니다. 건너뜀은 0건입니다.
- [x] 시험에서 만든 `smb_os_t_ut` DB와 파일 저장소가 남지 않았습니다.
- [x] `saas` 기본 회귀는 1,406개 중 1,395개를 통과했습니다. 별도로 실행하는 Odoo 통합 시험 11개를 건너뛰었습니다. 기록은 `.local/smb-os/p0/e2e/saas-p0-step2.log`에 있습니다.
- [x] `saas`의 ruff(F, E9) 오류가 0건입니다. `odoo_scripts/`의 실행 환경에서 주어지는 이름에는 예외를 적용했습니다.
- [x] 시험 코드만 변경했고 `saas` 구조 시험이 통과했습니다.
- [x] 스크립트는 시험 자료와 메타데이터만 출력합니다. 허용 접두사 밖의 이름을 거절하는 기존 어댑터 시험도 통과했습니다.

### 3단계: 지문의 사용자 정의 항목 검사
**목표**: 업그레이드 손실 검사가 `x_` 표의 행 감소와 사용자 정의 항목·모델 수의 감소를 보고하고, 복원 비교가 이전 manifest와 호환되게 합니다.
**상태**: 완료
**추정**: 4시간

#### RED
- [x] 시험 3.1: `x_smb_probe`의 행 수가 3에서 2로 줄면 손실로 보고합니다.
- [x] 시험 3.2: `x_` 표가 사라지면 손실로 보고하고, 추가된 표는 손실로 보지 않습니다.
- [x] 시험 3.3: `custom_counts`의 `fields`나 `models`가 줄면 손실로 보고합니다.
- [x] 시험 3.4: 한쪽에 `custom_counts`가 없으면 해당 수를 비교할 때 오류가 발생하지 않습니다.
- [x] 시험 3.5: 복원 비교에서 `custom_counts` 차이를 보고합니다.
- [x] 시험 3.6: 새 형식의 지문을 저장하고 다시 읽습니다. 예전 백업에서는 기록된 행 수와 내용 지문만 비교합니다.
- [x] 시험 3.7: `x_smb_probe`의 행 수와 내용 지문을 기록합니다.
- [x] 시험 3.8: PostgreSQL의 `ir_model_fields`와 `ir_model`에서 `manual` 행만 셉니다. 두 표가 없는 시험 DB의 `custom_counts`는 `None`입니다.
- 예상: 모두 실패합니다.

#### GREEN
- [x] 작업 3.9: `saas/domain/fingerprint.py`의 행 수와 내용 비교에 `x_` 표를 추가하고, 지문에 `custom_counts`를 추가했습니다.
- [x] 작업 3.10: PostgreSQL 어댑터가 기존 읽기 전용 트랜잭션에서 `manual` 행 수를 조회합니다.
- [x] 작업 3.11: 실제 Odoo의 경우 5를 다시 실행해 행과 항목의 감소를 감지했습니다.

#### REFACTOR
- [x] 손실 메시지에 변경 전후 수를 표시하고, `fingerprint.py`에 검사 대상을 적었습니다.

#### 품질 게이트
- [x] SaaS 단위 시험 1,238개와 백업·복원 및 Odoo 손실 감지 통합 시험 34개가 건너뜀 없이 통과했습니다.
- [x] `test_custom_fields_survive`의 경우 5가 44.5초 만에 통과했습니다.
- [x] `fingerprint.py`의 분기 커버리지는 98%입니다.
- [x] `saas`의 ruff(F, E9) 오류가 0건입니다.
- [x] `fingerprint.py`는 표준 라이브러리만 불러옵니다. `saas` 구조 시험도 통과했습니다.
- [x] 새 조회는 기존 읽기 전용 트랜잭션에서 실행됩니다.

### 4단계: 한국어 언어 설치 단계와 템플릿 언어
**목표**: 새 고객 환경과 템플릿에 `ko_KR`을 설치하고, 사람 계정의 언어와 시간대를 설정하며, 인수 점검이 그 결과를 확인하게 합니다.
**상태**: 완료
**추정**: 8시간

#### RED
- [x] 시험 4.1: `SETUP_STEPS`가 `('company_currency_krw', 'warehouse', 'korean_language')`이고, `setup`에 `korean_language`가 있는 묶음이 검사를 통과함. 파일: `saas/tests/unit/domain/test_package.py`(`:61`의 기대값 변경 포함)
- [x] 시험 4.2: 실제 `bundles.json`의 가장 작은 패키지(`platform.core`만)의 `contents.setup`이 `('korean_language',)`이고, POS 패키지의 순서는 `('company_currency_krw', 'warehouse', 'korean_language')`임. 파일: `saas/tests/integration/test_real_packages.py`
- [x] 시험 4.3: 모든 패키지에 `platform.core:setup_done` 항목이 생기고, 사실이 `{'korean_language': False}`이면 실패, 읽지 못하면 알 수 없음으로 판정함. 파일: `saas/tests/unit/domain/test_acceptance.py`
- [x] 시험 4.4: `run_setup` 호출이 새 단계 이름을 script에 넘기고, `SETUP_STEPS`의 모든 이름이 script의 `STEPS`에 있음. 파일: `saas/tests/unit/test_odoo_shell_admin_unit.py`(`:147`의 반복 시험)
- [x] 시험 4.5: 인수 점검 script의 `setup_korean_language`가 `ko_KR`이 활성이고, `base.menu_administration` 메뉴 이름에 `ko_KR` 값이 있으며, 모든 사람 계정(내부 사용자, 활성, `svc_`로 시작하지 않는 로그인)의 언어가 `ko_KR`, 시간대가 `Asia/Seoul`일 때만 참이고, 서비스 계정은 보지 않으며, `ko_KR`이 비활성이면 거짓임. 파일: `saas/tests/unit/test_acceptance_facts_script.py`
- [x] 시험 4.6: `initialize_base` 명령에 `-i base`와 `--load-language=ko_KR`이 함께 있고, `install_modules`와 `upgrade_modules` 명령에는 없음. 언어를 넘기지 않은 runner는 옵션을 쓰지 않음. 파일: `saas/tests/unit/test_odoo_runner_unit.py`
- [x] 시험 4.7(거절): `ko_KR` 행이 없는 DB(시험에서 행을 지운 복제본)에서 단계가 오류를 내고 아무것도 커밋하지 않음. 파일: `saas/tests/integration/test_odoo_shell_admin.py`의 `RunSetupTest`
- [x] 시험 4.8: core 템플릿 복제본에서 `ko_KR`을 먼저 비활성으로 바꾼 뒤(작업 4.16 뒤의 템플릿에도 활성화 경로를 시험하기 위함) 단계를 실행하면 `ko_KR`이 활성이고, 관리자 계정의 언어가 `ko_KR`, 시간대가 `Asia/Seoul`이며, 회사 거래처의 언어와 `ir.default`(`res.partner`의 `lang`, `tz`)가 설정됨. 두 번째 실행은 `unchanged`이고 값이 그대로임. 파일: 같은 `RunSetupTest`
- [x] 시험 4.9: Starter 복제본에서 단계를 실행하면 `sale.sale_menu_root` 메뉴 이름에 `ko_KR` 값이 있음(번역을 불러옴).
- [x] 시험 4.10: `AcceptanceFactsTest`에서 단계 전에는 `setup['korean_language']`가 거짓, 단계 뒤에는 참임.
- 예상: 모두 실패합니다.

#### GREEN
- [x] 작업 4.11: `saas/domain/package.py`의 `SETUP_STEPS` 끝에 `korean_language`를 더함.
- [x] 작업 4.12: `saas/infrastructure/odoo_scripts/run_setup.py`에 `step_korean_language(env)`를 더함. `res.lang`에서 `ko_KR`을 찾고(없으면 `RuntimeError`), 비활성이면 `base.language.install`을 `overwrite=False`로 만들어 `lang_install()`을 부름. 사람 계정의 `lang`, `tz`, 회사 거래처의 `lang`, `ir.default`의 `res.partner` `lang`, `tz`를 바꿀 것이 있을 때만 바꾸고, 바꾼 것이 없으면 `unchanged`를 돌려줌. `STEPS`에 등록함.
- [x] 작업 4.13: `saas/infrastructure/odoo_scripts/acceptance_facts.py`에 `setup_korean_language`(시험 4.5의 조건)를 더하고 `SETUP`에 등록함.
- [x] 작업 4.14: `saas/config/bundles.json`의 `platform.core`에 `"setup": ["korean_language"]`를 더함.
- [x] 작업 4.15: `SubprocessOdooRunner`에 생성자 인자 `language: str | None = None`을 두고 `initialize_base`가 값이 있을 때 `--load-language=<값>`을 씀. `saas/infrastructure/composition.py`의 템플릿 runner(`:309-314`)에 `'ko_KR'`을 넘김.
- [x] 작업 4.16: 템플릿 4개를 각각 `pg_dump -Fc`로 `.local/smb-os/backups/templates/<템플릿>-p0-<시각>.dump`에 백업한 뒤, `.venv-smb\Scripts\python.exe odoo-bin -c .local/smb-os/odoo.conf -d <템플릿> --db-filter '^<템플릿>$' --without-demo=true --load-language=ko_KR --stop-after-init --logfile .local/smb-os/templates/<템플릿>-ko.log`를 실행함. 템플릿마다 시간을 측정하고, `ko_KR` 활성 여부와 표준 메뉴의 `ko_KR` 이름(core는 `base.menu_administration`, 나머지는 `sale.sale_menu_root`)을 SQL로 확인함.
- [x] 작업 4.17: `docs/implementation/b2b-custom-package/delivery-runbook.md`의 템플릿 갱신 부분(`:410` 근처)에 언어 불러오기 명령, 확인 쿼리, 측정 시간을 적음.

#### REFACTOR
- [x] '사람 계정'을 고르는 조건이 `run_setup.py`와 `acceptance_facts.py`에서 같은지 확인함. 두 shell script는 서로 import할 수 없으므로 같은 조건을 두 곳에 두고, 시험 4.5와 4.8이 같은 계정 집합을 확인하게 함.

#### 품질 게이트
- [x] `saas` 단위 시험 전체와 `test_real_packages` 통과. `SAAS_RUN_ODOO=1`로 `test_odoo_shell_admin`(새 시험 포함) 통과(건너뜀 0건).
- [x] 템플릿 4개의 백업 파일이 있고, 4개 모두 `ko_KR`이 활성이며 표준 메뉴의 한국어 이름이 있음. 언어 불러오기 시간을 10절에 기록함.
- [x] ruff(F, E9) 오류 0건.
- [x] Clean Architecture: domain 변경은 단계 이름 상수뿐이고, use case와 port는 바뀌지 않으며, 언어 값은 composition root에서만 정함. `saas` 구조 시험 통과.
- [x] 보안: 단계는 Odoo shell의 관리자 환경에서만 실행되고 사용자 경로가 없음. `ko_KR` 행이 없으면 거절되고 아무것도 커밋되지 않음(시험 4.7).

### 5단계: CI와 Docker 실행기 일반화
**목표**: Docker 실행기가 제품 모듈 폴더의 임의 부분 집합을 받게 하고, lint, `saas`, runtime, Odoo Docker 시험을 GitHub에서 자동으로 실행합니다.
**상태**: 로컬 완료. GitHub 실행 보류.
**추정**: 8시간

#### RED
- [x] 시험 5.1: 기존 세 조합과 `agentic_smb,agentic_smb_pos_sales`를 입력 순서대로 받습니다.
- [x] 시험 5.2: 빈 값, 중복, 코어가 빠진 조합, 제품 밖 이름, 없는 경로, 특수 경로 문자와 manifest가 없는 폴더를 거절합니다.
- [x] 시험 5.3: 기존의 파일 확장자 목록이 유지됐습니다. 모듈 하나면 `.py`, `.xml`, `.csv`를 사용하고, 여러 개면 `.js`, `.scss`를 추가합니다.
- [x] 시험 5.4: CI의 lint 명령을 먼저 실행해 쓰지 않는 import 4건을 확인했습니다.
- 예상: 5.1~5.3은 모듈이 없어 실패하고, 5.4는 4건으로 실패합니다.

#### GREEN
- [x] 작업 5.5: `dev/smb_os/docker_modules.py`에 표준 라이브러리만 쓰는 모듈 선택 검사와 지문 확장자 목록을 추가했습니다.
- [x] 작업 5.6: Docker 실행기가 새 선택 검사와 확장자 목록을 사용합니다.
- [x] 작업 5.7: `Test-Docker.ps1`은 이름 형식을 검사하고, Docker 실행기가 조합과 manifest를 확인합니다.
- [x] 작업 5.7b: `Start-Local.ps1`도 제품 모듈의 조합을 받습니다. 코어가 빠졌거나 이름이 중복되거나 manifest가 없으면 실행 전에 거절합니다.
- [x] 작업 5.8: 쓰지 않는 import 4건을 제거했습니다.
- [x] 작업 5.9: `.github/workflows/smb.yml`에 4개 작업을 작성했습니다. `main`이나 `codex/**`에 push하거나 PR을 열었을 때, 또는 수동으로 실행할 수 있습니다. 저장소 접근 권한은 읽기이며 같은 대상의 앞선 실행은 취소합니다.
  - `lint`: Python 3.12, `pip install ruff==0.15.0`, `ruff check --isolated --select F,E9`(예외: `__init__.py`의 F401, `odoo_scripts/`의 F821과 F401)를 `custom_addons/agentic_smb*`, `saas`, `dev/smb_os`에 실행.
  - `saas`: PostgreSQL 18 service(compose와 같은 digest, 사용자 `smb_os`, trust 인증, 포트 54329), `postgresql-client-18` 설치, `pip install --require-hashes -r dev/smb_os/requirements-agent.lock`, `python -m unittest discover -s saas/tests -t .`(`SAAS_RUN_ODOO` 꺼짐).
  - `runtime`: 같은 의존성으로 `dev/smb_os`에서 `python -X utf8 -m unittest discover -s . -p "test_*.py"`.
  - `odoo-docker`: `.local/smb-os/i5/docker-output`를 만들고 컨테이너 사용자(uid 1000)가 쓸 수 있게 권한을 준 뒤, `docker compose -f dev/smb_os/docker/compose.yaml build test`와 `docker compose -f dev/smb_os/docker/compose.yaml run --rm --env "SMB_TEST_MODULES=agentic_smb,agentic_smb_replenishment,agentic_smb_pos_sales" test`를 실행하고, 마지막 JSON 줄의 `passed`, `tests`, `failed`, `errors`를 `Test-Docker.ps1:17-22`와 같은 조건으로 판정함. 결과 JSON은 Actions 결과물로 남김.
- [x] 작업 5.10: Docker의 같은 Python 이미지로 SaaS 단위 시험 1,241개와 런타임 시험 849개를 실행해 통과했습니다. 별도 PostgreSQL 18 컨테이너와 PGDG의 백업 도구로 SaaS 전체 회귀를 실행했습니다. 1,419개 중 1,405개가 통과했고, 실제 Odoo가 필요한 14개를 건너뛰었습니다.
- [x] 작업 5.11: 11월 20일에는 사용자 결정에 따라 로컬 결과로 6단계를 진행했습니다. 11월 23일 사용자 요청으로 별도 브랜치에서 GitHub 검증을 재개했고 P0의 네 작업과 P8b의 버전 검사가 모두 통과했습니다. [GitHub 검증 기록](PLAN_reinforce-index.md#2026-11-23-github-검증)

#### REFACTOR
- [x] `dev/smb_os/docker/README.md`에 모듈 선택 규칙과 CI의 Docker 명령을 적었습니다.

#### 품질 게이트
- [x] Windows와 Linux에서 `dev/smb_os` 시험 849개가 모두 통과했습니다.
- [x] 로컬 Docker에서 제품 모듈 3개는 1,044개, 코어·POS 판매 조합은 584개가 집계됐습니다. 두 실행 모두 실패와 오류가 0건입니다.
- [x] `.\dev\smb_os\Test-Docker.ps1 -Modules 'agentic_smb,agentic_smb_replenishment,agentic_smb_pos_sales'`가 새 DB에서 통과했습니다. 이전 결과와 소스 지문이 같습니다.
- [x] CI의 lint 명령을 로컬에서 실행해 오류 0건을 확인했습니다.
- [x] 11월 23일 최종 보강 코드에서 GitHub의 4개 작업과 로컬 검사 수와 판정의 일치를 확인했습니다. Odoo Docker의 대상 모듈은 9개이며 각각 1,085개가 통과했습니다. [검증 기록](PLAN_reinforce-index.md#2026-11-23-github-검증)
- [x] `docker_modules.py`는 표준 라이브러리만 불러옵니다.
- [x] workflow는 읽기 권한과 고정된 commit SHA를 사용합니다. 시크릿 참조와 `pull_request_target`이 없는 것을 확인했습니다. 모듈 선택 거절 시험이 통과했습니다.

### 6단계: 전체 회귀, e2e 재실행, 한국어 화면 확인
**목표**: P0 변경 뒤의 시험 기준과 e2e를 확정하고, 고객 환경의 Odoo 기본 화면이 한국어로 보이는지 확인합니다.
**상태**: 완료
**추정**: 6시간

#### RED
- 새 시험을 쓰지 않습니다. 이 단계는 P0 전체의 확인 단계입니다.

#### GREEN
- [x] 작업 6.1: Windows에서 `.\dev\smb_os\Start-Local.ps1 -Mode test -Modules 'agentic_smb,agentic_smb_replenishment,agentic_smb_pos_sales' -HttpPort 8070`을 실행해 1,042개가 통과했습니다. `.local/smb-os/test-20261120T133739498Z-498684-e0acf70b.summary.json`에서 실행 종료 코드 0과 세 모듈의 시험 기록을 확인했습니다.
- [x] 작업 6.2: Docker Odoo 1,044개, Windows와 Linux의 런타임 각 850개가 통과했습니다. SaaS 전체 회귀는 두 환경에서 각각 1,419개 중 1,405개가 통과했고, 실제 Odoo가 필요한 14개를 건너뛰었습니다. Windows에서 `SAAS_RUN_ODOO=1`로 지정한 세 묶음은 20개가 건너뜀 없이 통과했습니다.
- [x] 작업 6.3: 변경한 코드로 2단계 38개, 4단계 32개, 8단계 34개가 통과했습니다. 각 e2e를 한 번씩 실행하고 결과를 새 로컬 파일에 저장했습니다. 2단계와 8단계는 실제 모델을 사용했고, 수신 trace를 Odoo 기록과 게이트웨이 원장에 대조했습니다.
- [x] 작업 6.4: 8단계 e2e 고객 환경에서 Edge로 점주 앱 메뉴와 관리자 설정·재고·매입 화면을 1,440px와 375px 폭에서 확인했습니다. 발주 취소 확인 창의 질문과 버튼도 두 폭에서 한국어였습니다. 확인 창은 닫았고 발주는 그대로 두었습니다. 화면은 `.local/smb-os/p0/browser/`에 저장하고 시험 고객 환경을 정리했습니다.
- [x] 작업 6.5: 실제 Odoo의 6가지 시험이 모두 통과했습니다. 측정 시간과 `-u base` 뒤 `sale` XML ID가 생긴 결과를 [P4 계획](PLAN_reinforce-p4-data-format.md) 4.1절과 4.2절에 반영했습니다.
- [x] 작업 6.6: 사용자 승인 뒤 [상위 구현 설계](../design/b2b-custom-package/implementation-design-20261120.md)의 기준 시험, 백업 호환, CI 범위, 한국어 설치와 미확인 항목에 P0 결과를 반영했습니다.

#### REFACTOR
- [x] 10절에 사용자 정의 데이터 시험, 언어 불러오기, 로컬 시험 시간, e2e 호출과 사용액을 정리했습니다.

#### 품질 게이트
- [x] Windows와 Docker에서 Odoo 기준 1,042개 이상을 통과했습니다. 런타임과 SaaS 회귀에 실패는 없었습니다. `SAAS_RUN_ODOO=1`로 지정한 통합 시험 20개가 건너뜀 0건으로 통과했습니다.
- [x] 8단계 e2e 34개, 2단계 e2e 38개, 4단계 e2e 32개가 통과했습니다. 이 계획의 기준 확인과 변경 후 검증에서 실제 모델을 총 17회 호출했고 2,639 micro USD를 사용했습니다.
- [x] Edge 브라우저에서 1,440px와 375px 폭의 한국어 메뉴·화면·확인 창을 확인했습니다. 매입 현황의 `Late RFQ`, 채팅의 `Meetings` 등 일부 기본 문구는 영문으로 표시됩니다.
- [x] 기존 2단계·4단계 결과 파일은 Git 차이가 없고 8단계의 기존 문서와 결과 파일은 SHA-256이 처음과 같습니다.
- [x] Ruff(F, E9) 오류는 0건입니다. GitHub CI 실행은 사용자 결정으로 보류합니다.
- [x] `saas` 전체 회귀에서 구조 시험이 통과했습니다.
- [x] 8단계와 4단계 e2e의 비밀 값 노출 검사에 통과했습니다.

## 7. 위험 평가

| 위험 | 확률 | 영향 | 대응 |
|---|---|---|---|
| `x_` 항목이 업그레이드나 복원에서 사라짐(설계 8절) | 낮음(판단: Odoo 코드 읽기로는 유지됨, 근거 q3 2.5절) | 높음 | 2단계에서 먼저 시험하고, 통과하지 못하면 P4 설계를 바꿉니다. P4 전이므로 되돌릴 고객 자료가 없습니다(E4). |
| growth 복제본의 `-u`가 `website` 때문에 `x_`와 관계없이 실패함 | 중간 | 중간 | 대조 복제본의 결과로 원인을 나눕니다. 대조도 실패하면 `x_`의 문제가 아니라 기존 `website` 문제로 기록하고 `-u base` 결과로 판정합니다. |
| 수동 상속 화면이 모듈 화면 변경 뒤 검증에 실패함(근거 q6 R9) | 낮음 | 중간 | 상속 위치를 `//notebook`과 `//list`로 두고, 갱신 뒤 `get_views`로 합친 화면을 확인합니다. 실패하면 P4의 화면 정의 규칙에 반영합니다. |
| 지문 변경이 기존 백업의 복원을 깨뜨림 | 중간 | 높음 | 새 값이 없으면 비교하지 않는 시험(3.4, 3.6)과 복원 통합 시험을 둡니다. |
| 템플릿 언어 불러오기에 시간이 많이 필요하거나 템플릿을 손상함 | 중간 | 중간 | 템플릿마다 먼저 백업하고 시간을 측정합니다. 실패하면 백업으로 복원합니다(8절). |
| 사람 계정의 언어가 한국어가 되어 시험이나 e2e의 영문 비교가 깨짐 | 낮음 | 중간 | 8단계 점검은 오류 종류 이름으로 비교합니다(`stage8/e2e_replenishment.py:440`). Odoo 모듈 시험은 템플릿이 아닌 `smb_os_test`와 Docker의 새 DB에서 실행되므로 영향이 없습니다. 6단계의 재실행으로 확인합니다. |
| 이미 만든 시험 고객이 새 인수 점검 항목에서 실패함 | 높음 | 낮음 | 실제 고객이 없으므로(E4) 이전 작업을 만들지 않습니다. 필요한 시험 고객은 `package-apply`로 설치 단계를 다시 실행합니다(`change_package.py:98-105`). |
| CI의 `pg_dump`가 서버 버전(18)과 달라 백업 시험이 실패함 | 높음(판단) | 중간 | PostgreSQL 공식 apt 저장소에서 `postgresql-client-18`을 설치합니다. |
| Docker 출력 폴더를 컨테이너 사용자(uid 1000)가 쓰지 못해 CI가 실패함 | 중간 | 낮음 | job에서 폴더를 만들고 쓰기 권한을 줍니다(작업 5.9). |
| `requirements-agent.lock`이 Windows에서 만들어져 Linux 설치가 실패함 | 중간 | 중간 | push 전에 로컬 Linux 컨테이너에서 설치를 확인합니다(작업 5.10). 실패하면 같은 `.in` 파일로 Linux용 lock을 만듭니다(새 패키지 없음, 판단). |
| `saas`, `dev/smb_os` 시험이 Linux에서 처음 실행되어 경로나 파일 권한 차이로 실패함 | 중간 | 중간 | 작업 5.10에서 먼저 확인합니다. Windows 전용 동작을 시험하는 경우만 이유를 적고 건너뜁니다. |
| CI 실행 시간, 무료 실행 한도, 저장소 크기(근거 q6 R11) | 중간 | 낮음 | 얕은 checkout(`fetch-depth: 1`), 이전 실행 취소, 첫 실행의 시간 측정. |
| CI 정의 push로 저장소 내용과 시험 기록이 외부에 공개됨 | 저장소 공개 여부에 따름(확인하지 않음) | 높음 | push와 GitHub 설정은 사용자 승인 뒤에만 합니다. 승인 전에 저장소의 공개 여부를 사용자에게 확인합니다. |
| 새 결과로 8단계의 기존 재실행 기록을 덮어씀 | 중간 | 높음 | 실행 전에 새 결과의 출력 경로를 `.local/smb-os/p0/e2e/`로 지정합니다. |
| 실제 모델의 식별자 옮김 오류로 e2e가 실패하고 비용이 늘어남 | 중간(결정 11번 중 2번) | 낮음 | 실행 횟수와 비용 상한을 둡니다. 이 오류는 P1의 대상으로 기록합니다. |
| 업그레이드 시간 증가(설계 8절) | 중간 | 낮음 | `ko_KR`이 활성이면 `-u base`가 한국어 번역도 갱신하므로 시간이 늘 수 있습니다. 4단계와 6단계에서 측정해 4.2절의 계획들이 기준으로 씁니다. |

## 8. 롤백 전략

| 단계 | 되돌릴 파일 | 되돌릴 자료나 템플릿 | 백업 경로 |
|---|---|---|---|
| 1단계 | 제품 코드 변경 없음 | e2e가 만든 시험 고객 DB는 실행 스크립트가 정리합니다. `--keep`으로 남긴 시험 DB는 `--drop-kept`로 정리합니다. | 결과 `.local/smb-os/p0/e2e/` |
| 2단계 | `saas/tests/integration/test_custom_fields_survive.py`, `saas/tests/integration/odoo_scripts/` | 시험 DB는 `addCleanup`이 지웁니다. 남은 `smb_os_t_ut*` DB는 `PostgresTenantDatabase.drop`으로 지웁니다. 템플릿은 바꾸지 않습니다(시험 2.9). | 없음 |
| 3단계 | `saas/domain/fingerprint.py`, `saas/infrastructure/postgres_tenant_database.py`, 시험 2개 파일 | 새 코드로 만든 백업 manifest에는 `custom_counts` 키가 더 있지만, 이전 코드의 `from_dict`는 필요한 키만 읽으므로(`fingerprint.py:41-43`) 그대로 복원할 수 있습니다. | 없음 |
| 4단계 | `saas/domain/package.py`, `run_setup.py`, `acceptance_facts.py`, `bundles.json`, `odoo_runner.py`, `composition.py`, 시험 파일, runbook | 템플릿은 4단계 백업으로 복원하거나, `ko_KR`을 활성으로 둔 채 둡니다(코드를 되돌려도 동작에 영향이 없음, 판단). 이 단계에서 만든 시험 고객은 지우고 다시 만듭니다. | `.local/smb-os/backups/templates/<템플릿>-p0-<시각>.dump` |
| 5단계 | `.github/workflows/smb.yml`, `dev/smb_os/docker_modules.py`, `dev/smb_os/test_docker_modules.py`, `run_tests.py`, `Test-Docker.ps1`, `Start-Local.ps1`, README, ruff 4건 수정 | push한 뒤에는 되돌리는 커밋을 사용자 승인 뒤 push합니다. GitHub 설정은 사용자가 되돌립니다. | 없음 |
| 6단계 | 없음(확인 단계). 설계 문서 수정은 그 커밋을 되돌립니다. | e2e 고객 DB는 `--drop-kept`로 지웁니다. | 결과 사본 `.local/smb-os/p0/e2e/` |

## 9. 진행 현황

- 1단계 `de8cd22e` 코드의 e2e 기준 확정: 완료
- 2단계 `x_` 항목 유지 통합 시험 6가지: 완료
- 3단계 지문의 사용자 정의 항목 검사: 완료
- 4단계 한국어 언어 설치 단계와 템플릿 언어: 완료
- 5단계 CI와 Docker 실행기 일반화: 로컬 확인과 별도 브랜치의 GitHub Actions 통과.
- 6단계 전체 회귀, e2e 재실행, 한국어 화면 확인: 완료

로컬 6단계와 2026-11-23 GitHub Actions 결과는 [보강 계획 목록](PLAN_reinforce-index.md#2026-11-23-github-검증)에 기록했습니다.

## 10. 메모와 배운 점

- 2026-11-20: 사용자가 보존하기로 한 8단계의 기존 결과 JSON에서 34개 통과를 확인했습니다. 문서에는 이 실행에서 모델을 12회 호출했고 1,824 micro USD를 사용했다고 기록되어 있습니다. 이 결과는 P0에서 다시 실행하지 않은 기존 근거입니다.
- 기준 런타임 시험 `dev/smb_os`는 846개가 모두 통과했습니다(36.1초).
- 기준 SaaS 시험은 1,400개 중 건너뜀 5건, 오류 9건이었습니다(302.4초). 오류 9건은 구성 단위 시험이 암호화된 로컬 비밀 저장소를 키 없이 열려고 할 때 발생했습니다. 같은 구성 시험에 임시 비밀 저장소를 지정해서 다시 실행하니 33개 모두 통과했습니다. 결과는 `.local/smb-os/p0/e2e/saas-de8cd22e.log`에 있습니다.
- 기존 2단계 e2e를 처음 실행했을 때 암호화된 비밀 저장소의 키 파일이 지정되지 않아 고객 환경 생성에서 멈췄습니다. 게이트웨이 원장에서 모델 호출이 0건인 것을 확인하고 시험 DB 두 개를 정리했습니다. 두 번째 시도는 시험 전용 키로 실행했습니다.
- 두 번째 시도는 기록된 점검 20개 중 19개를 통과했습니다. 첫 실행의 실제 모델 응답, 매출 마감 초안, Odoo 저장 결과와 게이트웨이 원장이 일치했습니다. 예약 실행 때 게이트웨이가 추가로 897 micro USD를 확보하려 했으나, 앞서 사용한 165 micro USD와 합하면 1,000 micro USD를 넘으므로 요청을 거절했습니다. 두 번째 요청은 모델 공급자에 전달되지 않았습니다. 결과와 trace는 `.local/smb-os/p0/e2e/stage2-20261120T210639+0900.json`과 같은 이름의 `.trace.json`에 있습니다.
- 사용자가 비용 한도 확대를 허용했습니다. 이번 기준 비교에는 앞선 사용액 165 micro USD를 포함해 누적 2,000 micro USD를 적용합니다. 세 번째 시도의 게이트웨이에는 남은 1,835 micro USD와 호출 3회 상한을 적용했습니다.
- 최종 2단계 e2e는 38개가 통과했습니다. Windows 로컬 시험 DB에서 실제 `gpt-6-luna`를 사용했고 POS는 대역입니다. 모델 호출 2회의 사용액은 320 micro USD이고 보류액은 0입니다. 실행 중에 Odoo에 들어온 trace를 조회했습니다. 종료 후 수동 실행 `97cbdc4a-2342-4390-b9bf-e9f579e0a5c0`과 예약 실행 `fb5f0064-14b2-4678-8c7d-7ae8345a2681`의 모델 입력과 응답, 읽기 도구 2개, 초안 저장 도구와 종료 상태를 확인했습니다. 대사 금액과 근거 참조가 저장된 초안과 일치했고, 모델 응답 ID와 토큰 수는 게이트웨이 원장과 일치했습니다. 수신 trace는 `.local/smb-os/p0/e2e/stage2-20261120T211114+0900.trace.json`에 있습니다. 사용 버전은 LangChain 1.4.9, LangGraph 1.2.20, `langchain-openai` 1.7.4입니다.
- 4단계 연결 e2e는 32개가 통과했습니다(734.6초). 두 모의 POS의 재고 처리 차이, 수집 실패 후 복구, 중복 방지와 비밀 값 검사까지 확인했습니다. 실제 POS나 모델 호출은 없었습니다.
- 재실행 절차는 모듈을 불러온 뒤 `main()` 앞에서 `OUT`을 `.local/smb-os/p0/e2e/`의 새 결과 파일로 지정합니다. 실행 후 새 파일의 점검 수와 실패 여부를 읽고, 기존 2단계와 4단계 결과에 `git status` 차이가 없는지 확인합니다. 8단계 기존 두 파일은 SHA-256도 실행 전후로 대조합니다.
- Odoo 20은 접근 권한 모델의 이름으로 `ir.access`를 사용합니다. 시험 준비 중에 이전 이름인 `ir.model.access`가 등록되지 않은 것을 확인했고, 현재 모델과 `operation='cru'`를 사용해 접근 행을 만들었습니다. 복제 사전 시험에서 항목, 선택 값, 접근 행, 상속 화면과 기록이 유지됐습니다. SaaS 구성 단위 시험도 배포용 비밀 저장소 대신 각 시험의 임시 폴더를 쓰도록 수정했습니다.
- `-u agentic_smb` 뒤 선택 값의 내부 `sequence`가 `1, 2`에서 `0, 1`로 다시 매겨졌습니다. 두 값의 ID, 실제 값, 라벨과 표시 순서는 같았습니다. 보존 시험은 실제 순서대로 값을 읽어 비교합니다. 표시 순서가 바뀌면 시험이 실패합니다.
- Starter의 `-u base` 완료 뒤 자료와 화면은 유지됐지만 `sale.order.x_smb_probe_flag`에 `sale.field_sale_order__x_smb_probe_flag` XML ID가 생겼습니다. `noupdate`는 `False`였습니다. P4의 4.2절에 이 결과를 반영하고 `-u base` 뒤 `-u sale`에서 필드와 값을 확인하도록 했습니다.
- 21:29 KST에 로컬 PostgreSQL 18.4의 자동 정리 프로세스가 `0xC0000142`로 종료되면서 Growth 업그레이드 시험과 일부 시험 DB 정리가 중단됐습니다. PostgreSQL의 `fast`와 `immediate` 종료는 시간 초과됐습니다. 작업 폴더의 클러스터 경로와 54329 포트의 PID를 대조하고 해당 프로세스를 재기동했습니다. 같은 데이터 디렉터리에서 21:35 KST에 복구를 마쳤습니다. 템플릿 4개에 연결했고 중단된 시험의 DB와 파일 저장소 6쌍을 확인해 정리했습니다. 근거는 `.local/smb-os/postgres.log`와 `.local/smb-os/p0/e2e/custom-fields-red.log`에 있습니다.
- 실제 시험 시간은 Starter `-u agentic_smb` 재시험 69.3초, Starter `-u base` 대조 포함 217.0초, 복제 64.7초, 덤프와 복원 60.9초, Growth 두 모듈의 대조 포함 461.8초, 손실 검사 42.8초였습니다. Starter와 Growth의 `-u base`에서 같은 `sale` XML ID가 생겼습니다. 로그는 `.local/smb-os/p0/e2e/custom-fields-red.log`, `custom-fields-agentic-retest.log`, `custom-fields-recovery.log`에 있습니다.
- 지문 변경 후 단위 시험 1,238개와 통합 시험 34개가 통과했습니다. 2단계에서 실패한 실제 Odoo 삭제 사례는 44.5초 만에 통과했습니다. 예전 manifest에 `x_` 표의 내용 지문이 없으면 저장된 행 수로 비교합니다. 새 manifest가 기록한 내용 지문은 복원 시 비교합니다. 로그는 `.local/smb-os/p0/e2e/fingerprint-unit-green.log`와 `fingerprint-integration-green.log`에 있습니다.
- 한국어 설정 변경 뒤 SaaS 단위 시험 1,241개, 해당 단위·패키지 시험 175개, 실제 Odoo shell 시험 8개가 통과했습니다. Core 복제본에서 인수 점검 전후 상태와 두 번째 실행의 `unchanged`를 확인했습니다. 언어 항목이 없으면 앞 단계의 통화 변경도 저장되지 않았습니다. 네 템플릿의 백업을 `pg_restore --list`로 읽은 뒤 한국어를 활성화했습니다. 한국어 불러오기 시간은 Core 4.4초, Starter 8.0초, Growth 11.3초, Full 23.0초였습니다. 네 DB의 `설정`과 판매 앱이 있는 세 DB의 `판매`, 설치 모듈·버전 보존을 확인했습니다. 로그와 백업 경로는 `.local/smb-os/p0/e2e/template-korean-20261120T215650+0900.json`에 있습니다.
- 사용자는 GitHub 실행을 보류하고 로컬 결과로 6단계를 진행하기로 했습니다. CI 정의는 작업 폴더에 있습니다. 새 Linux 환경에서 암호화 비밀 저장소가 이미 쓰는 `cryptography`의 잠금 항목이 누락된 것을 확인했습니다. Odoo의 Python 3.12 요구사항과 Windows 시험 환경에 맞는 `42.0.8`을 추가했습니다.
- Linux에서 잠금 파일의 설치, SaaS 단위 시험 1,241개, 런타임 시험 849개가 통과했습니다. 원격 CI에 쓰는 PostgreSQL 18과 같은 이미지에서 SaaS 전체 회귀 1,419개를 실행했고 1,405개가 통과했습니다. 실제 Odoo가 필요한 14개를 건너뛰었습니다. 기록은 `.local/smb-os/p0/e2e/linux-saas-runtime-isolated.log`와 `linux-saas-ci-equivalent.log`입니다.
- Docker의 제품 모듈 3개 시험은 새 DB에서 1,044개, 실패 0건, 오류 0건으로 집계됐습니다. 이전 1,042개 로그와 비교했을 때 기존 시험의 시작 기록이 모두 있었고, Odoo 기본 Web의 데스크톱·모바일 단위 시험 진입점 2개만 추가됐습니다. 애드온 소스 지문과 모듈별 집계는 일치했습니다. 결과는 `.local/smb-os/i5/docker-output/20261120T125908Z-c3487b2c.summary.json`입니다.
- 코어·POS 판매 조합은 별도 Docker DB에서 584개, 실패 0건, 오류 0건으로 집계됐습니다. 실행 중 재고 보충이 설치되지 않은 것을 확인했습니다. 두 Docker 시험의 임시 컨테이너와 볼륨을 정리했습니다. 코어·POS 판매 조합의 결과는 `.local/smb-os/i5/docker-output/20261120T131313Z-2a1fc5b8.summary.json`입니다.
- 변경 후 2단계 매출 마감은 38개가 통과했습니다. 실행 중 수신 이벤트를 조회했고 종료 후 수동·예약 실행의 모델 입력과 응답, 도구 인자와 결과, 매출 마감 초안을 대조했습니다. 실행 ID는 `5e66e71f-ae6b-47fc-87a5-398e3e0d57e1`, `246b0e1c-160b-4027-a797-6ad4ea16f424`입니다. 결과는 `.local/smb-os/p0/e2e/stage2-post-20261120T222506+0900.json`과 같은 이름의 `.trace.json`입니다.
- 변경 후 4단계 POS 연결은 대역으로 32개가 통과했습니다. 실패한 인증과 수집 구간에서 복구한 뒤 주문이 중복되지 않았습니다. 모델 호출은 없었습니다. 결과는 `.local/smb-os/p0/e2e/stage4-post-20261120T222310+0900.json`입니다.
- 변경 후 8단계 재고 보충은 34개가 통과했습니다. 실행 중 모델 호출과 수신 이벤트를 조회했습니다. 실제 모델의 결정 4건을 발주 초안, 점주 확정과 입고, 거절, 기한 만료 기록에 대조했습니다. 입고 뒤 생수 재고가 목표 12개에 도달했고 목표가 종료됐습니다. 실행 ID는 `bad5e189-6c9d-4e98-8735-6b562c3e8240`, `d54b769d-a8c5-4126-81e8-3c19640df0f4`, `ff0f468c-a6b5-42ed-a48c-e5de67c30d0d`, `de7926e7-e00c-485e-b293-b982da7be027`입니다. 시험이 끝난 뒤 별도 증거 수집기가 응답 ID 열 이름을 잘못 읽었습니다. 열 이름을 고쳐 남겨 둔 시험 DB에서 수신 자료와 원장을 다시 조회했습니다. 결과는 `.local/smb-os/p0/e2e/stage8-post-20261120T222759+0900.json`과 같은 이름의 `.trace.json`입니다.
- 실제 모델 시험은 Windows 로컬의 합성 고객 자료와 POS 대역으로 실행했습니다. 모델은 `gpt-6-luna`, SDK는 LangChain 1.4.9, LangGraph 1.2.20, `langchain-openai` 1.7.4, `openai` 3.46.0입니다. 완료된 실행의 응답 ID, 토큰, 정산액이 Odoo 기록과 게이트웨이 원장에서 일치했고 보류액은 0이었습니다.
- Windows Odoo의 처음 실행에서 1,042개가 통과했지만, 결과 검증기의 고정 목록이 POS 모듈을 거절했습니다. 검증기가 제품 manifest 목록을 읽도록 고치고 실패를 재현하는 시험을 추가했습니다. 전체 명령을 다시 실행해 모듈 3개의 결과와 종료 코드 0을 확인했습니다. 시험 DB의 오래된 첨부 파일 정리 중 Windows의 접근 거부 경고가 있었고, Odoo의 최종 판정은 실패와 오류 각각 0건이었습니다.

| 검증 | 측정값 | 실제 모델 호출·사용액 |
|---|---|---|
| 사용자 정의 데이터 6가지의 최종 측정 | Starter 코어 갱신 71.6초, Starter 기본 갱신 228.1초, 복제 58.5초, 덤프·복원 70.2초, Growth의 두 갱신 501.5초, 손실 검출 46.3초 | 없음 |
| 템플릿 한국어 불러오기 | Core 4.4초, Starter 8.0초, Growth 11.3초, Full 23.0초 | 없음 |
| Windows Odoo 3개 모듈 | 약 11분, 1,042개 통과 | 없음 |
| Docker Odoo 3개 모듈 | 약 14분, 1,044개 통과 | 없음 |
| SaaS 전체 회귀 | Windows 312.1초, Linux 64.6초. 각각 1,419개 중 1,405개 통과, 실제 Odoo가 필요한 14개 건너뜀 | 없음 |
| Odoo 통합 시험 지정 묶음 | 1,167.8초. 20개 통과, 건너뜀 0건. `.local/smb-os/p0/e2e/odoo-integration-final.log` | 없음 |
| 런타임 전체 회귀 | Windows 32.4초, Linux 55.6초. 각각 850개 통과 | 없음 |
| P0의 기준 확인 | 최종 매출 마감 38개, POS 연결 32개 통과. 기존 재고 보충 34개 결과는 보존한 파일 사용 | 매출 마감의 이전 시도 1회와 최종 2회, 485 micro USD |
| 변경 후 매출 마감 | 약 5분, 38개 통과 | 2회, 328 micro USD |
| 변경 후 POS 연결 | 약 12분, 32개 통과 | 없음 |
| 변경 후 재고 보충 | 약 6분, 34개 통과 | 12회, 1,826 micro USD |
| P0 실제 사용 합계 | 기준 확인과 변경 후 실행 합계 | 17회, 2,639 micro USD |

## 11. 미확인 항목

설계 문서 11절 가운데 이 계획과 관련된 것은 다음 2가지이며, 이 계획에서 확인합니다.

- `x_` 항목과 모델이 업그레이드, 템플릿 복제, 백업과 복원에서 유지되는지(2단계).
- 한국어 번역 불러오기 시간(4단계에서 템플릿 4개를 측정).

로컬 검증 이후 남은 확인 항목입니다.

- 저장소가 비공개이며 Actions가 활성화된 것을 확인했습니다. 실제 GitHub runner 실행 결과는 [보강 계획 목록](PLAN_reinforce-index.md#2026-11-23-github-검증)에 남겼습니다.
- 기존 템플릿은 한국어 활성화와 일부 기본 메뉴 번역을 확인했습니다. 설치 모듈 전체의 번역 범위와 모든 화면의 JS 문구는 확인 범위 밖입니다. 매입 현황과 채팅의 일부 영문을 6단계에서 확인했습니다.
- 관리자 권한이 없는 요청의 `x_` 생성, 패키지에서 모듈이 빠질 때 `x_` 보존, `-u base` 뒤에 `-u sale`이 이어질 때의 보존은 P4 범위입니다.

## 12. 설계 문서와 다른 점

1. **8단계 점검의 재실행 상태.** 설계 1절과 3절의 기준 문장, 6절 P0 (5)에는 `de8cd22e` 뒤에 8단계 34개를 다시 실행하지 못했다고 적혀 있습니다. `08-customer-replenishment.md` 8.10절에는 3번째 실행에서 34개가 통과했다고 기록되어 있고, `stage8/result-e2e-replenishment.json`에서 그 결과를 확인했습니다. 사용자는 기존 두 파일을 보존해 로컬 기준으로 사용하기로 했습니다. 설계 문서에는 이 결과와 사용자 결정을 반영할 수 있습니다.
2. **CI의 범위.** 설계 5.19절 1번은 버전 검사를 P8b에 두고 실제 모델 e2e 작업은 별도 결정 사항으로 이미 정리했습니다. P0에서 정의한 GitHub Actions 작업은 lint, SaaS, 런타임, Docker Odoo 4개입니다. 이번에는 로컬 검증 결과를 기준으로 삼고, GitHub 실행은 사용자 결정으로 보류했습니다.
3. **지문의 호환.** 설계 6절 P0 (2)는 지문이 사용자 정의 항목 수를 보게 고친다고만 적습니다. 그러나 백업 manifest에 지문이 저장되고(`pg_dump_backup.py:69`) 복원 때 `from_dict`가 모든 키를 요구하므로(`fingerprint.py:41-43`), 새 값은 없어도 읽혀야 하고 없으면 비교하지 않아야 합니다. 이 조건을 6절 P0 (2)에 더해야 합니다.
4. **기존 템플릿의 언어.** 설계 5.3절 8번은 템플릿을 만들 때 `--load-language=ko_KR`을 쓴다고 적지만, 이미 있는 템플릿 4개에 언어를 넣는 방법은 적지 않습니다. `-u base`는 설치된 언어의 번역만 갱신하므로(`loading.py:230-232`) 새 언어를 불러오지 않습니다. 따라서 템플릿마다 백업 뒤 `--load-language=ko_KR`을 1번 실행하는 작업이 필요합니다(작업 4.16).
5. **설치 단계 뒤에 생기는 계정의 언어.** 설계 5.3절 8번은 사람 계정의 언어를 설정한다고 적습니다. 그러나 고객 환경 생성에서 설치 단계는 서비스 계정을 만들기 전에 실행되고(`provision_tenant.py:135-141`), 점주와 직원 계정은 그 뒤에 만들어집니다. 따라서 `ir.default`와 회사 거래처의 언어도 설정해야 나중에 만드는 계정이 한국어를 씁니다(3.2절).
6. **설치 단계 이름.** 근거 q10의 묶음 예시는 언어 단계를 `language_ko`로 적습니다. 반면 설계 E43과 5.3절 8번은 `korean_language`입니다. 이 계획은 설계를 따라 `korean_language`를 쓰며, P6(기반 묶음)도 같은 이름을 써야 합니다.
