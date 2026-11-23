# 구현 계획: P5 workflow 제작

**상태**: 초안 (승인 전)
**시작일**: 시작 전
**최종 수정일**: 2026-11-20
**상위 문서**: [구현 설계](../design/b2b-custom-package/implementation-design-20261120.md) 6절 P5, [보강 계획 목록](PLAN_reinforce-index.md)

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

대표와 사무 직원이 맡길 일을 직접 workflow로 만들 수 있는 방법이 지금은 없습니다. 이 계획이 해결하는 사실은 다음과 같습니다.

- 컴파일러 3계열(`smb-linear-1`, `smb-pack-1`, `native-inventory-*`)은 모두 고정된 모양만 받습니다. 예를 들어 `smb-pack-1`은 노드 수가 `5 + 읽기 도구 수`로 정해져 있고(`custom_addons/agentic_smb/models/pack_compiler.py:55`), 자유로운 값은 Agent 지시문 하나입니다. 또한 `_validate`가 저장된 자산을 다시 컴파일하므로(`pack_builder.py:57-69`), `smb-pack-1`을 고치면 게시된 자산이 무효가 될 수 있습니다.
- 시험이 읽기 전용이 아닙니다. `smb.pack.run._finish`는 run이 검증되고 live 설정이 켜져 있으면, 게시 여부를 보지 않고 외부 전송 승인 요청을 만듭니다(`custom_addons/agentic_smb/models/pack_runtime.py:321-323`). 따라서 후보 run도 승인 요청을 만듭니다(q1 F7).
- 화면에서 쓸 수 있는 시험 버튼이 없습니다. 도구 묶음 컴파일의 '평가' 버튼은 목표용 경로를 불러 오류를 냅니다(`custom_addons/agentic_smb/models/agent_builder.py:170-171`). 대기 중인 시험 run을 가져가는 worker도 없어, 공급사가 명령으로 실행합니다(q1 3.3절).
- 자연어 변경은 글 1개(1~1,600자, 2시간 기한)만 받고 schema 2 정의에만 적용됩니다(`custom_addons/agentic_smb/models/authoring.py:50-72`). 대화 화면은 없습니다.
- run이 사람에게 묻고 기다리는 상태가 없습니다. 도구 묶음 run의 상태는 `pending`, `running`과 끝 상태 3개뿐입니다(`pack_runtime.py:21`, `:63`).

### 1.2 목표

- 새 모듈 `agentic_smb_flow`와 자동 설치 연결 모듈 `agentic_smb_flow_purchase`, `agentic_smb_flow_sale`이 단계 종류 목록 `flow-steps@1`, 일반 검증기, 컴파일러 `smb-flow-1`(schema 7), 서버 해석기 `smb.flow.run._advance`, 결정 요청 기록 `smb.flow.decision`, Agent 단계와 `flow_worker`를 제공합니다(5.6절, E34, E48).
- 단계 카드 화면 `smb.flow.sheet`에서 단계를 문장으로 보고, 빈칸을 문장 안에서 고치고, '단계 더하기'로 단계를 더합니다(5.7절, E35).
- Discuss 대화에서 맡길 일을 글로 설명하면 Agent가 초안이나 변경 patch를 제안하고, 사람이 전후 비교를 본 뒤 적용합니다(5.8절 1~4번, E41).
- 화면에서 시험(`mode='trial'`)하고, 사용 시작 마법사로 게시하며, 이전 버전으로 되돌립니다. 돈이나 외부 효과 단계가 있는 버전을 처음 게시할 때는 대표 확인이 필요합니다(5.9절, E36, U12 추천).
- 질문 기록 `smb.agent.question`으로 run이 멈추고, 답을 받은 뒤 이어서 실행합니다. 또한 P3에서 미룬 '규칙 제안을 질문으로 연결'을 완성합니다(5.10절, 5.4절 7번, E46).

### 1.3 범위 밖

| 항목 | 넘기는 계획 |
|---|---|
| 대화 안의 빠른 답 버튼, '사용 시작' 버튼, 대화 안에서 바로 답하기(5.8절 5번) | P7 |
| 운영 대화('이번 주 덜 팔린 상품 알려줘', 5.8절 6번) | P7 |
| 도구 묶음 계약의 `arguments`와 모델이 고르는 읽기(5.11절 4~6번). 이 계획은 workflow 전용의 닫힌 읽기 종류만 만듭니다(3.2절 D9). | P7 |
| 업무 기능별 자료 범위의 실행 시 검사(5.11절 7번, 5.3절 5번 2단계). 이 계획은 `owner_function`을 기록하고 키가 있는지만 검사합니다. | P7 |
| 노드 캔버스가 schema 7을 읽는 일(5.6절 9번), 공급사 견본의 schema 7 설치 경로(`models/workflow.py`의 `_install_workflow` 확장) | 다음 Studio 작업 |
| 공급사 기능 요청 목록의 관리 화면(이 계획은 기록만 남김) | P8c |
| 고객 구성 자료 요약에 workflow 종류를 더하는 일(5.18절) | P8b |

### 1.4 성공 기준

- [ ] 대화로 설명한 일 1개가 공급사 명령 없이 화면에서 시험되고 사용 시작됩니다(실제 모델 e2e, 7단계 작업 7.9).
- [ ] 시험 run(`mode='trial'`)이 발주(`purchase.order`), 판매 주문, 외부 전송 승인 요청(`smb.pack.effect`), 발주 승인(`smb.replenishment.approval`), `smb.flow.decision`, 결정함 알림 기록(`smb.decision.notice`), 할 일(`mail.activity`), `smb.agent.question`을 1건도 만들지 않습니다(Odoo 시험으로 건수 비교).
- [ ] 시험 run에서 `live` 처리기를 부르면 처리기 배정 함수 1곳에서 거절됩니다. 이 함수 밖에서 `live` 처리기를 부르는 코드가 없습니다(소스 검사 시험).
- [ ] 돈이 나가는 단계 앞의 결정 요청 단계를 화면(`unlink`, one2many `write`)으로도, 대화 patch로도 지울 수 없습니다. 결정 요청이 빠진 정의를 `_save`로 직접 저장하면 컴파일이 무효가 되어 후보와 게시가 거절됩니다.
- [ ] 후보 run은 외부 전송 승인 요청을 만들지 않고, 게시된 자산의 run만 만듭니다(q1 F7). 이 수정과 시험 도구 변경이 같은 커밋에 있습니다.
- [ ] 시험 run의 Agent 단계는 `build` worker만 시작할 수 있고, `live` run의 Agent 단계는 `flow_worker`만 시작할 수 있습니다. 다른 worker의 시작은 서버가 거절합니다.
- [ ] `flow.decision` 원본이 결정함에 등록되어 기한 1시간 전 알림과 만료 알림을 1번씩 받고, 기한이 지나면 발주하지 않습니다.
- [ ] 질문 뒤 run이 `waiting_answer`로 멈추고 실행 예약이 새 run을 만들지 않으며, 답 뒤 같은 run이 이어서 실행되고 사실 해시에 답이 들어갑니다.
- [ ] 기존 3계열 컴파일러 시험(`test_pack_runtime.py`, `test_pack_publish.py`, `test_studio.py`, `test_agent_models.py`)이 바뀌지 않고 통과합니다.
- [ ] 기준 시험 수(4.1절에서 P4 완료 시점 값으로 기록) 이상이 Windows와 Docker Odoo, `dev/smb_os`, `saas`에서 통과하고, 템플릿 4개를 갱신합니다.
- [ ] 단계 카드, 시험 결과, 사용 시작 마법사, 대화 화면을 실제 브라우저의 PC 폭과 375px 폭에서 확인합니다.

## 2. 조사한 사실 (2026-11-20)

