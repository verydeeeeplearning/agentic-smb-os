# 구현 계획: P3 결정함, 위임과 한도, 업무 규칙 층

**상태**: 초안 (승인 전)
**시작일**: 시작 전
**최종 수정일**: 2026-11-20
**상위 문서**: [구현 설계](../design/b2b-custom-package/implementation-design-20261120.md) 6절 P3, [보강 계획 목록](PLAN_reinforce-index.md)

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

P1은 결정 원본 등록 구조와 알림 기록 `smb.decision.notice`, 할 일, 기한 1시간 전 알림, 만료 알림을 화면 없이 만듭니다(설계 6절 P1). P2는 업무 기능 13개와 역할 템플릿, 메뉴 7개, 화면 조각 등록 구조의 계약을 만듭니다(설계 6절 P2). 그러나 P2가 끝나도 대표가 휴대폰에서 결정하는 화면, 대신 결정할 사람, 금액 기준, 고객이 고칠 수 있는 업무 규칙은 없습니다. 지금 코드의 상태는 다음과 같습니다(사실).

- 발주 승인은 목표 주인만 할 수 있습니다(`custom_addons/agentic_smb_replenishment/models/approval.py:114-123`). 고객 환경은 등록할 때 `approval_required=True`가 되고(`custom_addons/agentic_smb_replenishment/models/replenishment.py:247`), 고객 방식의 검사 규칙 `approval_on`이 이 값을 요구하므로(`replenishment.py:41,63`) 1,000원 발주도 대표가 승인해야 합니다. 금액 기준과 범위는 어디에도 없습니다.
- `smb.delegation`은 시스템에 외부 전송 범위를 허락하는 기록이며 받는 사람 항목이 없습니다(`custom_addons/agentic_smb/models/control_delegation.py:19-36`). 예산 계정은 기간이 없는 누적 합계여서 하루 합계를 계산할 수 없습니다(`custom_addons/agentic_smb/models/control_budget.py:6-18`).
- 승인 요청에는 판단 run을 가리키는 항목이 없습니다(`approval.py:55-68`). run은 목표의 `active_run_id`로만 찾을 수 있습니다(`replenishment.py:282,456`).
- 발주 문서의 `create`·`write` 검사는 승인 상태만 확인하고 금액을 다시 검사하지 않습니다(`approval.py:261-291`).
- 고객별 대응표는 POS 상품 대응 1종류이고, 연결별 상품 코드로만 대응합니다(`custom_addons/agentic_smb_pos_sales/models/pos_sales.py:617-637`). 코드 없는 상품은 대응할 수 없습니다(`pos_sales.py:610-611`).
- 저장소에 `migrations` 폴더가 하나도 없습니다(`custom_addons` 아래 검색 결과 0개).
- 이 제품의 JS는 Workflow Studio 1개뿐이고(`custom_addons/agentic_smb_replenishment/__manifest__.py:10-14`), 첫 화면(오늘 화면)이 없습니다.

따라서 이 계획은 결정 카드 화면과 행동 함수, 결정 위임과 금액 기준, 업무 규칙 층과 규칙표, 오늘 화면을 만듭니다. 순서 3의 앞 절반이며, P4(자료 형식)와 P5(workflow)가 이 계획의 규칙 층과 결정함을 씁니다.

### 1.2 목표

- 대표가 결정함 1곳에서 발주 승인과 외부 전송 승인, 결정이 필요 없는 알림 3가지를 카드로 보고, 휴대폰에서 알림을 누른 뒤 터치 3번 이하로 승인합니다(UXB1).
- 대표(R1)가 만든 결정 위임 기록 `smb.decision.delegate`로만 다른 사람(예를 들어 실장)이 금액 한도 안에서 발주를 대신 승인합니다. 금액 범위(`per_order` 또는 `per_day`)는 기본값 없이 반드시 정합니다.
- 위임 한도, 승인 기준, 발주 문서 검사가 같은 순수 함수 `within()`을 쓰고, 하루 합계는 사업장별 계수 행을 잠근 뒤 계산합니다(E32).
- 금액 기준 자동 승인(`auto_approve`)을 만들되 기본값은 '모든 발주에 승인 필요'로 둡니다(U3 추천).
- 새 모듈 `agentic_smb_rules`에 대응, 단위 환산, 규칙 값, 규칙 서비스, 규칙표 화면을 두고, POS 상품 대응을 저장소의 첫 `migrations` 작업으로 옮깁니다(E50, E51).
- 오늘 화면(Owl client action 1개)과 화면 조각 4개를 시안을 먼저 만든 뒤 구현합니다.
- 코어에 표시 이름 모델 `smb.display.term`을 둡니다.

### 1.3 범위 밖

| 항목 | 넘기는 곳과 이유 |
|---|---|
| 규칙 제안과 질문 기록의 연결(5.4절 7번의 질문 부분) | P5. 질문 기록 `smb.agent.question`은 P5가 만듭니다(설계 6절 P3, P5). 이 계획은 제안 revision까지만 만듭니다. |
| 레시피(`smb.rule.recipe`)와 `explode` | 설계 6절 P3의 내용 목록에 없습니다. 12절에 적고, 필요한 계획에서 정합니다. |
| 상품 이름과 바코드로 하는 POS 대응 | 규칙 모델은 출처 종류를 받을 수 있게 만들지만, POS 읽기는 상품 코드만 씁니다. 이름을 키로 쓰면 POS 계약(`dev/smb_os/contracts/pos-sales-contract.json:22`)이 바뀌므로 12절에 적고 뒤 계획으로 넘깁니다. |
| '수량을 고쳐서 승인' | 만들지 않습니다(E33). |
| 외부 전송 승인의 기한 알림, 만료 알림, '다시 요청', 위임 | 1차 구현에서 빼고, 외부 전송 승인은 지금처럼 관리자만 결정합니다(5.1절 5번과 6번, 5.2절 7번). |
| 재고 보충 설정 화면, 거래 조건의 `product.supplierinfo` 이전, 수량 범위, 거래 조건 고정 | P6(5.21절). |
| 사용 속도로 계산하는 영향 문장 | 1차 카드는 재고와 기준만 보여 줍니다(5.1절 표). |
| 업무 기능 그룹으로 기존 검사 바꾸기(역할 2단계) | P7(5.3절 5번). |
| 직원 경고와 파트너 숫자 조각 | 뒤 계획(5.14절 2번). |
| 진단 양식으로 규칙 제안 만들기(`intake-seed-rules`) | 5.20절. P3 뒤의 별도 작업입니다. |
| 플랫폼 계약 파일 `platform-limits.json` | P1(5.4절 1번). 이 계획은 그 파일을 읽기만 합니다. |
| 구성 자료 요약에 규칙 종류 더하기 | P8b(5.18절). |
| 제품 이름과 브랜드 색 확정 | 사용자 결정 U6, U13. 정하기 전에는 '[제품 이름]'과 Odoo 기본 색 `#71639e`을 씁니다. |

### 1.4 성공 기준

- [ ] 대표가 만든 위임 기록의 한도 안에서 실장 계정이 결정함 카드로 발주를 승인하고, 발주가 확정됩니다. 이벤트에는 실장이, 발주서에는 목표 주인이 기록되며, 카드와 기록 화면에 두 사람이 모두 보입니다.
- [ ] 한도 밖, 기간 밖, 철회 뒤, 사업장 구성원에서 빠진 뒤, 위임을 만든 대표가 R1을 잃은 뒤에는 실장의 승인이 거절되고 요청과 발주가 바뀌지 않습니다.
- [ ] 하루 합계 기준에서 한도 안의 승인 2건이 동시에 들어와도 합계가 한도를 넘는 두 번째 승인은 거절됩니다(잠금 시점 시험).
- [ ] 직원이 `purchase.order`나 `purchase.order.line`의 `create`, `write`로 금액 기준을 우회해 발주를 확정하거나 승인된 금액을 늘리는 경로가 모두 거절됩니다.
- [ ] 금액 기준 규칙이 없거나 끝난(`retired`) 상태에서는 모든 발주가 지금처럼 승인을 요구합니다. 규칙을 확정한 뒤 시작한 목표의 기준 아래 발주는 `auto_approve`로 확정되고, 이벤트에 규칙의 참조와 revision이 남습니다. 규칙 확정 전에 시작한 목표에는 새 규칙이 적용되지 않습니다.
- [ ] 기한이 지난 뒤에 승인, 위임, 자동 승인이 일어나는 경로가 하나도 없음을 시험이 고정합니다(E27). 늦은 승인은 두 원본 모두 화면에 '기한이 지나 처리하지 않았습니다'로 보입니다.
- [ ] 휴대폰 폭(375px)에서 알림(할 일 표시)을 누른 뒤 결정함 카드의 '승인'까지 터치 3번 이하입니다(UXB1). 터치 수는 실제 브라우저에서 확인해 기록합니다.
- [ ] 규칙표에서 확정한 대응으로, 대응을 기다리던 POS 주문이 다시 처리되어 `ready`가 되고 판매 주문으로 반영됩니다.
- [ ] POS 상품 대응 이전 뒤 지난 반영 기록의 '반영에 사용한 상품 대응'이 이전과 같은 글로 읽히고, `smb_pos_sales_mapping` 표의 행 수가 줄지 않습니다(업그레이드 손실 검사, `saas/domain/fingerprint.py:12,74-88`).
- [ ] 돈 규칙은 대표만 확정하고, 확인 창이 이전 값, 새 값, 그 값이 허락하는 일을 보여 줍니다. Agent와 사업장 관리자의 확정 시도는 거절됩니다.
- [ ] 오늘 화면이 조각 4개('결정할 것', '아침 숫자', 'Agent가 한 일', '내 할 일')를 사용자 권한으로 보여 주고, 볼 수 없는 사업장의 자료가 나오지 않습니다.
- [ ] 새 화면(결정함, 결정 위임, 규칙표, 오늘 화면)을 실제 브라우저에서 PC 폭과 375px 폭으로 1번 이상 확인했습니다.
- [ ] 템플릿 4개를 갱신했고, Windows와 Docker의 Odoo 전체 회귀, `dev/smb_os`, `saas/` 시험이 기준 수 이상 통과하며, 8단계 재고 보충 e2e, 2단계와 4단계 POS e2e가 다시 통과합니다.

## 2. 조사한 사실 (2026-11-20)

이번에 코드에서 직접 확인한 것만 적었습니다. P1, P2가 아직 구현되지 않았으므로 두 계획이 만들 것은 이 표에 없습니다.

