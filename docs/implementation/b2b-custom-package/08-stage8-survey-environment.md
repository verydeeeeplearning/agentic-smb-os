# 8단계 질문 1: 재고 보충 기능의 전용 가상 환경 전용 조건

상태: 완료 (절 1~6)  기준일: 2026-11-17  코드 수정과 실행은 하지 않았습니다.

## 절 목록
1. 조사 범위와 표기
2. 조건 표: A 환경 검증, B 목표 생성, C 발주, D 입고, E 감시와 포트폴리오, F worker와 표시
3. 분류 요약
4. 시험 파일 위치
5. 사용자가 결정해야 할 항목
6. 확인하지 못한 내용

## 1. 조사 범위와 표기
읽은 파일: `10-virtual-replenishment.md`, `PLAN_b2b-custom-package.md` 8단계, 보충 모듈의 `models/replenishment.py`, `controllers/replenishment.py`, `models/supply.py`, `models/monitor.py`, `models/portfolio.py`, `models/budget.py`, `models/replan.py`, `tool_packs/inventory.replenishment.json`, `security/*`, `tests/common.py`와 보충 시험 일부, `dev/smb_os/replenishment_worker.py`, `prepare_replenishment.py`, `tenant_runtime.py`, `agentic_smb`의 `control_record.py`, `tool_pack.py`, `tool_pack_contract.py`, Odoo 소스(`purchase_order.py`, `stock_picking.py`, `stock_picking_type.py`, `product_template.py`, `res_partner.py`, `account/models/product.py`). `.local\`, `toss.env`, `raw\`는 읽지 않았습니다.

표기: [확인]은 코드나 Odoo 소스를 직접 읽어 확인한 사실, [추정]은 읽은 코드에서 이어진 판단이며 실행해서 확인하지 않았습니다. 위치 약자는 R=`custom_addons/agentic_smb_replenishment/models/replenishment.py`, M=같은 폴더의 `monitor.py`, S=`supply.py`, PF=`portfolio.py`, C=`controllers/replenishment.py`, W=`dev/smb_os/replenishment_worker.py`, P=`dev/smb_os/prepare_replenishment.py`, T=`custom_addons/agentic_smb_replenishment/tests/`입니다. 분류는 안전(제거 금지), 변경(실제 회사 때문에 바꿔야 함), 유지(그대로 가능)입니다.

## 2. 조건 표
환경 검증 `_validate`(R:46-60)는 목표 생성(R:123), 모든 효과 직전(R:159), 재고 읽기(R:176), 감시 시작(M:262), 감시 상품 읽기(M:421), 공급자 후보(S:40)에서 매번 호출됩니다 [확인]. 따라서 고객 직원이 나중에 설정을 바꾸면 목표 읽기와 화면도 예외로 끝납니다 [추정].

### A. 환경 검증 (모두 거절 코드 `dedicated_virtual_environment_required` 403, R:57)
| ID | 검사 내용와 위치 | 실제 회사 판단 | 분류 | 변경 범위와 시험 |
|---|---|---|---|---|
| A1 | 회사가 `base.main_company`가 아니어야 함 (R:52) | 문제. 고객이 회사 1개이면 그 회사가 기본 회사일 가능성이 큼 [추정]. 이 검사는 개발 DB의 운영 회사를 보호하려는 장치 | 변경 | 중간. 기본 회사 금지를 '소유자가 승인한 회사만 허용'으로 바꿈. T/test_replenishment.py에 신규 |
| A2 | 창고·상품·공급자의 `company_id`가 환경 회사와 같아야 함 (R:52-53) | 문제. 상품과 거래처의 `company_id`는 기본값이 없어 비어 있는 경우가 많고 [확인: product_template.py:166-167, res_partner.py:375], 비어 있으면 거절됨. 실제 입력 화면이 값을 채우는지는 미확인 | 변경 | 작음. 비어 있는 값은 허용하고 다른 회사 값만 거절. T/test_replenishment.py:59-70 |
| A3 | 공급자 이메일이 비어 있어야 함 (R:53, S:74 `supplier_option_scope`) | 문제. 실제 공급자는 이메일이 있고 직원이 나중에 입력할 수도 있음. 목적은 Agent가 외부 메일을 보내지 못하게 하는 것 | 안전 장치의 목적은 유지, 검사 방식은 변경 | 중간. 이메일 검사 대신 '발송 함수 호출 없음, 메일 억제 context(R:307-312)'를 시험으로 고정. T/test_replenishment.py:59-62, test_supply_options.py:67 |
| A4 | 재고 관리 상품이고 로트·시리얼 추적 없음 (R:53) | 유통기한·로트 상품이 있으면 거절. 입고 코드는 이동 수량만 씀(R:365) [확인] | 유지 (첫 고객에 로트 상품이 없을 때) | 로트 지원은 큼. 입고 로직과 T/test_replenishment.py |
| A5 | 단위가 `uom.product_uom_unit`(개) (R:54) | kg·박스 단위 상품은 거절. 첫 고객 상품이 모두 개 단위인지 모름 | 유지 (조건부) | 지원하려면 중간. T/test_replenishment.py |
| A6 | 입고 1단계 `one_step` (R:54) | 2·3단계 입고는 거절. 입고 범위 검사(R:329-340)가 목적지를 재고 위치로 고정하므로 검사만 풀어서는 안 됨 [확인] | 유지 (첫 고객이 1단계일 때) | 2·3단계 지원은 큼 |
| A7 | 입고 유형 `create_backorder == 'always'` (R:55) | 문제. Odoo 기본값이 `ask`라 [확인: stock_picking_type.py:193-195] 설정을 바꾸지 않은 실제 회사는 모두 거절됨. 설정을 `always`로 바꾸면 직원의 수동 입고에도 영향 | 변경 | 중간. 설정 변경 대신 Agent 입고 호출에 `skip_backorder` context 사용(stock_picking.py:1320) [추정: 동작 미실행]. `never`는 잔량이 취소되므로 거절 유지. T/test_replenishment.py:132에 `ask` 사례 추가 |
| A8 | 상품 분류 `property_valuation == 'periodic'` (R:55) | 실시간(`real_time`) 평가 회사는 거절. Odoo 20에서 실시간은 청구서 시점에 전표가 생긴다고 설명됨(account/models/product.py:30-39). 입고 검증이 실제로 막히는지는 미확인. 원가 방식(표준·평균·FIFO)은 어떤 코드도 검사하지 않고 [확인], 시험은 `standard`만 사용(P:56-57, common.py) | 변경 (시험 선행) | 중간. 평가 방식별 입고 시험 후 허용 범위 결정. T/common.py의 category를 매개변수화 |
| A9 | 회사 통화 KRW (R:56) | 한국 고객이면 문제 없음 | 유지 | 없음 |
| A10 | `mode == 'virtual_erp'`가 유일한 값 (R:42, 56, 13-14, 202, C:23, studio.py:313-337) | 실제 회사용 값이 없음. 모든 API 응답과 사실 해시에 `virtual_erp`와 `physical_receipt_verified False`가 들어감. 이 표시가 안전 경계 | 변경 (안전 표시는 유지) | 큼. 두 번째 mode 추가, 사실 해시·화면·문구 분리. T/test_replenishment_http.py, test_studio*.py, test_tool_packs.py |
| A11 | 단가 ≤ 1,000,000 (R:58-59 `virtual_unit_price_limit`, portfolio_contract.py:8) | 고가 상품이 없으면 문제 없음 | 유지 (값만 설정화) | 작음 |
| A12 | 환경 수정 불가(R:62-63)와 `UNIQUE(창고, 상품)`(R:44) | 문제. 공급자나 단가가 바뀌면 같은 상품·창고로 새 환경을 만들 수 없고, 기록 삭제도 막힘(control_record.py:144-145) [확인] | 변경 | 큼. 환경 개정(revision) 개념 필요. T/test_replenishment.py |
| A13 | 환경 생성 경로: 일반 화면 없음, `_make` 호출은 개발 준비 도구뿐 (P:69, prepare_monitor.py:78, prepare_portfolio.py:248, prepare_studio.py:89). P는 새 회사 생성(P:40), DB `smb_os_dev` 고정(P:26), 로컬 pgdata 확인(P:33-34), 키 만료 1일(P:73) | 문제. 고객 DB에 환경을 만드는 승인된 경로가 없음 | 변경 | 중간. 소유자 권한 서비스 메서드 신규. T/test_replenishment.py |

### B. 목표 생성 `_new` (R:119-149)
| ID | 검사 내용와 위치 | 실제 회사 판단 | 분류 | 변경 범위와 시험 |
|---|---|---|---|---|
| B1 | 환경 소유자 == 호출자, 매니저 그룹 (R:127-128 `replenishment_owner_required`) | 점주가 소유자이면 문제 없음. 매니저 그룹은 구매·재고 관리자를 포함(security/groups.xml:4) [확인] | 안전 | 없음 |
| B2 | 환경당 활성 목표 1개 (R:107, 135-136 `active_replenishment_exists`) | 환경이 상품·창고 한 쌍이므로 상품이 여러 개여도 환경을 여러 개 만들면 됨. 같은 상품의 중복 발주를 막음 | 안전 | 없음 |
| B3 | 기존 예정 입고가 있으면 거절 (R:137-140 `existing_incoming_not_supported`). 감시는 M:322-323에서 `external_incoming`으로 건너뜀 | 문제. 직원이 만든 발주가 있으면 입고 전까지 자동화가 멈춤. 임시저장 견적은 예정 입고에 잡히지 않아 중복 발주 위험이 따로 있음 [추정] | 안전 (중복 방지는 유지), 합산 모드는 선택 변경 | 중간. T/test_replenishment.py:30, test_monitor.py |
| B4 | 재고는 0 이상 정수 (R:24-27 `integer_stock_required`). 재고 읽기마다 적용(R:179) | 문제. 소매는 입고 전 판매로 음수 재고가 생길 수 있음 [추정]. 음수가 한 번이라도 있으면 목표 읽기와 감시 스캔(M:425)이 예외 | 변경 | 작음. 음수는 0으로 보고 경고 사실로 노출. T/test_replenishment.py 신규 |
| B5 | 목표 ≤ 100000, 예산 ≤ 1억, 기한은 시간대 없는 미래 시각 (R:17-21, 125, 133 `invalid_replenishment_goal`) | 문제 낮음 | 유지 (값 설정화) | 작음 |
| B6 | 기한 2시간 고정 (R:645, M:335, PF:148). 기한이 지나면 실패 처리(R:164-165, 526-527) | 문제. 공급자 납기는 보통 일 단위인데 2시간 뒤 목표가 `deadline_passed`로 실패함 [확인: 코드 경로] | 변경 | 작음~중간. 공급자 납기 기반 기한. T/test_monitor.py, test_portfolio_run.py |
| B7 | 목표당 판단 8회, 24,000 micro USD, 판단당 1,500 여유 (R:100, 243) | 부분 입고가 여러 번이면 8회가 부족할 수 있음 [추정]. 비용 한도는 안전 장치 | 안전 (값 조정) | 작음 |

### C. 발주 `_create_purchase` (R:295-319)
| ID | 검사 내용와 위치 | 실제 회사 판단 | 분류 | 변경 범위와 시험 |
|---|---|---|---|---|
| C1 | 수량은 서버 계산 부족분 그대로 (R:189, 300-301 `purchase_quantity_mismatch`) | 문제. 최소주문수량, 박스 단위 올림을 반영할 수 없음 [추정] | 안전 (모델이 수량을 정하지 못함), 계산식은 변경 | 중간. T/test_replenishment.py:72 |
| C2 | 단가는 환경 고정값, 세금 없음 (R:172-173, 289-292, 313 `tax_ids` 비움) | 문제. 한국 매입은 부가세가 붙는 구조가 일반적이고 [추정], 상품의 공급자 가격표를 읽지 않음. 이후 매입 청구서와 금액이 어긋남 | 변경 | 중간~큼. 단가 출처와 세금 처리 결정 필요. T/test_replenishment.py, common.py |
| C3 | 발주 직후 `button_confirm()`을 실행하고 상태가 `purchase`여야 함 (R:315-317 `native_purchase_confirmation_required`) | 문제 (8단계 핵심). 초안에서 멈추고 승인받는 구조가 아님. 또 소유자가 구매 관리자 그룹을 가져서(groups.xml:4) Odoo 2단계 승인 조건이 소유자 실행에서는 통과됨(purchase_order.py:708-720, 1332-1340) [확인: 소스 읽기, 미실행]. 따라서 구현 문서 5.2의 '승인 단계를 우회하지 않는다'는 설명은 구매 관리자인 소유자에게 맞지 않음 | 변경 | 큼. 초안 유지, 승인 요청, 승인 뒤 확정과 전송. T/test_replenishment.py, test_replenishment_http.py, 신규 시험 |
| C4 | 발주 후 발송 없음. 메일 억제 `receipt_reminder_email False`, `mail_create_nosubscribe`, `mail_notify_force_send False` (R:307-312) | 현재는 안전하나 8단계는 실제 전송이 필요함. 외부 전송 도구는 `generic` 런타임 팩에만 둘 수 있는데(tool_pack_contract.py:207-209) 이 팩은 `own`(tool_packs/inventory.replenishment.json:11)이고 행동 도구 효과도 `virtual`(같은 파일:28) [확인] | 안전 (유지), 팩 구조는 변경 | 큼. T/test_tool_packs.py, dev/smb_os/test_tool_pack_contract.py |
| C5 | 발주 문서 구성 고정: 줄 1개, 환경 상품, 회사 통화, 창고 입고 유형, 청구서 없음 (R:287-288, 316) | 단순 발주에는 맞음. 직원이 줄이나 수량을 고치면 이후 입고와 확인이 `native_purchase_terms_changed`(R:354-355) 등으로 멈춤 | 안전 | 작음. 직원 수정 시 동작을 문서화하고 시험 추가 |

### D. 입고 `_receive` (R:342-380)
| ID | 검사 내용와 위치 | 실제 회사 판단 | 분류 | 변경 범위와 시험 |
|---|---|---|---|---|
| D1 | 도착은 매장 관리자가 입력한 '가상 도착 증거'만 인정(R:252-278 `confirmed_purchase_required`, `arrival_exceeds_outstanding`). Agent가 `receive` 결정으로 입고 문서를 직접 처리 | 문제. 실제 회사는 직원이 Odoo 입고를 직접 처리함. Agent가 대신 처리하면 실물 확인 없이 재고가 늘어남. 사실 수집은 이미 `qty_received`를 읽음(R:186) [확인: 코드, 직원 입고 시나리오는 미실행] | 변경 | 중간. 입고는 직원이 처리하고 Agent는 읽기만 하도록 `receive` 결정을 제거. T/test_replenishment.py:100-160 |
| D2 | 열린 입고 문서가 정확히 1개(R:352, 356-357 `one_open_receipt_required`), 출발·도착 위치와 이동 범위 검사(R:321-340, 359-360, 366-367 `native_receipt_scope_changed`) | 직원이 입고를 나누거나 보관 위치 규칙으로 하위 위치에 넣으면 거절될 수 있음 [추정] | 안전 (Agent 입고를 유지할 때). D1을 바꾸면 대부분 불필요 | D1에 포함. T/test_replenishment.py:246, 271 |
| D3 | `button_validate()`가 마법사(dict)를 돌려주면 실패(R:368-371 `native_receipt_not_done`) | A7과 같은 원인 | 변경 | A7과 같음 |

### E. 감시와 포트폴리오, F. worker와 표시
| ID | 검사 내용와 위치 | 실제 회사 판단 | 분류 | 변경 범위와 시험 |
|---|---|---|---|---|
| E1 | 감시 상한: 상품 1~20개, 주기 1~300초, 자동 업무 1~100개(M:195-199 `invalid_monitor_policy`). 모든 환경이 같은 매장·회사(M:229-233 `monitor_environment_scope`) | 첫 고객에 충분 [추정] | 유지 | 없음 |
| E2 | 감시 줄과 환경은 한 번만 연결되고 등록 후 수정 불가(M:225-226, 240-241, 401 `monitor_environment_already_bound`) | 문제. 임계값을 고치는 메서드가 코드에 없음 [확인] | 변경 (A12와 함께) | 중간. T/test_monitor.py:81 |
| E3 | 외부 업무·외부 예정 입고가 있으면 새 목표를 만들지 않음(M:319-323) | B3과 같음 | B3과 같음 | B3 |
| E4 | 포트폴리오: 판단 대상 6개 상품(M:18), 공급자 후보는 수동 등록·이메일 없음(S:73-75), 품절·지연 통지는 수동 입력 `virtual_input`(S:107) | 실제 신호가 없음. 첫 고객 범위에서 제외 가능. 포함하면 A3 변경이 필요 | 유지 (8단계 범위 밖) | 없음 |
| F1 | 모델 지시문이 '가상 매장'이라고 설명하도록 강제(W:31, 208, inventory_graph_worker.py:30, 42, portfolio_worker.py:23, 29, 57, studio_compiler.py:41, R:10-11) | 문제. 실제 회사에서 모델이 '가상'이라고 말하면 점주가 오해함 | 변경 | 작음. 지시문 분리. dev/smb_os/test_replenishment_worker.py, test_inventory_graph_worker.py |
| F2 | worker 주소: 레거시 설정은 `http://127.0.0.1:8069`만, 할당(assignment) 설정은 제어면이 결정(tenant_runtime.py:26, 43-47, W:256-259) | 할당 방식이면 문제 없음 [확인: 해당 코드만 읽음] | 유지 | dev/smb_os/test_tenant_runtime.py |
| F3 | 설정과 증거 경로가 `.local/smb-os/...`(W:30, 68-71, 256) | 고객 서버에는 별도 경로 정책이 필요함 [추정] | 변경 | 작음 |
| F4 | 설치 시 admin과 root에 매니저 그룹 자동 부여(security/groups.xml:5) | admin은 원래 권한이 넓어 위험이 낮음 [추정]. 점주 지정 절차는 결정이 필요함 | 유지 | 없음 |