| 항목 | 사실(`경로:줄`) |
|---|---|
| 의존 | 코어는 `web`에만 의존하고 버전은 `20.0.11.0.0`입니다(`custom_addons/agentic_smb/__manifest__.py:5,9`). 재고 보충은 `purchase_stock`(`agentic_smb_replenishment/__manifest__.py:7`), POS 매출은 `sale_stock`(`agentic_smb_pos_sales/__manifest__.py:9`)에 의존합니다. |
| 게시 규칙 | `_publish`는 이 컴파일의 run 가운데 `execution_kind='real'`, `status='verified'`, 같은 `artifact_hash`, 초안과 결과가 맞는 run을 찾고, 없으면 `exact_candidate_real_evaluation_required`를 냅니다(`pack_builder.py:88-116`, 검색 `:100-104`). |
| 게시 감싸기 | 모든 컴파일의 `_publish`를 개선 사례 검사(`models/improvement.py:283-289`)와 실행 예약 이동(`models/pack_schedule.py:256-268`)이 감쌉니다. 게시 때 납품 견본의 실행 예약을 꺼진 상태로 만듭니다(`pack_schedule.py:270-279`, `:188`). |
| run 재개 | `_begin`은 `running` run을 같은 worker 사용자와 같은 SDK 버전일 때만 다시 받습니다(`pack_runtime.py:178-180`). 실행 예약은 `UNFINISHED = ('pending', 'running')`만 끝나지 않은 run으로 봅니다(`pack_schedule.py:24`, `:85`). |
| 공통 추론 mixin | `smb.inference.run`의 `actor_id`는 필수이고(`models/agent_inference.py:18`), 상태는 `running`, `verified`, `blocked`, `failed`입니다(`:21`). run마다 호출 4번, 6,000 micro USD가 상한이고(`:38-41`, `:54`), `_trace_ready`는 `_inference_required_tools`가 비어 있으면 거절합니다(`:77-90`). |
| 작업 사본의 충돌 검사 | `_save`는 `expected_revision`이 현재 revision과 다르면 `draft_revision_conflict`를 냅니다(`agent_builder.py:42-60`, `:51-52`). |
| 정의 전체 제안 | Studio 제작 모드는 `proposal_kind='inventory_graph'`이고 결과는 `ready`, `unsupported`, `needs_information`입니다(`agentic_smb_replenishment/models/studio_authoring.py:66`, `:157`, `:234-235`). |
| 시험 도구가 의존하는 동작 | `EffectFixture`는 live 설정을 켜고(`custom_addons/agentic_smb/tests/test_pack_effects.py:39-47`), 후보 run의 `finished()` 뒤에 승인 요청이 1건인지 확인합니다(`:58-62`). `new_run`은 기본으로 후보를 쓰고(`tests/test_pack_runtime.py:67-69`), `started`는 `stub`으로 시작합니다(`:74`). `test_pack_effect_expiry.py:13,16`과 `test_pack_effect_ui.py:15`가 이 fixture를 씁니다. |
| 시험 준비 script | `docs/implementation/agentic-smb-os/owner-approval/shell_setup.py:22,44`와 `docs/implementation/saas-agent-platform/phase5/shell_setup.py:22,53`이 live 설정을 켜고 후보 run을 만듭니다. |
| 처리기 등록 | 처리기 표 5개가 `pack_handlers.py:16`에 있고, 같은 키를 두 번 등록하면 `ValueError`입니다(`:19-25`). |
| 초안 기록 | `smb.tool.draft`와 `smb.pack.call`의 `run_id`는 `smb.pack.run`을 가리키는 필수 항목입니다(`pack_runtime.py:341`, `:387`). 따라서 workflow의 메시지 초안은 이 모델을 다시 쓸 수 없습니다. |
| 기다림 선례 | 재고 보충은 승인이 필요하면 목표를 `waiting`, 이유 `approval_pending`으로 둡니다(`agentic_smb_replenishment/models/replenishment.py:562-565`). |
| 발주 문서 검사 | `purchase.order`의 `create`, `write`, `button_confirm` 검사가 `agentic_smb_replenishment/models/approval.py:258-300`에 있습니다. |
| worker 감시 시험 | `GenericityGuardTest`가 `pack_worker.py`, `pack_tools.py`에 영업 용어가 없는지 확인합니다(`dev/smb_os/test_pack_worker.py:360-372`). |
| 화면 선례 | `handle` 위젯 목록(`views/smb_agent_builder_views.xml:10-14`), `target="new"` 결정 마법사(`agentic_smb_replenishment/views/approval_views.xml:84-117`), 1.5초 읽기(`agentic_smb_replenishment/static/src/studio/studio.js:750-765`). |
| Discuss | `_message_post_after_hook`(`addons/mail/models/discuss/discuss_channel.py:1489`), `_get_or_create_chat`(`:1803`), OdooBot의 hook 상속(`addons/mail_bot/models/discuss_channel.py:13-15`). |
| 화면 JS 시험 | `WebSuite.test_unit_desktop`, `MobileWebSuite.test_unit_mobile`(375x667)이 `web.assets_unit_tests`의 시험을 실행합니다(`addons/web/tests/test_js.py:190-217`). 제품 모듈에는 이 묶음에 등록한 파일이 없습니다(`custom_addons` 검색 결과 없음). |
| 순수 파일과 시험 | 순수 파일은 모듈 최상위에 있고(`custom_addons/agentic_smb/pack_effect_states.py` 등), 순수 시험은 `sys.path`에 모듈 폴더를 넣고 import합니다(`dev/smb_os/test_pack_effect_states.py:8-11`). |
| 시험 실행기 | `custom_addons/agentic_smb/tests/__init__.py`에 시험 28개가 등록되어 있습니다. Docker 실행기는 모듈 조합 3개만 허용하고(`dev/smb_os/docker/run_tests.py:17-20`), Windows `Start-Local.ps1`은 2개만 허용합니다(`dev/smb_os/Start-Local.ps1:5`). |
| POS 대조 | 일 매출 대조는 `_reconcile_pos_sales`에서 실행됩니다(`agentic_smb_pos_sales/models/pos_sales.py:476`). |

## 3. 설계 결정 (Clean Architecture 대응)

### 3.1 계층 대응

| 계층 | 구성 요소 | 책임 |
|---|---|---|
| Domain | `custom_addons/agentic_smb_flow/contracts/flow-steps@1.json`(신규), `flow_contract.py`(신규), `flow_trigger_rules.py`(신규), `flow_decision_states.py`(신규), `custom_addons/agentic_smb/agent_question_states.py`(신규). 모두 표준 라이브러리만 import합니다. | 단계 종류와 빈칸 형식, 효과 등급, 다음 단계와 분기 계산, 일반 검증기, 시각·요일 규칙, 결정 요청과 질문의 상태표 |
| Application | schema 7의 `_compile`, `_validate`, `_candidate`, `_publish`, `_restore`, `smb.flow.run._new`, `_advance`, `_dispatch`, `smb.flow.decision._open`, `_approve`, `_decline`, `_withdraw`, `_expire_lapsed`, `smb.agent.question._ask`, `_answer`, `_withdraw`, `_expire_lapsed`, `smb.flow.sheet._commit`, 제작 요청(`purpose='workflow_chat'`)의 제안 적용 | 역할 검사, 사업장 범위, 요청 키, 잠금, 이벤트. 바깥 일은 등록된 처리기로만 합니다. |
| Interface Adapters | 읽기, 계산, 초안 처리기(`preview`, `live`), `agentic_smb_flow_purchase`와 `agentic_smb_flow_sale`의 처리기와 문서 검사, `agentic_smb_workspace`의 알림 처리기와 대화 hook, controller `/smb/v1/flow/...`, 화면 정의, 문장 field widget, `flow_worker.py`, build worker의 workflow 처리, worker 쪽 제안 양식 `flow_schema.py` | 자료를 바꾸는 일만 합니다. 업무 규칙을 두지 않습니다. |
| Frameworks & Drivers | Odoo ORM, `ir.cron`, Owl, Discuss, LangChain, gateway, PostgreSQL | 바꿔도 위 3개 계층을 고치지 않게 둡니다. |

### 3.2 주요 결정

| 번호 | 결정 | 이유 | 감수하는 점 |
|---|---|---|---|
| D1 | `agentic_smb_flow`는 `agentic_smb`, `agentic_smb_rules`에만 의존하고, 연결 모듈 2개는 `purchase`, `sale`과 함께 자동 설치됩니다(5.6절 1번, E34). | 구매, 판매, `mail` 없이도 workflow를 설치하고 시험할 수 있습니다(설계 4.2절). | 알림 단계와 대화는 코어 등록 구조를 거칩니다(작업 3.13, D13). |
| D2 | 단계 종류 목록은 JSON 파일 1개(`contracts/flow-steps@1.json`)이고, Odoo와 worker가 같은 파일을 읽습니다. 파일 해시를 순수 시험에 고정합니다(E48). | 새 단계 종류가 worker 코드 변경 없이 제안 양식에 들어갑니다(q5 5.2절). `@1`을 고치면 시험이 실패합니다. | 종류를 더하려면 `@2` 파일과 컴파일러 분기가 필요합니다. |
| D3 | 기존 기록 4개에 schema 7을 더하고 `pack_builder.py`와 같은 방식으로 상속합니다. 작업 사본은 일반 모델 `smb.flow.sheet`입니다(E34, E35). | revision, 현재 revision 검사, 후보와 게시의 유일성, 요청 키를 그대로 씁니다. | `_publish` 감싸기 2개(2절)와 함께 시험해야 합니다. |
| D4 | 분기, 기다리기, 읽기, 계산은 서버의 `_advance`만 판단하고, worker는 Agent 단계 1개씩만 받습니다(5.6절 6번). | 판단 코드가 두 곳에 생기지 않습니다(q1 5.3절). | Agent 단계가 끝날 때마다 서버가 `_advance`를 다시 부릅니다. |
| D5 | `draft`, `money`, `external` 처리기는 `preview`와 `live`로 등록하고, `_dispatch` 1곳만 `live` 표를 읽으며 시험 run이면 거절합니다(E36). | 검사가 1곳에 있어야 빠지는 처리기가 없습니다. 소스 검사 시험으로 고정합니다. | 처리기를 직접 부르는 경로를 만들 수 없습니다. |
| D6 | Agent 단계에서 run은 `wait_for='agent'`로 멈추고, `smb.flow.agent.run`은 worker가 시작할 때 만듭니다. 시험 run은 build 서비스 계정만, `live` run은 운영 worker 계정만 시작할 수 있고, 이 검사는 시작 함수에 둡니다(5.6절 7번, 5.9절 4번). | 공통 mixin의 `actor_id`가 필수입니다(2절). 목록 거르기만으로는 참조를 아는 다른 worker가 시작할 수 있습니다(설계 4.4절 2번). | build 계정의 역할 이름을 P4 결과에 맞춰야 합니다. |
| D7 | `smb.flow.decision`은 새 통제 기록이며, 위임은 P3의 `smb.decision.delegate`(원본 종류 `flow.decision`), 금액 비교는 P3의 `within()`을 씁니다. 만료는 15분 예약 작업, 기한 알림은 결정함 원본 등록으로 받습니다(5.6절 5번, E27, E32). | 결정 권한과 금액을 검사하는 곳이 1곳이어야 우회 경로가 없습니다. | P3의 이름과 인자가 바뀌면 3단계를 고칩니다. |
| D8 | 돈이 나가는 효과는 `agentic_smb_flow_purchase`의 `purchase_confirm`(`money`)만 만들고, 발주 초안은 `draft`입니다. `purchase.order`의 `create`, `write`, `button_confirm`이 저장된 값으로 결정과 `within()`을 다시 검사합니다(설계 4.4절 2번). | 검증기 규칙을 단계 단위로 그대로 적용합니다(12절 4번). | 고객 문서의 카드 예시보다 카드가 1장 많습니다. |
| D9 | 읽기 단계는 workflow 전용의 닫힌 읽기 종류(상품, 규칙 값, 판매 주문 줄, 발주 줄, 재고)와 5.11절 4번의 인자 형식만 받습니다. 다른 앱의 모델은 실행 중에 `model in env`로 확인하고(E49 방식), 읽기는 `requested_by_id`의 권한으로 합니다(설계 4.4절 4번). | 인자 있는 도구 묶음은 P7입니다. 같은 인자 형식이면 P7이 옮길 수 있습니다. | 읽기 코드가 일시적으로 2곳에 있습니다(12절 1번). |
| D10 | 질문 기록은 코어에 두고, 도구 묶음 run과 workflow run은 `waiting_answer`로 멈춥니다. 재개는 먼저 `interrupt()`를 시험하고, 안 되면 답을 사실로 고정한 뒤 Agent 노드를 새로 실행합니다(E46). | `interrupt()`는 확인하지 않았습니다(11절). 두 방식 모두 답이 사실 해시에 들어갑니다. | 두 번째 방식은 같은 run 예산에서 호출 1번이 더 듭니다. |
| D11 | 대표 확인은 '돈이나 외부 효과 단계가 있는 버전의 첫 게시'에 적용하고 `_owner_review_required()` 1개가 판단합니다. 대표(R1)가 시험 결과 양식에서 확인하면 run에 기록됩니다(5.9절 7번, U12 추천). | U12가 결정되면 이 함수만 바꿉니다. 돈 단계를 나중에 더한 경우도 포함합니다. | 대표 확인 전까지 다른 관리자는 사용 시작을 할 수 없습니다. |
| D12 | 되돌리기는 이미 게시된 버전을 다시 사용 중으로 지정하고 시작 조건을 옮기며, 다시 컴파일하지 않습니다(5.9절 9번). | 다시 컴파일하면 새 실제 모델 평가가 필요합니다(`pack_builder.py:100-105`). | 목록 버전이 바뀌어 `_validate`가 실패한 버전은 되돌릴 수 없습니다. |
| D13 | 대화 hook(`agentic_smb_workspace`)은 코어의 제작 요청(`purpose='workflow_chat'`)만 만들고, 제안 적용은 flow가 코어 등록 구조에 등록한 함수가 합니다. 대화 기록은 코어에 두고 채널은 참조 문자열로 저장합니다(5.8절 2~3번, E41). | workspace와 flow가 서로 의존하지 않습니다(설계 4.2절). | flow가 없으면 대화는 '지금은 workflow를 만들 수 없습니다'로 답합니다. |
| D14 | 시험 결과의 1.5초 읽기는 작은 field widget 1개(약 60줄)로 합니다. | 표준 양식은 스스로 다시 읽지 않습니다(12절 3번). | JS가 2개가 됩니다. |

