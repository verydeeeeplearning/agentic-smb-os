# 커스터마이징 규칙과 전용 셀 (5단계)

기준일: 2026년 11월 11일  
계획 문서: [PLAN_b2b-custom-package.md](../../plans/PLAN_b2b-custom-package.md)의 5단계(작업 5.0~5.4)  
설계 문서: [B2B 맞춤 패키지 사업의 요구사항과 설계](../../design/b2b-custom-package/README.md)의 5.4절, 5.8절  
이전 구현: [패키지 구성 모델과 고객 환경 생성](01-package-model.md), [제공 workflow의 게시, 설치, 예약 실행](02-delivered-workflow.md), [인수 점검과 납품 절차](03-acceptance-and-delivery.md), [Connector 공통 규격](04-connector-framework.md)  
납품 순서: [납품 절차서](delivery-runbook.md)의 3.1절  
대상 요구사항: R04, R28

## 1. 구현 범위

5단계는 고객 전용 모듈(수준 3)을 공통 코드와 분리해 설치하고 업그레이드하는 규칙을 만듭니다. 지금까지는 패키지 명세의 `custom_modules`에 모듈 이름을 적을 수 있었지만, 그 모듈이 지켜야 할 규칙과 둘 곳이 없었습니다. 5단계에서 구현한 것은 다음 5가지입니다.

- **작업 5.0, 시험 실행 요청 명령 `trial-run`.** 3단계에서 확인한 누락을 4단계 뒤의 결정 D12로 이 작업에 추가했습니다. 공급사가 Odoo shell 없이 workflow의 시험 실행 1건을 요청합니다.
- **작업 5.1, 전용 모듈 규칙 검사 `custom-module-check`.** 모듈 폴더를 읽기만 해서 규칙 8개의 위반을 모두 알려 줍니다.
- **작업 5.2, 공유 프로세스의 격리 실험.** 실제 Odoo 프로세스 1개에 고객 DB 2개를 두고 확인했습니다. 결과로 공유 셀에 전용 모듈을 두는 조건을 정했고, 프로세스 전체를 바꾸는 코드를 찾는 검사를 `custom-module-check`에 추가했습니다.
- **작업 5.3, 셀 관리.** 셀 목록 파일, 고객의 셀 소속, `--cell` 옵션, `cells` 명령, 셀별 모듈 경로와 주소를 구현했습니다.
- **작업 5.4, 패키지 기준 업그레이드와 전체 실행.** `upgrade-cell`이 고객 패키지의 전용 모듈을 함께 갱신하고, 전용 셀은 템플릿을 갱신하지 않습니다. 전체 실행 스크립트로 실제 Odoo에서 확인했습니다.

## 2. 구조와 처리 순서

### 2.1 시험 실행 요청 (작업 5.0)

게시하려는 workflow 버전은 그 버전을 실제 모델로 실행해 검증한 기록이 있어야 합니다. 이 실행을 요청하는 방법이 없어서 3단계 예행 실행은 Odoo shell에서 매장 관리자의 이름으로 요청했습니다. `trial-run --tenant --store --workflow --connection --date [--owner-login]`은 같은 요청을 제어면 명령으로 만듭니다.

명령은 실행을 요청하기만 하고 실행하지는 않습니다. 순서는 다음과 같습니다. 먼저 제어면이 고객이 활성 상태인지, 적용된 패키지가 그 workflow를 제공하는지, 날짜가 달력에 있는지, 이번 달 모델 예산이 남았는지 확인합니다. 다음으로 고객 DB의 Odoo shell 스크립트(`odoo_scripts/trial_run.py`)가 매장 관리자의 이름으로 시험 후보 버전을 만들고 실행 1건을 요청합니다. 마지막으로 명령이 실행 식별자(`run_ref`)와 남은 모델 예산을 출력하고, 실행은 기존 worker(`pack_worker.py --run <run_ref>`)가 합니다. 거절 사유는 `workflow_not_in_package`, `model_budget_used_up`, `store_not_found`, `store_has_no_manager`, `owner_not_manager`, `workflow_not_installed`, `workflow_not_compiled`, `connection_not_found`입니다. 이 밖에 고객 DB의 규칙이 거절한 경우(예: `draft_head_changed`)에도 그 거절 코드를 그대로 출력합니다. 거절하면 실행을 만들지 않습니다.

### 2.2 전용 모듈의 규칙 (작업 5.1)

규칙은 `saas/domain/custom_module.py`에 있고, 모듈 폴더를 읽는 일은 `saas/infrastructure/custom_module_check.py`가 합니다. 읽는 쪽은 모듈의 코드를 가져오거나 실행하지 않습니다. 매니페스트는 리터럴로 읽고, 시험과 코드는 문법 트리로만 읽습니다.

