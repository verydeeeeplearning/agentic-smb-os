# 구현 계획: P7 Agent 능력 확장

**상태**: 초안 (승인 전)
**시작일**: 시작 전
**최종 수정일**: 2026-11-20
**상위 문서**: [구현 설계](../design/b2b-custom-package/implementation-design-20261120.md) 6절 P7, [보강 계획 목록](PLAN_reinforce-index.md)
**추정 기간**: 3~4주(설계 6절), 선행 P5, 보강 계획 가운데 마지막 순서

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

P7은 구현 설계의 마지막 계획입니다. P0~P6이 끝나도 Agent에는 다음 4가지 빈칸이 남습니다(2026-11-20, 커밋 `de8cd22e`의 코드에서 확인, 근거는 2절).

- **읽기 도구에 인자가 없습니다.** 도구 선언에 인자 항목이 없고, worker는 모든 읽기 도구를 인자 없는 양식으로 만들며, 일반 실행 구조의 모델은 도구를 하나도 받지 않습니다. 입력 상한도 토큰이 아니라 8,000바이트입니다. 따라서 '이번 주 덜 팔린 상품'처럼 기간과 대상을 정해 묻는 기능을 만들 수 없습니다.
- **누가 일을 맡겼는지 기록하지 않습니다.** 도구 묶음 run에는 실행한 worker만 있고 맡긴 사람이 없습니다. 따라서 'Agent가 맡긴 사람의 업무 기능 범위 안에서만 일함'을 검사할 수 없습니다.
- **권한 검사가 업무 기능이 아니라 넓은 그룹입니다.** 재고 보충 목표, 발주 승인, 외부 전송 승인이 사업장 관리 그룹이나 재고 보충 관리 그룹만 봅니다. P2가 업무 기능과 역할을 만들지만, 기존 검사는 1단계에서 바꾸지 않습니다(설계 5.3절 5번).
- **대화로 묻고 맡기는 경로와 외부 Agent의 접속 경로가 없습니다.** 저장소에 MCP 코드와 라이브러리가 없고, P5의 Discuss 대화는 글과 연결만 보여 줍니다(메시지 본문에는 버튼을 넣을 수 없음, E41).

### 1.2 목표

설계 6절의 목표('대표가 대화로 묻고 맡기며, 외부 Agent도 같은 승인 절차를 거치고, Agent가 맡긴 사람의 업무 기능 범위 안에서만 일한다')를 다음 5가지 결과로 구체화합니다.

1. **업무 기능 범위.** 모든 run과 요청에 `requested_by_id`(맡긴 사람)를 남기고, run 만들기, 도구 호출, 승인과 전송의 3곳에서 업무 기능을 검사합니다(5.11절 7번). 키는 P2의 `smb.job.function` 키(5.3절, 예: `purchasing`)입니다.
2. **역할 2단계.** 재고 보충과 발주 승인의 그룹 검사(`replenishment.py:317`, `approval.py:116` 등)를 업무 기능 표시 그룹 검사로 바꿉니다(5.3절 5번).
3. **인자 있는 읽기와 모델이 고르는 읽기.** 계약에 인자와 한도를 더하고, 읽기 전용 묶음 5개를 맡긴 사람의 권한으로 읽으며, 새 컴파일러 `smb-pack-2`에서 Agent가 선택 읽기를 고릅니다. 입력 상한은 토큰으로 바꿉니다(5.11절 4~6번).
4. **운영 대화와 빠른 답 버튼.** P5의 대화 채널에서 묻고(읽기 도구로 답함) 맡기며(제안 카드를 사람이 확인), Live Chat 챗봇 방식의 버튼을 더합니다(5.8절 5~6번).
5. **외부 Agent 접속.** `agentic_smb_mcp`의 `/smb/mcp/v1`(bearer, 범위 `smb_mcp`)이 읽기와 제안 도구만 보여 주고, 제안은 결정함을 거쳐서만 확정됩니다(5.12절, E47).

### 1.3 범위 밖

- **카카오톡 알림.** U7(카카오톡 사용 범위)이 2026-11-20 기준 미정이므로(설계 10절) 이 계획에서 뺍니다. U7이 정해지면 '외부 알림은 결정 카드로 가는 연결만 보낸다'(E9)는 규칙으로 별도 계획을 만듭니다.
- **MCP 과금(U5)과 고객 템플릿 설치.** `agentic_smb_mcp`는 만들고 시험하지만 묶음과 템플릿에는 넣지 않습니다. 설치 시점은 '판매 결정(U5) 뒤'입니다(설계 4.1절). U5는 이 계획의 시작 조건이 아닙니다.
- **MCP의 전송 초안 제안.** 외부 전송 승인 기록과 초안은 run이 필수이므로(`pack_effect.py:60-61`, `pack_runtime.py:387`), run이 없는 MCP 세션의 전송 초안은 지금 구조로 받을 수 없습니다. MCP 제안은 2종류(재고 보충 목표, 게시된 workflow 실행)로 제한합니다(12절).
- **workflow(`smb-flow-1`) Agent 단계의 선택 읽기.** `flow-steps@1`은 고정이고 바꿀 때는 `@2`를 더해야 합니다(E48). 이 계획은 `smb-pack-2`에만 넣고, `flow-steps@2`는 7단계의 측정 결과를 본 뒤 정합니다.
- **메시지 안의 글 입력 칸.** 선택지는 빠른 답 버튼으로, 자유 값은 결정함 카드에서 받습니다.
- **감시, Studio, 공급 조건 설정의 관리 그룹 검사**(`monitor.py:12`, `studio.py:14`, `supply.py:10`). 설정 권한이므로 바꾸지 않으며, 대표(R1)는 그 그룹을 계속 받습니다.
- 결정 규약 2와 `agent_hash`(P1), 결정함과 위임(P3), `build` workload·용도별 원장·제작 토큰(P4), Discuss 제작 대화·질문 기록·`smb.flow.run`(P5)은 앞 계획의 결과를 씁니다.

### 1.4 성공 기준

- [ ] 이 계획 뒤에 만들어지는 run과 요청(`smb.pack.run`, `smb.flow.run`, `smb.inference.run`을 상속하는 run 3종류, 대화 요청, MCP 세션)의 `requested_by_id` 빈 값이 0건입니다(종류마다 시험 1개).
- [ ] 구매·발주 기능(`purchasing`)이 없는 사람이 맡긴 일에서 Agent의 발주 초안이 거절됩니다. 재고 보충 목표 만들기, 발주 초안 단계가 있는 workflow run 만들기, 대화 제안 확인, MCP 제안 확인의 4가지 경로가 모두 `requester_function_missing`(403)이고, `purchase.order`와 `smb.replenishment.task`가 늘지 않습니다.
- [ ] run이 기다리는 동안 맡긴 사람의 기능을 빼면 다음 도구 호출(`_read_tool`, `_draft`, workflow 단계, 재고 보충 `_apply`)이 거절되고 효과가 생기지 않습니다.
- [ ] 결정할 사람이 효과의 업무 기능을 갖지 않으면 외부 전송 승인과 전송 인가, 발주 승인, workflow 결정 요청의 승인이 `decider_function_missing`(403)입니다.
- [ ] 역할 2단계 뒤에 대표(R1)의 기존 시험(`test_replenishment.py` 100개, `test_replenishment_approval.py` 41개)이 통과하고, `purchasing`과 `stock`만 가진 직원은 목표를 만들고 승인하며, 사업장 관리(R2)만 가진 사람은 거절됩니다.
- [ ] 인자 있는 읽기에서 범위 밖 인자는 거절되고, 같은 인자의 두 번째 읽기는 고정 값을 돌려주며, 맡긴 사람이 볼 수 없는 문서는 결과에 없습니다. 자유 글은 80자 이하이고 자료로 표시되며, 전화·이메일·주소는 없습니다. run 한도(읽기 8번, 24KB)를 넘으면 거절됩니다.
- [ ] `smb-pack-1` 게시 자산의 해시와 유효성이 그대로이고, `smb-pack-2` workflow가 컴파일·후보·게시를 통과하며, 5번째 도구 호출과 토큰 상한을 넘는 호출은 예약 전에 거절됩니다.
- [ ] 운영 대화에서 모의 모델로 '이번 주 덜 팔린 상품' 질문에 근거 참조가 있는 답이 Agent partner로 올라오고, hook은 모델을 부르지 않습니다. 맡기기 제안은 결정함 카드가 되고, 확인 전에는 목표, 발주, run이 생기지 않습니다.
- [ ] 빠른 답 버튼의 hoot 시험이 desktop과 mobile에서 통과하고, 실제 브라우저의 PC 폭과 375px 폭에서 동작합니다. 설정을 끄면 글과 연결만 보입니다.
- [ ] MCP 시험 client로 `initialize`, `tools/list`, `tools/call`이 통과합니다. 전송 도구와 재고 보충 `apply`는 목록에 없고 호출하면 거절됩니다. 브라우저 세션, 다른 범위의 키, 만료된 키, 한도 초과가 거절되고, `smb_mcp` 키로 `/json/2`와 XML-RPC에 로그인할 수 없습니다.
- [ ] 외부 Agent의 제안은 결정함 카드에서 사람이 확인해야만 확정되고, 확인 전 문서는 0건, 두 번 확인해도 결과는 1건입니다.
- [ ] 외부 MCP 클라이언트 1개 이상으로 연결과 `tools/list`를 확인합니다(실행 전 사용자 확인). 못 하면 11절에 남깁니다.
- [ ] Odoo 전체(P6 완료 시점의 기준 수 이상, Windows와 Docker), `dev/smb_os`, `saas` 시험 통과, 템플릿 4개 갱신, 재고 보충 전체 실행 점검 34개 통과.
- [ ] 실제 모델 확인을 호출 27번 이하, 40,500 micro USD 이하로 실행합니다(실행 전 사용자 확인).

## 2. 조사한 사실 (2026-11-20)

