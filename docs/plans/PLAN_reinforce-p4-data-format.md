# 구현 계획: P4 자료 형식 조정과 build worker

**상태**: 진행 중
**시작일**: 시작 전
**최종 수정일**: 2026-11-20
**상위 문서**: [구현 설계](../design/b2b-custom-package/implementation-design-20261120.md) 6절 P4, [보강 계획 목록](PLAN_reinforce-index.md)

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

사무 직원이 쓰던 거래처 목록이나 공급자 단가표 같은 엑셀을 Odoo 자료로 옮기려면 지금은 공급사가 대신 해야 합니다. 이 제품의 애드온에는 엑셀을 읽는 코드가 없고(설계 근거 q3 5.1절), 이 제품의 화면은 대부분 `create="0"`이라 Odoo의 '가져오기' 메뉴 항목도 보이지 않습니다(`addons/base_import/static/src/import_records/import_records.js:41-49`). 또한 Odoo `base_import`는 '모델, 열 이름, 항목'의 대응만 기억하고(`addons/base_import/models/base_import.py:109-114`), 시험에 쓰는 `load()`는 오류가 10개 이상이고 10행마다 1개 이상이면 멈춥니다(`odoo/orm/models.py:1072-1077`). 가져오기 결과에는 새로 만든 기록과 고친 기록의 구분이 없어 되돌리기에 쓸 수 없습니다(q3 4.1절). 사용자 정의 항목(`x_`)은 실행 중에 만들 수 있지만 접근 행이 자동으로 생기지 않고(`odoo/addons/base/models/ir_model.py:454-470`), 모듈 xml id를 지정하면 업그레이드에서 지워집니다(`ir_model.py:2730-2752`).

자료 형식 조정은 화면에서 모델을 요청하는 첫 기능입니다. 그러나 지금 gateway는 고객마다 월 한도 1개와 토큰 1개만 가지고, 원장에 용도 열이 없습니다(`saas/infrastructure/postgres_support.py:62-80`, `saas/application/tenant_lease.py:106-109`). 또한 gateway의 예산 거절(429)을 worker가 '결과를 모름'으로 기록하므로, 그 run의 다음 비용 예약이 막힙니다(`dev/smb_os/pack_worker.py:68-70`, `custom_addons/agentic_smb/models/pack_runtime.py:227-228`). 따라서 이 계획은 자료 형식 모듈과 함께, 제작 비용을 운영 비용과 나누는 `build` 경로를 만듭니다(설계 5.13절, E37, E38).

### 1.2 목표

- 기본 사용 권한을 가진 사무 직원이 엑셀(xlsx, xls, csv, ods) 1개를 올리고, 열 대응을 확인하고, 시험하고, 가져오기를 공급사 도움 없이 끝냅니다(I25, 시안 1~3).
- 시험은 모든 행을 검사하고 오류를 원래 엑셀 행 번호와 함께 보여 줍니다. `load()`가 상한에 도달해 멈추면 멈춘 행 다음부터 다시 호출합니다.
- 같은 머리글 서명의 형식이 있고 모든 열이 '확인함'이면 두 번째 파일은 대응 단계를 건너뜁니다(고르는 열 0개).
- 새 항목과 새 자료 종류는 모듈 xml id 없이, 시험 중이 아닌 때에, 가져오기 전의 별도 요청에서 `create()`를 하나씩 호출해 만듭니다(E40).
- 되돌리기는 고친 기록을 이전 값으로 돌리고, 만든 기록은 참조가 없으면 지우고 있으면 보관하며, 새 항목은 화면 정의만 끕니다(E20). 화면 안내와 실제 결과가 같아야 합니다.
- 사람의 답은 업무 규칙 층의 제안 규칙이 되고, 답한 사람이 사업장 관리 권한을 가지면 같은 요청에서 확정됩니다. 확정되지 않은 해석은 그 가져오기 묶음에만 씁니다(5.5절 3번, 5.4절 5번, E51).
- 표시 이름, 선택 값, 항목 숨김, 항목 형식을 나중에 고칠 수 있습니다. 형식 변경은 '새 항목, 변환 복사, 이전 항목 숨김'의 3단계입니다(I26, E20).
- 공통 요청 기록, `build` workload와 build worker, gateway 원장의 용도 열과 제작 토큰, 월 제작 한도, 429의 '거절됨' 기록, 남은 한도 보여 주기를 만듭니다(5.13절 1~7번).

### 1.3 범위 밖

- 제작 대화(`workflow_chat` 처리기), 시험 run의 Agent 단계를 build worker가 가져가는 일, Discuss: P5. 이 계획은 P5가 처리기만 더하면 되게 공통 요청 기록과 build worker를 만듭니다.
- 붙여넣기 입력과 세무사 자료 내보내기: P6. 이 계획이 저장하는 `intake.word` 규칙을 P6이 그대로 읽습니다.
- 고객 구성 자료 목록(`smb.config.item`)에 자료 형식을 종류로 등록하는 일: P8b. P8b가 먼저 끝났으면 7단계에서 검사 함수만 등록합니다.
- `smb.inference.call` 계열(재고 보충, 운영)의 '거절됨' 기록. 이 계획은 새 제작 호출과 `smb.pack.call`(P5의 시험 run이 쓰는 경로)에만 적용합니다(12절 4번).
- Odoo `ImportAction`을 상속한 별도 화면과 파일 끌어 놓기(5.5절의 2차 구현), 휴대폰용 가져오기 화면(Odoo도 숨김, `import_records.js:44`), 은행 계좌 가져오기, 고객 사이의 형식 복사, Odoo bus 알림.
- 월 제작 한도의 실제 값과 사용량 요금 청구: U11 결정 뒤에 정합니다.

### 1.4 성공 기준

- [ ] 고객 예시 엑셀 1개(첫 고객이 있으면 그 고객의 실제 파일, 없으면 시안의 128행 공급자 목록과 같은 모양의 예시 파일)를 관리자가 아닌 사업장 관리 계정이 올려 공급사 명령 0번으로 가져옴. 실제 브라우저에서 확인하고 단계와 소요 시간을 기록함.
- [ ] 같은 모양의 두 번째 파일에서 '확인 필요'와 '제안' 상태의 열이 0개이고, 대응 단계 없이 시험 단계로 감.
- [ ] 오류가 10개를 넘고 빈 행이 있는 128행 파일의 시험이 모든 오류 행을 원래 엑셀 행 번호와 함께 보여 줌.
- [ ] 되돌리기 전 화면의 '지울 기록, 보관할 기록, 이전 값으로 돌릴 기록, 덮어쓰지 않을 값, 숨길 항목'의 수가 되돌린 뒤의 실제 결과와 같음(시험과 실제 브라우저).
- [ ] 관리자가 아닌 사업장 관리 사용자가 새 항목과 새 자료 종류를 만들고, 만든 메타 기록에 모듈 xml id가 없음.
- [ ] 제작 한도(안전 상한)를 다 쓴 고객의 운영 호출이 gateway를 통과함.
- [ ] gateway의 예산 거절이 Odoo에 비용 0의 '거절됨'으로 남고 다음 예약을 막지 않으며, 화면에 '이번 달 제작 한도를 다 썼습니다'가 보임.
- [ ] 요청 전에 남은 제작 한도와 이번 요청의 최대 비용이 보이고, 최대 비용이 남은 금액보다 크면 요청이 만들어지지 않음.
- [ ] 실제 모델로 자료 대응 제안 1번 이상(e2e 최대 4호출, 최대 6,000 micro USD). 실행 전에 사용자 확인을 받음.
- [ ] P3 완료 시점의 기준 시험이 모두 통과하고 새 시험이 더해짐(Windows와 Docker 같은 수). 템플릿 4개 갱신 뒤 새 고객 환경에서 자료 형식 메뉴가 열림.

## 2. 조사한 사실 (2026-11-20)

코드에서 직접 확인한 것만 적습니다. 실행해서 확인한 것은 없습니다.