| 규칙 | 내용 |
|---|---|
| `name` | 이름이 `customer_<고객 식별자>_<이름>`이어야 합니다. 이름 부분은 소문자로 시작하고 32자 이하입니다. |
| `folder_name` | 폴더 이름이 모듈 이름과 같아야 합니다. Odoo가 폴더 이름을 모듈 이름으로 쓰기 때문입니다. 현재 폴더 읽기 어댑터는 모듈 이름을 폴더 이름에서 얻으므로 이 규칙은 항상 충족됩니다. 이름을 다른 곳에서 얻는 읽기 어댑터를 쓸 때를 위한 안전장치입니다. |
| `depends_on_itself`, `depends_on_other_customer`, `depends_on_unknown_module` | 의존 모듈은 공통 모듈과 같은 고객의 전용 모듈이어야 하고, 셀의 모듈 경로에 있어야 합니다. |
| `outside_folder` | 매니페스트의 `data`, `demo`, `assets` 항목이 폴더 밖을 가리키거나(`..`, 절대 경로, 드라이브 문자), 폴더 안의 링크가 폴더 밖으로 이어지면 위반입니다. |
| `no_tests` | `tests/__init__.py`가 가져오는 `tests/test_*.py`에, 기반 클래스가 있는 클래스의 시험 메서드가 1개 이상 있어야 합니다. |
| `not_installable` | 매니페스트의 `installable`이 `false`이면 위반입니다. |

명령은 위반을 모두 출력하고, 위반이 있으면 종료 코드 4로 끝납니다. 폴더가 아니거나 매니페스트를 읽을 수 없으면 종료 코드 2입니다. 고객 식별자는 `--tenant`로 받고, 의존 모듈이 있는지는 `--cell`로 지정한 셀의 모듈 경로로 판단합니다. `--path`는 `.`나 `..`처럼 이름이 없는 경로도 받으며, 그 경로가 가리키는 폴더의 이름을 모듈 이름으로 씁니다. `assets`의 묶음은 목록, 튜플, 집합으로 적을 수 있습니다. 코드 파일이 UTF-8(또는 파일이 선언한 인코딩)로 읽히지 않거나, 문법 트리를 만들 수 없을 만큼 깊게 중첩되어 있으면 읽을 수 없는 코드(`unreadable_code`)로 보고하고, 매니페스트가 그런 상태이면 종료 코드 2로 끝납니다.

### 2.3 공유 프로세스에서의 격리와 공유 셀 허용 조건 (작업 5.2)

**실험.** 제어면의 패키지 생성 명령으로 고객 DB 2개(`isoone`, `isotwo`)를 만들고, Odoo 서버 프로세스 1개(포트 8073)가 두 DB를 함께 서빙하게 했습니다. 모듈은 `isoone`에만 설치했습니다. 모듈은 2개입니다. `customer_isoone_extras`는 확장만 하고 프로세스 전체에는 영향을 주지 않는 모듈이고(새 모델, `res.partner`의 새 필드, 메뉴, 경로, 시험 2건), `customer_isoone_patch`는 import 시점에 `odoo.tools.float_round`를 '원래 결과 + 1.0'을 돌려주는 함수로 바꾸는 모듈입니다. 서버는 4개를 차례로 띄웠습니다. 두 DB를 함께 서빙하는 서버 2개(패치 전, 패치 뒤), `isotwo`만 서빙하는 서버(대조), 시작할 때 `isotwo`만 불러오고 `isoone`을 나중에 불러오는 서버입니다. 스크립트와 결과는 `stage5/e2e_isolation.py`와 `stage5/result-e2e-isolation.json`이고, 예시 모듈은 `stage5/modules/`에 있습니다. 같은 조건에서 2회 실행했고 두 번 모두 검사 28건이 통과했습니다.

**프로세스 전체에 영향을 주지 않는 모듈은 다른 고객에게 보이지 않았습니다.** `isotwo`에서는 모델, `res.partner`의 새 필드, 메뉴, 모듈 데이터 레코드, `ir.module.module`의 모듈 행이 없었습니다. 모듈 경로 `/isoone/ping`은 404였고, 모델 호출은 `Object customer.isoone.note doesn't exist`로 거절되었습니다. 예외는 모듈 폴더의 `static/` 파일입니다. 모듈을 설치하지 않은 DB의 요청과 DB를 지정하지 않은 요청에도 200으로 제공되었습니다.

**전역 변경 모듈은 다른 고객에게 영향을 주었습니다.** 패치 모듈을 `isoone`에만 설치했는데, 같은 프로세스가 서빙하는 `isotwo`의 `res.currency.round` 결과가 모두 정확히 1.0 커졌습니다(USD 1.234는 1.23에서 2.23으로, KRW 1234.5는 1235.0에서 1236.0으로). `isotwo`에는 패치 모듈이 설치되어 있지 않고 모듈 행도 없습니다. `isotwo`만 서빙하는 별도 프로세스에서는 값이 패치 전과 같았습니다. 영향은 패치 모듈이 import되는 순간, 즉 `isoone`의 레지스트리가 프로세스에 불러와지는 순간부터 시작했고, `isotwo`의 레지스트리를 먼저 불러왔는지는 상관이 없었습니다. 따라서 원인은 DB나 설치 상태가 아니라 프로세스 공유입니다. `isotwo`의 데이터 지문은 관찰하려고 로그인한 횟수만큼 `res_users_log`의 행이 늘어난 것 외에 변하지 않았습니다.