| 항목 | 사실 |
|---|---|
| 발주 승인의 결정자 | `_decider()`가 `role(env, 'manager')`, `_scope(active=True)`, `task.owner_id == env.user`를 확인하고, 목표와 요청을 이 순서로 잠급니다(`approval.py:114-123`). 승인, 거절, 철회 모두 이 함수를 씁니다(`approval.py:132,163`). |
| 승인의 재확인 | `_approve`는 기한(`approval.py:134-135`, 지나면 `approval_expired` 오류), 목표와 감시(`_effect_scope`, `_guard`), 발주 초안의 조건(`_purchase_terms_match`), 아직 필요한지(`new_order_qty`)를 다시 확인한 뒤 `approve`, `confirm` 두 이동을 한 트랜잭션에서 합니다(`approval.py:130-153`). 발주 확정은 목표 주인의 환경으로 합니다(`approval.py:145`, `replenishment.py:490-491`). |
| 승인의 멱등 | 승인, 거절, 철회는 요청 키를 받지 않습니다. 두 번째 누름은 `approval_not_pending`으로 거절됩니다(`approval.py:125-127`). |
| 승인 상태표 | `pending -> approve/decline/withdraw/expire`, `approved -> confirm`이며 다른 이동은 없습니다(`custom_addons/agentic_smb_replenishment/approval_states.py:21-25`). Odoo를 import하지 않는 순수 파일입니다(`approval_states.py:7-8`). |
| 승인 요청을 여는 곳 | `ReplenishmentTask._create_purchase`가 `approval_required`일 때 초안과 요청을 만들고(`replenishment.py:562-565`), 아니면 바로 `button_confirm`합니다(`replenishment.py:566-570`). 이 함수는 run의 `_apply`에서 목표와 run을 잠근 뒤 불립니다(`replenishment.py:694-701,739-757`). 감시 목표는 승인이 필요 없을 때만 예산을 먼저 확정합니다(`monitor.py:545-550`). |
| 발주 문서 검사 | `create`는 확정 상태로 만들기와 다른 사람의 목표 발주를 막고(`approval.py:269-281`), `write`, `button_confirm`, `button_approve`는 요청이 `approved`일 때만 확정 상태를 허용합니다(`approval.py:261-299`). 금액은 다시 보지 않습니다. |
| 발주 조건 검사 | `_purchase_terms_match`가 공급자, 통화, 입고 유형, 품목 1줄, 단위, 세금 없음, 단가, 수량, 합계, 발주 허용액을 확인합니다(`replenishment.py:510-520`). |
| 목표 주인의 권한 | `_authorized()`는 목표 주인이 활성 사용자, 사업장 구성원, `group_replenishment_manager`인지 확인합니다(`replenishment.py:344-348`). |
| 감시 다시 열기 | `monitor.line._reopen()`은 `group_replenishment_manager`와 감시 주인을 요구하고(`monitor.py:177-182,491-493`), 목표가 `failed`나 `cancelled`일 때만 됩니다(`monitor.py:496-497`). 다음 확인에서 재고가 여전히 모자라야 새 목표가 생깁니다(`monitor.py:487-490`). |
| 감시 한도 | 감시는 누적 업무 수가 `max_tasks`에 도달하면 `limit_reached`가 되어 목표를 만들지 않습니다(`monitor.py:364-365`). |
| 외부 전송 승인 | `smb.pack.effect._approve`는 관리자 역할, 위임의 `_usable_for`, 예산을 확인하고, 기한이 지났으면 `expired`로 저장한 뒤 오류 없이 돌려줍니다(`custom_addons/agentic_smb/models/pack_effect.py:218-240`). 초안마다 요청은 1개입니다(`pack_effect.py:94`). |
| 통제 기록 | `smb.control.record`는 직접 `create`, `write`, `unlink`를 막고(`custom_addons/agentic_smb/models/control_record.py:137-145`), `_make`, `_set`, `_scope`, `_lock`, `_event`를 제공합니다(`control_record.py:147-182`). 요청 키는 `lookup`, `remember`로 처리합니다(`control_record.py:105-122`). |
| 위임 기록의 선례 | `smb.delegation._grant`, `_revoke`가 요청 키, revision 확인, 이벤트 `delegation.granted`, `.revoked`를 씁니다(`control_delegation.py:70-109`). `_usable_for`는 위임자가 아직 관리자이고 사업장을 읽을 수 있는지 사용 시점에 다시 확인합니다(`control_delegation.py:46-68`). |
| 사업장 시간대 | `smb.store.timezone`(기본값 `Asia/Seoul`)이 있고 `pytz`로 검사합니다(`custom_addons/agentic_smb/models/smb_store.py:3,21,38-41`). `smb.store`는 통제 기록이 아니며 대표를 가리키는 항목이 없습니다(`smb_store.py:15-27`). |
| POS 대응 모델 | `smb.pos.sales.mapping`(연결, 코드, 상품, `active`/`retired`, revision, 정한 사람)은 통제 기록이고, 연결과 코드마다 적용 중인 행이 1개입니다(`pos_sales.py:617-637`). |
| POS 대응 쓰기 | `_map_product`는 관리자 역할, 코드 검사, 상품 검사(활성, `sale_ok`, `consu`, 같은 회사), 요청 키를 확인한 뒤 이전 행을 끝내고 revision n+1을 만들며 `_refresh_pos_readiness`를 부릅니다(`pos_sales.py:338-370`). 대응 해제는 `_unmap_product`입니다(`pos_sales.py:372-389`). |
| POS 대응 읽기 | 대기 상태 계산(`pos_sales.py:391-404`), 반영(`pos_sales.py:697-702`), 상품 목록의 대응 표시(`pos_sales.py:601-606`), 반영 기록의 대응 글(`pos_sales.py:807-814`)이 모두 `smb.pos.sales.mapping`을 직접 읽습니다. 반영 기록은 `mapping_refs`에 대응의 `public_id`와 revision을 남깁니다(`pos_sales.py:737`). |
| POS 대응을 읽는 다른 코드 | control plane의 인수 점검 script가 `smb.pos.sales.mapping`을 직접 읽습니다(`saas/infrastructure/odoo_scripts/acceptance_facts.py:60`). e2e script 3개가 `connection._map_product`를 부릅니다(`docs/implementation/b2b-custom-package/stage2/shell_e2e.py:91`, `stage4/shell_connector.py:57`, `stage8/shell_replenishment.py:95`). |
| 업그레이드 손실 검사 | `smb_%` 표가 사라지거나 행이 줄면 손실로 보고합니다(`saas/domain/fingerprint.py:12,74-88`). 따라서 대응 이전에서 옛 표를 지우거나 행을 지우면 업그레이드가 실패합니다. |
| 모듈 버전 | 코어 `20.0.11.0.0`, 재고 보충 `20.0.10.0.0`, POS `20.0.1.3.0`입니다(각 `__manifest__.py`). 재고 보충은 `purchase_stock`, POS는 `sale_stock`에 의존하므로 둘 다 이미 `product`를 설치합니다. |
| 필수 묶음 | `platform.core`의 모듈은 `agentic_smb` 1개입니다(`saas/config/bundles.json:3-9`). |
| Docker 시험 실행기 | 허용하는 모듈 조합이 3가지로 고정되어 있습니다(`dev/smb_os/docker/run_tests.py:17-20`). 새 모듈은 이 목록에 없으면 실행되지 않습니다. |
| 승인 시험의 도구 | `mails()`는 `mail.mail` 행 수를 집계합니다(`custom_addons/agentic_smb_replenishment/tests/test_replenishment_approval.py:65-66`). 잠금 시점 시험은 다른 결정을 SQL로 먼저 써 두고 부릅니다(`test_replenishment_approval.py:397-405`). 만료는 SQL로 기한을 앞당긴 뒤 작업을 부릅니다(`test_replenishment_approval.py:511-514`). |
| 화면 시험의 형태 | `get_views`로 버튼과 그룹을 확인합니다(`custom_addons/agentic_smb/tests/test_pack_effect_ui.py:21-40`). 화면 JS 시험은 하나도 없습니다(q4 6.2절). |
| 승인 화면 | 발주 승인 상세의 버튼은 `group_replenishment_manager`에게만 보이고(`custom_addons/agentic_smb_replenishment/views/approval_views.xml:26-31`), 메뉴 '발주 승인'은 '가상 재고 보충' 아래에 있습니다(`approval_views.xml:150`, `replenishment_views.xml:10`). |
| e2e 기준 | 8단계 재고 보충 e2e는 점검 34개이고 실제 모델 호출 12번, 1,824 micro USD를 썼습니다. 2단계 e2e는 점검 38개, 호출 2번, 327 micro USD이고, 4단계 e2e는 점검 32개이며 모델을 부르지 않습니다(각 `result-*.json`). |
| 터치 기준 | 대표용 화면은 360px 폭에서 먼저 확인하고 터치 영역은 44px 이상입니다(`DESIGN.md:139`). |
| Odoo 할 일 표시 | 상단의 할 일 건수는 기한이 지났거나 오늘인 할 일만 더합니다(`addons/mail/controllers/webclient.py:178`, `addons/mail/models/res_users.py:581-583`). 휴대폰 폭에서 할 일 묶음을 누르면 칸반이 열리고(`addons/mail/static/src/core/web/activity_menu.js:90-93`), PC에서는 모델의 `_systray_view`(기본값 `list`)가 열립니다(`res_users.py:587`). |
| 모듈 갱신의 새 의존 | `-u base`는 설치된 모든 모듈을 갱신하고(`odoo/addons/base/models/ir_module.py:720-729`), 갱신하는 모듈의 새 의존 모듈이 설치되지 않았으면 함께 설치합니다(`ir_module.py:758-768`). control plane의 갱신은 `-u`만 씁니다(`saas/infrastructure/odoo_runner.py:44`). 템플릿을 새로 만드는 명령 `build-template --bundles platform.core`가 있습니다(`saas/infrastructure/cli.py:7`). |

## 3. 설계 결정 (Clean Architecture 대응)

### 3.1 계층 대응

| 계층 | 구성 요소 | 책임 |
|---|---|---|
| Domain | `custom_addons/agentic_smb/decision_limits.py`(신규: `within()`, 범위 값 검사, 위임 기간 판단), `custom_addons/agentic_smb_replenishment/approval_states.py`(기존, `auto_approve` 이동 추가), `custom_addons/agentic_smb_rules/rule_logic.py`(신규: 말 정규화, 단위 계수 계산, 값 해석 목록, 규칙 키 선언 검사, 규칙 상태표), `custom_addons/agentic_smb_workspace/home_contract.py`(신규: 오늘 화면 자료의 모양과 검사) | 표준 라이브러리만 import합니다. 금액 비교, 범위 계산, 상태 이동, 말 정규화를 Odoo 없이 판단합니다. 현지 날짜는 Application 층이 `pytz`로 계산해 날짜 값으로 넘깁니다. |
| Application | 코어의 `smb.decision.delegate._grant`, `._revoke`, `._allows`(신규), `smb.decision.day.total._add`(신규), `smb.display.term._rename`(신규). 재고 보충의 `smb.replenishment.approval._decider`, `._approve`(변경), `._auto_approve`(신규). workspace의 `smb.decision.notice._act`(신규), 오늘 화면 서비스 `smb.workspace.home._for_user`(신규). 규칙 모듈의 `smb.rule.alias`, `smb.rule.unit`, `smb.rule.value`의 `_propose`, `_confirm`, `_retire`(신규)와 `smb.rule.service`의 `resolve`, `convert`, `value`(신규) | 역할, 사업장 범위, 잠금 순서, 요청 키, 이벤트를 처리하고 순수 규칙을 부릅니다. 바깥 일은 등록된 처리기로만 합니다. |
| Interface Adapters | 결정 원본 구현(`_decision_cards`, `_decision_act`. P1이 등록한 것을 이 계획에서 넓힘), 규칙 변경 수신기(POS 모듈이 `pos_item_code`에 등록), 화면 정의(칸반, 목록, 양식, 마법사), controller `/smb/v1/home`(신규), 오류 문장표(`approval_messages.py`와 규칙 모듈의 `rule_messages.py`) | 업무 규칙을 두지 않습니다. 화면 입력을 서비스 함수 인자로 바꾸고, 서버 거절을 한국어 문장으로 바꿉니다. 버튼과 controller는 서비스 함수만 부릅니다(소스 검사 시험으로 고정). |
| Frameworks & Drivers | Odoo ORM, `mail.activity`, Owl client action `agentic_smb_workspace.today`, `ir.cron`, `migrations/` 스크립트, 데이터 파일(`rules/*.json`, 접근 행, 메뉴) | Odoo 설정과 실행 환경입니다. 바꿔도 Domain과 Application을 고치지 않게 둡니다. |

### 3.2 주요 결정