| 항목 | 사실(`경로:줄`) |
|---|---|
| `load()` | 오류가 `errors >= 10 and (errors >= i / 10)`이면 경고를 더하고 멈춥니다(`odoo/orm/models.py:1072-1077`). 오류가 하나라도 있으면 savepoint를 되돌리고 `ids = False`입니다(`models.py:1107-1110`). |
| `base_import` | `get_fields_tree`(`base_import.py:192`), `_read_file`(`:376`), `_get_mapping_suggestions`(`:993`), `parse_preview(options, count=10)`(`:1081`), `_parse_import_data`(`:1390`), `execute_import`(`:1534`). 유사 일치 기준은 0.2입니다(`:184`). `base_import.import`는 12시간 보관하는 일시 기록이고(`:177-181`), 사용자는 자기가 만든 것만 `cru`입니다(`addons/base_import/security/ir.access.csv:3`). 의존은 `web`, `auto_install`입니다(`addons/base_import/__manifest__.py:24,27`). |
| `x_` 만들기 | 기본 `x_name`은 `Command.create`로 만듭니다(`ir_model.py:236`). `ir.model`, `ir.model.fields`, `ir.model.fields.selection`, `ir.access`는 `_allow_sudo_commands = False`이고(`ir_model.py:231,584,1740`, `odoo/addons/base/models/ir_access.py:69`), 이런 모델의 x2many 명령은 요청 사용자로 다시 실행됩니다(`odoo/orm/fields_relational.py:834-839`). 메타 모델은 `base.group_erp_manager`, `ir.ui.view`는 `base.group_system`만 `crud`입니다(`odoo/addons/base/security/ir.access.csv:3,12,16,17,30`). 항목 형식 변경은 거절됩니다(`ir_model.py:1242-1244`). |
| registry 변경 | thread에 안전하지 않고(`odoo/orm/environments.py:806-810`), 바뀐 뒤 savepoint를 되돌리면 `_reset_registry_change()`를 호출합니다(`environments.py:1076-1077`). |
| 연쇄 삭제 | `product.supplierinfo.partner_id`(`addons/product/models/product_supplierinfo.py:14-16`), `stock.move.product_id`(`addons/stock/models/stock_move.py:40-43`)는 `ondelete='cascade'`입니다. |
| 통제 기록 | `role`(`custom_addons/agentic_smb/models/control_record.py:69`), `atomic`(`:90`), `lookup`(`:105`), `remember`(`:117`), 직접 쓰기 거절(`:138-145`), `_make`(`:147`), `_scope`(`:156`), `_lock`(`:166`). |
| 자연어 변경 요청 | `smb.authoring.request`는 `definition_id`, `base_revision_id`가 필수이고 상태는 `queued`, `running`, `succeeded`, `failed`, `cancelled`입니다(`custom_addons/agentic_smb/models/authoring.py:19-47`). 만들기는 사업장 관리 권한이 필요합니다(`authoring.py:51`). 요청당 4호출, 6,000 micro USD입니다(`authoring.py:101-103`). 재고 보충 모듈이 `proposal_kind`, `designated_worker_id`를 더해 넓혔습니다(`custom_addons/agentic_smb_replenishment/models/studio_authoring.py:63-71`). |
| 대기열의 선례 | 대기열 경로는 bearer 범위와 worker 역할로 `queued`, `running` 요청만 돌려줍니다(`custom_addons/agentic_smb_replenishment/controllers/studio_authoring.py:13-23`). service 경로는 bearer가 아니면 거절합니다(`custom_addons/agentic_smb/controllers/control.py:13-23`). 화면은 1,500ms마다 다시 읽고(`custom_addons/agentic_smb_replenishment/static/src/studio/studio.js:651,764`), worker는 1초마다 대기열을 읽습니다(`dev/smb_os/studio_worker.py:21-36,68-82`). |
| 호출 기록 | `smb.inference.call`(`agent_inference.py:97`)과 `smb.pack.call`(`pack_runtime.py:342`)의 상태는 `held`, `settled`, `unknown`입니다. 정산되지 않은 호출이 있으면 다음 예약을 거절합니다(`pack_runtime.py:227-228`, `agent_inference.py:50-51`). worker는 어떤 예외든 `unknown`으로 보고하고(`pack_worker.py:68-70`), 도구 없이 호출 1번으로 답을 받는 방식이 있습니다(`pack_worker.py:109-113`). |
| lease와 배정 | workload 이름 규칙(`saas/domain/lease.py:12`), 다른 holder가 있으면 `claim`이 `None`(`lease.py:50-57`). `serving()`이 lease와 배정을 받고(`dev/smb_os/tenant_runtime.py:266-301`), 배정의 gateway 토큰이 모델 키가 됩니다(`tenant_runtime.py:250-254`). 셀 방식은 고객을 차례로 처리하고(`:231-247`), 기본 lease 시간은 60초입니다(`:30`). `AssignWorker`는 workload와 관계없이 `gateway_token` 1개를 주고(`tenant_lease.py:106-109`), 고객 환경 생성이 이 비밀 1개만 저장합니다(`saas/application/provision_tenant.py:181-186`). |
| gateway 원장 | `gateway_accounts`는 `tenant_id` 기본 키, `token_hash` 고유, `monthly_limit_micro_usd`이고, `model_calls`에 용도 열이 없습니다(`postgres_support.py:62-80`). 표 변경은 `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`로 합니다(`postgres_support.py:29-31`). `open_call`은 `used_or_held + reserve > limit`이면 `rejected`를 만들고(`saas/domain/model_usage.py:48-49,87-92`), relay가 `ModelBudgetExceededError`를 내며(`saas/application/relay_model_call.py:64-66`), HTTP는 429 `insufficient_quota`입니다(`saas/infrastructure/model_gateway_server.py:150-151`). |
| 한도 값의 출처 | 개발 기본값 2,000,000 micro USD(`saas/infrastructure/composition.py:111-112`). 고객 환경 생성(`provision_tenant.py:115`)과 패키지 변경(`saas/application/change_package.py:76-77`)이 한도를 다시 씁니다. 패키지 `limits`의 키는 `model_budget_micro_usd` 1개이고(`saas/domain/package.py:42,167-168`), 값이 있을 때만 기록에 들어갑니다(`package.py:152-153`). 요금제는 `name`, `apps`, `tool_packs`만 가지며(`saas/config/plans.json:1-17`, `saas/domain/plan.py:36-39`), 패키지 고객의 요금제 이름은 `package`입니다(`plan.py:19`). |
| 사용량 내보내기 | 열에 용도가 없습니다(`saas/application/usage_export.py:14`). |
| service 역할 | 역할 5개가 있고(`saas/config/service_roles.json:1-10`), 역할은 관리자 그룹을 받을 수 없습니다(`saas/domain/service_role.py:10-33`). |
| 429 시험의 선례 | 실제 `langchain_openai` client가 예산 거절을 `RateLimitError` 1번으로 받고 재시도하지 않습니다(`saas/tests/integration/test_gateway_with_chat_openai.py:87-93`). |
| 단가 | 입력 10 토큰당 1, 출력 10 토큰당 5 micro USD입니다(`saas/config/model_prices.json:4`, `custom_addons/agentic_smb/models/agent_profile.py:2-10,15-16`). |
| 구조 시험 | saas의 domain과 application의 import 규칙(`saas/tests/unit/test_architecture.py:9-12`). |
| 시험 실행기 | Docker는 모듈 조합 3개만 허용하고(`dev/smb_os/docker/run_tests.py:17-20`), `Start-Local.ps1 -Modules`는 2개만 허용합니다(`dev/smb_os/Start-Local.ps1:5`). |
| 모듈과 패키지 | 코어는 버전 `20.0.11.0.0`, 의존 `web`입니다(`custom_addons/agentic_smb/__manifest__.py:5,9`). `custom_addons`에는 모듈 3개만 있고 `agentic_smb_rules`와 `smb_runtime/`은 아직 없습니다. `platform.core`의 모듈은 `agentic_smb` 1개입니다(`saas/config/bundles.json:4-7`). `openpyxl` 3.1.2, `xlrd` 2.0.1, `XlsxWriter` 3.1.9는 `.venv-smb`에만 있습니다. |
| 시험의 선례 | 순수 시험은 모듈 폴더를 `sys.path`에 더합니다(`dev/smb_os/test_pos_sales_rules.py:9-10`). 사용자 정의 항목 시험은 `TestCommonCustomFields`의 `will_change_registry()`를 씁니다(`odoo/addons/base/tests/test_ir_model.py:440,453`). 서버 쪽 가져오기 시험은 `addons/product/tests/test_import_files.py`입니다. |

## 3. 설계 결정 (Clean Architecture 대응)

### 3.1 계층 대응

| 계층 | 구성 요소 | 책임 |
|---|---|---|
| Domain | `custom_addons/agentic_smb_data_format/data_format_rules.py`, `data_format_contract.py`, `custom_addons/agentic_smb/build_request_contract.py`(모두 신규), `saas/domain/model_usage.py`, `gateway_account.py`(변경) | 머리글 서명, 열 상태 전이, 결정적 값 해석('1,200원', '3월 5일', '10%', 'O/X'), 형식 판별(전화번호, 사업자등록번호, 이메일), 파일 안 기준값 중복, `x_smb_` 이름, 허용 형식 목록(E18), 모델 입력과 크기 상한, `load()`를 다시 호출할 시작 행, `undo_plan`, 제안 형태 검사, 요청 상태표, 남은 한도 계산, 용도별 한도 판단. 표준 라이브러리만 import합니다. |
| Application | `smb.data.import.session`의 `_open`, `_request_proposal`, `_apply_proposal`, `_answer`, `_trial`, `_import`, `smb.data.schema.service`, `smb.data.import.batch`의 `_undo_preview`와 `_undo`, `smb.data.format`의 기억과 고치기, `smb.build.request`와 `smb.build.call`의 서비스 함수, saas의 `RelayModelCall`, `AssignWorker`, `ListBuildAssignments`(신규), `IssueBuildToken`(신규) | 역할 검사, 사업장 범위, 요청 키, 순수 규칙과 규칙 층(`smb.rule.service`) 호출 |
| Interface Adapters | `ImportAdapter`(`models/import_adapter.py`, 신규), `custom_addons/agentic_smb/controllers/build.py`(신규), 오류 행 내려받기 controller, 화면 정의, 확인 마법사, 상태 widget 1개, build worker의 Odoo client와 용도별 처리기, `postgres_gateway.py`, `plan_catalog_json.py`, `cli.py` | 입출력 변환. 화면 버튼은 서비스 함수만 호출합니다. |
| Frameworks & Drivers | Odoo ORM, `base_import`, `ir.model*`, `ir.ui.view`, Owl, LangChain `ChatOpenAI`, gateway HTTP, PostgreSQL | 바꿔도 domain과 application을 고치지 않게 둡니다. |

build worker는 Odoo 밖 process입니다. P2의 런타임 분리(5.16절 4번)가 끝났으면 `smb_runtime/`에, 아니면 `dev/smb_os/`에 둡니다. 아래에서는 `<runtime>/`으로 적습니다.

### 3.2 주요 결정