| 항목 | 사실 |
|---|---|
| 도구 선언 | `Tool`은 `key`, `kind`, `effect`, `summary`, `sends`만 가지고(`custom_addons/agentic_smb/tool_pack_contract.py:53-65`), `_tool`은 정해진 키 집합만 받습니다(`:78-80`). |
| 묶음 필수 조건 | 읽기와 행동 도구 1개 이상(`tool_pack_contract.py:205-206`), 평가기 1개 이상(`:214-215`), 일반 실행 묶음은 초안 행동 1개(`:217-220`)가 필수라 읽기 전용 묶음을 선언할 수 없습니다. |
| worker의 도구 | 읽기 도구는 `NoArguments`(`dev/smb_os/pack_tools.py:14-15`, `:41-42`)이고, Agent 단계는 도구 `[]`로 `create_agent`를 부릅니다(`dev/smb_os/pack_worker.py:109`). 도구 호출 수 제한은 `i3_worker.py:163-164`, `i4a_worker.py:175-176`에만 있습니다. |
| 입력 상한과 비용 | worker는 입력이 8,000바이트를 넘으면 거절합니다(`pack_worker.py:33`, `:54-55`). profile은 입력 10,000토큰, 출력 1,000토큰, 호출 4번, 도구 호출 4번이고(`custom_addons/agentic_smb/models/agent_profile.py:5-7`), 단가는 10토큰에 입력 1, 출력 5 micro USD입니다(`:6`, `:15-16`). run의 호출 예약은 profile 최대값으로 계산하고(`pack_runtime.py:213-217`), gateway는 1바이트를 1토큰으로 보고 예약합니다(`saas/domain/model_usage.py:43-45`). |
| 토큰 계산 | `tiktoken==0.14.0`이 잠금 파일에 있으나(`dev/smb_os/requirements-agent.lock:1002`) `dev/smb_os` 코드는 쓰지 않습니다. |
| 도구 묶음 run | `actor_id`(worker)만 있고 맡긴 사람이 없습니다(`custom_addons/agentic_smb/models/pack_runtime.py:63-64`). `_new`는 사업장 관리 그룹만 보고(`:134-135`), `_read_tool`은 도구 키 하나로 사실을 고정하며(`:188-202`), `_draft`는 모든 읽기 노드를 요구합니다(`:273-274`). `verified`이면 승인 요청을 엽니다(`:321-323`). 초안은 run이 필수입니다(`:387`). |
| 실행 예약 | `enabled_by_id`는 켠 사람이고(`pack_schedule.py:52`, `:204`), 예약 run은 worker 역할로 만듭니다(`:244-249`). 끝나지 않은 상태는 `('pending', 'running')`입니다(`:24`). |
| 컴파일러 | `smb-pack-1`은 schema 6이고(`pack_compiler.py:15-16`), Agent 노드 설정은 `instruction`만 받으며(`:71-73`), 결과에 `pack_version`과 `model_profile`이 들어가고 도구 목록은 들어가지 않습니다(`:113-114`). |
| 읽기 처리기 | 일반 묶음 처리기는 `sudo()`로 읽습니다(`pack_handlers.py:78-83`). 등록표는 5개입니다(`:16`). |
| 재고 보충 권한 | 목표 만들기는 `role(self.env, 'manager')`(`custom_addons/agentic_smb_replenishment/models/replenishment.py:311`)와 환경 주인이면서 `group_replenishment_manager`인지(`:317`)를 봅니다. `_authorized()`가 효과마다 같은 그룹을 다시 봅니다(`:344-348`). 발주와 입고는 주인 권한으로 실행됩니다(`:490-491`, `:551`, `:601`). |
| 발주 승인 권한 | `_decider`는 사업장 관리 그룹(`approval.py:116`)과 목표 주인(`:119-120`)을, 결정 창 버튼은 사업장 관리 그룹(`:221`)을 봅니다. |
| 외부 전송 승인 | `_approve`는 사업장 관리 그룹(`custom_addons/agentic_smb/models/pack_effect.py:220`)과 위임 사용 가능 여부(`control_delegation.py:46-68`, 위임자 그룹 `:59`)를 봅니다. 승인 기록은 초안과 run이 필수입니다(`pack_effect.py:60-61`). `_authorize`는 위임 검사에 실패하면 오류를 냅니다(`:285-313`). |
| bearer와 CSRF | Odoo는 범위 있는 키를 확인하고 요청 사용자를 키 주인으로 바꿉니다(`odoo/addons/base/models/ir_http.py:342-353`). control 경로는 bearer 없는 요청을 거절합니다(`custom_addons/agentic_smb/controllers/control.py:17-19`). 기존 경로는 모두 `type='jsonrpc'`입니다(예: `controllers/agent_runtime.py:9`). `type='http'` POST는 `csrf=False`가 없으면 CSRF 토큰을 요구합니다(`odoo/http/dispatcher.py:246-261`). |
| API 키 | 키는 `scope`와 `expiration_date`를 가지고(`odoo/addons/base/models/res_users.py:1616-1618`), 관리자가 아니면 만료가 필수이며 그룹 최대 기간을 넘을 수 없습니다(`:1666-1678`). 만들기는 `_generate`(`:1680`), 비밀번호 대신 키 로그인은 `rpc` 범위를 봅니다(`:390`). |
| 대화와 버튼 | HTML 정리가 form 요소를 지웁니다(`odoo/tools/mail.py:436`). Live Chat 챗봇은 `mail.message`에 연결한 별도 모델(`addons/im_livechat/models/chatbot_message.py:8-12`)과 `_store_message_fields` 상속(`addons/im_livechat/models/mail_message.py:10`)으로 버튼을 보여 줍니다. 글 올림 hook은 `addons/mail/models/discuss/discuss_channel.py:1489`입니다. Starter에는 `mail`이 있고 `im_livechat`는 없습니다(`saas/config/plans.json:5`, `:10`). |
| 자연어 변경 요청 | 글 1~1,600자(`authoring.py:55`), 2시간 만료(`:68`), 주인 권한 재확인 `_principal`(`:74-82`)입니다. |
| 사업장 | 회사 1개에 속하고 시간대 기본값은 `Asia/Seoul`입니다(`smb_store.py:17-21`). 판매, 발주, 청구서에는 사업장 항목이 없습니다. |
| 시험 실행 | Odoo 시험은 `tests/__init__.py`에 import해야 실행되고, Docker 시험은 허용된 모듈 조합 3개만 받습니다(`dev/smb_os/docker/run_tests.py:17-20`). 사용자를 만드는 시험 파일이 55개입니다(`new_test_user` 검색). |
| 기존 시험 수 | `test_tool_pack_contract.py` 53개, `test_pack_worker.py` 21개, `test_pack_runtime.py` 66개, `test_tool_packs.py` 14개, `test_pack_schedule.py` 24개, `test_pack_effects.py` 59개, `test_replenishment.py` 100개, `test_replenishment_approval.py` 41개(`def test_` 수). |
| 지금 모듈 | `agentic_smb`, `agentic_smb_pos_sales`, `agentic_smb_replenishment` 3개입니다. `agentic_smb_workspace`(P1), `agentic_smb_rules`(P3), `agentic_smb_flow`(P5)는 앞 계획이 만듭니다. |

## 3. 설계 결정 (Clean Architecture 대응)

### 3.1 계층 대응

| 계층 | 구성 요소 | 책임 |
|---|---|---|
| Domain | `tool_pack_contract.py`(변경), `custom_addons/agentic_smb/function_scope_rules.py`(신규), `read_rules.py`(신규), `proposal_contract.py`(신규), `custom_addons/agentic_smb_mcp/mcp_protocol.py`(신규) | 도구의 `function`, `arguments`, `limits`와 읽기 전용 묶음 검사, 필요한 업무 기능 계산, 자유 글과 개인 정보 처리, 사실 고정 키와 run 한도, 제안 상태표, MCP 요청 모양. 표준 라이브러리만 import합니다. |
| Application | `smb.job.function._require`(신규 함수), `smb.pack.run`의 `_new`, `_open`, `_read_tool`, `_draft`, `_finish`, `smb.pack.schedule._switch`, `smb.agent.proposal`(신규), `smb.replenishment.task`, `smb.replenishment.approval`, `smb.pack.effect`의 해당 함수, `smb.mcp.client`, `smb.mcp.session`(신규) | 순수 규칙을 부르고 업무 기능을 검사하며 통제 기록과 이벤트를 남깁니다. 버튼, controller, worker 경로는 이 함수만 부릅니다. |
| Interface Adapters | `models/read_handlers.py`(신규), `models/pack_compiler_v2.py`(신규), `agentic_smb_mcp/controllers/mcp.py`(신규), `dev/smb_os/pack_tools.py`, `pack_worker.py`, `dev/smb_os/token_estimate.py`(신규), `dev/smb_os/ops_chat_worker.py`(신규), workspace의 hook 분기와 버튼 파일 | 자료를 바꾸는 일만 하고 업무 규칙을 두지 않습니다. |
| Frameworks & Drivers | Odoo ORM, `res.users.apikeys`, Discuss, Owl 3, LangChain, `tiktoken`, 묶음 JSON, `ir.access.csv`, 화면 XML | 바꿔도 domain과 application을 고치지 않습니다. |

### 3.2 주요 결정

