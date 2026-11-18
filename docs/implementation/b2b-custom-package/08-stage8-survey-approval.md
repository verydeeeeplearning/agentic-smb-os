# 8단계 조사 Q2: 발주를 점주 승인 뒤에만 실행하도록 바꾸는 방법

조사일 2026-11-17. 코드는 읽기만 했고 Odoo 서버, 시험, 스크립트는 실행하지 않았습니다.
표기: [확인] 파일을 읽고 확인한 사실. [추정] 코드에서 추론했으나 실행으로 확인하지 않은 내용. [판단] 조사자의 의견.
경로 약어: R = custom_addons/agentic_smb_replenishment, S = custom_addons/agentic_smb

## 결론 먼저
- 현재 재고 보충에는 발주마다 사람의 승인이 없고, 공급자에게 보내는 코드도 없습니다. 발주 문서를 만든 직후 `button_confirm()`을 호출하는 곳이 1곳입니다 (R/models/replenishment.py:315).
- 구현된 점주 승인 기능(`smb.pack.effect`)은 재고 보충에 연결되어 있지 않고, 그대로는 연결할 수 없습니다. 도구 팩 실행 기록과 초안에 연결된 구조이고, 승인 뒤 실행을 Odoo 밖의 실행기가 맡기 때문입니다.
- 권장안은 후보 (가)입니다. 발주 초안까지만 만들고, 보충 전용 승인 요청을 점주가 승인한 뒤에 Odoo 구매 확정을 실행합니다. 이때 '전송'은 Odoo 구매 확정으로 정의합니다.

## 1. 현재 재고 보충의 발주 확정 경로
### 1.1 호출 경로 [확인]
- 작업자 계정이 `POST /smb/v1/replenishment/runs/<ref>/apply`를 호출하면 `record._apply(decision)`이 바로 실행됩니다 (R/controllers/replenishment.py:50-52).
- `_apply`(R/models/replenishment.py:485-549)는 작업자 권한과 실행 계정(443-450), 모델 결정의 형식과 호출 기록 일치(467-483), 사실 해시 일치(496), `task._guard()`(500)를 순서대로 검사합니다.
- `_guard`(157-166)는 환경 검증, 위임 유효(점주 활성, 매장 구성원, 관리자 그룹, `authorization_active`; 151-155), 상태 active 또는 waiting, 기한 미경과를 확인합니다.
- 결정이 `order`이면 `_create_purchase(count)`가 실행됩니다 (504, 295-319). 재고 감시 업무는 그 앞에서 공동 예산 보유를 `reserved`에서 `committed`로 바꿉니다 (R/models/monitor.py:456-461, R/models/budget.py:70-76).
### 1.2 `button_confirm` 위치와 서버 검사 [확인]
- `button_confirm`은 코드 전체에서 1곳이고, 같은 함수의 307-314에서 `purchase.order`를 만든 직후에 호출합니다. `purchase.order`를 만드는 곳도 이 1곳입니다. 취소(`button_cancel`)는 재계획에서만 호출합니다 (R/models/replan.py:77).
- 발주 전 검사는 기존 발주 없음(297), 수량이 사실의 `new_order_qty`와 같음(300), 총액이 업무의 발주 허용액 `budget_minor` 이하(302-304)입니다.
- 발주 후 검사는 상태 'purchase', 금액 일치, 청구서 없음(316-317)입니다. 어긋나면 `_apply` 전체가 되돌려집니다. 입고와 복구에서는 `_purchase_terms_match`(283-293)로 공급자, 단가, 수량, 총액을 다시 대조합니다.
- 예산은 3단계입니다. 업무별 허용액(`budget_minor`, 상한 100000000; 125), 감시의 공동 예산과 보유 장부(예약, 확정, 해제; monitor.py:46, R/portfolio_contract.py:3-72), 포트폴리오 판단의 배분 규칙(portfolio_contract.py:233-290)입니다.
- 포트폴리오 판단은 발주 문서를 만들지 않습니다. 업무와 예산 예약만 만들고 (R/models/portfolio.py:133-176), 발주 문서는 이후 업무 실행의 `order` 결정에서 생깁니다.
### 1.3 사람의 승인과 공급자 발송 [확인]
- 발주마다 사람이 승인하는 단계는 없습니다 (docs/implementation/agentic-smb-os/10-virtual-replenishment.md:11, 20). 사람의 개입은 목표와 허용액 입력, 감시의 등록과 활성화(위임)까지입니다.
- 공급자에게 보내는 코드는 R 모듈에 없습니다. `action_rfq_send`, 메일 템플릿, `requests`, `smtplib` 검색 결과가 0건입니다. 오히려 발송을 막는 설정이 있습니다. 공급자 이메일은 비어 있어야 하고 (replenishment.py:53, R/models/supply.py:74), 발주 생성 때 메일 알림을 끕니다 (307, 310).
- Odoo의 2단계 구매 승인은 이 경로에 적용되지 않을 것으로 판단합니다 [추정, 코드 대조]. 발주는 점주 계정(`_owner_env`, 280-281)으로 확정하고, 점주 그룹은 구매 관리자 권한을 포함하며 (R/security/groups.xml:5), Odoo는 구매 관리자의 확정을 즉시 승인으로 처리합니다 (addons/purchase/models/purchase_order.py:1341). 따라서 구현 기록 10번 110행의 '추가 승인 단계를 우회하지 않는다'는 문장은 이 경로에서 사람 승인을 뜻하지 않습니다.