**결론.** DB 단위의 데이터 격리는 확인했지만 코드 격리는 없습니다. 계획의 기본값(D1)인 '전용 모듈이 있는 고객은 전용 셀'을 유지합니다. 공유 셀에 전용 모듈을 두는 예외는 아래 조건을 모두 충족할 때만 허용할 수 있고, 허용할지는 사용자가 결정합니다. `saas/config/cells.json`의 공유 셀은 `custom_modules_allowed`가 `false`입니다.

공유 셀 허용 조건은 7가지입니다.

1. `custom-module-check`의 규칙 8개를 위반 없이 통과합니다.
2. 같은 검사가 알려 주는 `shared_cell_findings`가 비어 있습니다(이 절 끝의 프로세스 전체를 바꾸는 코드를 찾는 검사). 이 조건을 충족하는 모듈만 `shared_cell_ready`가 `true`입니다.
3. 검사가 `dynamic_code`(`exec`, `eval`, `compile`, `__import__`, `importlib`, `ctypes`, `subprocess`, `os.system`)로 알려 준 위치를 공급사가 읽고, 파일, 줄, 안전하다고 본 이유를 납품 기록에 적었습니다.
4. 모듈 코드를 공급사가 작성했거나 모든 줄을 읽었습니다. 고객이나 제3자가 작성한 코드는 공유 셀에 두지 않습니다.
5. 모듈의 `static/` 폴더에는 공개해도 되는 파일만 둡니다.
6. 설치할 때 모듈 자체 시험이 통과하고, 그 모듈을 설치한 상태에서 공통 회귀 시험이 통과합니다.
7. 검사한 파일과 설치되는 파일이 같습니다. 검사는 패키지 개정마다 같은 코드 버전으로 다시 실행합니다.

전용 셀이 필요한 경우는 다음과 같습니다. 조건 2의 결과가 1건이라도 있는 모듈, 고객이나 제3자가 쓴 모듈, 공통 잠금 파일에 없는 Python 패키지가 필요한 모듈, 서버 설정을 바꾸거나 `server_wide_modules`가 필요한 모듈, 코드 버전이나 업그레이드 일정이 셀의 다른 고객과 달라야 하는 모듈, 다른 고객과 자원을 나누면 안 되는 요구가 있는 경우입니다.

**프로세스 전체를 바꾸는 코드를 찾는 검사.** 실험에서 기존 규칙은 패치 모듈을 위반 0건으로 통과시켰습니다. 그래서 `custom-module-check`가 코드를 문법 트리로 읽어 아래 효과를 찾아 `shared_cell_findings`로 알려 줍니다. 규칙 이름은 `patch_assign`(import 시점에 가져온 이름의 속성이나 항목에 대입하거나 삭제), `patch_call`(import 시점에 `setattr`, `sys.path.append`, `warnings.filterwarnings`, 로거 설정, 가져온 컨테이너의 `append`와 `update` 같은 호출), `patch_assign_late`와 `patch_call_late`(함수 안에 숨긴 같은 동작), `process_hook`(매니페스트의 `post_load`), `dynamic_code`, `unreadable_code`(문법 오류로 읽을 수 없는 파일)입니다. `tests`, `static` 폴더는 읽지 않습니다. 이 검사는 위반이 아니라 선별입니다. `passed`와 종료 코드는 규칙 8개만으로 정해지고, 효과가 있는 모듈은 전용 셀에서는 설치할 수 있습니다.

모듈 647개의 Odoo Community 코드에 적용하면 23개가 검출됩니다(`patch_assign` 4개, `patch_call` 10개, `patch_assign_late` 5개, `dynamic_code` 10개). `mail`, `base_sparse_field`, `portal`, `payment_stripe`처럼 실제로 프로세스 전체를 바꾸는 표준 모듈이므로, 검출된 것은 오탐이 아닙니다. 647개를 모두 읽을 수 있었습니다. 처음에는 `crm_livechat`이 `assets`의 묶음을 집합으로 적어 읽지 못해서 읽기 규칙에 집합을 추가했습니다. 이 저장소의 제품 모듈 4개는 0건이고, 예시 모듈은 `customer_isoone_patch` 1개만 `patch_assign`으로 검출됩니다. 다른 모듈의 도우미 함수를 불러 하는 변경, `exec`에 넣은 문자열, `ctypes`, 확장 모듈은 문법으로 따라갈 수 없으므로 조건 4가 이 검사 통과보다 우선합니다.

### 2.4 셀 (작업 5.3)

셀은 같은 Odoo 설정을 쓰는 고객 묶음입니다. 셀마다 이름, 제목, Odoo 설정 파일(모듈 경로 `addons_path` 포함), 고객 주소 형식(중괄호 이름은 `{tenant_id}`만 허용), 코드 버전 이름, 전용 모듈 허용 여부를 `saas/config/cells.json`에 적습니다. 파일에 알 수 없는 항목이 있거나 항목이 빠지면 거절합니다. 주소 형식에 `{zone}`처럼 다른 중괄호 이름이 있으면 주소를 만들 때 실패하므로 파일을 읽는 단계에서 거절합니다. 공유 셀(`shared`)은 항상 있어야 하고, `--cell`을 생략한 명령은 이 셀에서 실행합니다. 고객은 명령을 실행한 셀에 속하며, 패키지에 `cell`을 적지 않으면 어느 셀에서든 만들 수 있습니다.