| 결정 | 이유 | 감수하는 점 |
|---|---|---|
| D1. 업무 기능 검사는 `smb.job.function._require(user, store, keys, stage)` 1개로 하고, 3곳(`admit`, `call`, `decide`)이 모두 부릅니다. | 5.11절 7번. 검사하는 곳이 하나여야 우회 경로가 없습니다(E32와 같은 이유). | 오류 코드가 단계마다 다릅니다(`requester_function_missing`, `requester_function_revoked`, `decider_function_missing`). |
| D2. 키는 도구 선언의 `function`에 적고 Odoo가 `smb.job.function.key`로 표시 그룹(`agentic_smb.group_fn_<key>`)에 연결합니다. 선언 없는 도구를 쓰는 run은 거절하고, 기존 묶음 버전은 올리지 않습니다. | 버전을 올리면 컴파일 자산이 모두 무효가 됩니다(`pack_builder.py:63-68`). 도구 목록은 컴파일 결과에 없으므로(`pack_compiler.py:113-114`) 해시가 그대로입니다. | 묶음 파일 4개를 같은 변경에서 고칩니다. 키의 존재는 Odoo 시험이 검사합니다. |
| D3. 예전 run의 맡긴 사람은 `pack.created` 이벤트 행위자, 예약의 `enabled_by_id`, 목표 `owner_id` 순서로 찾고, 없으면 거절합니다. 이전 script는 두지 않습니다. | 실제 고객이 없고(E4), 찾지 못할 때 허용하면 검사가 빠집니다. | 행위자를 찾지 못한 예전 run은 다시 만들어야 합니다. |
| D4. 역할 2단계에서 목표 만들기는 `purchasing`과 `stock`, 발주 승인은 `purchasing`을 요구합니다. `replenishment.py:311`, `:317`, `:348`, `approval.py:116`, `:221`의 검사를 바꾸고, 환경 주인과 목표 주인 조건은 둡니다. | 발주와 입고가 주인 권한으로 실행됩니다(`replenishment.py:551`, `:601`). R1은 13개 기능을 모두 가지므로 동작이 그대로입니다. | 구매 담당 직원은 목표를 만들 수 있어도 감시 설정은 못 합니다(1.3절). |
| D5. 읽기 전용 묶음은 `"kind": "reads"`, `always_on: true`이고, 판매(`sale`), 거래처(`base`), 재고(`stock`), 발주(`purchase`), 청구서(`account`) 5개로 나눠 `requires_modules`로 켭니다. | 5.11절 4번. 효과와 모델 비용이 없고, 요금제의 묶음 목록 변경은 사용자 결정이기 때문입니다(판단). | 앱이 있는 모든 고객에게 켜집니다. 비용은 요청과 run 한도로 통제합니다. |
| D6. 읽기 처리기는 `sudo` 없이 `with_user(requester)`로 읽고, 허용 항목만 고정 정렬로, `total_count`, `truncated`, `scope_hash`와 함께 돌려줍니다. 자유 글은 80자로 자르고 `{'data_text': ...}`로 감싸며, 전화·이메일·주소·사업자등록번호는 내보내지 않습니다. | 4.4절 4번, 5.11절 4번, 5.12절, 설계 8절(고객 글에 섞인 지시). | 같은 회사의 사업장 2개는 서로의 문서를 봅니다(사업장 항목 없음). |
| D7. 사실은 '도구 키#인자 해시 16자' 단위로 처음 읽을 때 고정하고, 근거 참조 `read:<run>:<n>`은 서버가 만듭니다. | 5.11절 5번. 모델이 참조를 옮겨 쓰지 않습니다(E44와 같은 이유). | 인자가 다르면 따로 고정되어 읽기 횟수를 씁니다. |
| D8. 선택 읽기는 새 컴파일러 `smb-pack-2`(schema 8)로 만들고 `smb-pack-1`은 바꾸지 않습니다. Agent 노드 설정은 `{'instruction', 'tools'}`, 필수 읽기는 고정 노드입니다. | 5.11절 6번. schema 7은 P5 `smb-flow-1`이 씁니다(판단). 기존 컴파일러를 고치면 게시 자산이 무효가 됩니다(`pack_builder.py:57-69`). | 컴파일러 계열이 하나 늘어납니다. |
| D9. 입력 상한을 토큰으로 바꿉니다. 추정은 `tiktoken` `o200k_base` 토큰 수×1.1+메시지마다 8이고, 인코딩이 없으면 UTF-8 바이트 수를 씁니다. 값은 3.3절입니다. | 한국어 1글자가 3바이트라 바이트 상한이 실제보다 약 3배 엄격합니다(판단). profile 값을 그대로 쓰면 예약 식과 컴파일 결과가 바뀌지 않습니다. | 추정이 작으면 정산 초과(`overrun`)로 run이 실패합니다. gateway는 바이트로 예약하므로 한국어 입력의 gateway 예약이 Odoo 예약보다 큽니다. |
| D10. 운영 대화는 P4의 `build` workload와 제작 토큰으로 처리하고 용도는 `ops_chat`입니다. | 대화형 지연에 맞는 worker는 `build`뿐이고(5.13절 1번), 운영 토큰을 쓰면 대화가 발주 결정의 돈을 씁니다(E38의 이유). | `ops_chat`을 포함 제작 한도에 넣을지는 U11의 일부로 남깁니다(12절). |
| D11. 맡기기와 MCP 제안은 코어의 통제 기록 `smb.agent.proposal`로 받고 결정함 원본 `agent.proposal`로 등록합니다. 사람이 카드에서 확인하면 등록된 종류 처리기가 그 사람의 권한으로 기존 함수를 부릅니다. 1차 종류는 `replenishment.goal`(`smb.replenishment.task._new`)과 `pack.run`(`smb.pack.run._new`)입니다. | 5.8절 6번, 5.12절, E5, E47. 확정은 언제나 사람이 화면에서 하고 기존 권한 검사를 그대로 씁니다. | 전송 초안 제안이 없습니다(1.3절). |
| D12. 빠른 답 버튼은 workspace의 `smb.chat.action`(`mail.message`와 1:1), `_store_message_fields` 상속, `Message` 모델 patch, `mail.Message` template 확장, `Message` 부품 patch 1개로 만들고, 설정 `agentic_smb_workspace.chat_actions`로 끕니다. 버튼은 서버 함수를 부르고 서버가 다시 검사합니다. | E41, 5.8절 5번, 4.4절 2번. 끌 수 있어야 Odoo 갱신 때 1차 화면으로 되돌릴 수 있습니다(설계 8절). | Odoo를 갱신할 때마다 hoot 시험과 화면 확인을 다시 해야 합니다. |
| D13. MCP controller는 `type='http'`, `auth='bearer'`, `bearer_scope='smb_mcp'`, POST만, `csrf=False`이고 bearer 없는 요청을 거절합니다. 64KB 이하 JSON-RPC 2.0 단일 요청만 받고, `initialize`가 `smb.mcp.session`을 만들어 `Mcp-Session-Id`로 돌려주며, GET은 405입니다. | E47. `type='jsonrpc'`는 Odoo의 요청 모양이라 MCP의 `method`를 받을 수 없습니다(판단). 도구 호출에는 서버 알림 흐름이 필요 없습니다(q7 4.4절). | 서버가 먼저 보내는 알림을 지원하지 않습니다. |
| D14. MCP 한도는 client 분당 30번, 하루 1,000번, 세션 읽기 30번, 256KB, 세션 1시간 유휴 만료이고 DB의 기간별 집계 행을 잠가 계산합니다. 키 만료는 최대 90일과 Odoo 그룹 최대 기간 가운데 짧은 값입니다. | 5.12절. 모든 Odoo process가 같은 한도를 보게 합니다. 값은 판단이며 첫 고객 뒤 고칩니다. | 정상 사용이 한도를 넘으면 기다려야 합니다. |
| D15. MCP 키는 사람 본인이 '외부 Agent 연결' 마법사에서 만들고, 자동 실행 계정과 포털 사용자는 만들 수 없으며, 대표(R1)는 회사의 연결을 모두 끊을 수 있습니다. 허용 도구는 키 주인의 업무 기능 범위로 제한합니다. | 5.12절('API 키는 사람의 것'). 권한이 줄어든 직원의 연결을 대표가 바로 끊어야 합니다(판단). | 직원의 연결은 본인과 대표만 봅니다. |

### 3.3 모델 호출 값(5.13절의 비용 한도와 함께 정함)

| 값 | 정한 값 | 근거 |
|---|---|---|
| 호출 1번 입력, 출력 | 10,000토큰, 1,000토큰 | profile `max_input_tokens`, `max_output_tokens`(`agent_profile.py:5`) |
| 호출 1번 최대 비용 | 1,500 micro USD | 5.13절 8번, 단가(`agent_profile.py:6`) |
| run 모델 호출, 도구 호출 | 묶음 `max_calls`(최대 4), 4번 | 계약(`tool_pack_contract.py:107`), profile `max_tool_calls` |
| run 읽기, 고정 바이트, 도구 1번 행 수 | 8번, 24KB, 50행(선언 상한 200행) | 5.11절 5번의 예, 행 수는 판단 |
| run 최대 비용 | 6,000 micro USD | 4×1,500, 기존 run 상한(`agent_inference.py:39`, `:53`)과 같음 |
| 운영 대화 차례 | 모델 호출 3번, 읽기 4번, 24KB, 최대 4,500 micro USD | 판단(읽기 선택 2번과 답 1번) |
| 운영 대화 1개 | 10차례, 최대 45,000 micro USD | 5.13절 8번 제작 대화의 차례 상한과 같음 |

## 4. 의존성

### 4.1 시작 전 확인

- [ ] P5가 완료되었고 그 시점의 Odoo(Windows와 Docker), `dev/smb_os`, `saas` 시험이 통과합니다(선행, 설계 6절).
- [ ] P6이 완료되었거나 P6과 같은 파일을 고치지 않음을 확인했습니다.
- [ ] P2 결과: `smb.job.function` 13개와 키, 표시 그룹 `group_fn_<key>`, `role_rules.py`, 역할 지정과 그룹 맞추기, '대표(모든 업무)' 지정.
- [ ] P1 결과: 결정 규약 2, `agent_hash`, 결정 원본 등록 구조, `agentic_smb_workspace`. P3 결과: 결정함, 결정 위임.
- [ ] P4 결과: `build` workload, 공통 요청 기록과 `purpose`, 제작 토큰, 429의 '거절됨', 남은 한도 보여 주기.
- [ ] P5 결과: Discuss 제작 대화(Agent partner, hook, 대화 기록), `smb.flow.run`과 `owner_function`, `smb.agent.question`, `flow_worker`.
- [ ] **사용자 결정 U7을 받았습니다.** 받지 못했으면 카카오톡을 범위 밖으로 두고 시작합니다. U5는 시작 조건이 아니며 판매 전에 받습니다.

### 4.2 선행 계획의 결과에 따라 다시 확인할 것

- **업무 기능 키.** 이 문서는 q8 4.1절의 키(`owner`, `site_manager`, `accounting`, `sales_order`, `front_desk`, `booking`, `purchasing`, `stock`, `production`, `delivery`, `workforce`, `customer_care`, `company_settings`)를 씁니다. P2가 다르게 정했으면 묶음의 `function`과 시험을 P2의 키로 바꿉니다.
- **표시 그룹의 기본 구성원.** P2가 표시 그룹에 `base.user_root`, `base.user_admin`을 넣었는지 확인합니다. 없으면 1단계 REFACTOR에서 넣습니다.
- **R7·R8의 Odoo 그룹.** `purchase.group_purchase_user`, `stock.group_stock_user`로 발주 확정과 입고가 되는지 2단계 시험 2.1이 확인합니다. 안 되면 P2의 그룹 대응표를 고칩니다.
- **workflow의 인자 있는 읽기.** P5가 workflow 읽기 단계용 인자 처리기를 만들었으면 3단계는 그 처리기를 다시 쓰고 계약 쪽만 더합니다.
- **flow run의 맡긴 사람과 결정 기능.** P5의 `smb.flow.run`에 맡긴 사람 항목, `smb.flow.decision`에 결정 기능 검사가 있으면 그 이름을 쓰고 `_require`를 부르게만 바꿉니다.
- **대화의 종류.** P5의 대화 기록이 제작과 운영을 구분하는 방법을 확인하고 5단계의 hook 분기를 맞춥니다.
- **요청 기록과 결정함 원본.** P4 요청 기록의 항목과 P1·P3 원본 등록 구조의 항목을 확인하고 `ops_chat`, `agent.proposal`을 그 모양으로 더합니다.
- **기준 수와 Docker 목록.** P6 완료 시점의 시험 수를 기준으로 적고, 앞 계획이 바꾼 `run_tests.py:17-20`의 허용 목록에 `agentic_smb_mcp`를 같은 방식으로 더합니다.