| 결정 | 이유 | 감수하는 점 |
|---|---|---|
| 공통 요청 기록은 코어의 새 모델 `smb.build.request`, `smb.build.call`로 만들고 자연어 변경 요청은 바꾸지 않습니다(E37, 12절 1번). | 자연어 변경 요청은 Agent 정의가 필수이고 사업장 관리 권한으로만 만듭니다(`authoring.py:25-27,51`). 대응 제안은 기본 사용 권한으로도 요청할 수 있어야 합니다(5.5절 권한). | lease와 만료 코드가 두 모델에 비슷하게 있습니다. |
| 용도는 토큰으로 정합니다. 제작 토큰은 workload `build`에만 주고, 원장의 `purpose`(`operations`, `build`)를 토큰에서 정합니다(E38). | 모델이나 worker가 용도를 고를 수 없어야 운영 비용이 지켜집니다. | 고객마다 비밀이 1개 늘고, 기존 고객에게 발급 명령이 필요합니다. |
| 운영 호출은 운영 사용량과 `monthly_limit_micro_usd`로, 제작 호출은 제작 사용량과 안전 상한으로 판단합니다. 포함 한도는 거절하지 않고 내보내기에만 씁니다. | '제작 한도를 넘어도 운영 호출 통과'를 보장하고, 포함 한도 초과분은 U11 추천안의 사용량 요금 대상입니다. | `monthly_limit_micro_usd`의 뜻이 '운영 한도'로 바뀝니다. 제작 토큰이 없는 고객은 지금과 같습니다. |
| U11 전에는 개발 기본값(판단: 포함 한도 1,000,000, 안전 상한 2,000,000 micro USD)을 씁니다. 요금제 고객은 `plans.json`의 새 항목, 패키지 고객은 패키지 `limits`, 둘 다 없으면 기본값입니다. | 5.13절 5번의 구조를 먼저 만들고 값은 첫 고객 사용량을 본 뒤 정합니다. | U11 뒤에 값을 고쳐야 합니다. |
| gateway의 429 `insufficient_quota`는 비용 0의 `refused`로 기록하고, `refused`는 다음 예약을 막지 않습니다. 대상은 새 제작 호출과 `smb.pack.call`입니다. | 지금은 거절이 `unknown`이 되어 run을 막습니다(`pack_runtime.py:227-228`). | `smb.inference.call` 계열은 그대로입니다(12절 4번). |
| 남은 한도는 build worker가 gateway 사용량을 읽어 고객 DB의 `smb.build.allowance`(회사별)에 씁니다. 요청은 '최대 비용 > 안전 상한 - 사용과 보류 - 대기 중 요청의 최대 비용 합'이면 만들지 않습니다. 사본이 없거나 15분보다 오래되면 '확인 전'으로 보여 주고 허용합니다(판단). | Odoo에는 gateway 키와 control DB 접속이 없습니다(q5 1.1절). 최종 판단은 gateway가 합니다. | 사본이 오래된 동안 화면 안내와 gateway 판단이 다를 수 있지만, 그 호출은 비용 없이 `refused`로 끝납니다. |
| build service는 1초 간격의 process입니다. 한 번 실행할 때 배정된 고객마다 `build` lease를 얻고 요청 1건을 처리한 뒤 lease를 해제합니다. process를 여러 개 실행할 수 있습니다. | lease가 같은 고객의 중복 처리를 막고(`lease.py:50-57`), 실행 예약 service의 60초 주기는 대화형 지연에 맞지 않습니다(5.13절 1번). | 고객 수만큼 lease 왕복이 생깁니다. |
| 요청 1건은 도구 없이 호출 1번, 양식 오류 수정 1번까지(요청당 2호출, 3,000 micro USD)입니다. 시스템 지시와 출력 양식은 Odoo 모듈이 요청에 담고, worker에는 업무 문장을 두지 않습니다. | 5.13절 3번, 8번. 호출 1번의 최악 예약은 1,500 micro USD입니다. | 근거 크기 상한(판단: 8,000 byte)을 넘는 파일은 열을 나눠 요청합니다. |
| 시험은 이 제품의 변환 규칙을 모든 행에 적용한 뒤, 항상 되돌리는 savepoint에서 `load()`를 호출하고, 멈추면 멈춘 행 다음부터 다시 호출합니다. | 한 번의 호출은 멈추기 전에 최소 10행을 검사하므로 128행은 최대 13번입니다(`models.py:1072-1077`). | 나눠 호출한 범위 사이의 고유 제약은 보이지 않으므로, 파일 안 기준값 중복은 순수 규칙이 검사합니다. |
| 스키마 만들기는 '새 항목 만들기' 버튼의 별도 요청으로 하고, '가져오기'는 스키마가 준비된 세션에서만 실행됩니다. 시험 중에는 만들지 않습니다(E40). | registry 변경은 thread에 안전하지 않고 savepoint를 되돌리면 재설정이 필요합니다(`environments.py:806-810,1076-1077`). 요청이 commit되어야 다른 worker가 새 registry를 읽습니다. | 새 항목이 있으면 버튼을 1번 더 누릅니다. 가져오기가 실패해도 만든 항목은 남고 숨길 수 있습니다. |
| 메타 기록은 역할 검사 뒤 `sudo()`로 x2many 명령 없이 `create()`를 하나씩 호출하고, 모듈 xml id 없이 모두 `smb.data.schema.change`에 남깁니다. 4단계 탐색 시험이 실제 동작을 먼저 확인합니다. | `fields_relational.py:834-839`, `ir_model.py:236,2730-2752`. | 탐색 결과가 추정과 다르면 6단계 구현을 그 결과에 맞춥니다. |
| 되돌리기의 미리보기와 실행은 같은 순수 함수 `undo_plan()`을 씁니다. 묶음 밖의 참조(주문, 재고 이동, 재고, POS 대응, 규칙 대응, 공급자 후보, 사용자, 다른 묶음)를 먼저 확인합니다. | 화면 안내와 결과가 같아야 하고, 외래 키에 맡기면 공급자 가격과 재고 이동이 지워집니다. | 모듈이 늘면 참조 목록을 더해야 합니다. |
| 값 해석은 `smb.rule.value`(`intake.word`)에, 값 대응은 `smb.rule.alias`(`import_value`)에 저장합니다(E51). 결제 조건처럼 규칙 층의 대응 대상(상품, 거래처, 단위)에 없는 대상은 해석 결과로 이 모듈이 기록을 찾거나 만들고 '값 연결용 새 기록'으로 남깁니다. | 같은 말을 두 번 묻지 않습니다(UXB3). | 결제 조건 대응은 규칙표가 아니라 자료 형식 화면에서 고칩니다(12절 5번). |
| 대상 모델은 닫힌 목록(`res.partner`, `product.template`, `product.supplierinfo`, 있을 때만 `hr.employee`, 새 `x_` 모델)이고 `model in env`로 확인합니다. `smb.*`는 대상이 아닙니다(E49). | `hr`는 growth와 full 요금제에만 있고, 통제 기록은 서비스로만 만듭니다. | 대상을 더할 때마다 시험을 더합니다. |
| 화면은 표준 양식과 편집 가능 목록이고, 요청 상태를 1.5초마다 읽는 작은 field widget 1개만 JS입니다(12절 2번). | E37의 상태 읽기는 표준 양식으로 할 수 없습니다. | hoot 시험이 필요합니다. 끄면 '다시 읽기' 버튼으로 대신합니다. |

## 4. 의존성

### 4.1 시작 전 확인

- [x] P0의 실제 Odoo 시험에서 사용자 정의 자료 6가지가 통과했습니다. 측정과 후속 확인은 4.2절에 기록했습니다.
- [ ] P3 완료: `agentic_smb_rules`의 `smb.rule.alias`(`import_value`), `smb.rule.value`(`intake.word`), `smb.rule.service`, 제안·확정·끝남 상태, 확정 권한 검사가 있고 시험이 통과함.
- [ ] P2 완료: 런타임 폴더 위치, 공개 API(`custom_addons/agentic_smb/api/`), R13의 표시 그룹 xml id, `smb.display.term`.
- [ ] 사용자 결정 U11(모델 비용 부담). 받기 전에는 추천안(요금제마다 월 제작 한도 포함, 넘으면 사용량 요금)대로 구조만 만들고 3.2절의 개발 기본값을 씀.
- [ ] P3 완료 시점의 기준 시험 수를 9절에 적음.
- [ ] 7단계의 실제 모델 e2e와 운영 e2e 전에 사용자 확인(호출 수와 비용 상한은 6절 7단계).

### 4.2 선행 계획의 결과에 따라 다시 확인할 것