| 결정 | 이유 | 감수하는 점 |
|---|---|---|
| 결정 위임은 코어의 통제 기록 `smb.decision.delegate`(사업장, 넘기는 사람, 받는 사람, 원본 종류, 한도, 범위, 시작과 끝, 상태, revision)로만 만들고, `_grant`와 `_revoke`는 대표(R1)만 부릅니다. 회사 설정(R13)은 목록을 읽기만 합니다(E32). | 결정 권한을 검사하는 곳이 1곳이어야 우회 경로가 생기지 않습니다. 기존 `smb.delegation._grant`의 요청 키, 이벤트, revision 방식(`control_delegation.py:70-109`)을 따릅니다. | R1과 R13의 판단은 P2가 만드는 업무 기능 표시 그룹에 의존합니다(4.2절). |
| 범위 `per_order`, `per_day`는 필수이며 기본값이 없습니다. 위임 한도, 승인 기준, 발주 문서 검사는 모두 `decision_limits.within(scope, limit_minor, amount_minor, day_total_minor)`를 씁니다(E32). | 같은 함수를 쓰면 화면, 서버, 문서 검사가 다르게 판단할 수 없습니다. 범위가 없으면 거래처를 나눈 발주의 합계가 대표 모르게 커질 수 있습니다. | 한도와 같은 금액은 허용으로 정합니다(판단). 시험이 이 경계를 고정합니다. |
| 하루 합계는 코어의 계수 행 `smb.decision.day.total`(사업장, 종류 `purchase`, 현지 날짜, 합계, revision)을 `_lock`으로 잠근 뒤 읽고 더합니다. 발주를 확정하는 모든 경로(대표 승인, 위임 승인, 자동 승인, 가상 환경의 즉시 확정)가 같은 순서로 잠급니다. | 잠금이 없으면 동시에 들어온 승인 2건이 하루 한도 검사를 함께 통과합니다(E32). 사업장과 종류마다 행이 1개이면 잠금 대상이 분명합니다. | 확정 뒤에 취소된 발주의 금액은 합계에서 빼지 않습니다(판단, 한도를 넘지 않는 쪽). 12절에 적습니다. |
| 잠금 순서는 목표, 요청, 위임, 사업장 계수 행입니다. 목표와 요청의 순서는 지금 `_decider`와 같습니다(`approval.py:114-123`). 자동 승인은 run의 `_apply` 안에서 목표와 run을 잠근 뒤(`replenishment.py:694-701`) 요청, 계수 행 순서로 잠급니다. | 모든 경로가 같은 순서로 잠가야 교착이 생기지 않습니다. | 자동 승인 경로에는 위임 잠금이 없습니다. |
| 위임으로 결정할 때 받는 사람은 결정 시점에도 사업장 구성원이고 `group_smb_manager`를 가져야 합니다(지금 `_decider`의 역할 검사, `approval.py:116`). 위임을 만든 대표도 결정 시점에 R1과 사업장 구성원 자격을 가져야 합니다. | 기존 `_usable_for`가 위임자의 권한을 사용 시점에 다시 확인하는 방식(`control_delegation.py:56-64`)과 같게 해, 대표가 빠진 뒤 위임이 남아 쓰이는 일을 막습니다(판단). | 대표의 R1을 빼면 그 대표가 만든 위임을 모두 쓸 수 없게 됩니다. 위임 화면에 이 사실을 적습니다. |
| `decided_by_id`에는 결정한 사람(받는 사람)을 남기고, 발주 확정은 지금처럼 목표 주인의 환경에서 합니다(5.2절 2번, `approval.py:145`). | 발주서의 기록과 Odoo의 구매 권한 판단을 바꾸지 않습니다. | 이벤트의 행위자와 발주서의 기록자가 다를 수 있으므로 카드와 기록 화면에 두 사람을 모두 보여 줍니다. |
| 고객 환경의 `approval_required=True`는 그대로 두고, 금액 기준은 업무 규칙 값 `purchase.approval_threshold`(재고 보충 환경 범위)로 읽습니다. 기준 아래 발주도 승인 요청을 만들고 새 이동 `auto_approve`로 승인 상태로 옮긴 뒤 같은 확정 경로를 거칩니다(5.2절 4번). | `approval_required`는 고객 방식의 검사 규칙(`replenishment.py:41,63`)과 문서 검사(`approval.py:266,277`)가 요구하므로 끌 수 없습니다. 기록을 같은 모양으로 남겨야 사람 승인과 자동 승인을 같은 화면과 검사로 볼 수 있습니다. | 12절에 설계 문장과의 차이를 적습니다. |
| 금액 기준 규칙의 기본값은 '모든 발주에 승인 필요'(규칙 없음)입니다(사용자 결정 U3, 추천: 기능은 만들고 기본값은 끔). 규칙은 목표가 시작한 시각에 적용 중이던 확정 revision을 읽습니다(`value(..., as_of=목표 시작 시각)`). | 진행 중인 목표에 새 돈 규칙이 적용되면 대표가 승인을 기대한 발주가 자동으로 확정될 수 있습니다(5.4절 5번). | U3를 사용자가 다르게 정하면 기본값 1곳(규칙 키 선언의 `default`)만 바꿉니다. |
| 승인 요청에 `run_id`(발주를 낸 run)를 더하고 `_open`에서 `task.active_run_id`로 채웁니다(`replenishment.py:456`). 이전 요청은 비워 둡니다. | 카드의 이유 문장이 run의 `summary`와 고정된 사실을 바로 읽어야 합니다(5.1절 표). 실제 고객이 없으므로(E4) 이전 자료를 채우는 작업은 만들지 않습니다(판단). | 이전 요청의 카드에는 판단 기록이 '없음'으로 보입니다. |
| 결정 카드의 버튼은 `smb.decision.notice`의 `type="object"` 버튼이고, `_act(action, values)`가 등록된 원본의 `_decision_act`만 부릅니다. 요청 키는 서버가 알림 기록과 행동으로 만들어, 같은 카드를 두 번 눌러도 첫 결과를 돌려줍니다(4.4절 3번). | 화면 버튼이 원본 처리 외의 쓰기를 갖지 않게 하고, 칸반 버튼은 누를 때마다 다른 키를 보낼 수 없기 때문입니다. 발주 승인 함수는 요청 키를 받지 않으므로(`approval.py:125-130`) 키는 알림 기록 쪽에서 처리합니다. | '나중에'는 같은 카드에서 여러 번 누를 수 있으므로 키에 이전 `snoozed_until` 값을 넣습니다. |
| 늦은 승인은 두 원본 모두 오류를 내지 않고 알림(`display_notification`)으로 '기한이 지나 처리하지 않았습니다'를 보여 줍니다(5.1절 8번). | 외부 전송 원본은 `expired` 저장 뒤 결과를 돌려주므로, 오류를 내면 Odoo가 그 저장을 취소합니다(`pack_effect.py:224-225`, 점주 승인 계획 3단계의 교훈). | 재고 보충 원본의 `approval_expired` 오류는 행동 함수가 받아 알림으로 바꿉니다. |
| 위임의 받는 사람에게도 알림 기록을 만듭니다(받는 이유 '대신 결정'). 요청 금액이 위임 한도를 넘으면 보내지 않습니다. | 실장이 결정함에서 카드를 보지 못하면 위임이 쓰이지 않습니다. 설계 5.1절 5번의 받는 사람 목록에 없으므로 12절에 적습니다(판단). | 하루 합계 기준은 결정 시점에 다시 판단하므로, 받은 카드가 결정 시점에 거절될 수 있습니다. 카드에 이유를 보여 줍니다. |
| 기한이 지난 뒤 대신 승인하거나 넘기는 경로를 만들지 않습니다(E27, 5.1절 7번). 예약 작업과 알림 코드는 원본의 결정 함수를 부르지 않습니다(소스 검사 시험). | 기한 뒤 동작은 이미 '발주하지 않음'으로 정해져 있습니다(`approval.py:191-200`). | 없음 |
| '수량을 고쳐서 승인'은 만들지 않습니다(E33). 카드 템플릿에 수량 입력 칸이 없음을 view 시험으로 고정합니다. | 승인 요청의 수량은 바꿀 수 없게 설계되어 있습니다(`approval.py:28,75-77`). | 없음 |
| 업무 규칙 층은 새 모듈 `agentic_smb_rules`(의존: `agentic_smb`, `product`)에 두고 `platform.core`에 넣습니다(E50). POS와 재고 보충 모듈이 이 모듈에 의존합니다. | 대응 대상에 외래 키가 필요하지만 코어가 `product`에 의존하면 코어가 다시 커집니다. | 템플릿 갱신이 필요합니다(7단계). |
| 규칙 기록 3종(`smb.rule.alias`, `smb.rule.unit`, `smb.rule.value`)은 통제 기록을 상속하고 `proposed`, `confirmed`, `retired` 상태를 가지며, 확정 기록만 읽힙니다. 같은 키와 범위에 확정 기록은 1개입니다. 값 해석('말일', '1.2만')도 규칙 값으로 저장합니다(E51). | 고치지 않고 새 revision을 만드는 지금 `_map_product` 방식(`pos_sales.py:357-365`)을 일반화합니다. 엑셀에서 배운 말을 붙여넣기와 Agent 읽기에서도 써야 같은 것을 두 번 묻지 않습니다. | 레시피는 이 계획에서 만들지 않습니다(1.3절, 12절). |
| 사람의 답과 Agent의 제안은 언제나 제안 revision이고, 확정 권한자가 확정해야 읽힙니다. 대응, 단위, 값 해석, 설정은 사업장 관리 권한이, 돈 규칙(`requires_owner`)은 대표(R1)만 확인 창을 거쳐 확정합니다(5.4절 5번). | Agent와 고객 글에 섞인 지시가 확정 규칙이 되지 않게 합니다(설계 8절). | 답한 사람이 확정 권한을 가지면 같은 요청에서 확정되므로, 화면에서는 한 번에 끝나는 것처럼 보입니다. |
| POS 상품 대응 기록은 같은 `public_id`, revision, 만든 사람으로 `smb.rule.alias`(`source_kind='pos_item_code'`, `source_ref=연결의 public_id`)에 복사합니다. 옛 표와 모델은 지우지 않고 읽기 전용 이력으로 둡니다. | 옛 표를 지우거나 행을 지우면 업그레이드 손실 검사가 고객을 되돌립니다(`saas/domain/fingerprint.py:12,74-88`). 반영 기록은 `public_id`로 대응을 찾으므로(`pos_sales.py:812`) 지난 기록이 그대로 읽힙니다. | 같은 자료가 두 표에 있는 기간이 생깁니다. 이전 뒤에는 옛 표에 쓰는 코드가 없음을 소스 검사 시험으로 고정합니다. |
| 이전 작업은 모델 함수 `smb.rule.alias._adopt_pos_mappings()`(같은 행을 두 번 옮기지 않음)로 만들고, `agentic_smb_pos_sales/migrations/<새 버전>/post-migrate.py`는 이 함수만 부릅니다. 저장소의 첫 `migrations` 작업이므로 POS 모듈 버전을 올립니다. | 이전 스크립트는 Odoo 시험 안에서 실행되지 않으므로, 같은 일을 하는 함수를 시험으로 고정합니다. | 실제 업그레이드 경로는 템플릿 복제본에서 확인합니다(5단계, 7단계). |
| `_map_product`, `_unmap_product`는 이름과 인자를 유지하고, 안에서 대응 제안과 확정(또는 끝내기)을 한 요청으로 합니다. | e2e script 3개와 대응 마법사가 이 함수를 부릅니다(2절). | 함수 이름이 규칙 층의 이름과 다르지만, 바꾸면 납품 절차서와 e2e를 함께 바꾸어야 합니다. |
| 규칙 모듈은 POS 모듈을 import하지 않습니다. 대응이 확정되거나 끝나면 `source_kind`별로 등록된 수신기를 부르고, POS 모듈이 `pos_item_code` 수신기로 `_refresh_pos_readiness`를 실행합니다(5.4절 7번). | 설계 4.2절의 의존 방향을 지킵니다. | 수신기가 실패하면 같은 트랜잭션이 취소되어 대응 확정도 되돌아갑니다(판단, 대기 상태가 대응과 어긋나지 않게 함). |
| 오늘 화면은 `Layout`과 `ControlPanel`을 쓰는 Owl client action 1개이고, 자료는 controller `/smb/v1/home`이 서비스 함수의 결과를 돌려줍니다. 조각은 P2의 화면 조각 등록 구조에 등록하고, 서비스 함수는 사용자 권한(`sudo` 없음)으로 계산합니다(5.14절 2번, 4.4절 4번, E16). | 표준 화면으로는 여러 모델의 요약을 한 화면에 둘 수 없습니다. JS가 있으므로 hoot 시험을 둡니다(E45). | 시안을 먼저 만들고 사용자 확인을 받은 뒤 구현합니다. |
| 표시 이름 `smb.display.term`(회사, 키, 이름, 상태, revision, 바꾼 사람, 바꾼 시각)은 코어에 두되 통제 기록을 상속하지 않고, 같은 방식의 쓰기 막기와 서비스 함수 `_rename`만 둡니다. 바꿀 때마다 새 행을 만들고 이전 행을 끝냅니다. | 통제 기록은 `store_id`가 필수인데(`control_record.py:132`) 표시 이름은 회사 단위입니다(5.3절 7번). | 이벤트 표(`smb.control.event`)에 남지 않고 표시 이름의 revision 행이 변경 기록입니다. 12절에 적습니다. |
| 브랜드 색과 제품 이름은 정하기 전까지 Odoo 기본 색 `#71639e`과 '[제품 이름]'을 씁니다(사용자 결정 U6, U13). | 화면 확인 전에 정하는 일이므로 이 계획을 막지 않습니다. | 첫 고객에게 보여 주기 전에 다시 확인합니다. |

## 4. 의존성

### 4.1 시작 전 확인

- [ ] P2가 완료되었고 Windows와 Docker 회귀, `dev/smb_os`, `saas/` 시험의 결과 수가 P2 계획 문서에 기록되어 있습니다. 이 수가 이 계획의 기준 수입니다.
- [ ] P1의 결정 원본 등록 구조(`decision_card_contract.py`, 원본 5개)와 알림 기록 `smb.decision.notice`, 할 일, 기한 알림 작업이 동작합니다.
- [ ] P1의 플랫폼 계약 파일 `custom_addons/agentic_smb/contracts/platform-limits.json`과 읽기 모듈 `platform_limits.py`가 있습니다. 규칙 키 선언의 상한 검사가 이 파일을 읽습니다.
- [ ] P2의 업무 기능 표시 그룹(R1, R13), 역할 템플릿의 화면 조각 목록, 화면 조각 등록 구조의 계약, 메뉴 7개가 있습니다.
- [ ] P0의 CI와 Docker 시험 실행기가 새 모듈을 실행할 수 있습니다(지금은 모듈 조합 3가지만 허용, `dev/smb_os/docker/run_tests.py:17-20`). 아니면 1단계에서 허용 목록에 새 조합을 더합니다.
- [ ] 사용자 결정 U3: 정하지 않았으면 추천안(기능은 만들고 기본값은 끔)대로 진행합니다.
- [ ] 사용자 결정 U6, U13: 정하지 않았으면 '[제품 이름]'과 Odoo 기본 색으로 진행하고, 7단계의 화면 확인 전에 다시 묻습니다.
- [ ] 실제 모델 e2e(7단계)는 사용자의 키와 비용이 드는 일이므로 실행 전에 사용자 확인을 받습니다.

### 4.2 선행 계획의 결과에 따라 다시 확인할 것

| 앞 계획의 결과 | 이 계획에서 바뀔 수 있는 것 |
|---|---|
| P1의 결정 원본 구조. P1 계획은 등록부 `decision_source(kind)`(`custom_addons/agentic_smb/models/decision_source.py`), 원본 구현 파일(`custom_addons/agentic_smb_replenishment/models/decision_sources.py`, `custom_addons/agentic_smb_pos_sales/models/decision_sources.py`), 함수 `_decision_cards(domain)`, `_decision_recipients(record)`, `_decision_expire()`만 만들고 `_decision_act`는 P3에 남긴다고 적습니다(`PLAN_reinforce-p1-quick-fixes.md` 3.2절). | 3단계는 원본 5개에 `_decision_act`를 더합니다. P1의 실제 이름이 다르면 3단계의 파일과 시험 이름을 맞춥니다. |
| P1의 알림 기록 `smb.decision.notice`의 형태. P1 계획은 통제 기록이 아닌 일반 모델로 두고, 사용자는 자기 기록을 읽기만 하며 쓰기는 서버가 `sudo`로 한다고 적습니다. | 3단계의 `snoozed_until`, `acknowledged_at` 쓰기는 행동 함수가 권한 확인 뒤 `sudo`로 합니다. |
| P1이 할 일에 넣는 날짜. P1 계획은 요청이 생긴 날의 사업장 현지 날짜를 넣는다고 적습니다(Odoo 상단 건수는 기한이 오늘이거나 지난 할 일만 집계함, 2절). | 3단계 RED에서 새 요청의 할 일이 건수에 들어가는지 확인합니다. UXB1의 첫 터치가 이 표시에서 시작합니다. |
| P1의 `upgrade-cell` 변경. P1 계획은 `upgrade-cell`이 필수 묶음의 빠진 모듈을 먼저 설치하게 한다고 적습니다(`PLAN_reinforce-p1-quick-fixes.md` 12절 4번). | 7단계 템플릿 갱신에서 `agentic_smb_rules`의 설치 경로. P1이 이 변경을 하지 않았으면 재고 보충이나 POS가 없는 템플릿은 `build-template --bundles platform.core`로 다시 만듭니다. |
| P2의 R1, R13 그룹. 조사 문서 q8은 표시 그룹 `agentic_smb.group_fn_owner`(R1), `agentic_smb.group_fn_company_settings`(R13)를 제안하고, P2 계획은 표시 그룹에 접근 행을 두지 않으며 R13의 화면 접근은 `agentic_smb.group_smb_role_admin`(접근 행 있음)으로 한다고 적습니다. | 1단계의 권한 검사(R1 표시 그룹을 서버에서 확인)와 접근 행(R13은 `group_smb_role_admin`의 읽기 행), 4단계의 돈 규칙 확정 검사 |
| P2의 '실장'에 해당하는 역할 템플릿이 주는 그룹 | 실장 계정이 `group_smb_manager`를 받지 않으면 2단계의 위임 결정이 역할 검사(`approval.py:116`)에서 거절됩니다. 이때 역할 검사를 업무 기능 그룹으로 바꿀지 사용자에게 묻습니다. |
| P2의 메뉴. P2 계획은 '결정함, 맡긴 일, 매출, 자료, 관리'를 코어에, '오늘'과 '대화'를 workspace에 두고, '오늘'은 할 일 목록 동작으로 시작해 P3이 같은 메뉴 xml id에 Owl client action을 연결한다고 적습니다. | 결정함, 결정 위임, 규칙표의 메뉴 부모와 6단계의 '오늘' 동작 교체 |
| P2의 화면 조각 등록 함수(`api/registries.py`)와 계약(`widget_contract.py`). P2에는 등록된 조각이 없고 역할 템플릿의 조각 목록이 비어 있습니다. | 6단계의 조각 4개 등록과 기본 역할 템플릿의 조각 기본값 |
| P2의 공개 API(`agentic_smb/api/`)와 API 밖 import 감시 시험 | 새 모듈과 바뀌는 모듈은 코어를 `agentic_smb.api`로만 import해야 합니다. |
| P2의 hoot 시험 실행 방법(P2 브랜드 확인) | 6단계의 hoot 시험 명령. `WebSuite`, `MobileWebSuite`가 `CrossModule`로 이 모듈의 시험만 고르는지(`addons/web/tests/test_js.py:192-217`)를 P2의 결과로 확인합니다. |
| P2의 실험 모듈 분리 결과(가상 재고 보충 환경이 남는 모듈) | 2단계의 '가상 환경의 즉시 확정'에 계수 행을 더하는 위치 |
| P0~P2가 올린 모듈 버전 | 이 계획의 버전 올림(코어, workspace, 재고 보충, POS)과 `migrations/<버전>/` 폴더 이름 |
| P0~P2 뒤의 Windows 시험 모듈 목록 | 품질 게이트 명령의 `-Modules` 값. 이 계획은 그 목록에 `agentic_smb_rules`를 더합니다. |