## 2. 이미 구현된 점주 승인 기능 (agentic_smb)
### 2.1 연결 대상 [확인]
- 대상은 '도구 팩이 만든 초안 1건'입니다. `smb.pack.effect`는 `draft_id`(smb.tool.draft, 필수, 초안당 1건)와 `run_id`(smb.pack.run, 필수)에 연결됩니다 (S/models/pack_effect.py:54-94). Operation, 지출 목표, 임의의 Odoo 문서는 대상이 아닙니다.
- 승인 요청을 열 수 있는 팩은 보내기 도구(effect: external)를 선언한 '일반(generic) 실행' 팩뿐입니다 (S/tool_pack_contract.py:207-213). 현재 보내기 도구는 `sales.settlement` 팩의 `send_settlement_note` 1개입니다 (S/tool_packs/sales.settlement.json:36, S/models/pack_handlers.py:152).
- 재고 보충 팩은 `runtime: own`이고 보내기 도구가 없습니다 (R/tool_packs/inventory.replenishment.json:11, 25-30). 규칙상 own 팩은 보내기 도구를 선언할 수 없습니다 (tool_pack_contract.py:207-209). 승인 화면 계획 문서도 '재고 보충 팩의 승인 계층 편입'을 범위 밖으로 둡니다 (docs/plans/PLAN_owner-approval-screen.md:38).
- 지출 Operation 흐름(`smb.goal`, `smb.operation`)은 합성 시험용입니다. 도구 `synthetic.spend`와 대상 `synthetic-supplier`가 고정이고 (S/models/control_record.py:17-18), 목표 시작에 스냅샷의 `execution_mode == 'synthetic'`이 필요합니다 (control_goal.py:73). 요청별로 사람이 결정하는 단계가 없고 위임 한도 안에서 작업자가 인가합니다 (control_goal.py:214-237). 구매 문서와의 연결은 없습니다.
### 2.2 모델, 상태, 만료 [확인]
- 상태는 승인 대기, 승인됨, 거절됨, 철회됨, 기한 만료, 전송 인가, 결과 불명, 효과 확인, 미실행 확정의 9개이고, 전이표는 `pack_effect_states.py` 1곳입니다 (S/pack_effect_states.py:11-28). 이 파일은 Odoo를 가져오지 않으므로 다른 모듈도 사용할 수 있습니다.
- 만료는 요청 생성 24시간 뒤입니다 (pack_effect.py:31, 197). 15분마다 실행하는 예약 작업이 '승인 대기'와 '승인됨'의 만료 요청을 `expired`로 바꿉니다 (S/data/pack_effect_cron.xml:4-10, pack_effect.py:159-172).
- 요청은 팩 실행이 `verified`로 끝나고 설정 `agentic_smb.live_effects`가 정확히 '1'일 때 열립니다 (S/models/pack_runtime.py:321-323, pack_effect.py:38-40). 관리자가 `_propose`로 나중에 열 수도 있습니다 (pack_effect.py:201-214). 금액은 KRW만 허용합니다 (189).
- 요청 내용(payload)은 보내기 도구의 처리기(`SEND_HANDLERS`)가 초안에서 계산한 상대, 금액, 메시지입니다 (pack_handlers.py:152-158).
### 2.3 승인과 승인 뒤 실행 [확인]
- 점주는 메뉴 '승인 요청'의 마법사로 승인, 거절, 철회, 위임 만들기를 합니다 (S/models/pack_effect_wizard.py:41-120). `_approve`(pack_effect.py:218-240)는 관리자 권한, 만료, 같은 매장의 위임(`_usable_for`: 유효 기간, 승인자의 관리자 권한, 도구, 상대, 한 건당 한도; S/models/control_delegation.py:46-68), 예산 잔액을 확인합니다. 거절과 철회는 이유 1~256자가 필요합니다.
- 승인 뒤 실제 실행은 Odoo 안에서 일어나지 않습니다. Odoo 밖의 실행기(dev/smb_os/pack_executor.py)가 `authorize`를 호출하면 서버가 승인, 만료, 초안 변경 여부(`_check_unchanged`), 위임, 예산을 다시 확인하고 1번만 인가합니다 (pack_effect.py:284-313, S/controllers/pack_effects.py:68-87). 실행기가 공급자 어댑터로 보내고 서명된 영수증을 보고하면 예산이 확정됩니다 (pack_effect.py:327-364).
- 현재 공급자 어댑터는 시험용 `OutboxProvider`(pack_executor.py:31-67)와 `dev/smb_os/mock_outbox.py` 뿐입니다. 후자의 주석은 실제 메시지, 결제, 공급자가 관련되지 않는다고 밝힙니다.
### 2.4 재고 보충 발주를 이 흐름에 연결할 수 있는가 [판단]
- 그대로는 연결할 수 없습니다. (1) `smb.pack.effect`가 일반 실행의 실행 기록과 초안을 필수로 요구합니다. (2) 재고 보충 팩은 보내기 도구를 선언할 수 없습니다. (3) 승인 뒤 실행이 외부 실행기와 공급자 어댑터를 전제하는데, 재고 보충의 실행은 Odoo 안의 구매 확정입니다.
- 재사용할 수 있는 부분은 있습니다. 상태 전이표(순수 모듈), 위임과 예산 모델, 결정 마법사의 구조, 만료 예약 작업, 권한입니다. 점주 그룹 `group_replenishment_manager`는 `group_smb_manager`를 포함하므로 (R/security/groups.xml:5) 승인 권한은 이미 있습니다.
- 예산 체계가 2개입니다. 재고 보충의 허용액과 공동 예산(R), 승인 계층의 위임 예산(`smb.budget.account`, S). 연결 방식에 따라 하나만 쓰거나 둘 다 확인해야 합니다.

