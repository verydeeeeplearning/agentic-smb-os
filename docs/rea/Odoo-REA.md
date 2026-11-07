# Odoo Community 20.0 역설계 보고서

2026년 11월 5일 · 공식 저장소 `odoo/odoo` · 브랜치 `20.0` · 커밋 `f6229ff5157fc3d417d3b326e1abe0dea1bf93a1`

Odoo에서 **판매, 발주 확정, 입고는 각각 다른 사실**입니다. 한 상품으로 직접 확인했습니다. 재고 5개 중 3개를 팔자 2개가 남았습니다. 같은 판매를 다시 전송하고 10개 발주를 확정한 뒤에도 재고는 2개였습니다. 6개가 들어왔을 때 8개, 나머지 4개가 들어왔을 때 12개가 됐습니다. Store OS에서 참고할 부분은 Agent가 업무를 마칠 때 어떤 기록을 읽어야 하는지입니다. [단계별 DB 조회 결과](evidence/store_flow.json)

요청의 `odor ERP`는 공개 저장소 설명과 이름이 가장 가까운 Odoo로 해석했습니다. 공식 커뮤니티 소스 전체를 단일 브랜치·깊이 1로 클론했습니다. 분석 범위는 소스 구조와 매장 운영 경로입니다. 실행에는 클론한 Python 코드와 로컬 PostgreSQL을 사용했습니다. [공식 저장소](https://github.com/odoo/odoo) · [분석한 커밋](https://github.com/odoo/odoo/commit/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1)

## 1. 판매가 재고와 구매로 이어지는 구조

Odoo 서버는 데이터베이스별로 설치된 모듈을 읽고, 여러 모듈이 확장한 업무 모델을 하나의 레지스트리에 구성합니다. POS와 구매는 각자 설치할 수 있습니다. POS 판매를 창고 이동과 연결하는 코드는 `pos_stock`에, 구매를 입고와 연결하는 코드는 `purchase_stock`에 있습니다. 두 모듈 모두 필요한 모듈이 갖춰지면 자동 설치되도록 선언합니다. 이 버전의 소스에는 최상위 `addons/`에 모듈 선언 파일 647개, `odoo/addons/`에 16개가 있습니다. 여기에는 연결 모듈과 테스트용 모듈도 포함됩니다. [레지스트리](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/orm/registry.py#L86) · [모듈 로더](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/odoo/modules/loading.py#L320) · [POS와 재고의 연결](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/pos_stock/__manifest__.py#L5-L7) · [구매와 재고의 연결](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/purchase_stock/__manifest__.py)

| 단계 | 코드를 따라 확인한 동작 |
|---|---|
| 주문 접수 | POS 화면이 `pos.order.sync_from_ui`를 호출합니다. 서버는 주문 UUID로 기존 주문을 찾습니다. 초안은 갱신하고, 이미 결제된 일부 주문에는 결제 수정 경로를 적용합니다. 주문 UUID에는 DB 고유 제약도 있습니다. [화면 호출](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/point_of_sale/static/src/app/services/pos_store.js#L1792) · [서버 분기](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/point_of_sale/models/pos_order.py#L882-L932) · [고유 제약](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/point_of_sale/models/pos_order.py#L338) |
| 결제와 출고 | 주문을 결제 처리한 뒤 재고 갱신을 호출합니다. 실시간 설정에서는 해당 주문에 출고 기록을 붙입니다. 마감 반영 설정에서는 세션을 닫을 때 주문들을 모아 처리하며, 나중에 배송하는 주문은 별도 경로를 탑니다. [결제 후 처리](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/point_of_sale/models/pos_order.py#L139-L148) · [주문별 분기](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/pos_stock/models/pos_order.py#L25-L50) · [마감 처리](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/pos_stock/models/pos_session.py#L48-L65) |
| 보충 판단 | 예측 재고가 최소 수량보다 적으면, 진행 중인 조달과 발주 단위를 반영해 목표 수량까지 필요한 양을 계산합니다. 구매 경로는 공급처·회사·통화·입고 유형 등의 조건이 맞는 기존 견적요청서(RFQ) 초안을 찾아 재사용합니다. [수량 계산](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/stock/models/stock_orderpoint.py#L499-L516) · [구매 처리](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/purchase_stock/models/stock_rule.py#L59-L138) · [초안을 합치는 조건](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/purchase_stock/models/stock_rule.py#L325-L348) |
| 발주 확정 | 회사의 구매 승인 방식, 금액, 사용자 권한에 따라 발주 확정 또는 승인 대기로 진행합니다. 재고 상품의 발주가 확정되면 입고할 이동 기록을 만듭니다. 이 시점의 입고 수량은 0일 수 있습니다. [확정 분기](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/purchase/models/purchase_order.py#L698-L721) · [승인 조건](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/purchase/models/purchase_order.py#L1332-L1342) · [입고 준비](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/purchase_stock/models/purchase_order.py#L392-L416) |
| 부분 입고 | 받은 수량을 검수하고 잔량을 후속 입고로 남길 수 있습니다. 재고 이동으로 수령량을 계산하는 구매 행은 완료된 이동과 반품을 반영합니다. [입고 검수](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/stock/models/stock_picking.py#L1209) · [잔량 분리](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/stock/models/stock_picking.py#L1430) · [실수령량 계산](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/purchase_stock/models/purchase_order_line.py#L61-L90) |

식당 모듈도 같은 확장 방식을 씁니다. 예를 들어 식당 POS에서 테이블이 지정된 초안 주문을 받으면, 주문 UUID 외에 같은 POS의 같은 테이블에 열린 초안이 있는지도 확인합니다. 소매점 주문의 중복 판별 규칙에 식당의 영업 단위를 더한 사례입니다. 이 분기는 소스로 확인했습니다. [식당 주문 조회](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/pos_restaurant/models/pos_order.py#L31-L41)

## 2. 한 상품으로 실행한 결과

실시간 재고 반영, 공급처 한 곳, 최소 재고 4개, 목표 재고 12개로 설정했습니다. 로컬 시험 계정으로 POS 동기화와 구매·입고 메서드를 호출했습니다. 각 단계에서 ORM의 변경을 DB로 반영한 뒤 해당 상품과 창고 위치의 `stock_quant.quantity` 합계를 SQL로 읽었습니다. 아래 번호는 한 번의 실행에서 나온 레코드 ID입니다. [재현 코드](evidence/store_flow.py) · [실행 결과](evidence/store_flow.json)

| 입력 | 직접 확인한 결과 | 창고 재고 |
|---|---|---:|
| 초기 재고 5개 | 보충 규칙 #7 | 5개 |
| POS에서 3개 판매 | 주문 #9, 결제 #11, 출고 #71 생성 | 2개 |
| 같은 주문을 다시 전송 | 주문·결제·출고 ID가 첫 전송과 같음 | 2개 |
| 보충 규칙 실행 전 | 발주 필요량 10개, 이 상품의 구매 행 0개 | 2개 |
| 같은 규칙을 두 차례 실행 | 구매 초안 #17의 같은 행 #32에 10개, 추가 필요량 0개 | 2개 |
| 스크립트가 발주 확정 | 입고 #72 생성, 누적 수령 0개 | 2개 |
| 6개 입고 후 잔량 보관 선택 | 입고 #72 완료, 남은 4개는 후속 입고 #73에 기록 | 8개 |
| 나머지 4개 입고 | 후속 입고 #73 완료, 누적 수령 10개 | 12개 |

공급처가 없는 별도 상품도 시험했습니다. 보충을 두 번 시도하자 구매 행은 0개였고, 같은 경고 업무 #15가 한 건 남았습니다. 스크립트로 공급처와 가격을 등록한 뒤 다시 보충하자 3개짜리 구매 초안 #18이 생겼습니다. Odoo가 실패를 어디에 남기는지, 어떤 정보를 채워야 진행할 수 있는지를 보여 줍니다. [실행 결과의 `missing_supplier`](evidence/store_flow.json) · [공급처 검사](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/purchase_stock/models/stock_rule.py#L59-L94) · [경고 중복 검사와 기록](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/stock/models/stock_orderpoint.py#L783-L804)

**코드에서 찾은 예외가 하나 더 있습니다.** 실시간 POS 출고의 완료 처리에서 특정 업무 오류(`UserError`, `ValidationError`)가 발생하면 Odoo는 그 완료 시도를 되돌리고 출고 기록은 유지합니다. 주문은 연결된 출고 중 완료되지 않은 건이 있는지 별도로 계산하며, 관리 화면은 해당 출고 건수를 빨간색으로 표시하도록 정의합니다. 따라서 결제 성공을 보고 재고 반영까지 끝났다고 판단하면 이 경우를 놓칩니다. 이 오류 분기와 화면 표시는 소스 판독 결과입니다. [출고 예외 처리](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/pos_stock/models/stock_picking.py#L34-L51) · [상태 계산](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/pos_stock/models/pos_order.py#L14-L18) · [화면 정의](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/pos_stock/views/pos_order_view.xml#L10-L16)

## 3. Store OS의 자율 운영에 참고할 점

| Agent가 답해야 할 질문 | Odoo 분석에서 얻은 설계 기준 |
|---|---|
| “품절 위험을 해소했나?” | 견적요청서가 생긴 시점에는 보충 예정량, 발주를 확정한 시점에는 미입고량, 입고가 끝난 시점에는 실제 가용 수량을 읽을 수 있어야 합니다. 이번 사례에서 발주 직후의 실재고 2개와 최종 12개를 구별한 것이 그 예입니다. |
| “연결이 끊겨 같은 작업을 다시 해도 되나?” | 원주문 식별자와 이미 생긴 결제·출고 기록을 함께 조회하면 직전 결과를 복원할 수 있습니다. 같은 수요를 다시 확인한 경우와 새로운 판매로 수요가 늘어난 경우도 구별해야 합니다. 전자는 보충량을 유지하고 후자는 기존 구매 행을 늘릴 수 있습니다. |
| “공급처가 없어 막혔을 때 무엇을 맡길까?” | Odoo에서는 실패 사유와 상품이 연결됩니다. Store OS에서는 Agent가 매장에 위임된 거래처·단가 조건을 확인해 후보를 찾고, 필요한 조건을 확보한 뒤 같은 업무를 재개하는 경로를 설계할 수 있습니다. 이 설계의 평가는 예외를 닫았는지와 실제 입고 결과까지 추적해야 합니다. |
| “같은 회사의 여러 매장 중 어느 곳의 재고인가?” | Odoo의 주문 접근 규칙은 회사 단위를 사용하고 재고 보충 규칙은 상품·위치·회사를 구분합니다. Store OS에 연동한다면 매장과 POS 설정·창고 위치의 대응 관계를 명시하고, 해당 매장의 위임 범위에서만 실행할 수 있어야 합니다. [POS 접근 규칙](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/point_of_sale/security/ir.access.csv#L4-L9) · [보충 규칙의 고유 조건](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/stock/models/stock_orderpoint.py#L124-L132) |

외부 연동을 검토할 때 참고할 진입점은 `rpc` 모듈의 `POST /json/2/<model>/<method>`입니다. 코드는 bearer 인증의 `rpc` 범위와 공개 모델 메서드를 사용합니다. 이번 시험은 해당 HTTP 경로 안쪽의 모델 메서드를 호출했습니다. 매장별 최소 권한, 네트워크 재시도와 동시 요청, 외부 결제·발주 발송은 별도 검증 범위입니다. [외부 API 컨트롤러](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/rpc/controllers/json2.py#L48-L86)

## 검증 범위와 재현

- Windows의 Python 3.12.10, 클론한 Odoo 20.0, 별도 Docker의 PostgreSQL 16.15를 사용했습니다. 예제 데이터가 있는 `odoo_rea` DB에 `pos_stock`과 `purchase_stock`을 설치했습니다.
- Odoo가 제공하는 회귀 테스트 3개를 골라 실행했습니다. 결제 주문 재전송, 별도 출고 수요 두 건에 따른 같은 구매 행의 수량 증가, 10개 중 6개·4개를 나눠 받는 경우 모두 통과했습니다. [시험 이름과 결과 로그](evidence/upstream-tests.txt)
- 위 표의 보충 규칙 호출, 발주 확정, 실물 수령을 대신한 수량 입력, 공급처 등록은 재현 스크립트가 수행했습니다. 제품 Agent, 브라우저 조작, 실제 공급처 또는 카드 단말기는 실행 범위 밖입니다. Store OS 적용 내용은 설계 제안입니다.
- 재현하려면 같은 커밋을 체크아웃하고 `requirements.txt`로 환경을 준비합니다. 별도 PostgreSQL에 빈 `odoo_rea` DB를 만들고 시험 접속용 `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD`를 설정합니다. 아래는 클론 폴더에서 가상환경을 활성화한 뒤 실행하는 PowerShell 명령입니다. 셸은 시나리오를 마치면 트랜잭션을 롤백합니다.

```powershell
$testTags = '/point_of_sale:TestPointOfSaleFlow.test_paid_order_synced_twice_no_duplicate_change,/purchase_stock:TestReorderingRule.test_reordering_rule_triggered_two_times,/purchase_stock:TestPurchaseStockReports.test_vendor_delay_report_with_backorder'
python ./odoo-bin server -d odoo_rea -i pos_stock,purchase_stock --with-demo --test-tags=$testTags --stop-after-init --http-interface=127.0.0.1 --http-port=0 --max-cron-threads=0
Get-Content -Raw -Encoding utf8 ./docs/rea/evidence/store_flow.py | python ./odoo-bin shell -d odoo_rea --no-http --max-cron-threads=0
```