### 4.3 외부

새 패키지는 없습니다. 현지 날짜 계산은 Odoo가 이미 쓰는 `pytz`(`smb_store.py:3`)를 Application 층에서 씁니다.

## 5. 시험 전략

**TDD 원칙**: 시험을 먼저 쓰고 실패하는 것을 확인한 뒤 구현합니다.

| 시험 종류 | 목표 | 목적 |
|---|---|---|
| 순수 시험(`dev/smb_os`) | `decision_limits.py`, `rule_logic.py`, `home_contract.py`, 바뀐 `approval_states.py`의 분기 전부. 업무 규칙 코드 커버리지 90% 이상 | 금액 경계, 범위, 현지 날짜 경계, 말 정규화, 단위 계수, 값 해석, 선언 상한, 상태 이동을 Odoo 없이 확인 |
| Odoo 시험(`TransactionCase`) | 새 서비스 함수, 권한 거절, 원본 행동, 이전 함수, 규칙 서비스. 자료 접근 코드 80% 이상 | 위임 결정, 자동 승인, 문서 검사 우회 거절, 규칙 확정 권한, 대응 이전 뒤 지난 기록 읽기 |
| Odoo 동시성 시험(`BaseCase`와 실제 커서) | 하루 합계 기준의 동시 승인 2건 | `test_monitor_concurrency.py`의 방식(커밋한 준비 자료, 두 커서)으로 두 번째 승인이 한도를 넘지 못함을 확인 |
| Odoo 화면 시험(`get_views`) | 새 칸반, 목록, 양식, 마법사, 메뉴, 버튼 그룹 | 화면 정의 오류를 모듈 갱신 전에 찾고, 수량 입력 칸이 없음과 버튼 그룹을 고정 |
| Odoo HTTP 시험(`HttpCase`) | `/smb/v1/home` | 사용자 권한으로만 계산하고 볼 수 없는 사업장의 자료가 없음. controller 커버리지 70% 이상 |
| hoot 시험 | 오늘 화면 client action(desktop, mobile 설정) | 조각 4개의 표시와 빈 상태, 375px 배치. Browser 창이 숨겨져도 실행됨 |
| saas 시험 | 인수 점검 script의 대응 읽기, `platform.core` 묶음의 모듈 | `acceptance_facts.py:60`의 대응 읽기 변경, 묶음 변경 뒤 저장된 패키지 revision 유효 |
| 실제 브라우저 확인 | 결정함, 결정 위임, 규칙표, 오늘 화면을 PC 폭과 375px 폭으로 1번 이상. UXB1 터치 수 | 시험이 찾지 못하는 화면 문제를 찾음(X10). 3단계와 6단계에서 화면이 생긴 직후 1번, 7단계에서 1번 |
| 실제 모델 e2e | 8단계 재고 보충(호출 12번), 2단계(호출 2번), 4단계(호출 0번). 합계 상한 호출 16번, 3,000 micro USD | 금액 기준 기본값이 꺼진 상태에서 지난 결과가 그대로 나오는지 확인. 실행 전에 사용자 확인 |
| 전체 회귀 | Windows `smb_os_test`, Docker, `dev/smb_os`, `saas/` | P2가 기록한 기준 수 이상 통과 |

**시험 파일과 등록.** 새 Odoo 시험 파일은 각 모듈의 `tests/__init__.py`에 import해야 실행됩니다.

| 파일 | 상태 | 등록 |
|---|---|---|
| `dev/smb_os/test_decision_limits.py` | 신규 | unittest 발견(`test_*.py`) |
| `dev/smb_os/test_rule_logic.py` | 신규 | unittest 발견 |
| `dev/smb_os/test_home_contract.py` | 신규 | unittest 발견 |
| `custom_addons/agentic_smb/tests/test_decision_delegate.py` | 신규 | `custom_addons/agentic_smb/tests/__init__.py`에 추가 |
| `custom_addons/agentic_smb/tests/test_display_term.py` | 신규 | 같은 파일에 추가 |
| `custom_addons/agentic_smb_replenishment/tests/test_approval_delegate.py` | 신규 | `custom_addons/agentic_smb_replenishment/tests/__init__.py`에 추가 |
| `custom_addons/agentic_smb_replenishment/tests/test_approval_threshold.py` | 신규 | 같은 파일에 추가 |
| `custom_addons/agentic_smb_replenishment/tests/test_approval_concurrency.py` | 신규 | 같은 파일에 추가 |
| `custom_addons/agentic_smb_replenishment/tests/test_replenishment_approval.py` | 기존. 상태표 시험(`:41-50`)을 `auto_approve`에 맞게 갱신 | 이미 등록됨 |
| `custom_addons/agentic_smb_workspace/tests/test_decision_inbox.py` | 신규 | P1이 만든 `custom_addons/agentic_smb_workspace/tests/__init__.py`에 추가 |
| `custom_addons/agentic_smb_workspace/tests/test_home.py` | 신규 | 같은 파일에 추가 |
| `custom_addons/agentic_smb_workspace/static/tests/today.test.js` | 신규 | `custom_addons/agentic_smb_workspace/__manifest__.py`의 `web.assets_unit_tests` |
| `custom_addons/agentic_smb_rules/tests/__init__.py` | 신규 | 아래 3개 파일을 import |
| `custom_addons/agentic_smb_rules/tests/test_rule_records.py`, `test_rule_service.py`, `test_rule_screens.py` | 신규 | `custom_addons/agentic_smb_rules/tests/__init__.py` |
| `custom_addons/agentic_smb_pos_sales/tests/test_alias_migration.py` | 신규 | `custom_addons/agentic_smb_pos_sales/tests/__init__.py`에 추가 |
| `custom_addons/agentic_smb_pos_sales/tests/test_catalog_mapping.py` | 기존. 대응 시험(`:77-160`)을 규칙 층 기준으로 갱신 | 이미 등록됨 |
| `saas/tests/unit/test_acceptance_facts_script.py` | 기존. 대응 읽기 시험(`:216-252`)을 갱신 | unittest 발견 |

**기준 수.** 커밋 `de8cd22e` 기준은 Odoo 1,042개(Windows와 Docker), `dev/smb_os` 846개, `saas/` 1,400개입니다. 이 계획의 품질 게이트는 P2가 끝난 뒤 기록한 수를 기준으로 하고, 단계마다 '기준 수 + 이 계획의 새 시험 수'를 적습니다.

**커버리지 명령.** 순수 파일은 저장소 루트에서 `PYTHONPATH=C:/Users/aquap/AppData/Local/Programs/Python/Python312/Lib/site-packages .venv-smb-agent/Scripts/python.exe -m coverage run --branch --source=custom_addons/agentic_smb,custom_addons/agentic_smb_rules,custom_addons/agentic_smb_workspace -m unittest discover -s dev/smb_os -p "test_decision_limits.py"`처럼 시험 파일마다 실행하고, `coverage report --include="*decision_limits.py,*rule_logic.py,*home_contract.py"`로 90% 이상인지 봅니다. Odoo 모델 코드의 커버리지는 이 저장소에 측정 도구가 없으므로 분기마다 시험이 있는지 목록으로 대조합니다(판단).

## 6. 구현 단계

전체 추정은 설계 6절의 3~4주이며, 단계별 추정은 판단입니다(1단계 2.5일, 2단계 3일, 3단계 3일, 4단계 3.5일, 5단계 3일, 6단계 3일, 7단계 2일, 합계 20일). 품질 게이트의 명령은 아래 이름으로 줄여 씁니다.

- **순수**: `dev/smb_os`에서 `../../.venv-smb-agent/Scripts/python.exe -X utf8 -m unittest discover -s . -p "test_*.py"`
- **Odoo class**: `.venv-smb\Scripts\python.exe odoo-bin -c .local/smb-os/odoo.conf --http-port 8070 --without-demo=true -d smb_os_test --db-filter '^smb_os_test$' -u <모듈> --test-tags '/<모듈>:<Class>' --stop-after-init --logfile .local/smb-os/p3-<단계>.log`. 새 모듈은 처음 1번 `-i <모듈>`을 더하고, Python만 바꿨으면 `-u`를 뺍니다. 결과는 로그의 `0 failed, 0 error(s) of N tests` 줄로 판단합니다.
- **Windows 전체**: `.\dev\smb_os\Start-Local.ps1 -Mode test -Modules '<P2 뒤의 목록>,agentic_smb_rules' -HttpPort 8070`. 결과는 `.local/smb-os/test-<시각>.summary.json`으로 판단합니다.
- **Docker 전체**: `docker compose -f dev/smb_os/docker/compose.yaml run --rm --env "SMB_TEST_MODULES=<같은 목록>" test`. 마지막 JSON 줄의 `passed`, `tests`, `failed`, `errors`로 판단합니다.
- **saas**: 저장소 루트에서 `.venv-smb-agent/Scripts/python.exe -m unittest discover -s saas/tests -t .`
- **ruff**: `C:/Users/aquap/AppData/Local/Programs/Python/Python312/Scripts/ruff.exe check --isolated --select F,E9 <바꾼 경로>`(`__init__.py`와 Odoo shell script는 F821, F401 예외)

### 1단계: 결정 위임 기록, 금액 범위, 계수 행, 표시 이름(코어)
**목표**: 대표만 만들고 끝낼 수 있는 결정 위임 기록과 화면, 금액 범위 순수 함수, 사업장 계수 행, 표시 이름 모델을 코어에 둡니다.
**상태**: 로컬 완료

#### RED
- [ ] 시험 1.1: `within()`의 경계. `per_order`는 금액이 한도보다 작거나 같으면 허용, 크면 거절. `per_day`는 '하루 합계 + 금액'이 한도와 같으면 허용, 1원 넘으면 거절. 범위가 비었거나 모르는 값이면 `decision_scope_required`. 음수, 소수, 문자열 금액은 거절. 위임 기간은 `시작 <= 시각 < 끝`만 허용. 범위 문장('하루 합계 기준이면 거래처가 늘어도 하루 합계가 한도를 넘지 않습니다')이 범위마다 나옴. 파일: `dev/smb_os/test_decision_limits.py`(신규)
- [ ] 시험 1.2: R1이 `_grant`로 위임을 만들면 revision 1, 이벤트 `decision_delegate.granted`가 남고, 같은 요청 키의 두 번째 호출은 같은 기록을 돌려줌. 범위 없음(`decision_scope_required`, 422), 끝이 시작보다 이름, 기간 366일 초과(판단), 받는 사람이 사업장 구성원이 아님, 받는 사람이 자동 실행 계정(`svc_*`, 작업 그룹), 모르는 원본 종류, 위임할 수 없는 원본 종류(`core.pack_effect`)는 거절. 파일: `custom_addons/agentic_smb/tests/test_decision_delegate.py`(신규)
- [ ] 시험 1.3: 권한 거절. R1이 아닌 사업장 관리자, R13만 가진 사람, 일반 사용자, 다른 회사의 R1은 `_grant`와 `_revoke`가 거절됨(`role_forbidden`). R13(`group_smb_role_admin`)은 목록을 읽을 수 있고, 일반 사용자는 읽을 수 없음. 직접 `create`, `write`, `unlink`는 `AccessError`. 같은 파일
- [ ] 시험 1.4: `_revoke`는 R1만, revision 확인과 이벤트 `decision_delegate.revoked`를 남기며 두 번째 호출은 바뀌지 않음. `_allows(user, source_kind, amount, day_total, at)`가 기록 없음(`decision_delegate_required`), 기간 밖(`decision_delegate_period`), 한도 밖(`decision_delegate_limit`), 받는 사람이 구성원이 아니거나 `group_smb_manager`가 없음(`decision_delegate_grantee`), 만든 대표가 R1이나 구성원 자격을 잃음(`decision_delegate_grantor_revoked`)을 각각 거절함. 같은 파일
- [ ] 시험 1.5: 계수 행 `smb.decision.day.total._add(store, 'purchase', amount, at)`가 처음에 행을 만들고, `Asia/Seoul`에서 `14:59Z`와 `15:01Z`의 합계가 다른 날짜로 분리되며, 날짜가 바뀌면 합계가 0에서 시작함. 사업장과 종류마다 행은 1개(고유 제약). 같은 파일
- [ ] 시험 1.6: 표시 이름 `term(env, 'site')`는 기록이 없으면 '사업장'. R13이 `_rename('site', '매장')`하면 새 행(revision 2)이 생기고 이전 행이 끝남. R13이 아닌 사람, 1~40자 밖의 이름, 모르는 키는 거절. 다른 회사에는 영향 없음. 직접 쓰기 거절. 파일: `custom_addons/agentic_smb/tests/test_display_term.py`(신규)
- [ ] 시험 1.7: 위임 목록, 상세, 만들기 마법사가 `get_views`로 열리고 모든 항목이 모델에 있음. 마법사의 범위 항목은 기본값이 없고 필수이며, 저장 전에 범위 문장이 보임. '만들기'와 '끝내기' 버튼은 R1 표시 그룹에만 보이고, 서버도 거절함(시험 1.3). 메뉴는 P2의 '관리' 아래(4.2절)에 있고 R1과 R13에게 보임. 파일: `custom_addons/agentic_smb/tests/test_decision_delegate.py`
- 예상: 모두 실패합니다(모듈과 모델이 없어 `ImportError`, `KeyError`).