### 4.3 외부

- 새 Python 패키지는 없습니다. `tiktoken==0.14.0`은 이미 잠금 파일에 있습니다. `o200k_base` 인코딩 파일을 처음 쓸 때 내려받는지 4단계에서 확인합니다.
- MCP 라이브러리는 쓰지 않고, `initialize`, `tools/list`, `tools/call`, `ping`, `notifications/initialized`만 직접 처리합니다.
- 7단계의 외부 MCP 클라이언트 확인에는 사용자의 클라이언트가 필요하며, 사용자 확인 뒤 실행합니다.

## 5. 시험 전략

**TDD 원칙**: 시험을 먼저 쓰고 실패하는 것을 확인한 뒤 구현합니다.

| 시험 종류 | 목표 | 목적 |
|---|---|---|
| 순수 시험(`dev/smb_os`) | 새 순수 파일과 계약 변경의 분기 전부 | 인자 양식, 읽기 전용 묶음, 업무 기능 계산, 자유 글, 제안 상태표, MCP 요청, 토큰 추정 |
| worker 시험(`dev/smb_os`) | 인자 도구, 선택 도구, 호출 수 제한, 토큰 상한, `ops_chat` | 모의 모델(`build_graph(..., model=...)`, `pack_worker.py:87`)과 `FakePackServer` 방식 |
| Odoo 시험(`TransactionCase`) | 서비스 함수, 거절 경로, 사실 고정, 컴파일러, 제안, MCP 기록 | 3곳 검사, 역할 2단계, 맡긴 사람 권한의 읽기 |
| Odoo HTTP 시험(`HttpCase`, `SmbHttpCase`) | MCP controller | 세션 거절, 키 범위, JSON-RPC 오류, 한도 |
| 화면 시험(`get_views`) | 제안 카드, 연결 마법사, 연결 목록 | 버튼, 그룹, 항목 |
| hoot 시험 | 대화 버튼(desktop, mobile) | Browser 창이 숨겨져도 실행되는 JS 시험(E45) |
| saas 시험 | 읽기 묶음 5개 등록, `ops_chat` 용도 | 묶음 목록과 원장 |
| 실제 브라우저 확인 | 대화 버튼, 제안 카드, 연결 마법사를 PC 폭과 375px 폭에서 1번 이상 | 시험이 찾지 못하는 화면 문제(X10) |
| 실제 모델 e2e | 호출 27번 이하, 40,500 micro USD 이하, 실행 전 사용자 확인 | 도구와 인자 선택, 실제 호출 수와 비용 |
| 외부 MCP 클라이언트 | 1개 이상, 실행 전 사용자 확인 | endpoint와 bearer 키 수용(설계 11절) |
| 전체 회귀 | Windows와 Docker Odoo 전체, `dev/smb_os`, `saas`, 재고 보충 점검 34개 | 기존 동작 유지 |

**시험 파일.** 새 Odoo 시험은 각 모듈의 `tests/__init__.py`에 import합니다. `dev/smb_os`의 `test_*.py`는 unittest discover가 찾습니다.

- 순수·worker: `dev/smb_os/test_function_scope_rules.py`, `test_tool_pack_arguments.py`, `test_read_rules.py`, `test_proposal_contract.py`, `test_mcp_protocol.py`, `test_token_estimate.py`, `test_ops_chat_worker.py`(모두 신규), `test_tool_pack_contract.py`, `test_pack_worker.py`(변경)
- `agentic_smb`: `tests/test_function_scope.py`, `test_pack_read_tools.py`, `test_pack_compiler_v2.py`, `test_agent_proposal.py`(신규), `test_tool_packs.py`(추가)
- `agentic_smb_replenishment`: `tests/test_replenishment_functions.py`(신규)
- `agentic_smb_workspace`: `tests/test_ops_chat.py`, `test_chat_actions_js.py`(신규), hoot 파일 `static/tests/chat_actions.test.js`(신규, manifest의 `web.assets_unit_tests`에 등록)
- `agentic_smb_mcp`: `tests/test_mcp_models.py`, `test_mcp_http.py`(신규)
- saas: `saas/tests/unit/application/test_tool_packs.py`(추가)

**기준 수.** `de8cd22e` 기준 Odoo 1,042개(Windows와 Docker), `dev/smb_os` 846개, `saas/` 1,400개입니다(memory 기록). P7 기준은 P6 완료 시점에 다시 적습니다.

**coverage 목표.** 업무 규칙(순수 파일과 계약 변경) 90% 이상, 자료 접근(읽기 처리기, 제안, MCP 기록) 80% 이상, controller 70% 이상입니다. Odoo 시험은 모델을 부르지 않고 worker가 쓸 기록(`model.output`, `tool.end`)을 직접 씁니다(`agentic_smb_replenishment/tests/common.py`, `test_pack_runtime.py`의 방식).

## 6. 구현 단계

단계별 시간은 판단이며 합계 약 154시간(3~4주, 설계 6절의 추정)입니다.

### 1단계: 맡긴 사람 기록과 업무 기능 범위 검사

**목표**: 모든 run과 요청에 `requested_by_id`를 남기고, 도구의 업무 기능을 3곳에서 검사합니다(D1~D3).
**상태**: 대기
**추정**: 22시간

#### RED
- [ ] 시험 1.1: `required(tools)`가 기능의 합을 돌려주고 선언 없는 도구는 `tool_function_undeclared`입니다. `missing(required, held)`와 단계별 오류 코드를 확인합니다. 파일: `dev/smb_os/test_function_scope_rules.py`
- [ ] 시험 1.2: 계약이 도구의 `function`(형식 `[a-z][a-z0-9_]{1,31}`)을 받고, 틀리면 `pack_tool_invalid`입니다. 기존 묶음 4개가 `function`과 함께 읽힙니다. 파일: `dev/smb_os/test_tool_pack_contract.py`
- [ ] 시험 1.3: 설치된 묶음 도구의 `function`이 모두 `smb.job.function`의 키이고, 기존 게시 자산의 `artifact_hash`가 그대로입니다. 파일: `custom_addons/agentic_smb/tests/test_tool_packs.py`
- [ ] 시험 1.4: `smb.pack.run._new`는 요청한 사람을, 예약 run은 `enabled_by_id`를, 재고 보충·묶음 감시·운영 run은 목표, 감시, 요청의 주인을, P5의 `smb.flow.run`은 시작한 사람을 남깁니다. 파일: `custom_addons/agentic_smb/tests/test_function_scope.py`
- [ ] 시험 1.5: `accounting`이 없는 사업장 관리자의 `sales.settlement` run 만들기와 예약 켜기(`_switch(True)`), `purchasing`이 없는 사람의 발주 초안 단계 workflow run 만들기가 `requester_function_missing`이고 run이 0건입니다. 같은 파일
- [ ] 시험 1.6: `running` 중에 맡긴 사람의 기능을 빼거나, 사업장 구성원에서 빼거나, 비활성으로 바꾸면 `_read_tool`, `_draft`가 `requester_function_revoked`이고 초안이 0건입니다. 같은 파일
- [ ] 시험 1.7: `accounting`이 없는 사업장 관리자의 `smb.pack.effect._approve`가 `decider_function_missing`입니다. 승인 뒤 승인한 사람의 기능을 빼면 `_authorize`가 같은 코드로 거절되고 예산 예약이 생기지 않습니다. `smb.flow.decision` 승인과 P3 위임 결정도 같습니다. 같은 파일
- [ ] 시험 1.8: `requested_by_id`가 빈 예전 run은 `pack.created` 행위자로 검사하고, 없으면 `run_requester_missing`입니다. 같은 파일
- [ ] 시험 1.9: 대표(R1)의 기존 흐름인 `test_pack_runtime.py`, `test_pack_schedule.py`, `test_pack_effects.py`가 그대로 통과합니다.
- 예상: 1.1~1.8은 실패하고, 1.9는 시험 사용자에게 표시 그룹이 없어 일부 실패합니다.

#### GREEN
- [ ] 작업 1.10: `function_scope_rules.py`를 만듭니다. 파일: `custom_addons/agentic_smb/function_scope_rules.py`(신규) (2시간)
- [ ] 작업 1.11: 계약에 `function`을 더하고 묶음 파일의 도구마다 키를 적습니다(`sales.settlement`·`pos.sales`: `accounting`, `inventory.replenishment`: 읽기 `stock`·적용 `purchasing`, `core.synthetic`: `owner`). 버전은 올리지 않습니다. P2가 파일을 `agentic_smb_lab`으로 옮겼으면 그 위치를 고칩니다. 파일: `tool_pack_contract.py`, `custom_addons/*/tool_packs/*.json` (2시간)
- [ ] 작업 1.12: `smb.job.function._require`를 만들어 활성, 사업장 구성원, 회사, 표시 그룹을 `with_user(user)`로 검사합니다. 파일: P2의 `smb.job.function` 모델 파일 (2시간)
- [ ] 작업 1.13: `requested_by_id`를 `smb.pack.run`, 추상 모델 `smb.inference.run`(상속 run 3개에 열이 생김), `smb.flow.run`에 더하고 시작 함수에서 채웁니다. D3의 대체 규칙은 `_requester()` 1개에 둡니다. 파일: `pack_runtime.py`, `pack_schedule.py`, `agent_inference.py`, `replenishment.py`, `portfolio.py`, `operations.py`, P5의 flow run 파일 (4시간)
- [ ] 작업 1.14: 3곳에 검사를 넣습니다. run 만들기: `_new`, `_new_scheduled`, `_switch(True)`, flow run 시작. 도구 호출: `_read_tool`, `_draft`, P5의 단계 처리기 배정 함수. 승인과 전송: `_approve`, `_authorize`, `smb.flow.decision` 결정, P3 위임 결정. 파일: `pack_runtime.py`, `pack_schedule.py`, `pack_effect.py`, P3·P5의 해당 파일 (5시간)
- [ ] 작업 1.15: 새 오류 코드 4개의 한국어 문장을 더합니다. 파일: `custom_addons/agentic_smb/pack_effect_messages.py` (1시간)