| 선행 결과 | 이 계획에서 바뀌는 것 |
|---|---|
| P0: Starter의 코어 갱신과 기본 갱신, 템플릿 복제, 덤프·복원, `website`가 설치된 Growth의 두 갱신, 의도한 손실 검출이 모두 통과했습니다. 최종 시험 시간은 각각 71.6초, 228.1초, 58.5초, 70.2초, 501.5초, 46.3초였습니다. | 이 결과를 P4의 스키마 보존 기준으로 씁니다. 실제 시험 로그와 시간의 측정 범위는 [P0 계획](PLAN_reinforce-p0-foundation.md) 10절에 있습니다. |
| P0: `-u base` 또는 growth 템플릿(`website`)에서 화면 정의만 없어지거나 무효가 됨 | 6단계에 '화면 정의 다시 만들기'(스키마 기록으로 다시 만듦)와 그 시험을 더하고, 업그레이드 뒤 점검이 이 함수를 호출하게 합니다. |
| P0: 업그레이드, 템플릿 복제, 백업과 복원 가운데 하나에서 `x_` 항목, 모델, 표가 없어짐 | 6단계의 스키마 만들기와 7단계의 형식 변경을 시작하지 않습니다. 기존 항목으로 가져오기, 형식, 되돌리기만 진행하고, 새 항목의 저장 방식(E18, E40)을 설계 문서에서 다시 정한 뒤 계획을 고칩니다. |
| P0: Starter와 Growth에서 `-u base` 뒤 `sale.order.x_smb_probe_flag`에 `sale.field_sale_order__x_smb_probe_flag`가 생겼습니다. XML ID의 `noupdate`는 `False`였습니다. 필드와 값은 유지됐습니다. | 4단계 스키마 탐색 시험에 `-u base` 뒤 `-u sale`을 추가합니다. 필드의 `manual` 상태, 저장 값과 XML ID를 각 갱신 뒤 확인합니다. 시험 결과를 확인한 뒤 `sale.order`에 사용자 정의 필드를 추가하는 서비스를 설계합니다. |
| P0: `x_` 표의 행과 수동 필드를 실제 Odoo 복제본에서 지웠을 때 보강한 지문이 두 손실을 잡았습니다. 새 백업은 `x_` 표의 내용도 비교합니다. | 7단계에서 P0의 검사를 재사용합니다. 예전 백업은 기록된 `x_` 행 수로 확인합니다. |
| P0: CI 정의를 만들고 같은 시험을 로컬에서 실행했습니다. GitHub 실행은 보류 중입니다. | 4단계에서 새 모듈과 시험을 로컬 CI 정의에 더합니다. 원격 실행은 별도 승인 뒤 확인합니다. |
| P1: 플랫폼 계약 파일(`custom_addons/agentic_smb/contracts/platform-limits.json`)이 생김 | 요청당 호출 수와 비용, 근거 byte, 파일 크기와 행 수 상한을 상수가 아니라 계약 파일 값으로 두고, 중복 감시 시험에 넣습니다. |
| P2: `smb_runtime/`이 생김 | build worker와 시험을 그 폴더에 두고 `source_versions` 목록에 더합니다. |
| P2: 등록 함수(`api/registries.py`)가 생김 | 요청 용도와 처리기를 그 함수로 등록합니다. 없으면 `models/build_request.py`에 작은 등록 함수를 두고 나중에 옮깁니다. |
| P2: R13의 그룹 xml id, 역할 템플릿이 주는 Odoo 그룹 | 스키마 만들기, 형식 끝내기, 다른 사람의 묶음 되돌리기의 권한 검사에 씁니다. `base.group_partner_manager`, `product.group_product_manager`를 주지 않으면 시험 전 권한 안내에 그 사실을 씁니다. |
| P3: 규칙 층의 함수 이름과 대응 대상 | 실제 이름에 맞춥니다. `intake.word` 선언과 뜻 목록(`rule_logic.py`)이 없으면 `custom_addons/agentic_smb_data_format/rules/data_format.json`(신규)에 선언합니다. |
| P8a: 묶음 선언 파일이 생김 | `platform.core` 목록 대신 모듈의 선언 파일로 등록합니다. |
| P8b: `smb.config.item`이 생김 | 7단계에서 자료 형식 종류와 검사 함수를 등록합니다. |

### 4.3 외부

새 패키지는 없습니다. `.venv-smb`의 `openpyxl`, `xlrd`, `XlsxWriter`와 `.venv-smb-agent`의 `langchain_openai`, `openai`를 씁니다.

## 5. 시험 전략

**TDD 원칙**: 시험을 먼저 쓰고 실패하는 것을 확인한 뒤 구현합니다.

| 시험 종류 | 목표 | 목적 |
|---|---|---|
| 순수 시험 | `dev/smb_os/test_data_format_rules.py`, `test_data_format_contract.py`, `test_build_request_contract.py`(신규, P2가 위치를 옮겼으면 그 위치) | 업무 규칙. 커버리지 90% 이상 |
| saas 시험 | `saas/tests/unit/domain/test_model_usage.py`, `test_package.py`, `test_plan_catalog.py`, `saas/tests/unit/application/test_relay_model_call.py`, `test_tenant_lease.py`, `test_provision_tenant.py`, `test_change_package.py`, `test_model_budget.py`, `test_usage_export.py`, `saas/tests/unit/test_cli.py`(기존), `saas/tests/unit/application/test_build_access.py`, `test_build_assignments.py`(신규), 공유 계약 `saas/tests/gateway_contract.py`(메모리와 PostgreSQL), `saas/tests/integration/test_gateway_with_chat_openai.py` | 용도별 원장과 한도. domain과 application 90% 이상 |
| worker 시험 | `<runtime>/test_build_worker.py`, `test_build_service.py`, `test_build_import_mapping.py`(신규), `dev/smb_os/test_pack_worker.py`(기존) | lease, 대기열, 모의 모델, 429 |
| Odoo 시험(`TransactionCase`) | `custom_addons/agentic_smb/tests/test_build_request.py`(신규), `test_pack_runtime.py`(기존), `custom_addons/agentic_smb_data_format/tests/`의 `test_schema_probe.py`, `test_import_adapter.py`, `test_session_open.py`, `test_proposal.py`, `test_answers_rules.py`, `test_trial_rows.py`, `test_schema_service.py`, `test_import_batch.py`, `test_undo.py`, `test_format_edit.py`, `test_views.py`, `common.py`(모두 신규, 예시 엑셀은 `openpyxl`로 만듦) | 서비스 함수, 권한 거절, `get_views`. 자료 접근 80% 이상 |
| Odoo 시험(`HttpCase`) | `custom_addons/agentic_smb/tests/test_build_http.py`, `custom_addons/agentic_smb_data_format/tests/test_export_http.py`(신규) | bearer와 범위, worker 경로, 내려받기. controller 70% 이상 |
| hoot 시험 | `custom_addons/agentic_smb/static/tests/build_request_status.test.js`(신규, `web.assets_unit_tests`)와 실행 파일 `custom_addons/agentic_smb/tests/test_build_status_js.py`(신규, desktop과 mobile) | 상태 widget |
| 실제 브라우저 확인 | 시안 1~3과 형식 고치기 화면, PC 폭과 375px 폭 | 7단계 |
| 실제 모델 e2e | `docs/implementation/b2b-custom-package/reinforce-p4/e2e_data_format.py`(신규) | 최대 4호출, 최대 6,000 micro USD. 실행 전 사용자 확인 |
| 전체 회귀 | Windows `smb_os_test`, Docker, 런타임 또는 `dev/smb_os`, `saas/` | 기준 수 유지 |

새 시험 파일은 각 모듈의 `tests/__init__.py`에 import해야 실행됩니다(`custom_addons/agentic_smb_data_format/tests/__init__.py`는 4단계에서 새로 만듦). 기준 시험 수는 `de8cd22e` 기준 Odoo 1042개(Windows와 Docker), `dev/smb_os` 846개, `saas/` 1400개이며, 이 계획은 P3 완료 시점의 수를 씁니다.

명령은 공통 지침을 따르되 다음을 씁니다.

- 한 모듈: `.venv-smb\Scripts\python.exe odoo-bin -c .local/smb-os/odoo.conf --http-port 8070 --without-demo=true -d smb_os_test --db-filter '^smb_os_test$' -u agentic_smb_data_format --test-tags '/agentic_smb_data_format' --stop-after-init --logfile <log>`(첫 실행은 `-i`, Python만 바꿨으면 `-u` 없이).
- Windows 전체 회귀: 같은 명령의 `-u`와 `--test-tags`에 P3 완료 시점의 모듈 목록과 `agentic_smb_data_format`을 적고, `0 failed, 0 error(s) of N tests` 줄로 판단합니다. `Start-Local.ps1 -Modules`는 조합 2개만 받으므로(`Start-Local.ps1:5`) 4단계에서 조합을 더합니다.
- Docker: `docker compose -f dev/smb_os/docker/compose.yaml run --rm --env "SMB_TEST_MODULES=<모듈 목록>" test`(새 조합을 `run_tests.py:17-20`에 더함).
- 순수와 worker: `dev/smb_os`에서 `../../.venv-smb-agent/Scripts/python.exe -X utf8 -m unittest discover -s . -p "test_*.py"`. saas: `.venv-smb-agent/Scripts/python.exe -m unittest discover -s saas/tests -t .`. ruff와 커버리지는 공통 지침의 명령을 씁니다. Odoo 모듈의 커버리지 측정 방법은 처음 실행할 때 확인합니다(11절).

## 6. 구현 단계

추정은 설계 6절의 3~4주이고 단계별 시간은 판단입니다(합계 약 152시간). 1~3단계는 모델 호출 경로이며 P5도 쓰므로 먼저 합니다.

### 1단계: gateway의 용도, 제작 토큰, 용도별 한도 (saas)
**목표**: 같은 고객의 제작 호출과 운영 호출을 원장에서 나누고, 제작 한도를 다 써도 운영 호출이 통과하게 합니다. (16시간)
**상태**: 로컬 완료