## 4. 의존성

### 4.1 시작 전 확인

- [ ] P3 완료: `smb.decision.delegate`와 `within()`, 결정함 원본 등록 구조와 카드 계약(`decision_card_contract.py`), `smb.decision.notice`의 기한 알림, `smb.rule.service`와 제안 revision. Odoo 시험 전체 통과.
- [ ] P4 완료: `build` workload worker, 공통 요청 기록과 `purpose`, 제작용 gateway 토큰, 429의 '거절됨' 기록, 고객 DB의 남은 제작 한도 항목.
- [ ] P2 완료: 업무 기능 자료와 R1 표시 그룹, 공개 API `custom_addons/agentic_smb/api/registries.py`, 런타임 폴더(`smb_runtime/`) 이동 여부.
- [ ] P0 완료: 시험 실행기가 새 모듈 조합을 받는지 확인합니다. 받지 않으면 1단계 작업 1.11에서 `run_tests.py:17-20`, `Start-Local.ps1:5`를 고칩니다.
- [ ] 사용자 결정 U12를 받습니다. 받기 전에는 추천안(처음 게시는 대표 확인)대로 만들고 그 사실을 10절에 적습니다.
- [ ] 기준 시험 수를 기록합니다. 참고 값은 `de8cd22e` 기준 Odoo 1,042개, `dev/smb_os` 846개, `saas` 1,400개이며, 시작 전에 P4 완료 시점의 수를 다시 집계해 이 칸에 적습니다.

### 4.2 선행 계획의 결과에 따라 다시 확인할 것

| 선행 결과 | 이 계획에서 바뀔 수 있는 내용 |
|---|---|
| P1, P3의 결정 원본 등록 함수 이름과 카드 계약 항목 | 3단계 작업 3.10, 6단계 카드 미리보기 |
| P3의 `within()` 위치와 인자, `smb.decision.delegate`의 원본 종류 값 | 3단계 결정 요청 검사 |
| P3의 규칙 서비스와 제안 API, 확정 권한 검사 | 2단계 계산 단계, 4단계 '답을 규칙으로' |
| P4의 요청 기록 이름, `purpose` 값, build worker 경로와 서비스 계정 역할 | 5단계 worker 분리, 7단계 제작 대화 |
| P2의 런타임 폴더 이동 | `flow_worker.py`, `flow_schema.py`의 위치(`smb_runtime/` 또는 `dev/smb_os/`) |
| P2 또는 P3의 hoot 시험 실행 방법 | 6단계 hoot 시험 명령 |
| U14(`sales.settlement`를 실험 모듈로 옮기는지) | q1 F7 수정의 시험 도구(`EffectFixture`) 위치 |

### 4.3 외부

새 패키지는 없습니다. LangGraph, LangChain, pydantic은 이미 고정된 버전을 씁니다.

## 5. 시험 전략

**TDD 원칙**: 시험을 먼저 쓰고 실패하는 것을 확인한 뒤 구현합니다.

| 시험 종류 | 목표 | 목적 |
|---|---|---|
| 순수 시험(`dev/smb_os/test_flow_*.py`, `test_agent_question_states.py`) | 대상 파일 커버리지 90% 이상 | 단계 종류, 빈칸, 검증기, 상태표, 제안 양식 |
| worker 시험(`dev/smb_os`) | `test_flow_worker.py`, `test_pack_worker.py`, P4 build worker 시험 | 가짜 서버와 fixture 모델, 예약 후 호출, 영업 용어 감시 |
| Odoo 시험(`TransactionCase`, `SmbHttpCase`, `get_views`) | 새 폴더 `custom_addons/agentic_smb_flow*/tests/`와 코어, 재고 보충, workspace의 새 파일. 모두 각 `tests/__init__.py`에 등록 | 서비스 함수의 분기, 권한 거절, 시험 방식, 게시 규칙, 화면 정의 |
| hoot 시험 | `custom_addons/agentic_smb_flow/static/tests/*.test.js`(`web.assets_unit_tests`) | widget 2개, desktop과 mobile |
| saas 시험 | 단위 1개 파일, PostgreSQL 통합 경우 1개 | 응답 id와 gateway 원장 대조 |
| 실제 브라우저 확인 | 단계 카드, 시험 결과, 사용 시작 마법사, 대화의 PC 폭과 375px 폭 | 시험이 찾지 못하는 배치 문제 |
| 실제 모델 e2e(7.9) | 대화 5차례(최대 10호출), 시험 2번(최대 8호출), 운영 run 1번(최대 4호출). 합계 22호출, 60,000 micro USD 상한. 실행 전에 사용자 확인 | 성공 기준 1번 |
| 전체 회귀 | Windows `smb_os_test`, Docker, `dev/smb_os`, `saas` | 기준 수 이상 통과 |

커버리지는 순수 파일에서 `coverage run --branch --source=<파일>`로 측정합니다(업무 규칙 90% 이상). Odoo 서비스 함수(자료 접근 80%, controller 70% 목표)는 이 저장소에서 측정 도구를 쓴 적이 없으므로, 분기별 시험 목록으로 대신 확인하고 그 사실을 10절에 적습니다.

**명령에 쓰는 이름.** 아래 품질 게이트의 '전체 모듈 목록'은 P4 완료 시점의 모듈 목록에 `agentic_smb_flow,agentic_smb_flow_purchase,agentic_smb_flow_sale`을 더한 것입니다(예: `agentic_smb,agentic_smb_rules,agentic_smb_workspace,agentic_smb_data_format,agentic_smb_replenishment,agentic_smb_pos_sales,agentic_smb_flow,agentic_smb_flow_purchase,agentic_smb_flow_sale`).

- Windows 회귀: `.\dev\smb_os\Start-Local.ps1 -Mode test -Modules '<전체 모듈 목록>' -HttpPort 8070`. 결과는 `0 failed, 0 error(s) of N tests` 줄이나 `.local/smb-os/test-<시각>.summary.json`으로 판단합니다.
- 시험 클래스 1개: `.venv-smb\Scripts\python.exe odoo-bin -c .local/smb-os/odoo.conf --http-port 8070 --without-demo=true -d smb_os_test --db-filter '^smb_os_test$' -u <모듈> --test-tags '/<모듈>:<Class>' --stop-after-init --logfile <log>`.
- Docker 회귀: `docker compose -f dev/smb_os/docker/compose.yaml run --rm --env "SMB_TEST_MODULES=<전체 모듈 목록>" test`.
- `dev/smb_os`: `dev/smb_os`에서 `../../.venv-smb-agent/Scripts/python.exe -X utf8 -m unittest discover -s . -p "test_*.py"`.
- `saas`: 저장소 루트에서 `.venv-smb-agent/Scripts/python.exe -m unittest discover -s saas/tests -t .`.
- ruff: `C:/Users/aquap/AppData/Local/Programs/Python/Python312/Scripts/ruff.exe check --isolated --select F,E9 custom_addons/agentic_smb_flow custom_addons/agentic_smb_flow_purchase custom_addons/agentic_smb_flow_sale <바꾼 파일>`.

## 6. 구현 단계

전체 추정은 208~240시간(5~6주, 판단)입니다. 단계마다 혼자 시험하고 되돌릴 수 있게 나눴습니다.

### 1단계: 순수 계약과 모듈 골격 (추정 16~20시간)
**목표**: 단계 종류 목록, 빈칸 검사, 다음 단계 계산, 일반 검증기, 시각·요일 규칙, 상태표 2개를 Odoo 없이 시험하고, 빈 모듈 3개가 설치됩니다.
**상태**: 대기

