# 실행 검증 기록

2026년 11월 5일 · Odoo Community 20.0 · `f6229ff5157fc3d417d3b326e1abe0dea1bf93a1`

## 두 가지 설치 조합에서 실행했습니다

| | 1차 | 2차 |
|---|---:|---:|
| 설치한 모듈 수 | 134개 | 160개 |
| 등록된 모델 / 필드 | 642개 / 13,610개 | 691개 / 15,073개 |
| 접근 규칙 행 / 활성 예약 작업 정의 | 1,166개 / 39개 | 1,283개 / 48개 |
| 선택한 Odoo 회귀 시험 | 14개 통과 | 추가 6개 통과 |
| 종료 코드 | 0 | 0 |

1차는 빈 예제 DB에서 시작했습니다. 1차 실행과 브라우저 확인 후 같은 시험 DB에 6개 업무 모듈을 명시적으로 추가 설치했습니다. 의존 모듈과 자동 설치 모듈을 합하면 설치 모듈은 26개 늘었습니다. 같은 DB에서 집계한 변화이며 다른 고객 환경에 그대로 적용되는 숫자는 아닙니다. [1차 DB 조회](runtime-registry.json) · [2차 DB 조회](runtime-expanded.json) · [1차 로그](upstream-tests.txt) · [2차 로그](additional-tests.txt)

2차에서 다음을 확인했습니다.