#### GREEN
- [ ] 작업 1.8: 순수 파일을 만듭니다. 파일: `custom_addons/agentic_smb/decision_limits.py`(신규), 오류 문장표 `custom_addons/agentic_smb/decision_messages.py`(신규)
- [ ] 작업 1.9: 위임 기록과 계수 행을 만듭니다. 위임할 수 있는 원본 종류는 P1 등록부에 `delegable=True`로 등록한 것만이며, 이 계획에서는 `replenishment.purchase` 1개입니다. 파일: `custom_addons/agentic_smb/models/decision_delegate.py`(신규), `custom_addons/agentic_smb/models/decision_source.py`(P1 파일, `delegable` 표시 추가), `models/__init__.py`
- [ ] 작업 1.10: 표시 이름 모델과 읽기 함수를 만듭니다. 파일: `custom_addons/agentic_smb/models/display_term.py`(신규), `custom_addons/agentic_smb/api/`(P2의 공개 API에 `term` 추가)
- [ ] 작업 1.11: 화면, 접근 행, 메뉴, 버전을 더합니다. 파일: `custom_addons/agentic_smb/views/smb_decision_delegate_views.xml`(신규), `security/ir.access.csv`, `__manifest__.py`(`data`, 버전 올림)
- [ ] 작업 1.12: Docker 시험 실행기의 허용 목록에 새 조합이 없으면 더합니다. 파일: `dev/smb_os/docker/run_tests.py`

#### REFACTOR
- [ ] 위임 기록과 기존 `smb.delegation`의 요청 키, revision 확인 부분이 같은 모양인지 보고, 같은 도우미로 모을 수 있으면 모읍니다(동작은 바꾸지 않음).

#### 품질 게이트
- [ ] 순수 통과, Odoo class `TestDecisionDelegate`, `TestDisplayTerm`(`agentic_smb`) 통과, 기존 코어 시험 통과(`--test-tags /agentic_smb`)
- [ ] ruff(F, E9) 오류 0건
- [ ] Clean Architecture: `decision_limits.py`, `decision_messages.py`가 표준 라이브러리만 import함. 마법사는 `_grant`만 부르고 위임 항목을 직접 쓰지 않음(소스 검사)
- [ ] 보안: `_grant`, `_revoke`, 읽기 각각에 거절 시험이 있음
- [ ] `decision_limits.py` 커버리지 90% 이상

### 2단계: 발주 승인의 위임 결정, 하루 합계 잠금, 문서 검사, `run_id`(재고 보충)
**목표**: 실장이 위임 한도 안에서 발주를 승인하고, 하루 합계가 동시에 두 번 통과하지 않으며, 문서를 직접 고쳐 금액 기준을 우회할 수 없습니다.
**상태**: 로컬 완료

#### RED
- [ ] 시험 2.1: 실장(사업장 구성원, `group_smb_manager`, 목표 주인 아님)이 `per_order` 50,000원 위임 안의 10,000원 요청을 승인하면 요청이 `confirmed`, 발주가 `purchase`가 되고, `decided_by_id`는 실장, 발주는 목표 주인의 환경으로 확정되며, 이벤트에 위임 참조와 revision이 남음. 파일: `custom_addons/agentic_smb_replenishment/tests/test_approval_delegate.py`(신규)
- [ ] 시험 2.2: 거절되는 경우. 한도 밖, 시작 전, 끝난 뒤, 철회 뒤, 받는 사람이 구성원에서 빠진 뒤, 받는 사람이 `group_smb_manager`를 잃은 뒤, 대표가 R1이나 구성원 자격을 잃은 뒤, 다른 사업장의 위임, 다른 원본 종류의 위임. 모두 요청은 `pending`, 초안은 `draft`로 남음. 같은 파일
- [ ] 시험 2.3: 위임으로 거절도 할 수 있고(한도 안의 요청만), 철회는 목표 주인만 할 수 있음(판단). 같은 파일
- [ ] 시험 2.4: `per_day` 30,000원 위임에서 10,000원과 15,000원 승인은 통과하고 세 번째 10,000원은 `decision_day_limit`으로 거절됨. 대표의 승인도 계수 행에 더해짐. 가상 환경의 즉시 확정도 계수 행에 더해짐. 같은 파일
- [ ] 시험 2.5: 잠금 시점. 다른 승인이 먼저 커밋한 것처럼 계수 행의 합계를 SQL로 바꿔 둔 뒤 승인하면 잠금 뒤에 다시 읽어 거절함(`test_replenishment_approval.py:397-405`의 방식). 잠금 순서가 목표, 요청, 위임, 계수 행임을 `_lock` 호출 기록으로 확인함. 같은 파일
- [ ] 시험 2.6: 실제 커서 2개로 같은 사업장의 두 요청을 동시에 승인하면 하루 한도를 넘는 쪽은 거절되거나 재시도 뒤 거절되고, 합계가 한도를 넘지 않음(`test_monitor_concurrency.py`의 커밋한 준비 자료 방식, 끝나면 지움). 파일: `custom_addons/agentic_smb_replenishment/tests/test_approval_concurrency.py`(신규)
- [ ] 시험 2.7: 값을 지키는 검사. 직원이 승인된 목표 발주의 품목 수량이나 단가를 `purchase.order.write`의 `order_line` 명령이나 `purchase.order.line.write`로 올리면 저장된 금액에 `within()`을 다시 적용해 거절함. 확정 상태로 `create`, 문맥 기본값으로 확정 상태를 주기, 연결 떼기는 지금처럼 거절됨(`test_replenishment_approval.py:263-335`의 시험 유지). 입고로 바뀌는 `qty_received`는 거절하지 않음. 같은 파일 `test_approval_delegate.py`
- [ ] 시험 2.8: 새 요청의 `run_id`가 발주를 낸 run이고, `_set`으로 바꿀 수 없음(`approval_field_immutable`). 같은 파일
- [ ] 시험 2.9: 새 오류 코드가 모두 `approval_messages.ERROR_TEXT`에 있음. 같은 파일
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 2.10: `_decider()`를 넓혀 목표 주인 또는 유효한 위임의 받는 사람을 허용하고, 목표, 요청, 위임 순서로 잠급니다. 파일: `custom_addons/agentic_smb_replenishment/models/approval.py`
- [ ] 작업 2.11: 발주 확정 경로를 함수 1개(`_confirm_purchase(decided_by, basis)`)로 모으고, 그 안에서 계수 행을 잠그고 `within()`을 확인한 뒤 더합니다. 가상 환경의 즉시 확정도 같은 함수를 씁니다. 파일: `approval.py`, `custom_addons/agentic_smb_replenishment/models/replenishment.py`(`_create_purchase`)
- [ ] 작업 2.12: `purchase.order`의 `create`, `write`와 `purchase.order.line`의 `create`, `write` 뒤에 결정 근거(요청 금액, 위임 한도)로 저장된 금액을 다시 검사합니다. 파일: `approval.py`
- [ ] 작업 2.13: 승인 요청에 `run_id`를 더하고 `_open`에서 채웁니다. 파일: `approval.py`, `replenishment.py`
- [ ] 작업 2.14: 오류 문장과 버전을 더합니다. 파일: `custom_addons/agentic_smb_replenishment/approval_messages.py`, `__manifest__.py`(버전 올림)

#### REFACTOR
- [ ] `_approve`와 위임 결정이 같은 재확인 순서(기한, 목표, 감시, 초안 조건, 필요 수량)를 한 함수로 거치는지 확인합니다.

#### 품질 게이트
- [ ] Odoo class `TestApprovalDelegate`, `TestApprovalConcurrency`와 기존 `test_replenishment_approval.py`, `test_monitor.py` 전체 통과(`--test-tags /agentic_smb_replenishment`)
- [ ] ruff(F, E9) 오류 0건
- [ ] Clean Architecture: 금액 비교는 `within()`만 씀(소스 검사로 `approval.py`에 금액 비교 연산이 새로 없음을 확인)
- [ ] 보안: 위임 결정의 거절 9가지, 문서 우회 4가지에 거절 시험이 있음

### 3단계: 결정함 카드와 행동 함수(workspace)
**목표**: 대표와 실장이 결정함의 카드에서 승인, 거절, '나중에', '다시 요청', '이번에는 넘어가기'를 하고, 휴대폰에서 알림부터 승인까지 터치 3번 이하입니다.
**상태**: 로컬 완료

#### RED
- [ ] 시험 3.1: 결정함 창 동작의 `view_mode`가 'kanban,list,form', `mobile_view_mode`가 'kanban'이고, 모델의 `_systray_view`가 'kanban'임. 칸반 카드에 질문 문장, 이유, 영향(지금 재고와 기준), 품목별 금액, 근거 연결, 기한 줄, 기한 뒤 동작 문장, 버튼 '승인', '거절', '나중에'가 있고, `expired` 영역에 '다시 요청', '이번에는 넘어가기'가 있음. 수량 입력 칸이 없음(E33). 버튼에 44px 규칙의 class가 있음. 검색 화면에 할 일 날짜 필터(`activities_today` 등)가 없어 할 일 표시에서 열어도 모든 카드가 보임. 파일: `custom_addons/agentic_smb_workspace/tests/test_decision_inbox.py`(신규)
- [ ] 시험 3.2: 카드 목록은 사용자 권한으로 검색하고 다른 사업장의 카드가 나오지 않음(`test_pack_effect_ui.py:93`의 형태). 행동 함수 `_act`는 등록된 원본의 `_decision_act`만 부름(소스 검사, `test_pack_effect_ui.py:283`의 형태). 같은 파일
- [ ] 시험 3.3: 발주 카드의 '승인'이 `_approve`를 부르고, 같은 카드를 두 번 눌러도 이벤트가 1번이고 두 번째는 첫 결과를 돌려줌. '거절'은 이유 창을 열고, 빈 이유는 거절되며, 이유가 기록됨. 실장의 카드에는 '결정할 사람: 실장', '발주서 기록: 목표 주인'이 보임. 같은 파일
- [ ] 시험 3.4: '나중에'는 `snoozed_until`만 바꾸고 원본은 그대로이며, 미룬 동안에도 기한 1시간 전 알림이 감(P1의 `_reconcile`). '이번에는 넘어가기'는 `acknowledged_at`만 남김. 같은 파일
- [ ] 시험 3.5: 기한이 지난 감시 목표의 '다시 요청'은 `monitor.line._reopen()`을 부르고 카드에 '다음 재고 확인에서 재료가 여전히 모자라면 새 결정 카드가 옵니다'가 보임. `_reopen`이 허용하지 않는 사람(감시 주인이 아닌 실장)은 서버가 거절함. 감시 없는 목표는 같은 값이 채워진 새 목표 양식을 엶. 외부 전송 카드에는 '다시 요청'이 없고 서버도 `decision_action_unavailable`로 거절함. 같은 파일
- [ ] 시험 3.6: 늦은 승인. 발주 원본(`approval_expired`)과 외부 전송 원본(`expired` 저장 뒤 반환) 모두 오류 없이 '기한이 지나 처리하지 않았습니다' 알림을 돌려주고, 외부 전송 요청의 `expired` 저장이 취소되지 않음. 같은 파일
- [ ] 시험 3.7: E27. 기한이 지난 요청에 대해 예약 작업 `_reconcile`, 위임 결정, 카드 행동 어느 것도 승인이나 위임을 만들지 않음. workspace의 예약 작업과 알림 코드에 `_approve`, `_decision_act`, `with_user(` 호출이 없음(소스 검사). 같은 파일
- [ ] 시험 3.8: 위임의 받는 사람에게 알림 기록(받는 이유 '대신 결정')이 생기고, 요청 금액이 위임 한도를 넘으면 생기지 않음. 새 요청의 할 일이 받는 사람의 할 일 표시 건수에 들어감(`res.users`의 할 일 묶음 `total_count`). 카드 행동이 `mail.mail` 행을 만들지 않음. 같은 파일
- [ ] 시험 3.9: 외부 전송 카드의 '승인'은 조건을 통과하는 위임이 정확히 1개일 때만 그 위임으로 승인하고, 0개나 2개 이상이면 기존 선택 창(`smb.pack.effect.decision`)을 엶(5.2절 7번). 같은 파일
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 3.10: 원본 5개에 `_decision_act(action, values, key)`를 더합니다. 원본마다 허용 행동을 정하고 기존 처리만 부릅니다. 파일: `custom_addons/agentic_smb/models/decision_source.py`(코어 원본 2개), `custom_addons/agentic_smb_replenishment/models/decision_sources.py`, `custom_addons/agentic_smb_pos_sales/models/decision_sources.py`(P1 파일)
- [ ] 작업 3.11: 알림 기록에 카드 항목(원본에서 계산, 저장하지 않음), `_act`, 버튼 함수, 서버가 만드는 요청 키, 위임 받는 사람의 알림을 더합니다. 파일: `custom_addons/agentic_smb_workspace/models/decision_notice.py`(P1 파일), 이유 창 `custom_addons/agentic_smb_workspace/models/decision_reason.py`(신규)
- [ ] 작업 3.12: 칸반, 목록, 양식, 검색, 창 동작, P2의 '결정함' 메뉴 연결, 44px 버튼 규칙. 파일: `custom_addons/agentic_smb_workspace/views/decision_inbox_views.xml`(신규), `custom_addons/agentic_smb_workspace/static/src/scss/decision_card.scss`(신규), `__manifest__.py`(`data`, `assets`, 버전 올림), `security/ir.access.csv`
- [ ] 작업 3.13: 카드 문장(질문, 이유, 영향, 기한 뒤 동작, 늦은 승인)은 P1의 순수 파일에 둡니다. 사업장 이름은 `term('site')`를 씁니다. 파일: `custom_addons/agentic_smb/decision_card_contract.py`(P1 파일), `dev/smb_os/test_decision_card_contract.py`(P1 파일, 시험 추가)
- [ ] 작업 3.14: 화면이 생긴 직후 1번, 실제 브라우저로 PC 폭과 375px 폭에서 결정함을 봅니다. 점주 승인 계획의 방식으로 `smb_os_test` 복제본(포트 8071)에 고정 입력 요청 3건(대기, 위임 한도 안, 기한 지남)을 만들고, 할 일 표시부터 '승인'까지의 터치 수를 기록합니다. 확인한 문제는 이 단계에서 고칩니다.

#### REFACTOR
- [ ] 원본별 행동표(허용 행동, 위임 가능 여부)를 등록부 1곳에서 읽게 하고, 화면의 `invisible` 조건이 같은 표에서 계산된 항목을 쓰게 합니다.