#### RED
- [ ] 시험 1.1: 목록에 단계 종류 11개(고객 주도 구성 문서 5.4절의 10개와 D8의 `purchase_confirm`)가 있고, 종류마다 빈칸(형식, 범위, 기본값), 효과 등급(`none`, `draft`, `money`, `external`), 실행 위치(`server`, `model`)가 있습니다. 모르는 종류와 모르는 빈칸은 거절됩니다. 목록 파일의 해시가 고정 값과 같습니다(E48). 파일: `dev/smb_os/test_flow_contract.py`
- [ ] 시험 1.2: 빈칸 검사. 시각 `HH:MM`, 요일 집합, 31일 이하 기간, 플랫폼 상한 이하의 원 단위 정수 금액, 기본값 없는 범위(`per_order`, `per_day`), 선택 값, 글 길이. 같은 파일
- [ ] 시험 1.3: 다음 단계와 분기 계산. 닫힌 비교 연산(`<`, `<=`, `>`, `>=`, `==`, `!=`)만 앞 단계 출력의 이름 있는 값에 적용합니다. 같은 파일
- [ ] 시험 1.4: 일반 검증기(5.6절 8번). 분기 안의 분기 거절, 앞 분기의 두 경로가 합쳐지기 전의 다음 분기 거절, 시작에서 `money`·`external` 단계까지의 모든 경로에 금액과 범위를 포함하는 결정 요청이 없으면 거절, 범위 없는 금액 기준 거절, 도달할 수 없는 단계와 순환 거절, Agent 단계 전체의 호출 수와 입력 크기 초과 거절, 모든 오류에 단계 참조가 있음. 같은 파일
- [ ] 시험 1.5: 시각·요일 시작 조건이 사업장 시간대로 다음 실행 시각을 계산하고, 따라잡기 상한을 지킵니다. 간격 실행과 마감 후 실행은 `schedule_rules`를 그대로 씁니다. 파일: `dev/smb_os/test_flow_trigger_rules.py`
- [ ] 시험 1.6: 결정 요청 상태표(`open`, `approved`, `auto_approved`, `declined`, `withdrawn`, `expired`, `executed`)와 질문 상태표(`open`, `answered`, `withdrawn`, `expired`, `consumed`)의 허용 이동만 통과합니다. 파일: `dev/smb_os/test_flow_decision_states.py`, `dev/smb_os/test_agent_question_states.py`
- [ ] 시험 1.7: 모듈 3개가 설치되고, `agentic_smb_flow`의 의존 목록에 `mail`, `purchase`, `sale`이 없으며, 연결 모듈은 `purchase`나 `sale`이 있을 때만 설치됩니다. 파일: `custom_addons/agentic_smb_flow/tests/test_flow_install.py`
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 1.8: `custom_addons/agentic_smb_flow/contracts/flow-steps@1.json`, `flow_contract.py`, `flow_trigger_rules.py`, `flow_decision_states.py`(모두 신규)
- [ ] 작업 1.9: `custom_addons/agentic_smb/agent_question_states.py`(신규)
- [ ] 작업 1.10: 모듈 골격 `custom_addons/agentic_smb_flow/__manifest__.py`, `custom_addons/agentic_smb_flow_purchase/__manifest__.py`, `custom_addons/agentic_smb_flow_sale/__manifest__.py`와 `__init__.py`, `security/ir.access.csv`, `tests/__init__.py`(모두 신규)
- [ ] 작업 1.11: 시험 실행기가 새 조합을 받지 않으면 `dev/smb_os/docker/run_tests.py:17-20`과 `dev/smb_os/Start-Local.ps1:5`에 '전체 모듈 목록'을 더합니다.

#### REFACTOR
- [ ] 빈칸 형식 검사 함수를 1곳으로 모으고, 오류 코드의 한국어 문구 표를 `flow_contract.py`에 둡니다.

#### 품질 게이트
- [ ] `dev/smb_os` 시험 전체 통과, 새 순수 파일 커버리지 90% 이상
- [ ] 시험 클래스 `/agentic_smb_flow:FlowInstallTest` 통과
- [ ] ruff(F, E9) 오류 0건
- [ ] Clean Architecture: 새 순수 파일이 `odoo`, LangChain, HTTP를 import하지 않음(시험 1.1에 import 검사 포함)
- [ ] 보안: 해당 없음(권한 경로 없음)

### 2단계: 컴파일러 schema 7, 해석기, 시작 조건 (추정 32~36시간)
**목표**: schema 7이 컴파일, 후보, 게시 분기를 갖고, `smb.flow.run._advance`가 서버 단계(읽기, 계산·규칙, 분기, 기다리기)를 실행하며, 시작 조건이 run을 만듭니다.
**상태**: 대기

#### RED
- [ ] 시험 2.1: schema 7의 `_compile`이 `compiler_version='smb-flow-1'`, `execution_mode='flow'`로 저장되고, 무효 정의는 단계 참조가 있는 오류로 저장되며, `_validate`가 다시 컴파일해 비교하고, `_candidate`가 후보 버전을 만듭니다. `purchase_confirm` 앞의 결정 요청이 빠진 정의를 `_save`로 저장하면 컴파일이 무효이고 `_candidate`와 `_publish`가 거절됩니다. 파일: `custom_addons/agentic_smb_flow/tests/test_flow_compile.py`
- [ ] 시험 2.2: 기존 3계열 시험 `test_pack_runtime.py:108-243`, `test_pack_publish.py`, `test_studio.py`, `test_agent_models.py`를 바꾸지 않고 다시 실행해 통과합니다(이 단계 전에는 통과, schema 7 분기를 더한 뒤에도 통과).
- [ ] 시험 2.3: `smb.flow.run._new(version, mode, trigger, key)`는 사업장 관리 권한만 부를 수 있고, `mode`는 만든 뒤 바뀌지 않으며, `requested_by_id`가 남고, 같은 요청 키는 같은 run을 돌려줍니다. 다른 사업장 사용자에게는 run이 보이지 않습니다. 파일: `custom_addons/agentic_smb_flow/tests/test_flow_run.py`
- [ ] 시험 2.4: `_advance`가 읽기를 처음 읽을 때 '단계 id와 인자 해시' 단위로 고정하고, 다시 읽으면 고정 값을 돌려주며, `requested_by_id`가 읽을 수 없는 자료는 거절합니다(`sudo` 없음). 계산 단계는 확정된 규칙만 씁니다. 분기는 서버가 판단합니다. Agent 단계에서 `wait_for='agent'`로 멈추고, 시각 기다리기에서 `waiting`으로 멈추며, 마지막 단계에서 끝납니다. 같은 파일
- [ ] 시험 2.5: worker 경로에는 분기를 정하는 입력이 없습니다(controller 소스 검사). 같은 파일
- [ ] 시험 2.6: 시작 조건 `smb.flow.trigger`는 게시된 버전에만 만들 수 있고 꺼진 상태로 만들어지며, 켜기는 사업장 관리 권한만 합니다. 예약 작업은 시간 칸마다 run을 1번만 만듭니다(같은 칸의 두 번째 실행은 0건). 버튼 시작 조건은 화면 버튼으로만 run을 만듭니다. 자료 도착 시작 조건은 코어 이벤트 `pos_sales.day_reconciled`, `data_format.batch_imported`를 받으면 run을 만듭니다. 파일: `custom_addons/agentic_smb_flow/tests/test_flow_trigger.py`
- 예상: 2.2를 뺀 모두 실패합니다.

#### GREEN
- [ ] 작업 2.7: `custom_addons/agentic_smb_flow/models/flow_builder.py`(신규). 정의, 컴파일, 버전의 schema 7 분기
- [ ] 작업 2.8: `models/flow_run.py`(신규). `smb.flow.run`, 실행 단계 기록 `smb.flow.run.step`(입력 해시, 출력, 효과 또는 미리보기), `_new`, `_advance`
- [ ] 작업 2.9: `models/flow_handlers.py`(신규). 읽기, 계산, 효과 처리기 등록 함수. `models/flow_reads.py`(신규)에 상품, 규칙 값 읽기. 연결 모듈은 판매 주문 줄, 발주 줄, 재고(`stock.quant`가 있을 때만)를 등록합니다.
- [ ] 작업 2.10: `models/flow_trigger.py`, `data/flow_cron.xml`(신규). 코어 이벤트 등록은 `custom_addons/agentic_smb/api/registries.py`(P2)에 더하고, `agentic_smb_pos_sales/models/pos_sales.py:476`의 대조 끝과 P4의 가져오기 묶음 완료 지점에서 이벤트를 냅니다.

#### REFACTOR
- [ ] 사실 고정과 해시 계산을 `pack_runtime.py:187-202`와 같은 순서로 맞추고, 겹치는 함수는 코어 `api/records.py`의 `digest`를 씁니다.

#### 품질 게이트
- [ ] 새 시험 클래스와 기존 4개 파일 통과, Windows 회귀(전체 모듈 목록) 통과
- [ ] ruff(F, E9) 오류 0건
- [ ] Clean Architecture: `_advance`는 순수 파일의 다음 단계 계산과 등록 처리기만 부름(소스 검사)
- [ ] 보안: 다른 사업장의 run 읽기, worker의 `_new`, 일반 사용자의 시작 조건 켜기, 권한 없는 자료 읽기가 각각 거절됨

### 3단계: 효과 단계와 결정 요청 (추정 32~36시간)
**목표**: 초안 단계와 `purchase_confirm`이 `preview`와 `live`로 동작하고, `smb.flow.decision`이 위임과 금액 범위를 검사하며, 결정함에 등록되고, 발주 문서의 우회 경로가 막힙니다.
**상태**: 대기

#### RED
- [ ] 시험 3.1: 시험 run이 `live` 처리기를 요청하면 `_dispatch`가 `trial_live_refused`로 거절합니다. `_dispatch` 밖에서 `live` 표를 읽는 코드가 없습니다(소스 검사). 파일: `custom_addons/agentic_smb_flow/tests/test_flow_effects.py`
- [ ] 시험 3.2: 발주 초안 단계는 거래처별 여러 줄 초안을 만들고, `preview`는 변경할 수 없는 미리보기 행만, `live`는 `draft` 상태의 `purchase.order`만 만듭니다. 파일: `custom_addons/agentic_smb_flow_purchase/tests/test_flow_purchase.py`
- [ ] 시험 3.3: 판매 주문 초안 단계도 같은 규칙을 지킵니다. 파일: `custom_addons/agentic_smb_flow_sale/tests/test_flow_sale.py`
- [ ] 시험 3.4: 결정 요청. 금액이 기준을 넘으면 지정한 업무 기능의 결정할 사람에게, 넘지 않으면 다른 업무 기능이나 `auto_approved`로 갑니다(이벤트에 규칙 참조와 revision). 결정할 사람이 아닌 사용자, 위임 한도 밖, 위임 기간 밖, 철회된 위임, 사업장 구성원에서 빠진 사람의 승인은 거절됩니다. `per_day` 범위에서 동시에 들어온 승인 2건은 1건만 통과합니다(잠금 시점 시험 방식). 파일: `custom_addons/agentic_smb_flow/tests/test_flow_decision.py`
- [ ] 시험 3.5: 기한이 지나면 만료 작업이 `expired`로 바꾸고 `purchase_confirm`을 실행하지 않으며 run은 `stopped`(이유 `decision_expired`)가 됩니다. 기한이 지난 뒤 대신 승인하는 경로가 없습니다(E27). 같은 파일
- [ ] 시험 3.6: 연결된 발주를 `write({'state': 'purchase'})`, `button_confirm()`, 연결 항목을 가진 `create()`로 확정하려 하면 거절됩니다. 승인 뒤 금액이나 줄이 바뀐 발주의 확정도 거절됩니다. 파일: `custom_addons/agentic_smb_flow_purchase/tests/test_flow_purchase.py`
- [ ] 시험 3.7: `flow.decision`이 결정함 원본으로 등록되어 카드가 나오고, 행동 함수는 `_approve`, `_decline`, `_withdraw`만 부르며(소스 검사), 기한 1시간 전 알림과 만료 알림이 1번씩 가고, 원본이 만료되기 전에는 만료 알림이 없습니다. 이 시험은 `agentic_smb_workspace`가 설치된 DB에서 실행하고, 설치되지 않았으면 건너뛰지 않고 실패합니다. 파일: `custom_addons/agentic_smb_flow/tests/test_flow_decision_inbox.py`
- [ ] 시험 3.8: 알림과 기록 단계는 workspace가 등록한 처리기를 부르고, `live`에서 할 일을 만들어도 `mail.mail` 행이 생기지 않습니다. 같은 파일
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 3.9: `models/flow_handlers.py`에 `_dispatch`와 `preview`·`live` 등록
- [ ] 작업 3.10: 결정 요청 기록과 결정함 원본 등록. `models/flow_decision.py`, `models/flow_decision_wizard.py`, `views/flow_decision_views.xml`(모두 신규), `data/flow_cron.xml`에 15분 만료 작업
- [ ] 작업 3.11: `agentic_smb_flow_purchase/models/flow_purchase.py`(신규). 발주 초안과 `purchase_confirm` 처리기, `purchase.order`의 `create`, `write`, `button_confirm` 검사(`approval.py:258-300`과 같은 방식, `within()`을 저장된 값에 적용)
- [ ] 작업 3.12: `agentic_smb_flow_sale/models/flow_sale.py`(신규)
- [ ] 작업 3.13: `agentic_smb_workspace`에 알림 처리기 등록 파일(신규, 이름은 P1 구조에 맞춤)

