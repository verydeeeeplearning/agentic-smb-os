# Odoo 업무 영역별 상세 분석

같은 판매 주문을 기준으로 출고가 필요한 상품, 생산해야 하는 상품, 작업을 맡아 수행하는 서비스가 어디서 갈라지는지 살펴봤습니다. 이어서 매장 판매와 온라인 판매, 구매와 회계, 인사와 고객 접점이 각각 어떤 결과를 소유하는지 정리했습니다. **실행** 표시는 이번 또는 앞선 로컬 시험에서 해당 조건을 확인했다는 뜻입니다. **소스** 표시는 고정 커밋의 코드·선언을 읽은 범위입니다. [전체 분석](Odoo-Full-REA.md) · [전체 모듈 지도](Odoo-Module-Atlas.html)

## 1. 거래처·CRM·견적

`res.partner`는 고객·공급처·회사와 담당자 정보를 여러 업무가 참조하는 모델입니다. CRM은 별도의 `crm.lead`에서 영업 기회와 단계를 관리합니다. 영업 기회를 수주 처리하거나 고객을 연결하는 동작과 실제 견적·판매주문을 만드는 동작은 구분됩니다. `sale_crm`은 이 사이를 연결하고, `sale_management`가 견적 템플릿 등 영업 화면 기능을 확장합니다. [영업 기회](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/crm/models/crm_lead.py#L1057) · [CRM에서 견적 입력](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale_crm/wizard/crm_opportunity_to_quotation.py#L43) · [영업 앱](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale_management/__manifest__.py)

**실행.** 고객이 연결되지 않은 영업 기회에서 전환 마법사를 실행하자 거래처가 생성되고 기회에 연결됐습니다. 반환값은 해당 고객을 기본값으로 넣은 `sale.order` 입력 액션이었습니다. 고객 확보 건수, 열린 견적 입력 화면 수, 실제 저장된 견적 건수를 하나의 실적으로 합치면 이 단계에서 과대 집계합니다. [검증문](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale_crm/tests/test_crm_lead_convert_quotation.py#L21)

## 2. 판매 확정은 같은데 이행 문서가 달라지는 이유

| 주문 행의 성격 | 확정 뒤 이어지는 처리 | 결과를 확인할 기록 |
|---|---|---|
| 창고에서 보내는 상품 | `sale_stock`이 주문 행 수량을 근거로 조달 규칙을 실행합니다. 경로와 창고 설정이 출고 이동을 결정합니다. | 판매주문과 연결된 배송·이동 상세, 완료 수량. [판매 확정 확장](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale_stock/models/sale_order.py#L204) · [주문 행별 조달](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale_stock/models/sale_order_line.py#L378) |
| 주문에 맞춰 만드는 상품 | 제조 경로가 선택되면 자재명세서와 수량을 사용해 생산오더를 만듭니다. 하위 품목도 생산해야 하면 하위 생산오더가 생길 수 있습니다. | 상·하위 생산오더, 원자재 이동, 완제품·부산물 이동. [제조 규칙](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/mrp/models/stock_rule.py#L83) · [주문생산 시험](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale_mrp/tests/test_sale_mrp_flow.py#L219) |
| 납품할 서비스 | 상품의 서비스 추적 설정에 따라 기존 프로젝트에 작업을 붙이거나 프로젝트·작업을 생성합니다. 작업을 만들지 않는 상품도 있습니다. | 프로젝트·작업에 연결된 판매주문 행과 후속 실적. [작업 생성](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale_project/models/sale_order_line.py#L303) · [설정별 분기](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale_project/models/sale_order_line.py#L332) |

**실행.** 제조 시험은 서로 다른 단위의 자재를 사용한 주문에서 최상위 생산오더와 하위 생산오더가 연결되는 것을 확인했습니다. 서비스 시험에서는 상품 설정별로 작업 또는 프로젝트가 생기는 경우와 둘 다 연결되지 않는 경우를 구별했습니다. 같은 “판매 확정 성공”을 받아도 이행 완료를 판정하는 데이터는 달라집니다. [제조 시험](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale_mrp/tests/test_sale_mrp_flow.py#L219) · [서비스 시험](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale_project/tests/test_sale_project.py#L118)

### 주문 번호 하나로 연결된 기록을 찾으려면

| 출발점 | 실제 연결 필드 | 관계를 읽을 때 유의할 점 |
|---|---|---|
| 영업 기회 → 판매주문 → 주문 행 | `sale.order.opportunity_id`, `sale.order.line.order_id` | 하나의 기회에 여러 견적을 연결할 수 있고, 한 주문 안에도 상품과 서비스 행이 함께 있을 수 있습니다. [기회 연결](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale_crm/models/sale_order.py#L10) · [주문 행](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale/models/sale_order_line.py#L42) |
| 주문 행 ↔ 청구 분개 행 | `sale.order.line.invoice_lines`와 `account.move.line.sale_line_ids`는 다대다입니다. | 주문 행과 청구 행을 단순 조인한 뒤 주문 금액을 더하면 같은 금액이 여러 번 포함될 수 있습니다. 무엇을 합산할지에 맞춰 원본 행의 단위를 먼저 정해야 합니다. [판매 측](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale/models/sale_order_line.py#L328) · [회계 측](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale/models/account_move_line.py#L12) |
| 판매·구매 행 → 창고 이동 → 입출고 문서 | `stock.move.sale_line_id`, `purchase_line_id`, `picking_id` | 거래 원인은 주문 행에, 실제 수량은 이동 상세에, 일괄 검수 상태는 입출고 문서에 있습니다. 부분 입고·반품 때문에 한 거래가 여러 이동으로 나뉩니다. [판매 연결](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale_stock/models/stock.py#L17) · [구매 연결](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/purchase_stock/models/stock_move.py#L13) · [입출고 문서 연결](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/stock/models/stock_move.py#L106) |
| 생산오더 → 투입·산출 | `mrp.production.move_raw_ids`, `move_finished_ids` | 원자재 투입과 완제품·부산물 입고를 각각 추적할 수 있습니다. 총 생산량만으로 특정 로트가 어디에 들어갔는지 알 수 없습니다. [생산 이동 관계](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/mrp/models/mrp_production.py#L208) |
| 판매주문 → 결제, 분개 행 → 대사 | 주문의 `transaction_ids`는 다대다이고, 분개 행은 `matched_debit_ids`, `matched_credit_ids`, `full_reconcile_id`를 가집니다. | 외부 결제 거래의 진행 상태를 추적하는 경로와 회계상 어느 잔액이 상계됐는지 확인하는 경로가 다릅니다. [결제 거래 연결](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale/models/sale_order.py#L383) · [대사 연결](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/account/models/account_move_line.py#L293) |

## 3. 오프라인 매장·음식점·온라인 상점

- **매장 POS.** POS 단말은 주문·결제 행을 서버에 동기화합니다. 주문 UUID, 주문 행 UUID와 결제 행 UUID가 각기 쓰입니다. 실시간 재고 반영과 마감 일괄 반영이 있으며, 결제가 성공한 주문에 미완료 출고가 남는 코드 경로도 있습니다. **실행:** 동일 주문을 순차 재전송해도 주문·결제·출고가 각각 한 건으로 유지됐습니다. 단말을 두 대 동시에 연결한 경쟁 조건은 이 재전송 시험과 다릅니다. [동기화 코드](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/point_of_sale/models/pos_order.py#L882) · [DB 결과](evidence/store_flow.json)
- **음식점.** `pos_restaurant`는 층·테이블·코스와 식당 주문 처리를 POS에 추가합니다. 해당 식당 POS에 테이블 번호가 있는 초안이 들어오면 같은 POS·테이블의 열린 주문도 조회합니다. 손님이 추가 주문할 수 있으므로 다른 단말에서 온 테이블 입력을 모두 새 영수증으로 만들면 안 되는 사례입니다. **소스.** [테이블 모델](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/pos_restaurant/models/pos_restaurant.py#L118) · [열린 주문 검색](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/pos_restaurant/models/pos_order.py#L31)
- **온라인 상점.** 상품 게시·검색은 `website`, `website_sale`이 담당하고, 장바구니는 판매주문과 연결됩니다. 결제 진입 시 문서 접근을 확인하고 주문 행에 DB 잠금을 얻은 뒤 주문 상태와 체크아웃 유효성을 다시 확인합니다. **실행:** 재계산한 가격표 때문에 상품 가격이 0이 되고 해당 사이트의 판매 조건을 위반하면 거래 생성을 진행하지 않고 장바구니로 돌아가라는 결과가 나왔습니다. [결제 트랜잭션 진입](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/website_sale/controllers/payment.py#L24) · [가격 재검사 시험](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/website_sale/tests/test_cart.py#L196)

## 4. 구매·재고·배송

재고 관리의 주요 단위는 **상품·위치별 수량**(`stock.quant`), **이동 계획**(`stock.move`), **로트·위치 등의 이동 상세**(`stock.move.line`), **함께 처리하는 입출고 문서**(`stock.picking`)입니다. 보충 규칙(`stock.warehouse.orderpoint`)은 예측 수량이 최소 기준 아래인지 확인하고, 조달 중인 양과 발주 단위를 반영합니다. 구매 규칙은 회사·거래처·통화·입고 유형 등이 일치하는 견적요청 초안을 찾아 부족분을 반영합니다. [재고 수량 변경](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/stock/models/stock_quant.py#L1078) · [이동 상세 완료](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/stock/models/stock_move_line.py#L594) · [보충 수량](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/stock/models/stock_orderpoint.py#L499) · [구매 문서 선택](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/purchase_stock/models/stock_rule.py#L325)

**실행.** 10개 발주 확정 직후 수령량은 0개였습니다. 6개를 검수하니 후속 입고 건에 4개가 남았고, 나머지를 입고하자 수령량이 10개가 됐습니다. 공급처가 누락된 별도 상품은 보충을 반복해도 같은 경고 업무 한 건이었고 공급처 등록 뒤에야 구매 초안이 생겼습니다. 판매 회사별 기본 창고가 달라지는 시험도 통과했습니다. [실행 기록](evidence/store_flow.json) · [회사별 창고](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale_stock/tests/test_sale_stock_multicompany.py#L35)

**소스.** 외부 배송사를 사용하는 경로는 이동을 완료하는 경로와 따로 봐야 합니다. `send_to_shipper`는 배송사 메서드의 결과에서 실가격과 추적번호를 반영합니다. 내부 출고 지시가 있다는 사실, 송장이 발행된 사실, 고객에게 도착한 사실은 각각 근거가 다릅니다. [배송사 연결](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/stock_delivery/models/stock_picking.py#L155)

## 5. 제조·수리·유지보수

제조의 기준은 자재명세서(`mrp.bom`), 생산 실행은 생산오더(`mrp.production`)입니다. 자재명세서 전개 시 품목·수량·단위를 반영하고, 생산 완료 시 원자재 소비와 완제품 재고 이동을 처리합니다. 생산량만 맞아도 어떤 자재 로트가 어떤 완제품에 들어갔는지는 별도의 추적 문제입니다. **실행:** 원자재 로트에서 완제품과 두 부산물 로트로 이어지는 연결을 검증한 시험이 통과했습니다. [자재 전개](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/mrp/models/mrp_bom.py#L455) · [생산 재고 반영](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/mrp/models/mrp_production.py#L2079) · [로트 추적 시험](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/mrp/tests/test_traceability.py#L145)

수리 주문(`repair.order`)은 기존 물품의 수리와 부품 이동을 관리합니다. 설비 유지보수는 장비·정비팀·정비 요청을 별도로 소유합니다. 예를 들어 고객 반품을 수리해서 출고할 때는 수리 주문과 재고 이동을, 매장 냉장고의 정기 점검 이력을 찾을 때는 장비에 연결된 정비 요청을 조회하는 편이 맞습니다. **실행:** 수리 주문의 상태 전이와 재고 이동을 확인하는 추가 회귀 시험이 통과했습니다. [수리 완료 처리](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/repair/models/repair.py#L542) · [설비·정비 요청](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/maintenance/models/maintenance.py#L240) · [추가 시험](evidence/full/additional-tests.txt)

## 6. 청구·결제·전표·대사

| 구분 | 판단할 때 읽을 데이터 |
|---|---|
| 청구서 생성 | 판매주문에서 청구할 행과 묶음 조건을 고른 뒤 청구 문서를 만듭니다. 주문금액, 청구 가능액, 확정된 청구액은 시점과 상품 정책에 따라 차이가 납니다. [판매에서 청구 생성](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale/models/sale_order.py#L2031) |
| 전표 확정 | `account.move`와 `account.move.line`이 전표와 분개 행을 보유합니다. 확정 경로와 차변·대변 균형 검사를 확인할 수 있습니다. 창고 이동도 `stock_account`가 가치를 계산하고 조건을 만족할 때 회계 전표를 생성합니다. [전표 확정](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/account/models/account_move.py#L6164) · [균형 검사](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/account/models/account_move.py#L2945) · [재고 평가](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/stock_account/models/stock_move.py#L248) |
| 결제 서비스 응답 | `payment.transaction`이 결제사별 응답을 모으고 승인·완료 상태에서는 금액을 검증합니다. 확정·취소·환불과 후속 처리가 분리됩니다. **실행:** 데모 제공자의 성공 응답이 `done`을 만드는 것을 확인했습니다. [공통 결제 처리](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/payment/models/payment_transaction.py#L961) · [데모 제공자 시험](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/payment_demo/tests/test_payment_transaction.py#L31) |
| 대사 | 여러 채권·채무 분개 행을 맞춰 어느 잔액이 해소됐는지 연결합니다. **실행:** 여러 분개 행을 함께 처리해 완전 대사 레코드가 생기는 회귀 시험이 통과했습니다. 데모 결제 성공과는 독립된 시험입니다. [대사 구현](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/account/models/account_move_line.py#L3136) · [다중 행 대사 시험](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/account/tests/test_account_move_reconcile.py#L238) |

## 7. 현지화와 한국 사업장

국가별 모듈은 계정·세금 템플릿 데이터만 제공하기도 하고, 기존 전표·거래처·POS·전자문서 모델을 직접 확장하기도 합니다. 공통 회계 템플릿 로더는 회사에 적용할 차트와 데이터를 읽습니다. 따라서 국가 코드가 같아도 설치된 확장 모듈과 회사별 설정을 알아야 실제 청구 동작을 해석할 수 있습니다. [공통 차트 로더](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/account/models/chart_template.py#L173) · [한국 모듈 구성](Odoo-Module-Atlas.html#l10n_kr)

- **증빙과 전표.** 한국 회계 모듈은 증빙 유형과 전자문서 번호를 추가합니다. 한국 판매 모듈은 증빙 유형을 청구서 생성 값과 묶음 기준에 넣습니다. **실행:** 잠금일 전표에서 증빙 유형을 바꾸는 요청이 거절됐고, 전표 복사와 역분개 때 기존 전자문서 번호는 따라가지 않았습니다. [판매에서 청구로 전달](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/l10n_kr_sale/models/sale_order.py) · [현지화 시험](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/l10n_kr/tests/test_account_move.py)
- **토스페이먼츠.** **소스:** 성공 리디렉션은 주문 참조로 거래를 찾고 요청 금액을 검사한 후 제공자의 확인 API를 호출합니다. 실패 리디렉션에는 접근 토큰 검사가 있습니다. 위의 데모 제공자 시험과 이 실제 PG 경로는 구분했습니다. 국세청 전송, 실가맹점 승인·정산 또는 규제 충족 여부는 이 조사에서 검증하지 않았습니다. [토스 처리 코드](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/payment_toss_payments/controllers/main.py#L14)

## 8. 프로젝트·서비스 납품·외부 사용자

서비스 상품은 작업 생성까지 연결할 수도 있고 수동으로 작업을 배정할 수도 있습니다. 투입 시간에 따라 청구하는 구성은 `sale_timesheet`가 시간 기록과 주문 이행 수량을 연결합니다. 작업 완료, 입력된 시간, 승인·청구할 시간, 실제 청구서는 서로 다른 질문에 답합니다. [작업 생성](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale_project/models/sale_order_line.py#L332) · [시간과 주문 수량](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/sale_timesheet/models/sale_order_line.py#L76)

**실행.** 공유 프로젝트 시험에서 내부 사용자가 보는 담당자는 두 명이지만, 포털 사용자에게 반환되는 담당자 레코드 집합은 비어 있었습니다. 공유되지 않은 작업에 대한 접근 거절도 같은 시험에 포함됩니다. 일반 사용자용 API로 작업을 읽을 수 있다는 사실만으로 소속 직원의 상세정보까지 노출해도 된다고 해석하면 안 됩니다. [공유 권한 시험](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/project/tests/test_project_sharing.py#L556)

## 9. 직원·채용·근태·휴가·경비

직원이 누구인지(`hr.employee`), 언제 근무하는지, 실제 몇 시에 출퇴근했는지, 어느 기간에 유급·무급 휴가를 썼는지는 각각 다른 모델이 소유합니다. 근태는 출근과 퇴근의 시간 순서 및 중복을 검사합니다. 휴가는 부여량과 신청·승인·거절을 연결합니다. 경비 승인도 직원 자신과 팀 승인자에게 가능한 행동을 따로 검사합니다. **실행:** 잔여 한도가 있는 휴가에서 승인·거절과 잔여량 변화가 기대값과 일치했습니다. [근태 검증](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/hr_attendance/models/hr_attendance.py#L230) · [휴가 승인](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/hr_holidays/models/hr_leave.py#L2149) · [잔여량 시험](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/hr_holidays/tests/test_holidays_flow.py#L87) · [경비 승인 검사](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/hr_expense/models/hr_expense.py#L1649)

채용은 지원자와 직무, 웹 채용은 게시된 채용공고와 지원 접수를 담당합니다. 역량 관리는 직원과 직무의 기술 이력을 추가합니다. 회사 차량은 차량·계약·정비, 직원 식사는 직원의 주문·공급처·식사비 거래를 관리합니다. 일반 고객이 매장에서 결제하는 POS와 직원 복리후생 식사 주문은 별도 앱입니다. [채용 앱](Odoo-Module-Atlas.html#hr_recruitment) · [역량](Odoo-Module-Atlas.html#hr_skills) · [차량](Odoo-Module-Atlas.html#fleet) · [직원 식사](Odoo-Module-Atlas.html#lunch)

## 10. 마케팅·행사·상담·교육

| 영역 | 입력에서 업무 결과까지 |
|---|---|
| 이메일·SMS 캠페인 | 메일링은 대상 조건과 수신처를 고르고 큐가 발송을 처리합니다. 수신 거부 링크와 대상 선정은 별도 기능입니다. SMS 확장은 다른 발송 채널을 추가하며, 공유 카드는 템플릿·캠페인·추적 링크를 연결합니다. 발송 대상을 만든 사실, 발송 결과, 매출 기여는 서로 다른 데이터입니다. [대상 선정](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/mass_mailing/models/mailing.py#L1029) · [발송 큐](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/mass_mailing/models/mailing.py#L1196) · [마케팅 카드](Odoo-Module-Atlas.html#marketing_card) |
| 행사·설문·교육 | `event.registration`은 등록과 참석을 구분하고 바코드로 참석자를 확인할 수 있습니다. 설문은 응답 행과 제출 완료를 기록합니다. 교육 과정은 수강자와 콘텐츠 단위 진행을 관리합니다. 참가 신청 수·현장 참석 수·과정 이수 수는 각각 다른 실적입니다. [참석 처리](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/event/models/event_registration.py#L247) · [설문 종료](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/survey/models/survey_user_input.py#L237) · [교육 과정](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/website_slides/models/slide_channel.py) |
| 메시지·상담·일정 | Discuss는 내부 대화와 문서 메시지에 공통 기반을 제공하고 Live Chat은 외부 방문자를 상담 채널에 연결합니다. Calendar는 일정과 참석자를, 프로젝트 할 일은 작업을 관리합니다. 대화에서 결정된 일을 자동화하려면 메시지 전달 여부와 업무 레코드의 실제 전이를 연결해야 합니다. [문서 알림](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/mail/models/mail_thread.py#L3484) · [실시간 상담](Odoo-Module-Atlas.html#im_livechat) · [일정](Odoo-Module-Atlas.html#calendar) · [할 일](Odoo-Module-Atlas.html#project_todo) |

## 11. 분석·데이터 정리·외부 연결

대시보드는 업무 테이블과 같은 사실을 다른 방식으로 읽습니다. 스프레드시트 모델은 시트 데이터와 접근을 관리하고 개별 대시보드 모듈이 회계·재고·POS 등 대상별 데이터와 보기를 추가합니다. 예를 들어 발주 금액, 창고에 실제로 입고된 가치, 고객이 지급한 금액은 같은 기간을 조회해도 집계 기준이 다릅니다. 화면 수치의 기준을 추적할 때는 등록한 대시보드 모듈과 원래 업무 모델을 함께 열어야 합니다. [스프레드시트 모델](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/spreadsheet/models/spreadsheet_mixin.py) · [재고·회계 대시보드](Odoo-Module-Atlas.html#spreadsheet_dashboard_stock_account)

가져오기는 파일 컬럼을 모델 필드에 대응시키고 검증합니다. 데이터 정리 앱은 후보를 찾은 뒤 검증 단계에서 규칙에 따라 원본을 보관하거나 삭제합니다. 클라우드 저장소, 문자 발송, 결제사, IoT 장치는 서로 다른 연동 경로입니다. 특히 브라우저에서 시리얼 장치를 쓰는 `iot_webserial`과 하드웨어에서 돌아갈 `iot_drivers`는 설치 목적이 다릅니다. 이 문서에서 외부 장치·서비스는 소스와 의존 범위 중심으로 다뤘습니다. [가져오기](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/base_import/models/base_import.py#L1534) · [정리 후보 처리](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/data_recycle/models/data_recycle_record.py#L66) · [웹 시리얼](Odoo-Module-Atlas.html#iot_webserial) · [하드웨어 드라이버](Odoo-Module-Atlas.html#iot_drivers)

앱으로 등록된 34개 전부의 용도와 주요 공통·연결 모듈의 한국어 설명은 모듈 지도에 담았습니다. 나머지 모듈도 같은 지도에서 공식 분류·설명, 직접 의존·역의존, 모델과 확장 대상, 설치 데이터·권한·시험 파일을 확인할 수 있습니다. 선언 파일만 있는 모듈과 대규모 업무 모듈의 분석 깊이는 구별했습니다. [전체 모듈 지도](Odoo-Module-Atlas.html)