#### RED
- [ ] 시험 1.1(먼저): 제작 안전 상한을 다 쓴 고객의 운영 호출은 통과하고 제작 호출은 `rejected`. 파일: `saas/tests/unit/application/test_relay_model_call.py`
- [ ] 시험 1.2: 용도별 사용량과 한도로 판단하고, 포함 한도를 넘어도 안전 상한 전이면 통과. 파일: `saas/tests/unit/domain/test_model_usage.py`
- [ ] 시험 1.3: 토큰으로 용도를 찾고, 두 토큰은 어느 고객과도 겹칠 수 없으며, 제작 토큰이 없는 고객은 지금과 같고, 사용량을 용도별로 돌려줌. 파일: `saas/tests/gateway_contract.py`
- [ ] 시험 1.4: `AssignWorker`가 workload `build`에만 제작 토큰을 주고, 제작 토큰이 없는 고객의 `build` 배정은 거절. 파일: `test_tenant_lease.py`
- [ ] 시험 1.5: 고객 환경 생성이 두 토큰을 저장하고 실패하면 둘 다 정리함. `IssueBuildToken`은 두 번 호출해도 토큰 1개. 파일: `test_provision_tenant.py`, `saas/tests/unit/application/test_build_access.py`(신규)
- [ ] 시험 1.6: 패키지 `limits`가 `build_allowance_micro_usd`, `build_cap_micro_usd`를 받고 값이 없는 기존 명세의 digest는 그대로. 패키지 변경이 제작 한도를 다시 씀. 요금제의 새 항목을 읽음. 파일: `test_package.py`, `test_plan_catalog.py`, `test_change_package.py`
- [ ] 시험 1.7: 내보내기와 `model-usage`가 용도별 정산액, 보류액, 거절 수, 포함 한도 초과액을 보여 줌. 파일: `test_usage_export.py`, `test_model_budget.py`
- [ ] 시험 1.8: 실제 client로 제작 토큰의 안전 상한 초과는 `RateLimitError` 1번(재시도 없음), 같은 고객의 운영 토큰은 통과. 파일: `test_gateway_with_chat_openai.py`
- [ ] 시험 1.9: `issue-build-token`, `set-build-limits`의 입력 거절(음수, 없는 고객). 파일: `saas/tests/unit/test_cli.py`
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 1.10: `Purpose`, 용도별 사용량과 한도 판단. 파일: `saas/domain/model_usage.py`, `saas/domain/gateway_account.py`
- [ ] 작업 1.11: port, relay, 시험용 저장소. 파일: `saas/application/ports.py`, `relay_model_call.py`, `saas/tests/fakes.py`
- [ ] 작업 1.12: 표 변경(`build_token_hash` 고유, `build_allowance_micro_usd`, `build_cap_micro_usd`, `model_calls.purpose` 기본값 `operations`와 색인)과 저장소. 파일: `postgres_support.py`, `saas/infrastructure/postgres_gateway.py`
- [ ] 작업 1.13: 배정, 생성, 패키지 변경, 발급. 파일: `tenant_lease.py`, `provision_tenant.py`, `change_package.py`, `saas/application/build_access.py`(신규), `dtos.py`
- [ ] 작업 1.14: 한도 출처와 기본값. 파일: `saas/domain/package.py`, `plan.py`, `saas/infrastructure/plan_catalog_json.py`, `saas/config/plans.json`, `composition.py`
- [ ] 작업 1.15: 보고와 명령. 파일: `usage_export.py`, `model_budget.py`, `cell_health.py`(제작 사용량 지표), `saas/infrastructure/cli.py`

#### REFACTOR
- [ ] 용도별 한도 선택을 domain 함수 1개(`limit_for`)로 모읍니다.

#### 품질 게이트
- [ ] `saas/` 전체 시험(PostgreSQL 통합 포함) 통과, ruff(F, E9) 0건, `test_architecture.py` 통과
- [ ] 보안: 제작 토큰이 다른 workload에 가지 않음, 토큰은 해시로만 저장, 잘못된 한도 거절
- [ ] 바꾼 domain과 application 커버리지 90% 이상

### 2단계: 공통 요청 기록, '거절됨', 남은 한도 사본 (Odoo 코어)
**목표**: 화면이 요청을 만들고 build worker만 처리하며, 거절된 호출이 비용 0으로 남고, 화면이 남은 한도를 보여 줍니다. (20시간)
**상태**: 대기

#### RED
- [ ] 시험 2.1: 기본 사용 권한자가 등록된 용도의 요청을 만듦. 등록되지 않은 용도, 사업장 구성원이 아닌 사용자, 입력 크기 초과는 거절. 같은 요청 키는 같은 요청. 파일: `custom_addons/agentic_smb/tests/test_build_request.py`(신규)
- [ ] 시험 2.2: 남은 한도 사본이 있으면 3.2절의 식으로 요청을 거절하고 기록을 남기지 않음. 사본이 없거나 15분보다 오래되면 '확인 전'으로 허용. 파일: 같은 파일
- [ ] 시험 2.3: 대기열 경로는 bearer 범위 `smb_build`의 build worker에게만 `queued` 요청을 돌려줌. bearer 없는 browser 세션, 다른 역할, 다른 사업장은 거절. 예전 lease epoch의 보고는 거절. 기한이 지난 요청은 `expired`. 파일: `custom_addons/agentic_smb/tests/test_build_http.py`(신규)
- [ ] 시험 2.4: 요청당 2호출, 3,000 micro USD 안에서 예약. `unknown`은 다음 예약을 막음. `refused`는 비용 0, 사용액에서 빠지고, 요청을 `refused`로 끝내며, 다른 요청의 예약을 막지 않음. 파일: `test_build_request.py`
- [ ] 시험 2.5: 제안은 등록된 검사기를 통과할 때만 저장되고, 적용은 등록된 서버 처리기만 함. 틀린 제안은 `failed`. 요청한 사람만 취소할 수 있음. 파일: `test_build_request.py`
- [ ] 시험 2.6: 남은 한도 사본은 build worker만 쓰고, 음수와 다른 회사 값은 거절. 파일: `test_build_http.py`
- [ ] 시험 2.7: `smb.pack.call`의 `refused`는 비용 0이고 다음 `_reserve`를 막지 않음. 경로 `/calls/<ref>/refused`. 파일: `custom_addons/agentic_smb/tests/test_pack_runtime.py`
- [ ] 시험 2.8: build worker 그룹은 관리자 권한과 사람 그룹을 갖지 않음. 파일: `test_build_request.py`
- [ ] 시험 2.9: 상태 widget이 `queued`, `running`에서 1.5초마다 다시 읽고, 끝나면 멈추며, `refused`에서 '이번 달 제작 한도를 다 썼습니다'를 보여 줌. 파일: `static/tests/build_request_status.test.js`, `tests/test_build_status_js.py`(신규)
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 2.10: 상태표, 호출 상태, 남은 한도 계산. 파일: `custom_addons/agentic_smb/build_request_contract.py`(신규)
- [ ] 작업 2.11: `smb.build.request`(용도 `import_mapping`, `value_interpretation`, `workflow_chat`), `smb.build.call`, `smb.build.allowance`, 용도 등록. 파일: `custom_addons/agentic_smb/models/build_request.py`(신규)
- [ ] 작업 2.12: worker 경로(`/smb/v1/build/queue/read`, `/smb/v1/build/requests/<ref>/<action>`, `/smb/v1/build/calls/<ref>/<action>`, `/smb/v1/build/allowance/write`). 파일: `custom_addons/agentic_smb/controllers/build.py`(신규)
- [ ] 작업 2.13: `smb.pack.call`의 `refused`. 파일: `models/pack_runtime.py`, `controllers/pack_runtime.py`
- [ ] 작업 2.14: 그룹 `group_smb_build_worker`, 접근 행, 읽기 전용 요청 목록, service 역할 `build_worker`(범위 `smb_build`). 파일: `security/agentic_smb_security.xml`, `security/ir.access.csv`, `views/smb_build_request_views.xml`(신규), `saas/config/service_roles.json`
- [ ] 작업 2.15: 상태 widget, assets 등록, 버전 `20.0.12.0.0`. 파일: `static/src/build_request_status/`(신규), `__manifest__.py`

#### REFACTOR
- [ ] 상태 변경을 상태표로만 하게 하고, 경로 코드를 `studio_authoring.py`의 구조와 같게 정리합니다.

#### 품질 게이트
- [ ] Odoo `agentic_smb` 전체(`-u agentic_smb`)와 순수 시험 통과, ruff 0건
- [ ] Clean Architecture: 상태표 파일이 Odoo를 import하지 않음, 버튼과 controller가 서비스 함수만 호출(소스 검사 시험)
- [ ] 보안: 새 경로마다 bearer 없음, 다른 역할, 다른 사업장, 다른 회사 거절
- [ ] hoot(desktop, mobile)와 `get_views` 통과

### 3단계: build worker와 build service (Odoo 밖)
**목표**: build service가 lease 아래에서 요청을 처리하고, 429를 `refused`로 보고하며, 남은 한도 사본을 씁니다. (16시간)
**상태**: 대기

#### RED
- [ ] 시험 3.1: `ListBuildAssignments`가 `build_worker` 역할과 제작 토큰이 있는 서비스 중 고객만 돌려줌. 정지된 고객은 빠짐. 파일: `saas/tests/unit/application/test_build_assignments.py`(신규)
- [ ] 시험 3.2: 다른 process가 lease를 가진 고객은 건너뛰고, 대기열이 비면 바로 해제하고, 고객마다 1건만 처리함. 처리 중 lease를 잃으면 제안을 보내지 않음. 파일: `<runtime>/test_build_service.py`(신규)
- [ ] 시험 3.3: 호출 전 예약, 호출 뒤 정산. 도구 없이 1번 호출하고 요청의 profile, 지시, 양식을 씀. `model.input`, `model.output`과 응답 id가 기록됨. 파일: `<runtime>/test_build_worker.py`(신규)
- [ ] 시험 3.4: 429 `insufficient_quota`는 `refused`, 그 밖의 오류는 `unknown`. 도구 묶음 worker도 같음. 파일: `test_build_worker.py`, `dev/smb_os/test_pack_worker.py`
- [ ] 시험 3.5: 남은 한도 사본은 고객마다 1분에 1번 이하. 등록되지 않은 용도는 모델 호출 없이 `failed`. 파일: `test_build_worker.py`
- [ ] 시험 3.6: 배정 방식이 아니면 시작하지 않고, 공급자 키 파일을 읽지 않음. 파일: `test_build_service.py`
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 3.7: 배정 목록. 파일: `saas/application/build_assignments.py`(신규), `dtos.py`, `composition.py`
- [ ] 작업 3.8: 429 판별 함수를 두 worker가 같이 씀. 파일: `<runtime>/model_errors.py`(신규), `pack_worker.py`
- [ ] 작업 3.9: Odoo client, 예산 middleware, 용도별 처리기 등록. 파일: `<runtime>/build_worker.py`(신규)
- [ ] 작업 3.10: 1초 loop, 셀 방식, `--max-seconds`, lease 60초. 파일: `<runtime>/build_service.py`(신규)

#### REFACTOR
- [ ] Odoo client의 요청 키와 오류 처리를 `studio_worker.py`, `i4a_worker.py`의 client와 같게 맞춥니다.

#### 품질 게이트
- [ ] 런타임 또는 `dev/smb_os`, `saas/` 전체 시험 통과, ruff 0건
- [ ] Clean Architecture: saas 구조 시험 통과, worker에 업무 문장 없음
- [ ] 보안: 공급자 키를 읽지 않음, build worker 키로 다른 역할의 경로 호출 거절