#### REFACTOR
- [ ] 재고 보충의 발주 검사와 workflow의 발주 검사가 같은 `purchase.order`에서 서로의 발주를 막지 않는지 확인하고, 연결 항목 검사를 함수 1개로 정리합니다.

#### 품질 게이트
- [ ] 새 시험, `agentic_smb_replenishment/tests/test_replenishment_approval.py`, Windows 회귀(전체 모듈 목록) 통과
- [ ] ruff(F, E9) 오류 0건
- [ ] Clean Architecture: 결정 화면 버튼과 결정함 행동 함수가 서비스 함수만 부름(소스 검사)
- [ ] 보안: 시험 3.4~3.6의 거절 경우가 모두 있음

### 4단계: 질문 기록, 멈춤과 재개, 규칙 제안 연결 (추정 28~32시간)
**목표**: 도구 묶음 run과 workflow run이 질문 뒤 `waiting_answer`로 멈추고 답 뒤 이어서 실행되며, 재고 보충은 다음 run에서 답을 읽고, 해석하지 못한 말이 제안 규칙과 질문이 됩니다.
**상태**: 대기

#### RED
- [ ] 시험 4.1: `smb.agent.question`은 run을 맡은 worker나 서버 단계만 만들고, 질문 글은 600자 이하, run마다 1개입니다. 답은 일을 맡긴 사람이나 답할 업무 기능을 가진 사업장 구성원만 하고, 자동 실행 계정의 답과 돈 질문에 대한 목표 주인이 아닌 사람의 답은 거절됩니다. 만료 작업이 기한이 지난 질문을 `expired`로 바꿉니다. 결정함 원본 `agent.question`으로 등록됩니다. 파일: `custom_addons/agentic_smb/tests/test_agent_question.py`
- [ ] 시험 4.2: 도구 묶음 run이 `runs/<ref>/ask` 뒤 `waiting_answer`가 되고, 실행 예약이 같은 대상의 새 run을 만들지 않습니다. 답 뒤 `_begin`이 같은 서비스 계정의 새 process와 바뀐 SDK 버전을 받아 `running`으로 옮기고 `pack.resumed_after_answer`를 남깁니다. 답이 사실 항목 `answer:<질문 참조>`로 고정되어 사실 해시가 바뀌고, 재개 뒤 호출은 같은 run 예산에서 계산됩니다. 파일: `custom_addons/agentic_smb/tests/test_pack_question.py`(신규)
- [ ] 시험 4.3: workflow의 질문 단계와 질문을 낸 Agent 단계가 `waiting_answer`로 멈추고, 답 뒤 `_advance`가 이어서 실행합니다. 파일: `custom_addons/agentic_smb_flow/tests/test_flow_question.py`
- [ ] 시험 4.4: 재고 보충 run은 질문 뒤 이유 `question_pending`의 기다림으로 끝나고, 다음 run이 답이 들어간 새 사실로 시작합니다. 파일: `custom_addons/agentic_smb_replenishment/tests/test_replenishment_question.py`
- [ ] 시험 4.5: '규칙으로 남길 답'은 P3 규칙 층에 제안 revision을 만들고, 답한 사람이 확정 권한을 가지면 같은 요청에서 확정합니다. Agent가 제안한 규칙은 확정 전까지 읽히지 않습니다. 계산 단계에서 확정 규칙이 없는 말은 제안 기록과 질문이 되고, 확정되면 같은 정규화 키를 기다리던 run이 다시 해석됩니다(5.4절 7번). 파일: `custom_addons/agentic_smb_flow/tests/test_flow_question.py`
- [ ] 시험 4.6: worker가 질문 결과를 받으면 `ask`를 부르고 깨끗이 끝나며, 재개 때 사실을 다시 읽지 않습니다. 먼저 `interrupt()` 방식을 fixture 모델로 시험하고, 실패하면 D10의 두 번째 방식으로 시험을 바꿉니다. 파일: `dev/smb_os/test_pack_worker.py`(경우 추가)
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 4.7: `custom_addons/agentic_smb/models/agent_question.py`, `data/agent_question_cron.xml`(신규), 결정함 원본 등록
- [ ] 작업 4.8: `models/pack_runtime.py`에 `waiting_answer` 상태와 `_ask`, `_begin`의 재개 분기. `models/pack_schedule.py:24`의 `UNFINISHED`에 `waiting_answer` 추가. `controllers/pack_runtime.py`에 `ask` 동작 추가
- [ ] 작업 4.9: `dev/smb_os/pack_worker.py`의 질문 결과 처리(영업 용어 없이)
- [ ] 작업 4.10: `agentic_smb_replenishment/models/replenishment.py`의 `question_pending` 기다림(`approval_pending`과 같은 방식, `replenishment.py:562-565`)
- [ ] 작업 4.11: `agentic_smb_flow/models/flow_run.py`의 질문 단계, 계산 단계의 '모름' 처리와 P3 규칙 서비스 연결

#### REFACTOR
- [ ] 질문을 받는 사람 계산을 `agent_question.py`의 함수 1개로 모으고, 결정함 원본 3개(발주, workflow 결정, 질문)의 받는 사람 규칙이 같은 함수를 쓰는지 확인합니다.

#### 품질 게이트
- [ ] 새 시험, `test_pack_runtime.py`, `test_pack_schedule.py`, 재고 보충 시험 전체, `dev/smb_os` 전체(`GenericityGuardTest` 포함) 통과
- [ ] ruff(F, E9) 오류 0건
- [ ] Clean Architecture: 질문 상태 변경이 `agent_question_states.py`의 표만 거침
- [ ] 보안: 자동 실행 계정의 답, 다른 사업장 사용자의 답, 답 없는 재개가 각각 거절됨

### 5단계: Agent 단계, worker 분리, 시험 방식, q1 F7 수정, 게시 규칙 (추정 36~40시간)
**목표**: Agent 단계가 공통 mixin으로 예약과 정산을 하고, 시험 run은 build worker가, `live` run은 `flow_worker`가 처리합니다. 시험 run은 아무 효과도 만들지 않고, 게시는 검증된 시험 run과 대표 확인을 요구하며, 되돌리기가 다시 컴파일하지 않습니다. 도구 묶음 후보 run은 승인 요청을 만들지 않습니다.
**상태**: 대기

#### RED
- [ ] 시험 5.1: `smb.flow.agent.run`, `.call`이 `smb.inference.run`, `.call`을 상속하여 호출 수와 비용 상한을 지킵니다. 결과 양식은 목록의 닫힌 양식(N개 중 고르기, 범위 안의 숫자, 짧은 글, 품목별 범위 안의 수량)이며, 서버가 기록된 모델 출력의 도구 호출 인자와 고정된 사실에 대조합니다. 양식 밖 항목, 범위 밖 수량, 기록과 다른 값은 거절됩니다. 파일: `custom_addons/agentic_smb_flow/tests/test_flow_agent.py`
- [ ] 시험 5.2: 작업 목록 `/smb/v1/flow/agent-runs/due/list`는 build 서비스 계정에게 시험 run만, 운영 worker 계정에게 `live` run만 돌려줍니다. 참조를 알아도 다른 계정의 시작(`begin`)은 `flow_worker_mode`로 거절됩니다. 파일: `custom_addons/agentic_smb_flow/tests/test_flow_http.py`
- [ ] 시험 5.3: 시험 run을 끝까지 실행한 뒤 `purchase.order`, `sale.order`, `smb.pack.effect`, `smb.replenishment.approval`, `smb.flow.decision`, `smb.decision.notice`, `mail.activity`, `smb.agent.question`의 건수가 실행 전과 같습니다. 결정 요청 단계 다음은 '승인했다면' 경로로 이어지고 카드 미리보기 자료(카드 계약 JSON)가 남습니다. `purchase_confirm`은 '시험에서는 실행하지 않음'으로 표시됩니다. 기다리기 단계는 기다리지 않습니다. 확정 규칙이 없어 질문이 필요하면 run은 `stopped`(이유 `answer_needed`)가 됩니다. 파일: `custom_addons/agentic_smb_flow/tests/test_flow_trial.py`
- [ ] 시험 5.4: q1 F7. live 설정이 켜진 상태에서 후보 run을 검증해도 `smb.pack.effect`가 0건이고, 게시된 자산의 run은 1건입니다. 파일: `custom_addons/agentic_smb/tests/test_pack_effects.py`(경우 추가)
- [ ] 시험 5.5: 게시. 이 컴파일의 시험 run이 `real`, `verified`, 기록 완전, gateway 대조 완료일 때만 통과합니다. `stub` run, 다른 컴파일의 run, 대조가 없는 run은 거절됩니다. 돈이나 외부 효과 단계가 있는 버전의 첫 게시는 대표 확인이 없으면 `owner_review_required`로 거절되고, 대표가 아닌 사람의 확인은 거절되며, 대표 확인 뒤에는 사업장 관리자가 게시할 수 있습니다. 돈 단계가 없는 버전은 확인이 필요 없습니다. 파일: `custom_addons/agentic_smb_flow/tests/test_flow_publish.py`
- [ ] 시험 5.6: 되돌리기 `_restore(version)`이 사용 중인 버전과 시작 조건을 옮기고, 컴파일, 버전, run을 새로 만들지 않습니다. 게시되지 않은 버전, 다른 정의의 버전, 사업장 관리 권한이 없는 사용자는 거절됩니다. 같은 파일
- [ ] 시험 5.7: `flow_worker`가 작업 목록을 읽고, 호출 전에 예약하고, 기록을 보내며, 결과를 서버에 보냅니다. 가짜 서버와 fixture 모델을 씁니다. `flow_worker.py`에 영업 용어가 없는지 확인하는 감시 시험을 둡니다. build worker의 시험 run 처리와 응답 id 대조 호출도 시험합니다. 파일: `dev/smb_os/test_flow_worker.py`(위치는 4.2절), P4 build worker 시험 파일
- [ ] 시험 5.8: `ConfirmModelResponses`가 원장에 없는 응답 id 목록을 돌려줍니다(메모리 저장소와 PostgreSQL). 파일: `saas/tests/unit/application/test_confirm_model_responses.py`, `saas/tests/integration/`의 gateway 저장소 시험에 경우 추가
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 5.9: `agentic_smb_flow/models/flow_agent.py`, `controllers/flow_runtime.py`(신규)
- [ ] 작업 5.10: `models/flow_run.py`의 시험 방식 처리와 미리보기 카드 자료
- [ ] 작업 5.11: q1 F7 수정과 시험 도구 변경을 **같은 커밋**으로 합니다. `custom_addons/agentic_smb/models/pack_runtime.py:321`에 '게시된 자산의 run' 조건을 더하고, `tests/test_pack_effects.py`의 `EffectFixture`가 먼저 `real`로 시험하고 게시한 뒤 게시된 버전의 run을 쓰게 바꿉니다. `test_pack_effect_expiry.py`, `test_pack_effect_ui.py`는 이 fixture를 그대로 씁니다. `docs/implementation/agentic-smb-os/owner-approval/shell_setup.py`, `docs/implementation/saas-agent-platform/phase5/shell_setup.py`도 같은 방식으로 고칩니다.
- [ ] 작업 5.12: `models/flow_builder.py`의 `_publish`(시험 run 검사, `_owner_review_required()`), `_restore`, 시험 run의 대표 확인 기록
- [ ] 작업 5.13: `flow_worker.py`, `flow_schema.py`(신규), build worker에 시험 run 처리 추가, `saas/application/confirm_model_responses.py`(신규)와 port, PostgreSQL 어댑터