- 근태 시간이 겹치는 경우 충돌하는 출근 기록을 명시하는 오류가 발생합니다. [근태 시험](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/hr_attendance/tests/test_hr_attendance_constraints.py#L69)
- 비용 제출자가 자기 경비를 승인하려는 경우 권한 경계가 적용됩니다. [경비 시험](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/hr_expense/tests/test_expenses_access_rights.py#L75)
- 두 거래처가 동일한 메일링 연락처로 대응하는 입력을 명단에 넣을 때 연락처 중복을 방지합니다. 실제 캠페인 발송은 이 시험의 범위 밖입니다. [메일링 시험](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/mass_mailing/tests/test_mailing_contact_to_list.py#L106)
- 부분 점수를 허용하는 단일 선택 문항에서 최고 배점 답을 선택하면 점수 비율이 100%가 됩니다. [설문 시험](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/survey/tests/test_survey.py#L312)
- 수리 주문과 부품 이동의 상태 전이를 검사했습니다. [수리 시험](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/repair/tests/test_repair.py#L202)
- 보관 규칙의 후보를 확정하면 대상 레코드는 비활성화되고 처리한 후보는 정리됩니다. [정리 시험](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/data_recycle/tests/test_data_recycle.py#L67)

## 웹 화면과 DB를 대조했습니다

1. 같은 소스에서 직원용 웹 서버를 로컬 주소에 띄웠습니다. 별도 Chrome 세션에서 로그인 화면에 들어가 예제 관리자 계정으로 로그인했습니다. Discuss가 열렸고 앱 선택 메뉴에 CRM·Sales·Invoicing·Inventory·Manufacturing·Employees가 보였습니다.
2. Sales의 견적 목록에서 `S00046`을 클릭했습니다. 주소는 `/odoo/sales/46`이 되었고 문서 번호, Sales Order 상태, 총액 USD 57,500.00을 확인했습니다.
3. 같은 DB에서 주문 46번은 `sale`, 합계 57,500.00 USD, 주문 행 4개였습니다. 서버 로그에는 목록의 `sale.order.web_search_read`와 상세의 `sale.order.web_read`가 모두 HTTP 200으로 남았습니다. 화면 조회에서 청구 생성 버튼을 누르거나 결제를 실행하지 않았습니다. [화면 캡처](demo-sales-order.png) · [화면 발췌](sales-ui.txt) · [DB 조회](browser-order.json) · [HTTP 발췌](browser-http.txt)
4. 로그인 직후 예제 회사에 대해 Odoo의 거래처 정보 보강 서비스가 자동 호출됐고 응답이 돌아왔습니다. 이 실행은 완전 오프라인 환경이 아니었습니다. 로그에서는 호출 주소와 응답을 확인했고, 전송 본문은 캡처하지 않았습니다. Store OS의 데이터·계정은 시험 입력에 사용하지 않았습니다. [HTTP 발췌](browser-http.txt) · [자동 호출 구현](https://github.com/odoo/odoo/blob/f6229ff5157fc3d417d3b326e1abe0dea1bf93a1/addons/partner_autocomplete/models/res_company.py#L37)

산출물인 모듈 지도도 브라우저에서 열었습니다. 전체 663개 중 `l10n_kr`로 필터하면 2개가 표시됐고, 한국 회계를 선택하면 해당 설명과 설치 선언 링크가 열렸습니다. 지도의 원자료는 모듈 선언과 Python·XML의 정적 집계입니다. HTTP 메서드는 테스트 디렉터리 밖에서 이름이 `route`인 데코레이터를 붙인 함수·메서드 수이며 운영 엔드포인트 수와 구분합니다. 화면·권한은 모듈이 직접 등록한 선언 일부를 집계한 것으로 실제 유효 권한은 사용자와 설치 조합에 따라 달라집니다.

## 재현 조건

- Windows, Python 3.12.10, 이 커밋의 `requirements.txt`, Docker PostgreSQL 16.15를 사용했습니다. DB 포트와 HTTP 포트는 루프백으로 한정했습니다. 두 실행 모두 `--with-demo`, `--max-cron-threads=0`, `--stop-after-init`을 사용했습니다. 로그에 선택적 Markdown 렌더러 `markdown2`가 설치되지 않았다는 경고가 있었습니다.
- 별도 빈 시험 DB `odoo_full_rea`와 전용 데이터 디렉터리를 준비하고 PostgreSQL 연결 변수 `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD`를 설정합니다. 아래 예시는 클론한 폴더에서 활성화한 가상환경 기준입니다. HTTP 포트는 비어 있는 로컬 포트로 조정합니다.
- 검증에 쓴 데이터는 Odoo 예제·시험 데이터입니다. `payment_demo`의 상태 전이는 모의 결제 결과입니다. 근태·회계·제조 시험은 실제 Odoo 모델과 PostgreSQL을 썼으며, 직원·재고·전표는 합성 데이터입니다. Python 정적 스캔은 3.14로 따로 실행했습니다.

```powershell
$testTags1 = @(
    '/base:TestIrCron.test_cron_direct_trigger'
    '/base_automation:TestAutomation.test_02_on_create_or_write_restricted'
    '/sale_crm:TestLeadConvertToTicket.test_lead_convert_to_quotation_create'
    '/sale_mrp:TestSaleMrpFlow.test_00_sale_mrp_flow'
    '/mrp:TestTraceability.test_tracking_on_byproducts'
    '/sale_project:TestSaleProject.test_sale_order_with_project_task'
    '/project:TestProjectSharing.test_portal_user_cannot_see_all_assignees'
    '/hr_holidays:TestHolidaysFlow.test_01_leave_request_flow_limited'
    '/website_sale:TestWebsiteSaleCart.test_zero_price_after_pricelist_recompute_blocks_payment'
    '/payment_demo:TestPaymentTransaction.test_apply_updates_confirms_transaction'
    '/account:TestAccountMoveReconcile.test_full_reconcile_bunch_lines'
    '/sale_stock:TestSaleStockMultiCompany.test_warehouse_definition_on_so'
    '/l10n_kr:TestL10nKrAccountMove.test_issuance_type_protected_by_tax_lock_date'
    '/l10n_kr:TestL10nKrAccountMove.test_edocument_number_not_copied'
) -join ','
$testTags2 = @(
    '/mass_mailing:TestMailingContactToList.test_from_partners_duplicate_partners_to_one_contact'
    '/hr_attendance:TestHrAttendance.test_overlap_error_names_conflicting_check_in'
    '/hr_expense:TestExpensesAccessRights.test_expense_user_cant_approve_own_expense'
    '/survey:TestSurveyInternals.test_partial_scores_simple_choice'
    '/repair:TestRepair.test_01_repair_states_transition'
    '/data_recycle:TestDataRecycle.test_recycle_archive'
) -join ','
$labOpts = @('-d','odoo_full_rea','--with-demo','--stop-after-init','--max-cron-threads=0','--http-interface=127.0.0.1','--http-port=18069','--data-dir=../odoo-lab-data')
python ./odoo-bin server @labOpts -i base_automation,sale_crm,sale_mrp,sale_project,hr_holidays,website_sale,payment_demo,l10n_kr,l10n_kr_sale --test-tags=$testTags1
python ./odoo-bin server @labOpts -i mass_mailing,hr_attendance,hr_expense,survey,repair,data_recycle --test-tags=$testTags2
```

DB 집계는 `ir_module_module`에서 `state='installed'`인 행, `ir_model`, `ir_model_fields`, `ir_access`의 전체 행, `ir_cron`에서 `active`인 행을 각각 셌습니다. 주문은 `sale_order`에서 번호로 조회하고 통화와 `sale_order_line`을 대조했습니다. 모듈 지도는 분석 문서 폴더인 `docs/rea`에서 다음 명령으로 다시 생성할 수 있습니다.

```powershell
uv run --no-project --python 3.14 ./evidence/full/scan.py ../..
python ./evidence/full/make_atlas.py
```