### 4단계: 자료 형식 모듈, 파일 읽기 어댑터, 세션 열기, 형식 기억
**목표**: 파일을 올리면 행 지도와 열 정보가 만들어지고, Odoo 항목 일치와 저장된 형식으로 열이 채워지며, 같은 모양의 두 번째 파일은 대응 단계를 건너뜁니다. (24시간)
**상태**: 대기

#### RED
- [ ] 시험 4.1(탐색, 먼저): 관리자가 아닌 사업장 관리 사용자의 요청에서 (a) 기본 `x_name` 명령이 들어간 `ir.model`의 `sudo().create()`는 권한 오류, (b) x2many 명령 없이 `ir.model`, `ir.model.fields`, `ir.model.fields.selection`, `ir.access`, `ir.ui.view`를 하나씩 만들면 성공. 결과가 추정과 다르면 시험을 실제 동작에 맞추고 10절에 적음. 파일: `custom_addons/agentic_smb_data_format/tests/test_schema_probe.py`(신규)
- [ ] 시험 4.2: 머리글 정규화와 서명, 열 상태 전이, `x_smb_` 이름(ASCII, 63자 이하, 한국어 머리글은 사용자가 정한 이름 또는 `x_smb_f<형식>_c<위치>`), 결정적 값 해석, 형식 판별, 기준값 중복, 모델 입력(열마다 서로 다른 값 5개 이하, 50자 이하, 판별된 값은 형식 이름)과 크기 상한. 파일: `dev/smb_os/test_data_format_rules.py`(신규)
- [ ] 시험 4.3: 어댑터가 xlsx, xls, csv, ods를 읽고 빈 행이 있어도 원래 행 번호를 지킴. 감싼 함수가 없거나 인자가 바뀌면 분명한 오류. 파일: `test_import_adapter.py`(신규)
- [ ] 시험 4.4: 열기가 파일 해시, 행 지도, 열 정보를 저장. 거리 0은 `auto_matched`, 유사 일치는 `proposed`. 대상에 `smb.*`가 없고 `hr`가 없으면 직원 대상이 없음. 같은 서명이고 모든 열이 `checked`이면 고를 열 0개로 시험 단계. 크기와 행 수 상한(판단: 5 MB, 5,000행), 다른 형식의 파일, 다른 사업장의 세션은 거절. 대상 모델의 만들기 권한이 없으면 없는 권한을 알려 줌. 파일: `test_session_open.py`(신규)
- [ ] 시험 4.5: 세션 양식의 상태 단계, 편집 가능 열 목록, 버튼과 그룹, 메뉴 '자료 > 엑셀로 자료 올리기'와 거래처·상품 목록의 진입 동작. 파일: `test_views.py`(신규)
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 4.6: 모듈(의존 `agentic_smb`, `agentic_smb_rules`, `base_import`). 파일: `custom_addons/agentic_smb_data_format/__manifest__.py`, `__init__.py`, `models/__init__.py`, `tests/__init__.py`(신규)
- [ ] 작업 4.7: 순수 규칙. 파일: `data_format_rules.py`(신규)
- [ ] 작업 4.8: 어댑터. `base_import` 함수를 감싸고, 같은 라이브러리로 원래 행 번호를 따로 읽어 빈 행 제외 수를 대조함. 파일: `models/import_adapter.py`(신규)
- [ ] 작업 4.9: `smb.data.format`, `.column`(통제 기록), `smb.data.import.session`과 열 줄(일시 기록 12시간, 동작마다 요청 키). 파일: `models/data_format.py`, `models/import_session.py`(신규)
- [ ] 작업 4.10: 접근 행(일시 기록 포함), 화면, 메뉴. 파일: `security/ir.access.csv`, `views/import_session_views.xml`, `views/data_format_views.xml`(신규)
- [ ] 작업 4.11: 실행기와 묶음. 파일: `dev/smb_os/Start-Local.ps1`, `dev/smb_os/docker/run_tests.py`, `saas/config/bundles.json`(`platform.core`), P0 CI 목록

#### REFACTOR
- [ ] `base_import` 내부 함수를 호출하는 곳이 어댑터 1곳뿐인지 소스 검사 시험으로 고정합니다.

#### 품질 게이트
- [ ] 새 모듈(`-i`), 순수, 기존 모듈 시험 통과, ruff 0건
- [ ] Clean Architecture: 순수 규칙이 Odoo, 엑셀 패키지, HTTP를 import하지 않음
- [ ] 보안: 다른 사업장, 권한 없는 대상, `smb.*` 대상 거절
- [ ] 탐색 시험 결과를 10절에 기록함

### 5단계: Agent 대응 제안과 답하기
**목표**: 남은 열을 Agent가 제안하고, 사람의 답이 규칙 층의 제안 규칙이 되며, 사업장 관리 권한자의 답은 같은 요청에서 확정됩니다. (20시간)
**상태**: 대기

#### RED
- [ ] 시험 5.1: 제안 형태. 자료 종류는 닫힌 목록 또는 허용 형식의 새 종류, 열마다 연결·새 항목·값 연결·가져오지 않음 가운데 1개, 없는 항목과 허용되지 않은 형식 거절, 질문 10개 이하, 값 해석은 뜻 목록만, 자유 글 길이 상한, 모르는 키 거절. 파일: `dev/smb_os/test_data_format_contract.py`(신규)
- [ ] 시험 5.2: '제안 받기'가 용도 `import_mapping` 요청을 만들고, 입력에 행 전체와 판별된 전화번호, 사업자등록번호, 이메일 값이 없음. 한도가 부족하면 요청 없이 이유를 보여 줌. 제안은 `auto_matched`, `checked`가 아닌 열에만 들어감. 틀린 제안은 세션을 바꾸지 않음. `refused`면 안내 뒤 사람이 직접 고름. 파일: `test_proposal.py`(신규)
- [ ] 시험 5.3: 기본 사용 권한자가 '말일'에 답하면 `intake.word` 제안 규칙이 생기고 열은 `checked`, 해석은 이 세션과 묶음에만 쓰임. 사업장 관리 권한자의 답은 같은 요청에서 확정. 확정된 해석은 다음 파일에서 요청 없이 쓰임. '박과장'의 값 대응(`import_value`)도 같음. 돈 규칙 키(`requires_owner`)는 만들 수 없음. 사업장 관리 권한자의 '형식 기억'이 세션의 제안 규칙을 확정. 다른 사업장의 답은 거절. 파일: `test_answers_rules.py`(신규)
- [ ] 시험 5.4: 처리기가 근거를 자료로 표시해 넣고, 양식을 계약의 목록으로 만들며, 모의 모델의 답을 제안으로 보내고, 양식 오류를 1번만 고쳐 다시 호출(2호출 이하). 값 해석은 한 가져오기에서 모아 요청 1건. 파일: `<runtime>/test_build_import_mapping.py`(신규)
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 5.5: 제안 계약. 파일: `data_format_contract.py`(신규)
- [ ] 작업 5.6: 용도 등록과 요청에 담을 profile, 지시, 양식. 파일: `build_purposes/import_mapping.json`, `build_purposes/value_interpretation.json`(신규)
- [ ] 작업 5.7: `_request_proposal`, `_apply_proposal`, `_answer`, 규칙 층 호출, 필요하면 `intake.word` 선언. 파일: `models/import_session.py`, `rules/data_format.json`(신규, 필요할 때)
- [ ] 작업 5.8: worker 처리기. 파일: `<runtime>/build_import_mapping.py`(신규)
- [ ] 작업 5.9: '제안 받기', 남은 한도와 최대 비용, 상태 widget, 답하기 칸. 파일: `views/import_session_views.xml`

#### REFACTOR
- [ ] 제안 출처(`saved`, `odoo_match`, `agent`, `user`)의 순서를 순수 함수 1개로 모읍니다.

#### 품질 게이트
- [ ] 새 시험, 1~4단계 시험, `agentic_smb_rules` 시험 통과, ruff 0건
- [ ] Clean Architecture: 계약 파일이 Odoo와 LangChain을 import하지 않음, 규칙은 규칙 층 서비스로만 만듦
- [ ] 보안: 확정 권한 없는 답은 확정되지 않음, 엑셀 칸의 지시문이 들어간 제안은 형태 검사에서 거절

### 6단계: 전체 행 시험, 스키마 만들기, 가져오기
**목표**: 시험이 128행 전체를 검사하고, 사업장 관리 권한자가 새 항목을 만들며, 가져오기가 묶음과 줄을 남깁니다. (28시간)
**상태**: 대기