#### REFACTOR
- [ ] `flow_worker.py`가 `pack_worker.py`의 `PackBudget`, `configured_model`, `ReceivedTrace`를 import해서 쓰고 복사하지 않게 정리합니다.

#### 품질 게이트
- [ ] 새 시험, `test_pack_effects.py`, `test_pack_effect_expiry.py`, `test_pack_effect_ui.py`, `test_pack_publish.py`, Windows 회귀(전체 모듈 목록), `dev/smb_os`, `saas` 전체 통과
- [ ] ruff(F, E9) 오류 0건
- [ ] Clean Architecture: `saas` 구조 시험(`saas/tests/unit/test_architecture.py`) 통과, worker가 서버 경로만 부름
- [ ] 보안: 다른 계정의 Agent 단계 시작, `stub` 근거의 게시, 대표 확인 없는 첫 게시, 권한 없는 되돌리기가 각각 거절됨

### 6단계: 단계 카드 화면, 시험 결과 화면, 사용 시작 마법사 (추정 32~36시간)
**목표**: 단계 카드(시안 8), 시험 결과(시안 9), 사용 시작 확인(시안 10)을 표준 화면과 작은 widget 2개로 만들고, 결정 요청 단계를 화면에서 지울 수 없게 합니다.
**상태**: 대기

#### RED
- [ ] 시험 6.1: `smb.flow.sheet._open(definition)`이 현재 revision을 복사하고, `_commit`이 `_save`를 마지막으로 읽은 revision으로 부르며, 그보다 새 revision이 있으면 거절됩니다. 상태 단계는 '초안, 시험 완료, 사용 중'입니다. 파일: `custom_addons/agentic_smb_flow/tests/test_flow_sheet.py`
- [ ] 시험 6.2: `purchase_confirm`이 의존하는 결정 요청 단계를 `step.unlink()`, `sheet.write({'step_ids': [Command.delete(...)]})`, `Command.unlink(...)`로 지우면 서버가 거절하고 이유를 한국어로 돌려줍니다. `purchase_confirm`을 먼저 지우면 결정 요청 단계를 지울 수 있습니다. 같은 파일
- [ ] 시험 6.3: '단계 더하기' 선택 창은 등록된 처리기가 있는 단계 종류만 보여 주고(모델이 없으면 숨김), 새 단계의 빈칸은 목록의 기본값으로 채우며 금액과 범위는 비워 둡니다. 범위가 빈 채로 확정하면 검증기 오류가 단계 카드에 표시됩니다. 같은 파일
- [ ] 시험 6.4: `get_views`로 단계 카드 양식(상태 단계, `handle`, 문장 widget 열, `node_key`·`kind`·JSON 항목이 보이지 않음), 시험 결과 양식(요약, 단계별 결과, 카드 미리보기), 사용 시작 마법사(처음 실행 시각, 돈이 나가는 조건, 기한을 넘겼을 때의 동작, 멈추는 방법, 답하지 않은 질문)를 확인합니다. '시험 실행', '사용 시작', '되돌리기'를 사업장 관리 권한이 없는 사용자가 서버 함수로 부르면 거절됩니다. 파일: `custom_addons/agentic_smb_flow/tests/test_flow_ui.py`
- [ ] 시험 6.5: '시험 실행'은 남은 제작 한도와 이 시험의 최대 비용을 보여 주고, 최대 비용이 남은 금액보다 크면 서버가 시험 run을 만들지 않습니다. 같은 파일
- [ ] 시험 6.6: hoot 시험. 문장 widget이 JSON 빈칸 값을 읽어 시각, 숫자, 선택 입력으로 표시하고, 고친 값을 쓰며, 결정 요청 단계의 지우기 버튼을 비활성화하고 이유를 보여 줍니다. mobile 설정에서는 끌기 핸들이 없고 빈칸 고치기는 됩니다. 읽기 widget은 run이 끝나지 않은 동안 1.5초마다 다시 읽고 끝나면 멈춥니다. 파일: `custom_addons/agentic_smb_flow/static/tests/flow_sentence_field.test.js`, `flow_run_poll.test.js`
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 6.7: `models/flow_sheet.py`, `models/flow_step_add_wizard.py`, `models/flow_start_wizard.py`(모두 신규)
- [ ] 작업 6.8: `views/flow_sheet_views.xml`, `views/flow_run_views.xml`, `views/flow_start_views.xml`, 메뉴(P2의 메뉴 구조 아래, 신규)
- [ ] 작업 6.9: `static/src/flow_sentence_field/`, `static/src/flow_run_poll/`(신규, `registry.category("fields")`에 등록), manifest의 `web.assets_backend`와 `web.assets_unit_tests`
- [ ] 작업 6.10: 카드 미리보기. 먼저 결정함 카드의 QWeb 하위 템플릿을 시험 결과 양식에서 함께 쓸 수 있는지 확인하고, 안 되면 코어의 서버 QWeb 템플릿으로 HTML 항목을 만들어 두 화면이 같이 쓰게 합니다(11절).

#### REFACTOR
- [ ] 문장 widget을 200줄 이하로 유지하고, 문장 조각은 `flow-steps@1.json`의 문장 틀에서 읽게 합니다(화면 코드에 단계 종류 이름을 적지 않음).

#### 품질 게이트
- [ ] 새 시험, hoot 시험(desktop, mobile), Windows 회귀(전체 모듈 목록) 통과
- [ ] ruff(F, E9) 오류 0건
- [ ] Clean Architecture: 화면 버튼이 서비스 함수만 부름(소스 검사)
- [ ] 보안: 시험 6.2, 6.4, 6.5의 거절 경우가 모두 있음
- [ ] 실제 브라우저 확인: 단계 카드, 시험 결과, 사용 시작 마법사를 PC 폭과 375px 폭에서 확인합니다. Browser 창이 숨겨져 화면이 비면 web client RPC(`/web/session/authenticate`, `get_views`, `search_read`)로 대신 확인하고 그 사실을 10절에 적습니다.

### 7단계: 제작 대화 1차, 실제 모델 e2e, 템플릿 갱신과 전체 회귀 (추정 32~40시간)
**목표**: Discuss 대화로 설명한 일이 초안이나 patch가 되고, 사람이 전후 비교를 본 뒤 적용합니다. 실제 모델로 대화부터 사용 시작까지 1번 진행하고, 템플릿을 갱신한 뒤 전체 회귀를 통과합니다.
**상태**: 대기