#### REFACTOR
- [ ] 공통 시험 도구 `grant_functions(user, *keys)`를 만들어 기존 시험의 사용자 생성 코드를 바꾸고, 필요하면 표시 그룹의 기본 구성원에 `base.user_root`, `base.user_admin`을 넣습니다(`agentic_smb_security.xml:10-15`와 같은 방식). (4시간)
- [ ] 소스 검사 시험으로 `_require` 밖의 `has_group('agentic_smb.group_fn_` 호출이 0건임을 고정합니다.

#### 품질 게이트
- [ ] 새 시험과 기존 시험 통과: `dev/smb_os` 전체, `test_function_scope.py`, `test_tool_packs.py`, `test_pack_runtime.py`, `test_pack_schedule.py`, `test_pack_effects.py`(시험 클래스 1개 명령), 이어서 Windows Odoo 전체 회귀
- [ ] ruff(F, E9) 오류 0건
- [ ] Clean Architecture: 순수 파일이 Odoo, LangChain, HTTP를 import하지 않음 / 버튼과 controller가 서비스 함수만 부름
- [ ] 보안: 3곳마다 거절 시험이 있고, 거절 때 run, 초안, 예산 예약이 생기지 않음

### 2단계: 역할 2단계(재고 보충과 발주 승인)

**목표**: 재고 보충 목표 만들기, 효과마다의 재확인, 발주 승인의 그룹 검사를 업무 기능 검사로 바꿉니다(D4).
**상태**: 대기
**추정**: 14시간

#### RED
- [x] 시험 2.1. 사업장 관리 그룹 없이 `purchasing`과 `stock`만 가진 가상 직원이 목표를 만들고 발주를 승인했습니다. 같은 직원이 10개를 입고했고 가용 재고가 2개에서 12개로 늘었습니다. 기존 `custom_addons/agentic_smb_replenishment/tests/test_replenishment_approval.py` 검사를 확장했습니다.
- [ ] 시험 2.2: R2만 가진 사람, `stock`만 가진 사람의 목표 만들기가 `requester_function_missing`이고 목표가 0건입니다. 같은 파일
- [ ] 시험 2.3: 목표가 기다리는 동안 주인의 `purchasing`을 빼면 다음 `_apply`가 `replenishment_authorization_revoked`이고 `purchase.order`가 늘지 않습니다. 같은 파일
- [ ] 시험 2.4: `purchasing`이 없는 목표 주인은 결정 창을 열 수 없고(`approval.py:221`), `_decider`도 `decider_function_missing`입니다. 같은 파일
- [ ] 시험 2.5: R1의 기존 `test_replenishment.py`, `test_replenishment_approval.py`, `test_monitor.py`, `test_studio*.py`가 그대로 통과합니다.
- 예상: 2.1~2.4는 실패합니다(2.1은 `replenishment.py:311`에서 거절).

#### GREEN
- [ ] 작업 2.6: `replenishment.py:311`, `:317`을 `_require(..., ('purchasing', 'stock'), 'admit')`로, `:348`을 같은 기능의 재확인으로 바꿉니다. 파일: `custom_addons/agentic_smb_replenishment/models/replenishment.py` (3시간)
- [ ] 작업 2.7: `approval.py:116`, `:221`을 `_require(..., ('purchasing',), 'decide')`로 바꿉니다. 파일: `custom_addons/agentic_smb_replenishment/models/approval.py` (2시간)
- [ ] 작업 2.8: 승인 메뉴와 버튼의 `groups`를 `purchasing` 표시 그룹으로 바꾸고 화면 시험(`test_replenishment_approval.py:370-376`)을 고칩니다. (2시간)
- [ ] 작업 2.9: 시험 2.1이 Odoo 권한 때문에 실패하면 P2의 그룹 대응표를 고칩니다. (2시간)

#### REFACTOR
- [ ] 기능 목록을 상수 `GOAL_FUNCTIONS`, `DECIDE_FUNCTIONS`로 모읍니다.

#### 품질 게이트
- [ ] 새 시험과 기존 시험 통과: `agentic_smb_replenishment` 전체, 이어서 Windows Odoo 전체 회귀
- [ ] 재고 보충 전체 실행 점검(`docs/implementation/b2b-custom-package/stage8/e2e_replenishment.py`, 점검 34개)을 모델 대역으로 다시 통과
- [ ] ruff(F, E9) 오류 0건 / Clean Architecture: 화면 버튼은 서비스 함수만 부름
- [ ] 보안: 메뉴와 버튼 숨김과 별도로 서버 거절 시험(2.2, 2.4)이 있음

### 3단계: 인자 있는 읽기 도구와 읽기 전용 묶음

**목표**: 계약에 인자와 한도를 더하고, 읽기 전용 묶음 5개를 맡긴 사람의 권한으로 읽으며, 인자별로 사실을 고정합니다(D5~D7).
**상태**: 대기
**추정**: 24시간

#### RED
- [ ] 시험 3.1: 인자 양식은 날짜, 31일 이하 기간, N개 이하 참조 목록, 선택 값, 범위 있는 정수만 받고, 자유 문자열·항목 목록·검색 조건은 `pack_tool_invalid`입니다. `check_arguments`는 범위 밖, 빠진 값, 더한 키를 `read_arguments_invalid`로 거절합니다. `limits.max_rows`는 1~200입니다. 파일: `dev/smb_os/test_tool_pack_arguments.py`
- [ ] 시험 3.2: `"kind": "reads"` 묶음은 행동 도구와 평가기 없이 읽히고, 행동 도구가 있으면 거절됩니다. 같은 파일
- [ ] 시험 3.3: 자유 글 80자 자르기와 `data_text` 표시, 개인 정보 항목 제외, 인자 순서와 무관한 사실 키, run 한도 초과의 `read_limit_exceeded`를 확인합니다. 파일: `dev/smb_os/test_read_rules.py`
- [ ] 시험 3.4: 판매 읽기(`read_sale_orders`, 기간과 상태 인자)가 맡긴 사람이 읽을 수 있는 주문만 정해진 항목과 정렬로 돌려주고, 다른 회사의 주문은 없습니다. 파일: `custom_addons/agentic_smb/tests/test_pack_read_tools.py`
- [ ] 시험 3.5: 같은 인자의 두 번째 읽기는 원본을 바꾼 뒤에도 고정 값을 돌려주고, 근거 참조는 `read:<run>:<n>`이며, 읽을 때마다 도구, 인자 해시, 행 수, 바이트가 담긴 `pack.tool.read` 이벤트가 남습니다. 같은 파일
- [ ] 시험 3.6: `sale`이 없으면 판매 읽기 묶음이 꺼지고 호출이 `tool_pack_not_enabled`입니다. 읽기 묶음 5개가 `saas/config/tool_packs.json`에 있습니다. 파일: 같은 파일, `saas/tests/unit/application/test_tool_packs.py`
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 3.7: 계약에 `arguments`, `limits`, `kind`, `check_arguments`를 더합니다. 파일: `tool_pack_contract.py` (4시간)
- [ ] 작업 3.8: `read_rules.py`를 만듭니다. 파일: `custom_addons/agentic_smb/read_rules.py`(신규) (3시간)
- [ ] 작업 3.9: 읽기 묶음 5개(`sales.read`, `partners.read`, `stock.read`, `purchase.read`, `invoices.read`)를 선언하고 saas 목록에 더합니다. 파일: `custom_addons/agentic_smb/tool_packs/*.read.json`(신규 5개), `saas/config/tool_packs.json` (3시간)
- [ ] 작업 3.10: 처리기 서명 `(env, run, args)`를 더하고 기존 처리기는 어댑터로 감싼 뒤, 읽기 처리기 5묶음을 만듭니다. 파일: `custom_addons/agentic_smb/models/pack_handlers.py`, `models/read_handlers.py`(신규) (8시간)
- [ ] 작업 3.11: `_read_tool(tool_key, args, key)`가 인자별 고정, 한도, 이벤트를 적용하고 worker 경로가 `args`를 받습니다. 파일: `pack_runtime.py`, `custom_addons/agentic_smb/controllers/pack_runtime.py` (4시간)

#### REFACTOR
- [ ] 처리기들의 공통 부분(권한 환경, 정렬, 자르기, `scope_hash`)을 함수 1개로 모읍니다.

#### 품질 게이트
- [ ] 새 시험과 기존 시험 통과: `dev/smb_os` 전체, `test_pack_read_tools.py`, `test_pack_runtime.py`, `test_tool_packs.py`, `saas` 전체, 이어서 Windows Odoo 전체 회귀
- [ ] ruff(F, E9) 오류 0건, 순수 파일 coverage 90% 이상
- [ ] Clean Architecture: 계약과 `read_rules.py`가 Odoo를 import하지 않음 / saas 구조 시험(`saas/tests/unit/test_architecture.py`) 통과
- [ ] 보안: 읽기 처리기의 `sudo()` 0건(소스 검사), 권한 없는 사용자와 다른 회사의 거절 시험이 있음

### 4단계: 모델이 고르는 읽기(`smb-pack-2`)와 토큰 상한

**목표**: Agent 노드가 선택 읽기를 고르는 새 컴파일러를 더하고, worker가 인자 양식 있는 도구를 모델에 주며, 입력 상한을 토큰으로 바꿉니다(D8, D9, 3.3절).
**상태**: 대기
**추정**: 20시간

#### RED
- [ ] 시험 4.1: `estimate_tokens`가 `o200k_base` 값×1.1+메시지마다 8을 돌려주고, 인코딩이 없으면 UTF-8 바이트 수를 돌려줍니다. 파일: `dev/smb_os/test_token_estimate.py`
- [ ] 시험 4.2: `pack_tools.build`가 `arguments`로 `extra='forbid'` 양식을 만들고, Agent 단계가 선택 도구를 받으며, `ToolCallLimitMiddleware(run_limit=4)`가 5번째 호출을 막습니다. 입력이 `max_input_tokens`를 넘으면 예약 전에 `model_input_limit`입니다(기존 `test_an_oversized_model_input_is_refused_before_anything_is_reserved`를 토큰 기준으로 변경). 파일: `dev/smb_os/test_pack_worker.py`
- [ ] 시험 4.3: `smb-pack-2`가 `{'instruction', 'tools'}`를 받고, 켜진 읽기 묶음 밖의 도구, 필수 읽기와 겹치는 도구, 5개 이상의 도구는 `pack_node_config`입니다. 컴파일, 후보, 게시가 통과하고 `smb-pack-1` 자산이 그대로 유효합니다. 파일: `custom_addons/agentic_smb/tests/test_pack_compiler_v2.py`
- [ ] 시험 4.4: `smb-pack-2` run의 `_draft`는 필수 읽기만 요구하고, `_trace_ready`는 선택 읽기마다 `tool.end`를 요구하며, 선택 도구의 업무 기능도 run 만들기에서 검사합니다. 같은 파일
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 4.5: `token_estimate.py`를 만들고 `PackBudget`의 바이트 검사를 바꿉니다. 실험 기능의 `i3_worker.py`는 바꾸지 않습니다. 파일: `dev/smb_os/token_estimate.py`(신규), `dev/smb_os/pack_worker.py` (4시간)
- [ ] 작업 4.6: 인자 양식 도구 만들기, 선택 도구 전달, 도구 호출 수 제한을 더합니다. 파일: `dev/smb_os/pack_tools.py`, `pack_worker.py` (5시간)
- [ ] 작업 4.7: `smb-pack-2` 컴파일러와 profile `pack-luna-2`(입력 10,000, 출력 1,000, `tool_registry_version='tool-packs@2'`)를 만들고 `pack_builder.py`의 분기에 연결합니다. 파일: `custom_addons/agentic_smb/models/pack_compiler_v2.py`(신규), `pack_builder.py` (7시간)
- [ ] 작업 4.8: `_draft`와 `_trace_ready`에 `smb-pack-2` 분기를 더합니다. 파일: `pack_runtime.py` (2시간)