#### 품질 게이트
- [ ] Odoo class `TestDecisionInbox`(`agentic_smb_workspace`)와 P1의 원본, 알림 시험, 기존 승인 화면 시험(`test_pack_effect_ui.py`) 통과
- [ ] 순수 통과(`test_decision_card_contract.py` 포함)
- [ ] ruff(F, E9) 오류 0건
- [ ] Clean Architecture: 카드 버튼은 `_act`만, `_act`는 `_decision_act`만 부름(소스 검사)
- [ ] 보안: 원본마다 허용하지 않은 행동, 다른 사업장, 권한 없는 사람의 거절 시험이 있음
- [ ] 실제 브라우저: PC 폭과 375px 폭 확인, 터치 수 기록. Browser 창이 숨겨져 보이지 않으면 RPC(`get_views`, `search_read`)로 대신 확인하고 그 사실을 적음

### 4단계: 업무 규칙 층(`agentic_smb_rules`)
**목표**: 대응, 단위 환산, 규칙 값과 규칙 서비스, 규칙표 화면을 만들고, 제안과 확정을 나누며 돈 규칙은 대표만 확정합니다.
**상태**: 로컬 완료

#### RED
- [ ] 시험 4.1: 순수 규칙. 코드 종류의 말은 그대로 비교하고, 글 종류의 말은 NFKC, 소문자, 공백 하나로 정규화함('아이스 아메리카노'와 '아이스  아메리카노'가 같음). 단위 계수는 소수 문자열로 계산하고 float를 쓰지 않음. 값 해석 목록('말일', '25일경', '1.2만', '5천')과 모르는 말은 `None`. 규칙 키 선언은 값 형식, 범위, 기본값, `requires_owner`를 검사하고, 범위가 플랫폼 상한(`platform-limits.json`)을 넘거나 돈 형식인데 `requires_owner`가 없으면 거절함. 상태표는 `proposed -> confirmed -> retired`, `proposed -> retired`만 허용. 파일: `dev/smb_os/test_rule_logic.py`(신규)
- [ ] 시험 4.2: 기록 규칙. 확정 기록만 서비스가 읽음. 같은 키와 범위에 확정 기록은 1개(고유 색인). 바꾸면 확정 기록이 끝나고 revision n+1이 생김. 직접 `create`, `write`, `unlink`는 거절. 다른 사업장의 규칙은 보이지 않음. 전이마다 이벤트가 남고 제안한 사람, 경로(`owner`, `agent`, `import`, `vendor`), 확정한 사람, 이유, `effective_from`이 기록됨. 파일: `custom_addons/agentic_smb_rules/tests/test_rule_records.py`(신규)
- [ ] 시험 4.3: 확정 권한. 자동 실행 계정은 `proposed_via='agent'`로 제안할 수 있으나 확정은 거절됨. 사업장 관리자는 대응, 단위, 값 해석, 설정을 확정함. 돈 규칙은 R1만 확인 창(이전 값, 새 값, 허락하는 일의 문장)을 거쳐 확정하고, R1이 아닌 사업장 관리자와 R13만 가진 사람은 `rule_owner_required`로 거절됨. 답한 사람이 확정 권한을 가지면 같은 요청에서 확정됨. 같은 파일
- [ ] 시험 4.4: 서비스. `resolve`는 출처를 지정한 기록이 사업장 전체 기록보다 앞서고 비슷한 말로 고르지 않음. `convert`는 Odoo 단위와 계수 규칙 모두 처리하고 쓴 규칙의 참조를 돌려줌. `value`는 규칙이 없으면 선언의 기본값과 참조 `None`을 돌려줌. `as_of`는 그 시각에 적용 중이던 revision을 돌려줌. 확정과 끝내기 때 `source_kind`별 수신기가 불리고, 수신기가 실패하면 확정도 취소됨. 파일: `custom_addons/agentic_smb_rules/tests/test_rule_service.py`(신규)
- [ ] 시험 4.5: 화면. '자료 > 규칙표'의 종류별 목록(열: 들어온 말, 연결 대상, 단위·계수, 상태, 마지막 사용, 적용 건수), 제안 행의 '확정'과 '다른 대상 고르기', revision과 이벤트의 변경 이력, 돈 규칙 확인 창이 `get_views`로 열림. '다른 대상 고르기'의 상품 칸에서 새 상품을 만들 수 있고(`no_create` 없음), 상품 만들기 권한이 없는 사용자는 Odoo가 거절함. 버튼은 서비스 함수만 부름(소스 검사). 파일: `custom_addons/agentic_smb_rules/tests/test_rule_screens.py`(신규)
- [ ] 시험 4.6: 가장 작은 패키지(`platform.core`만)의 모듈에 `agentic_smb_rules`와 `product`가 있고 여전히 `sale`, `stock`, `purchase`, `account`, `point_of_sale`은 없음. 묶음을 바꾼 뒤에도 저장된 패키지 revision이 유효함. 파일: `saas/tests/integration/test_real_packages.py`(`:39-42`에 경우 추가), 저장된 revision의 시험은 P2가 둔 시험에 경우 추가
- 예상: 모두 실패합니다(모듈이 없음).

#### GREEN
- [ ] 작업 4.7: 모듈 뼈대. 파일: `custom_addons/agentic_smb_rules/__init__.py`, `__manifest__.py`(의존 `agentic_smb`, `product`, 버전 `20.0.1.0.0`), `security/ir.access.csv`, `tests/__init__.py`(모두 신규)
- [ ] 작업 4.8: 순수 파일. 파일: `custom_addons/agentic_smb_rules/rule_logic.py`, `rule_messages.py`(신규)
- [ ] 작업 4.9: 기록과 서비스. 공통 항목은 추상 모델 1개에 둡니다. 파일: `custom_addons/agentic_smb_rules/models/rule_record.py`, `rule_alias.py`, `rule_unit.py`, `rule_value.py`, `rule_service.py`, `rule_declaration.py`(신규), 값 해석 키 선언 `custom_addons/agentic_smb_rules/rules/core.json`(신규)
- [ ] 작업 4.10: 화면과 마법사(확정, 다른 대상 고르기, 돈 규칙 확인 창). 메뉴는 P2의 '자료' 아래. 파일: `custom_addons/agentic_smb_rules/views/rule_views.xml`(신규), `models/rule_wizards.py`(신규)
- [ ] 작업 4.11: 묶음에 모듈을 더합니다. 파일: `saas/config/bundles.json`(`platform.core`의 `modules`)

#### REFACTOR
- [ ] 세 기록의 `_propose`, `_confirm`, `_retire`가 추상 모델의 같은 코드를 쓰고, 종류별 차이(대상 검사)만 각 모델에 남깁니다.

#### 품질 게이트
- [ ] 순수 통과, Odoo `--test-tags /agentic_smb_rules` 통과(처음 1번 `-i agentic_smb_rules`), saas 통과
- [ ] ruff(F, E9) 오류 0건
- [ ] Clean Architecture: `rule_logic.py`가 표준 라이브러리만 import함. 규칙 모듈이 POS와 재고 보충 모듈을 import하지 않음(소스 검사)
- [ ] 보안: 확정 권한 3가지(자동 실행 계정, 사업장 관리자의 돈 규칙, R13만 가진 사람)와 다른 사업장 읽기의 거절 시험이 있음
- [ ] `rule_logic.py` 커버리지 90% 이상

### 5단계: POS 대응 이전과 금액 기준 자동 승인
**목표**: POS 상품 대응이 규칙 층을 읽고 지난 기록이 그대로 읽히며, 대표가 확정한 금액 기준 아래 발주가 `auto_approve`로 확정됩니다. 기본값은 꺼져 있습니다.
**상태**: 로컬 완료

#### RED
- [ ] 시험 5.1: 옛 방식으로 만든 대응(적용 중, 이전 대응)을 `_adopt_pos_mappings()`가 같은 `public_id`, revision, 만든 사람, `retired_at`으로 옮기고(`active`는 `confirmed`), 두 번째 호출은 아무것도 옮기지 않음. 옛 표의 행 수는 그대로임. 이전 전의 반영 기록의 '반영에 사용한 상품 대응' 글이 이전 뒤에도 같음. 파일: `custom_addons/agentic_smb_pos_sales/tests/test_alias_migration.py`(신규)
- [ ] 시험 5.2: 이전 뒤의 반영은 규칙 서비스로 대응을 읽고 `mapping_refs`에 대응 규칙의 `public_id`와 revision을 남김. `post-migrate.py`는 `_adopt_pos_mappings`만 부르고, POS 모듈 코드에 옛 대응 모델에 쓰는 코드(`_make`, `_set`)가 없음(소스 검사). 같은 파일
- [ ] 시험 5.3: 기존 대응 시험을 규칙 층 기준으로 바꿈. `_map_product`가 확정 대응을 만들고 이전 대응을 끝내며, 같은 키의 두 번째 호출은 같은 결과, `_unmap_product`는 대응을 끝내고 주문을 다시 대기시킴. 매장 관리자만 하고 자동 실행 계정은 거절됨. 상품 목록의 `mapping_state`가 대응 규칙에서 계산됨. 파일: `custom_addons/agentic_smb_pos_sales/tests/test_catalog_mapping.py`
- [ ] 시험 5.4: 규칙표에서 자동 실행 계정이 제안한 대응을 사업장 관리자가 확정하면, 그 코드를 기다리던 주문이 `ready`가 되고 `_project_ready`로 판매 주문이 됨. P1의 '대응 없는 상품' 카드가 사라짐. 파일: `test_alias_migration.py`
- [ ] 시험 5.5: 인수 점검 script가 대응 규칙을 읽어 같은 결과를 냄. 파일: `saas/tests/unit/test_acceptance_facts_script.py`
- [ ] 시험 5.6: 금액 기준. 규칙이 없으면 지금처럼 요청이 `pending`. R1이 목표 시작 전에 `per_order` 10,000원 기준을 확정하면 10,000원 발주는 `auto_approve`로 `confirmed`가 되고, `decided_by_id`는 비며, 이벤트 `replenishment.approval_auto_approved`에 규칙 참조와 revision이 남고, 계수 행에 더해짐. 10,001원은 `pending`. `per_day`에서 하루 합계가 넘으면 `pending`. 목표 시작 뒤에 확정한 기준은 그 목표에 적용되지 않음. 기준을 끝내면 다시 모두 `pending`. 파일: `custom_addons/agentic_smb_replenishment/tests/test_approval_threshold.py`(신규)
- [ ] 시험 5.7: 자동 승인된 발주의 품목 금액을 직원이 올리면 저장된 값에 `within()`을 다시 적용해 거절함. 사업장 관리자, R13, 자동 실행 계정의 기준 확정은 거절됨. 같은 파일
- [ ] 시험 5.8: 상태표의 `auto_approve`는 `pending`에서만 가능. 파일: `custom_addons/agentic_smb_replenishment/tests/test_replenishment_approval.py`(`:41-50` 갱신)
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 5.9: POS 모듈이 규칙 모듈에 의존하고, 대응 읽기 4곳(`pos_sales.py:391-404`, `:601-606`, `:697-702`, `:807-814`)을 규칙 서비스로 바꾸며, `_map_product`, `_unmap_product`를 규칙 층 위의 함수로 바꾸고, `pos_item_code` 수신기를 등록합니다. 옛 '상품 대응 이력' 메뉴는 규칙표의 대응 목록을 엽니다. 파일: `custom_addons/agentic_smb_pos_sales/__manifest__.py`(의존, 버전 올림), `models/pos_sales.py`, `views/pos_sales_views.xml`
- [ ] 작업 5.10: 이전 함수와 저장소의 첫 `migrations` 스크립트. 파일: `custom_addons/agentic_smb_rules/models/rule_alias.py`(`_adopt_pos_mappings`), `custom_addons/agentic_smb_pos_sales/migrations/<새 버전>/post-migrate.py`(신규)
- [ ] 작업 5.11: 인수 점검 script의 대응 읽기. 파일: `saas/infrastructure/odoo_scripts/acceptance_facts.py`
- [ ] 작업 5.12: 금액 기준 규칙 키와 자동 승인. 파일: `custom_addons/agentic_smb_replenishment/rules/purchase.json`(신규, `purchase.approval_threshold`, 환경 범위, `requires_owner`, 기본값 없음), `approval_states.py`(`auto_approve`), `models/approval.py`(`_auto_approve`, 2단계의 `_confirm_purchase` 사용), `models/replenishment.py`(`_create_purchase`에서 `as_of=목표 시작 시각`으로 기준 읽기), `__manifest__.py`(의존 `agentic_smb_rules`, 버전 올림)
- [ ] 작업 5.13: 이전 경로를 실제 업그레이드로 확인합니다. 옛 방식의 대응과 반영 기록이 있는 `smb_os_test` 복제본에 새 코드로 `-u base`를 실행하고, `agentic_smb_rules`가 설치되며 대응 규칙 수가 옛 대응 수와 같고 옛 표의 행 수가 그대로인지 봅니다.

#### REFACTOR
- [ ] POS의 `_compute_mapping_text`, 상품 목록의 대응 표시가 규칙 서비스의 같은 읽기 함수를 쓰게 합니다.

#### 품질 게이트
- [ ] Odoo `--test-tags /agentic_smb_pos_sales,/agentic_smb_replenishment,/agentic_smb_rules` 통과, 순수(`test_pos_sales_rules.py` 포함) 통과, saas 통과
- [ ] 작업 5.13의 복제본 업그레이드 결과가 기대와 같음(표와 행 수 기록)
- [ ] ruff(F, E9) 오류 0건
- [ ] Clean Architecture: `pos_sales_rules.py`는 바뀌지 않음(규칙 서비스가 만든 `{code: product}`를 받음). 자동 승인은 `within()`만 씀
- [ ] 보안: 기준 확정 권한, 자동 승인 우회, 대응 확정 권한의 거절 시험이 있음

### 6단계: 오늘 화면과 화면 조각 4개(시안 먼저)
**목표**: 사용자의 역할 템플릿에 든 조각 4개('결정할 것', '아침 숫자', 'Agent가 한 일', '내 할 일')를 사용자 권한으로 보여 주는 오늘 화면을 시안을 먼저 만든 뒤 구현합니다.
**상태**: 로컬 완료

