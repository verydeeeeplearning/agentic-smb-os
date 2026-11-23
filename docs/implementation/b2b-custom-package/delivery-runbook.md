# 납품 절차서

기준일: 2026년 11월 11일  
대상 독자: 고객 환경을 만들고 납품하는 공급사 담당자  
관련 문서: [커스터마이징 규칙과 전용 셀의 구현 기록](05-customization.md), [인수 점검과 납품 절차의 구현 기록](03-acceptance-and-delivery.md), [Connector 공통 규격과 운영자 연결 등록의 구현 기록](04-connector-framework.md), [키 교체 명령과 실제 연결 점검 항목의 구현 기록](06-stage6-preparation.md), [패키지 구성 모델과 고객 환경 생성](01-package-model.md), [제공 workflow의 게시, 설치, 예약 실행](02-delivered-workflow.md), [재고 보충의 실제 회사 적용 구현 기록](08-customer-replenishment.md), [운영 절차서](../saas-agent-platform/operations-runbook.md)

이 문서는 고객 1곳의 요청을 받은 때부터 고객 환경을 납품할 때까지의 순서를 설명합니다. 납품 가능 여부는 인수 점검 명령 `acceptance`의 결과로 판단합니다. 모든 점검 항목이 통과해 판정이 `accepted`가 되면 납품할 수 있습니다.

명령은 저장소 최상위 폴더에서 `.venv-smb-agent`의 Python으로 실행합니다. 아래에서 `cli`는 `.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli`를 줄여 쓴 것입니다.

## 1. 전체 순서

| 순서 | 담당 | 하는 일 | 방법 | 산출물 |
|---|---|---|---|---|
| 1 | 공급사 | 고객의 요청을 기능 단위로 나누어 적습니다. | 2절의 요청 목록 양식 | 요청 목록 |
| 2 | 공급사 | 각 요청을 기능 묶음과 대응시킵니다. 대응하는 묶음이 없는 요청은 처리 방법을 결정해 적습니다. | `cli bundles`, 2절의 대응표 양식 | 대응표 |
| 3 | 공급사 | 대응표의 묶음으로 패키지 명세 초안을 만들고 검사합니다. | `cli package-draft`, `cli package-validate` | 패키지 명세 파일 |
| 4 | 고객, 공급사 | 범위와 제외 항목을 합의합니다. 가격은 이 절차의 범위 밖입니다. | 대응표와 명세 파일 | 확정 명세 |
| 5 | 공급사 | 고객 환경을 만듭니다. | `cli provision --package` | 고객 환경(사용 중 상태) |
| 6 | 고객의 매장 관리자, 공급사 | 매장, 연결, 상품 대응, 첫 수집, 시험 실행, 게시, 예약 시작을 진행합니다. | 4절 | 납품 준비가 끝난 고객 환경 |
| 7 | 공급사 | 인수 점검을 실행합니다. `accepted`가 아니면 통과하지 못한 항목을 조치하고 다시 실행합니다. | `cli acceptance` | 인수 점검 기록 |

6번과 7번은 번갈아 진행할 수 있습니다. 인수 점검은 고객 DB를 읽기만 하므로, 6번의 각 작업을 마칠 때마다 실행해 남은 항목을 확인할 수 있습니다. 실행할 때마다 결과가 제어 DB에 기록됩니다.

## 2. 요청 접수와 대응표 (순서 1, 2)

요청 목록은 고객이 원하는 기능을 문장 그대로 적은 표입니다. 요청 1개에는 기능 1개만 적습니다. 대응표는 각 요청에 기능 묶음을 대응시킨 표입니다.

판매 가능한 기능 묶음은 다음 명령으로 조회합니다. 출력에는 묶음마다 설치하는 모듈, 켜는 도구 묶음, 제공 workflow, 먼저 필요한 묶음(`requires`), 묶음이 선언한 인수 점검 항목(`checks`)이 있습니다.

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli bundles
```

**요청 목록 양식**

| 번호 | 고객의 요청 (문장 그대로) | 요청한 사람 | 받은 날짜 |
|---|---|---|---|
| Q1 | | | |

**대응표 양식**

| 번호 | 대응하는 기능 묶음 | 대응하는 묶음이 없을 때의 결정 |
|---|---|---|
| Q1 | (묶음 식별자, 여러 개일 수 있음) | (비워 둠) |
| Q2 | (없음) | 제외, 맞춤 개발, 이후 단계 중 하나와 그 이유 |

대응하는 묶음이 없는 요청은 비워 두지 않습니다. '이번 납품에서 제외', '고객 전용 모듈로 맞춤 개발', '이후 단계에서 제공' 중 하나를 결정하고 이유를 적습니다. 고객 전용 모듈은 3.1절의 규칙과 셀 배치를 따라 개발하고 설치합니다.

대응표는 JSON 파일로 저장할 수 있습니다. 예행 실행에서 사용한 예시는 [`stage3/rehearsal/mapping.json`](stage3/rehearsal/mapping.json)입니다. 이 예시의 고객은 요청 5개를 냈고, 그중 4개가 묶음 3개에 대응되었으며, '네이버 예약 주문 반영' 1개는 대응하는 묶음이 없어 제외로 결정했습니다.

## 3. 패키지 명세와 고객 환경 생성 (순서 3, 4, 5)

대응표에 적힌 묶음 식별자를 쉼표로 이어 `package-draft`에 전달합니다. 이 명령은 아무것도 변경하지 않고 명세 파일만 만듭니다.

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli package-draft --tenant cafe001 --bundles sales.orders,inventory.stock,pos.toss_sales --model-budget-micro-usd 3000000 --out customers/cafe001-r1.json
```

`package-draft`는 다음과 같이 동작합니다.

- 모든 패키지에 필요한 묶음(`platform.core`)과, 요청한 묶음이 `requires`로 선언한 묶음을 자동으로 추가합니다. 추가한 묶음은 출력의 `added_bundles`에 표시합니다. 담당자는 이 목록을 대응표와 비교해, 고객이 요청하지 않았지만 함께 설치되는 묶음을 고객에게 설명해야 합니다.
- 포함된 묶음이 제공하는 workflow를 모두 명세에 넣습니다. 고객이 원하지 않는 workflow는 파일에서 삭제합니다.
- 포함된 묶음이 제공하는 연결 도구(`connectors`, 예: `toss_place`)도 모두 명세에 넣습니다. `pos.toss_sales` 묶음은 2026-11-11부터 `toss_place`를 제공합니다. 고객이 쓰지 않는 연결 도구는 파일에서 삭제합니다. 연결 도구를 삭제하면 그 공급자의 실제 연결 점검(`live_connection_registered`)도 생기지 않습니다.
- `--out`으로 지정한 파일이 이미 있으면 거절합니다(종료 코드 2). 합의한 명세 파일을 실수로 변경하지 않기 위해서입니다.
- `--revision`의 기본값은 1입니다. 이미 있는 고객의 다음 개정을 만들 때는 `cli package-show --tenant <고객>`의 `applied_revision`에 1을 더한 값을 지정합니다.
- `--model-budget-micro-usd`는 월 모델 예산입니다(100만분의 1달러 단위). 지정하지 않으면 배포 환경의 기본값을 사용합니다.

명세 파일은 사람이 수정할 수 있는 JSON입니다. 수정한 뒤에는 반드시 검사 명령을 실행합니다. 검사 명령은 명세가 설치할 모듈, 켤 도구 묶음, 준비 단계, workflow를 출력하고 아무것도 변경하지 않습니다.

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli package-validate --file customers/cafe001-r1.json
```

고객과 범위를 합의한 뒤에 고객 환경을 만듭니다. 요청 키는 임의의 문자열이며, 같은 키로 다시 실행하면 저장된 결과를 반환합니다.

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli provision --package customers/cafe001-r1.json --request-key cafe001-2026-11-10
```

이 명령은 템플릿 DB를 복제하고, 부족한 모듈을 설치하고, 준비 단계를 실행하고, 관리자 계정, 서비스 키, 도구 묶음 목록, 실행 저장소, 모델 계정을 만들고, 제공 workflow 목록을 고객 DB에 기록합니다. 실패했을 때의 조치는 [1단계 구현 기록](01-package-model.md)의 7절에 있습니다.

### 3.1 고객 전용 모듈과 전용 셀

고객이 공통 기능 묶음으로 해결할 수 없는 기능을 요청하면, 설정(수준 1)과 Agent 자산(수준 2)으로 해결할 수 있는지 먼저 확인합니다. 해결할 수 없을 때만 그 고객만 쓰는 모듈(수준 3)을 만듭니다.

**모듈 규칙.** 모듈 이름은 `customer_<고객 식별자>_<이름>`이고, 폴더 이름과 같아야 합니다. 폴더의 위치는 고객을 둘 셀의 모듈 경로(`addons_path`) 안입니다. 모듈은 공통 모듈과 같은 고객의 다른 전용 모듈에만 의존할 수 있습니다. 모듈은 자기 시험(`tests/test_*.py`의 시험 메서드)을 가져야 합니다. 모듈은 자기 폴더 밖의 파일을 `data`, `demo`, `assets` 항목으로 가리킬 수 없습니다. 아래 명령은 이 규칙을 검사합니다. 명령은 모듈의 코드를 실행하지 않고 파일을 읽기만 하며, 위반이 있으면 종료 코드 4로 끝나고 위반 규칙을 모두 출력합니다.

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli [--cell <셀>] custom-module-check --tenant cafe001 --path <모듈 폴더>
```

규칙을 지키는 모듈도 Odoo 프로세스 전체를 바꾸는 코드를 가질 수 있습니다. 예를 들어 다른 모듈의 함수를 교체하면, 그 모듈을 설치하지 않은 고객도 같은 프로세스를 쓰는 한 영향을 받습니다. 보고의 `shared_cell_findings`는 이런 코드가 있는 위치를 알려 주고, `shared_cell_ready`는 규칙을 모두 지키고 이런 코드도 없을 때만 `true`입니다. `shared_cell_ready`가 `false`인 모듈은 그 고객 전용 셀에만 둡니다. 이 검사는 문법만 읽는 선별 단계이므로, 다른 코드를 만들어 실행하는 코드(`dynamic_code`)는 사람이 읽어야 합니다. 공유 셀에 전용 모듈을 둘 수 있는 조건은 [5단계 구현 기록](05-customization.md)의 2.3절에 있습니다.

**셀 배치.** 고객은 생성될 때 정한 셀 1개에 속하고, 셀은 바꿀 수 없습니다. 셀은 `saas/config/cells.json`에 적습니다. 셀마다 이름, Odoo 설정 파일(모듈 경로 포함), 고객 주소 형식, 코드 버전 이름, 전용 모듈 허용 여부를 정합니다. 공유 셀(`shared`)은 전용 모듈을 허용하지 않습니다. 전용 모듈이 있는 패키지는 전용 모듈을 허용하는 셀에서만 만들고 변경할 수 있습니다. 패키지 명세의 `cell` 항목에 셀 이름을 적으면, 다른 셀에서 만들거나 변경하려는 시도를 거절합니다.

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli cells
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli --cell <셀> provision --package customers/cafe001-r1.json --request-key cafe001-2026-11-11
```