## 3. 분류 요약
- 제거하면 안 되는 안전 장치: B1(소유자 확인), B2와 B3의 중복 발주 방지 목적, B7(모델 비용 한도), C1(수량을 서버가 계산), C4와 A3의 목적(외부 발송 차단), C5(발주 문서 변조 탐지), D2(Agent 입고를 유지할 때), A10의 '가상' 표시가 하던 경계 역할(실제 회사용 경계 표시로 대체해야 함).
- 첫 고객 적용 전에 바꿔야 하는 조건: A1, A2, A3의 검사 방식, A7, A8(시험 선행), A10, A12, A13, B4, B6, C2, C3, D1, D3, E2, F1, F3.
- 첫 고객이 개 단위, 1단계 입고, 로트 없음, KRW이면 그대로 둘 수 있는 조건: A4, A5, A6, A9, A11, B5, E1, E4, F2, F4.
- 변경 규모가 큰 항목은 네 가지입니다. C3(초안과 승인 구조), A10(실제 회사용 mode), A12(환경 개정), D1(입고 주체)입니다. 이 넷은 서로 얽혀 있어 하나의 설계로 묶어야 합니다 [추정].
- 시험 공백이 있습니다. `_validate`의 A1, A4~A8 각 분기에는 거절 시험이 없습니다 [확인: tests에서 main_company, tracking, reception_steps, create_backorder, property_valuation을 검색하면 상품 생성 fixture, A2·A3 시험, 워커의 회사 권한 시험(test_monitor.py:544)만 나옴]. 시험 fixture는 `po_double_validation`을 `one_step`으로 고정합니다(common.py:20-22). 조건을 풀기 전에 현재 동작을 고정하는 시험을 먼저 추가해야 합니다.