- **고객은 셀 1개에 속합니다.** 고객의 `cell`은 생성할 때 정해지고 바뀌지 않습니다. 제어 DB의 `tenants` 표에 `cell` 열을 추가했고, 기존 고객은 `shared`입니다. 기존 제어 DB는 `init-control`을 1회 실행해야 합니다.
- **명령은 셀 1개에서 실행합니다.** 옵션 `--cell`(기본값 `shared`)이 셀을 정합니다. 제어면은 `CellRegistry`로 그 셀의 고객만 조회하고 변경하게 합니다. 다른 셀의 고객을 지정하면 `TenantInOtherCellError`로 거절하고, 실행해야 하는 셀의 이름을 알려 줍니다. 다른 셀의 고객을 이 셀에서 만들거나 저장하려는 시도는 `CellMismatchError`입니다. `cells` 명령만 모든 셀과 각 셀의 고객, 목록에 없는 셀에 속한 고객까지 보여 줍니다.
- **패키지 명세의 `cell`.** 선택 항목입니다. 적으면 그 셀에서만 고객을 만들거나 변경할 수 있고, 적지 않은 명세의 내용 해시는 바뀌지 않습니다. 전용 모듈이 있는 명세는 `custom_modules_allowed`가 `true`인 셀에서만 받습니다(`CellRefusesCustomModulesError`).
- **셀의 설정.** Odoo 설정 파일과 고객 주소는 셀의 값을 씁니다. 설정(`ControlPlaneSettings`)에서 직접 지정한 값이 셀의 값보다 우선합니다. 모듈 목록(계산에 쓰는 매니페스트)은 셀의 Odoo 설정 파일의 `addons_path` 폴더에서 읽습니다. 공유 셀의 설정 파일이 아직 없으면 저장소의 폴더를 읽고, 전용 셀의 설정 파일이 없으면 거절합니다.
- **worker와 예약 실행 서비스.** 설정 파일의 `control_plane`에 `cell`을 적을 수 있습니다. 적지 않으면 공유 셀입니다.

### 2.5 패키지 기준 업그레이드 (작업 5.4)

`upgrade-cell`은 고객마다 갱신할 모듈 목록을 만듭니다. 요청한 모듈에 더해, 그 고객에게 적용된 패키지 개정(`package_revision`)이 `custom_modules`로 가진 모듈을 넣습니다. 요금제로 만든 고객과, 적용된 개정이 저장되어 있지 않은 고객에게는 요청한 모듈만 갱신합니다. 같은 모듈은 한 번만 넣고, 예행 실행(`--rehearse`)도 같은 목록을 복사본에서 갱신합니다. 템플릿에는 요청한 모듈만 갱신합니다.

템플릿은 모든 셀이 복사하므로, 공유 셀만 갱신합니다. 전용 셀에서 `--no-templates` 없이 실행하면 `CellDoesNotOwnTemplatesError`로 거절하고 아무것도 변경하지 않습니다. 고객별 절차(정지, 덤프, 갱신, 비교, 재개, 실패 시 복원)와 실패 격리는 기존과 같습니다.

### 2.6 계층

규칙, 셀, 시험 실행 날짜 검사는 `saas/domain/`(`custom_module.py`, `cell.py`, `trial_run.py`)에 있고 외부 라이브러리에 의존하지 않습니다. 유스케이스(`check_custom_module.py`, `request_trial_run.py`, `list_cells.py`, 갱신된 `provision_tenant.py`, `change_package.py`, `upgrade_cell.py`)는 포트(`CustomModuleReaderPort`, `TrialRunAdminPort`, `CellCatalogPort`)에만 의존합니다. 구현은 `saas/infrastructure/`(`custom_module_check.py`, `cell_catalog_json.py`, `cell_registry.py`, `odoo_config.py`, `odoo_scripts/trial_run.py`)에 있고, 어댑터를 고르는 곳은 `composition.py` 하나입니다. 계층 점검 시험(`test_architecture.py`)은 그대로 통과합니다.

## 3. 계획·설계와 다르게 구현한 점

- **명령 이름.** 계획의 `custom-module check`를 `custom-module-check`로 구현했습니다. 다른 명령 이름과 같이 하이픈으로 이었습니다.
- **작업 5.0의 범위.** 계획은 '게시된 workflow를 1회 실행하도록 요청'이었지만, 시험 실행은 게시 전에 하는 실행이므로 '설치되고 컴파일된 workflow'를 대상으로 했습니다. 거절 사유에 '게시되지 않은 workflow'는 없습니다. 파일 이름도 `trial_run.py` 대신 `request_trial_run.py`입니다.
- **셀 기록.** 계획은 '이름, 모듈 경로, Odoo 주소, 코드 버전'이었습니다. 모듈 경로를 따로 적으면 Odoo 설정 파일의 `addons_path`와 어긋날 수 있어, 셀에는 Odoo 설정 파일을 적고 모듈 경로는 그 파일에서 읽습니다. 전용 모듈 허용 여부(`custom_modules_allowed`)를 추가했습니다.
- **추가한 것.** 프로세스 전체를 바꾸는 코드를 찾는 검사(2.3절)는 계획에 없었고, 작업 5.2의 결과로 추가했습니다. `cells` 명령, `--cells-file` 옵션, 설정의 `cells_file`도 추가했습니다. 전체 실행에서 시험용 셀 목록을 쓰기 위해서입니다.
- **작업 5.2의 예시 모듈 위치.** 격리 실험이 만든 예시 모듈은 `stage5/modules/`에 둡니다. 패치 모듈이 프로세스 전체를 바꾸므로, Odoo의 어떤 모듈 경로에도 들어가지 않는 위치에 두었습니다.
- **템플릿 갱신.** 계획에 없던 규칙입니다. 전용 셀은 템플릿을 갱신하지 않습니다(2.5절).