## 3. 연결 방식 후보
### 3.0 어느 후보에서도 필요한 변경 [확인: 현재 코드 위치]
1. `_create_purchase`가 `button_confirm`을 바로 호출하지 않도록 초안 생성과 승인 뒤 확정으로 나눕니다 (replenishment.py:295-319).
2. 업무에 '승인 대기' 사유를 추가합니다 (현재 사유 목록 83-87에 없음). `wait` 결정은 확정된 발주(purchase, done)만 허용하므로 초안 상태를 허용해야 합니다 (533-537). `_decision_due`와 `delivery_waiting` 조건도 같습니다 (monitor.py:490-504, R/inventory_control_contract.py:22-28).
3. 모델 지시문과 버전을 고칩니다. 작업자 지시문은 'wait는 확정된 발주가 있을 때만'이라고 정합니다 (dev/smb_os/replenishment_worker.py:200-207). `prompt_version`(replenishment.py:10)도 올려야 합니다.
4. 승인 대기 기간의 업무 기한을 정해야 합니다. 업무 기한은 2시간입니다 (monitor.py:335, portfolio.py:148). 기한이 지나면 `_guard`가 거절하고 (replenishment.py:164) 실행이 실패 처리됩니다 (592-595). 승인 만료 24시간(pack_effect.py:31)과 맞지 않습니다.
5. 공동 예산 보유의 확정 시점을 정해야 합니다. 지금은 발주 생성 때 `committed`입니다 (monitor.py:456-461). 승인 대기 중에는 `reserved`로 유지하고 승인 때 확정하는 방식이 안전합니다 [판단]. 거절과 만료에서는 초안을 취소하고 보유를 해제해야 합니다.
6. 재계획이 초안을 다루지 못합니다. 취소는 'purchase' 상태만 처리하고 (replan.py:75-79), 초안은 `purchase_not_open`으로 점주 확인 보류가 됩니다 (R/portfolio_contract.py:167).
7. 승인 없이 확정되지 않도록 서버에서 막아야 합니다 [추정]. 초안은 Odoo 구매 화면에서 구매 관리자가 직접 확정할 수 있습니다. `purchase.order`를 이미 상속한 곳(replenishment.py:619-622)에 `button_confirm` 검사를 추가해야 합니다.
### 3.1 후보 (가) 발주 초안 + 보충 전용 승인 요청, 승인 뒤 구매 확정
- 방식: `order` 결정이 초안을 만들고 보충 전용 승인 요청(새 모델)을 엽니다. 점주가 승인하면 서버가 `button_confirm`과 기존 확정 후 검사(316-317)를 실행합니다. 상태 전이표는 `pack_effect_states.py`를 가져와 사용합니다.
- 바꿀 파일: R/models/replenishment.py, monitor.py, replan.py, R/portfolio_contract.py, R/inventory_control_contract.py와 Studio 컴파일러, 새 R/models/approval.py와 화면, `ir.access.csv`, 예약 작업, R/tool_packs/inventory.replenishment.json, dev/smb_os/replenishment_worker.py. agentic_smb는 바꾸지 않습니다.
- 위험: 승인함이 2개(기존 '승인 요청'과 보충 전용)가 되고 승인 규칙이 2개 버전으로 갈라질 수 있습니다. 화면을 추가하면 모듈 갱신 절차를 다시 확인해야 합니다 (과거 기록에 `-u agentic_smb`가 `website`가 있는 DB에서 뷰 추가로 실패한 사례가 있으며, 이 모듈에서도 같은지는 확인하지 않았습니다).
- 시험 영향: R 시험 함수 314개 중 발주 흐름 호출(`order()`, `_apply`, `purchase_id` 등)이 있는 파일이 13개입니다 (tests/common.py:116-118의 `order()` 포함). 환경 옵션 '발주 승인 필요'를 두고 기존 환경은 끄면 기존 시험은 그대로 통과할 것으로 봅니다 [추정]. 환경 레코드는 변경할 수 없으므로 (replenishment.py:62-63) 옵션은 생성 때 정해야 합니다. 기본 켜짐으로 하면 `order()`에 승인 단계를 넣어야 합니다.
### 3.2 후보 (나) 기존 `smb.pack.effect`에 발주 문서 참조를 담아 확장
- 방식: 요청 종류를 추가해 `draft_id`, `run_id` 대신 구매 문서 참조를 담습니다. 내용에는 구매 문서 번호, 공급자, 줄 해시, 금액을 넣고 `_check_unchanged`가 구매 문서 줄을 다시 계산해 대조합니다. 승인 뒤 확정은 외부 실행기 대신 서버 내부 단계로 실행합니다.
- 바꿀 파일: S/models/pack_effect.py(필수 필드, 열기, 변경 검사, 인가), pack_effect_wizard.py, S/views/smb_pack_effect_views.xml, pack_effect_view.py, pack_effect_messages.py(오류 코드 대응표), `ir.access.csv`. 그 밖에 (가)의 R 변경 대부분(새 승인 모델 제외)이 필요합니다.
- 장점: 승인함 1개, 만료 작업, 위임, 예산, 화면, 오류 문구를 그대로 사용합니다. 이후 '위임 한도 안의 소액 자동 승인'도 같은 구조로 넣을 수 있습니다 [판단].
- 위험: 승인 계층의 불변 조건을 변경합니다. 내부 구매 확정에 '전송 인가' 상태를 쓰면 이름이 실제 동작과 달라집니다. 시험이 소스의 모든 오류 코드가 대응표에 있는지 확인하므로 (구현 기록 17번 3절) 새 코드마다 대응표를 고쳐야 합니다. 점주가 위임과 예산을 먼저 준비해야 첫 승인이 가능합니다.
- 시험 영향: test_pack_effects.py, test_pack_effect_ui.py, test_pack_effect_expiry.py(승인 화면 신규 시험 46개 포함; 구현 기록 17번 4절), dev/smb_os/test_pack_executor.py, test_pack_effect_view.py, test_pack_effect_messages.py가 범위입니다. 개수는 이번에 다시 세지 않았습니다.
### 3.3 후보 (다) 기존 지출 Operation 흐름 재사용
- 판단: 권장하지 않습니다. 이 흐름은 합성 도구와 합성 대상 1쌍으로 고정되어 있고 (control_record.py:17-18), 요청마다 점주가 결정하는 단계가 없으며, Odoo 문서와 연결이 없습니다. 도구와 대상 상수, 스냅샷 모드 검사, 페이로드 형식을 모두 일반화해도 요청별 승인은 새로 만들어야 합니다.
- 바꿀 파일: S/models/control_goal.py, control_operation.py, control_record.py, 배포 스냅샷과 관련 화면. 영향 시험 수는 세지 않았습니다.
### 3.4 (가)의 변형: Odoo 기본 2단계 구매 승인 사용
- 방식: 회사의 `po_double_validation`을 two_step, 기준 금액을 0으로 설정하고, 구매 관리자가 아닌 전용 구매 계정으로 `button_confirm`을 실행하면 발주가 'to approve' 상태로 남습니다 (purchase_order.py:708-721, 1332-1341). 점주가 Odoo 구매 화면에서 `button_approve`를 누릅니다.
- 한계: 승인 기록이 `smb` 사건 기록과 승인 화면에 남지 않고, 만료와 거절 이유 규칙이 없습니다. 현재 확정 계정이 점주 본인이므로 (replenishment.py:280) 계정 구성을 바꿔야 합니다. 포트폴리오 규칙은 'to approve' 값을 이미 허용합니다 (portfolio_contract.py:15).