## 4. 시험 파일 위치
- Odoo 시험(T = `custom_addons/agentic_smb_replenishment/tests/`): `common.py`(fixture에 승인 단계, 입고 단계, 평가 방식, 공용 상품·거래처 매개변수 추가), `test_replenishment.py`(A, B, C, D), `test_replenishment_http.py`(A10 응답 표시), `test_monitor.py`와 `test_monitor_concurrency.py`(B3, B6, E), `test_supply_options.py`(A3), `test_portfolio_run.py`와 `test_portfolio_replan.py`(B6), `test_tool_packs.py`(C4), `test_studio*.py`(A10).
- worker 시험(`dev/smb_os/`): `test_replenishment_worker.py`, `test_inventory_graph_worker.py`, `test_portfolio_worker.py`, `test_monitor_worker.py`, `test_tenant_runtime.py`, `test_tool_pack_contract.py`.
- 신규 필요: 고객형 fixture(기본 회사, 공용 상품·거래처, 2단계 승인, `ask` 백오더, FIFO·평균원가·실시간 평가, 음수 재고, 직원 수동 발주·수동 입고).

## 5. 사용자가 결정해야 할 항목
1. 첫 고객 회사가 운영 기본 회사인지 별도 회사인지, 기본 회사를 허용한다면 누가 어떤 방식으로 승인하는지(A1).
2. 첫 고객의 입고 단계(1단계 가정 유지 여부)와 보관 위치 규칙 사용 여부(A6, D2).
3. 재고 평가 방식(표준, 평균원가, FIFO)과 실시간 평가 여부. 8단계에서 시험할 조합(A8).
4. 로트·시리얼 상품과 개 외 단위(kg, 박스)를 첫 고객 범위에 넣을지(A4, A5).
5. 단가 출처(환경 고정값 또는 상품의 공급자 가격표), 부가세 포함·별도, 최소주문수량과 박스 단위 올림(C1, C2).
6. 승인 구조: 점주 승인을 Odoo 구매 승인으로 둘지, 별도 승인 요청으로 둘지. 소유자가 구매 관리자라 Odoo 2단계 승인이 우회되므로 별도 승인 요청이 필요한지(C3, C4).
7. 공급자 이메일 사용과 전송 방식(Odoo 메일 또는 별도 채널), 이메일 검사를 시험 기반 방어로 바꿀지(A3).
8. 직원의 수동 발주·수동 입고와 공존하는 방식. 기존 예정 입고를 합산할지, 입고를 Agent가 처리할지 읽기만 할지(B3, D1).
9. 기한 기본값(공급자 납기 기준)과 모델 호출 한도(B6, B7).
10. 음수 재고 처리와 공용(회사 비어 있음) 상품·거래처 허용(A2, B4).
11. 환경 등록 주체(운영자 도구 또는 점주 화면)와 공급자·단가 변경 시 환경 개정을 허용할지(A12, A13, E2).

## 6. 확인하지 못한 내용
- 서버, 시험, 스크립트를 실행하지 않았으므로 아래는 모두 추정입니다. `skip_backorder` context와 `ask` 설정의 실제 동작(A7), 실시간 평가에서 입고 검증이 막히는지(A8), 2·3단계 입고와 보관 위치 규칙에서의 거절 양상(A6, D2), 직원이 수동으로 입고했을 때의 흐름(D1).
- 상품과 거래처의 `company_id`는 모델 기본값이 없음을 확인했지만 실제 입력 화면이 값을 채우는지는 보지 않았습니다(A2).
- `agentic_smb`의 `agent_inference.py`, 보충 화면 XML 전체, `studio*.py` 본문, `inventory_graph_worker.py`와 `monitor_worker.py` 본문, 고객 셀 배정 방식은 읽지 않았습니다. 해당 파일에서는 환경 조건 관련 줄만 검색으로 확인했습니다.
- Odoo 소스는 이 저장소의 `addons/` 폴더 기준이며 실제 고객에게 설치될 버전과 같다고 가정했습니다.