**셀을 지정하는 명령.** 옵션 `--cell`을 생략하면 공유 셀에서 실행합니다. 명령은 지정한 셀의 고객만 조회하고 변경합니다. 다른 셀의 고객을 지정하면 거절하고(종료 코드 2), 실행해야 하는 셀의 이름을 알려 줍니다. 목록, 업그레이드, 백업 일정, 상태 점검, 사용량 내보내기는 셀 단위로 실행합니다. `cells` 명령만 모든 셀과 각 셀의 고객을 보여 줍니다. 예약 실행 서비스와 worker는 셀마다 따로 실행합니다. 예약 실행 서비스의 설정 파일에는 `{"cell": {"control_plane": {"cell": "<셀>"}}}`를, worker의 설정 파일에는 `{"assignment": {"control_plane": {"cell": "<셀>"}}}`를 적습니다. 적지 않으면 공유 셀의 고객만 대상으로 합니다.

**제어 DB 갱신.** 셀 기능을 추가하기 전에 만든 제어 DB는 `cli init-control`을 1회 실행해야 합니다. 이 명령이 `tenants` 표에 `cell` 열을 추가하고, 기존 고객은 공유 셀로 기록합니다.

**업그레이드.** `upgrade-cell`은 고객의 패키지에 적용된 개정의 `custom_modules`를 요청한 모듈(`--module`)과 함께 갱신합니다. 템플릿과 전용 모듈이 없는 고객은 요청한 모듈만 갱신합니다. 템플릿은 모든 셀이 복사하므로 공유 셀만 갱신합니다. 전용 셀에서는 `--no-templates`를 붙여야 하고, 붙이지 않으면 아무것도 변경하지 않고 거절합니다(종료 코드 2). 전용 셀의 코드 버전이 공유 셀과 다르면, 셀을 만든 뒤 `upgrade-cell`로 고객 DB를 그 셀의 코드에 맞춥니다.

**전용 모듈을 변경한 뒤의 업그레이드 순서.** 먼저 새 코드를 셀의 모듈 폴더에 두고, `upgrade-cell --module agentic_smb --no-templates --tenants <고객> --rehearse`로 복사본에서 확인한 뒤 `--rehearse` 없이 실행합니다. 업그레이드가 실패했을 때의 결과는 원인에 따라 다릅니다.

| 원인 | 결과 |
|---|---|
| 모듈의 Python 코드를 가져오지(import) 못합니다. | 첫 Odoo 단계(계정 정지)에서 실패합니다. 결과는 `failed`이고 상세(`detail`)에 `nothing was changed`가 표시됩니다. 고객은 서비스를 계속하고 DB는 변하지 않습니다. 코드를 고치고 다시 실행합니다. |
| 업데이트 중에 실패합니다(데이터 파일 오류 등). | 정지 직전에 받은 덤프로 복원합니다. 결과는 `rolled_back`이고, 고객은 정지 상태로 남습니다. 모듈을 고친 뒤 `resume`으로 서비스를 재개하고 다시 실행합니다. |
| 개정이 `res.partner`나 `res.users`에 저장 필드를 새로 추가합니다. | 아래 설명과 같이 첫 Odoo 단계에서 실패하고, `suspend` 명령도 실패합니다. 아무것도 변경하지 않습니다. |

세 번째 경우에는 새 코드가 DB보다 앞서 있습니다. 제어면의 Odoo 단계(계정 정지, 재개)는 Odoo shell로 실행하고, Odoo shell은 시작할 때 사용자와 파트너의 저장 열을 모두 읽습니다. 업데이트 전의 DB에는 새 열이 없으므로 shell이 시작하지 못합니다. 모듈 자체의 모델에 필드를 추가하는 개정에는 이 문제가 없습니다. 파트너나 사용자에 필드를 추가하는 개정은 다음 순서로 업그레이드합니다.

1. 새 코드를 두기 전에, 지금의 코드로 `suspend --tenant <고객>`을 실행해 고객을 정지합니다.
2. 새 코드를 셀의 모듈 폴더에 둡니다.
3. `upgrade-cell --module agentic_smb --no-templates --tenants <고객>`을 실행합니다. 이미 정지한 고객은 정지 단계를 건너뛰고 덤프, 업데이트, 비교를 진행하며, 정지 상태로 남습니다.
4. `resume --tenant <고객>`으로 서비스를 재개합니다.