## 4. '전송'의 의미별 가능 여부
| 의미 | 현재 코드 | 판단 |
|---|---|---|
| Odoo 구매 확정 | 있음. 초안 생성과 확정을 나누는 것은 Odoo 기본 동작입니다 (`button_confirm`은 draft, sent에서만 동작; purchase_order.py:708-721). 현재 코드는 이미 확정까지 실행합니다 (replenishment.py:315) | 가능. 승인 단계 추가만 필요 |
| 공급자 이메일 | R 모듈에 호출이 없고, 이메일을 막는 검사가 있습니다 (replenishment.py:53, supply.py:74, 307, 310). Odoo 기본 `action_rfq_send`는 메일 작성 창을 여는 화면 동작입니다 (purchase_order.py:617). 발신 메일 서버 설정은 확인하지 않았습니다 | 현재 코드로는 불가. 검사 완화와 승인 뒤 발송 호출을 새로 만들어야 함 |
| 공급자 API | 공급자별 어댑터가 없습니다. 있는 것은 시험용 `OutboxProvider`와 `mock_outbox.py`입니다 (dev/smb_os의 실행기, 시험 공급자, POS 연결 파일을 검색함) | 불가. 공급자 계약과 어댑터가 먼저 필요 |

참고: `_validate`가 운영 기본 회사가 아닌 가상 회사를 요구하므로 (replenishment.py:52) 실제 회사 적용은 별도 항목입니다. 이 검사는 승인 단계와 별개로 바꿔야 합니다.