#### REFACTOR
- [ ] 두 컴파일러가 같은 노드 검사(`allows_node`)를 쓰게 하고 중복을 지웁니다.

#### 품질 게이트
- [ ] 새 시험과 기존 시험 통과: `dev/smb_os` 전체(영업 용어 감시 `test_pack_worker.py:361` 포함), `test_pack_compiler_v2.py`, `test_pack_publish.py`, `test_pack_runtime.py`, 이어서 Windows Odoo 전체 회귀
- [ ] `o200k_base`가 Docker 이미지와 오프라인 환경에서 읽히는지 확인하고 10절에 적음
- [ ] ruff(F, E9) 오류 0건 / Clean Architecture: worker가 묶음 이름과 업무 용어를 쓰지 않음
- [ ] 보안: 선택 도구 밖의 호출과 인자 범위 밖 호출의 거절 시험이 있음

### 5단계: 운영 대화(묻기와 맡기기)와 빠른 답 버튼

**목표**: 대표가 대화로 묻고 맡기며, 맡긴 일은 결정함의 제안 카드로 확정합니다. Live Chat 챗봇 방식의 버튼을 더합니다(D10~D12).
**상태**: 대기
**추정**: 34시간

#### RED
- [ ] 시험 5.1: 제안 상태표(`open` → `accepted` | `declined` | `expired`)와 종류별 인자 양식(`replenishment.goal`: 상품 참조, 목표 수량, 기한 / `pack.run`: 게시 버전 참조, 대상)을 검사합니다. 파일: `dev/smb_os/test_proposal_contract.py`
- [ ] 시험 5.2: 운영 대화의 hook이 `ops_chat` 요청만 만들고 모델을 부르지 않습니다. worker 답의 작성자는 Agent partner이고, 답에는 서버가 고정된 읽기 행으로 만든 근거 표가 함께 올라갑니다. 파일: `custom_addons/agentic_smb_workspace/tests/test_ops_chat.py`
- [ ] 시험 5.3: 맡기기 답은 `smb.agent.proposal`과 결정함 카드를 만들고, 확인 전에는 목표, 발주, run이 0건입니다. 대화를 쓴 사람이 확인하면 `smb.replenishment.task._new`가 그 사람의 권한으로 1번 실행되고, 같은 요청 키의 두 번째 확인은 첫 결과를 돌려줍니다. 파일: `custom_addons/agentic_smb/tests/test_agent_proposal.py`
- [ ] 시험 5.4: `purchasing`이 없는 사람, 자동 실행 계정, 다른 사업장 구성원의 확인과 만료된 제안의 확인이 거절됩니다. 같은 파일
- [ ] 시험 5.5: worker의 `ops_chat`이 쓴 사람의 기능에 맞는 읽기 도구만 모델에 주고, 차례와 대화의 상한(3.3절)에서 멈추며, 모의 모델로 '이번 주 덜 팔린 상품' 질문에 근거 참조가 있는 답을 만듭니다. 파일: `dev/smb_os/test_ops_chat_worker.py`
- [ ] 시험 5.6: `smb.chat.action`이 `_store_message_fields`로 버튼 자료를 보내고 설정이 꺼지면 보내지 않으며, 버튼의 서버 함수가 권한을 다시 검사합니다. `get_views`로 제안 카드의 버튼과 그룹을 확인합니다. 파일: `test_ops_chat.py`
- [ ] 시험 5.7: hoot 시험이 버튼 표시, 빠른 답(글과 선택 값이 함께 올라감), 서버 함수 버튼, 설정 끔을 desktop과 mobile에서 확인합니다. 파일: `custom_addons/agentic_smb_workspace/static/tests/chat_actions.test.js`, 실행 파일 `tests/test_chat_actions_js.py`
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 5.8: `proposal_contract.py`와 `smb.agent.proposal`(통제 기록, 결정함 원본 등록, 종류 처리기 등록표)을 만들고, 재고 보충 모듈과 코어가 종류 2개를 등록합니다. 파일: `custom_addons/agentic_smb/proposal_contract.py`(신규), `models/agent_proposal.py`(신규), `replenishment.py`, `security/ir.access.csv` (8시간)
- [ ] 작업 5.9: 요청 기록에 `ops_chat`을 더하고, hook이 대화 종류로 요청을 나누며, 답 적용 함수가 근거 표와 제안을 만듭니다. 파일: P4의 요청 기록 파일, P5의 workspace 대화 파일 (6시간)
- [ ] 작업 5.10: build worker에 `ops_chat` 처리(읽기 도구, 한도, 답 양식 `answer` | `proposal` | `needs_information` | `unsupported`)를 더합니다. 파일: `dev/smb_os/ops_chat_worker.py`(신규), P4의 build worker 파일 (6시간)
- [ ] 작업 5.11: `smb.chat.action`, `_store_message_fields` 상속, `Message` 모델 patch, `mail.Message` template 확장, `Message` 부품 patch를 만들고 `web.assets_backend`와 `web.assets_unit_tests`에 등록합니다. P5 제작 대화의 질문 선택지와 '사용 시작'(마법사 열기)에도 같은 버튼을 씁니다. 파일: `custom_addons/agentic_smb_workspace/models/chat_action.py`(신규), `static/src/chat/`(신규) (10시간)

#### REFACTOR
- [ ] 버튼 자료의 모양을 순수 함수 1개로 만들고 서버 시험과 hoot 시험이 같은 예시 자료를 씁니다.

#### 품질 게이트
- [ ] 새 시험과 기존 시험 통과: `dev/smb_os` 전체, `agentic_smb_workspace` 전체, `test_agent_proposal.py`, hoot desktop과 mobile, 이어서 Windows Odoo 전체 회귀
- [ ] ruff(F, E9) 오류 0건
- [ ] Clean Architecture: hook이 요청 기록만 만들고 모델과 HTTP를 부르지 않음(소스 검사) / 버튼은 서비스 함수만 부름
- [ ] 보안: 제안 확인의 거절 시험 4가지가 있음
- [ ] 실제 브라우저 확인: 대화 버튼과 제안 카드를 PC 폭과 375px 폭에서 확인합니다. Browser 창이 숨겨져 화면이 비면 web client RPC로 대신 확인하고 그 사실을 적습니다.

### 6단계: 외부 Agent 접속(MCP)

**목표**: `agentic_smb_mcp`가 사람의 API 키로 읽기와 제안 도구만 제공하고, 제안은 결정함을 거쳐서만 확정됩니다(D13~D15, E47).
**상태**: 대기
**추정**: 24시간

#### RED
- [ ] 시험 6.1: JSON-RPC 2.0 단일 요청만 받고 배치, `id` 없는 요청(알림 제외), 64KB 초과를 정해진 오류 번호로 거절하며, 지원 protocol 버전 목록으로 `initialize` 답을 만듭니다. 파일: `dev/smb_os/test_mcp_protocol.py`
- [ ] 시험 6.2: 연결 마법사가 본인의 `smb_mcp` 키를 만료와 함께 만들고 키를 1번만 보여 줍니다. 자동 실행 계정, 포털 사용자, 90일 초과 만료는 거절되고, 대표가 끊은 연결의 키는 다음 요청부터 거절됩니다. 파일: `custom_addons/agentic_smb_mcp/tests/test_mcp_models.py`
- [ ] 시험 6.3: `tools/list`는 키 주인의 기능에 맞는 읽기 도구(인자 양식 포함)와 `propose_replenishment_goal`, `propose_workflow_run`만 보여 줍니다. 전송 도구와 `apply`는 없고, 이름으로 호출해도 `-32602`입니다. 파일: `custom_addons/agentic_smb_mcp/tests/test_mcp_http.py`
- [ ] 시험 6.4: 읽기는 키 주인의 권한으로 세션에 고정되고, 호출마다 `mcp.tool.called` 이벤트(도구, 인자 해시, 결과 바이트, 근거 참조, client 참조)가 남습니다. 제안은 결정함 카드가 되고 확인 전 문서는 0건이며, MCP에는 확인 도구가 없습니다. 같은 파일
- [ ] 시험 6.5: bearer 없는 브라우저 세션, `smb_control` 키, 만료된 키, 다른 사용자의 `Mcp-Session-Id`, `smb_mcp` 키의 `/json/2`와 XML-RPC 로그인, 분당 31번째와 하루 1,001번째 호출, 세션의 31번째 읽기가 거절됩니다. 같은 파일
- 예상: 모두 실패합니다.

#### GREEN
- [ ] 작업 6.6: 모듈 뼈대(의존은 `agentic_smb`만, 보안 행, 메뉴 '관리 > 외부 Agent 연결')를 만들고 Docker 허용 목록에 더합니다. 파일: `custom_addons/agentic_smb_mcp/`(신규), `dev/smb_os/docker/run_tests.py` (3시간)
- [ ] 작업 6.7: `mcp_protocol.py`를 만듭니다. 파일: `custom_addons/agentic_smb_mcp/mcp_protocol.py`(신규) (3시간)
- [ ] 작업 6.8: `smb.mcp.client`, `smb.mcp.session`, 기간별 집계 행, 연결 마법사를 만들고 키는 `res.users.apikeys._generate('smb_mcp', ...)`로 만듭니다. 파일: `custom_addons/agentic_smb_mcp/models/`(신규) (8시간)
- [ ] 작업 6.9: `/smb/mcp/v1`를 만들어 읽기는 3단계 처리기를, 제안은 `smb.agent.proposal._new`를 부릅니다. 파일: `custom_addons/agentic_smb_mcp/controllers/mcp.py`(신규) (8시간)