#### RED
- [x] 작업 6.0(시험 전): PC와 375px 시안을 만들었고 2026-11-21에 사용자가 시안대로 구현하도록 승인했습니다. Odoo 기본 색을 사용합니다.
- [ ] 시험 6.1: 오늘 화면 자료의 모양. 조각마다 키, 제목, 종류, 항목이 있고, '아침 숫자'는 정확히 3개, '결정할 것'은 건수와 위의 카드 3개까지. 모르는 조각 종류는 거절. 파일: `dev/smb_os/test_home_contract.py`(신규)
- [ ] 시험 6.2: `_for_user`가 역할 템플릿의 조각 순서대로 돌려주고, '대표(모든 업무)' 템플릿은 4개, '현장 직원' 템플릿은 '내 할 일'만 돌려줌. 숫자 함수(POS의 어제 매출, 재고 보충의 오늘 발주 예정 금액과 모자란 품목 수)는 사용자 권한으로 계산하고 볼 수 없는 사업장의 자료를 넣지 않음. 서비스 함수에 `sudo`가 없음(소스 검사). 파일: `custom_addons/agentic_smb_workspace/tests/test_home.py`(신규)
- [ ] 시험 6.3: `/smb/v1/home`은 로그인한 사용자만 부르고 JSON을 돌려주며, 다른 사용자의 자료가 없음. 표시 이름을 '매장'으로 바꾸면 화면 자료의 문장도 '매장'을 씀. 메뉴 '오늘'의 동작이 client action `agentic_smb_workspace.today`임. 같은 파일(`HttpCase`)
- [ ] 시험 6.4: hoot. 서버 응답을 흉내 낸 자료로 조각 4개와 빈 상태 문장을 표시하고, 카드와 숫자를 누르면 정한 동작을 엶. mobile 설정(375px)에서 한 열로 배치됨. 파일: `custom_addons/agentic_smb_workspace/static/tests/today.test.js`(신규)
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 6.5: 순수 계약과 서비스, controller. 파일: `custom_addons/agentic_smb_workspace/home_contract.py`, `models/home.py`, `controllers/__init__.py`, `controllers/home.py`(신규)
- [ ] 작업 6.6: 조각 4개와 숫자 함수 3개를 P2의 등록 함수로 등록하고, 기본 역할 템플릿의 조각 기본값을 더합니다. 파일: `custom_addons/agentic_smb_workspace/models/home.py`, `custom_addons/agentic_smb_pos_sales/models/pos_sales_home.py`(신규), `custom_addons/agentic_smb_replenishment/models/replenishment_home.py`(신규), 각 `models/__init__.py`
- [ ] 작업 6.7: Owl client action(`Layout`, `ControlPanel`, `import_action.js:17-36`의 구조)과 메뉴 '오늘'의 동작 교체. 파일: `custom_addons/agentic_smb_workspace/static/src/today/today_action.js`, `today_action.xml`, `today_action.scss`(신규), `views/today_action.xml`(신규), `__manifest__.py`(`assets`, `web.assets_unit_tests`, 버전 올림)
- [ ] 작업 6.8: 화면이 생긴 직후 1번, 실제 브라우저로 PC 폭과 375px 폭에서 오늘 화면을 보고 시안과 대조합니다.

#### REFACTOR
- [ ] 결정함 카드와 오늘 화면의 '결정할 것'이 같은 카드 문장 함수(`decision_card_contract.py`)를 쓰게 합니다.

#### 품질 게이트
- [ ] Odoo class `TestHome`(`agentic_smb_workspace`) 통과, hoot desktop과 mobile 통과(P2가 만든 실행 방법), 순수 통과
- [ ] ruff(F, E9) 오류 0건
- [ ] Clean Architecture: controller는 `_for_user`만 부르고, `home_contract.py`는 표준 라이브러리만 import함
- [ ] 보안: 다른 사업장, 다른 사용자, 로그인하지 않은 요청의 거절 시험이 있음
- [ ] 실제 브라우저: PC 폭과 375px 폭 확인, 시안과 다른 점 기록

### 7단계: 템플릿 갱신, 전체 회귀, e2e, 실제 화면 확인
**목표**: 템플릿 4개에 새 모듈과 화면을 반영하고, 전체 회귀와 관련 e2e를 다시 통과시키며, 성공 기준을 실제 브라우저에서 확인합니다.
**상태**: 로컬 검증 중

#### RED
- [ ] 확인 순서를 실행 전에 글로 적습니다(아래 GREEN의 순서).

**확인 순서(실행 전에 적음).** `smb_os_test` 복제본(포트 8071)에 대표(R1, R13), 실장(사업장 관리, 구성원), 직원(기본 사용) 계정과 고정 입력 요청 4건(위임 한도 안, 한도 밖, 기한 지남, 외부 전송 0원), 대응을 기다리는 POS 주문 1건을 만듭니다.
1. 대표, PC 폭: '오늘'에서 조각 4개, '결정할 것' 카드 3장을 봅니다.
2. 대표, PC 폭: '결정 위임'에서 실장에게 `replenishment.purchase`, 50,000원, 하루 합계, 7일 위임을 만듭니다. 저장 전에 범위 문장이 보여야 합니다.
3. 실장, 375px 폭: 할 일 표시, 결정 알림 묶음, 카드의 '승인' 순서로 눌러 터치 수를 기록합니다(3번 이하). DB의 상태, 결정한 사람, 발주 확정자, 이벤트 수가 화면과 같아야 합니다.
4. 실장: 한도 밖 카드의 '승인'은 한국어 거절 문장과 코드가 보이고 요청이 바뀌지 않아야 합니다.
5. 대표: 기한이 지난 카드에서 '다시 요청'과 '이번에는 넘어가기'를 봅니다. 기한을 지난 것으로 만든 요청을 승인하면 '기한이 지나 처리하지 않았습니다'가 보여야 합니다.
6. 대표, 375px 폭: 규칙표에서 대응을 기다리는 코드의 제안 행을 '다른 대상 고르기'로 확정하고, POS 주문이 `ready`가 되어 반영되는지 봅니다.
7. 대표: 금액 기준 확인 창에서 이전 값, 새 값, 허락하는 일의 문장을 보고 확정합니다. 실장으로는 확정 버튼이 없고 서버도 거절해야 합니다.
8. 직원: 결정 버튼이 없고 '오늘'에 '내 할 일'만 보여야 합니다.
9. 확인이 끝나면 복제 DB와 파일 저장소를 지웁니다. `smb_os_dev`와 `smb_os_test`는 건드리지 않습니다.

#### GREEN
- [x] 작업 7.1: 템플릿 4개를 백업한 뒤 `upgrade-cell --module base`로 갱신했습니다. 각 템플릿의 규칙과 화면 모듈을 확인했습니다.
- [ ] 작업 7.2: Windows 전체, Docker 전체, 순수, saas 시험을 실행합니다.
- [x] 작업 7.3: 재고 보충 38개, 일 매출 마감 38개, POS 연결 32개 점검이 통과했습니다. 실제 모델은 14회 호출했고 비용은 1,753마이크로달러입니다.
- [ ] 작업 7.4: 위 확인 순서를 실행하고 결과를 기록합니다.
- [x] 작업 7.5: 구현 문서와 납품 절차서에 ‘오늘’ 화면, 결정 위임과 금액 기준을 기록했습니다.

#### REFACTOR
- [ ] 확인 중 찾은 화면 문구와 배치 문제를 고치고 다시 확인합니다.

#### 품질 게이트
- [ ] 확인 순서 1~9가 모두 끝났고 화면과 DB 기록이 일치함. UXB1 터치 수가 3번 이하
- [x] Windows와 Docker에서 Odoo 시험 1,075개씩 실행했습니다. 시험 실패와 오류는 각각 0건입니다.
- [ ] `dev/smb_os`, `saas/` 시험 통과
- [x] e2e 3개 통과(8단계 38개, 2단계 38개, 4단계 32개), 모델 사용량이 상한 안
- [x] 템플릿 4개에 `agentic_smb_rules`와 새 화면이 있음
- [ ] ruff(F, E9) 오류 0건

## 7. 위험 평가

| 위험 | 확률 | 영향 | 대응 |
|---|---|---|---|
| 금액 기준 우회: 직원이 문서를 직접 고쳐 큰 발주를 확정함(설계 8절) | 중간 | 높음 | `purchase.order`와 `purchase.order.line`의 `create`·`write` 뒤에 저장된 금액에 `within()`을 다시 적용합니다(2단계, 5단계). 금액 기준 규칙을 끝내면(`retired`) 모든 발주가 승인을 요구하는 지금 동작으로 돌아갑니다. |
| 하루 합계 검사를 동시에 두 승인이 통과함 | 중간 | 높음 | 사업장 계수 행을 정한 순서로 잠그고, 잠금 시점 시험과 실제 커서 2개 시험을 둡니다(2단계). |
| 위임이 대표 모르게 남아 쓰임 | 낮음 | 높음 | 위임은 R1만 만들고 끝내며, 결정 시점에 받는 사람과 만든 대표의 자격을 다시 확인합니다. 범위와 기간은 필수이고 기본값이 없습니다. |
| 기한이 지난 뒤 다른 경로로 승인됨(E27) | 낮음 | 높음 | 새 코드에 대신 승인하는 경로를 만들지 않고, 소스 검사 시험과 기한 뒤 시험으로 고정합니다(3단계). |
| POS 대응 이전 중 값 어긋남(설계 8절 '규칙 이전 중 값 어긋남') | 중간 | 중간 | 같은 `public_id`와 revision으로 복사하고, 이전 함수를 두 번 불러도 같게 하며, 옛 표에 쓰는 코드가 없음을 소스 검사로 고정합니다. 복제본에서 실제 `-u base`로 확인합니다(작업 5.13). |
| 업그레이드 손실 검사가 이전을 손실로 판정함 | 높음(옛 표를 지울 경우) | 높음 | 옛 표와 모델을 지우지 않습니다(`fingerprint.py:12,74-88`). 옛 표의 정리는 다음 버전의 별도 작업으로 남깁니다. |
| 새 모듈이 일부 템플릿에 설치되지 않음 | 중간 | 중간 | 7단계에서 템플릿마다 설치된 모듈을 확인하고, 빠졌으면 P1의 설치 경로나 `build-template`로 다시 만듭니다. |
| 할 일이 메일을 보냄(설계 8절) | 낮음 | 중간 | P1의 문맥(`mail_activity_quick_update`)을 쓰고, 카드 행동 뒤에도 `mail.mail` 행이 0개인지 시험합니다(시험 3.8). |
| 휴대폰에서 칸반 카드와 확인 대화 상자가 시안과 다르게 보임(설계 11절) | 중간 | 중간 | 화면이 생긴 직후(3단계, 6단계) 실제 브라우저로 보고, 7단계에서 다시 봅니다. |
| 시안 확인이 늦어 6단계가 밀림 | 중간 | 낮음 | 시안을 1단계 동안 미리 만들어 확인을 받습니다(작업 6.0). |
| Odoo 내부 코드 변경(설계 8절, Owl `3.0.0-alpha.50`) | 중간 | 중간 | 결정함과 규칙표는 표준 화면으로 만들고, JS는 오늘 화면 1개로 줄이며, hoot 시험을 둡니다. |
| 고객 글에 섞인 지시가 규칙이 됨(설계 8절) | 중간 | 높음 | Agent는 제안만 하고 확정 기록만 읽히며, 돈 규칙은 대표만 확정합니다. |
| 대표의 결정 피로(설계 8절) | 중간 | 중간 | 위임과 금액 기준을 제공하되 기본값은 꺼 둡니다(U3). 효과는 첫 고객 사용 뒤 판단합니다. |
| 실장 역할 템플릿이 `group_smb_manager`를 주지 않음 | 중간 | 중간 | 4.2절에서 P2 결과로 확인하고, 다르면 역할 검사를 어떻게 바꿀지 사용자에게 묻습니다. |
| 업그레이드 시간 증가(설계 8절) | 높음 | 낮음 | 화면과 표 변경을 이 계획 안에 모으고 템플릿 갱신은 7단계에서 1번 합니다. |
| 실제 모델 e2e 비용 | 낮음 | 낮음 | 호출 16번, 3,000 micro USD를 상한으로 적고 실행 전에 사용자 확인을 받습니다. |
| Browser 창이 숨겨져 화면 확인이 안 됨 | 중간 | 낮음 | 창을 보이게 한 뒤 확인하고, 보이지 않으면 RPC로 대신 확인하고 그 사실을 적습니다. hoot 시험은 창과 관계없이 실행됩니다. |

## 8. 롤백 전략

1~6단계의 변경은 `smb_os_test`와 그 복제본에만 적용하고, 템플릿과 시험 고객은 7단계에서만 갱신합니다. 따라서 1~6단계를 되돌릴 때 템플릿 복원은 필요하지 않습니다. 단계를 시작하기 전에 `smb_os_test`를 `.local/smb-os/pg-client/pg_dump.exe -h 127.0.0.1 -p 54329 -U smb_os -Fc`로 `.local/smb-os/backups/p3/<단계>-<시각>.dump`에 백업합니다(판단).

- **1단계**: `custom_addons/agentic_smb/decision_limits.py`, `decision_messages.py`, `models/decision_delegate.py`, `models/display_term.py`, `views/smb_decision_delegate_views.xml`, 시험 파일 2개와 `dev/smb_os/test_decision_limits.py`를 지우고, `models/__init__.py`, `__manifest__.py`, `security/ir.access.csv`, `api/`, `tests/__init__.py`, `decision_source.py`의 `delegable` 표시, `run_tests.py`를 되돌립니다. 새 표는 모듈 갱신 때 지워지며 고객 자료가 없습니다.
- **2단계**: `approval.py`, `replenishment.py`, `approval_messages.py`, `__manifest__.py`를 되돌리고 시험 파일 2개를 지웁니다. `run_id` 열은 모듈 갱신으로 지워지며, 그 사이에 만든 요청의 다른 값은 바뀌지 않습니다.
- **3단계**: `decision_inbox_views.xml`, `decision_card.scss`, `decision_reason.py`, 시험 파일을 지우고, P1 파일(`decision_notice.py`, `decision_source.py`, `decision_sources.py` 2개, `decision_card_contract.py`)의 이 계획 변경분을 되돌립니다. 알림 기록의 원본 상태는 원본에 있으므로 자료 손실이 없습니다.
- **4단계**: `custom_addons/agentic_smb_rules/` 전체와 `saas/config/bundles.json`의 항목을 되돌리고 `-u base` 전에 `smb_os_test`에서 모듈을 제거합니다. 5단계 전이므로 다른 모듈이 의존하지 않습니다.
- **5단계**: POS와 재고 보충 모듈의 의존, 대응 읽기, `migrations/` 폴더, `rules/purchase.json`, `approval_states.py`의 `auto_approve`, `acceptance_facts.py`를 되돌립니다. 이전 뒤에 새로 만든 대응은 대응 규칙에만 있으므로, 되돌리기 전에 그 대응을 옛 표로 옮기는 일회성 script가 필요합니다(판단). 시험 DB는 단계 시작 전 백업으로 복원하는 편이 간단합니다.
- **6단계**: `home_contract.py`, `models/home.py`, `controllers/home.py`, `static/src/today/`, `views/today_action.xml`, 숫자 함수 파일 2개, 시험 파일을 지우고, 메뉴 '오늘'의 동작을 P2의 할 일 목록 동작으로 되돌립니다.
- **7단계**: 템플릿은 작업 7.1 전에 `.local/smb-os/backups/templates/<시각>/`에 백업하고(2026-11-10의 방식), 실패하면 그 백업으로 복원합니다. 확인용 복제 DB는 확인 끝에 지웁니다.