#### RED
- [ ] 시험 7.1: Agent partner가 있고, '대화' 서버 동작이 `mail.action_discuss`를 `active_id`와 함께 돌려줍니다. Agent가 있는 대화에 사람이 쓴 글은 제작 요청(`purpose='workflow_chat'`)만 만들고 모델을 부르지 않습니다(소스 검사: hook 파일에 HTTP와 모델 호출 없음). Agent 자신의 글과 Agent가 없는 채널의 글은 무시됩니다. 파일: `custom_addons/agentic_smb_workspace/tests/test_workflow_chat.py`
- [ ] 시험 7.2: 대화 기록에 차례가 남고, 각 요청에 이전 차례 몇 개가 들어가며, 차례마다 호출 2번, 대화마다 10차례 상한을 넘으면 요청을 만들지 않습니다. 남은 제작 한도보다 최대 비용이 크면 요청을 만들지 않습니다. 같은 파일
- [ ] 시험 7.3: 결과 적용. `ready`(처음 만들기)는 새 단계 카드를 만들고, `ready`(고치기)는 patch를 대기 상태로 저장하며, 단계 카드는 마지막 revision과 비교해 더함, 고침, 뺌을 표시합니다. 작업 사본에는 사람이 '적용'을 눌러야 들어갑니다. `purchase_confirm`이 의존하는 결정 요청 단계를 빼는 patch는 적용할 때 6.2와 같은 이유로 거절됩니다. `needs_information`은 질문 2개 이하이며, 범위 없는 금액 기준은 범위를 묻습니다. `unsupported`는 할 수 없는 요구와 이유를 글로 알리고 기능 요청 기록을 남깁니다. 파일: `custom_addons/agentic_smb_flow/tests/test_flow_chat.py`
- [ ] 시험 7.4: worker 답은 `message_post(author_id=<Agent partner>)`로 올라가고, 본문에는 글, 목록, 표, '열어 보기' 연결만 있습니다. 같은 파일(7.1)
- [ ] 시험 7.5: worker의 `flow_graph` 제안 양식이 `flow-steps@1.json`에서 만들어지고, fixture 모델로 3가지 결과와 양식 오류 거절을 확인합니다. 파일: `dev/smb_os/test_flow_schema.py`, P4 build worker 시험 파일
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 7.6: `agentic_smb_workspace`에 Agent partner 자료, '대화' 메뉴와 서버 동작, `discuss.channel._message_post_after_hook` 상속(신규 파일, 이름은 P1 구조에 맞춤)
- [ ] 작업 7.7: 코어의 대화 기록과 기능 요청 기록(신규, P4의 요청 기록 옆), `agentic_smb_flow`의 제안 적용 함수 등록과 단계 카드의 전후 비교 표시
- [ ] 작업 7.8: build worker의 `workflow_chat` 처리와 지시문(고객 글은 자료로 표시하고 권한을 바꾸는 지시로 취급하지 않음)
- [ ] 작업 7.9: e2e script `docs/implementation/b2b-custom-package/reinforce-p5/e2e_flow_build.py`, `shell_flow_build.py`(신규). 시나리오: 대화로 '매일 21시에 재고가 기준보다 적은 재료를 거래처별 발주 초안으로 만들고, 10만 원을 넘으면 나에게 묻기'를 설명함, 범위 질문에 답함, patch 적용, 시험 2번(1번은 답이 필요해 멈추고, 답한 뒤 다시 시험), 대표 확인, 사용 시작, 버튼으로 운영 run 1번. 호출 상한 22번, 비용 상한 60,000 micro USD를 script가 넘으면 멈춥니다. **실행 전에 사용자 확인**을 받습니다.
- [ ] 작업 7.10: 템플릿 4개 갱신. 임시 control DB를 만들고 `saas.infrastructure.cli --control-database <임시 DB> upgrade-cell --module base`(약 13~20분)
- [ ] 작업 7.11: 다시 실행할 e2e. 재고 보충 `docs/implementation/b2b-custom-package/stage8/e2e_replenishment.py`(질문 변경의 영향. 지난 기록은 결정 4번, 12호출, 1,824 micro USD이며 `stage8/result-e2e-replenishment.json:32,220-221`, 상한은 12호출과 24,000 micro USD)와 `docs/implementation/saas-agent-platform/phase5/e2e_live_effects.py`(q1 F7의 영향. 실제 모델 run 1번, 상한 4호출). 둘 다 실제 모델을 쓰므로 **실행 전에 사용자 확인**을 받습니다.

#### REFACTOR
- [ ] hook, 제안 적용, 메시지 올리기가 각각 1개 함수이고 서로의 모듈을 import하지 않는지 확인합니다.

#### 품질 게이트
- [ ] Windows 회귀와 Docker 회귀(전체 모듈 목록), `dev/smb_os`, `saas` 전체가 기준 수 이상 통과
- [ ] ruff(F, E9) 오류 0건
- [ ] Clean Architecture: workspace와 flow가 서로 import하지 않음(소스 검사), 순수 파일 import 검사 통과
- [ ] 보안: 다른 사업장 채널의 글, 권한 없는 사용자의 patch 적용, 상한을 넘는 요청이 각각 거절됨
- [ ] 실제 브라우저 확인: 대화 화면(PC 폭, 375px 폭)과 결과 글의 '열어 보기' 연결
- [ ] 실제 모델 e2e 통과(사용자 확인 뒤), 결과 JSON을 `docs/implementation/b2b-custom-package/reinforce-p5/`에 저장

## 7. 위험 평가

| 위험 | 확률 | 영향 | 대응 |
|---|---|---|---|
| 시험 run이 실제 효과를 만듦(설계 8절) | 중 | 높음 | `_dispatch` 1곳의 거절(D5), 8종 기록의 건수 비교 시험(5.3), q1 F7 수정(5.11) |
| schema 7 분기가 기존 3계열 컴파일, 후보, 게시를 깨뜨림 | 중 | 높음 | 기존 4개 시험 파일을 2단계부터 매 단계 실행, `_publish` 감싸기 2개(2절)와 함께 시험 |
| 금액 기준 우회(설계 8절) | 중 | 높음 | 발주 문서의 `create`, `write`, `button_confirm`에서 저장된 값으로 `within()`을 다시 적용(3.6) |
| 고객 글에 섞인 지시(설계 8절) | 중 | 높음 | 모델은 제안만 하고, 서버 검증기와 사람의 적용을 거치며, 돈은 결정 요청으로만 나갑니다. 지시문에 고객 글을 자료로 표시합니다(7.8). |
| q1 F7 수정으로 기존 시험 도구, 준비 script, e2e가 실패함 | 높음 | 중 | 같은 커밋에서 fixture와 script 2개를 고치고(5.11), 영향받는 e2e를 사용자 확인 뒤 다시 실행합니다(7.11). |
| LangGraph `interrupt()`가 구조화 출력과 함께 재개되지 않음(설계 11절) | 중 | 중 | 4.6에서 먼저 확인하고, 안 되면 D10의 두 번째 방식을 씁니다. |
| 문장 widget이 Owl `3.0.0-alpha.50`의 편집 가능한 목록에서 문제를 일으킴(설계 11절) | 중 | 중 | `registry.category("fields")` 등록만 쓰고 patch하지 않습니다. 문제가 풀리지 않으면 1차는 읽기 전용 문장 열과 하위 양식 대화 상자 편집(q4 2.7절 1번)으로 낮추고 10절에 적습니다. |
| 모델이 설명을 단계 종류로 바꾸는 정확도가 낮음(설계 11절) | 중 | 중 | `needs_information` 질문, 검증기, 전후 비교와 사람의 적용. e2e에서 차례 수와 거절 수를 기록합니다. |
| 제작 대화와 시험 비용이 운영을 멈춤(설계 8절) | 낮음 | 높음 | 제작 토큰(E38), 시작 함수의 계정 검사(D6, 5.2), 차례와 대화 상한(7.2) |
| 재고 보충 발주 검사와 workflow 발주 검사가 같은 `purchase.order`에서 서로 막음 | 중 | 중 | 연결 항목으로 출처를 구분하고, 3단계 게이트에서 `test_replenishment_approval.py`를 함께 실행합니다. |
| 읽기 코드가 P7과 2곳에 생김 | 높음 | 낮음 | 5.11절 4번과 같은 인자 형식(D9). P7 계획이 옮길 대상을 12절 1번에 남깁니다. |
| 카드 미리보기 템플릿을 두 화면이 함께 쓰지 못함 | 중 | 낮음 | 코어 서버 QWeb 템플릿의 HTML 항목으로 바꿉니다(6.10). |
| 업그레이드 시간 증가(설계 8절) | 높음 | 낮음 | 화면과 표 변경을 7단계의 템플릿 갱신 1번에 묶습니다. 측정 값은 773~1,227초입니다(memory 기록). |
| 대표의 결정 피로(설계 8절) | 중 | 중 | 금액 기준의 `auto_approved`, 위임, 답을 규칙으로 저장해 같은 질문을 반복하지 않음 |

## 8. 롤백 전략

| 단계 | 되돌릴 파일 | 되돌릴 자료나 템플릿 |
|---|---|---|
| 1단계 | `custom_addons/agentic_smb_flow*` 폴더 3개, `custom_addons/agentic_smb/agent_question_states.py`, `dev/smb_os/test_flow_*.py`, `test_agent_question_states.py`, 시험 실행기 변경 | 없음 |
| 2단계 | `flow_builder.py`, `flow_run.py`, `flow_handlers.py`, `flow_reads.py`, `flow_trigger.py`, `data/flow_cron.xml`, 코어 `api/registries.py`의 이벤트 등록, `pos_sales.py`와 P4 모듈의 이벤트 줄 | schema 7 기록은 `smb_os_test`에만 있으므로 시험 DB를 다시 만듭니다. |
| 3단계 | `flow_decision*.py`, `views/flow_decision_views.xml`, 연결 모듈의 `models/`, workspace의 알림 처리기 등록 파일 | 없음(시험 DB) |
| 4단계 | 코어 `agent_question.py`, `data/agent_question_cron.xml`, `pack_runtime.py`, `pack_schedule.py`, `controllers/pack_runtime.py`, `dev/smb_os/pack_worker.py`, `replenishment.py`의 변경을 커밋 단위로 되돌림 | 고객 DB에 배포한 뒤 되돌리면 `waiting_answer` run을 `stopped`로 바꾸는 작업이 필요합니다(판단). |
| 5단계 | q1 F7 커밋은 시험 도구, 준비 script와 함께 되돌립니다(설계 8절). `flow_agent.py`, `controllers/flow_runtime.py`, `flow_worker.py`, `flow_schema.py`, build worker 변경, `saas/application/confirm_model_responses.py`는 별도 커밋으로 되돌립니다. | 제작 토큰을 회수하면 시험 실행만 멈춥니다. |
| 6단계 | `flow_sheet.py`, 마법사 2개, `views/flow_*_views.xml`, `static/src/flow_*`, `static/tests/`, manifest의 assets, 메뉴 | 없음 |
| 7단계 | workspace의 대화 파일, 코어의 대화 기록과 기능 요청 기록, build worker의 `workflow_chat` 처리, `reinforce-p5/` script | 템플릿은 `upgrade-cell`이 갱신 전에 남기는 백업 `.local/smb-os/backups/templates/<시각>/`으로 복원합니다. workspace의 대화 파일을 되돌려도 결정함과 승인 동작은 그대로입니다. |

## 9. 진행 현황

- 1~3단계 로컬 확인. 업무 흐름 계약, 실행과 시작 조건, 발주 초안 및 대표 승인 뒤 확정을 확인했습니다.
- 4단계 로컬 확인. 업무 흐름과 정산 질문은 같은 실행에서 재개했습니다. 재고 보충은 답변을 읽은 새 실행에서 목표 달성을 확인했습니다.
- 5단계의 시험용·운영용 Agent worker, 제작 원장 대조, 게시된 도구 묶음의 승인 경로를 로컬 검증했습니다.
- 6단계의 PC와 휴대폰 단계 카드, 시험 실행과 사용 시작 화면을 로컬에서 확인했습니다.
- 7단계 로컬 확인. 밤 9시 발주 업무를 제작 대화에서 적용했습니다. 첫 시험은 질문에서 멈췄고 답을 넣은 시험은 끝났습니다. 대표가 사용을 시작하고 즉시 실행을 눌러 가상 발주 초안과 10만 원 초과 질문을 확인했습니다.