#### RED
- [ ] 시험 6.1(먼저): 관리자가 아닌 사업장 관리 사용자가 거래처에 `x_` 문자, 선택, many2one 항목을 만들고, 새 `x_` 모델을 접근 행(기본 사용 `r`, 사업장 관리 `crud`), 목록과 검색 화면과 함께 만들며, 양식 `//notebook` 안 '우리 회사 항목' 탭과 목록 열을 더함. 메타 기록에 모듈 xml id가 없고 모두 `smb.data.schema.change`에 남음. 이름 충돌, 허용되지 않은 형식, 기본 사용 권한자, 시험 중 요청은 거절. 파일: `test_schema_service.py`(신규)
- [ ] 시험 6.2(먼저): 오류 30개와 빈 행 3개가 있는 128행 파일의 시험이 오류 30개를 모두 원래 행 번호와 함께 보여 줌. `load()`를 멈춘 행 다음부터 2번 이상 다시 호출하고(호출 수 확인), 거래처가 1건도 남지 않음. 파일 안 기준값 중복을 알려 줌. 아직 없는 항목의 열은 형식 규칙으로만 검사하고 `load()`에서 뺌. 시험 중 스키마가 생기지 않음. 파일: `test_trial_rows.py`(신규)
- [ ] 시험 6.3: 가져오기가 값 연결용 새 기록(공급자의 담당자 '박과장', 결제 조건)을 먼저 만들어 줄에 남기고, 뺀 행을 제외하고, `load()`를 사용자 권한으로 1번 호출하고, 묶음과 줄을 같은 트랜잭션에 씀. 기준 항목(`vat`, `ref`, `default_code`)으로 만든 기록과 고친 기록을 나누고, 고친 기록은 쓴 항목의 이전 값만 저장. '형식 기억'이 revision n+1을 만듦. `load()`가 실패하면 묶음이 없음. 같은 요청 키는 같은 묶음. 파일: `test_import_batch.py`(신규)
- [ ] 시험 6.4: '오류 행' 탭, '고치지 않은 오류 행은 빼고 가져오기', 오류 행 엑셀 내려받기(행 번호, 열, 값, 문제). 다른 사용자의 세션 파일은 내려받을 수 없음. 파일: `test_views.py`, `test_export_http.py`(신규)
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 6.5: 다시 호출할 시작 행과 결과 합치기. 파일: `data_format_rules.py`
- [ ] 작업 6.6: `_trial`, `_import`. 파일: `models/import_session.py`
- [ ] 작업 6.7: 스키마 서비스와 기록. 파일: `models/schema_service.py`, `models/schema_change.py`(신규)
- [ ] 작업 6.8: 묶음과 줄. 파일: `models/import_batch.py`(신규)
- [ ] 작업 6.9: 오류 행 탭, '새 항목 만들기'와 '가져오기' 버튼, 내려받기. 파일: `views/import_session_views.xml`, `controllers/export.py`(신규)

#### REFACTOR
- [ ] 메타 기록을 만드는 코드가 `schema_service.py` 1곳에만 있는지 소스 검사 시험으로 고정합니다.

#### 품질 게이트
- [ ] 새 모듈 전체와 기존 모듈 시험 통과, ruff 0건
- [ ] Clean Architecture: 버튼과 controller가 서비스 함수만 호출, `sudo`는 역할 검사 뒤의 메타 기록 쓰기에만 씀(소스 검사)
- [ ] 보안: 기본 사용 권한자의 스키마 요청, 다른 사업장, 대상 권한 없는 가져오기 거절

### 7단계: 되돌리기, 나중에 고치기, 화면 확인, 템플릿, 실제 모델 e2e
**목표**: 되돌리기가 화면 안내와 같은 결과를 내고, 형식을 나중에 고칠 수 있으며, 실제 환경에서 완료 기준을 확인합니다. (28시간)
**상태**: 대기

#### RED
- [ ] 시험 7.1(먼저): 되돌리기의 참조 확인. 발주에 쓰인 새 거래처는 보관, 쓰이지 않은 새 거래처는 지움. 초안 재고 이동이 있는 새 상품은 보관하고 이동은 남음. POS 대응, 규칙 대응, 공급자 후보, 사용자, 다른 묶음이 가리키는 기록은 보관. 그사이 다른 사람이 바꾼 값은 덮어쓰지 않고 목록으로 남김. 새 항목은 화면 정의만 끔. 미리보기의 수와 결과의 수가 같음. 두 번째 되돌리기는 첫 결과. 가져온 사람, 사업장 관리, R13은 허용, 다른 기본 사용 권한자와 다른 사업장은 거절. 파일: `test_undo.py`(신규), `dev/smb_os/test_data_format_rules.py`(`undo_plan`)
- [ ] 시험 7.2: 표시 이름 변경(`smb.display.term`과 항목 이름)이 revision과 함께 남음. 선택 값 추가와 숨김, 항목 숨김. 형식 변경 3단계에서 미리보기가 변환하지 못한 값을 보여 주고 확정하면 새 항목, 변환 복사, 이전 항목 숨김이 차례로 됨. 기본 사용 권한자의 스키마 변경 거절. 같은 열 순서로 내보내기. 파일: `test_format_edit.py`(신규)
- [ ] 시험 7.3: 묶음 양식의 상태 단계(시험, 가져옴, 되돌림), 실제 기록을 여는 통계 버튼, 되돌리면 생기는 일 안내, 확인 대화 상자가 있는 '되돌리기'(버튼 이름은 속성으로 적음, E43). 파일: `test_views.py`
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 7.4: `undo_plan`. 파일: `data_format_rules.py`
- [ ] 작업 7.5: `_undo_preview`, `_undo`. 파일: `models/import_batch.py`
- [ ] 작업 7.6: 고치기 서비스, 확인 마법사, 내보내기, 묶음 화면. 파일: `models/data_format.py`, `models/format_edit_wizard.py`(신규), `views/import_batch_views.xml`(신규), `views/data_format_views.xml`
- [ ] 작업 7.7: P8b의 `smb.config.item`이 있으면 자료 형식 종류와 검사 함수 등록

#### REFACTOR
- [ ] 되돌리기의 참조 목록을 모듈이 등록하는 구조로 바꿀지 판단하고, 바꾸면 시험도 고칩니다.

#### 마무리 확인
- [ ] 작업 7.8: 실제 브라우저 확인. 관리자가 아닌 사업장 관리 계정과 기본 사용 계정으로 시안 1~3과 형식 고치기 화면을 PC 폭과 375px 폭에서 확인하고, 예시 엑셀을 공급사 명령 없이 가져오고 되돌리며, 두 번째 파일의 고를 열 0개를 확인함. Browser 창이 숨겨져 화면이 비면 web client RPC로 대신 확인하고 그 사실을 적음.
- [ ] 작업 7.9: 실제 모델 e2e(실행 전 사용자 확인). gateway, build service, 시험 고객 1곳으로 서로 다른 파일 모양 3개의 대응 제안 3번과 값 해석 1번. 최대 4호출, 최대 6,000 micro USD. 같은 모양의 두 번째 파일은 호출 0번. 호출 수, 실제 비용, 대기 시간, 사람이 고친 열 수를 기록. 파일: `docs/implementation/b2b-custom-package/reinforce-p4/e2e_data_format.py`(신규)
- [ ] 작업 7.10: 템플릿 4개 갱신(임시 control DB와 `saas.infrastructure.cli --control-database <임시 DB> upgrade-cell --module base`), 기존 고객에게 `issue-build-token`과 새 service 역할 `build_worker`의 키 발급(패키지 변경의 새 역할 키 발급 경로, `change_package.py:71,145`), Windows와 Docker 전체 회귀, 런타임 또는 `dev/smb_os`와 `saas/` 전체 시험.
- [ ] 작업 7.11: gateway와 원장이 바뀌었으므로 운영 e2e를 다시 실행(실행 전 사용자 확인): `stage8/e2e_replenishment.py`(지난 기록 12호출, 1,824 micro USD), `stage2/e2e_delivered_workflow.py`(실제 run 2번). 추적되는 결과 JSON은 `git checkout --`으로 되돌림.

#### 품질 게이트
- [ ] 전체 회귀 통과(Windows와 Docker 같은 수), 런타임 또는 `dev/smb_os`, `saas/` 통과, ruff 0건
- [ ] Clean Architecture: 순수 파일이 Odoo, LangChain, HTTP를 import하지 않음, 버튼과 controller가 서비스 함수만 호출, saas 구조 시험 통과
- [ ] 보안: 되돌리기와 고치기의 권한 거절 시험
- [ ] 실제 브라우저의 PC 폭과 375px 폭 확인, 템플릿 갱신 뒤 새 고객 환경에서 메뉴가 열림
- [ ] 1.4절의 성공 기준을 모두 확인함

## 7. 위험 평가

| 위험 | 확률 | 영향 | 대응 |
|---|---|---|---|
| `x_` 항목이 업그레이드나 복원에서 없어짐(설계 8절) | 낮음 | 높음 | P0 결과를 먼저 반영하고(4.2절), 통과하지 못하면 스키마 단계를 시작하지 않습니다. |
| 관리자가 아닌 사용자의 메타 기록 만들기가 추정과 다름 | 중간 | 높음 | 4단계 탐색 시험으로 먼저 확인하고 6단계를 그 결과에 맞춥니다. |
| `base_import` 내부 함수가 Odoo 갱신에서 바뀜(설계 8절) | 중간 | 중간 | 어댑터 1곳에서만 호출하고 업그레이드 때마다 어댑터 시험을 실행합니다. |
| 시험이 오류 상한 때문에 행을 빠뜨림 | 높음(대응 전) | 중간 | 멈춘 행 다음부터 다시 호출하고, 호출 수와 오류 수를 시험으로 고정합니다. |
| 되돌리기가 연쇄 삭제로 다른 자료를 지움 | 중간 | 높음 | 참조를 먼저 확인하고 쓰인 기록은 보관합니다. 연쇄 삭제 모델을 시험에 넣습니다. |
| 스키마는 만들었는데 가져오기가 실패함 | 중간 | 낮음 | 만든 항목은 기록에 남고 숨길 수 있으며, 세션에서 다시 시도할 수 있습니다. |
| 제작 비용이 운영을 멈춤(설계 8절) | 중간(대응 전) | 높음 | 용도별 한도와 제작 토큰(E38). 시험 1.1과 7단계 운영 e2e로 확인합니다. |
| 기존 control DB의 표 변경 실패 | 낮음 | 높음 | `ADD COLUMN IF NOT EXISTS`와 기본값으로 기존 행을 유지하고, 변경 전 control DB를 백업합니다. |
| 엑셀 칸에 섞인 지시문(설계 8절) | 중간 | 중간 | 모델은 제안만 하고 서버가 닫힌 양식으로 검사하며, 가져오기는 사람이 확정합니다. 근거는 자료로 표시하고 길이를 자릅니다. |
| 남은 한도 사본이 오래됨 | 중간 | 낮음 | 15분 기준으로 '확인 전'을 표시하고, gateway 거절은 비용 없는 `refused`입니다. |
| 상태 widget이 Owl 3 alpha에서 다르게 동작함 | 낮음 | 낮음 | hoot와 실제 브라우저로 확인하고, 문제가 있으면 '다시 읽기' 버튼으로 바꿉니다. |
| 한국어 머리글의 유사 일치가 약함 | 높음 | 낮음 | 저장된 형식과 Agent 제안이 대부분을 맡고, Odoo 일치는 거리 0일 때만 자동 일치입니다. |
| 업그레이드 시간 증가(설계 8절) | 중간 | 낮음 | 화면과 표 변경을 묶어 템플릿 갱신을 7단계에서 1번만 합니다. |
| 직원 계정에 거래처·상품 만들기 권한이 없음 | 중간 | 중간 | 시험 전에 없는 권한을 알려 주고, P2의 역할 템플릿을 4.2절에서 확인합니다. |