## 4. 전체 실행에서 확인한 것

`stage5/e2e_customization.py`는 제어면을 명령줄로 실행하고, 실제 Odoo와 PostgreSQL을 씁니다. 확인 항목 34개가 모두 통과했습니다(결과 파일 `stage5/result-e2e-customization.json`). 모델 호출은 없습니다.

1. 셀 2개가 목록에 나오고, 전용 셀에서 모듈이 폴더 규칙을 통과합니다. 같은 모듈을 다른 고객 이름으로 검사하면 `name` 규칙으로 거절됩니다.
2. 공유 셀은 전용 셀을 지정한 패키지와 전용 모듈이 있는 패키지를 거절하고, 아무것도 등록하거나 만들지 않습니다.
3. 전용 모듈이 있는 고객은 전용 셀에, 없는 고객은 공유 셀에 만들어집니다. 모듈과 필드는 첫 번째 고객의 DB에만 있고, 각 셀은 자기 고객만 나열하며, 다른 셀의 고객은 실행할 셀의 이름과 함께 거절됩니다.
4. 같은 고객의 다른 전용 모듈에 의존하는 두 번째 모듈이 규칙을 통과하고, 패키지 개정 2가 덤프를 받은 뒤 설치합니다.
5. 두 모듈의 시험이 고객 DB의 복사본에서 통과합니다(시험 2건).
6. 두 모듈의 코드를 바꾼 뒤, 전용 셀이 템플릿 갱신을 거절합니다. 예행 실행은 복사본에서 통과하고 아무것도 바꾸지 않습니다. 공유 셀의 업그레이드는 공유 셀의 고객만 갱신하고 전용 모듈이 있는 고객의 버전과 열은 그대로입니다. 전용 셀의 업그레이드는 그 고객에게 새 모델과 필드를 만들고, 다른 고객의 데이터 지문은 변하지 않습니다.
7. import 오류가 있는 모듈은 첫 Odoo 단계에서 멈추고 아무것도 바꾸지 않습니다. 업데이트가 실패하는 모듈은 정지 직전의 덤프로 복원되고 고객은 정지 상태로 남습니다. 다른 고객은 변하지 않습니다. 모듈을 고치고 재개한 뒤에는 업그레이드가 성공합니다.
8. 파트너에 저장 필드를 새로 추가하는 개정은 코드가 DB보다 앞서므로 Odoo 단계가 모두 시작하지 못합니다(4.2절). 업그레이드와 `suspend` 명령이 모두 아무것도 바꾸지 않고 거절됩니다. 코드를 두기 전에 정지하는 순서로는 업그레이드가 성공하고, 고객은 정지 상태로 남아 `resume`으로 재개됩니다.

### 4.1 측정한 시간

명령 27개를 실행하는 데 합계 약 223초가 걸렸습니다. 주요 명령은 다음과 같습니다(1회 측정, 부하 없음).

| 명령 | 시간 |
|---|---|
| 전용 모듈이 없는 고객 환경 생성 | 13.7초 |
| 전용 모듈이 있는 고객 환경 생성 | 16.5초 |
| 패키지 개정 2 적용(덤프, 모듈 설치) | 21.0초 |
| 복사본에서 모듈 시험 | 8.3초 |
| 전용 셀 예행 실행 | 18.2초 |
| 공유 셀 업그레이드(고객 1곳) | 23.2초 |
| 전용 셀 업그레이드(고객 1곳) | 22.6초 |
| 업데이트가 실패해 복원 | 15.2초 |
| 고친 모듈의 업그레이드 | 35.1초 |
| 정지한 고객의 업그레이드 | 13.7초 |

### 4.2 코드가 DB보다 앞서는 개정의 업그레이드 한계 (전체 실행에서 찾은 한계)

이 항목은 전체 실행의 항목 8에서 찾은 것입니다. 제어면의 Odoo 단계(계정 정지, 재개, 키 발급 등)는 `odoo-bin shell`로 실행합니다. Odoo shell은 시작할 때 사용자의 문맥을 읽는데, 이때 사용자와 파트너의 저장 열을 모두 읽습니다. 새 코드가 `res.partner`나 `res.users`에 저장 필드를 추가했는데 DB에는 아직 그 열이 없으면, shell이 `column res_partner.<필드> does not exist`로 시작하지 못합니다. 업그레이드의 첫 단계가 계정 정지이므로, 이 경우 업그레이드는 아무것도 바꾸지 못하고 `failed`로 끝납니다. 고객은 서비스를 계속하고 DB는 변하지 않으므로 안전하지만, 같은 코드로는 `suspend` 명령도 실행할 수 없습니다.