## 10. 메모와 배운 점

U12 추천안을 적용했습니다. 돈이나 외부 효과가 있는 버전을 처음 게시하려면 대표가 시험 결과를 확인해야 합니다.

2026-11-21 LangChain 1.4.9의 `ToolStrategy`에서 도구 묶음의 JSON Schema 분기에 `oneOf`를 사용했습니다. 질문을 만드는 모델 노드와 답변을 기다리는 LangGraph 노드를 분리했습니다. Windows Odoo에서 가상 요청자만 질문에 답하고 서비스 계정의 답은 거절되는 업무 흐름을 확인했습니다.

가상 정산 실행 `0c41594e-77a9-48f0-a611-530b9084ed12`에서 실제 모델이 마감 메모를 매장용으로 쓸지 물었습니다. 답한 뒤 정책과 대조 자료를 다시 읽지 않고 순액 8,000원의 초안을 저장했습니다. 같은 실행으로 두 번 호출했고 190마이크로달러를 기록했습니다. 첫 시도에서 질문 없이 초안을 쓴 부분은 필수 확인이 없을 때 질문을 우선하도록 지시를 고쳤습니다. `.local/smb-os/p6-release-20261121/p5-pack-question-result.json`에 Odoo 수신 이벤트 48개와 대조한 결과가 있습니다.

가상 재고 보충 목표 `92b08bd2-df28-4874-b173-ddd5cce49785`에서 실제 모델이 재고 2개로 목표를 마칠지 물었습니다. 가상 대표가 답한 뒤 새 실행 `3608e6bd-cc80-4b1a-9038-e0e4a3786936`에서 답변과 재고를 읽고 목표 달성을 저장했습니다. 앞 실행과 뒤 실행에서 Odoo 수신 이벤트 18개와 21개를 대조했습니다. 첫 시도에서 ‘답변 대기’ 상태가 Odoo 선택 필드에 없어 질문 저장이 막힌 문제를 고쳤습니다. 같은 폴더의 `p5-rp-question-result.json`에 실행과 질문 참조가 있습니다.

밤 9시 업무의 운영 실행 `4d91d739-5695-4fd7-9ba0-b90d8f5f677c`에는 단가 60,000원인 라면 두 개와 세금 12,000원이 들어갔습니다. 시험 미리보기와 운영 초안이 132,000원으로 일치했고, 대표 질문에 답한 뒤에도 초안이 유지됐습니다. 같은 조건에서 즉시 실행을 반복해 새 초안이 없는 것을 확인했습니다. 같은 폴더의 `p5-night-result.json`에 단계와 주문 참조가 있습니다.

제작 대화에서 모델이 10만 원의 적용 범위를 물었습니다. 휴대폰에서 ‘하루 합계’를 누른 뒤 Agent가 매일 21:00 일정과 초안 금액 조건을 제안했습니다. PC에서 대표 확인과 사용 시작을 거쳐 즉시 실행했고 새 운영 실행 `b98d2985-22b0-42ea-b25a-cb36c2e131c1`에서 132,000원 초안과 확인 질문을 대조했습니다. 두 모델 요청의 Odoo 수신 이벤트 28개를 확인했습니다. [발주 업무 전체 실행 결과](../implementation/b2b-custom-package/reinforce-p5/result-e2e-flow-build.json)

가상 보고서 업무를 실제 `gpt-6-luna`로 시험하고 게시한 뒤 실행했습니다. 시험과 운영 각각 호출 1회가 발생했고 40마이크로달러와 36마이크로달러가 해당 원장에 기록됐습니다. Odoo가 수신한 이벤트 12개와 원본 실행 기록의 입력, 모델 도구 응답, 결정, 결과를 대조했습니다. 첫 시도는 제작 계정으로 정의를 읽지 못했고, 다음 시도는 수신 이벤트에 Agent 실행 연결이 빠져 결과 검증에서 중지됐습니다. 정의는 맡긴 사람의 권한으로 검사하고 수신 이벤트에 실행을 연결해 두 문제를 고쳤습니다. `.local/smb-os/p4-release-20261121/p5-agent-e2e-verified.json`과 `p5-agent-traces/`에 실행·thread 참조가 있습니다.

실제 모델과 가상 전송함을 연결한 외부 효과 검증 28개가 통과했습니다. 후보 시험은 승인 요청을 만들지 않았습니다. 운영에서는 승인 후 가상 메시지를 보냈고, 응답을 잃은 뒤 요청 키로 기존 결과를 찾아 한 건만 보냈습니다. 전송 전 거절과 소유자 거절을 함께 확인했습니다. 결과는 같은 폴더의 `p5-live-effects-result.json`에 있습니다.

Chromium 1,380px와 375px에서 단계 카드, 시험 실행, 사용 시작, Discuss 대화를 차례로 열었습니다. 기본값을 화면에 표시하는 것만으로 초안 개정이 증가하던 동작을 수정했습니다. `p5-browser-final.log`와 화면 이미지에 확인 결과를 남겼습니다.

가상 Discuss에서 `gpt-6-luna`가 10만 원을 발주 건별과 하루 합계 중 어디에 적용할지 물었습니다. 후속 요청에 따라 버튼으로 상품 목록을 읽는 초안을 제안했습니다. 제안 전후 비교를 확인하고 적용한 뒤 시험, 게시, 운영 실행까지 완료했습니다. 두 요청의 Odoo 수신 이벤트 28개와 원본 모델 입출력을 대조했습니다. `p5-chat-e2e-verified.json`과 `p5-chat-applied.json`에 두 요청과 실행 참조가 있습니다.

## 11. 미확인 항목

- 문장 field widget이 Owl 3 alpha 버전의 편집 가능한 목록 안에서 문제없이 동작하는지(설계 11절).
- 모델이 고객의 설명을 단계 종류로 바꾸는 정확도, 대화와 시험의 실제 비용과 대기 시간(설계 11절). 7단계 e2e에서 측정합니다.
- `mail_activity_quick_update` 문맥으로 만든 할 일의 건수 표시, `ir.cron._trigger`의 1분 단위 실행(설계 11절, 기한 알림에 영향).
- hoot 시험을 실행할 Chrome이 이 Windows 기기와 Docker 이미지에 있는지(q4 6.4절). 정확한 test-tags 형식은 hoot를 먼저 도입하는 계획(P2 또는 P3)의 결과를 따릅니다.
- 결정함 칸반 카드의 QWeb 하위 템플릿을 다른 모듈의 양식에서 함께 쓸 수 있는지(6.10).
- 상태 단계, 마법사 양식, Discuss가 375px 폭에서 시안처럼 보이는지(설계 11절).
- Windows 회귀 명령. 공통 지침의 명령은 3개 모듈을 넘기지만 `Start-Local.ps1:5`는 2개 조합만 받습니다. memory 기록에는 3개 모듈 회귀를 scratchpad의 `odoo_test.sh`로 실행한 기록이 있습니다. 1단계 작업 1.11에서 실행 방법을 확정합니다.
- 재고(`stock.quant`) 읽기가 `purchase`만 설치되고 `stock`이 없는 DB에서 숨겨지는지(D9의 실행 중 확인).

## 12. 설계 문서와 다른 점

1. **읽기 단계의 인자.** 설계 5.6절 4번 표는 '인자 있는 읽기(5.11절)'를 쓴다고 하지만, 그 기능은 P7입니다. 이 계획은 같은 인자 형식의 workflow 전용 읽기 종류로 시작하고(D9), P7이 도구 묶음 `arguments`로 옮깁니다. 설계 6절 P5에 이 문장을 더할 것을 제안합니다.
2. **Agent 단계의 작업 목록.** 설계 5.6절 7번은 목록이 예약된 Agent run을 돌려준다고 쓰지만, `smb.inference.run.actor_id`가 필수이므로(`agent_inference.py:18`) Agent run은 worker가 시작할 때만 만들 수 있습니다. 목록은 `wait_for='agent'`인 `smb.flow.run`을 돌려줍니다(D6).
3. **1.5초 읽기의 JS.** 설계 5.9절 4번의 1.5초 읽기는 표준 양식으로 할 수 없으므로 읽기 widget 1개를 더합니다(D14). 설계 5.7절 4번의 'field widget 1개'를 '2개(문장, 상태 읽기)'로 고칠 것을 제안합니다.
4. **발주 확정 단계.** 고객 주도 구성 문서 5.3절의 카드 예시 7장에는 발주 확정 카드가 없습니다. 검증기 규칙(설계 5.6절 8번)을 단계 단위로 적용하려고 11번째 단계 종류 `purchase_confirm`(`money`)을 따로 둡니다(D8). 시안 8에 '승인되면 발주를 확정합니다' 카드 1장을 더해야 합니다.
5. **업무 기능 범위 검사.** 설계 5.6절 8번의 범위 검사에 필요한 '허용 자료 종류'가 업무 기능 자료(5.3절 1번)에 없습니다. 이 계획은 키를 기록하고 등록 여부만 검사하며, 범위 검사는 P7(5.11절 7번)에서 합니다.
6. **대화와 workflow의 연결 위치.** 설계 5.8절은 hook이 만든 요청과 단계 카드를 어느 모듈이 연결하는지 정하지 않았습니다. 이 계획은 코어 등록 구조에 flow의 제안 적용 함수를 등록하고, 대화 기록을 코어에 둡니다(D13).
7. **처음 게시의 범위.** 설계 5.9절 7번의 '처음 게시'를 '돈이나 외부 효과 단계가 있는 버전의 첫 게시'로 해석했습니다(D11). 금액 기준을 올린 버전도 대표 확인을 받을지는 U12와 함께 물을 것을 제안합니다.
8. **시험에서 필요한 답.** 설계 5.9절 2번은 '답이 필요합니다'로 멈춘 뒤의 처리를 정하지 않았습니다. 이 계획은 시험 결과 양식의 답을 P3 규칙 층의 제안 revision으로 남기고 시험을 다시 실행하게 하며, 시험은 `smb.agent.question`을 만들지 않습니다.
9. **질문의 기한.** 설계 5.10절에 기한이 없습니다. 기본값은 기존 승인과 같은 24시간이고(판단), workflow의 질문 단계는 1~72시간을 받습니다.
10. **자료 도착 시작 조건.** flow가 POS와 자료 형식 모듈에 의존하지 않으므로 코어 등록 구조의 이벤트로 연결하고(작업 2.10), 두 모듈에 이벤트를 내는 줄이 1개씩 생깁니다.