## 8. 롤백 전략

| 단계 | 되돌릴 파일 | 자료와 템플릿 |
|---|---|---|
| 1단계 | 1단계 GREEN의 saas 파일과 시험 | 더한 열은 기본값이 있어 이전 코드가 무시합니다. 발급한 제작 토큰은 비밀 저장소에서 지우고 `build_token_hash`를 비웁니다. 변경 전 control DB 백업으로 복원할 수 있습니다. |
| 2단계 | `custom_addons/agentic_smb`의 `build_request_contract.py`, `models/build_request.py`, `controllers/build.py`, `pack_runtime.py` 변경, `security/`, 새 화면과 widget, `__manifest__.py`, `saas/config/service_roles.json` | `smb_os_test`에서 `-u agentic_smb`로 표를 정리합니다. 개발 DB에는 적용하지 않습니다. |
| 3단계 | `<runtime>/build_worker.py`, `build_service.py`, `model_errors.py`, `pack_worker.py` 변경, `saas/application/build_assignments.py` | build service를 멈추면 요청은 `queued`로 남다가 만료됩니다. |
| 4~6단계 | `custom_addons/agentic_smb_data_format/` 전체, `Start-Local.ps1`, `run_tests.py`, `saas/config/bundles.json` | 시험 DB에서 모듈을 지웁니다. 실행 중 만든 `x_` 항목은 모듈을 지워도 남으므로 시험은 `smb_os_test`에서만 합니다. |
| 7단계 | `import_batch.py`, `data_format.py`, `format_edit_wizard.py`, 화면 파일, e2e 파일 | 템플릿 갱신 전 백업(`.local/smb-os/backups/templates/<시각>/`)으로 복원합니다. 운영 e2e가 덮어쓴 추적 결과 JSON은 `git checkout --`으로 되돌립니다. |

## 9. 진행 현황

- 1~6단계 로컬 검증 완료. 제작 한도 분리, worker 요청과 제안, 엑셀 형식 기억, 전체 행 시험과 가져오기를 확인했습니다.
- 7단계 로컬 검증 완료. 템플릿 갱신, 운영 업무 2건, PC·휴대폰 화면, 형식 편집과 Windows 전체 회귀를 확인했습니다.

## 10. 메모와 배운 점

2026-11-21 로컬 Linux Docker에서 Odoo 점검 1,078개가 통과했습니다. 템플릿 4개를 갱신하는 데 854초가 걸렸습니다. 결정론 시험에서 XLSX 파일을 읽고 전체 행을 시험한 뒤 실제로 가져왔습니다. 가져온 값을 되돌리는 경로도 확인했습니다.

가상 사업장에서 열 연결 3건과 표현 해석 1건을 실제 모델로 실행했습니다. 모델 입출력과 Odoo 수신 이벤트 56개를 저장 기록과 대조했습니다. 새 문자 항목 제안, 새 긴 글 항목 제안, 건너뛰기 제안, 말일 해석이 저장됐습니다. 건너뛰기는 사용자가 제안을 적용해야 반영됩니다. 동일한 형식을 다시 가져올 때는 저장된 형식을 사용했고 모델 호출은 0회였습니다. 제작 모델 호출 4회, 사용량 370 마이크로달러입니다. 첫 탐색에서 이미 연결한 이름 항목을 모델이 다시 제안해 요청에 주는 항목 목록과 저장 검사에서 중복을 차단했습니다.

템플릿 갱신 뒤 재고 보충과 일 매출 마감 점검은 각각 38개 통과했습니다. 재고 보충은 발주 초안 4개·3개·3개와 입고 뒤 자유 재고 12개를 확인했고, 일 매출 마감은 POS 완료 합계 11,800원과 판매 주문 9,800원의 차이 2,000원을 찾아 기록했습니다. 두 실행에서 모델 호출 14회, 사용량 1,741 마이크로달러를 기록했습니다. 기준선 파일은 보존했습니다. 상세 기록은 `.local/smb-os/p4-release-20261121/`의 `format-e2e-verified.json`, `e2e-stage8.json`, `e2e-stage2.json`과 각 `*-traces` 폴더에 있습니다.

Chromium에서 1,380px와 375px 폭으로 가져오기 화면을 열고 제안 상태에서 ‘제안 준비’ 표시를 확인했습니다. 설치본의 Owl 버전에 맞춰 상태 표시와 템플릿 참조를 고쳤습니다. 별도 가상 자료로 문자 값 17과 42를 숫자 항목에 복사했습니다. 개정 2를 다시 열었을 때 새 항목이 연결됐고, 이전 항목의 값도 보존됐습니다. `format-browser.log`와 `format-edit-verified.json`에 기록했습니다.

Windows에서 P4 코드로 모듈 7개를 갱신한 뒤 점검 1,076개가 통과했습니다. 기준인 P3 Windows 1,075개를 넘겼습니다. 결과는 `native-full-update.log`에 있습니다.

## 11. 미확인 항목

- `x_` 항목과 모델이 업그레이드, 템플릿 복제, 백업과 복원에서 유지되는지(P0, 설계 11절).
- 관리자가 아닌 사용자의 요청에서 `ir.model`을 `sudo`로 만들 때 실제로 권한 오류가 나는지(4단계 탐색 시험, 설계 11절).
- 별도 요청에서 만든 항목이 셀의 다른 Odoo worker process에 바로 보이는지(q3 2.5절의 추론).
- `base_import`가 빈 행을 빼는 규칙과 어댑터가 다시 읽은 행 수가 언제나 같은지, `load()`의 메시지로 멈춘 행을 정확히 알 수 있는지(여러 줄 기록의 `rows` 포함).
- `langchain_openai`가 올리는 `openai.RateLimitError`에서 `insufficient_quota` 코드를 읽을 수 있는지.
- 상태 단계, 통계 버튼, 확인 대화 상자, 편집 가능 목록이 375px 폭에서 깨지지 않는지(설계 11절).
- Odoo 모듈 시험의 커버리지 측정 명령(이 저장소에서 쓴 기록을 찾지 못함).
- P0~P3의 실제 결과(4.2절).

## 12. 설계 문서와 다른 점

1. **공통 요청 기록(5.13절 2번).** 설계는 '자연어 변경 요청을 넓혀'라고 적었지만, 그 모델은 Agent 정의와 시작 초안이 필수이고(`authoring.py:25-27`) 사업장 관리 권한으로만 만듭니다(`authoring.py:51`). 반면 5.5절 권한은 기본 사용 권한자의 대응 제안을 허용합니다. 따라서 코어에 새 모델 `smb.build.request`를 만듭니다. 설계 문장을 '자연어 변경 요청과 같은 구조의 공통 요청 기록을 새로 두고'로 고치는 것을 제안합니다.
2. **화면 JS(5.5절 화면 표와 E37).** 5.5절 표는 시안 1~3의 JS를 '없음'으로 적었지만, E37의 1.5초 상태 읽기는 표준 양식으로 할 수 없습니다. 따라서 field widget 1개와 hoot 시험을 둡니다.
3. **'별도 트랜잭션'(5.5절 3번 5).** 스키마 만들기를 버튼의 별도 요청으로 하고, 가져오기를 다음 요청으로 합니다. registry가 process 안에서 공유되므로 같은 요청 안에서 cursor를 새로 열어 commit하는 방식은 쓰지 않습니다(판단).
4. **'거절됨'의 적용 범위(5.13절 6번, E38).** 설계는 대상 기록을 적지 않았습니다. 이 계획은 새 제작 호출과 `smb.pack.call`에만 적용하고, `smb.inference.call` 계열의 적용 시점은 사용자와 정해야 합니다.
5. **결제 조건의 값 대응(5.4절 3번, 5.5절 2번).** 규칙 층의 대응 대상은 상품, 거래처, 단위이므로, 결제 조건은 `intake.word` 해석과 이 모듈의 '값 연결용 새 기록'으로 처리합니다(판단).
6. **요금제 한도와 패키지 고객(5.13절 5번).** 패키지 고객의 요금제 이름은 `package`이므로(`saas/domain/plan.py:19`), `plans.json`의 포함 한도는 요금제 고객에게만 적용되고, 패키지 고객은 패키지 `limits` 또는 기본값을 씁니다. 설계 문장에 이 구분을 적는 것을 제안합니다.
7. **실제 모델 e2e(7절).** 7절의 '대응 제안 3번'에 값 해석 1번을 더해 최대 4호출, 최대 6,000 micro USD로 둡니다.
8. **한국어 머리글의 항목 이름(5.5절 3번 5).** 한국어 머리글로는 ASCII 이름을 만들 수 없으므로, 사용자가 정한 ASCII 이름을 쓰고 없으면 `x_smb_f<형식>_c<위치>`를 씁니다(판단).
9. **공통 지침의 Windows 회귀 명령.** `Start-Local.ps1 -Modules`의 `ValidateSet`은 3개 모듈 조합을 받지 않습니다(`Start-Local.ps1:5`). 이 계획은 4단계에서 조합을 더하거나 5절의 `odoo-bin` 직접 명령을 씁니다.