## 9. 진행 현황

- 1단계: 로컬 완료
- 2단계: 로컬 완료
- 3단계: 로컬 완료
- 4단계: 로컬 완료
- 5단계: 로컬 완료
- 6단계: 승인한 시안을 구현하고 PC와 휴대폰에서 확인했습니다. [오늘 화면 시안](../design/b2b-custom-package/today-preview.html)
- 7단계: 템플릿과 대표 업무 검증 3건을 마쳤습니다. PC에서 위임과 금액 확인을, 375px에서 POS 대응을 확인했습니다.

전체 7/7단계 로컬 완료

## 10. 메모와 배운 점

- 2026-11-21 1단계. 위임의 권한, 기간, 한도, 중복 요청, 서울 현지 날짜 전환, 회사별 표시 이름을 Odoo에서 확인했습니다. 금액 비교의 경계와 잘못된 입력은 순수 함수에서 확인했습니다. 새 검사는 기존 승인 시험 파일에 추가했습니다.
- 2단계. 실장이 위임 금액 안에서 발주를 확정합니다. 실제 결정한 사람과 위임, 발주를 제안한 실행을 승인 기록에 남겼습니다. 대표 승인과 가상 발주의 즉시 확정도 같은 하루 합계를 씁니다. 두 Odoo 커서가 30,000원 한도와 기존 10,000원에 10,000원과 15,000원을 동시에 더했을 때 한 건이 적용됐고 최종 합계는 25,000원이었습니다. 승인한 발주서 금액을 늘리는 변경을 거절했습니다. 근거는 `.local/smb-os/p2/odoo-p3-native-approval-followup.log`와 `odoo-p3-amount-lock-result.json`입니다.
- 3단계. 알림에서 결정함 카드와 원본을 여는 경로를 연결했습니다. 첫 회귀에서 권한이 바뀐 원본과 상품을 연결한 뒤의 POS 기록 열기 문제가 확인됐습니다. 원래 기록의 번호와 사업장 권한을 함께 확인하도록 고쳤고 결정 알림 시험 8개가 모두 통과했습니다.
- 1,440px과 375px에서 가상 실장의 결정함을 확인했습니다. 375px에서 할 일 표시, 결정 알림, 승인 순서로 세 번 눌러 10,000원 발주를 확정했습니다. 버튼 높이는 44px입니다. 같은 승인 요청을 다시 보내도 Odoo 승인 이벤트는 한 건이었습니다(`.local/smb-os/p2/p3-inbox-browser-result.json`). 이 화면 검증은 가상 발주와 대역 Agent 판단을 사용했습니다.
- 4단계. 새 규칙 모듈을 Core 템플릿 복사본에 설치했습니다. 제안과 확정·종료, 출처가 지정된 대응의 우선 적용, 과거 시각의 개정 읽기를 확인했습니다. 같은 초에 확정과 종료가 기록돼도 실제 적용 시각을 구분하도록 보완했습니다. Odoo 검사 3개와 패키지 구성 검사 36개가 통과했습니다(`.local/smb-os/p2/odoo-p3-rules-exact-date.log`).
- 5단계. 기존 POS 코드로 가상 대응 개정 4개와 판매 반영 기록 2개를 만든 뒤 복제 DB에서 모듈을 갱신했습니다. 대응 ID, 개정, 정한 사람, 종료 시각과 판매 기록 문구가 같았습니다. 두 번째 이전에서 추가된 행은 0개였습니다. 대표가 확인한 건별 10,000원 기준으로 같은 금액의 발주가 자동 확정됐습니다. 첫 회귀에서 기존 대응 종료 순서와 두 번째 공급자 경로를 고쳤고, 변경 관련 Odoo 검사 17개와 SaaS 검사 34개가 통과했습니다(`.local/smb-os/p2/pos-migration-after.json`, `odoo-p3-rules-pos-followup.log`). 자동 승인 시험은 대역 Agent와 가상 공급 자료를 썼습니다.
- 6단계. 1,440px에서 두 열, 375px에서 한 열을 확인했습니다. 두 폭 모두 가로로 넘치지 않았고 결정함 버튼 높이는 44px, 색은 Odoo 기본색 `#71639e`였습니다. 대표 화면에는 결정 요청 1건, 어제 매출 128,400원, 오늘 발주 예정 10,000원, 모자란 품목 1개가 표시됐습니다. 현장 직원 화면에는 본인의 할 일만 나왔습니다. 가상 대표가 휴대폰의 ‘오늘’에서 두 번 눌러 발주를 확정했습니다. Odoo DB를 조회해 승인과 발주 상태가 확정됐고 화면의 결정 건수와 발주 예정액이 모두 0이 됐음을 확인했습니다. Odoo의 기본 상단 메뉴를 그대로 썼으며, 가상 계정에 여러 사업장이 있어 사업장 이름 대신 건수를 표시했습니다. Odoo 역할 시험과 데스크톱·모바일 HOOT가 통과했습니다. 실제 화면과 결과는 `.local/smb-os/p2/p3-today-* `에 있습니다.
- 7단계. PC에서 ‘하루 합계’ 범위 문장을 확인하고 50,000원 위임을 저장했습니다. 금액 규칙 양식에는 이전 값, 새 값, 허용하는 일이 표시됐습니다. 가상 대표가 규칙을 확정했고 가상 실장에게는 확정 버튼이 표시되지 않았으며 서버에서도 거절됐습니다. 휴대폰에서는 본문에 배치한 ‘다른 대상 고르기’를 눌러 생수를 연결했고 대기 중인 POS 주문은 `ready`가 됐습니다. 기한 경과와 위임 한도 초과는 Odoo 서버 회귀에서 확인했습니다. `.local/smb-os/p2/p3-delegate-browser-proof.json`과 `.local/smb-os/p6-release-20261121/p3-current-ui-result.json`에 화면 확인 결과를 남겼습니다.

## 11. 미확인 항목

- 이 계획은 코드와 문서를 읽고 썼습니다. Odoo, 시험, 화면을 실행하지 않았습니다. P1과 P2는 아직 구현되지 않았으므로 두 계획이 만들 이름과 결과는 4.2절에서 다시 확인합니다.
- 할 일을 메일 없는 문맥으로 만들 때 할 일 표시에 건수가 나타나는지, Odoo의 light 사용자 제외 규칙이 이 제품 사용자에게 적용되지 않는지(설계 11절).
- 휴대폰 폭에서 상단의 할 일 표시가 보이는지, 할 일 묶음을 누르면 결정함 카드 칸반이 열리는지(`activity_menu.js:90-93`의 동작을 코드로만 확인). UXB1의 터치 3번은 이 동작을 전제로 합니다.
- Odoo 20 화면에서 칸반 카드, 확인 대화 상자, 이유 창이 375px 폭에서 시안처럼 보이는지(설계 11절).
- `ir.cron._trigger`의 1분 간격이 셀에서 지켜지는지(설계 11절). 3단계의 '나중에' 뒤 1시간 전 알림이 이 간격에 의존합니다.
- `-u base`가 새 의존 모듈 `agentic_smb_rules`를 실제로 설치하고 POS의 `post-migrate.py`가 그 뒤에 실행되는지는 코드로만 확인했습니다(`ir_module.py:758-768`). 작업 5.13에서 확인합니다.
- `website`가 있는 템플릿에서 새 모듈 설치와 화면 추가가 통과하는지(memory의 `-u agentic_smb` 실패 기록).
- hoot 시험이 이 Windows PC와 Docker 이미지에서 Chrome을 찾는지, `CrossModule`이 이 모듈의 시험만 고르는지(q4 6.4절).
- 동시성 시험(실제 커서 2개)에서 Odoo가 직렬화 오류를 재시도하는지, 재시도 뒤 결과가 거절로 끝나는지.
- 실제 고객의 상품 이름, 바코드, 단위 말이 대응 키로 쓸 만큼 안정적인지(q9 5.2절). 이 계획은 상품 코드 대응만 POS 읽기에 씁니다.
- 규칙표의 '마지막 사용', '적용 건수'를 반영 기록의 `mapping_refs`(JSON)에서 계산하는 비용. 대응이 수천 개일 때의 속도는 측정하지 않았습니다.
- 6절의 단계별 기간과 e2e 비용 상한은 측정 값이 아닙니다.

## 12. 설계 문서와 다른 점

1. **금액 기준과 `approval_required`.** 설계 5.2절 4번은 '환경의 `approval_required` 대신 돈 규칙을 읽는다'고 씁니다. 그러나 고객 방식의 검사 규칙 `approval_on`이 이 값을 요구하고(`replenishment.py:41,63`), 발주 문서 검사도 이 값을 봅니다(`approval.py:266,277`). 따라서 이 계획은 `approval_required=True`를 '승인 기록을 거친다'는 뜻으로 그대로 두고, 금액 기준은 자동 승인 여부만 정합니다. 설계 문장을 '`approval_required`는 그대로 두고, 승인 요청을 사람이 결정할지 자동으로 승인할지를 돈 규칙으로 정합니다'로 고쳐야 합니다.
2. **POS 대응 이전의 옛 표.** 설계 5.4절 8번은 기록을 옮긴다고만 씁니다. 옛 표를 지우거나 행을 지우면 업그레이드 손실 검사가 실패하므로(`saas/domain/fingerprint.py:12,74-88`), 이 계획은 옛 표와 모델을 읽기 전용으로 남깁니다. 또한 설계 문서에 없는 대응 읽기 2곳(`saas/infrastructure/odoo_scripts/acceptance_facts.py:60`, e2e script 3개의 `_map_product` 호출)을 함께 바꾸거나 유지합니다.
3. **레시피.** 설계 5.4절 3번과 6번은 레시피와 `explode`를 규칙 층에 넣지만, 6절 P3의 내용 목록에는 없습니다. 이 계획은 6절을 따라 레시피를 만들지 않습니다. 레시피에는 `mrp`가 필요할 수 있으므로(q9 5.1절) 어느 계획에서 만들지 설계 문서에 정해야 합니다.
4. **상품 이름과 바코드 대응.** 설계 5.4절 8번은 이를 '이 층의 첫 확장'으로 씁니다. POS 계약은 상품 이름을 키로 쓰지 않는다고 정하므로(`dev/smb_os/contracts/pos-sales-contract.json:22`) 계약 변경이 필요합니다. 이 계획은 모델만 출처 종류를 받게 만들고 POS 읽기는 상품 코드만 씁니다. 담당 계획을 설계 문서에 정해야 합니다.
5. **하루 합계의 계산.** 설계 5.2절 3번은 '확정된 발주의 금액 합계'라고 씁니다. 이 계획은 계수 행에 확정 금액을 더해 두고, 확정 뒤 취소된 발주의 금액은 빼지 않습니다(판단, 합계가 실제보다 작게 계산되지 않는 쪽). 설계 문서에 이 기준을 적어야 합니다.
6. **위임 받는 사람의 알림.** 설계 5.1절 5번의 받는 사람(결정할 사람, 만든 사람)에 위임의 받는 사람이 없습니다. 실장이 카드를 받아야 위임이 쓰이므로 이 계획은 '대신 결정' 이유로 알림을 만듭니다.
7. **'다시 요청'을 할 수 있는 사람.** `monitor.line._reopen()`은 재고 보충 관리 그룹과 감시 주인만 허용합니다(`monitor.py:177-182,491-493`). 따라서 위임의 받는 사람은 기한이 지난 카드에서 '다시 요청'을 할 수 없고, 서버가 거절합니다. 설계 5.1절 6번에 이 조건을 적어야 합니다.
8. **위임으로 하는 거절과 철회.** 설계 5.2절은 위임으로 하는 '결정'의 범위를 정하지 않았습니다. 이 계획은 위임으로 승인과 거절을 허용하고(한도 안의 요청만), 철회는 목표 주인만 하게 합니다(판단).
9. **표시 이름 모델의 기록 방식.** 설계 4.4절 1번은 구성 기록을 통제 기록으로 두지만, 통제 기록은 `store_id`가 필수이고(`control_record.py:132`) 표시 이름은 회사 단위입니다(5.3절 7번). 이 계획은 통제 기록과 같은 쓰기 막기와 revision 행을 둔 별도 모델로 만듭니다.
10. **템플릿 갱신 경로.** 설계 4.4절 8번은 `upgrade-cell --module base`만 적습니다. `upgrade-cell`은 `-u`만 부르고(`saas/infrastructure/odoo_runner.py:44`), Odoo는 갱신하는 모듈의 새 의존만 설치합니다(`ir_module.py:758-768`). 따라서 재고 보충이나 POS가 없는 템플릿에는 `agentic_smb_rules`가 설치되지 않을 수 있습니다. P1 계획이 같은 문제를 `upgrade-cell` 변경으로 다루므로(4.2절), 설계 문서에 이 설치 경로를 적어야 합니다.
11. **문서 검사의 범위.** 설계 5.2절 5번은 `purchase.order`의 `create`·`write`만 적습니다. 품목 수량과 단가는 `purchase.order.line`에서도 바꿀 수 있으므로, 이 계획은 품목의 `create`·`write`에도 같은 검사를 둡니다(판단, 8.4 단계의 교훈).