`prefetch_fields=False`를 계정 정지 스크립트에 지정해 이 문제를 줄여 보았지만, 실패 위치가 스크립트가 아니라 Odoo shell의 시작 단계(`odoo/cli/shell.py`)여서 효과가 없었고 변경을 되돌렸습니다. 계정 정지를 SQL로 바꾸면 Odoo의 캐시 무효화 신호가 가지 않아 정지한 계정의 인증이 캐시 때문에 한동안 통과할 가능성이 있으므로 하지 않았습니다. 이 가능성은 소스를 읽고 추정한 것이며 시험하지 않았습니다. 대신 운영 절차로 다룹니다. 파트너나 사용자에 필드를 추가하는 개정은 새 코드를 두기 전에 고객을 정지하고, 새 코드를 두고, 그 고객만 업그레이드하고, 재개합니다([납품 절차서](delivery-runbook.md) 3.1절). 이미 정지한 고객은 정지 단계를 건너뛰므로, 이 순서는 기존 동작만으로 가능하고 전체 실행의 항목 8이 확인합니다.

## 5. 검증 방법과 결과

### 5.1 시험과 정적 점검

| 항목 | 결과 |
|---|---|
| `saas` 전체 시험(통합 시험 포함) | 1212개 통과, 5개 건너뜀. 4단계 뒤에는 1039개였습니다. 건너뛴 5개는 실제 Odoo가 필요한 통합 시험(`SAAS_RUN_ODOO=1`)이며, 따로 실행해 5개 모두 통과했습니다(177초). |
| `saas` 단위 시험 | 1045개 통과. 4단계 뒤에는 873개였습니다. |
| `dev/smb_os` 시험 | 666개 통과(665개에서 worker 설정의 `cell` 시험 1개 추가) |
| 단위 시험 범위(`saas/domain`, `saas/application`) | 문장 3,203개 중 5개 미실행, 분기 686개 중 4개 부분 실행, 합계 99% |
| 5단계에서 새로 만든 모듈의 범위 | `cell.py`, `custom_module.py`, `trial_run.py`, `check_custom_module.py`, `list_cells.py`, `request_trial_run.py`, `upgrade_cell.py`, `provision_tenant.py` 100%, `change_package.py` 99%(5단계 이전부터 있던 분기 1개) |
| `ruff` (F, E9) | `saas/infrastructure/odoo_scripts/`의 Odoo shell 스크립트를 제외하면 `saas`, `dev/smb_os`의 변경한 파일, `stage5`의 스크립트에서 위반이 없습니다. 이 스크립트들은 shell이 넣어 주는 이름(`env`, `DATA`, `emit`)을 쓰므로 F821이 항상 나옵니다. 예시 Odoo 모듈의 `__init__.py` 8줄은 Odoo의 모듈 형식 때문에 가져온 이름을 쓰지 않아 F401이 나옵니다. |
| 계층 점검 시험(`test_architecture.py`) | 통과 |
| Odoo 회귀 | 실행하지 않았습니다. 5단계는 `custom_addons`의 Odoo 모듈을 변경하지 않았습니다. |

시험은 먼저 작성하고 실패를 확인한 뒤 구현했습니다. 예를 들어 셀 배치 시험은 `ProvisionTenant`가 `cell` 인자를 받기 전에 `TypeError`로 실패하는 것을 확인했고, 프로세스 전체를 바꾸는 코드를 찾는 시험은 구현 전에 모두 실패했습니다.

### 5.2 전체 실행

| 실행 | 결과 |
|---|---|
| `stage5/e2e_customization.py` | 확인 항목 34개 통과. 마지막 실행 전의 7회는 스크립트의 오류 2건(JSON으로 쓴 매니페스트, 바뀐 헬퍼 인자)과 4.2절의 한계를 찾는 데 썼고, 8번째 실행이 통과했습니다. 독립 검토의 지적을 반영한 뒤 다시 실행해 34개가 모두 통과했습니다(결과 파일은 이 실행의 값입니다). 끝난 뒤 만든 DB와 파일이 모두 지워졌습니다. |
| `stage2/e2e_delivered_workflow.py` | 확인 항목 38개 통과(36개에 시험 실행 요청 항목 2개 추가). 명령이 쓰는 유스케이스를 직접 호출해, 실제 Odoo의 고객 DB에서 거절 사유 5가지가 실행을 만들지 않는 것과 정상 요청이 매장 관리자의 이름으로 실행 1건을 만드는 것을 확인했습니다. 명령줄(`cli trial-run`) 자체는 단위 시험으로만 확인했습니다. 실제 모델 호출 2회. |
| `stage5/e2e_isolation.py` | 검사 28개 통과, 관찰 16건 기록. 예시 모듈을 `stage5/modules/`로 옮긴 뒤 다시 실행했고, 독립 검토의 지적을 반영한 뒤 한 번 더 실행해 같은 결과를 얻었습니다. |

### 5.3 커밋 전 독립 검토와 독립 검증