제품 모듈 갱신은 [배포 계획 절차](../saas-agent-platform/operations-runbook.md#51-순서)를 따릅니다. `upgrade-plan`의 `suspend_first`에서 새 코드를 두기 전에 정지할 고객을 확인합니다.

## 4. 고객 환경의 준비 (순서 6)

새 고객 환경에서는 결정 위임과 발주 자동 승인이 꺼져 있습니다. 대표가 사업장과 기간을 정해 위임을 만들거나, 해당 재고 보충 환경의 금액 기준을 확정하면 적용됩니다. 가상 매장에서 확인한 동작은 [결정함, 위임, 업무 규칙과 오늘 화면](09-decisions-rules.md)에 있습니다.

고객 환경을 만든 직후에 인수 점검을 실행하면, 제어면이 처리한 항목(모듈 설치, 도구 묶음, 준비 단계)만 통과하고 나머지는 '매장 없음'으로 실패합니다. 나머지 항목은 아래 작업을 마쳐야 통과합니다.

| 작업 | 담당 | 현재 가능한 방법 | 작업 뒤에 통과하는 점검 항목 |
|---|---|---|---|
| 사업장 생성 | 사업장 관리자 | Odoo의 '우리 사업장' 화면에서 사업장을 만듭니다. 만든 사람은 관리자 권한을 가진 구성원이어야 합니다. 사업장을 만들면 제공 workflow의 정의와 시험 후보가 함께 만들어집니다. | `store_ready`, `workflow_installed` |
| 서비스 계정을 사업장 구성원으로 추가 | 사업장 관리자 | '우리 사업장' 화면에서 '접근할 사용자'에 '자동 실행 계정: 실행 제어'(`svc_control_worker`)와 '자동 실행 계정: 운영 조회'(`svc_operations_worker`)를 추가합니다. 사업장을 만들 때 함께 추가할 수 있습니다. | `run_account_joined`, `collect_account_joined` |
| POS 연결 등록 | 공급사 | `cli connector-register`로 연결을 등록합니다(4.2절). 공급자의 인증 정보는 제어면의 암호화 비밀 저장소에 저장하고, 고객 DB에는 저장 이름만 기록합니다. 매장 관리자가 화면에서 등록한 공개 가상 매장 연결은 이 점검 항목에 포함하지 않습니다. | `connection_registered` (공급자가 실제 계정으로 검증된 뒤에는 `live_connection_registered`도 포함) |
| 첫 수집과 대조 | 공급사 | `schedule_service.py --collect-day`로 영업일 1개의 상품 목록과 주문을 수집하고, 판매 주문으로 반영하고, 대조합니다(4.3절). | `catalog_collected`, `orders_collected`, `day_reconciled` |
| 상품 대응 | 매장 관리자 | 'POS 상품과 대응' 화면에서 POS의 상품 코드마다 Odoo 상품을 지정합니다. 상품 목록을 1회 수집한 뒤에 가능합니다. 대응을 마치면 공급사가 첫 수집 명령을 다시 실행해 대응된 주문을 판매 주문으로 반영합니다. | (점검 항목 없음. 대응하지 않은 상품의 주문은 판매 주문으로 반영되지 않습니다.) |
| 당일 주기 수집 시작 (선택) | 매장 관리자 | '공급자 자료·복구' 메뉴의 '자료·복구 상태'에서 연결을 열고, 'POS 매출 반영'의 '당일 주기 수집 시작'을 눌러 간격(5분 이상)을 정합니다(4.4절). 켜지 않으면 주문은 영업일 마감 뒤에만 수집됩니다. | (점검 항목 없음) |
| 시험 실행 | 매장 관리자, 공급사 | 공급사가 `trial-run` 명령으로 매장 관리자의 이름으로 시험 실행을 요청하고(4.5절), worker가 실제 모델로 실행합니다. '검증 완료'로 끝나야 게시할 수 있습니다. | (게시의 선행 조건) |
| 게시 | 매장 관리자 | 'Agent 제작' 메뉴의 'Agent 정의'에서 workflow의 정의를 열고, 컴파일 결과의 '검증한 합성 자산 게시' 버튼을 누릅니다. 게시하면 예약이 꺼진 상태로 만들어집니다. | `workflow_published` |
| 예약 시작 | 매장 관리자 | 'Agent 실행 예약' 화면에서 '예약 실행 시작'을 누릅니다. 예약을 켠 날의 영업일부터 실행됩니다. | `schedule_enabled` |

현재 구현에는 아래 제약이 있습니다. 담당자는 납품 일정을 정할 때 이 제약을 고려해야 합니다.

- **실제 매장을 연결할 수 없습니다.** 인증 정보를 저장하고 연결을 등록하는 경로는 있지만, 서버가 실제 매장 모드(`live_readonly`)를 거절합니다. 토스플레이스의 주문, 상품 목록, 결제 기능이 모두 '실제 계정으로 검증 전' 상태이기 때문입니다. 이 상태는 6단계에서 실제 계정으로 검증한 뒤에 변경합니다. 따라서 현재 `accepted` 판정은 가상 매장으로 흐름 전체가 동작한다는 뜻입니다. 공급자 등록 파일(`providers/<공급자>.json`)에서 주문과 상품 목록이 모두 '사용 가능'으로 바뀌면, 그 공급자의 연결 도구를 선택한 패키지에는 점검 항목 `live_connection_registered`가 자동으로 추가됩니다(5절). 이미 `accepted`였던 고객도 다음 인수 점검에서 이 항목이 통과하지 못하면 `rejected`가 됩니다. 이 변경은 의도한 동작입니다. 가상 매장으로만 납품한 고객이 실제 매장을 연결했는지 확인해야 하기 때문입니다.

  공급자 등록 파일은 다음 순서로 변경합니다. 이유는 제어면이 점검을 실행할 때마다 파일을 읽는 반면, Odoo는 모듈을 불러올 때만 읽기 때문입니다. 먼저 모든 셀에 변경한 파일을 배포하고 Odoo 프로세스를 다시 시작합니다. 다음으로 제어면 서버에 같은 파일을 배포합니다. 마지막으로 실제 매장 연결을 등록합니다. 순서를 바꾸면 제어면이 항목을 먼저 요구하지만 Odoo가 아직 옛 파일을 읽고 있어서, 인수 점검은 `rejected`가 되고 조치인 연결 등록은 `actual_store_authorization_not_configured`로 거절됩니다. 파일을 변경하기 전에 고객마다 `cli acceptances --tenant <고객>`으로 가장 최근 판정을 기록해 두면, 변경 뒤에 `rejected`로 바뀐 고객을 구분할 수 있습니다.
- **시험 실행을 요청하는 화면이 없습니다.** 공급사는 제어면 명령 `trial-run`으로 요청하고(4.5절), 요청된 실행은 worker(`dev/smb_os/pack_worker.py --run <실행 식별자>`)가 제어면에서 임대를 받아 실행합니다. 매장 관리자가 쓰는 화면 버튼은 9단계에서 만듭니다.
- **서비스 계정을 구성원으로 추가하지 않으면 오류가 표시되지 않습니다.** 이 경우 예약 실행 서비스는 그 매장의 실행 대상을 조회하지 못하고 '실행 대상 없음'으로 끝납니다. 인수 점검의 `run_account_joined`와 `collect_account_joined`가 이 누락을 찾습니다.

### 4.1 비밀 저장소의 키 파일 (키 파일 생성은 배포 환경마다 1회)

공급자의 인증 정보는 암호화 비밀 저장소에만 저장합니다. 암호화 비밀 저장소는 키 파일 1개로 값을 암호화하며, 키 파일의 위치는 환경 변수 `SMB_OS_SECRET_KEY_FILE`로만 지정합니다. 이 변수가 없으면 `connector-register`는 거절합니다(종료 코드 2).

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli secret-key-new --out <키 파일 경로>
```

키 파일을 만든 뒤에는 제어면 명령, 모델 게이트웨이, 예약 실행 서비스를 실행하는 모든 환경에 `SMB_OS_SECRET_KEY_FILE`을 설정합니다. 이미 고객 환경이 있는 배포 환경은 다른 명령이 실행되지 않는 동안 아래 명령을 1회 실행해, 평문 파일에 저장된 비밀값을 암호화 저장소로 옮깁니다.

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli secrets-encrypt
```

키 파일에는 다음 규칙이 있습니다.

- 키 파일은 비밀 폴더 밖에 둡니다. 비밀 폴더 안의 경로를 지정하면 거절합니다. 비밀 폴더의 사본에 키가 함께 들어가지 않게 하기 위해서입니다.
- `secret-key-new`는 이미 있는 파일을 덮어쓰지 않습니다. 키 파일을 잃으면 저장된 비밀값을 읽을 수 없으므로, 키 파일은 비밀 폴더와 다른 매체에 따로 백업해야 합니다.
- 암호화된 비밀값이 있는 비밀 폴더에서 변수 없이 명령을 실행하면, 평문 저장소를 사용하지 않고 거절합니다.
- 운영 환경에서 키 파일은 제어면 서버의 비밀 폴더 밖에 두고, 서비스 계정만 읽을 수 있게 권한을 설정하며, 비밀 폴더와 다른 매체에 2부를 백업합니다. 제어면 전체에 키 파일 1개를 사용하고 셀마다 두지 않습니다. 보관 담당자와 백업 매체는 운영 조직이 지정합니다.
- 키 교체는 `secrets-rekey` 명령으로 합니다. 절차는 아래 '키 교체'에 있습니다.

**키 교체**

키 교체는 3가지 경우에 필요합니다. 키 파일이 유출되었다고 의심될 때, 키를 보관하던 담당자가 바뀔 때, 정기 교체 시점이 되었을 때입니다. 실제 공급자 인증 정보를 처음 저장하기 전에 1회 연습하는 것을 권장합니다. 교체 명령은 사용 중인 키 파일을 수정하지 않고, 새 키 파일을 추가로 받습니다. 따라서 명령이 어느 시점에 멈춰도 옛 파일과 옛 키가 남아 있습니다. 이 명령은 암호화 파일(`<고객>.secrets.json`)만 다루므로, 평문 파일(`<고객>.json`)이 남아 있으면 앞에서 설명한 `secrets-encrypt`로 먼저 옮깁니다.

1. 새 키 파일을 만들고, 만든 직후 백업합니다. 새 키 파일은 사용 중인 키 파일과 다른 경로여야 하며, 비밀 폴더 밖이어야 합니다. 3번을 실행하면 비밀 폴더의 모든 파일을 새 키로만 열 수 있으므로, 백업은 실행 전에 해야 합니다. 비밀 폴더와 다른 매체에 2부를 백업하고, 운영체제의 접근 권한으로 서비스 계정만 읽을 수 있게 설정합니다. `secret-key-new`가 설정하는 파일 권한은 Windows에서 효과가 없습니다.

   ```bash
   .venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli secret-key-new --out <새 키 파일 경로>
   ```

2. 먼저 `--dry-run`으로 점검합니다. 이 명령은 모든 값을 옛 키로 열어 새 키로 다시 암호화하고, 새 키로 다시 읽어 원래 값과 비교합니다. 암호화 파일은 바꾸지 않고, 보고서에는 값이 들어 있지 않습니다. 다만 이 명령도 실행되는 동안 비밀 폴더의 잠금을 잡으며, 잠금 파일(`.lock`)이 없으면 만듭니다. 따라서 다른 제어면 명령이 값을 쓰는 시간을 피합니다. 환경 변수 `SMB_OS_SECRET_KEY_FILE`은 옛 키 파일을 가리켜야 합니다.

   ```bash
   .venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli secrets-rekey --new-key-file <새 키 파일 경로> --dry-run
   ```

3. 같은 명령에서 `--dry-run`을 빼고 실행합니다. 이 명령은 실행이 끝날 때까지 비밀 폴더의 잠금을 유지합니다. 그 사이에 다른 명령이 값을 쓰려고 하면 기다린 뒤 실패하므로, 다른 제어면 명령이 실행되지 않는 시간에 실행해야 합니다. 값을 읽는 쪽(모델 게이트웨이, 예약 실행 서비스)은 잠금을 기다리지 않아서, 이미 교체된 파일을 옛 키로 읽으면 오류가 납니다. 따라서 실행 전에 이 두 서비스를 중지하고, 4번에서 다시 시작합니다. 값이 많을수록 시간이 값 개수의 제곱에 가깝게 늘어납니다(값 1,200개에서 약 17초, 1,500개에서 약 32초). 보고서의 `backup`은 이번 실행이 옛 키로 암호화된 파일을 복사해 둔 폴더의 경로입니다. `tenants`는 고객별로 이번에 다시 암호화한 값의 수(`rekeyed`)와, 이전 실행이 이미 새 키로 바꾸어 읽기만 한 값의 수(`already_new`)입니다. 명령은 끝에서 모든 값을 새 키로 다시 읽어 확인합니다. 실패하면 종료 코드 1로 끝나고 JSON 오류를 표준 오류로 출력합니다.

   ```bash
   .venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli secrets-rekey --new-key-file <새 키 파일 경로>
   ```

4. 제어면 명령, 모델 게이트웨이, 예약 실행 서비스를 실행하는 모든 환경에서 `SMB_OS_SECRET_KEY_FILE`을 새 키 파일로 바꾸고 다시 시작합니다. 환경 변수를 바꾸지 않아 옛 키 파일을 계속 쓰는 프로세스는 `was written with another key`(다른 키로 쓰인 파일) 오류로 거절되며, 값이 없는 것으로 오인하지 않습니다.
5. 새 키가 맞게 적용되었는지 확인합니다. 새 환경 변수로 `cli connectors --tenant <고객>`을 실행해 오류 없이 저장 이름이 나오면 그 환경은 새 키를 쓰는 것입니다. 이 명령은 값을 출력하지 않으며, 고객 파일에 기록된 키 식별자만 확인합니다. `was written with another key` 오류가 나오면 그 환경의 `SMB_OS_SECRET_KEY_FILE`이 아직 옛 키 파일을 가리키는 것입니다.
6. 새 키로 운영이 안정되면 옛 키 파일과 `backup` 폴더를 폐기합니다. 키 유출 때문에 교체한 경우에는 옛 키로 읽을 수 있는 모든 사본이 남아 있으면 교체의 효과가 없습니다. 따라서 옛 키 파일, 모든 `backup` 폴더, 이전에 다른 매체에 만든 비밀 폴더 백업을 모두 폐기해야 합니다. 값을 쓰다 강제로 종료된 흔적인 임시 파일(`*.tmp`)이 비밀 폴더에 남아 있으면 옛 키로 암호화된 채 있으므로, 함께 삭제합니다.

**중단되었을 때.** 복사나 교체 도중 디스크나 권한 오류로 멈추면 명령은 종료 코드 1로 끝납니다. 이때 오류 메시지는 일부 파일이 이미 새 키로 바뀌었을 수 있다는 점, 같은 명령을 다시 실행해야 한다는 점, 옛 파일을 보관한 폴더의 경로를 알려 줍니다. 같은 명령을 같은 새 키 파일로 다시 실행하면 이미 새 키로 바뀐 파일은 읽기만 하고, 나머지를 이어서 바꿉니다. 재실행은 자기 `backup` 폴더를 새로 만들고 그때까지 바뀌지 않은 파일만 넣으므로, 중단된 실행의 `backup` 폴더와 재실행의 `backup` 폴더가 모두 남습니다. 프로세스가 강제로 종료되어 오류 메시지를 받지 못했다면, 비밀 폴더가 있는 폴더에서 `<비밀 폴더 이름>.before-rekey-<시각>` 폴더를 모두 찾아 보관합니다. 다시 암호화할 파일이 없으면 보고서의 `backup`은 `null`입니다.

중단된 실행이 임시 폴더(`<비밀 폴더 이름>.rekey-staging-<시각>`)를 남겼을 수 있습니다. 이 폴더에는 새 키로 암호화한 값이 들어 있으며, 다음 실제 실행이 지웁니다. 다시 실행하지 않을 때는 직접 삭제합니다. 옛 키로도 새 키로도 열리지 않는 파일이 있거나 이름이 고객 파일 형식이 아닌 `*.secrets.json` 파일이 있으면, 명령은 아무것도 바꾸지 않고 거절합니다.

**되돌리기.** 방법은 두 가지입니다. 첫 번째는 `SMB_OS_SECRET_KEY_FILE`이 새 키 파일을 가리키는 상태에서 `--new-key-file <옛 키 파일 경로>`로 같은 명령을 다시 실행하는 방법입니다. 교체 뒤에 쓴 값도 모두 옛 키로 바뀌므로, 이 방법을 기본으로 사용합니다. 두 번째는 가장 먼저 만든 `backup` 폴더의 파일을 비밀 폴더에 복사하고 `SMB_OS_SECRET_KEY_FILE`을 옛 키 파일로 되돌리는 방법입니다. 이 방법은 교체한 뒤에 비밀값을 쓴 적이 없을 때만 사용할 수 있습니다. 교체 뒤에 고객을 만들었거나 인증 정보를 다시 등록했다면, 복사가 그 값을 없애고 새 키로 암호화된 파일을 남겨서 비밀 폴더가 옛 키 하나로 읽히지 않습니다. 복사하는 동안에는 다른 제어면 명령이 실행되지 않아야 합니다.

이 명령은 Windows에서만 실행해 확인했습니다. Linux 서버와 Docker, 여러 서버가 같은 비밀 폴더를 공유하는 구성은 확인하지 않았습니다.

### 4.2 POS 연결 등록

매장 관리자에게 받을 것은 2가지입니다. 첫 번째는 '우리 매장' 화면의 '기록 정보'에 표시되는 '매장 참조'입니다. 두 번째는 공급자가 발급한 인증 정보입니다. 인증 정보는 명령 인자로 전달할 수 없고, 표준 입력으로 JSON 객체 1개를 전달합니다. 토스플레이스의 항목은 `access_key`와 `secret_key`입니다.

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli connector-register --tenant cafe001 --store <매장 참조> --provider toss_place --merchant-ref <공급자의 매장 번호> --name "성수 본점 토스" --mode mock_contract
```

명령을 실행한 뒤 `{"access_key": "...", "secret_key": "..."}`를 입력하고 입력을 끝냅니다. 인증 정보를 파일에 저장해 전달했다면 그 파일을 삭제합니다.

| 선택 항목 | 의미 |
|---|---|
| `--mode` | 필수입니다. `mock_contract`는 worker와 같은 컴퓨터에서 실행하는 가상 매장이고, `live_readonly`는 공급자의 실제 매장입니다. 가상 매장 모드의 연결은 등록한 인증 정보를 그 컴퓨터의 가상 매장 주소로 전송하므로, 실제 매장의 인증 정보를 `mock_contract`로 등록하지 않습니다. |
| `--fulfilment` | `immediate`(기본값)는 판매 주문을 확정하면서 출고를 완료합니다. `deferred`는 판매 주문을 확정하고 출고는 대기 상태로 둡니다. |
| `--owner-login` | 연결의 경보를 받을 매장 관리자의 로그인입니다. 지정하지 않으면 매장의 첫 번째 관리자입니다. |

명령은 등록한 연결의 식별자(`connection_ref`)와 인증 정보의 저장 이름(`credential_ref`)을 출력하고, 인증 정보는 출력하지 않습니다. 같은 매장, 공급자, 매장 번호로 다시 실행하면 연결을 새로 만들지 않고 인증 정보만 교체합니다. 고객의 저장 이름 목록은 `cli connectors --tenant <고객>`으로 조회합니다. 저장 이름의 형식(`connector/<공급자>/r_<매장 번호>` 또는 `.../h_<해시>`)은 [4단계 구현 기록](04-connector-framework.md)의 2.5절에 있습니다. 이 형식으로 바꾸기 전에 등록한 연결(개발·시험 환경의 가상 매장)이 있는 고객에게는 같은 공급자 매장을 새로 등록하지 않습니다. 중복 검사가 이름이 같을 때만 작동하므로 다른 매장에 같은 공급자 매장이 등록되어도 거절되지 않습니다.

고객 DB가 등록을 거절하면 종료 코드 2와 거절 코드를 출력하고, 인증 정보를 저장하지 않습니다.

| 거절 코드 | 의미와 조치 |
|---|---|
| `store_not_found` | 매장 참조가 틀렸거나 보관 처리된 매장입니다. |
| `store_has_no_manager`, `owner_not_manager` | 매장에 관리자 권한을 가진 구성원이 없거나, 지정한 로그인이 그 매장의 관리자가 아닙니다. |
| `provider_unknown` | 고객 DB에 그 공급자의 모듈이 설치되어 있지 않습니다. |
| `actual_store_authorization_not_configured` | 실제 매장 모드를 요청했지만 공급자의 기능이 실제 계정으로 검증되지 않았습니다. |
| `connection_exists_with_other_reference` | 같은 매장에 같은 공급자 매장의 연결이 다른 모드나 다른 저장 이름으로 이미 있습니다. 예를 들어 관리자가 화면에서 등록한 가상 매장 연결이 있는 경우입니다. |
| `credential_reference_in_use` | 같은 공급자 매장을 고객의 다른 매장이 이미 연결했습니다. 공급자 매장 1개는 고객의 매장 1개에만 연결합니다. |

### 4.3 첫 수집

첫 수집은 예약 실행 서비스의 명령으로 실행합니다. 설정 파일은 예약 실행 서비스가 사용하는 파일이며, 형식은 [2단계 구현 기록](02-delivered-workflow.md)의 7절에 있습니다. `--connection`에는 `connector-register`가 출력한 `connection_ref`를 지정합니다.

```bash
.venv-smb-agent/Scripts/python.exe dev/smb_os/schedule_service.py --config <설정 파일> --tenant cafe001 --connection <connection_ref> --collect-day 2026-11-09
```

이 명령은 지정한 영업일의 상품 목록과 주문을 수집하고, 반영할 수 있는 주문을 판매 주문으로 반영하고, 대조합니다. 대조의 판정이 '일치' 또는 '확인 필요'이면 종료 코드 0으로 끝나고, 수집에 실패하면 2로 끝납니다. 진행 순서는 다음과 같습니다.

1. 공급사가 명령을 실행합니다. 상품을 대응시키기 전이므로 주문은 수집되지만 판매 주문은 만들어지지 않습니다.
2. 매장 관리자가 'POS 상품과 대응' 화면에서 상품을 대응시킵니다.
3. 공급사가 같은 명령을 다시 실행합니다. 대응된 주문이 판매 주문으로 반영되고, 영업일이 다시 대조됩니다.

공급자가 인증 정보를 거절하면 명령은 실패하고, 연결의 상태가 '인증 확인 필요'로 바뀌며, 매장 관리자에게 경보가 표시됩니다. 이 경우 4.2절의 명령으로 올바른 인증 정보를 다시 등록하고 수집 명령을 다시 실행합니다. 수집이 완료되면 경보는 자동으로 해결됩니다.

### 4.4 당일 주기 수집

매장 관리자가 '자료·복구 상태' 화면에서 연결을 열고 '당일 주기 수집 시작'을 누르면, 예약 실행 서비스가 정한 간격마다 진행 중인 영업일의 주문을 수집하고 판매 주문으로 반영합니다. 간격은 5분에서 1,440분까지 정할 수 있고, 같은 화면의 '당일 주기 수집 중지'로 끕니다. 같은 화면에서 반영 정책('즉시 출고', '출고 대기')을 변경할 수 있고, 공급자의 기능별 상태를 확인할 수 있습니다. 수집에 실패한 구간은 다음 간격에서 영업일의 시작 또는 마지막으로 완료된 수집의 끝부터 다시 수집합니다. 진행 중인 영업일은 대조하지 않으며, 대조는 영업일 마감 예약이 실행합니다.

### 4.5 시험 실행의 요청

게시하려는 workflow 버전은 그 버전을 실제 모델로 실행해 검증한 기록이 있어야 게시할 수 있습니다. 이 실행을 시험 실행이라고 부릅니다. 공급사는 Odoo shell을 쓰지 않고 제어면 명령으로 시험 실행을 요청합니다.

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli trial-run --tenant cafe001 --store <매장 식별자> --workflow pos.daily_close --connection <connection_ref> --date 2026-11-09 [--owner-login <매장 관리자>]
```

명령은 매장 관리자의 이름으로 시험 후보 버전의 실행 1건을 만들고, 실행의 식별자(`run_ref`)와 이번 달 모델 예산의 남은 금액을 출력합니다. 명령은 실행을 요청하기만 하고 실행하지는 않습니다. 실행은 worker가 합니다. 실행하는 명령은 다음과 같고, 이 명령이 읽는 설정 파일(`.local/smb-os/pack/worker-config.json`)에는 고객의 `assignment`(`{"assignment": {"tenant_id": "cafe001"}}`)가 있어야 합니다.

```bash
.venv-smb-agent/Scripts/python.exe dev/smb_os/pack_worker.py --run <run_ref>
```

실행이 `verified`로 끝나면 매장 관리자가 화면에서 게시합니다. 명령은 다음 경우에 실행을 만들지 않고 거절합니다. 종료 코드는 2이고, 거절 사유는 표준 오류에 JSON으로 출력됩니다.

| 사유 | 의미 |
|---|---|
| `workflow_not_in_package` | 고객이 적용한 패키지가 이 workflow를 제공하지 않습니다. |
| `model_budget_used_up` | 이번 달 모델 예산을 다 썼습니다. 실행은 첫 모델 호출에서 거절되므로 만들지 않습니다. `set-model-budget`으로 예산을 바꾸면 요청할 수 있습니다. |
| `store_not_found`, `store_has_no_manager`, `owner_not_manager` | 매장이 없거나, 매장 관리자가 없거나, 지정한 계정이 그 매장의 관리자가 아닙니다. |
| `workflow_not_installed`, `workflow_not_compiled` | 매장에 workflow 정의가 설치되지 않았거나, 시험 후보를 만들 수 있는 검사 보고가 없습니다. |
| `connection_not_found` | 그 매장에 해당 연결이 없습니다. |

정지된 고객, 요금제로 만든 고객, 달력에 없는 날은 `InvalidTenantStateError`와 `InvalidTrialRunError`로 거절합니다. 이 밖에 고객 DB의 규칙이 거절한 경우(예: `draft_head_changed`)에도 그 거절 코드를 그대로 출력합니다. 같은 요청을 반복했을 때 새 실행을 허용하는지는 고객 DB의 규칙이 정하며, 이 명령은 그 규칙을 바꾸지 않습니다.

### 4.6 재고 보충의 환경과 감시 등록

패키지에 `inventory.replenishment` 묶음이 있는 고객에게만 해당합니다. 이 명령은 고객 DB의 창고, 상품, 공급자를 하나의 재고 보충 환경으로 묶고, 그 환경을 지켜보는 감시를 만들어 켭니다. 환경은 고객 모드(`customer_erp`)이며 점주 승인이 필요합니다. 고객 환경의 발주는 점주가 승인해야 확정됩니다(4.7절). 감시를 상시 실행하는 service는 4.8절에서 설명합니다. 임시 고객 DB에서는 POS 주문부터 발주 확정까지의 전체 흐름을 점검했습니다(4.9절). 고객의 실제 회사에서는 아직 확인하지 않았으므로(작업 8.8), 첫 고객의 DB에 실행하기 전에 개발 담당과 확인합니다. 이 작업이 모델과 화면을 추가했으므로, 먼저 고객 DB의 `agentic_smb_replenishment` 모듈을 이 버전으로 갱신합니다.

먼저 확인할 것은 다음 4가지입니다.

1. 고객 DB에 창고와 상품이 있습니다. 상품은 내부 참조(`default_code`)로 찾으므로 내부 참조가 있고 중복되지 않아야 합니다. 이 명령은 창고와 상품을 만들지 않습니다.
2. 창고와 상품이 고객 모드의 범위 안에 있습니다. 재고 관리 대상이며 로트와 시리얼 추적이 없는 개 단위 상품, 입고 1단계, 회사 통화 KRW입니다. 하나라도 어긋나면 `customer_environment_scope_required`로 거절합니다. 입고는 직원이 Odoo에서 처리하므로 부분 입고 때 후속 입고를 만드는 설정(항상, 묻기, 만들지 않기)과 재고 평가 방식(정기, 실시간)은 제한하지 않고, 보관 위치 규칙(putaway)이 있어도 됩니다.
3. 감시 worker 계정을 매장에 추가했습니다. '우리 매장' 화면의 '접근할 사용자'에서 'Service account replenishment_worker'(로그인 `svc_replenishment_worker`)를 추가합니다. 명령은 이 계정을 추가하지 않습니다.
4. 등록하는 매장 관리자가 있습니다. 그 매장의 구성원이면서 재고 보충 관리자 권한을 가진 사용자이며, `--owner-login`으로 지정하거나 지정하지 않으면 id가 가장 작은 사람입니다. 환경의 소유자가 되어 이후 승인과 알림을 받습니다.

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli replenishment-register --tenant cafe001 --store <매장 참조> --warehouse WH --product COFFEE-1KG --supplier "성수 원두 납품" --supplier-email order@example.com --unit-price 15000 --reorder-point 3 --target-qty 12 --budget 200000
```

| 항목 | 의미 |
|---|---|
| `--warehouse`, `--product` | 창고 코드와 상품의 내부 참조입니다. 양쪽 공백은 무시합니다. |
| `--supplier` | 공급자의 이름입니다. 같은 이름의 공급자가 있으면 그것을 쓰고, 없을 때만 새로 만듭니다. 같은 이름이 2개 이상이면 거절합니다. |
| `--supplier-email` | 새로 만드는 공급자에게만 저장합니다. 이미 있는 공급자의 이메일은 바꾸지 않습니다. 이 단계에서는 공급자에게 아무것도 보내지 않습니다. |
| `--unit-price` | 상품 1개의 가격입니다. 통화의 최소 단위의 정수이며 1~1,000,000입니다. |
| `--reorder-point`, `--target-qty` | 사용 가능한 재고가 재주문 기준 미만이고 들어올 수량이 없으면 목표 수량까지 보충합니다. 개 단위의 정수이고, 재주문 기준은 목표 수량 이하여야 하며, 둘 다 1~100,000입니다. |
| `--budget` | 발주 1건의 최대 금액입니다. 통화의 최소 단위의 정수이며 1~100,000,000입니다. |
| `--interval-seconds` | 감시가 재고를 보는 간격입니다. 기본값 60, 범위 1~300입니다. |
| `--max-tasks` | 감시가 시작할 수 있는 작업의 누적 한도입니다. 기본값 100, 범위 1~100이고 한도를 다 쓰면 감시는 더 시작하지 않습니다. |
| `--deadline-hours` | 감시가 시작하는 업무가 끝나야 하는 기한이며, 시작한 시각부터 센 시간입니다. 기본값 168(1주), 범위 25~2160입니다. 점주가 발주를 승인하는 시간이 24시간이므로 그보다 길어야 하고, 공급자의 납기를 포함해 정합니다. |
| `--name` | 환경의 이름입니다. 1~100자입니다. 지정하지 않으면 '상품 코드 재고 보충'이며, 감시의 이름은 여기에 ' 감시'를 붙입니다. 상품의 내부 참조가 95자 이상이면 기본 이름이 100자를 넘으므로 제어면이 요청 단계에서 거절합니다. 이 경우에는 `--name`으로 이름을 지정해야 합니다. |

명령은 JSON으로 `environment_ref`, `monitor_ref`, 만든 것의 표시(`environment_created`, `monitor_created`, `supplier_created`), 등록한 사람, 등록 뒤 매장의 환경과 감시의 수를 출력합니다. 같은 창고와 상품에 같은 조건으로 다시 실행하면 새로 만들지 않고 같은 환경과 감시를 돌려주며 세 표시가 모두 `false`입니다. 꺼져 있던 감시는 다시 켭니다. 중간에 거절되면 이미 만든 공급자와 환경까지 모두 취소하므로, 거절된 뒤 정리할 것은 없습니다.

| 거절 코드 | 의미와 조치 |
|---|---|
| `bundle_not_in_package` | 고객의 패키지에 `inventory.replenishment` 묶음이 없습니다. 패키지 개정을 먼저 적용합니다. |
| `store_not_found`, `store_has_no_replenishment_manager`, `owner_not_manager` | 매장 참조가 틀렸거나 보관되었습니다. 매장에 재고 보충 관리자 권한을 가진 구성원이 없습니다. 지정한 로그인이 그 매장의 재고 보충 관리자가 아닙니다. |
| `monitor_worker_not_found`, `monitor_worker_required` | 고객 DB에 `svc_replenishment_worker` 계정이 없습니다. 또는 계정이 매장 구성원이 아닙니다. 위 확인 항목 3을 조치합니다. |
| `warehouse_not_found`, `warehouse_ambiguous`, `product_not_found`, `product_ambiguous`, `supplier_ambiguous` | 창고, 상품, 공급자를 정확히 1개로 찾지 못했습니다. 코드나 이름을 확인하고, 중복된 상품과 공급자는 고객과 정리합니다. |
| `customer_environment_scope_required`, `customer_unit_price_limit` | 창고나 상품이 고객 모드의 범위를 벗어났습니다. 단가가 한도를 넘었습니다. |
| `invalid_deadline_hours` | `--deadline-hours`가 24 이하이거나 2160을 넘었거나 정수가 아닙니다. 제어면이 먼저 거절하는 경우가 대부분이고, 모듈도 같은 범위를 다시 검사합니다. |
| `environment_exists_with_other_terms`, `monitor_exists_with_other_policy` | 같은 창고와 상품에 다른 조건의 환경이나 감시가 이미 있습니다. 다른 매장이나 다른 담당자가 만든 환경도 해당합니다. |

고객 상태나 값 때문에 제어면이 먼저 거절하는 경우(정지된 고객, 요금제 고객, 패키지 개정 기록이 없음, 값이 한도를 넘음)는 `InvalidTenantStateError`, `AcceptanceNotApplicableError`, `InvalidReplenishmentError`로 종료 코드 2입니다.

입고와 재고 읽기는 다음과 같이 동작합니다.

1. 고객 모드에서 Agent는 입고 문서를 처리하지 않습니다. 발주가 확정되면 직원이 Odoo에서 입고를 처리하고, Agent는 구매 줄의 입고 수량(`qty_received`)과 재고를 읽습니다. 나눠서 입고해도 잔량과 목표 상태가 맞게 계산됩니다. 직원이 부분 입고 뒤 후속 입고를 만들지 않으면 그 잔량은 더 들어오지 않는 것으로 보고, 재고가 목표 미만이면 업무를 '현재 발주로 목표 달성 불가'로 끝내고 새 발주를 기다립니다.
2. 재고가 0 미만(소매점에서 입고 전에 판매한 경우)이면 0으로 읽고 사실의 `inventory.warnings`에 `negative_onhand`, `negative_free`를 기록합니다. 정수가 아닌 재고는 계속 거절합니다(`integer_stock_required`).
3. 감시가 한 상품의 재고를 읽지 못하면(예: 정수가 아닌 재고) 그 상품의 상태가 '재고 읽기 실패'로 표시되고 `replenishment.monitor_line_failed` 사건이 한 번 남습니다. 같은 사유가 계속되는 동안 사건을 다시 남기지 않으며, 다른 상품은 그대로 판단합니다. 원인(재고 수량, 창고와 상품 설정)을 고치면 다음 감시 주기에 다시 읽습니다.
4. 업무의 기한은 감시가 업무를 시작한 시각에 `--deadline-hours`를 더한 값입니다. 이 기한이 지나면 업무는 '완료 기한 경과'로 실패합니다. 화면에서 직접 만드는 업무는 환경에 등록된 시간으로 기한을 제안합니다.

이번 단계의 한계는 다음과 같습니다. 이미 등록한 환경의 조건(단가, 공급자, 수량, 예산, 기한)을 바꾸는 명령과 환경을 보관하는 명령은 없습니다. 같은 조건이 아니면 거절하고, 감시 줄이 연결된 환경은 보관할 수 없습니다. 조건을 바꿔야 하는 경우는 개발자가 Odoo shell로 처리합니다. 등록한 감시는 켜진 상태로 기록됩니다. 감시 service(4.8절)가 실행 중이면 service는 다음 확인부터 이 감시를 지켜봅니다.

### 4.7 발주 승인

고객 환경(`approval_required`)에서 Agent는 발주를 확정하지 않습니다. Agent의 `order` 결정은 Odoo 발주를 **초안**으로만 만들고 승인 요청 1건을 엽니다. 초안은 공급자에게 보내지지 않으며, 이 시스템에서 '전송'은 점주 승인 뒤의 Odoo 구매 확정 하나뿐입니다(공급자 이메일과 API는 범위 밖). 점주가 승인해야 서버가 구매를 확정합니다.

점주는 'Agentic SMB OS > 가상 재고 보충 > 발주 승인' 메뉴에서 요청을 처리합니다. 처음 열면 '승인 대기' 요청만 보입니다. 요청을 열면 상품, 수량, 단가, 금액, 공급자와 승인 기한이 보이고, 버튼은 3개입니다.

| 버튼 | 결과 |
|---|---|
| 승인하고 발주 확정 | 서버가 아래 항목을 다시 확인한 뒤 Odoo 발주를 확정합니다. 업무는 '직원 입고 대기'가 되고, 입고는 직원이 Odoo에서 처리합니다. 예산 보유(공동 예산을 쓰는 감시)는 이때 '발주 확정'으로 바뀝니다. |
| 거절, 철회 | 이유(1~256자)를 적습니다. 발주 초안을 취소하고 예산 보유를 해제하며, 업무를 '점주가 거절' 또는 '점주가 철회'로 끝냅니다. |

요청은 24시간 안에 결정하지 않으면 만료됩니다. 업무 기한이 24시간보다 먼저 오면 업무 기한에 만료됩니다. 만료는 15분마다 도는 예약 작업이 처리합니다. 만료되면 발주 초안을 취소하고 업무를 '승인 기한 만료'로 끝냅니다. 업무가 다른 이유로 먼저 끝나면(점주가 목표를 중지하거나 Agent가 실패로 끝내는 경우) 열려 있던 요청은 '철회됨'으로 닫히고 초안도 취소됩니다.

승인 때 서버가 다시 확인하는 항목은 다음과 같습니다. 하나라도 어긋나면 승인되지 않고 요청은 '승인 대기'로 남으며, 화면에 이유가 문장으로 나옵니다.

1. 결정하는 사람이 업무를 맡긴 점주 본인입니다(같은 매장의 다른 관리자는 결정하지 못합니다).
2. 승인 기한이 지나지 않았습니다.
3. 업무가 아직 진행 중이고, 실행 위임이 철회되지 않았고, 업무 기한이 지나지 않았습니다. 상시 감시가 만든 업무는 감시가 켜져 있어야 합니다.
4. 발주 초안이 요청 때와 같습니다. 수량, 단가, 공급자, 금액이 같고 줄이 1개이며 초안 상태입니다. 직원이 Odoo 구매 화면에서 고쳤거나 취소했다면 `approval_changed`로 거절합니다.
5. 현재 재고가 아직 부족합니다. 재고가 이미 목표 이상이면 `approval_no_longer_needed`로 거절하며, 이 요청은 거절해야 합니다.

Odoo 구매 화면에서 직원이 초안을 직접 확정하는 것도 막습니다. 승인된 요청이 없는 초안에서 '확정'이나 '승인'을 누르면 `replenishment_approval_required`로 거절합니다. 거절한 요청의 초안을 직원이 '초안으로 되돌린' 뒤에도 같습니다.

운영에서 알아야 할 한계는 다음과 같습니다.

- **알림이 없습니다.** 점주는 메뉴를 열어야 요청을 알 수 있습니다. 24시간 안에 결정하지 않으면 만료되어 업무가 끝나므로, 점주에게 하루 1회 이상 이 메뉴를 확인하도록 안내합니다. 알림 채널은 별도 결정입니다.
- **승인함이 2개입니다.** 이 메뉴와 기존 'Agentic SMB OS > 승인 요청'(도구 팩의 외부 효과 승인)은 서로 다른 모델입니다. 발주 승인은 이 메뉴에서만 합니다.
- **거절, 철회, 만료 뒤에 Agent는 같은 필요 수량으로 다시 요청하지 않습니다.** 감시 줄은 실패 상태로 남고 새 업무를 시작하지 않습니다. 점주가 다시 보충하게 하려면 감시 화면의 상품 줄 목록에서 '다시 열기'를 누릅니다. 이 버튼은 줄의 업무가 실패했거나 취소된 경우에만 보이고, 감시를 켜고 끄는 점주만 누를 수 있습니다(다른 사람은 `monitor_owner_required`로 거절합니다). 줄을 다시 열면 이전 업무는 이력에 남고, 다음 확인에서 재고가 아직 부족할 때만 새 업무를 시작합니다. 따라서 다시 열기만으로 발주가 만들어지지 않고, 발주 초안은 새 승인 요청으로 다시 점주에게 옵니다. 업무가 실패나 취소가 아닌 줄을 다시 열면 `monitor_line_not_reopenable`로 거절합니다.
- **발주가 진행 중인 동안에는 판매로 재고만 바뀌어도 Agent의 판단이 다시 열리지 않습니다.** 승인을 기다리는 동안과, 승인된 발주의 입고를 기다리는 동안 모두 같습니다. 이 기간에 판단을 다시 여는 것은 발주, 입고, 정책처럼 재고 밖의 사실이 바뀐 경우뿐입니다. 따라서 판매가 잦은 매장에서도 판매마다 모델 호출이 쓰이지 않고, 업무당 호출 상한(8회)도 소모되지 않습니다. 발주가 취소되거나 입고가 끝나 남은 수량이 없어지면 이 제한은 사라집니다. 이 규칙은 고객 환경에만 적용합니다.
- **상태 `sent`의 초안.** 직원이 Odoo에서 견적서를 이메일로 보내면 초안이 `sent`가 되어 승인할 수 없고(`approval_changed`), 점주는 거절해야 합니다.

### 4.8 감시 service의 상시 실행

패키지에 `inventory.replenishment` 묶음이 있는 고객에게 해당합니다. 감시 service는 고객마다 감시 worker를 사람이 시작하지 않아도 재고를 계속 확인하는 프로세스입니다. service 1개가 제어면의 `monitor-assignments`가 출력하는 고객을 모두 담당하고, 고객마다 켜진 감시를 찾아 한 번씩 확인합니다. 재고가 부족하면 감시가 업무를 시작하고, 모델의 판단, 발주 초안, 점주 승인 요청으로 이어집니다(4.7절).

먼저 service가 담당할 고객을 출력합니다.

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli monitor-assignments
```

출력은 고객마다 `tenant_id`, `workload`(`monitors`), `roles`(`replenishment_worker`)입니다. 정지된 고객, 패키지 개정을 적용하지 않은 고객, 적용한 개정에 `inventory.replenishment` 묶음이 없는 고객은 출력하지 않습니다.

service는 다음 명령으로 실행합니다. 설정 파일은 예약 실행 서비스와 같은 형태입니다. 예를 들어 `{"cell": {"control_plane": {"control_database": "smb_os_control", "gateway_url": "http://127.0.0.1:8090", "odoo_url_template": "http://{tenant_id}.localhost:8069"}}}`를 씁니다. 전용 셀의 고객은 `control_plane`에 `"cell": "<셀>"`을 추가하고 셀마다 service를 따로 실행합니다(3.1절).

```bash
.venv-smb-agent/Scripts/python.exe dev/smb_os/monitor_service.py --config <설정 파일> --interval 10
```

| 옵션 | 의미 |
|---|---|
| `--config` | 설정 파일입니다. 생략하면 `.local/smb-os/monitor-service/worker-config.json`을 읽습니다. |
| `--interval` | 확인과 다음 확인 사이의 초입니다. 기본값 10, 최소 5이며 5보다 작게 적으면 5로 처리합니다. |
| `--once` | 확인을 1회만 하고 끝냅니다. 점검할 때 씁니다. |

service는 다음과 같이 동작합니다.

1. 확인 1회에서 감시마다 서버에 한 번 묻습니다. 감시가 확인할 때가 아니면 서버는 아무것도 바꾸지 않습니다. 따라서 실제 확인 간격은 감시의 간격(`--interval-seconds`)과 service의 `--interval` 중 긴 쪽입니다.
2. 고객마다 임대(workload `monitors`)를 받은 service만 그 고객을 확인합니다. service를 여러 개 실행하면 고객을 나누어 담당하고, 같은 고객을 service 2개가 동시에 확인하지 않습니다. 임대는 60초이며 확인하는 동안 계속 갱신합니다.
3. service는 상태를 저장하지 않습니다. 점검 결과, 업무, 실행, 승인은 모두 고객 DB에 있으므로 확인이 중간에 멈추면 다음 확인이 이어서 처리합니다. 따라서 service는 언제든 다시 시작해도 됩니다.
4. 새로 등록한 감시, 켜거나 끈 감시, 새로 생긴 고객은 service를 다시 시작하지 않아도 다음 확인부터 반영됩니다.
5. service는 고객을 확인하는 동안에만 임대를 가지고, 확인 사이에 쉬는 동안은 가지지 않습니다. 종료는 Ctrl+C로 합니다. 이때 service는 확인 중이던 고객의 임대를 반납합니다. 확인 중에 프로세스를 즉시 끝내면(예: Windows의 작업 종료) 임대를 반납하지 못하고, 임대는 최대 60초 뒤에 풀립니다. 그 사이 다른 service는 그 고객을 담당하지 못하고, 임대가 풀린 뒤의 확인에서 담당합니다.
6. 한 고객의 확인이 실패하면 service는 그 고객을 `status: error`로 보고하고 다음 고객을 확인합니다. 고객 DB가 감시 목록을 거절하면 `list_unavailable`과 거절 코드를 보고합니다. 이 경우 감시 worker 계정이 매장 구성원인지 먼저 확인합니다(4.6절의 확인 항목 3).
7. 확인할 때마다 표준 출력에 JSON 1줄을 냅니다. 고객별 `status`는 `served`(확인함), `already_served`(다른 service가 담당함), `error`(실패함)입니다. 사건별 기록은 `.local/smb-os/monitor-service/service.jsonl`에 남으며, 파일당 1MB이고 4개를 번갈아 씁니다.
8. 이 service가 담당하는 고객에게 `monitor_worker.py`를 따로 실행하지 않습니다. 두 프로세스를 서로 막는 장치가 없기 때문입니다.
9. 고객의 모델 판단은 고객의 runtime 저장소에 checkpoint를 기록합니다. service는 고객의 첫 확인 전에 이 저장소의 checkpoint 테이블을 만들고(이미 있으면 그대로 둡니다), 저장소에 접속하지 못하면 그 고객의 확인을 `status: error`로 보고하고 다음 확인에서 다시 시도합니다. 새 고객에서 이 테이블이 없으면 첫 모델 판단이 `replenishment_step_failed`로 실패합니다. 한 작업을 직접 실행하는 `replenishment_worker.py --task`도 작업을 실행하기 전에 같은 테이블을 만들고, 만들지 못하면 작업을 실행하지 않습니다.
10. `services-render`로 systemd 또는 Windows 작업 스케줄러 정의를 만들고 U15 승인 뒤 설치합니다. 감시 설정은 배포할 저장소의 `.local/smb-os/monitor-service/<셀>.json`에 두고, 예약 실행 설정은 `.local/smb-os/schedules/<셀>.json`에 둡니다. 각 파일의 `cell`에 운영 대상과 제어 DB를 지정합니다. 암호화 저장소를 쓰면 서비스 계정 환경의 `SMB_OS_SECRET_KEY_FILE`에 키 파일 경로를 설정합니다. systemd에서는 `.local/smb-os/service-<셀>.env`에 그 경로를 넣을 수 있습니다.

service는 고객 DB에서 켜진 감시만 확인하고, 모델 호출은 고객의 월 모델 예산 안에서만 일어납니다. 이 절의 동작은 실제 모델과 실제 Odoo 서버로 점검했으며, 결과는 [구현 기록](08-customer-replenishment.md)의 7.6절에 있습니다. 이미 만들어 둔 고객 DB는 service를 실행하기 전에 `agentic_smb_replenishment` 모듈을 이 버전으로 갱신해야 합니다(4.6절).

### 4.9 전체 흐름의 점검 (임시 고객 DB)

패키지에 `pos.toss_sales`와 `inventory.replenishment`가 모두 있는 고객의 전체 흐름을 임시 고객 DB에서 점검하는 스크립트입니다. 새 버전을 고객에게 적용하기 전에 개발 담당이 실행합니다. 고객의 실제 회사에서 하는 확인(작업 8.8)을 대신하지 않습니다.

```bash
.venv-smb-agent/Scripts/python.exe docs/implementation/b2b-custom-package/stage8/e2e_replenishment.py
```

실행에 필요한 것은 다음 4가지입니다.

1. 격리한 PostgreSQL(포트 54329)이 실행 중입니다.
2. 템플릿 DB가 현재 모듈 버전입니다. 모듈의 모델이나 화면을 바꾼 뒤에는 `upgrade-cell --module base`로 템플릿을 갱신해야 하며, 갱신하지 않으면 새 고객의 DB에 열과 테이블이 없습니다. 제어 DB가 없는 개발 환경에서는 임시 제어 DB를 만들어 이 명령을 실행합니다. 작업 8.7에서 템플릿 4개를 갱신하는 데 약 17분이 걸렸습니다.
3. 포트 8071(Odoo), 8191(모델 gateway), 18877(가상 토스 매장)이 비어 있습니다.
4. 모델 공급자의 키 파일 `.local/smb-os/i3/model.env`가 있습니다. 실제 모델 결정 4회(호출 12회, 약 1,800 마이크로 달러)를 씁니다.

새 템플릿은 생성할 때 한국어를 불러옵니다. 기존 템플릿에 한국어를 추가할 때는 `core`, `starter`, `growth`, `full`을 각각 백업한 뒤 언어를 불러옵니다. 아래는 Starter의 예입니다. 백업이 성공한 뒤에만 Odoo 명령을 실행합니다.

```powershell
$template = 'smb_os_tpl_starter'
$stamp = Get-Date -Format 'yyyyMMddTHHmmss'
$dump = ".local/smb-os/backups/templates/$template-p0-$stamp.dump"
& .local/smb-os/pg-client/pg_dump.exe -h 127.0.0.1 -p 54329 -U smb_os --no-password -Fc -f $dump $template
if ($LASTEXITCODE -ne 0) { throw '템플릿 백업 실패' }
& .venv-smb/Scripts/python.exe odoo-bin -c .local/smb-os/odoo.conf -d $template --db-filter "^$template$" --without-demo=true --load-language=ko_KR --stop-after-init --logfile ".local/smb-os/templates/$template-ko.log"
if ($LASTEXITCODE -ne 0) { throw '한국어 번역 불러오기 실패' }
```

해당 DB에서 아래 쿼리를 실행해 `ko_KR`이 활성인지와 한국어 메뉴 이름이 있는지 확인합니다. Core는 `base.menu_administration`을 확인합니다. 판매 앱이 있는 Starter, Growth, Full은 `sale.sale_menu_root`도 확인합니다.

```sql
SELECT active FROM res_lang WHERE code = 'ko_KR';
SELECT data.module, data.name, menu.name ->> 'ko_KR' AS name_ko
FROM ir_ui_menu menu
JOIN ir_model_data data ON data.model = 'ir.ui.menu' AND data.res_id = menu.id
WHERE (data.module, data.name) IN (('base', 'menu_administration'), ('sale', 'sale_menu_root'));
```

2026-11-20 로컬 실행에서 한국어를 불러오는 데 Core 4.4초, Starter 8.0초, Growth 11.3초, Full 23.0초가 걸렸습니다. 템플릿 4개에서 `설정`을, 판매 앱이 있는 3개에서 `판매`를 확인했습니다.

옵션 `--keep`은 점검이 통과하면 고객 DB를 남깁니다. 점주의 로그인과 비밀번호는 `.local/smb-os/e2e-replenishment/kept.json`에 있고, `--drop-kept`로 남긴 것을 모두 삭제합니다. 실행 시간은 약 4분이며, 결과는 `stage8/result-e2e-replenishment.json`에 남습니다. 확인하는 34개 점검은 [구현 기록](08-customer-replenishment.md)의 8.3절에 있습니다.

이 점검에서 확인한 납품 순서는 다음과 같습니다.

1. 템플릿을 갱신하고 패키지를 적용합니다.
2. 점주가 매장을 만들고 서비스 계정 3개(`svc_control_worker`, `svc_operations_worker`, `svc_replenishment_worker`)를 구성원으로 추가합니다.
3. 운영자가 POS 연결을 제어면의 명령 `connector-register`로 등록합니다(4.2절). 점주가 매장 화면에서 직접 만든 연결은 인수 점검에서 세지 않으므로, 이 순서를 빠뜨리면 `connection_registered`와 `pos_replenishment_same_store`가 통과하지 못합니다.
4. 점주가 POS 상품 코드와 상품의 대응을 만듭니다.
5. 운영자가 `replenishment-register`로 재고 보충의 환경과 감시를 등록합니다(4.6절).
6. 감시 service를 시작합니다(4.8절).
7. 인수 점검을 실행합니다(5절).

이 점검은 승인 기한이 지난 상황을 만들려고 DB에서 승인 요청의 기한을 과거로 바꿉니다. 기한은 Agent가 판단 근거로 읽는 사실의 일부이므로, 감시 service가 실행 중일 때 바꾸면 새 판단이 시작됩니다. 점검은 service를 멈춘 상태에서 기한을 바꾸고, 만료 작업이 목표를 끝낸 뒤에 service를 다시 시작합니다. 실제 서비스에서는 요청을 만든 뒤 기한이 바뀌지 않으므로 이런 일이 없습니다.

## 5. 인수 점검 (순서 7)

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli acceptance --tenant cafe001
```

이 명령은 고객에게 적용된 패키지 개정의 점검 항목을 모으고, 고객 환경의 사실을 읽어 항목마다 판정한 뒤, 결과를 제어 DB에 기록하고 JSON으로 출력합니다. 고객 DB는 읽기만 합니다. 사실을 읽는 스크립트는 첫 문장에서 자신의 트랜잭션을 읽기 전용으로 설정하므로, 그 뒤의 변경은 PostgreSQL이 거절합니다.

**출력 읽는 법**

| 항목 | 의미 |
|---|---|
| `outcome` | 전체 판정입니다. `accepted`는 모든 항목이 통과했다는 뜻입니다. `rejected`는 실패한 항목이 1개 이상 있다는 뜻입니다. `incomplete`는 실패한 항목은 없지만 확인하지 못한 항목이 있다는 뜻입니다. |
| `passed`, `failed`, `unknown` | 통과, 실패, 확인 불가 항목의 수입니다. |
| `items` | 항목별 결과입니다. `owner`는 항목을 요구한 묶음, `check`는 점검 항목, `subject`는 workflow 식별자(workflow 항목) 또는 공급자 식별자(`live_connection_registered`)이고, `verdict`는 `passed`, `failed`, `unknown` 중 하나, `detail`은 통과하지 못한 대상(모듈 이름, 매장 이름, 계정 이름)입니다. |
| `revision`, `digest` | 점검한 패키지 개정과 그 내용을 구분하는 값입니다. |
| `facts_error` | Odoo에 질의하지 못했을 때의 사유입니다. 이 값이 있으면 모듈 항목 외의 항목은 모두 `unknown`입니다. |

종료 코드는 `accepted`일 때 0이고, `rejected`와 `incomplete`일 때 4입니다. 고객이 없거나, 요금제로 만든 고객이거나, 정지된 고객이면 2로 끝나고 기록을 남기지 않습니다.

**확인 불가(`unknown`)는 통과가 아닙니다.** 사실을 읽지 못한 항목은 통과로 판정하지 않습니다. 예를 들어 Odoo 프로세스를 시작하지 못하면 설치된 모듈(DB에서 직접 읽음)만 판정하고 나머지는 `unknown`으로 기록하며, 전체 판정은 `incomplete`입니다. 이 경우 `facts_error`가 가리키는 로그를 확인하고 다시 실행합니다.

**점검 항목**

매장 단위 항목은 사용 중인 매장 전체가 조건을 충족해야 통과합니다. 조건을 충족하지 못한 매장의 이름이 `detail`에 표시됩니다. 사용하지 않는 매장은 보관 처리(비활성화)해야 점검 대상에서 빠집니다.

| 점검 항목 | 요구하는 묶음 | 통과 조건 | 통과하지 못했을 때의 조치 |
|---|---|---|---|
| `modules_installed` | 모듈을 선언한 모든 묶음 | 묶음이 선언한 모듈이 모두 설치되어 있습니다. | `cli package-show`로 적용된 개정을 확인하고, 같은 개정을 `cli package-apply`로 다시 적용합니다. |
| `tool_packs_enabled` | 도구 묶음을 선언한 묶음 | 묶음의 도구 묶음이 고객 DB에서 켜져 있습니다. | 같은 개정을 `cli package-apply`로 다시 적용합니다. 이 명령은 도구 묶음 목록을 매번 다시 기록합니다. |
| `setup_done` | 준비 단계를 선언한 묶음 | 모든 회사의 통화가 KRW이고(`company_currency_krw`), 모든 회사에 창고가 있습니다(`warehouse`). | 회사를 추가했다면 그 회사의 통화와 창고를 확인합니다. 같은 개정을 다시 적용하면 준비 단계를 다시 실행합니다. |
| `store_ready` | `platform.core` | 사용 중인 매장이 1개 이상 있고, 매장마다 관리자 권한을 가진 구성원이 있습니다. | 매장을 만들거나, 매장에 관리자를 구성원으로 추가합니다. |
| `run_account_joined` | `platform.core` | workflow를 실행하는 서비스 계정(`svc_control_worker`)이 모든 매장의 구성원입니다. | '우리 매장' 화면의 '접근할 사용자'에 계정을 추가합니다. 목록에는 'Service account control_worker'로 표시됩니다. |
| `collect_account_joined` | `pos.toss_sales` | 수집하는 서비스 계정(`svc_operations_worker`)이 모든 매장의 구성원입니다. | 위와 같습니다. 목록에는 'Service account operations_worker'로 표시됩니다. |
| `connection_registered` | `pos.toss_sales` | 매장마다 공급사가 등록한 공급자 연결이 1개 이상 있습니다. 인증 정보의 저장 이름이 제어면을 가리키는 연결만 셉니다. | `cli connector-register`로 연결을 등록합니다(4.2절). |
| `live_connection_registered` | 연결 도구를 제공하는 묶음(`pos.toss_sales`) | 패키지가 선택한 연결 도구마다 1개씩 추가됩니다. 단, 그 공급자의 주문과 상품 목록이 모두 '사용 가능'일 때만 추가됩니다. 매장마다 실제 매장을 읽는 연결(`live_readonly`)이 1개 이상 있고, 인증 정보의 저장 이름이 제어면을 가리켜야 통과합니다. 공개 가상 매장 연결(`mock_contract`)은 세지 않습니다. 같은 매장에 다른 공급자의 실제 연결이 있어도 세지 않습니다. | `cli connector-register --mode live_readonly`로 실제 매장을 등록합니다(4.2절). 공급자가 아직 검증 전이면 이 항목이 없습니다. |
| `catalog_collected` | `pos.toss_sales` | 매장마다 완료된 상품 목록 수집이 1건 이상 있습니다. | 첫 수집 명령을 실행하고(4.3절) '주문·상품 수집 기록' 화면에서 상태를 확인합니다. |
| `orders_collected` | `pos.toss_sales` | 매장마다 완료된 주문 수집이 1건 이상 있습니다. | 위와 같습니다. |
| `day_reconciled` | `pos.toss_sales` | 매장마다 '영업일 전체의 주문을 수집한 상태'에서 실행한 대조가 1건 이상 있습니다. 대조의 판정(일치, 확인 필요)은 조건이 아닙니다. | '일 매출 대조' 화면에서 영업일 대조를 실행합니다. 수집이 완료되지 않은 영업일의 대조는 조건을 충족하지 못합니다. |
| `replenishment_account_joined` | `inventory.replenishment` | 감시 worker 계정(`svc_replenishment_worker`)이 모든 매장의 구성원입니다. | '우리 매장' 화면의 '접근할 사용자'에 계정을 추가합니다. 목록에는 'Service account replenishment_worker'로 표시됩니다. |
| `replenishment_environment_registered` | `inventory.replenishment` | 매장마다 보관되지 않은 고객 모드 환경이 1개 이상 있습니다. | `cli replenishment-register`로 환경을 등록합니다(4.6절). |
| `replenishment_monitor_enabled` | `inventory.replenishment` | 매장마다 고객 모드 환경을 지켜보는 감시가 1개 이상 켜져 있습니다. | 위와 같습니다. 꺼져 있다면 같은 명령을 같은 조건으로 다시 실행하면 켭니다. |
| `pos_replenishment_same_store` | `pos.toss_sales`와 `inventory.replenishment`를 함께 가진 패키지(점검 결과의 묶음 이름은 `pos.toss_sales+inventory.replenishment`) | 매장마다 공급자 연결과 고객 모드 환경이 둘 다 있거나 둘 다 없습니다. 둘 중 하나만 있는 매장은 통과하지 못합니다. 둘 다 없는 매장은 이 항목이 아니라 `connection_registered`와 `replenishment_environment_registered`가 막습니다. | 연결이 없는 매장에는 `cli connector-register`(4.2절)로 연결을, 환경이 없는 매장에는 `cli replenishment-register`(4.6절)로 환경을 등록합니다. 둘 다 있는데 통과하지 못한다면 등록할 때 `--store`를 잘못 지정했는지 확인합니다. |
| `pos_warehouse_matches_environment` | 위와 같음 | 매장마다 모든 고객 모드 환경의 창고가 POS 주문이 재고를 빼는 창고와 같습니다. POS 반영은 그 매장 회사의 창고 중 순서가 가장 앞선 창고(재고 앱의 창고 목록 맨 위)에서 출고합니다. 회사에 창고가 없으면 모든 환경이 통과하지 못합니다. | POS가 재고를 빼는 창고의 코드를 `--warehouse`에 지정해 환경을 등록합니다. 이미 등록한 환경을 보관하는 명령은 없으므로(4.6절 한계) 맞지 않는 환경은 개발자가 Odoo shell로 보관합니다. |
| `pos_mapped_products_storable` | 위와 같음 | 매장마다 POS 상품 대응(적용 중)에 들어 있는 상품을 환경이 지키는 경우, 그 상품이 재고 관리 대상이고 환경의 회사 소속(또는 회사 공통)입니다. 어긋나는 환경이 1개라도 있으면 그 매장은 통과하지 못합니다. | 상품을 재고 관리 대상으로 바꾸거나, 'POS 매출 반영' 화면의 '상품 대응'에서 다른 상품으로 바꿉니다. 환경에 묶인 상품 자체를 바꿔야 하면 개발자가 처리합니다. |
| `workflow_installed` | workflow를 제공하는 묶음 | 매장마다 그 workflow의 정의가 있습니다. | 같은 개정을 `cli package-apply`로 다시 적용합니다. 관리자가 없는 매장에는 설치하지 않으므로 `store_ready`를 먼저 조치합니다. |
| `workflow_published` | 위와 같음 | 매장마다 workflow가 게시되어 있고, 게시된 자산의 근거가 '검증 완료'로 끝난 실제 모델 실행입니다. | 시험 실행을 요청해 실제 모델로 실행하고, '검증 완료'로 끝나면 게시합니다. |
| `schedule_enabled` | 위와 같음 | 매장마다 게시된 workflow의 예약이 1개 이상 켜져 있습니다. | 'Agent 실행 예약' 화면에서 '예약 실행 시작'을 누릅니다. |

대조의 판정을 `day_reconciled`의 조건으로 두지 않은 이유는 다음과 같습니다. '확인 필요'는 상품 코드가 없는 주문처럼 고객이 업무에서 처리할 차이를 뜻하며, 수집, 반영, 대조의 흐름이 동작하지 않는다는 뜻이 아닙니다.

`live_connection_registered`는 패키지 명세의 `connectors`에 연결 도구를 적은 패키지에만 추가됩니다. 이 항목을 도입하기 전에 만든 패키지 개정은 `connectors`가 비어 있으므로 항목이 생기지 않습니다. 해당 고객에게 이 항목을 적용하려면, 먼저 `cli package-show --tenant <고객>`에서 적용된 개정(`applied_revision`)의 `package`를 파일로 저장합니다. 다음으로 그 파일에서 `revision`을 1 올리고 `connectors`에 `toss_place`를 추가합니다. 마지막으로 `cli package-validate`로 검사하고 `cli package-apply`로 적용합니다.

`cli package-draft`로 다음 개정을 새로 만드는 방법은 권장하지 않습니다. 이 명령은 묶음 목록만으로 명세를 만들기 때문에, 이전 개정의 `custom_modules`, 삭제한 workflow, `limits`, `cell`이 들어 있지 않습니다. 새로 만든 명세를 적용하면 고객 전용 모듈이나 합의한 예산이 빠질 수 있으므로, 이 방법을 쓸 때는 이전 개정과 항목별로 비교합니다. 이 항목은 주문과 상품 목록이 모두 '사용 가능'인 공급자에게만 생깁니다. 주문만 검증된 공급자의 실제 연결은 Odoo가 허용하더라도 이 점검의 대상이 아닙니다. 제어면이 더 엄격하게 두 기능을 모두 요구하는 이유는, 수집과 대조가 두 기능을 함께 쓰기 때문입니다.

실제 연결을 등록한 뒤에도 같은 매장의 가상 연결(`mock_contract`)은 삭제되지 않으며, `connection_registered`를 계속 통과시킵니다. 같은 매장에서 가상 연결의 당일 주기 수집(4.4절)이 켜져 있으면 중지하고, 가상 매장의 주문이 실제 매장의 판매 주문에 섞이지 않는지 확인합니다.

POS와 재고 보충을 함께 쓰는 패키지의 점검 3개(`pos_replenishment_same_store`, `pos_warehouse_matches_environment`, `pos_mapped_products_storable`)는 두 묶음 사이의 관계를 확인합니다. 어느 한쪽 묶음의 항목이 아니므로 묶음 목록이 아니라 카탈로그(`saas/config/bundles.json`의 `cross_checks`)가 선언하고, 선언한 묶음을 모두 가진 패키지에만 생깁니다. 한쪽 묶음만 가진 패키지의 점검 항목은 달라지지 않습니다. 값을 읽지 못한 매장은 `failed`가 아니라 `unknown`이며, 매장 목록이 비어 있으면 다른 매장 단위 항목과 같이 `failed`입니다.

이 점검에는 3가지 한계가 있습니다. 첫째, 환경의 상품이 POS 상품 대응에 없으면 점검하지 않습니다. 그 상품의 POS 판매는 반영되지 않아 재고 보충이 판매를 보지 못하지만, 매장이 그 상품을 POS로 팔지 않는 경우도 있어 서버가 잘못이라고 판단할 수 없습니다. 둘째, 같은 매장의 공급자 연결이 여러 개여도 1개 이상이면 연결이 있는 것으로 봅니다. 셋째, 반영 창고는 POS 반영 코드와 같은 방식(그 회사의 창고 중 가장 앞선 창고)으로 읽으므로 창고를 추가하거나 순서를 바꾸면 결과가 달라질 수 있습니다.

POS 주문을 '출고 대기'로 반영하는 매장에서는 대기 중인 출고가 상품의 일부를 예약하지만 보유 재고는 출고가 끝날 때까지 줄지 않습니다. 재고 보충 감시는 이때 보유 재고가 아니라 사용 가능 재고(보유 재고에서 예약을 뺀 수량)로 부족 여부와 주문 수량을 판단합니다. 이 동작은 시험으로 고정되어 있으므로, 화면에서 보유 재고가 충분한데 보충 업무가 생긴 것은 오류가 아닙니다.

**점검 기록 조회**

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli acceptances --tenant cafe001
```

고객의 인수 점검 기록 전체를 오래된 순서로 출력합니다. 기록은 변경하거나 삭제하지 않으므로, 납품까지 어떤 항목이 언제 통과했는지 확인할 수 있습니다. 이 명령은 조회만 하므로 과거에 `rejected` 기록이 있어도 종료 코드는 0입니다.

## 6. 납품 완료 기준

다음 2가지를 모두 충족하면 납품합니다.

1. 가장 최근의 인수 점검 기록이 `accepted`이고, 그 기록의 `revision`이 고객과 합의한 개정입니다.
2. 대응표의 모든 요청에 묶음 또는 결정이 적혀 있고, 제외한 요청을 고객이 확인했습니다.

납품 뒤에 패키지를 변경하면(`cli package-apply`) 새 개정에 대해 인수 점검을 다시 실행합니다. 인수 점검은 항상 적용된 개정을 점검하므로, 변경 전의 `accepted` 기록은 새 개정의 판정이 아닙니다.

## 7. 이 절차서가 다루지 않는 것

- 가격, 계약, 고객 교육은 이 절차의 범위 밖입니다.
- 실제 토스 매장의 연결(6단계), 네이버 연결(7단계)은 아직 구현하지 않았습니다.
- 고객이 화면에서 인증 정보를 직접 입력하는 연결 창과 웹훅 수신(9단계)은 아직 구현하지 않았습니다.
- 재고 보충 묶음의 점검은 환경, 감시, worker 계정 가입까지입니다. 실제 발주와 입고, 점주 승인은 점검하지 않습니다(작업 8.4 이후).
- 예약 실행 서비스의 운영(실행 방법, 출력의 의미)은 [2단계 구현 기록](02-delivered-workflow.md)의 7절에 있습니다. 백업, 복구, 업그레이드, 모니터링은 [운영 절차서](../saas-agent-platform/operations-runbook.md)에 있습니다.

## 8. 로컬 납품 화면

저장소에서 `.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli delivery-console`을 실행합니다. 터미널에 표시된 주소를 같은 컴퓨터에서 열고, 시작할 때 한 번 표시되는 토큰으로 로그인합니다. 기본 주소는 `http://127.0.0.1:8095`입니다.

화면에서 고객 환경, 패키지 개정, 백업 목록, 연결 이름, 모델 사용량을 확인하고 인수 점검을 실행합니다. 진단 양식 또는 판매 묶음 목록으로 패키지 초안을 내려받습니다. 고객 환경 생성과 패키지 적용은 3절의 명령을 사용합니다. DB 삭제와 복원, 업그레이드, 비밀 조회도 운영 명령으로 수행합니다.

고객 상세의 **기능 요청 수집**을 실행합니다. 화면은 새 기능 요청만 수집합니다. 기능 요청 목록에서 고객과 상태를 고르고 상세를 열어 변경 이력을 확인합니다. 상태를 ‘추가됨’이나 ‘하지 않음’으로 바꿀 때는 이유를 적습니다. ‘추가됨’에는 해결한 묶음, 단계 종류 또는 도구의 코드도 적습니다.

공유 셀에서 `upgrade-cell`을 실행할 때 `--module`을 생략하면 판매 목록의 선언과 각 DB의 설치 상태를 바탕으로 갱신할 모듈을 고릅니다. 명시한 `--module` 또는 검토를 거친 `--plan`을 전달하면 해당 모듈 목록을 사용합니다. 검증용 제어 DB에서 실행할 때도 공유 템플릿이 대상이 될 수 있으므로 템플릿을 먼저 백업합니다.

## 붙여넣은 주문과 세무사 자료

- 패키지에 `sales.paste_intake`가 있으면 판매 주문 붙여넣기에서 사업장과 거래처를 고릅니다. 글을 넣고 해석 결과의 상품과 수량을 확인합니다. 처음 보는 상품 표현은 거래처의 상품과 연결한 뒤 초안을 만듭니다. Odoo에서 가격표를 적용한 판매 초안을 열어 확인합니다. 배치를 닫으면 입력 원문이 지워집니다.
- `money.books`와 `accountant.handoff`를 적용한 사업장에서 **자료 > 세무사 자료 만들기**를 엽니다. 회사와 기간을 확인하고 ZIP을 만듭니다. 열을 바꾸려면 **세무사 표의 열 구성**에서 견본 머리글을 읽거나 열을 추가한 뒤 장부 항목과 연결합니다.
- 대표는 **설정 > 세무사 자료 접근 맡기기**에서 거래처, 회사, 기간과 만료일을 고릅니다. 필요하면 기록의 **포털 초대 보내기**를 눌러 세무사에게 접속 안내를 보냅니다. 세무사는 로그인 뒤 **세무사 자료**에서 허용된 ZIP을 받습니다. 접근을 끝낼 때는 같은 기록에서 이유를 적고 철회합니다.

## 9. 엑셀로 자료 올리기

고객 화면의 **자료 → 엑셀로 자료 올리기**에서 사업장과 자료 종류를 고릅니다. 파일을 열면 머리글을 연결합니다. 같은 모양의 파일은 기억한 형식을 불러옵니다. 연결이 남은 열은 직접 고르거나 제작 Agent에 제안을 요청할 수 있습니다.

**전체 행 시험**에서 원래 행 번호와 오류를 확인합니다. 필요한 새 항목은 사업장 관리 권한자가 따로 만들 수 있습니다. **가져오기**를 누르면 변경 내역이 자료 묶음에 저장됩니다. 묶음의 **되돌리기**를 열면 이전 값 복원, 새 기록 삭제, 다른 업무에서 사용 중인 기록의 보관 여부를 확인할 수 있습니다.