#### REFACTOR
- [ ] 세션의 사실 고정이 run과 같은 순수 함수(`read_rules.py`)를 쓰게 모읍니다.

#### 품질 게이트
- [ ] 새 시험과 기존 시험 통과: `agentic_smb_mcp` 전체, `dev/smb_os` 전체, 이어서 Windows와 Docker Odoo 전체 회귀(새 모듈 포함)
- [ ] ruff(F, E9) 오류 0건 / Clean Architecture: controller가 서비스 함수만 부름(소스 검사)
- [ ] 보안: 키, 범위, 세션, 한도, 숨긴 도구의 거절 시험이 있고 결과에 전화, 이메일, 주소가 없음
- [ ] 실제 브라우저 확인: 연결 마법사와 연결 목록을 PC 폭과 375px 폭에서 확인합니다.

### 7단계: 템플릿 갱신, 전체 회귀, 실제 모델과 외부 클라이언트 확인

**목표**: 화면과 표 변경을 템플릿에 반영하고, 전체 회귀와 e2e를 다시 통과시키며, 실제 모델과 외부 MCP 클라이언트로 확인합니다.
**상태**: 로컬 확인 완료
**추정**: 16시간

#### RED
- [ ] 시험 7.1: 실제 모델 e2e script가 호출 27번, 40,500 micro USD를 넘기 전에 멈추는지 모델 대역으로 확인합니다. 파일: `docs/implementation/b2b-custom-package/stage-p7/e2e_agent_capabilities.py`(신규)
- 예상: 실패합니다(script 없음).