커밋하기 전에 독립 에이전트로 `/simplify`와 `/verify`를 실행했습니다. 단순화 검토는 domain과 application, infrastructure로 나누어 2개를 실행했고, 검증은 정적 분석·전체 시험·계층 검사, 명령줄 실행, 결함 주입, 문서와 코드 대조의 4개를 실행했습니다. 검토가 코드 변경 없이 통과한 항목은 계층 의존 방향(위반 0건)과 정적 분석뿐이고, 그 밖의 지적은 모두 반영했습니다.

- 단순화: 같은 문구와 조건의 반복 제거, import 순서 복구, 불필요한 `frozenset` 복사 제거, `custom_module_check.py`의 AST 판정 함수 분리, `addons_path_of` 단순화, 쓰이지 않는 상수 `RULES` 제거. 기존 단계의 커밋 코드까지 건드려야 하는 중복 정리 2건(Odoo 응답 해석의 공통 함수, Odoo shell 스크립트의 공통 코드)과 비공개 함수 이름 변경은 하지 않았습니다.
- 검토에서 찾은 결함 5건을 고쳤습니다. 아주 깊게 중첩된 표현식이 있으면 검사가 traceback으로 끝났고, 모듈 폴더 안에서 `--path .`를 쓰면 정상 모듈이 이름 위반이 되었고, 읽을 수 없는 이름의 `.py` 항목(폴더 등)이 검사를 중단시켰고, UTF-8이 아닌 코드 파일이 오류 없이 통과했고, 셀 주소 형식의 `{zone}`이 파일을 읽을 때가 아니라 주소를 만들 때 실패했습니다. 문서와 코드 대조에서는 `assets` 묶음을 집합으로 적은 모듈(`crm_livechat`)을 읽지 못하는 문제가 나와 고쳤습니다. 모두 시험을 먼저 추가해 실패하는 것을 확인했습니다.
- 문서와 코드 대조에서 나온 불일치 13건(사실 오류 2건, 문서끼리의 모순 3건, 낡은 숫자, 표현 정리)을 고쳤습니다.

### 5.4 결함 주입

결함 202건을 복사본에만 넣어 단위 시험이 실패하는지 확인했습니다. 대상은 `custom_module`, `cell`, `trial_run`, `upgrade_cell`, `request_trial_run`, `provision_tenant`, `change_package`, `list_cells`, `cell_registry`, `odoo_config`, `custom_module_check`, `cli`의 판정 조건입니다. 148건은 기존 시험이 잡았고 54건은 살아남았습니다. 살아남은 54건 중 5건은 결과가 같은 변경(동치)이고 49건은 시험 부족이었습니다. 시험 부족 49건을 잡는 시험 37개를 추가했고, 복사본에서 49건이 모두 실패로 바뀌는 것을 확인했습니다. 실제 저장소에 합친 뒤의 단위 시험 1045개가 통과합니다. 살아남은 결함은 주로 `custom_module_check.py`의 목록 상수(프로세스를 바꾸는 호출 목록에서 항목 하나가 빠져도 통과), `try` 문의 `finally`·`else` 본문, 인코딩 선언, 링크 판정이었습니다. 한계는 결함 202건을 사람이 고른 것이어서 가능한 모든 변경을 뜻하지 않는다는 점과, 통합 시험이 같은 결함을 잡는지는 확인하지 않았다는 점입니다.

## 6. 결정한 것, 한계, 확인하지 못한 것

**결정한 것.**

- 고객 전용 모듈은 기본적으로 전용 셀에 둡니다. 공유 셀의 `custom_modules_allowed`는 `false`입니다. 공유 셀에 두는 예외를 열지는 사용자가 결정합니다(2.3절의 조건 7가지).
- 셀은 파일로 관리하고 고객의 셀은 바꿀 수 없습니다. 셀을 옮기는 명령은 만들지 않았습니다. 필요하면 백업을 복원해 다른 셀의 고객으로 다시 만드는 절차를 6단계 이후에 정합니다.
- 키 파일은 제어면 전체에 1개입니다(D10). 셀마다 두지 않습니다.
- 전용 셀은 템플릿을 갱신하지 않습니다.

**한계.**

- 코드가 DB보다 앞서는 개정(4.2절)은 정지 순서를 지켜야 합니다. 이 순서를 어긴 경우 업그레이드가 아무것도 바꾸지 않고 실패하므로 안전하지만, 자동으로 복구하지는 않습니다.
- 전용 셀의 코드 버전이 공유 셀과 다르면 템플릿에서 복사한 DB가 그 코드와 맞지 않을 수 있습니다. 셀을 만든 뒤 `upgrade-cell`로 맞춥니다. 이 경우는 시험하지 않았습니다.
- 셀 단위로 실행하는 것은 명령입니다. 예약 실행 서비스, worker, 상태 점검, 사용량 내보내기는 셀마다 따로 실행해야 하고, 모든 셀을 한 번에 도는 명령은 없습니다.
- 프로세스 전체를 바꾸는 코드를 찾는 검사는 선별입니다. 다른 모듈의 도우미 함수를 거친 변경, 문자열로 만든 코드, `ctypes`, 확장 모듈은 찾지 못합니다. `foreign_import`(의존하지 않는 모듈의 코드를 가져오는 import)와 `registry_hook`(`_register_hook`)은 격리 보고서가 제안했지만 구현하지 않았습니다. 검사하려는 폴더 밖의 같은 고객의 형제 모듈은 셀의 모듈 경로에 있을 때만 알려진 모듈로 인정합니다.
- 모듈 폴더에 두는 검토 면제 목록은 만들지 않았습니다. 면제를 모듈 스스로 선언하면 검사를 피할 수 있으므로, 검토 기록은 납품 기록에 둡니다.

