# 8단계 사실 조사 Q3: POS 판매 반영에서 재고 감시와 재고 보충까지의 경로

조사일 2026-11-17. 코드와 문서를 읽기만 했고 서버, 시험, 스크립트는 실행하지 않았습니다. `.local\`, `toss.env`, `raw\`는 읽지 않았습니다.
표기: [확인] 파일을 읽어 확인, [추정] 코드나 Odoo 기본 동작에서 추론, [미확인] 읽지 않았거나 실행하지 않아 모름.
약칭: POS = `custom_addons/agentic_smb_pos_sales/models/pos_sales.py`, 규칙 = 같은 모듈의 `pos_sales_rules.py`, 감시 = `custom_addons/agentic_smb_replenishment/models/monitor.py`, 보충 = 같은 폴더의 `replenishment.py`.

## 절 목록
1. POS 판매 반영이 만드는 문서와 재고 감소 시점
2. 재고 감시의 대상과 발동 조건, 가상 환경 의존 여부
3. 두 모듈 사이에서 끊긴 곳
4. 전체 실행 확인에 필요한 것
5. 끊긴 곳 목록, 확인하지 못한 것, 사용자 결정 항목

## 1. POS 판매 반영이 만드는 문서와 재고 감소 시점
흐름은 주문 수집(`_ingest_orders`, POS:251), 준비 상태 계산(`rules.readiness`, 규칙:227), 반영(`smb.pos.sales.order._project`, POS:678) 순서입니다.

| 단계 | 만드는 것과 상태 | 근거 |
|---|---|---|
| 판매 주문 | `sale.order` 1건을 만들고 바로 `action_confirm()`합니다. 상태가 `sale`이 아니면 반영을 취소합니다 | POS:711-719 |
| 출고 (기본, `immediate`) | 확정으로 생긴 출고 `stock.picking`의 `move.quantity`를 채우고 `picked=True`, `button_validate()`를 실행합니다. 전부 `done`이 아니면 취소합니다 | POS:720-727, 기본값 POS:91 |
| 출고 (`deferred`) | 출고를 끝내지 않고 대기 상태로 둡니다. 이미 `done`이나 `cancel`이면 취소합니다 | POS:728-730 |
| 기록 | 주문당 `smb.pos.sales.receipt` 1건(판매 주문, 출고 이름, 정책) | POS:732-739, POS:805 |
| 송장과 회계 | 만들지 않습니다. 취소나 환불에 따른 재고 복원도 없습니다 | POS:1-8, 규칙:288 |

재고가 줄어드는 시점 [확인]:
- 판매 주문 확정이 아니라 출고 완료 시점입니다. `stock.move.line`이 `done`이 될 때 `_update_available_quantity(..., -quantity)`가 실행되고, 이 호출은 `product.is_storable`일 때만 있습니다(`addons/stock/models/stock_move_line.py:414-418`).
- 시험 코드는 즉시 출고 뒤 재고가 10에서 8과 9로, 출고 대기에서는 10과 10으로 남는다고 단언합니다(`agentic_smb_pos_sales/tests/test_fulfilment.py:49,58`). 기록 `18-pos-sales-projection.md:104`에는 전체 실행에서 10에서 8, 9, 9로 줄었다고 적혀 있습니다. 둘 다 이번에 다시 실행하지 않았습니다.
- 출고 대기에서는 확정 때 예약이 잡혀 `free_qty`(사용 가능)만 줄어들 수 있습니다 [추정]. 근거는 출고 유형의 예약 방식 기본값 `at_confirm`(`addons/stock/models/stock_picking_type.py:98-100`)과 `free_qty = 현재고 - 예약`(`addons/stock/models/product.py:262`)입니다.

창고와 위치를 고르는 규칙 [확인]:
- 회사: 연결이 속한 매장의 회사입니다. `_make`가 `store.company_id`를 넣습니다(`agentic_smb/models/control_record.py:147-151`). 매장의 회사는 바꿀 수 없습니다(`agentic_smb/models/smb_store.py:58-59`).
- 창고: 그 회사의 `stock.warehouse` 중 첫 번째입니다(POS:694). 정렬은 `sequence,id`(`addons/stock/models/stock_warehouse.py:26`)입니다. 지정하는 설정이 없고, 창고가 없으면 `warehouse_required`(POS:695-696), 통화가 KRW가 아니면 `currency_not_supported`(POS:692-693)입니다.
- 위치: 코드가 정하지 않고 판매 주문의 `warehouse_id`만 넘깁니다(POS:713). 원천 위치는 Odoo 출고 유형 기본값(보통 창고 재고 위치)입니다 [추정]. 출고가 2단계나 3단계인 창고는 읽지 않았습니다 [미확인].

상품을 대응시키는 규칙 [확인]:
- 키는 (연결, 공급자 상품 코드 `item_code`)이고 값은 `product.product`입니다(POS:617-632). 연결당 코드 하나에 적용 중인 대응은 1건입니다(POS:632). 변경하면 차수가 오르고 이전 대응은 보존됩니다(POS:357-365).
- 매장 관리자가 직접 정합니다(POS:341). 코드 없는 줄(`code_missing`)과 대응 없는 코드(`mapping_required`)가 있는 주문은 반영하지 않습니다(규칙:246-249).
- 대응 가능한 상품은 활성, `sale_ok`, `type == 'consu'`, 상품 회사가 비었거나 연결 회사와 같은 것입니다(POS:350-352). `is_storable` 검사는 없습니다. `agentic_smb_pos_sales`에서 `is_storable`은 시험 상품 생성(`tests/common.py:106`, `tests/test_projection.py:46`)에만 나옵니다.

## 2. 재고 감시의 대상과 발동 조건
구성 [확인]:
- 감시 줄(`smb.replenishment.monitor.line`) 1개는 가상 환경 1개를 가리킵니다(감시:385, `UNIQUE(environment_id)` 감시:401). 환경은 창고, 상품, 공급자, 소유자, 단가를 묶은 기록이고 `(warehouse_id, product_id)`가 유일합니다(보충:30-44).
- 한 감시의 환경은 모두 같은 매장과 같은 회사여야 하고(감시:229-231), 실행 계정은 그 매장의 구성원이어야 합니다(감시:232). 감시 확인 주기는 1초에서 300초입니다(감시:196).
- 환경을 만드는 운영 화면, 컨트롤러, 마법사는 없습니다. 감시 화면은 `no_create`로 기존 환경만 고릅니다(`views/monitor_views.xml:24`). `_make`로 만드는 곳은 개발 스크립트(`dev/smb_os/prepare_monitor.py:78` 등)와 시험뿐입니다.

보는 재고 [확인]: `_product_row`(감시:419-428)가 환경 상품을 `with_company(줄 회사)`, `warehouse_id=환경 창고` 컨텍스트로 두고 `qty_available`, `free_qty`, `incoming_qty`를 읽습니다. 이 컨텍스트는 그 창고의 `view_location_id` 아래 모든 위치를 합산합니다(`addons/stock/models/product.py:344-372`).

발동 조건 (`_scan`, 감시:283-355) [확인]. 감시가 켜져 있고(`enabled`) 소유자가 유효하며 `next_scan_at`이 지난 경우에 줄마다 첫 번째로 맞는 상태가 정해집니다.
1. 실행 중이면 `recovering`, 모델 사용량 미정산이면 `usage_unresolved`, 기존 업무가 `active/waiting/failed/cancelled`이면 그 상태.
2. `free >= reorder_point`이면 `healthy`(감시:315). 같은 환경에 다른 활성 업무가 있으면 `external_task`, 예정 입고가 있으면 `external_incoming`, 누적 업무 수가 상한이면 `limit_reached`.
3. 포트폴리오 판단이 켜져 있으면 `awaiting_portfolio`, 공동 예산이 부족하면 `shared_budget_blocked`.
4. 나머지는 새 보충 업무 `smb.replenishment.task._new`를 만들고 `active`로 둡니다(감시:331-347). 목표는 줄의 `target_qty`, 허용액은 `budget_minor`, 기한은 지금부터 2시간입니다(감시:335).
5. `_new`는 도구 묶음 `inventory.replenishment`가 켜져 있어야 하고(보충:122), 환경 소유자가 감시 소유자여야 하며(보충:127), 예정 입고가 0이어야 합니다(보충:139-140).

알림은 감시 이벤트(`replenishment.monitor_scan`, `monitor_task_discovered`, 감시:344-352)로 남습니다. 점주에게 가는 별도 경보는 이 파일에서 찾지 못했습니다.

발주로 이어지는 부분 [확인]: 감시 워커가 업무마다 Agent 실행을 시작하고, Agent가 판단하면 서버가 `_create_purchase`로 `purchase.order`를 만들고 곧바로 `button_confirm()`합니다(보충:295-319). 초안으로 멈추지 않고 확정되며 점주 승인 단계가 없습니다. 8단계 작업 2의 대상입니다.

가상 환경 의존 [확인]: 의존합니다. 줄에 환경이 필수이고(감시:385) 스캔마다 `environment._validate()`를 부릅니다(감시:421). `_validate`는 아래 중 하나라도 어기면 `dedicated_virtual_environment_required`를 냅니다(보충:52-57).
- 회사가 `base.main_company`가 아님, 창고, 상품, 공급자의 회사가 환경 회사와 같음, 공급자에 이메일 없음
- 상품 `is_storable`, 추적 없음, 단위 `uom.product_uom_unit`, 분류 평가 방식 `periodic`
- 창고 입고 1단계, 입고 유형 `create_backorder == 'always'`, 회사 통화 KRW, 환경 `mode == 'virtual_erp'`

## 3. 두 모듈 사이에서 끊긴 곳
| 번호 | 끊긴 곳 | 근거 |
|---|---|---|
| C1 | 두 모듈은 서로 의존하지 않고, 서로의 모델이나 이름을 코드, 뷰, 접근 파일에서 찾지 못했습니다. 만나는 곳은 Odoo 재고(같은 `product.product`, 같은 창고 위치, 같은 회사)뿐입니다. [확인] | 두 `__manifest__.py`의 `depends`, 검색 |
| C2 | 회사 보장이 없습니다. POS는 연결 매장의 회사를, 감시는 환경 매장의 회사를 씁니다. 연결과 환경이 같은 매장이라는 검사가 어디에도 없습니다. 감시 생성은 환경끼리만 비교합니다. [확인] | POS:691, 감시:229-231 |
| C3 | 감시는 `base.main_company`를 거절합니다. 고객 DB는 회사가 1개이고 그것이 main company로 보입니다(국가 설정 오류문이 'main company', 대상이 `res_company.id = 1`, 패키지 e2e 기록은 창고 1개). POS 반영은 이 회사에서 되지만 환경 검증이 막습니다. 개발 확인 스크립트도 `company_id != 1`을 전제합니다. 고객 DB에 회사를 추가하는 절차는 `saas/` 안에서 찾지 못했습니다. [코드 확인, 고객 DB의 실제 구성은 추정] | 보충:52, `saas/infrastructure/postgres_admin.py:42-51`, `b2b-custom-package/01-package-model.md:125`, `dev/smb_os/verify_monitor.py:26` |
| C4 | 창고 보장이 없습니다. POS는 회사의 첫 창고, 환경은 명시한 창고입니다. 창고가 2개 이상이면 출고가 환경 창고 밖에서 일어날 수 있습니다. 현재 고객 DB는 `step_warehouse`가 창고 없는 회사에만 만들어 1개입니다. [확인: 코드, 영향은 추정] | POS:694, 보충:37, `saas/infrastructure/odoo_scripts/run_setup.py:19-28` |
| C5 | 같은 상품 대응을 쓰지 않습니다. POS는 (연결, 코드)에서 상품으로, 환경은 (창고, 상품)입니다. POS 대응 때 그 상품에 환경이 있는지 보지 않고, 환경을 만들 때 POS 대응을 보지 않습니다. 환경 없는 상품은 감시되지 않습니다. [확인] | POS:339-370, 보충:44 |
| C6 | 상품 조건이 서로 다릅니다. 대응은 `company_id`가 빈 상품도 받지만(POS:351) 환경은 `product.company_id == 환경 회사`를 요구합니다(보충:52). POS 시험과 e2e 상품은 모두 `company_id: False`입니다. 또 대응은 `is_storable`을 보지 않는데, 비저장 상품은 출고해도 재고 수량이 변하지 않습니다. [확인] | `tests/common.py:106`, `pos-sales/shell_setup.py:39`, `pos-sales/shell_e2e.py:62`, `stock_move_line.py:416` |
| C7 | 출고 대기 정책에서는 현재고가 그대로이고 사용 가능 재고만 줄 수 있습니다. 감시는 `free`로 판단합니다. 정책이 감시의 해석을 바꿉니다. [추정] | 감시:315, 보충:375 |
| C8 | 초과 판매 처리가 없습니다. POS 출고는 재고 충분 여부를 보지 않습니다(POS:720-727). 음수 재고가 생기면 `whole()`이 `integer_stock_required`를 냅니다(보충:24-27). `_scan`은 줄마다 `_product_row()`를 보호 없이 부르고(감시:296) `@atomic`이 예외를 그대로 올리므로 그 감시의 스캔 전체가 되돌려져 모든 상품이 멈춥니다. 음수 재고가 실제로 생기는지는 실행하지 않았습니다. [코드 확인, 효과 추정] | 감시:283-296, `control_record.py:90-102` |
| C9 | 공급자 주문이 반영 뒤 취소돼도 재고를 되돌리지 않고 '변경 확인 필요'로만 표시합니다. 감시는 줄어든 재고를 기준으로 보충할 수 있습니다. 문서에 적힌 제한입니다. [확인] | POS:668-675, `18-pos-sales-projection.md:23,53` |
| C10 | 시점과 실행 주체가 따로입니다. POS 반영은 수집 워커가 `_project_ready`를 부를 때, 감시는 감시 워커가 `scan`을 부를 때 일어납니다. 계정도 `operations_worker`(POS:73)와 `replenishment_worker`(`saas/config/service_roles.json:7`)로 다릅니다. 고객 패키지에는 두 묶음이 모두 있어야 합니다. [확인] | `dev/smb_os/sync_pos_sales.py`, `monitor_worker.py:run_monitor`, `saas/config/bundles.json` |
| C11 | 환경과 감시를 만드는 경로가 운영에 없습니다. 묶음 `inventory.replenishment`에는 `setup`과 `checks`가 없고 인수 점검 항목도 없습니다. [확인] | `saas/config/bundles.json`, `b2b-custom-package/03-acceptance-and-delivery.md:250` |

## 4. 전체 실행 확인에 필요한 것
이미 있는 것 (이번에 모두 실행하지 않았습니다):
- POS 단위 시험: `agentic_smb_pos_sales/tests/test_projection.py`, `test_fulfilment.py`, `test_reconcile.py`. 재고 수량 단언은 `test_fulfilment.py`에 있습니다.
- POS 전체 실행: `docs/implementation/agentic-smb-os/pos-sales/e2e_pos_sales.py`와 `shell_setup.py`, `shell_e2e.py`, `check.py`. 기록에는 재고 10에서 8, 9, 9가 나옵니다. 필요 조건은 로컬 PostgreSQL 54329, `smb_os_test`, 포트 8071, 실제 모델 키 파일입니다(`18-pos-sales-projection.md:160`).
- 감시 시험: `agentic_smb_replenishment/tests/test_monitor.py`, `test_monitor_concurrency.py`. 재고 변화는 모두 재고 조정이고(`tests/common.py:66-71`, `test_monitor.py:35-41`) Agent 실행은 `execution_kind='stub'`입니다(`test_monitor.py:280`).
- 감시 전체 실행: `dev/smb_os/prepare_monitor.py`(setup, stock, arrival), `monitor_worker.py`, `Monitor-Local.ps1`, `verify_monitor.py`. `stock` 동작도 재고 조정입니다(`prepare_monitor.py:104-116`). 기록의 소비도 '소비로 가정한 재고 조정'입니다(`11-continuous-inventory.md:159,175`).
- 패키지 전체 실행 `b2b-custom-package/stage1/e2e_package.py`는 두 묶음 설치, 서비스 계정, 도구 묶음 켜짐만 봅니다. 환경과 감시 생성은 없습니다.
- POS 반영 뒤 감시 스캔을 부르는 파일은 `docs/implementation/b2b-custom-package/`, `dev/smb_os/`, 두 모듈의 `tests/`에서 찾지 못했습니다. 두 모듈을 함께 설치한 시험도 없습니다.

부족한 준비물:
1. 한 회사의 전제: 메인이 아닌 회사(현재 `_validate` 유지 시), KRW, 창고 1개, 입고 1단계, 입고 유형 `create_backorder='always'`, 분류 평가 `periodic`.
2. 두 쪽이 함께 쓰는 상품: 저장 가능 `consu`, `company_id`가 그 회사, 단위 개, 추적 없음. 창고 재고 위치에 재고 조정으로 초기 재고를 넣습니다.
3. 같은 매장의 계정: 소유자(`group_replenishment_manager`는 `group_smb_manager`를 포함, `security/groups.xml:5`), POS 수집 계정(`operations_worker`), 감시 실행 계정(`replenishment_worker`, 매장 구성원).
4. 환경과 감시를 만드는 스크립트: 공급자(이메일 없음), 환경(`_make`), 감시 등록과 `_enable`. `prepare_monitor.py:48-93`은 POS 연결이 없는 별도 회사를 만들므로 같은 회사에서 POS 연결과 함께 준비하는 새 스크립트가 필요합니다.
5. POS 쪽 준비: 연결(`mock_contract`), 카탈로그, 주문 스냅샷(`tests/common.py`의 `order()` 형식), `_map_product`로 코드를 위 상품에 대응. 판매 수량이 재고를 `reorder_point` 아래로 내리도록 숫자를 정합니다(예: 재고 10, 보충 시작 8, 판매 3).
6. 도구 묶음 `pos.sales`와 `inventory.replenishment`가 모두 켜져 있어야 합니다. `agentic_smb.tool_packs`가 빈 값이면 모두 켜집니다(`pos-sales/shell_e2e.py:37`).
7. 확인 범위 선택: (가) 한 Odoo 프로세스에서 `_project_ready`, `monitor._scan()`까지 호출해 감시 줄 상태가 `healthy`에서 `active`로 바뀌고 업무 1건이 생기는지 확인합니다(모델 불필요). (나) Agent 판단, 발주서 확정, 입고까지 확인합니다(실제 모델 키와 감시 워커 필요, `_start_run`은 `stub`도 허용 보충:228).
8. 관측할 값: 판매 전후 `qty_available`과 `free_qty`, 감시 줄의 `observed.state`, 업무 수, 발주서 수량(목표에서 사용 가능 재고를 뺀 값).

## 5. 끊긴 곳 목록, 확인하지 못한 것, 사용자 결정 항목
끊긴 곳 (중요도 순):
- 경로가 실행되지 않는 것: C3(main company 거절), C11(환경과 감시 생성 경로 없음), C6(상품 조건 불일치).
- 조건이 맞을 때만 어긋나는 것: C4(창고), C8(음수 재고), C7(출고 대기).
- 설계상 연결이 없는 것: C1, C2, C5, C9, C10.

확인하지 못한 것:
- 위의 모든 시험과 스크립트를 이번에 실행하지 않았습니다. 기록의 통과 수치는 문서에서 읽은 값입니다.
- 출고 2단계와 3단계 창고에서 재고 감소 위치와 감시 합산.
- 출고 대기에서 예약이 실제로 잡혀 `free_qty`만 줄어드는지.
- 초과 판매에서 음수 재고가 생기는지, 그때 감시 오류가 어떻게 보이는지.
- 운영 중인 고객 DB의 실제 회사 구성(패키지 e2e 기록과 설정 코드만 읽음).
- POS로 줄어든 재고에서 Agent가 실제로 발주하는지(기록의 소비는 모두 재고 조정).
- 점주 알림 경로가 따로 있는지(`monitor.py`에서 찾지 못했을 뿐, 다른 파일은 전수 확인하지 않음).

사용자가 정할 항목:
- D1. `base.main_company` 거절 조건을 유지하고 고객용 별도 회사를 만들지, 조건을 풀지.
- D2. 환경과 감시를 운영자 등록 명령으로 만들지, 점주 화면으로 만들지.
- D3. POS 상품 대응과 환경의 연결을 인수 점검 항목으로 검사할지, 생성 때 강제할지.
- D4. POS 반영의 창고를 환경 창고로 고정하는 설정을 둘지, 회사당 창고 1개를 전제하고 점검만 할지.
- D5. 출고 대기 정책의 연결에서 감시가 `free_qty`와 `qty_available` 중 무엇을 볼지.
- D6. 초과 판매 때 POS 반영을 거절할지, 감시가 음수를 0으로 보고 보충하게 할지.
- D7. 전체 실행 범위를 업무 생성까지로 할지, 실제 모델로 발주까지 할지(모델 비용 승인 포함).
- D8. 검증 환경을 별도 가상 회사로 할지, 고객 DB와 같은 회사 1개 구조로 할지(D1에 따라 달라집니다).