#### GREEN
- [ ] 작업 7.2: 임시 control DB를 만들고 `saas.infrastructure.cli --control-database <임시 DB> upgrade-cell --module base`로 템플릿 4개를 갱신합니다(약 13~20분). `agentic_smb_mcp`는 U5 전이므로 설치하지 않습니다. (3시간)
- [ ] 작업 7.3: Windows 회귀(`.\dev\smb_os\Start-Local.ps1 -Mode test -Modules '<P6 시점 목록>,agentic_smb_mcp' -HttpPort 8070`), Docker 회귀(`docker compose -f dev/smb_os/docker/compose.yaml run --rm --env "SMB_TEST_MODULES=<같은 목록>" test`), `dev/smb_os`, `saas` 시험을 실행합니다. (4시간)
- [x] 작업 7.4: 2026-11-23 최종 로컬 작업본에서 재고 보충 38개 점검과 P5 workflow 전체 실행을 통과했습니다. 재고 보충 4건의 모델·도구 trace를 발주·입고·종료 기록과 대조했고, workflow는 실제 모델 제작부터 132,000원 초안과 질문의 재개까지 확인했습니다. [보완 뒤 검증 기록](PLAN_reinforce-index.md#2026-11-23-보완-뒤-로컬-검증)
- [x] 작업 7.5. 사용자 승인 뒤 실제 모델로 운영 대화 조회 3건, 업무 제안 2건, `smb-pack-2` POS 마감 3건을 확인했습니다. POS는 평가 후보 1건과 로컬 게시본 2건입니다. 실패와 복구를 포함해 모델을 20회 호출했고 2,636마이크로달러를 기록했습니다. [반복 실행 결과](../implementation/b2b-custom-package/stage-p7/result-e2e-agent-capabilities.json)
- [x] 작업 7.6: 사용자 승인 뒤 가상 계정으로 공식 MCP Inspector를 연결했습니다. `initialize`, `tools/list`, 재고 읽기 1회, 제안 1회를 실행했습니다. 결정함에서 제안을 확인하고 임시 키를 철회했습니다.

#### REFACTOR
- [ ] 측정한 호출 수, 비용, 대기 시간을 10절에 적고, 3.3절과 D14의 값을 바꿀지 판단해 적습니다.

#### 품질 게이트
- [ ] Windows와 Docker Odoo 전체가 `0 failed, 0 error(s)`이고 기준 수 이상입니다(로그의 요약 줄이나 `.local/smb-os/test-<시각>.summary.json`으로 판단).
- [ ] `dev/smb_os`, `saas` 전체 통과, ruff(F, E9) 오류 0건
- [ ] 템플릿 4개 갱신, 재고 보충 점검 34개와 P5 e2e 통과
- [ ] 실제 모델 e2e가 상한 안에서 끝남(또는 사용자가 실행하지 않기로 한 사실을 적음), 외부 클라이언트 확인 결과를 11절에 적음

## 7. 위험 평가

| 위험 | 확률 | 영향 | 대응 |
|---|---|---|---|
| 고객 글에 섞인 지시(설계 8절). 거래처 이름, 메모, 상품 이름, 대화 글이 모델에 들어가고, 선택 읽기에서는 지시가 읽기 선택과 답 글을 바꿀 수 있습니다. | 중 | 높음 | 모델은 제안만 하고 사람이 카드에서 확정합니다(D11). 자유 글은 자르고 자료로 표시하며(D6), 읽기 결과는 도구나 인자를 더할 수 없고, 한도가 있습니다. 답의 숫자는 서버가 만든 근거 표로 보여 줍니다. 문제가 생기면 해당 기능의 Agent 제안을 끄고 사람이 직접 고르는 화면으로 씁니다. |
| 시험 사용자에게 표시 그룹이 없어 기존 시험 다수가 실패합니다(사용자 생성 시험 파일 55개). | 높음 | 중 | 1단계 REFACTOR의 `grant_functions`와 관리자 기본 구성원으로 한 번에 고치고 전체 회귀를 실행합니다. |
| 맡긴 사람 권한의 읽기가 지금 되는 읽기를 막습니다(q7 5.3절). | 중 | 중 | 새 읽기 묶음에만 적용하고 기존 정산·POS 처리기는 바꾸지 않습니다. |
| 같은 회사의 사업장 2개가 서로의 문서를 봅니다. | 낮음 | 중 | 사실로 기록하고, 사업장 2개 이상인 고객이 생기면 창고 기준 제한을 더합니다. |
| 토큰 추정이 작아 정산 초과로 실패하거나 인코딩 파일을 받지 못합니다. | 중 | 중 | 1.1배 여유, 바이트 기준 대체(D9), 4단계의 Docker·오프라인 확인. |
| 운영 대화가 제작 한도를 빨리 씁니다. | 중 | 중 | 차례와 대화 상한(3.3절), 요청 전 남은 한도 보여 주기(P4). |
| `mail` 화면 코드 변경으로 버튼이 깨집니다(Owl `3.0.0-alpha.50`, 설계 8절). | 중 | 중 | patch 1개와 hoot 시험, 설정을 끄면 1차 화면(D12). |
| 외부 MCP 클라이언트가 이 endpoint, bearer 키, protocol 버전을 받지 않습니다(설계 11절). | 중 | 중 | 7단계에서 확인하고, 받지 않으면 controller의 응답 모양만 고칩니다. |
| 외부 Agent가 개인 정보를 가져갑니다. | 중 | 높음 | 전화·이메일·주소를 기본으로 내보내지 않고(D6), 모든 호출을 기록하며, 대표가 연결을 끊습니다(D15). |
| R7·R8의 Odoo 그룹으로 발주 확정이나 입고가 되지 않습니다. | 중 | 중 | 시험 2.1이 먼저 드러내고 P2의 그룹 대응표를 고칩니다. |
| 대표의 결정 피로(설계 8절). | 중 | 중 | 제안 카드는 맡긴 사람에게만 보내고, 같은 내용의 열린 제안이 있으면 새로 만들지 않습니다. |
| 업그레이드 시간 증가(설계 8절). | 중 | 낮음 | 화면과 표 변경을 7단계의 템플릿 갱신 1번으로 묶습니다. |

## 8. 롤백 전략

단계마다 커밋을 따로 만들어 그 단계만 되돌릴 수 있게 합니다. 템플릿은 `upgrade-cell`이 만드는 백업으로 복원합니다.

- **1단계 실패 시**: `function_scope_rules.py`, `_require`, 3곳의 검사, `requested_by_id`, 묶음 파일의 `function`, 시험 도구 변경을 되돌립니다. `requested_by_id` 열은 기존 코드가 읽지 않으므로 DB에 남아도 됩니다.
- **2단계 실패 시**: `replenishment.py`, `approval.py`, 승인 화면 XML을 되돌리면 그룹 검사로 복구됩니다. R1의 그룹은 그대로이므로 사용자 자료를 되돌릴 일이 없습니다.
- **3단계 실패 시**: 계약 변경, `read_rules.py`, 읽기 묶음 5개, `read_handlers.py`, `_read_tool` 변경, `saas/config/tool_packs.json`의 5줄을 되돌립니다. 묶음 파일을 지우면 읽기 묶음이 꺼집니다.
- **4단계 실패 시**: `pack_compiler_v2.py`, `pack_builder.py`의 분기, worker 변경을 되돌리고, `smb-pack-2` 시험 자산의 예약을 끕니다. `smb-pack-1` 자산은 그대로입니다.
- **5단계 실패 시**: 버튼만 문제이면 설정 `agentic_smb_workspace.chat_actions`를 끕니다. 전체를 되돌릴 때는 열린 제안을 `declined`로 닫고 `smb.agent.proposal`, `ops_chat`, 버튼 파일을 되돌린 뒤 모듈을 갱신합니다.
- **6단계 실패 시**: 만든 `smb_mcp` 키를 지우고 `agentic_smb_mcp`를 설치 해제합니다. 다른 모듈은 이 모듈에 의존하지 않습니다(설계 4.2절).
- **7단계 실패 시**: 템플릿을 백업으로 복원하고, 원인 단계의 커밋을 되돌린 뒤 다시 갱신합니다.

## 9. 진행 현황

- 1단계(맡긴 사람과 업무 기능 검사): 대표 업무 로컬 검증 완료
- 2단계(역할 2단계): 목표 생성과 발주 확정 로컬 검증 완료
- 3단계(인자 있는 읽기): 도구 다섯 가지 등록, 재고 읽기 경로 로컬 검증 완료
- 4단계(모델이 고르는 읽기와 토큰 상한): 실제 모델의 선택 읽기 로컬 검증 완료
- 5단계(운영 대화와 버튼): 실제 재고 답변, 제안 카드, PC·휴대폰의 업무 확정을 로컬에서 확인했습니다.
- 6단계(MCP): 로컬 가상 클라이언트로 읽기, 제안, 키 철회를 확인했습니다.
- 7단계(템플릿, 회귀, 실제 확인): 로컬 템플릿 5개와 대표 시나리오를 확인했습니다. 실제 외부 MCP 클라이언트가 만든 제안을 가상 계정의 결정함에서 확인했습니다.

전체 7/7단계 로컬 검증 완료

## 10. 메모와 배운 점

- 도구 실행 전과 승인 직전에 맡긴 사람과 결정자의 현재 역할을 확인합니다. 권한을 회수한 계정은 앞서 고정한 읽기 결과도 다시 받을 수 없습니다. 도구 팩 읽기와 일정, 업무 흐름 검사 29건과 POS 검사 17건을 로컬에서 확인했습니다.
- 구매·재고 역할을 가진 가상 직원이 자신의 기존 재고 보충 환경에서 목표를 만들고, 결정 창으로 발주를 확정했습니다. 관련 회귀에서 기존 가상 POS 관리자의 사업장 역할이 누락된 부분은 실제 역할 할당 방식으로 고쳤습니다.
- `smb-pack-2`의 실제 POS 실행 `81e85a2c-3f8b-4f34-b483-1aea9f2cfe4f`에서 모델이 `read_stock_levels`를 호출해 생수 재고와 가용 수량 8개를 읽었습니다. 이어 POS 자료의 금액 차이를 초안으로 남겼습니다. Odoo 수신 이벤트 43개, 모델 호출 2회(248 마이크로달러), 전체 점검 30개를 확인했습니다. 첫 실행에서는 가상 상품에 상품 코드가 빠져 재고가 빈 목록으로 나왔습니다. 가상 자료에 코드와 Odoo의 현재 단위 항목을 연결한 뒤 다시 실행했습니다.
- Windows에서 `tiktoken` 0.14.0으로 `o200k_base`를 읽었습니다. 오래된 `smb-pack-1`의 입력 제한과 자산 모양을 유지했고 같은 실행에서 기존 초안 경로도 확인했습니다.
- 가상 운영 대화에서 실제 모델이 상품 코드를 기준으로 가용 재고 8개를 읽어 답했습니다. Odoo 수신 이벤트 14개를 확인했습니다. 다음 요청에서 제안 `e8229979-cbf9-409c-bf99-094f51b14c7c`를 만들었고, 휴대폰에서 확인 버튼을 눌러 목표가 한 번만 생기는 것을 검증했습니다. `.local/smb-os/p6-release-20261121/p7-proposal-browser2.log`와 `p7-proposal-proof2.log`에 화면과 Odoo 확인 결과가 있습니다.
- 로컬 MCP 세션 `0847c847-0dae-44f2-be2c-9a30b9ac4c67`에서 승인된 도구 7개를 확인했습니다. 재고 8개를 읽고 제안 하나를 저장한 뒤 같은 요청을 재실행했습니다. 잘못된 키·세션·Origin, 발주 직접 실행, 철회한 키를 각각 거절했습니다. 같은 폴더의 `p7-mcp-http.json`에 결과가 있습니다.
- 제작 대화의 ‘하루 합계’ 버튼을 375px에서 눌러 답을 보냈습니다. 실제 모델이 이어서 만든 업무를 시험한 뒤 같은 폭에서 ‘사용 시작’ 버튼으로 마법사를 열었습니다. PC에서 이 업무를 사용 시작하고 즉시 실행했습니다.
- 기존 백업을 확보한 로컬 템플릿 5개를 다시 갱신했습니다. 각각에서 대화 버튼의 새 저장 항목과 금액 규칙 화면 구성이 적용됐음을 조회했습니다.
- Windows와 Linux Docker의 Odoo 회귀는 각각 1,083개, `dev/smb_os` 점검은 660개, SaaS 단위 점검은 1,265개가 통과했습니다. SaaS 통합 실행 1,449개에서는 준비 단계 등록을 문자열로 확인하는 시험 한 건이 실패해 등록 형식을 맞췄습니다. 이후 단위 시험 전체를 다시 통과했습니다. 기본 실행에서 건너뛴 Odoo 통합 항목은 12개입니다.
- 외부 클라이언트가 만든 제안은 Odoo에 저장됐지만 처음에는 결정 알림이 저장되지 않았습니다. 알림에 빠진 Agent 제안과 질문 유형, 각 받는 사람 유형을 추가했습니다. 같은 제안으로 알림 작업을 다시 실행하자 결정함에 카드가 나타났습니다. 관련 Odoo 회귀 9개가 통과했고 로컬 템플릿 5개에 변경을 반영했습니다.
- 2026-11-22 운영 대화에서 생수 8개와 라면 9개를 각각 조회하고 함께 조회했습니다. 재고 보충과 게시된 업무의 실행 제안이 가상 대표의 결정함에 승인 대기로 저장됐습니다. 실행 제안의 업무 대상이 문자열로 들어와 거절된 사례를 확인해 응답을 구조화된 객체로 바꿨습니다. 이전 응답 형식도 검증했습니다.
- 실제 POS 마감 세 건에서 공급자 자료 11,800원, Odoo 매출 9,800원, 차이 2,000원을 확인했습니다. 두 건은 생수 가용 재고 8개도 조회했습니다. 게시본 한 건에서는 모델이 요청한 선택 조회를 건너뛰었고, 정산 자료로 작성한 초안은 Odoo 검증을 통과했습니다. 남은 호출이 한 번일 때 답변을 받을 수 없는 질문을 선택해 실패하던 부분을 고쳤습니다.
- SaaS·Odoo 통합 검사 12개를 켜서 실행했습니다. 10개가 먼저 통과했습니다. 나머지 2개는 현재 도구 묶음과 재고 보충 서비스 계정 선언을 읽도록 시험 기준을 고쳐 재실행했고 모두 통과했습니다. `.local/smb-os/p7-final-verification-20261122/saas-odoo.log`와 `saas-odoo-recovery.log`에 결과를 남겼습니다.

## 11. 외부 MCP 확인 결과와 미확인 항목

공식 MCP Inspector 2.13.0이 가상 계정의 Bearer 키로 Windows 로컬 Odoo에 접속했습니다. Streamable HTTP에서 `2025-11-25`를 협상했고, 도구 7개를 표시했습니다. 생수의 가용 재고 8개를 조회한 뒤 목표 수량 14개를 제안했습니다. 결정함 카드에서 같은 제안의 원본을 열었고 발주서와 보충 목표는 추가되지 않았습니다. 모델 호출은 0회였습니다. Odoo 이벤트 4개를 대조했고, 임시 키 철회 뒤 같은 클라이언트의 재접속은 HTTP 401로 거절됐습니다. [외부 MCP 실행 기록](../implementation/b2b-custom-package/stage-p7/result-external-mcp.json)

- `o200k_base` 인코딩 파일을 처음 쓸 때 내려받는지, `gpt-6-luna`의 실제 토큰 수와 추정의 차이.
- `sale`, `purchase`, `stock`, `account`의 기록 규칙이 업무 기능 그룹별로 어떤 문서를 보여 주는지(q7 5.4절). 3단계에서 확인합니다.
- Live Chat 챗봇 방식의 버튼 부품이 `web.assets_backend`에서 Owl 3 alpha와 함께 동작하는지. 챗봇 template은 방문자용 묶음에 있어 백엔드에서 실행한 적이 없습니다(q4 3.5절).
- 2026-11-23에 Windows의 Edge에서 빠른 답 버튼의 데스크톱·모바일 HOOT를 통과했습니다. 시험 근거는 [후속 로컬 검증](PLAN_reinforce-index.md#ee1ac750-후속-로컬-검증)에 있습니다.
- 예약 run의 맡긴 사람을 예약을 켠 사람으로 두는 규칙이 운영에 맞는지. 이 계획은 켠 사람이 퇴사하면 run을 거절합니다(시험 1.6).
- 설계 6절의 기간과 이 문서의 단계별 시간은 측정 값이 아닙니다.

## 12. 설계 문서와 다른 점

- **업무 기능 키의 예시.** 5.11절 7번은 키의 예로 `sales`, `inventory`를 적었지만, 5.3절의 근거인 q8 4.1절의 키는 `sales_order`, `stock`입니다. 이 계획은 5.3절(q8)의 키를 쓰며, 5.11절 7번의 예를 '`sales_order`, `purchasing`, `stock`, `accounting`'으로 고칠 것을 제안합니다.
- **MCP 제안 도구.** 5.12절은 초안 도구를 `propose_*`로 보여 준다고 적었습니다. 그런데 외부 전송 승인 기록과 초안은 run이 필수라(`pack_effect.py:60-61`, `pack_runtime.py:387`) run 없는 MCP 세션의 초안을 승인 경로에 넣을 수 없습니다. 이 계획은 안전한 쪽으로 제안 종류 2개만 만들고 둘 다 결정함을 거칩니다. 5.12절에 이 제한을 적을 것을 제안합니다.
- **`smb-pack-2`의 schema 번호.** q7 4.3절은 schema 7을 적었지만 5.6절은 schema 7을 `smb-flow-1`에 배정했습니다. 이 계획은 8을 씁니다. 설계 본문은 번호를 적지 않았으므로 고칠 필요가 없습니다.
- **운영 대화의 용도.** 5.13절 2번의 용도 목록에 운영 대화가 없습니다. 이 계획은 `ops_chat`을 더해 `build` workload와 제작 토큰으로 처리합니다(D10). 10절 U11에 '운영 대화를 포함 제작 한도에 넣을지'를 더할 것을 제안합니다.
- **workflow 읽기 단계의 인자 있는 읽기.** 5.6절 표는 workflow 읽기 단계의 새 작업에 '인자 있는 읽기(5.11절)'를 적었지만, 6절은 5.11절 4~6번을 P7에 배정했습니다. 이 계획은 P5의 처리기가 있으면 다시 쓰고 없으면 3단계에서 만듭니다. 두 절 가운데 한 곳에 담당 계획을 적을 것을 제안합니다.
- **역할 2단계의 범위.** 5.3절 5번은 `replenishment.py:317`, `approval.py:116` 같은 검사만 예로 들었습니다. 코드를 읽어 보니 같은 경로의 `role(self.env, 'manager')`(`replenishment.py:311`), 결정 창 버튼(`approval.py:221`), 효과마다의 재확인(`replenishment.py:348`)도 바꿔야 구매 담당 직원이 일을 맡을 수 있습니다. 또한 입고가 주인 권한으로 실행되므로(`replenishment.py:601`) 목표 주인은 `stock`도 가져야 합니다. 이 계획은 D4대로 하고 감시, Studio, 공급 조건 설정의 관리 그룹은 바꾸지 않습니다.