## 5. 권장안과 사용자 결정 항목
### 권장안: 후보 (가), '전송'은 Odoo 구매 확정으로 정의 [판단]
1. 바꾸는 범위가 재고 보충 모듈로 한정되고, 승인 계층(agentic_smb)의 불변 조건과 시험을 건드리지 않습니다.
2. 현재 코드로 실행할 수 있는 '전송'은 Odoo 구매 확정뿐입니다 (4절). 이메일과 API는 별도 단계가 필요합니다.
3. (나)는 필수 필드, 실행기 전제, 상태 이름을 모두 바꿉니다. 한 곳의 승인함이 필수 조건이 아니면 비용이 이익보다 큽니다.
4. (다)는 구조가 맞지 않습니다. (가)의 변형 3.4는 구현이 가장 작지만 승인 기록과 만료 규칙이 없어 8단계의 '승인 요청' 요구를 채우지 못합니다.
보완: 승인 필요 여부를 환경 옵션으로 두어 기존 시험을 유지하고, `purchase.order.button_confirm` 서버 검사를 반드시 넣습니다. 승인함이 2개가 되는 단점은 상태 전이표와 위임 구조를 (나)와 같게 만들어 이후 합칠 수 있게 관리합니다.
### 사용자가 결정할 항목
1. '전송'의 정의: Odoo 구매 확정만(권장), 확정 뒤 공급자 이메일 포함, 공급자 API 포함. 8단계 완료 기준의 '승인 뒤에만 전송'(docs/plans/PLAN_b2b-custom-package.md:561)이 무엇을 가리키는지 정해야 합니다.
2. 한 곳의 승인함이 필수인가: 필수이면 (나), 아니면 (가).
3. 승인 대기 기간: 업무 기한 2시간과 승인 만료 24시간을 맞추는 방법. 예를 들어 승인 대기 중 업무 기한을 멈추거나, 기한을 24시간 이상으로 바꿉니다.
4. 거절과 만료 뒤 처리: 초안 취소와 예산 해제는 필요합니다. 같은 필요 수량으로 Agent가 다시 요청해도 되는지, 횟수 상한은 몇 번인지 정해야 합니다.
5. 승인 방식: 요청마다 항상 승인할지, 위임 한도 안의 소액은 자동 승인할지. 예산 기준이 허용액과 공동 예산인지 위임 예산인지도 정해야 합니다.
6. 승인자와 알림: 점주만 승인하는지, 대리 승인을 허용하는지. 승인 알림이 없어 점주가 메뉴를 열어야 요청을 알 수 있으므로 (구현 기록 17번 96행) 알림을 8단계 범위에 넣을지 정해야 합니다.
7. 승인 필수 범위: 새 실제 회사 환경은 승인 필수(기본 켜짐), 기존 가상 환경은 시험 유지를 위해 꺼짐으로 두는 방침이 맞는지 정해야 합니다.
### 확인하지 못한 것
- 시험 실행 결과, Odoo 2단계 승인의 실제 동작, 발신 메일 서버 설정, 갱신 절차의 이 모듈 적용 여부, 후보 (나)와 (다)의 영향 시험 개수는 확인하지 않았습니다.