**확인하지 못한 것.**

- 패치된 프로세스에서 다른 고객이 데이터를 쓸 때 저장 값이 바뀌는지는 확인하지 못했습니다. 이 실험은 읽기만 했습니다. 영향을 받는 호출 위치(호출 시점에 이름을 찾는 곳과 import할 때 가져간 곳의 차이)도 호출처별로 시험하지 않았습니다.
- 서버를 스레드 방식(`workers = 0`)으로만 실행했습니다. 다중 작업자 방식에서의 import와 영향 범위는 시험하지 않았습니다.
- CPU, 메모리, DB 연결 같은 자원 격리는 시험하지 않았습니다.
- `/jsonrpc`가 DB 필터 밖의 DB 이름을 받으면 그 레지스트리를 여는지는 소스만 읽고 시험하지 않았습니다.
- DB 선택을 요청 머리글 `X-Odoo-Database`로만 했습니다. 세션 쿠키, 호스트 이름 방식, 웹 화면 로그인은 시험하지 않았습니다.
- 격리 실험에서는 모듈을 `odoo-bin -i`로 직접 설치했습니다. 패키지 명령으로 설치하는 경로는 전체 실행이 확인하지만, 패치 모듈의 제거와 제거 뒤에 프로세스에 남는 변경은 시험하지 않았습니다.
- Windows 개발 환경에서만 실행했고 Docker와 Linux에서는 실행하지 않았습니다.
- `trial-run`이 만든 실행을 worker가 실제 모델로 실행하고 게시까지 이어지는 흐름은 3단계 예행 실행의 방식과 같아 이번에 다시 확인하지 않았습니다. 2단계 전체 실행이 확인한 것은 명령의 요청과 거절입니다. 매장 관리자가 쓰는 화면 버튼은 만들지 않았습니다(9단계).

## 7. 운영

셀과 전용 모듈의 운영 절차는 [납품 절차서](delivery-runbook.md)의 3.1절에 있습니다. 명령의 요약은 다음과 같습니다.

```bash
cli cells                                                      # 모든 셀과 각 셀의 고객
cli [--cell <셀>] custom-module-check --tenant <고객> --path <모듈 폴더>
cli [--cell <셀>] provision --package <명세 파일> --request-key <키>
cli [--cell <셀>] upgrade-cell --module agentic_smb --no-templates [--tenants <고객>] [--rehearse]
cli [--cell <셀>] trial-run --tenant <고객> --store <매장> --workflow <id> --connection <연결> --date <날짜>
cli init-control                                               # 기존 제어 DB에 tenants.cell 열을 추가합니다(1회)
```

`cli`는 `.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli`를 줄여 쓴 것입니다. 시험 모듈을 켜고 Odoo를 실행하는 명령(`--test-enable`)은 `--http-port`를 지정해야 합니다. 지정하지 않으면 기본 포트 8069에 연결하려고 시도합니다.

## 8. 파일

**도메인과 유스케이스**

- `saas/domain/custom_module.py`, `saas/domain/cell.py`, `saas/domain/trial_run.py`, `saas/domain/errors.py`(셀 오류), `saas/domain/tenant.py`와 `saas/domain/package.py`(셀 소속)
- `saas/application/check_custom_module.py`, `request_trial_run.py`, `list_cells.py`, `provision_tenant.py`, `change_package.py`, `upgrade_cell.py`, `ports.py`, `dtos.py`, `errors.py`

**인프라**

- `saas/infrastructure/custom_module_check.py`, `cell_catalog_json.py`, `cell_registry.py`, `odoo_config.py`, `odoo_scripts/trial_run.py`, `odoo_shell_admin.py`, `postgres_support.py`(`cell` 열), `composition.py`, `cli.py`
- `saas/config/cells.json`, `dev/smb_os/tenant_runtime.py`(worker 설정의 `cell`)

**시험과 전체 실행**

- `saas/tests/unit/domain/test_custom_module.py`, `test_cell.py`, `test_trial_run.py`
- `saas/tests/unit/application/test_check_custom_module.py`, `test_trial_run.py`, `test_list_cells.py`, `test_upgrade_cell.py`, `test_provision_package.py`, `test_change_package.py`
- `saas/tests/unit/test_custom_module_reader.py`, `test_cell_catalog_json.py`, `test_cell_registry.py`, `test_odoo_config.py`, `test_composition.py`, `test_cli.py`
- `docs/implementation/b2b-custom-package/stage5/e2e_customization.py`(전체 실행), `e2e_isolation.py`(격리 실험), `static_rules_prototype.py`(검사의 시제품), `modules/`(예시 모듈 2개), 각 결과 파일
