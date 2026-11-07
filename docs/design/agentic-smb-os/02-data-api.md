# 데이터 모델·API·트랜잭션 상세 설계

작성일: 2026년 11월 6일  
상태: 개발 인계용 전체 설계 계약 v0.2. 실제 구현·검증 범위는 아래 후속 구현 기록과 구분합니다.  
범위: 고객별 Odoo DB, 제품 Agent 실행 저장소, Connector 인입, 지식·검색·근거, 제작·교정·산출물, 업무 도구와 Factory에 전달할 증거의 경계입니다.

후속 구현 안내: 위 상태는 v0.2 설계 작성 시점입니다. 이후 I0의 매장·진단, I1의 합성 POS, I2의 배치·Goal·Operation·대사와 I3의 SDK 실행·모델 사용량·수신 trace·예산 경로를 구현했습니다. I4에서는 원문·본문 revision·검수·색인·검색 영수증, 제작 revision·컴파일·불변 합성 게시 자산을 연결했습니다. 자료·제작의 화면 행동은 Odoo 표준 모델 서비스, SDK 검색/인용/대기는 전용 HTTP 경로를 사용합니다. 현재 계약은 [I4 기록](../../implementation/agentic-smb-os/05-knowledge-builder.md)을 따릅니다. 아래 전체 모델/API의 구현·인수를 뜻하지 않습니다.

## 1. 설계 기준과 현재 소스의 경계

### 1.1 현재 소스에서 확인한 계약

조사 기준은 Odoo Community 20.0 선언, 커밋 f6229ff5157fc3d417d3b326e1abe0dea1bf93a1입니다. 지원 버전·운영 환경을 확정한 뒤 동일 검사를 다시 적용해야 합니다.

| 영역 | 기존 소스에서 확인한 사실 | 이 설계에서 추가할 것 |
|---|---|---|
| 업무 모델 | 판매·구매·POS·입고·재고 모델과 ORM이 있습니다. | 목표·위임·외부 행동·Connector 대응 관계를 확장 모듈에 추가합니다. |
| 접근 제어 | 이 소스의 접근 제어 모델은 ir.access입니다. 그룹 권한은 OR, 적용 제한은 AND로 합성합니다. | 고객 내부 점포 제한과 도구별 위임 검사를 추가합니다. 이전 버전의 ir.rule 예제를 그대로 적용하지 않습니다. |
| 회사 일치 | ORM의 _check_company_auto와 _check_company가 관련 회사의 일치를 검사할 수 있습니다. | 새 모델의 회사 관계에 적용하고, 창고·점포 제한을 별도로 검사합니다. |
| 화면 호출 | /web/dataset/call_kw는 로그인 사용자로 모델 메서드를 호출합니다. | Owl 화면은 승인된 제품 서비스를 사용합니다. 화면의 readonly 표시는 서버 권한을 대신하지 않습니다. |
| 외부 RPC | /json/2/<model>/<method>는 bearer 인증으로 공개 모델 메서드를 호출합니다. | 제품 worker에는 범용 모델 호출 대신 아래 업무 API를 제공합니다. |
| bearer 인증 | 유효 API 키를 검사하지만 특정 대화형 조건의 세션 대체 경로도 있습니다. rpc 범위는 세분된 제품 권한이 아닙니다. | worker 경로는 Authorization을 필수로 요구하고 세션 대체를 허용하지 않습니다. 고객·역할·도구 범위도 별도로 검사합니다. |
| HTTP 트랜잭션 | 정해진 DB 동시성 오류를 롤백한 뒤 요청 함수를 다시 호출할 수 있습니다. | 재시도되는 요청 안에서 외부 발주·발송을 직접 실행하지 않습니다. |
| 커밋 후 콜백 | 커밋 후 콜백과 롤백 시 콜백 제거가 있습니다. | 콜백은 전달을 깨우는 용도로만 사용합니다. 전달 원본은 영속 outbox 행입니다. |
| 예약 작업 | ir.cron은 작업 획득 잠금·진척 기록·실패 처리를 제공합니다. | 제품 목표의 lease와 외부 효과 대사는 별도 업무 계약으로 구현합니다. |
| 제약·금액 | models.Constraint/Index/UniqueIndex와 res.currency 반올림·비교 기능이 있습니다. | 통화·수량 계약과 원천 금액의 정확한 대응을 명시합니다. |

본문의 /smb/v1 경로와 smb.* 모델은 모두 신규 제안입니다. 기존 Odoo API로 오인하거나 현재 호출 가능한 기능으로 소개하지 않습니다. 아래 JSON·SQL·ERD도 설계 예시이며 설치·마이그레이션 코드가 아닙니다.

### 1.2 저장소별 책임

| 저장 위치 | 원본으로 책임질 데이터 | 저장하지 않거나 권한을 주지 않을 것 |
|---|---|---|
| 고객별 Odoo DB | Goal, Operation, 위임·금액 예약, 매장, 원장 문서, 투영 영수증, Odoo outbox | 다른 고객 데이터, 모델 비공개 사고과정 |
| 고객별 runtime DB | 실행 checkpoint, thread/run 연결, 재개 위치·worker 내부 상태 | 독립 재고 원장, 외부 효과의 최종 확정, Odoo 임의 직접 쓰기 |
| Connector 수신 저장소 | 제공자 원문 수신 영수증, 전달·재시도 상태 | Odoo 문서 생성 완료를 추정한 표시 |
| 고객별 raw·trace 저장소 | 암호화 원문, 허용된 모델 입력·응답·도구 근거와 접근 이력 | 접근 통제 없는 공개 파일, 비밀값의 무조건 로그 전송 |
| Factory 로컬 저장소 | 비식별 사건·재현 자료 참조, 개발 작업·검사·PR 근거 | 고객 원장 수정 권한, 고객 결제·발주 인증정보 |

초기 고객사별 Odoo DB 분리를 채택합니다. 고객 내부에는 여러 회사·점포·창고가 있을 수 있습니다. runtime DB도 고객별로 분리하고 고객 선택은 서버의 연결 설정에서 결정합니다. 고객 DB 선택을 요청 body, query, 임의 헤더의 tenant_id로 바꾸지 않습니다. 고객·호스트·서비스 계정·DB의 대응은 운영 제어 영역에서 관리하며 제품 Agent에게 수정 권한을 주지 않습니다.

Odoo DB와 runtime DB, 수신 저장소 사이에는 분산 트랜잭션을 가정하지 않습니다. 업무 원본은 Odoo Goal·Operation이고 실행 재개 원본은 runtime checkpoint입니다. 서로 불일치하면 Odoo의 실제 업무 상태를 다시 읽어 checkpoint를 조정하며, checkpoint의 성공 표식으로 원장을 덮어쓰지 않습니다.

v0.2는 보존한 STORM 본문의 기능·UX·API·후속 실험을 대조해 지식과 제작의 정상 저장 경로를 추가합니다. STORM의 27개 API나 내부 서비스 구조를 복제하지 않습니다. 원연구의 과거 호출·화면 관찰과 추정은 [API·아키텍처 분석](../../research/storm-20261106/analysis-api-architecture.md), [실험 분석](../../research/storm-20261106/analysis-experiments.md), [제품·UX 분석](../../research/storm-20261106/analysis-platform-ux.md)에 구분돼 있습니다. 아래 모델은 그 대조를 반영한 우리 제품의 제안 계약입니다.

## 2. 공통 데이터 형식

### 2.1 식별자와 서버 주입

- 외부 API는 서버가 생성한 불투명 UUID 형식의 public_id를 씁니다. Odoo 내부 정수 id와 외부 제공자의 거래 ID는 별도 필드입니다.
- tenant_id, actor_id, service_principal_id, 실제 Odoo 회사·사용자와 lease 소유자는 인증 문맥에서 주입합니다. 클라이언트는 허용된 store_id 같은 자원 참조만 제안할 수 있습니다.
- body에 금지된 신원·상태·원장 ID 필드가 있으면 무시하지 않고 422로 거절합니다. 숨겨진 필드를 다른 경로로 바꾸는 오류를 빨리 발견하기 위한 계약입니다.
- request_id는 서버 생성 요청 추적 ID입니다. 클라이언트의 client_request_id는 비신뢰 상관관계 값으로 별도 보존합니다.
- 외부 원천 키는 connection_id + object_type + external_id입니다. 제공자의 거래 ID가 다른 연결·다른 고객에서도 고유하다고 가정하지 않습니다.

### 2.2 금액·수량·시간

| 항목 | 전송 형식 | 검증·저장 규칙 |
|---|---|---|
| 금액 | {"currency":"KRW","amount_minor":"12000"} | 최소 통화 단위의 10진 정수 문자열입니다. IEEE 부동소수점 JSON 숫자로 받지 않습니다. |
| 통화 정밀도 | 통화 코드 + 서버 통화 정의 버전 | KRW라고 요청이 반올림 자릿수를 지정하지 않습니다. res.currency 설정·제공자 규칙을 대조합니다. |
| 환불·취소 | 원결제 참조 + 양수 취소 금액 | 취소액을 음수 결제와 혼합하지 않습니다. 순액은 정의된 사실에서 계산합니다. |
| 수수료·차액 | 부호 있는 최소 단위 문자열 | 부호가 허용된 필드만 받습니다. -0, 앞자리 0 등은 표준 문자열로 정규화합니다. |
| 수량 | {"quantity":"4.250","uom_ref":"uom-opaque-id"} | Decimal로 파싱하고 품목·단위의 허용 정밀도와 환산 비율을 검사합니다. |
| 시각 | 2026-11-06T08:00:00Z | UTC ISO 8601로 전송합니다. Odoo Datetime 저장 변환은 ORM 경계에서 수행합니다. |
| 영업일 | 2026-11-06 | 매장의 Asia/Seoul 등 시간대·마감 규칙으로 계산한 별도 Date입니다. |
| 원천 시각 | occurred_at, source_updated_at, received_at | 발생·원천 수정·우리 수신을 구별합니다. 수신 순서로 원천 상태 순서를 추정하지 않습니다. |
| 미제공 값 | null + missing_reason | 제공 안 됨·권한 없음·아직 미확인을 0원·재고 0으로 바꾸지 않습니다. |

API의 amount_minor는 DB에서 정확한 정수 또는 NUMERIC으로 저장합니다. 확장 필드의 Odoo 타입은 BigInt 지원·범위를 설치본에서 확인한 뒤 선택하며, 이 설계의 정밀 금액을 제한된 정수 필드나 float에 억지로 넣지 않습니다. 외부 사실의 금액은 별도 정확값으로 보존하고 Odoo Monetary 문서 반영은 해당 통화의 round/compare_amounts와 회계 계산 규칙을 거칩니다. 반영 전후 최소 단위 값이 다르면 정해진 반올림 차이인지 확인하고, 설명되지 않은 차이를 자동으로 없애지 않습니다.

초기 금액 저장 한도와 payload 한도는 운영 데이터로 확정할 게이트입니다. 구현 전에는 양·음수 범위, 자리수, 목록 길이와 첨부 크기를 명시적으로 제한해야 합니다. 제공자 금액의 소수 원문·통화 환산이 필요하면 source_amount_text, source_currency와 환율·시각·규칙 버전을 함께 남깁니다.

### 2.3 수정 버전과 변경 이력

수정 가능한 업무 객체는 revision을 가집니다. 1부터 시작해 업무 의미가 바뀌는 허용된 변경마다 원자적으로 증가합니다. Goal.revision, Delegation.revision, Operation.revision은 다른 값입니다. lease heartbeat·trace 수신 메타데이터는 Goal의 업무 revision을 올리지 않으며 각각의 epoch·영수증으로 제어합니다. write_date만으로 동시에 변경했는지 판정하지 않습니다.

게시 AgentVersion, 원천 사실·원문, 평가·적용 영수증은 불변을 기본으로 합니다. 정정은 새 버전이나 보정 사실을 추가해 원본과 연결합니다. 만료·철회·연결 해제도 과거 원본을 삭제하지 않습니다. 보존 기한 삭제와 회계·감사 의무가 충돌하는 경우 보존 대상·법적 근거·익명화 범위를 운영 정책에서 확정합니다.

## 3. 논리 ERD와 필드 정의

다음은 신규 모델의 논리 설계입니다. 선은 관계의 의미이며 서로 다른 저장소 사이의 DB 외래키를 뜻하지 않습니다.

~~~mermaid
erDiagram
    STORE ||--o{ GOAL : has
    AGENT_DEFINITION ||--o{ AGENT_VERSION : versions
    AGENT_VERSION ||--o{ DEPLOYMENT_SNAPSHOT : binds
    DEPLOYMENT_SNAPSHOT ||--o{ GOAL : pins
    AGENT_VERSION ||--o{ GOAL : runs
    GOAL ||--o{ OPERATION : intends
    DELEGATION ||--o{ OPERATION : authorizes
    BUDGET_ACCOUNT ||--o{ RESERVATION : reserves
    OPERATION ||--o{ RESERVATION : holds
    OPERATION ||--o{ OPERATION_EVIDENCE : proves
    GOAL ||--o{ TRACE_REFERENCE : traces
    GOAL ||--o{ OUTBOX_EVENT : emits
    CONNECTOR_CONNECTION ||--o{ SOURCE_EVENT : receives
    CONNECTOR_CONNECTION ||--o{ EXTERNAL_ORDER : owns
    EXTERNAL_ORDER ||--o{ EXTERNAL_PAYMENT : paid_by
    EXTERNAL_PAYMENT ||--o{ EXTERNAL_REFUND : refunded_by
    EXTERNAL_ORDER ||--o{ TRADE_LINK : linked
    SOURCE_EVENT ||--o{ PROJECTION_RECEIPT : projects
    OUTBOX_EVENT ||--o{ CONSUMER_INBOX : delivered
    GOAL ||--|| RUNTIME_REFERENCE : resumes
    RUNTIME_REFERENCE ||--o{ RUNTIME_RUN : attempts
~~~

### 3.1 공통 필드와 삭제 규칙

오타를 피하기 위해 아래 공통 필드 이름은 고정합니다. 모든 신규 업무 모델은 public_id, company_id, create_uid/create_date/write_uid/write_date를 가집니다. 점포에 속하는 모델은 store_id를 필수로 두고 회사 일치 검사를 적용합니다. 감사 원본에는 actor_ref, request_id, reason_code를 추가합니다. 관계의 기본 ondelete는 restrict입니다. 단순 초안의 수명에 완전히 종속된 행만 cascade를 허용하며, 금액 예약·외부 효과·원장 참조에는 적용하지 않습니다.

고객별 DB라도 company_id·store_id 검사는 생략하지 않습니다. 모든 목록·검색·집계·첨부·trace 조회에 동일한 접근 경계를 적용합니다. company_id가 비어 있는 공유 원본은 공통 카탈로그처럼 명시적으로 선정한 것에만 허용합니다.

### 3.2 매장·제작 자산

| 모델 | 주요 필드와 타입 | 제약·인덱스 |
|---|---|---|
| smb.store | public_id UUID, company_id M2O, name Char, timezone Char, warehouse_id M2O, location_id M2O, pos_config_id M2O?, business_day_rule Json, active Boolean, revision Integer | public_id UNIQUE. 창고·위치·POS의 회사 일치. 점포를 삭제하지 않고 비활성화합니다. 회사+활성 인덱스. |
| smb.agent.definition | public_id, name, owner_group_ref, allowed_store_ids, draft_revision, current_draft_revision_ref, draft_workflow Json, active | public_id UNIQUE. draft_revision과 draft_workflow는 불변 DraftRevision의 현재 포인터·조회 projection입니다. 이 행만 덮어써 과거 초안을 잃지 않습니다. 제작 권한과 실행 대상은 별도 검사합니다. |
| smb.agent.version | definition_id, version_no, draft_revision_ref, workflow_schema_version, workflow_definition Json, definition_hash, compilation_report_id, tool_contract_refs Json, model_profile_version, prompt_version, knowledge_slot_schema Json, knowledge_snapshot_refs, artifact_hash, status published/retired, published_at/by | definition_id+version_no UNIQUE. 게시된 정의와 의존 참조 변경 금지. bindable 지식 slot의 선언·기본값도 자산에 포함합니다. 편집한 workflow/agent 버전과 compiler graph_version을 구분합니다. |
| smb.compilation.report | public_id, definition_id, draft_revision_ref, draft_revision, definition_hash, compiler_version, graph_version, state_schema_version, tool_registry_version, model_profile_version, execution_policy_version, allowed_node_kinds, status queued/running/succeeded/failed, errors/warnings Json, compiled_artifact_ref, created_at/finished_at | 동일 정의·의존 버전 조합 식별. v2의 10개 허용 kind(start/read/knowledge/agent/action/condition/wait/verify/iterate/end), typed binding·서버 guard를 검사합니다. 임의 코드 eval 금지, 종료 보고서 불변. |
| smb.agent.test.run | public_id, compilation_report_id, definition_hash, fixture_ref, model_mode, effect_mode, status queued/running/succeeded/failed/cancelled, evaluation_ref, trace_refs, actual_boundary Json, started_at/finished_at, result | 시험·평가 대상 hash가 일치해야 게시 근거로 사용합니다. 운영 credential을 시험 표시만으로 쓸 수 없습니다. |
| smb.agent.deployment | public_id, agent_version_id, allowed_store_ids, input_mapping Json, trigger_bindings Json, knowledge_binding_refs, retrieval_profile_refs, delegation_refs, credential_binding_refs, candidate_bundle_hash, effective_from/until, status pending/active/paused/retired, revision, active_snapshot_ref?, release_ref?, authorized_deployment_revision?, activated_deployment_revision? | 생성은 pending. 운영 활성화는 승인된 ReleaseOperation 경유. knowledge binding은 게시 자산의 선언된 slot 안에서만 변경합니다. 과거 설정은 불변 snapshot에 두며 이 가변 행만으로 복원하지 않습니다. |
| smb.agent.deployment.snapshot | public_id, deployment_id, source_candidate_revision, activation_revision, agent_version_id, normalized_settings Json, snapshot_hash, candidate_bundle_hash, release_ref, release_operation_ref, activated_at/by | deployment_id+activation_revision UNIQUE, public_id UNIQUE. 입력 mapping·시작조건·지식 snapshot/corpus/index generation·검색 profile·도구·모델·정책·비밀 아닌 binding 참조를 고정합니다. 생성 후 내용 수정·삭제 금지. |
| smb.tool.contract | tool_key, version_no, input_schema, result_schema, effect_kind read/internal/external, required_scope, supported_provider_capabilities, active | tool_key+version_no UNIQUE. 임의 Python·SQL·URL을 실행 인자로 받는 범용 도구 등록 금지. |

AgentVersion에는 비밀값을 저장하지 않습니다. credential_ref는 서버 설정의 허용된 이름만 참조합니다. 공개된 버전의 지식 인덱스를 바꾸려면 새 버전 또는 명시한 독립 지식 snapshot 버전으로 기록합니다. 도구 폐기·위임 철회 같은 즉시 차단 정책은 버전 고정과 별개로 매 실행 적용합니다. 컴파일·게시·배치의 의미와 노드 계약은 [07 빌더 계약](07-builder-contract.md)이 정본입니다. POST versions는 불변 자산의 게시이고 agent_deployments는 실제 점포 연결입니다. 게시가 운영 활성화 권한은 아니며 운영 배치 활성화는 아래 ReleaseRecord의 agent_asset 경로를 사용합니다. 초안 저장·합성 시험에는 운영 배포 승인을 요구하지 않습니다.

지식만 교정·재색인한 경우 선언된 bindable slot 안에서 새 KnowledgeSnapshot·RetrievalProfile version을 선택한 배치 후보를 만듭니다. AgentVersion.artifact_hash를 지식 hash로 덮어쓰지 않습니다. candidate_bundle_hash는 불변 자산·컴파일 참조, 배치 후보 revision, slot별 knowledge_snapshot_ref·corpus_version_ref·index_generation_ref·retrieval_profile_ref/version, 허용 대상·정책을 정규화해 계산합니다. 고정 지식 참조나 선언되지 않은 slot을 바꾸려면 새 AgentVersion이 필요합니다.

활성화는 검증·위임된 후보 revision의 설정을 정규화해 불변 DeploymentSnapshot을 만들고 snapshot_hash, deployment.active_snapshot_ref, release_ref, activation revision, audit와 시작조건 변경 outbox를 같은 Odoo 트랜잭션에 저장합니다. 응답 유실 재요청은 같은 activation·snapshot을 반환합니다. Goal은 시작 시 그 snapshot을 고정합니다. mutable Deployment의 나중 설정으로 진행 중 Goal을 다시 해석하지 않습니다.

snapshot은 권한증이 아닙니다. 현재 위임 철회·사용자 ACL·점포 접근·credential 유효성·도구 폐기와 실제 업무 사실은 항상 최신 상태로 검사합니다. 이전 snapshot의 profile·정책 요구 버전을 현재 서비스가 안전하게 실행할 수 없으면 대기·호환 이행으로 연결하며 몰래 새 설정으로 바꾸지 않습니다.

### 3.3 목표·위임·행동

| 모델 | 주요 필드와 타입 | 제약·인덱스 |
|---|---|---|
| smb.goal | public_id, store_id, agent_version_id, deployment_ref, deployment_revision, deployment_snapshot_ref, origin_event_ref?, start_key, title, objective Json, acceptance_spec Json, due_at, status, waiting_reason?, revision, delegation_id?, runtime_thread_id, latest_run_ref?, lease_owner?, lease_epoch BigInt, lease_expires_at?, next_action_at?, completed_at?, terminal_evidence_ref?, cancel_reason? | status는 active/waiting/succeeded/failed/cancelled. revision>=1, lease_epoch>=0. 운영 Goal의 snapshot 참조 필수. deployment_ref+start_key UNIQUE. thread는 서버 생성·Goal별 안정 고정. store+status+due_at, status+next_action_at 인덱스. |
| smb.delegation | public_id, store_id, grantor_user_id, permitted_action_keys, allowed_counterparty_refs, amount_limit Json?, budget_account_id?, valid_from, valid_until, status active/revoked/expired, revision, revoked_at/by?, reason | 기간 역전 금지. 허용 행동·대상은 서버 등록 값만. grantor 권한 확인. 점포+status+valid_until 인덱스. |
| smb.budget.account | public_id, store_id, currency_id, period_start/end, limit_minor ExactInt, committed_minor, reserved_minor, over_limit_minor, revision | 업무 위임의 누적 한도 단위입니다. 범위+통화+기간 UNIQUE. committed/reserved>=0. 한도는 신규 예약·dispatch 가드에서 강제하며 실제 외부 확정액의 증거 저장을 막지 않습니다. |
| smb.operation | public_id, goal_id, store_id, semantic_key, tool_key/version, target_ref, payload Json, payload_hash, status, revision, expected_goal_revision, delegation_id/revision, lease_epoch, request_key_ref, dispatch_token_hash?, dispatch_authorized_at?, send_attempted_at?, provider_request_id?, next_reconcile_at?, confirmed_at?, outcome_ref?, policy_violation_codes Json | status는 prepared/dispatched/confirmed/rejected/unknown/aborted. semantic_key UNIQUE. payload 확정 후 덮어쓰기 금지. 승인·전송 시도 시각을 구분합니다. goal+status, status+next_reconcile_at 인덱스. |
| smb.operation.reservation | public_id, operation_id, budget_account_id, currency_id, amount_minor, state held/committed/released, revision, created_at, settled_at?, settlement_evidence_ref? | operation+budget UNIQUE. 금액>=0. held를 unknown 때문에 해제하지 않습니다. budget+state 인덱스. |
| smb.operation.evidence | public_id, operation_id, evidence_kind, evidence_ref, source_observed_at, source_version?, content_hash, received_at, validation_result, actor_ref | 결과 증거는 append-only. operation+증거원천키 UNIQUE. 이전 증거와 충돌하면 대사 대상으로 남깁니다. |
| smb.goal.observation | public_id, goal_id, source_ref, observed_at, freshness_until?, data Json, evaluation_version?, evaluated_goal_revision?, result met/not_met/indeterminate/null | 조회 사실만 저장한 관측과 판정기가 새로 생성한 완료 평가 관측을 구분합니다. met를 worker가 임의로 쓰지 못하게 합니다. goal+observed_at 인덱스. |

Goal.objective에는 품목·수량·점포·기한과 비교 가능한 조건을 저장합니다. 자연어 설명만으로 완료 기준을 정하지 않습니다. acceptance_spec은 승인된 판정기 ID와 자료 참조를 사용하며 임의 실행 코드를 포함하지 않습니다. 운영 Goal은 현재 활성 AgentDeployment의 게시 자산·배치 revision·deployment_snapshot_ref를 서버가 확정해 고정합니다. 제작자가 임의 AgentVersion ID를 요청에 넣어 출시 가드를 우회할 수 없습니다. 자동 시작의 start_key는 배치·검증된 시작 사건·업무 회차에서 서버가 계산하며 같은 사건의 재전달은 같은 Goal로 연결합니다. 시험 Goal은 별도 시험 run·격리 실행 문맥에 연결하며 운영 배치나 credential을 승계하지 않습니다. Goal의 종료는 실행 프로세스 종료와 다른 업무 사실입니다.

semantic_key는 같은 사업 행동을 묶는 서버 생성 키입니다. Goal 수정 revision을 키에 무조건 포함하면 같은 발주가 목표 수정 때 다시 생성될 수 있습니다. 서버가 기존 prepared/dispatched/unknown 행동과 연결 대상을 먼저 대조한 뒤, 새로 필요한 사업 행동에만 새 키를 발급합니다. 같은 행동의 재시도는 기존 키·provider_request_id를 유지합니다.

구매 도구는 Odoo RFQ/PO 문서의 생성·확정과 실제 거래처 전송·수락·납품·실물 입고를 구분합니다. Operation 결과는 tool의 effect_contract에 따라 odoo_document_ref/document_status, provider_request_ref/provider_status, acceptance_ref, receipt_ref 등 확인한 범위를 반환합니다. 내부 구매 초안 생성 도구의 confirmed는 내부 문서 생성만 확인한 것입니다. 공급처 수락·재고 확보의 성공으로 승격하지 않습니다. purchase_existing_supplier처럼 실제 전송이 필요한 도구는 거래처 실행 채널·조회·대사 기능의 G-ACTION을 통과해야 하며, 이 문서가 새 공급처 API 확보를 확정한 것은 아닙니다.

### 3.4 Connector·원장 대응

| 모델 | 주요 필드와 타입 | 제약·인덱스 |
|---|---|---|
| smb.connector.connection | public_id, provider, provider_account_ref, external_store_id, store_id, credential_ref, capability_snapshot_ref, status pending/active/expired/revoked/disabled, revision, last_verified_at | provider+계정+외부매장 UNIQUE. 인증 비밀 대신 참조 저장. 한 외부매장의 반영 주체를 하나로 결정합니다. |
| smb.source.event | public_id, connection_id, provider_event_id?, dedupe_key, raw_ref, raw_hash, signature_result, occurred_at?, source_version?, received_at, canonical_schema_version, canonical_payload Json?, processing_status received/validated/projected/quarantined, error_code? | connection+dedupe_key UNIQUE. provider_event_id가 없다는 이유로 금액·시각만으로 중복 결정 금지. 상태+received_at, 원천 객체 참조 인덱스. |
| smb.external.order | public_id, connection_id, external_id, source_version?, source_hash, order_state, currency_id, ordered_minor?, store_business_day, source_updated_at, freshness_at, reconciliation_status | connection+external_id UNIQUE. 주문상품은 원상품·옵션·수량·원천금액을 자식 행에 보존합니다. |
| smb.external.payment | public_id, order_id, connection_id, external_id, currency_id, captured_minor, payment_state, payment_method_code?, source_version?, source_observed_at | connection+external_id UNIQUE. captured_minor>=0. 주문과 결제가 일대일이라고 가정하지 않습니다. |
| smb.external.refund | public_id, payment_id, connection_id, external_id, cancelled_minor, state requested/confirmed/rejected/unknown, occurred_at, source_version?, evidence_ref | connection+external_id UNIQUE. 원결제 통화 일치. 확정취소 합계가 결제액을 넘으면 격리·재조회하며 조용히 잘라내지 않습니다. |
| smb.trade.link | public_id, left_object_ref, right_object_ref, relation same_sale/split/combined, evidence_ref, verification_status, revision | 순서 정규화한 관계키 UNIQUE. 자동 same_sale은 제공자 연결키 등 근거가 있을 때만 허용합니다. |
| smb.projection.receipt | public_id, projection_key, source_event_id, source_object_ref, source_version/hash, projection_kind, target_model, target_record_id, applied_revision, outcome, occurred_at | projection_key UNIQUE. Odoo 문서·반영 효과와 동일 트랜잭션에 기록합니다. 수정본 반영 이력은 덮어쓰지 않습니다. |
| smb.sync.cursor | connection_id, stream_key, cursor_value?, window_start/end?, last_success_at, revision | connection+stream UNIQUE. 모든 페이지 반영 영수증이 있어야 다음 확정 위치로 이동합니다. |
| smb.reconcile.job | public_id, connection_id, requested_window, object_refs, status queued/running/succeeded/failed/cancelled, revision, lease_epoch, result_ref?, next_attempt_at? | connection+상태+next_attempt_at 인덱스. 재조회와 이미 받은 거래 재반영의 키를 분리하지 않습니다. |

원문 bytes는 고객별 접근이 분리된 raw 저장소에 보관합니다. Odoo의 source.event에는 raw_ref/hash와 검증 결과·표준 payload·처리 메타데이터만 둡니다. raw 저장소 읽기는 고객·역할·목적·보존 기간을 확인하며, 원문 서명을 검사하기 전 JSON 정규화로 bytes를 바꾸지 않습니다.

projection_key는 동일한 판매·취소 사실이 여러 이벤트·조회로 들어와도 같은 효과로 연결하는 키입니다. 원천 이벤트 ID와 원장 사실 ID는 다릅니다. 동일 환불의 수정 snapshot은 기존 반영을 찾아 차이·정정 경로로 처리하며 또 하나의 취소 전표로 추가하지 않습니다. 마감·확정 전표는 삭제·덮어쓰기보다 승인된 정정·역분개 경로를 사용합니다.

### 3.5 전달·추적·증거

| 모델·저장소 | 필수 필드 | 계약 |
|---|---|---|
| smb.outbox.event | event_id, aggregate_type/id, aggregate_revision, event_type, schema_version, payload, created_at, available_at, attempt_count, delivery_status, lease_owner/epoch/until | 업무 변경과 같은 Odoo commit. event_id UNIQUE. 대기상태+available_at 부분 인덱스. |
| smb.consumer.inbox | event_id, consumer_name, payload_hash, processing_status, received_at, processed_at, result_ref | event_id+consumer_name UNIQUE. 같은 ID에 다른 hash는 충돌 격리. |
| smb.idempotency.record | principal_scope, route_key, idempotency_key_hash, request_hash, state, resource_ref, response_status/body_ref, created_at, expires_at | scope+route+key UNIQUE. 원문 인증정보 저장 금지. 효과 대상 참조는 응답 캐시보다 오래 유지합니다. |
| smb.trace.reference | goal_id, thread_ref, run_ref, attempt_ref, trace_ref, exporter_policy_ref, receipt_status, content_review_status, retention_until | trace 수신과 의미 검토를 각각 기록합니다. goal/run으로 검색 가능. |
| smb.audit.event | event_id, actor_ref, action, resource_ref, before_revision?, after_revision?, reason, request_id, at | append-only. payload에 비밀·개인정보를 복제하지 않습니다. |
| runtime checkpoint | tenant별 별도 DB의 실행기 지원 형식 | thread/run/checkpoint를 Odoo Goal 참조에 연결합니다. 실행기의 표준 저장 계약을 사용하며 이 문서가 별도 checkpoint 엔진을 요구하지 않습니다. |
| smb.runtime.reference | goal_id, runtime_thread_id, latest_checkpoint_id_ref, graph_version, state_schema_version, prompt_version, tool_registry_version, model_profile_version, memory_revision, last_run_ref | goal_id UNIQUE, runtime_thread_id UNIQUE입니다. Odoo에는 연결 참조만 저장합니다. checkpoint_id는 SDK가 생성하며 Goal 일반 재개·revision 변경으로 새 thread를 만들지 않습니다. |
| smb.runtime.run | run_id, goal_id, runtime_thread_id, attempt_id, worker_instance_ref, lease_epoch, source_event_refs, checkpoint_id_ref, started_at/finished_at, stop_reason, usage_ref | 한 Goal thread의 여러 wake·시도를 연결합니다. run 종료로 Goal·Operation을 성공 처리하지 않습니다. |
| product incident | incident_id, source_goal/run_ref, source_versions, expected/actual, redacted_evidence_refs, fingerprint, export_policy_ref | Factory 신규 연결 자료입니다. 현재 Finding 스키마에 이미 있는 필드라고 표현하지 않습니다. |
| ReproductionCase·Evaluation | case_id/version, incident_refs, fixture_ref, runner/oracle refs, baseline/candidate versions, actual_boundary, expected/actual, trace_review_ref, usage_ref | 출시 제어 영역의 신규 자료입니다. 고객 Odoo에는 허용된 참조와 최소 상태만 투영합니다. 임의 스크립트·고객 원문은 받지 않습니다. |
| ReleaseRecord | release_id, revision, source_kind factory_pr/agent_asset, finding/task/pr refs?, verified_head_sha?, merge_candidate_sha?, artifact_digest?, agent_version_ref?, agent_asset_hash?, definition_hash?, compilation_report_ref?, deployment_ref/revision?, candidate_bundle_hash?, component_versions, evaluation_refs, target_refs, authorization_ref, lease_epoch, operation_refs, state, post_release_evidence_ref, rollback_ref | factory_pr은 기존 Factory ready·PR·병합 후보 SHA를 검사. agent_asset은 불변 자산·컴파일·평가·배치와 knowledge/retrieval 구성의 candidate_bundle_hash를 고정. 별도 출시 저장소 원본, 상태는 05 정본. |
| ReleaseOperation | operation_id, release_id, target_ref, action, artifact_digest, semantic_key, release_revision, authorization_ref/revision, lease_epoch, status, provider_request_ref, evidence_refs | 제품 Operation의 상태·예약·불명·dispatch 원칙을 공유하되 고객 Goal에 가짜로 연결하지 않는 별도 출시 효과 원장입니다. |

공통 필드에서 회사가 없는 내부 전달 행도 event의 대상 고객 DB와 aggregate 접근을 확인해야 합니다. 내부 이벤트를 받았다는 사실만으로 새로운 권한을 부여하지 않습니다.

출시 제어 영역의 자료는 고객별 Odoo ORM 모델과 다른 저장 원본입니다. 고객사별 Odoo에는 자기 업무에 영향을 주는 release_ref·적용 버전·결과·미해결 범위만 투영합니다. 출시 제어 API의 hostname·서비스 신원·대상 allowlist는 고객 업무 API와 구분합니다. 제품 요청의 tenant_id로 다른 고객 DB를 고르는 경로를 추가하는 뜻이 아닙니다.

### 3.6 불변 초안·자연어 제작·workflow patch

비동기 parse/index/retrieval/authoring/validation job은 공통으로 revision, status, attempt 식별자, job별 lease_epoch, next_attempt_at, cancellation_requested_at, started_at/finished_at, error_code·reason_codes와 usage_ref를 가집니다. 아래 표에서 반복 생략한 필드도 이 계약을 적용합니다. job의 epoch는 해당 작업 소유권이며 Odoo Goal의 업무 효과 lease_epoch를 대신하지 않습니다.

이 절의 제작 기록은 매장 업무 Goal·Operation이나 FactoryTask를 대신하지 않습니다. 모델 요청 종료, patch 생성, 초안 적용, 게시와 운영 배치 활성화는 서로 다른 사실입니다. 자연어 제작의 동작·범위는 [09 제작 도우미](09-authoring-assistant.md), workflow 정의는 [07](07-builder-contract.md)을 따릅니다.

| 모델 | 주요 필드와 타입 | 제약·인덱스·변경 책임 |
|---|---|---|
| smb.agent.draft.revision | public_id, definition_id, revision_no, parent_revision_ref?, workflow_schema_version, normalized_definition Json, definition_hash, change_source manual/authoring_patch/import/restore/revert/migration, source_patch_ref?, migration_report_ref?, created_at/by | definition_id+revision_no UNIQUE. 본문·hash·부모 관계는 append-only. definition.current_draft_revision_ref만 원자 변경합니다. 부모는 같은 definition. |
| smb.authoring.session | public_id, definition_id, allowed_store_ids, created_by, status active/closed, current_request_ref?, scope_policy_ref, mode suggest_only/apply_within_scope, application_authorization Json?, draft_application_authorization_ref?, revision, created_at, closed_at? | definition+status+created_at 인덱스. authorization은 현재 제작자의 범위·기간·상한·정책을 서버가 저장한 위임 영수증. session이 제작 권한을 늘리지 않고 다른 고객 자산을 섞지 않습니다. |
| smb.authoring.request | public_id, session_id, base_draft_revision_ref, base_draft_revision, base_definition_hash, instruction_text_ref, request_kind, allowed_scope Json, mode, draft_application_authorization_ref?, authoring_profile_ref, status queued/running/succeeded/failed/cancelled, revision, cancellation_requested_at?, run_refs, output_patch_ref?, validation_refs, usage_ref?, error_code?, next_attempt_at?, started_at/finished_at, lease_epoch | session+상태+created_at, status+next_attempt_at 인덱스. 입력·base·scope·mode는 접수 후 불변. 지침은 허용 저장소 참조이며 신원·비밀을 포함하지 않습니다. 종료 요청과 실제 종료를 구분합니다. |
| smb.workflow.patch | public_id, definition_id, authoring_request_ref?, base_draft_revision_ref, base_draft_revision, base_definition_hash, scope_policy_ref, allowed_scope Json, operations Json, candidate_definition_hash, validation_refs, status proposed/validated/applied/superseded/rejected/reverted, revision, applied_draft_revision_ref?, reversion_draft_revision_ref?, created_at/by, reason_codes | patch 본문과 base는 불변. 상태·검증 연결만 인가된 경로로 변경. definition+base+status 인덱스. 같은 적용을 다시 요청해 새 초안을 만들지 않습니다. |
| smb.workflow.validation | public_id, patch_ref?, draft_revision_ref?, candidate_definition_hash, compiler_version, tool_registry_version, model_profile_version, scope_policy_version, validation_kind schema/scope/compile/simulated_test/semantic_review, status queued/running/succeeded/failed/cancelled, result valid/invalid/indeterminate, evidence_refs, created_at/finished_at | 대상 hash·의존 버전·결과 불변. validation job 종료와 valid는 구분합니다. 수행하지 않은 실행·의미 검사를 schema 성공으로 채우지 않습니다. |
| smb.workflow.migration.report | public_id, source_schema_version, target_schema_version, source_artifact_ref, source_hash, migrated_definition_ref, migrated_hash, rules_version, warnings, unsupported_paths, created_at/by | 원본과 변환 결과의 hash 보존. 변환 보고서는 불변. 암묵 문자열 템플릿 변환·알 수 없는 노드 삭제로 성공시키지 않습니다. |

v0.2 workflow schema는 version 2입니다. typed binding은 `{ "kind":"literal", "value": ... }` 또는 `{ "kind":"reference", "path":"nodes.read_1.output.quantity" }`의 구별된 형태만 받습니다. literal 안의 `{{...}}`, URL처럼 생긴 문자열, 숫자 문자열을 참조·코드·외부 호출로 자동 해석하지 않습니다. reference path는 현재 정의·node port·입출력 타입의 허용 namespace에서만 해석하며 Python 속성 접근·SQL·파일 경로로 실행하지 않습니다.

v1의 `{ "ref": ... }`와 문자열 템플릿은 정상 저장 경로에서 자동 파싱하지 않습니다. legacy import에 명시한 migration_policy_ref가 있으면 원본 보존→지원 문법만 변환→경고·미지원 위치 보고→새 v2 patch→검증·새 초안 순서로 처리합니다. schema_version 전환은 모델 patch의 허용 경로가 아닙니다. 등록된 import/migration 서비스가 exact 원본·변환 hash와 승인된 보고서를 확인한 경우에만 origin=migration의 새 v2 DraftRevision으로 저장하며 일반 제작자가 schema 필드를 바꾸는 우회로 사용하지 못하게 합니다. 의미가 불명확한 필드는 422 또는 indeterminate입니다.

patch operations는 09의 제한된 JSON Patch `add / replace / remove / test`를 사용합니다. 노드·edge·선언 변수·타입 있는 설정의 데이터 변경만 받으며 실제 DB 모델 이름·함수·셸·임의 파일 경로를 받지 않습니다. allowed_scope는 node ID·변경 가능한 필드·change_kinds·최대 변경량·관련 하위 연결을 명시합니다. JSON Pointer를 해석한 실제 경로·node ID를 기준으로 검사하며 copy/move·루트 신원·권한·실행 core 변경은 금지합니다. 모델이 반환한 scope를 서버 인가값으로 덮어쓰지 않습니다.

변수 선언과 순수 transform은 DraftRevision의 정의 데이터에 포함합니다. 변수마다 타입·nullable·scope·수명·기본 binding을 선언하고 하위 흐름이 외부로 반환할 타입을 명시합니다. transform은 07의 순수 연산 registry와 타입·반올림·크기 상한을 적용합니다. 함수 소스·동적 eval·네트워크·파일·시간 의존 부작용·credential 접근을 허용하지 않습니다. 계산 결과·오류·잘림·미처리 항목을 NodeResult로 전달하고 빈 값·0으로 성공을 위장하지 않습니다.

노드 실행 결과는 runtime DB의 공식 state·실행 자료에 node_execution_ref, node_id, run_ref, result_status, typed output, error_code, retryable, evidence_refs, usage_refs를 보존합니다. result_status는 ok/partial/blocked/error/cancelled/unknown의 내부 enum이며 Goal·Operation 상태와 다릅니다. 병렬 읽기의 branch_role=required/optional·join_policy=all_required와 iterate의 입력 manifest hash·item key·ordinal·cursor·미처리/불명 결과를 고정합니다. 재개 시 동일 item/branch 결과를 두 번 누적하지 않습니다. 이 자료를 별도 업무 원장으로 복제하지 않고 허용된 runtime projection API로 조회합니다.

### 3.7 지식 원본·변환·검토·색인

지식 metadata와 상태는 고객 Odoo DB에, 원본·렌더·변환·색인 artifact는 고객별 권한이 분리된 저장소에 둡니다. 검색 index는 원본이 아닌 불변 corpus의 projection입니다. 현재 Odoo ACL·점포 범위·자료 철회·privacy 차단이 snapshot과 index의 과거 허용 상태보다 우선합니다. 상세 사용자 흐름은 [08 지식·검색](08-knowledge-lifecycle.md)을 따릅니다.

| 모델 | 주요 필드와 타입 | 제약·인덱스·불변식 |
|---|---|---|
| smb.knowledge.source | public_id, source_kind upload/registered_connector, display_name, store_scope_refs, owner_group_ref, connector_ref?, current_source_revision_ref?, acl_revision, status active/withdrawn/retired, revision, withdrawn_at/by?, reason | 고객·점포 경계 필수. 연결 종류·connector는 등록 값만. ACL·withdrawal 변경은 audit+outbox와 원자 commit. source+status, scope+status 인덱스. |
| smb.knowledge.source.revision | public_id, source_id, revision_no, original_artifact_ref, original_hash, mime_type, byte_size, source_version_ref?, fetched_at?, retention_policy_ref, created_at/by | source+revision_no UNIQUE, 본문·원문 참조·hash 불변. 같은 bytes 재사용과 새 논리 source 생성은 다른 정책입니다. 원본 수정은 새 revision입니다. |
| smb.parse.job | public_id, source_revision_ref, parser_profile_ref/version, processing_policy_version, status queued/running/succeeded/failed/cancelled, stage validating/scanning/parsing/persisting, attempt_no, lease_epoch, output_knowledge_revision_ref?, output_manifest_ref?, scan_report_ref?, render_integrity_ref?, error_code?, reason_codes, next_attempt_at?, cancellation_requested_at?, started_at/finished_at | source revision+parser profile+input hash의 실행 dedupe와 개별 attempt 보존. 상태+next_attempt_at 인덱스. succeeded는 변환 산출물 저장이며 품질 수용·검색 준비가 아닙니다. |
| smb.knowledge.revision | public_id, source_revision_ref, parent_revision_ref?, content_revision_no, parser_job_ref, content_artifact_ref, content_hash, layout_manifest_ref, table_manifest_ref?, correction_diff_ref?, correction_reason?, created_at/by, current_review_ref?, quality_status, privacy_status, index_status | source revision+content_revision_no UNIQUE. 본문·locator·부모·교정 diff 불변. 마지막 세 status는 권한 있는 근거의 조회 projection. 다른 source의 부모 연결 금지. |
| smb.knowledge.review | public_id, knowledge_revision_ref, content_hash, review_revision, review_policy_version, quality_status unreviewed/review_required/accepted/rejected, privacy_status unchecked/clear/restricted/blocked, check_results Json, accepted_scope_manifest_ref?, allowed_data_classes, allowed_destinations, reviewer_ref, reviewed_at?, reason_codes, supersedes_ref? | 결정은 append-only. 검사 결과는 원본·렌더·값·단위·행열·조건 귀속·충실도와 개인정보 검사를 구분. quality accepted가 privacy clear를 자동 의미하지 않습니다. |
| smb.index.job | public_id, knowledge_revision_refs, input_manifest_hash, indexing_profile_ref/version, expected_acl_revisions Json, status queued/running/succeeded/failed/cancelled, stage validating/building/verifying/registering, index_generation_ref?, output_corpus_version_ref?, attempt_no, lease_epoch, error_code?, evidence_refs, next_attempt_at?, cancellation_requested_at?, started_at/finished_at | 입력·profile·manifest 불변. 상태+next_attempt_at, input_manifest_hash 인덱스. 외부 generation 완료와 Odoo corpus 등록의 영수증을 각각 보존합니다. |
| smb.corpus.version | public_id, corpus_key, version_no, knowledge_revision_refs, manifest_hash, index_generation_ref, index_manifest_ref, embedding_profile_version?, chunk_schema_version, source_acl_revisions_at_build Json, item_count, created_at, index_job_ref | corpus_key+version_no UNIQUE. 포함 문서·청크·원본 locator·generation은 불변. 과거 ACL 사본은 권한증이 아닙니다. 내용을 바꾸려면 새 corpus version. |
| smb.knowledge.snapshot | public_id, snapshot_key, version_no, corpus_version_ref, knowledge_revision_refs, review_refs, scope_manifest_ref, snapshot_hash, created_at/by, retention_policy_ref | snapshot_key+version_no UNIQUE. 수용된 원본·변환·검토·corpus 대응을 고정합니다. 자동으로 최신 문서를 끼워 넣지 않습니다. 새 snapshot 생성은 운영 배치 변경이 아닙니다. |

quality_status는 `unreviewed / review_required / accepted / rejected`, privacy_status는 `unchecked / clear / restricted / blocked`입니다. 제한된 자료의 restricted는 허용 주체·목적·전송 목적지가 확인된 경우에만 처리합니다. scanner의 “발견 없음”을 정확도·법적 안전·완전 비식별의 보증으로 해석하지 않습니다. 자동 수용은 사전에 정한 검토 정책과 실제 검사 근거가 있을 때만 허용하며 사람이 누르는 버튼 자체가 유일한 정상 경로는 아닙니다.

KnowledgeRevision.index_status는 `not_indexed / indexing / ready / failed / retired`의 조회 projection입니다. 원본은 index job·불변 corpus manifest입니다. 변환이 성공했으나 표 머리글·단위·폰트·원문 충실도가 불명확하면 review_required로 남깁니다. 품질이 accepted라도 개인정보가 blocked이거나 필수 검토 범위가 빠지면 index·snapshot 수용을 차단합니다. restricted index를 허용할 경우 검색·embedding 목적지와 조회 역할을 별도로 집행합니다.

교정은 새 KnowledgeRevision을 만듭니다. 원문 bytes·원래 변환 결과를 고치지 않고 source locator·수정 전후·이유·작성자를 연결합니다. content_hash가 바뀌면 기존 품질·privacy 수용과 index를 새 내용에 자동 승계하지 않습니다. 재검토·재색인·새 corpus·snapshot이 완료된 뒤 새 배치 후보로 적용합니다. 기존 snapshot·Goal의 근거는 현재 철회 정책 아래서만 계속 조회합니다.

### 3.8 검색 profile·범위·claim 근거와 feedback

| 모델 | 주요 필드와 타입 | 제약·인덱스·판정 책임 |
|---|---|---|
| smb.retrieval.profile | public_id, profile_key, owner_group_ref, current_version_ref, active | profile_key UNIQUE. current는 새 요청의 기본 후보이며 진행 run의 고정 version을 바꾸지 않습니다. |
| smb.retrieval.profile.version | public_id, profile_id, version_no, retrieval_mode standard/iterative/exhaustive, query_policy_version, candidate_limit, rerank_limit, expansion_policy Json, dedupe_policy_version, max_rounds, max_model_calls, max_tokens?, timeout_ms, coverage_policy_ref, embedding/reranker/model_profile_refs, data_policy_ref, profile_hash, created_at/by | profile+version_no UNIQUE. 후보·라운드·시간 한도는 유한 양수, max_model_calls는 모델 미사용의 0 허용. 확장·문서 상한 검증, 본문 불변. top_k 하나로 전체 품질을 보증하지 않음. |
| smb.retrieval.run | public_id, goal_ref?, runtime_run_ref?, test_run_ref?, knowledge_snapshot_ref, corpus_version_ref, retrieval_profile_ref/version, query_ref, query_hash, purpose_ref, requested_scope_manifest_ref, effective_scope_manifest_ref, source_acl_revisions_seen, status queued/running/succeeded/failed/cancelled, stage, evidence_status candidate/insufficient, coverage_status not_applicable/partial/complete/blocked, processed_count, skipped_count, failed_count, blocked_count, reason_codes, candidate_manifest_ref?, cited_manifest_ref?, usage_ref?, error_code?, next_attempt_at?, started_at/finished_at | 요청 범위·snapshot·profile·query는 고정. 실제 처리·차단 범위를 별도 보존. 상태+next_attempt_at, goal+created_at 인덱스. succeeded는 검색 종료이며 정확성·전체 coverage와 별개. |
| smb.retrieval.evidence | public_id, retrieval_run_ref, knowledge_revision_ref, source_artifact_ref, source_locator Json, chunk_ref?, table_region_ref?, content_hash, value_bindings Json?, score_components Json?, evidence_status candidate/insufficient/cited, reason_codes | 후보는 원본 위치와 연결. score만으로 cited 승격 금지. 원본 locator는 문서/페이지/표/행/열/단위/조건을 지원하며 모르는 귀속을 만들지 않습니다. |
| smb.evidence.claim | public_id, goal_ref?, runtime_run_ref?, artifact_ref?, claim_text_ref, text_revision_ref, answer_span Json, claim_kind direct/derived/exhaustive, requested_scope_manifest_ref?, retrieval_run_refs, candidate_evidence_refs, status candidate/insufficient/cited, revision, current_verification_ref?, created_at/by | answer_span은 start/end와 offset_unit=unicode_codepoint, 반개구간입니다. claim·근거 집합의 revision 보존. 모델은 후보만 생성. cited는 신뢰 검증이며 Goal succeeded 아님. |
| smb.claim.binding | public_id, claim_ref, verification_revision, evidence_ref, source_locator, exact_value_ref?, unit_ref?, row_key?, column_key?, condition_refs, formula_ref?, operands_refs?, verification_policy_version, result supported/unsupported/indeterminate, verified_at/by, acl_revisions_seen | claim+verification_revision+evidence+locator UNIQUE. derived는 허용된 계산과 모든 피연산자·단위, exhaustive는 coverage manifest 필요. 검증은 append-only이며 임의 실행 수식 금지. |
| smb.feedback.case | public_id, goal_ref?, runtime_run_ref?, response_ref?, claim_ref?, artifact_ref?, feedback_kind, submitter_ref, comment_ref, proposed_correction_ref?, status submitted/triaged/candidate/evaluated/closed/rejected, revision, triage_ref?, candidate_refs, evaluation_refs, release_refs, closure_reason?, created_at/closed_at | feedback는 자료이며 사실·권한·정답을 확정하지 않습니다. 상태+created_at, 관련 run/claim 인덱스. 중복 제출은 전달키와 사건 fingerprint를 구분합니다. |

scope manifest는 요청 시의 대상 source/content revision·열거 단위·필터·시간 범위를 고정합니다. 현재 권한 때문에 읽지 못하는 항목, 처리 한도·오류로 빠진 항목을 숨기고 complete를 표시하지 않습니다. complete는 정의한 전수 범위의 모든 필수 단위를 대조한 경우만 허용합니다. standard 검색의 top-k 후보는 전체 corpus 열거 결과가 아니며 그런 요청의 coverage는 not_applicable입니다. 모델이 후보 개수만 보고 전체 고객·조항·거래를 열거했다고 결론 내리지 못하게 합니다.

requested_scope_manifest_ref는 원래 요청 범위, effective_scope_manifest_ref는 현행 ACL·철회·처리 조건 아래 실제 접근한 범위입니다. 둘의 차이를 skipped/blocked/failed와 사유로 남기며 분모를 줄여 전수 성공을 만들지 않습니다. source_locator는 원본 revision/hash와 page/block/table/cell/char_span 종류·좌표 단위·표 행열을 명시합니다. answer_span의 Unicode codepoint 위치를 브라우저 UTF-16 offset으로 바로 쓰지 않고 text revision과 단위 변환을 확인합니다.

evidence의 candidate·insufficient·cited는 검증 근거의 상태입니다. 숫자가 같아도 source·기간·상품·단위·행열·조건이 다르면 supported로 판정하지 않습니다. 출처가 권한 밖이거나 철회됐으면 새 인용·모델 재입력을 차단하고 claim을 현재 사용 불가/insufficient로 재평가합니다. 과거에 무엇을 인용했는지의 감사 사실은 승인된 최소 보존으로 남기되 비허용 본문을 반환하지 않습니다.

feedback의 “좋아요/아쉬워요/수정 답”은 즉시 지식 학습이나 모델 기억·원장 정정이 아닙니다. triage에서 근거·오류 종류·영향을 확인하고 새 교정 revision 또는 workflow patch 후보와 연결합니다. 같은 자료·기준의 평가와 필요한 Release가 수용된 뒤에만 운영 반영·해결을 기록합니다. 오해·중복·범위 밖 feedback은 이유를 남겨 rejected/closed 처리할 수 있으나 모델이 자기 평가만으로 사건을 해결하지 않습니다.

### 3.9 원본·생성 산출물과 안전한 JSON 교환

| 모델 | 주요 필드와 타입 | 제약·조회 경계 |
|---|---|---|
| smb.artifact | public_id, artifact_kind source/render/parsed/table/correction/workflow_export/generated/evidence, storage_ref, storage_generation, content_hash?, mime_type, byte_size?, file_name, status allocated/uploaded/ready/quarantined/deletion_pending/deleted, scan_status unscanned/pending/passed/blocked, classification, owner_scope_refs, producer_ref?, input_manifest_ref?, source_revision_ref?, validation_receipt_ref?, retention_policy_ref, expires_at?, revision | 값·저장 위치는 신뢰된 서비스만 등록. ready는 bytes·검사 영수증 확인이며 업무 내용 정확도·Goal 성공 아님. hash+generation 확인. 고객·scope+created_at 인덱스. |
| smb.text.revision | public_id, parent_text_ref?, revision_no, runtime_run_ref?, producer_ref, normalized_text_artifact_ref, text_hash, encoding UTF-8, offset_unit unicode_codepoint, source_dependency_manifest_ref, classification, created_at, retention_policy_ref | 본문·hash 불변. claim의 span은 이 exact revision을 참조. UTF-16/byte offset과 혼용 금지. 비식별·수정 답변은 새 text revision이며 기존 span을 몰래 옮기지 않습니다. |
| smb.artifact.access.receipt | public_id, artifact_ref, principal_ref, purpose_ref, parent_context_ref, acl_revision_seen, grant_type preview/download/model_input, granted_at, expires_at?, outcome, reason | 일회·단기 권한 또는 거절 이력. ticket 값·presigned URL은 모델·trace에 저장하지 않습니다. 현재 권한 검사 없이 과거 ticket을 갱신하지 않습니다. |
| smb.artifact.deletion.request | public_id, artifact_ref, requestor_ref, reason, policy_ref, status queued/running/succeeded/failed/cancelled, access_blocked_at, copy_manifest_ref, retained_copy_reasons, completed_at?, evidence_refs | 삭제 요청과 읽기 차단·물리 사본 삭제·법적 보존을 분리. 성공은 정해진 범위와 미삭제 예외를 함께 반환. |

업로드는 서버가 허용 저장소·정해진 객체·MIME·크기·유효기간에 묶인 upload intent를 발급합니다. complete는 실제 bytes·길이·hash·검사 결과를 확인하는 job을 접수할 뿐 파싱·학습·검색 준비를 의미하지 않습니다. 사용자 body의 원격 URL·파일 경로·bucket/DB명으로 임의 자료를 가져오지 않습니다. URL 자료는 등록 Connector·도메인·신뢰된 fetch 정책을 거치고 리다이렉트·내부 주소·다운로드 크기·실제 타입·압축 해제 상한을 검사합니다.

생성 산출물은 등록된 도구·renderer가 실제 저장한 결과를 등록합니다. 파일 링크·버튼·확장자·2xx만으로 유효한 DOCX/PDF/표·본문·폰트·내용을 검증했다고 표시하지 않습니다. 도구 버전·입력 manifest·출력 digest·내용 검증·권한을 연결하고, 사용자가 허용하지 않은 파일·코드를 실행해 검사하지 않습니다. 모델에는 artifact 참조와 허용 metadata를 제공하며 다운로드 ticket·raw 저장 키·자격 증명을 전달하지 않습니다.

workflow import는 JSON data만 허용합니다. 크기·깊이·node/edge/variable 수·문자열·path 상한을 유한한 정책으로 검사하고 알 수 없는 필드·node kind·schema를 거절합니다. Python pickle, 임의 module/class, 코드·셸·SQL·비밀 값을 포함한 자동 실행 자산은 받지 않습니다. import는 새 patch 후보이며 기존 초안·운영 자산을 덮지 않습니다. export는 고정 revision 또는 게시 version을 불변 artifact로 만들며 credential·고객 원문·내부 저장 경로를 포함하지 않습니다.

## 4. 상태 전이·동시성·금액 예약

### 4.1 Goal 상태

| 현재 → 다음 | 조건 | 같은 트랜잭션에서 남길 것 |
|---|---|---|
| 생성 → active | 대상 점포·AgentVersion·목표와 권한 확인 | revision=1, 최초 관측/시작 outbox |
| active → waiting | 현재 진행 불가, 재개 조건 존재 | waiting_reason, next_action_at 또는 질문 참조 |
| waiting → active | 관련 사실·권한·시각 변화 확인 | 재개 원인, revision 증가, 재개 outbox |
| active/waiting → succeeded | 판정기가 기한·실제 상태·증거를 대조해 완료 확인 | 판정 버전·기준 시각·증거와 completed_at |
| active/waiting → failed | 기한 미달 또는 회복 불가 판정 | 미달 조건·확정 당시 결과·남은 영향 |
| active/waiting → cancelled | 권한 있는 사용자의 취소 접수 | 신규 행동 차단, 기존 Operation 대사 목록 |

waiting_reason은 README가 정한 data_pending, external_confirmation, budget_exhausted, delegation_required, user_input, scheduled, goal_conflict, manual_review, trace_unavailable의 9개 코드만 사용합니다. 오래된 자료·원천 지연은 data_pending, 기존 효과 불명은 external_confirmation, 자동 복구할 수 없는 상태·실행환경 문제는 manual_review로 연결하고 reason_detail에 구체 원인을 남깁니다. 상태 자체에 환경별 새 enum을 추가하지 않습니다. 화면 설명·재개 조건·최대 대기·담당을 함께 등록합니다.

종료한 목표를 자동으로 active로 되돌리지 않습니다. 늦게 입고되더라도 기한 당시 failed를 succeeded로 소급 변경하지 않습니다. 후속 업무는 이전 Goal을 참조한 새 Goal로 만듭니다. 취소·실패한 Goal에도 이미 전송된 Operation의 조회·대사는 계속할 수 있습니다. 조회는 새로운 지출·발송 권한이 아닙니다. Goal.next_action_at은 Odoo의 다음 확인 원본이고 runtime의 next_wake_at은 그 실행 사본입니다. 06의 운영 목록도 next_action_at으로 대조합니다.

### 4.2 Operation 상태

| 상태 | 의미 | 허용되는 다음 처리 |
|---|---|---|
| prepared | 실행 의도·payload·중복키·필요 예약을 저장했으며 아직 전송을 허가하지 않았습니다. | 최신 위임·목표·lease 확인 뒤 dispatched. 전송 전 확실한 취소는 aborted. |
| dispatched | 전송을 시도할 배타적 권한과 식별자를 영속 저장했습니다. 실제 전송·수락 완료의 증거는 아닙니다. | 확인 증거에 따라 confirmed/rejected, 불명은 unknown. |
| confirmed | 도구 결과와 실제 문서·제공자 수락을 증거로 확인했습니다. | 새 증거 추가·대사. 사업 목표 성공은 별도 판정합니다. |
| rejected | 제공자나 정책이 해당 요청을 적용하지 않았다는 확정 근거가 있습니다. | 예약 해제. 다른 대안은 새로운 사업 의도로 만듭니다. |
| unknown | 전송·수락·반영 여부를 확정할 수 없습니다. | 기존 식별자로 조회·대사. 예약 유지. 신규 중복 실행 차단. |
| aborted | 외부 전송 전 중단했다는 확실한 근거가 있습니다. | 예약 해제. 기존 의도를 이력으로 보존합니다. |

네트워크 timeout, worker 사망, lease 만료를 rejected/aborted로 바꾸지 않습니다. unknown은 succeeded도 실패 재시도 허가도 아닙니다. 제공자 조회로 미적용을 확정한 경우에만 rejected로 전이합니다. 결제·발주 완료 후 취소는 기존 Operation의 단순 상태 되돌리기가 아니라 원거래를 참조하는 별도 보상 Operation입니다.

### 4.3 금액 예약의 원자성

한도는 각 실행 모델의 문장으로 검사하지 않습니다. 동일 Odoo 트랜잭션에서 Goal·위임·budget_account를 잠그고 실제 누적 사용과 활성 예약을 읽습니다. 잠금 획득 순서는 Goal → Delegation → BudgetAccount(정렬된 public_id) → Operation으로 고정합니다. 여러 예산을 쓰는 도구도 동일 순서로 획득합니다.

1. expected_goal_revision·위임 유효기간·철회·현재 lease_epoch를 검사합니다.
2. 동일 semantic_key의 기존 행동을 먼저 반환하거나 충돌로 거절합니다.
3. committed_minor + reserved_minor + requested_minor <= limit_minor를 정확한 정수로 검사합니다.
4. Operation prepared와 reservation held를 같은 트랜잭션에 저장합니다.
5. confirmed이면 실제 확정액을 committed로 옮깁니다. 부분 확정·잔량 불명이면 남은 예약을 유지합니다.
6. rejected/aborted의 확정 근거가 있을 때만 해당 예약을 released로 바꿉니다.

위임 철회는 신규 예약·전송을 막지만 unknown 예약을 풀지 않습니다. 예산 기간이 바뀌어도 이전 요청의 미확인 효과를 사라지게 하지 않습니다. 기간 간 이월·장기 미확인 금액은 별도 정산 정책으로 표시하며 사람이 확인하지 않은 금액을 0으로 간주하지 않습니다.

한도는 새로운 지출을 허가하는 제약입니다. 제공자에서 실제 확정한 금액이 예약액·허용액보다 크다는 검증된 증거가 오면, 그 사실을 한도에 맞춰 잘라내거나 DB CHECK 실패로 유실하지 않습니다. 실제액·초과액·policy_violation을 보존하고 신규 지출을 차단하며 대사·보상 절차로 연결합니다. 이것은 정책 위반을 허용하는 예외가 아니라 이미 발생한 결과의 정확한 기록입니다. 해당 업무는 금액 조건을 충족한 성공으로 판정하지 않습니다.

### 4.4 lease와 fencing

Odoo Goal.lease_epoch가 외부 행동의 최종 fencing 원본입니다. runtime DB의 lease는 내부 실행 정리용이며 Odoo의 행동 권한을 대체하지 않습니다.

- acquire는 Odoo DB의 서버 시각으로 만료를 확인하고, 배타 잠금 아래 epoch를 증가시킵니다. 응답에는 lease_token·epoch·expires_at을 반환합니다.
- renew는 소유자·token·epoch가 현재 값과 같을 때만 허용합니다. DB 시각 기준 만료 후 자동 연장은 거절합니다.
- 변경 도구 prepare/dispatch는 요청이 제출한 epoch와 현재 Odoo epoch, 목표 revision과 위임 revision을 다시 비교합니다.
- 새 epoch 소유자가 생겨도 이전 dispatched/unknown 행동을 새로 전송하지 않습니다. 먼저 동일 Operation을 대사합니다.
- 외부 서비스가 fencing을 지원하지 않으면 local lease만으로 이미 진행 중인 호출을 취소할 수 없습니다. 제공자 멱등키와 단일 dispatch 식별자를 함께 사용합니다.
- stale worker의 성공 보고를 그대로 수용하지 않습니다. 서버가 기존 Operation과 서명된 제공자 응답을 대조해 새 epoch에서도 확인 가능한 사실만 증거로 추가합니다.

claim 직후 사망하면 만료 후 새 worker가 목표와 기존 Operation을 재조회합니다. dispatch 허가를 저장한 뒤 전송 전에 사망해도 실제 미전송을 증명할 수 없으면 unknown으로 대사합니다. 제공자 조회·멱등 재요청 지원이 없는 금전 변경 도구는 그 범위의 자동 실행을 열기 전 별도 인수 게이트를 통과해야 합니다.

Operation의 dispatch 승인을 최신 Goal revision·위임·lease_epoch·예약 아래 원자 저장하는 시점이 권한 판단의 선형화 지점입니다. 철회가 먼저 commit되면 새 dispatch 승인은 거절합니다. 승인이 먼저 commit된 요청은 이후 철회가 도착해도 이미 전송됐거나 전송될 수 있으므로 원격 취소를 보장하지 않습니다. 같은 Operation의 승인·전송·응답·효과를 대사하고 필요하면 별도 보상 행동을 만듭니다.

운영 외부 쓰기 credential은 제한된 도구 executor/dispatcher만 보유합니다. stale worker가 업무 API를 우회해 provider SDK로 직접 송신할 수 없어야 합니다. 공급자가 멱등키와 결과 조회를 모두 지원하지 않는 쓰기는 응답 불명 뒤 자동 재전송하지 않습니다. 전송 허가의 중복 전달도 기존 dispatch 식별자를 반환하며 임의의 두 번째 송신 허가로 바꾸지 않습니다.

### 4.5 트랜잭션 경계

| 처리 | 한 Odoo 트랜잭션 | 트랜잭션 밖 |
|---|---|---|
| 목표·위임 변경 | 접근·revision 검사 + 변경 + audit + outbox | worker 깨우기·화면 알림 전달 |
| 행동 준비 | 최신 조건·중복·금액 잠금 + Operation + reservation + outbox | 모델 호출·제공자 HTTP 없음 |
| 행동 전송 허가 | 최신 위임·revision·epoch 재검사 + dispatched 전이 + 고정 dispatch 식별자 | 제한된 dispatcher가 외부 호출 |
| 행동 결과 수용 | 증거 검증 + 상태/예약 정산 + Odoo 문서 참조 + outbox | 후속 결과 조회·알림 |
| 원천 투영 | consumer inbox + 표준 사실 + Odoo 업무 문서 + projection_receipt + outbox | 원문 저장·제공자 응답·runtime checkpoint 없음 |
| 체크포인트 저장 | Odoo 변경과 같은 commit 아님 | runtime DB에 실행기 표준 checkpoint 기록 |

실패 시 요청 재시도는 같은 Idempotency-Key와 payload를 사용합니다. Odoo의 DB 재시도 함수가 같은 handler를 다시 호출해도 외부 효과를 재실행하지 않아야 합니다. 외부 호출을 postcommit 콜백에만 넣으면 commit 뒤 프로세스 사망 시 작업이 유실될 수 있으므로 영속 outbox·Operation을 원본으로 둡니다.

아래 SQL은 논리 잠금·제약의 설계 예시입니다. 실행 코드가 아닙니다. 실제 구현은 Odoo ORM 서비스 안에서 flush·access·cache 처리를 포함해 검토하며 worker는 Odoo DB에 SQL을 실행할 권한이 없습니다.

~~~sql
-- 논리 예시: 업무 원장과 lease는 같은 고객 Odoo DB에서 검사한다.
SELECT id, revision, lease_epoch, lease_expires_at
FROM smb_goal WHERE public_id = :goal_id FOR UPDATE;
-- 동일 사업 행동은 재계획·요청 재전달로 늘어나지 않는다.
UNIQUE (semantic_key);
-- 동일 사실의 원장 반영과 전달 소비는 각각 따로 중복을 막는다.
UNIQUE (projection_key);
UNIQUE (event_id, consumer_name);
~~~

Odoo 트랜잭션 안에서 장기 모델 호출이나 제공자 응답을 기다리며 원장 행 잠금을 보유하지 않습니다. 짧은 원자 상태 변경과 긴 비동기 실행을 분리합니다.

### 4.6 지식·검색·제작 job의 상태와 트랜잭션

| 객체 | 허용 전이·판정 | 자동으로 의미하지 않는 것 |
|---|---|---|
| parse/index/authoring request | queued→running→succeeded/failed/cancelled. queued 취소는 바로 cancelled, running은 cancellation_requested 기록 후 실제 중지·종료 확인 | succeeded가 품질 accepted, patch applied, 게시 또는 업무 성공이라는 뜻 아님 |
| workflow patch | proposed→validated→applied, 실패는 proposed 유지와 validation 결과. base 변경은 superseded, 사용자 거절은 rejected, 적용 뒤 새 초안의 되돌리기가 확인되면 reverted | validation valid가 적용·게시 허가 아님. 실패한 검증을 제거해 validated로 만들 수 없음 |
| quality review | unreviewed→review_required 또는 정책과 근거를 갖춘 accepted/rejected. 정정·이의 재검토는 새 review revision | accepted가 개인정보 clear·검색 준비·완벽한 정확도를 보장하지 않음 |
| privacy | unchecked→clear/restricted/blocked, 정책·자료·범위 변경 시 새 검토·현재 접근 재판정 | 과거 clear가 새 고객·목적지·모델 전송의 허가 아님 |
| feedback case | submitted→triaged→candidate→evaluated→closed, 부적합은 사유와 rejected. 검증 실패는 candidate로 새 후보 또는 triaged 재검토 | 제출·긍정 평가가 지식·정답·운영 배치에 즉시 반영되는 뜻 아님 |

저장·큐·모델·파서·index·runtime은 서로 다른 종료 사실을 가집니다. 실행 중인 요청의 취소 응답에는 cancellation_requested_at·실제 status·미완료 child 참조를 반환합니다. 늦게 도착한 결과를 감사·정산에는 연결할 수 있지만 cancelled job을 새 게시·새 index 활성화로 승격하지 않습니다. 실제로 중지하지 못했으면 cancelled로 거짓 표시하지 않습니다.

| 변경 경계 | 같은 Odoo commit에 묶는 내용 | 외부 저장·계산과의 연결 |
|---|---|---|
| artifact 접수·완료 | intent·범위·정책·수신 상태·outbox | blob 저장은 별도. 검증 영수증+digest 조회로 응답 유실 대조 |
| source revision 생성 | source 잠금·revision·artifact 참조·audit·parse 요청 outbox | 업로드 bytes를 이 트랜잭션에서 재전송하지 않음 |
| parse 완료 | job 종료·불변 KnowledgeRevision·manifest 참조·review 필요 상태·outbox | 실제 산출물 확인 뒤 등록. 실패 시 무참조 blob 정리 기록 |
| 교정·검토 | 새 content/review revision·parent/hash·현재 projection·audit·outbox | 기존 문서·근거·index bytes 덮어쓰기 없음 |
| index 결과 등록 | job·불변 CorpusVersion·generation receipt·조회 projection·outbox | shadow generation 생성·검증은 별도. 같은 job+generation 재조회 |
| KnowledgeSnapshot 생성 | exact corpus/review/source manifest·hash·현재 ACL 검증·audit | 배치·Goal은 바꾸지 않음. 활성화는 Release 경로 |
| patch 적용·되돌리기 | definition과 patch 잠금·base/hash/scope/현재권한·새 DraftRevision·current pointer·patch 영수증·audit·outbox | 모델·compiler를 DB 잠금 중 호출하지 않음. 검사한 candidate hash만 적용 |
| claim 판정 | 같은 claim revision·허용 근거·append-only bindings·판정·audit | 모델의 cited 선언을 저장하지 않고 신뢰 판정 결과만 수용 |

원본 artifact→외부 파싱 결과→Odoo revision, index generation→CorpusVersion, checkpoint→Odoo outbox 사이에는 분산 ACID가 없습니다. source/job/attempt/input hash·generation key를 영속화한 뒤 외부 작업을 시작하고, 응답 유실은 그 참조로 결과를 조회합니다. 외부 작업이 완료됐는지 모를 때 새 job ID로 무한 재요청하지 않습니다. 파서·index·모델의 비용도 미확정으로 남기고 무참조 산출물·부분 generation은 정책에 맞춰 정리합니다.

사용자가 source ACL·withdrawal을 바꾸는 동안 index가 완성될 수 있습니다. 등록·snapshot 생성·검색·근거 본문 읽기·모델 입력 구성·인용 반환·다운로드 각각에서 현행 권한을 확인합니다. 결과가 계산돼 있어도 현재 권한이 사라졌으면 노출하지 않습니다. 과거 snapshot에서 자료가 막혔다고 새 source revision이나 다른 문서를 조용히 대신 넣지 않습니다. 변경된 자료 집합은 새 scope·corpus·snapshot과 평가 대상으로 취급합니다.

## 5. API 공통 계약

### 5.1 네트워크·인증·인가

아래 모든 /smb/v1 경로는 제안입니다. 외부에 API 서버를 설치하거나 새 경로를 공개한 사실은 없습니다.

| 호출자 | 인증 경계 | 추가 검사 |
|---|---|---|
| Owl 점주·직원·제작자 | 해당 고객 Odoo 로그인 세션 | 동일 출처, CSRF, 사용자 역할, 회사·점포 접근, 자원별 행동 권한 |
| 제품 worker | 고객별 서비스 계정의 명시적 bearer 자격 증명 | worker 역할·인스턴스, 고정 고객·도구 범위, lease/fencing. Cookie 세션 대체 거절 |
| Connector 수신·투영 | 고객 연결에 결합한 서버 서비스 신원 | 연결의 provider·store·capability, 원천 검증 영수증 |
| 제공자 웹훅 | 제공자 지원 방식의 원문 서명·토큰 검증 | replay·시각·endpoint binding. 제공자 미지원 검증 방식은 별도 게이트 |
| Factory 증거 수신 | 허용된 증거 내보내기 서비스 신원 | 비식별 자료·목적·보존·등록 재현 runner 범위만 허용 |

CSRF를 주의해서 구현합니다. Odoo의 HTTP dispatcher는 기본적으로 form/query의 csrf_token을 검사하며 X-CSRF-Token 헤더를 자동 지원한다고 가정하지 않습니다. 신규 JSON HTTP route가 헤더 기반 CSRF를 사용한다면 해당 route에만 명시적 검증기를 적용하고, handler에 들어가기 전에 동일 출처·request.validate_csrf와 세션을 모두 검사합니다. 이때 기본 검사를 대체하는 설정은 그 route에만 한정하고 누락·다른 출처·잘못된 토큰을 거절하는 회귀 검사가 필요합니다. worker 전용 경로는 쿠키를 받지 않는 별도 인증 계약으로 둡니다.

서비스 메서드는 표준 ORM의 회사·접근 검사와 도구별 위임을 함께 확인합니다. API 키의 존재, allowed_company_ids context, 모델이 제시한 store_id만으로 권한을 인정하지 않습니다. 제한된 controller를 우회한 공개 ORM create/write/unlink로 status·revision·lease·금액 예약·provider 결과를 바꾸지 못하도록 모델 경계에서도 보호합니다.

일반 사용자의 제품 모델 CRUD는 기본 읽기와 명시한 초안 입력만 허용합니다. 업무 전이는 비공개 모델 서비스에서 원래 actor를 검사한 뒤 실행합니다. 내부 서비스 신원 전환이 필요하면 허용한 메서드·필드·레코드만 대상으로 하며 무차별 sudo를 쓰지 않습니다. 클라이언트가 context에 trusted=True 같은 값을 넣어 내부 전이를 흉내 내지 못하게 합니다. worker 서비스 계정은 범용 /json/2 관리자 계정으로 운영하지 않습니다.

### 5.2 요청·응답

- Content-Type은 application/json, 응답은 UTF-8 JSON입니다. 파일 업로드는 별도 승인된 저장 API로 보내고 이 API에는 참조·hash만 전달합니다.
- 변경 요청은 Idempotency-Key가 필수입니다. 기존 객체 변경은 If-Match: "rev-7"도 필수입니다. 누락 시 각각 400, 428을 반환합니다.
- 가변 자원의 읽기 응답은 ETag: "rev-N", request_id, data를 포함합니다. 불변 자산은 고정 hash를 ETag로 사용할 수 있습니다. 목록은 data.items 배열과 data.next_cursor를 반환합니다.
- 불투명 cursor는 정렬키·필터·접근 범위에 묶습니다. 기본 정렬은 created_at+public_id입니다. offset만으로 변동 목록을 순회하지 않습니다.
- 알 수 없는 필드·enum·도구 버전은 422로 거절합니다. 오류 메시지에 SQL·토큰·고객 원문·다른 고객 자원 존재를 노출하지 않습니다.
- 표의 요청·응답 예시는 공통 data envelope를 생략한 축약형입니다. 각 ID는 예시용 불투명 값입니다.

같은 principal 범위·route·Idempotency-Key에 같은 정규화 payload면 최초 처리 자원과 동일 결과를 반환합니다. 처리 중이면 202와 같은 resource_ref를 반환하고, 다른 payload면 409 idempotency_conflict입니다. 동일 키의 과거 응답을 반환할 때도 현재 인증·열람 권한을 먼저 검사합니다. 철회된 사용자가 응답 캐시로 거래 내용을 다시 볼 수 없어야 합니다.

정규화 hash에는 메서드·경로·body·의미 있는 조건 헤더를 포함하고 CSRF·인증 비밀은 제외합니다. 원본 request hash와 비교 가능한 정규화 규칙 버전을 보존합니다. 응답 캐시의 만료가 Operation·원천 사실의 중복키 만료를 뜻하지 않습니다.

### 5.3 공통 오류

| HTTP / error.code | 의미 | 클라이언트·worker 동작 |
|---|---|---|
| 400 invalid_request / missing_idempotency_key | 형식·필수 헤더 오류 | 같은 요청을 자동 반복하지 않고 수정합니다. |
| 401 authentication_required | 로그인·서비스 신원 불가 | 허용된 인증 복구. 새로운 업무를 접수하지 않습니다. |
| 403 forbidden / delegation_revoked | 역할·위임 불허 | 우회 경로를 찾지 않습니다. 필요한 권한만 연결합니다. |
| 404 resource_not_found | 없음 또는 접근 범위 밖 | 다른 고객 존재를 구별해 노출하지 않습니다. |
| 409 idempotency_conflict / state_conflict | 키 재사용·허용되지 않은 전이 | 기존 자원·상태를 읽고 사용자 의도를 확인합니다. |
| 409 unresolved_effect | 동일 수요의 dispatched/unknown 존재 | 새 전송을 막고 기존 Operation을 대사합니다. |
| 409 lease_fenced | 현재 epoch·소유자 불일치 | 변경 중지, lease·업무 재조회. 과거 호출을 재전송하지 않습니다. |
| 412 revision_mismatch | If-Match가 현재 revision과 다름 | 최신 상태를 읽고 변경을 다시 계산합니다. |
| 422 validation_failed / unsupported_capability | 범위·통화·정밀도·지원기능 오류 | 미지원 행동을 성공으로 표시하지 않습니다. |
| 423 budget_reserved / operation_locked | 필요한 금액·행동이 예약됨 | 알려진 기존 Operation을 확인합니다. 새 중복키를 만들지 않습니다. |
| 428 precondition_required | If-Match 등 필수 선행조건 누락 | 올바른 버전을 읽고 다시 요청합니다. |
| 429 rate_limited | 공급자·서비스 한도 | Retry-After에 따라 대기하며 Goal의 기한 영향을 남깁니다. |
| 503 dependency_unavailable / trace_unavailable | 의존성 장애 | 자동 허용된 재시도만. 관측 장애로 외부 행동을 다시 하지 않습니다. |
| 403 source_withdrawn / privacy_blocked | 현재 자료·목적·전송 범위 불허 | 과거 snapshot·claim·ticket으로 우회하지 않습니다. 권한 밖 원문·문서 존재는 반환하지 않습니다. |
| 409 patch_base_changed / reversion_conflict | 초안 base·후속 편집·되돌림 대상이 달라짐 | 현재 정의·제안을 보존하고 새 base의 변경안을 다시 검증합니다. |
| 409 evidence_conflict / artifact_hash_mismatch | 원문·변환·claim·업로드 영수증의 내용 불일치 | 자동 덮어쓰기·부분 수용 금지. 원본 참조와 실제 bytes를 재대조합니다. |
| 413 definition_too_large / artifact_too_large | 정의·연산·첨부·해제 크기 상한 | 잘라낸 자료를 전체 정의·완전 자료로 저장하지 않습니다. |
| 415 unsupported_media_type | 허용되지 않은 실제 형식 | 확장자만 바꿔 재시도하지 않습니다. 격리·허용 형식 변환을 안내합니다. |
| 422 unsupported_workflow_schema / binding_type_error / scope_violation | 미지원 schema·typed binding·patch 범위 오류 | 자동 문자열 해석·노드 삭제·권한 확대를 하지 않습니다. 명시 migration 또는 입력 교정이 필요합니다. |
| 422 review_required / incomplete_coverage | 필수 검토·전체 범위 근거가 부족 | job 종료·후보 점수로 게시·인용·완료를 승격하지 않습니다. |

~~~json
{
  "request_id": "req-example-17",
  "error": {
    "code": "revision_mismatch",
    "message": "목표가 변경됐습니다. 최신 내용을 확인해 주세요.",
    "resource_ref": "goal-example-01",
    "current_revision": 8,
    "retryable": false
  }
}
~~~

## 6. 분야별 API 상세 목록

### 6.1 점포·제작·게시

| 메서드·경로 | 허용 호출자·요청 예시 | 응답·핵심 계약 |
|---|---|---|
| GET /smb/v1/stores | 사용자·worker. ?active=true | 200 {"items":[{"store_id":"st-1","timezone":"Asia/Seoul","revision":2}],"next_cursor":null}. 허용 점포만 검색합니다. |
| GET /smb/v1/stores/{store_id}/capabilities | 사용자·worker. body 없음 | 200 {"read_sales":true,"place_order":false,"observed_at":"2026-11-06T07:00:00Z"}. 연결·도구·위임을 구분해 이유도 반환합니다. |
| POST /smb/v1/agent_definitions | 제작자. {"name":"재료 확보 매니저","store_ids":["st-1"]} | 201 {"agent_definition_id":"ad-1","draft_revision":1}. 제작 권한이 점포 운영 권한을 늘리지 않습니다. |
| PUT /smb/v1/agent_definitions/{id}/draft | 제작자+If-Match. {"base_draft_revision":1,"workflow_definition":{"schema_version":2,"definition_ref":"ad-1","input_schema":{},"output_schema":{},"nodes":[],"edges":[],"variables":[],"execution_policy_ref":"ep-1","required_capabilities":[],"fixtures":[]}} | 200 {"draft_revision":2,"draft_revision_ref":"dr-2","definition_hash":"definition-hash-2","validation_errors":[]}. 새 불변 revision+현재 포인터를 원자 저장. 빈 nodes는 편집 초안 예시이며 게시 검증은 통과하지 않습니다. |
| POST /smb/v1/agent_definitions/{id}/test_runs | 제작자. {"draft_revision":2,"compilation_report_ref":"cp-1","fixture_ref":"fx-1","effect_mode":"simulated"} | 202 {"test_run_id":"tr-1","effect_mode":"simulated"}. 초안·컴파일 hash를 대조하고 초기 시험은 외부 실거래를 열지 않습니다. |
| POST /smb/v1/agent_definitions/{id}/compilations | 제작자+If-Match. {"draft_revision":2,"execution_policy_ref":"ep-1"} | 202 {"compilation_report_id":"cp-1","definition_hash":"hash-example","status":"queued"}. 07의 정의·노드·타입·서버 guard를 검사합니다. |
| GET /smb/v1/compilation_reports/{id} | 해당 제작자·게시자. body 없음 | 200 {"status":"succeeded","definition_hash":"hash-example","graph_version":"runtime-graph-1","state_schema_version":1,"errors":[]}. 컴파일 통과는 실제 행동 평가 통과가 아닙니다. |
| GET /smb/v1/agent_test_runs/{id} | 해당 제작자·게시자. body 없음 | 200 {"status":"succeeded","definition_hash":"hash-example","compilation_report_ref":"cp-1","evaluation_ref":"ev-1","effect_mode":"simulated","trace_refs":["tf-test-1"]}. 시험의 실제·대역 경계를 보존합니다. |
| POST /smb/v1/agent_definitions/{id}/versions | 게시자+If-Match. {"draft_revision":2,"draft_revision_ref":"dr-2","definition_hash":"definition-hash-2","compilation_report_ref":"cp-1","evaluation_ref":"ev-1","reason":"대표 업무 검증"} | 201 {"agent_version_id":"av-1","version_no":1,"definition_hash":"definition-hash-2","artifact_hash":"agent-asset-hash-1"}. publish는 불변 자산 생성. 정확한 초안·컴파일·평가·의존 버전을 검사하고 운영 활성화와 구분합니다. |
| GET /smb/v1/agent_versions/{id} | 허용 제작자·worker | 200 {"agent_version_id":"av-1","status":"published","tool_contract_refs":["inventory_read@1"]}. 비밀값·직접 실행코드는 반환하지 않습니다. |
| POST /smb/v1/agent_definitions/{id}/draft_restorations | 제작자+If-Match. {"source_version_id":"av-1"} | 201 {"draft_revision":3,"draft_revision_ref":"dr-3","source_version_id":"av-1","definition_hash":"definition-hash-3"}. 새 불변 초안을 생성합니다. 이전 게시 자산·진행 Goal·운영 배치는 바꾸지 않습니다. |
| POST /smb/v1/agent_deployments | 게시·배치·점포 권한자. {"agent_version_ref":"av-1","store_ids":["st-1"],"input_mapping":{},"trigger_bindings":[{"kind":"explicit_request"}],"delegation_refs":["dg-1"],"credential_binding_refs":["cb-1"]} | 201 {"agent_deployment_id":"dp-1","revision":1,"status":"pending","release_ref":null}. 배치 후보를 만들며 새 운영 Goal을 시작하지 않습니다. 실제 비밀값은 받지 않습니다. |
| GET /smb/v1/agent_deployments/{id} | 허용 사용자·worker | 200 {"agent_deployment_id":"dp-1","agent_version_ref":"av-1","revision":2,"status":"active","active_snapshot_ref":"dps-2"}. 현재 실행 가능한 기능과 유효기간을 함께 반환합니다. |
| PATCH /smb/v1/agent_deployments/{id} | 배치 권한자+If-Match. {"status":"paused","reason":"신규 업무 일시 중지"} | 200 {"revision":2,"status":"paused"}. 신규 Goal 시작을 막지만 기존 Goal·미결 Operation을 지우지 않습니다. |
| POST /smb/v1/agent_deployments/{id}/activations | 출시 executor 전용+If-Match. {"release_ref":"rel-asset-1","release_operation_ref":"rop-asset-1","authorized_deployment_revision":1,"candidate_bundle_hash":"bundle-hash-1"} | 200 {"revision":2,"status":"active","release_ref":"rel-asset-1","activated_deployment_revision":2,"snapshot_ref":"dps-2","snapshot_hash":"snapshot-hash-2","candidate_bundle_hash":"bundle-hash-1"}. 승인·대상·자산·지식/profile·후보revision 대조 후 snapshot·active_ref·audit·outbox 원자 저장. |
| GET /smb/v1/agent_deployment_snapshots/{id} | 해당 자산·점포·Goal 참조를 볼 수 있는 사용자·worker | 200 {"snapshot_ref":"dps-2","agent_version_ref":"av-1","activation_revision":2,"snapshot_hash":"snapshot-hash-2","settings":{"input_mapping":{},"trigger_bindings":[{"kind":"explicit_request"}],"tool_registry_version":"tools-1","model_profile_version":"mp-1"}}. 비밀 없는 고정 설정만 반환하고 현재 권한은 별도 검사합니다. |

### 6.2 목표·위임·관측

| 메서드·경로 | 허용 호출자·요청 예시 | 응답·동시성 계약 |
|---|---|---|
| POST /smb/v1/goals | 점주. {"store_id":"st-1","agent_deployment_ref":"dp-1","title":"금요일 원두 확보","objective":{"product_ref":"p-1","quantity":"12","uom_ref":"u-1"},"due_at":"2026-11-06T08:00:00Z","delegation_ref":"dg-1"} | 201 {"goal_id":"g-1","status":"active","revision":1,"agent_version_ref":"av-1","deployment_revision":2,"deployment_snapshot_ref":"dps-2","runtime_thread_id":"thread-g-1"}. 활성 배치·점포·위임을 검사하고 실제 신원을 서버 주입합니다. 새 목표와 시작 outbox를 함께 commit합니다. |
| GET /smb/v1/goals | 사용자·worker. ?store_id=st-1&status=waiting | 200 {"items":[{"goal_id":"g-1","status":"waiting","waiting_reason":"external_confirmation","revision":4}],"next_cursor":null}. 숨겨진 점포는 필터로도 조회 불가. |
| GET /smb/v1/goals/{goal_id} | 자원 접근 권한 | 200 {"goal_id":"g-1","revision":4,"status":"waiting","available_quantity":"8","target_quantity":"12","next_action_at":"2026-11-06T07:15:00Z","runtime_thread_id":"thread-g-1"}. 수량에는 기준·출처를 함께 반환합니다. |
| PATCH /smb/v1/goals/{goal_id} | 점주+If-Match. {"due_at":"2026-11-06T09:00:00Z","reason":"영업 일정 변경"} | 200 {"revision":5,"status":"active"}. dispatched/unknown 행동을 지우지 않으며 새 조건으로 계획을 재검토합니다. |
| POST /smb/v1/goals/{goal_id}/cancellations | 점주+If-Match. {"reason":"행사 취소"} | 202 {"goal_id":"g-1","status":"cancelled","revision":6,"pending_operation_refs":["op-1"]}. 접수는 외부 효과 취소 완료가 아닙니다. |
| POST /smb/v1/goals/{goal_id}/answers | 해당 질문의 응답 권한자+If-Match. {"question_ref":"q-1","answer":{"received_quantity":"6","uom_ref":"u-1"}} | 201 {"answer_ref":"ans-1","goal_revision":7}. 답변은 재고 입고 자체가 아닙니다. 이미 검수된 원본을 재조회하고 필요한 검수 경로에 연결합니다. |
| POST /smb/v1/delegations | 위임 가능 점주. {"store_id":"st-1","permitted_action_keys":["purchase_existing_supplier"],"valid_until":"2026-11-07T00:00:00Z","limit":{"currency":"KRW","amount_minor":"50000"}} | 201 {"delegation_id":"dg-1","revision":1,"status":"active"}. 본인 권한 이상의 위임 불가. 누적 기간·대상 거래처를 명시해야 합니다. |
| POST /smb/v1/delegations/{id}/revocations | 점주+If-Match. {"reason":"추가 구매 중단"} | 200 {"revision":2,"status":"revoked","unresolved_operation_refs":["op-1"]}. 신규 변경만 차단하고 이전 효과 대사는 유지합니다. |
| GET /smb/v1/goals/{goal_id}/observations | 사용자·worker. ?after=cursor | 200 {"items":[{"observation_ref":"ob-1","result":"not_met","evaluated_goal_revision":5,"source_ref":"receipt-1"}]}. 최신 성공 응답만 뽑아 실패 이력을 숨기지 않습니다. |
| POST /smb/v1/goals/{goal_id}/completion_evaluations | 신뢰된 판정 서비스. {"expected_goal_revision":5,"observation_refs":["ob-1"]} | 200 {"result":"not_met","goal_status":"active","missing_quantity":"4"}. 모델의 succeeded 선언을 입력으로 받지 않고 판정기를 실행합니다. |
| POST /smb/v1/goals/{goal_id}/progress_reports | 현재 worker+If-Match. {"expected_goal_revision":5,"lease_epoch":11,"run_ref":"run-1","progress_kind":"waiting","waiting_reason":"external_confirmation","next_action_at":"2026-11-06T07:15:00Z","wait_condition":{"operation_ref":"op-1"}} | 200 {"goal_status":"waiting","goal_revision":6,"runtime_thread_id":"thread-g-1"}. 현재 lease·원본을 검사하고 waiting 조건·outbox를 원자 기록합니다. worker가 succeeded/failed를 직접 쓸 수 없습니다. |
| POST /smb/v1/goals/{goal_id}/wake_requests | 등록 스케줄러·검증된 사건 서비스. {"cause_event_ref":"event-1","observed_goal_revision":6,"reason":"operation_result_changed"} | 202 {"wake_ref":"wake-1","coalesced":true,"runtime_thread_id":"thread-g-1"}. 같은 사건의 재전달은 기존 wake로 연결하며 최신 Goal·위임을 읽고 active 전이 여부를 결정합니다. |
| POST /smb/v1/goals/{goal_id}/runtime_references | 현재 worker. {"run_ref":"run-1","attempt_ref":"att-1","runtime_thread_id":"thread-g-1","checkpoint_id_ref":"sdk-checkpoint-ref","graph_version":"runtime-graph-1","state_schema_version":1,"prompt_version":"prompt-1","tool_registry_version":"tools-1","model_profile_version":"mp-1","memory_revision":3} | 200 {"linked":true,"goal_revision":6}. 서버가 발급·결합한 thread와 실행 버전만 허용하고 checkpoint 원문은 runtime DB에 유지합니다. |

### 6.3 worker lease·업무 도구

| 메서드·경로 | 허용 호출자·요청 예시 | 응답·외부 효과 계약 |
|---|---|---|
| POST /smb/v1/goals/{goal_id}/leases | worker. {"expected_goal_revision":5} | 201 {"lease_epoch":11,"lease_token":"opaque-lease-secret","expires_at":"2026-11-06T07:10:00Z","goal_revision":5}. instance identity는 서버 주입. token 로그 금지. |
| PUT /smb/v1/goals/{goal_id}/leases/current | 현재 worker. {"lease_epoch":11,"lease_token":"opaque-lease-secret"} | 200 {"lease_epoch":11,"expires_at":"2026-11-06T07:11:00Z"}. 만료·불일치는 409. |
| DELETE /smb/v1/goals/{goal_id}/leases/current | 현재 worker. 같은 lease 인증값 | 204. 신규 dispatch 권한을 종료하지만 이미 전송한 요청을 취소했다고 표시하지 않습니다. |
| POST /smb/v1/tool_queries | 사용자·worker. {"goal_ref":"g-1","tool_key":"inventory_read","tool_version":1,"arguments":{"product_ref":"p-1"}} | 200 {"available_quantity":"8","uom_ref":"u-1","observed_at":"2026-11-06T07:00:00Z","source_refs":["stock-ref-1"],"observation_ref":"ob-1","freshness":"fresh"}. 읽기 도구만 허용하고 실제 조회 사실을 서버 관측으로 남깁니다. |
| POST /smb/v1/operations | worker. {"goal_ref":"g-1","expected_goal_revision":5,"lease_epoch":11,"tool_key":"purchase_existing_supplier","tool_version":1,"intent_ref":"intent-1","arguments":{"supplier_ref":"sp-1","product_ref":"p-1","quantity":"4","uom_ref":"u-1","max_amount":{"currency":"KRW","amount_minor":"20000"}}} | 201 {"operation_id":"op-1","status":"prepared","revision":1,"reservation":{"amount_minor":"20000","currency":"KRW","state":"held"}}. semantic_key·위임·실제 금액 검사는 서버 소유. |
| GET /smb/v1/operations/{id} | 권한 있는 사용자·worker | 200 {"operation_id":"op-1","status":"unknown","revision":3,"provider_request_id":"external-key-1","reservation_state":"held","next_reconcile_at":"2026-11-06T07:15:00Z"}. 불명을 실패로 단순화하지 않습니다. |
| POST /smb/v1/operations/{id}/dispatches | 제한된 dispatcher+If-Match. {"expected_goal_revision":5,"lease_epoch":11,"lease_token":"opaque-lease-secret"} | 202 {"operation_id":"op-1","status":"dispatched","revision":2,"dispatch_ref":"ds-1"}. 허가 저장과 외부 호출은 분리하고 재접수는 같은 dispatch를 반환합니다. |
| POST /smb/v1/operations/{id}/evidence | 결과 수신·대사 서비스. {"dispatch_ref":"ds-1","evidence_ref":"provider-receipt-1","source_observed_at":"2026-11-06T07:02:00Z"} | 202 {"operation_id":"op-1","evidence_ref":"oe-1","verification_status":"pending"}. worker가 원하는 status를 직접 지정할 수 없습니다. |
| POST /smb/v1/operations/{id}/reconciliations | 대사 서비스·허용 사용자. {"reason":"response_lost"} | 202 {"reconcile_job_ref":"rc-op-1","operation_status":"unknown"}. 기존 request ID를 조회하며 새 구매·취소를 실행하지 않습니다. |
| POST /smb/v1/operations/{id}/abort_requests | 권한자+If-Match. {"reason":"요청 중단"} | 200 또는 202 {"status":"aborted","reservation_state":"released"}. 전송 전임이 확실할 때만 aborted. dispatched/unknown이면 대사 참조를 반환하고 예약을 유지합니다. |

dispatches 경로의 응답으로 provider 자격 증명을 제품 worker에 넘기지 않습니다. dispatcher가 외부 호출에 필요한 비밀을 별도 권한으로 조회합니다. operation dispatch가 Goal 취소와 경합하면 동일 잠금 아래 신규 허가를 막습니다. 이미 허가된 전송은 선후와 외부 결과를 기록해 대사합니다.

### 6.4 Connector·대사·원장

| 메서드·경로 | 허용 호출자·요청 예시 | 응답·중복·보안 계약 |
|---|---|---|
| POST /smb/v1/connector_connections | 점주·연결 관리자. {"provider":"toss_place","store_id":"st-1","authorization_ref":"auth-flow-1"} | 201 {"connection_id":"cn-1","status":"pending"}. 토큰·외부매장 매핑은 검증된 연결 흐름에서 확정합니다. |
| GET /smb/v1/connector_connections/{id} | 허용 사용자·Connector | 200 {"connection_id":"cn-1","status":"active","capability_snapshot_ref":"cap-1","last_verified_at":"2026-11-06T07:00:00Z"}. 비밀 반환 금지. |
| POST /smb/v1/connector_connections/{id}/revocations | 연결 관리자+If-Match. {"reason":"서비스 해지"} | 202 {"status":"revoked","revision":4,"pending_reconciliation_refs":[]}. 신규 수집·변경을 막고 보존·기존 효과 처리 정책을 따릅니다. |
| POST /smb/v1/connector_connections/{id}/sync_jobs | Connector·권한자. {"stream_key":"orders","window_start":"2026-11-01T00:00:00Z","window_end":"2026-11-06T00:00:00Z"} | 202 {"sync_job_ref":"sj-1","status":"queued"}. 제공자 지원 조회 기간·권한 검사. 강제 cursor 건너뛰기는 불가. |
| POST /smb/v1/source_events | 인증된 투영 서비스. {"connection_ref":"cn-1","dedupe_key":"provider-event-1","raw_ref":"raw-1","raw_hash":"hash-1","canonical_schema_version":1,"canonical_payload":{"object_type":"refund","object_ref":"rf-1"}} | 202 {"source_event_ref":"se-1","status":"validated"}. 동일키·동일hash 재전달은 동일 자원, 다른hash는 409와 격리. |
| GET /smb/v1/external_orders/{id} | 허용 사용자·worker | 200 {"external_order_ref":"eo-1","currency":"KRW","captured_minor":"10000","confirmed_cancelled_minor":"2000","net_paid_minor":"8000","freshness":"fresh","source_refs":["se-1"]}. 순매출과 순결제의 정의를 구별합니다. |
| POST /smb/v1/reconcile_jobs | Connector·대사 담당. {"connection_ref":"cn-1","object_refs":["eo-1"],"reason":"projection_difference"} | 202 {"reconcile_job_id":"rj-1","status":"queued"}. 임의 SQL·금액 덮어쓰기 입력 불가. |
| GET /smb/v1/reconcile_jobs/{id} | 허용 사용자·Connector | 200 {"status":"succeeded","difference_count":0,"evidence_ref":"reconcile-result-1"}. 조회 종료와 실제 차이 해소를 구분합니다. |
| GET /smb/v1/projection_receipts/{id} | 해당 원천·원장 조회 권한자 | 200 {"projection_key":"pk-1","target_ref":"odoo-document-ref-1","source_ref":"se-1","outcome":"applied"}. 다른 고객 DB의 모델·ID를 경로로 지정할 수 없습니다. |
| POST /smb/v1/trade_links | 명시적 대사 권한자. {"left_ref":"eo-1","right_ref":"eo-2","relation":"same_sale","evidence_ref":"provider-cross-id-1"} | 201 {"trade_link_ref":"tl-1","verification_status":"verified"}. 금액·시각 유사성만으로 자동 확정하지 않습니다. |

외부 제공자가 직접 호출하는 웹훅은 별도 인입 주소와 제공자 규칙으로 둡니다. /source_events는 제공자 공개 웹훅 주소가 아니라 검증된 내부 표준 자료 수용 경계입니다. Connector가 보냈다는 이유만으로 서명 검증·점포 매핑 증거를 생략하지 않습니다.

### 6.5 내부 이벤트·trace·Factory 증거

| 메서드·경로 | 허용 호출자·요청 예시 | 응답·권한 계약 |
|---|---|---|
| GET /smb/v1/internal/events | 등록 소비 서비스. ?consumer=product_worker&after=cursor | 200 {"events":[{"event_id":"ev-1","event_type":"goal.created","aggregate_ref":"g-1","aggregate_revision":1}],"next_cursor":"opaque-cursor"}. consumer 이름도 서비스 신원에 결합합니다. |
| POST /smb/v1/internal/event_receipts | 해당 소비자. {"event_id":"ev-1","payload_hash":"hash-1","result_ref":"checkpoint-link-1"} | 200 {"recorded":true}. 업무 변경 또는 checkpoint의 영속 결과를 조회할 수 있을 때만 ack합니다. |
| POST /smb/v1/trace_references | 승인된 trace 수신 서비스. {"goal_ref":"g-1","run_ref":"run-1","attempt_ref":"att-1","trace_ref":"trace-1","receipt_status":"received"} | 201 {"trace_reference_id":"tf-1","content_review_status":"not_reviewed"}. 전송 시도를 received로 제출할 수 없습니다. |
| GET /smb/v1/goals/{goal_id}/trace_references | 해당 근거를 볼 수 있는 역할 | 200 {"items":[{"trace_ref":"trace-1","receipt_status":"received","content_review_status":"reviewed"}]}. 점주에게 개발용 원문 전체를 기본 반환하지 않습니다. |
| POST /smb/v1/trace_references/{id}/reviews | 지정 검증자·평가 서비스+If-Match. {"review_ref":"trace-content-review-1","compared_result_refs":["odoo-result-1","screen-result-1"],"review_scope":"complete_run"} | 200 {"content_review_status":"reviewed","revision":2}. 허용된 원문 조회와 내용·실제 결과 대조 근거를 확인합니다. hash 존재만으로 검토를 승격하지 않습니다. |
| GET /smb/v1/runtime_runs/{id} | 해당 Goal·실행 근거 조회 권한자 | 200 {"run_ref":"run-1","goal_ref":"g-1","run_finished":false,"answer_final":true,"stream_closed":false,"goal_status":"waiting","operation_refs":["op-1"],"usage_kind":"reported","version_refs":{"agent_version_ref":"av-1","deployment_snapshot_ref":"dps-2"}}. 공개 요약과 현재 Goal·효과 조회를 연결하며 raw state는 반환하지 않습니다. |
| GET /smb/v1/runtime_runs/{id}/events | 같은 실행의 허용 조회 역할. ?after=opaque_cursor | 200 {"events":[{"event_id":"ui-4","event_sequence":4,"event_type":"answer_final","occurred_at":"2026-11-06T07:05:00Z","payload":{"text_revision_ref":"txt-1"}}],"next_cursor":"cursor-ui-4"}. answer_final/stream_closed/run_finished/goal_state_changed는 별개. cursor·event_id로 누락·중복 대조. |
| POST /smb/v1/incidents | 관측·평가 서비스. {"goal_ref":"g-1","run_ref":"run-1","expected_result_ref":"expect-1","actual_result_ref":"actual-1","evidence_refs":["redacted-trace-1"],"classification":"uncertain"} | 201 {"incident_id":"in-1","export_status":"not_exported"}. 사건 접수는 코드 결함 확정·GitHub 게시가 아닙니다. |
| POST /smb/v1/incidents/{id}/exports | 내보내기 권한자·정책 서비스. {"export_policy_ref":"xp-1","registered_runner_id":"connector-contract-evaluation"} | 202 {"export_ref":"ex-1","status":"prepared"}. 허용된 비식별 자료와 등록 runner만. Factory 상태는 별도 adapter로 조회합니다. |
| GET /smb/v1/incidents/{id}/improvement_links | 허용 운영·검증 역할 | 200 {"finding_ref":"factory-ref-1","task_ref":"task-ref-1","release_ref":null,"business_result":"not_verified"}. Factory ready를 제품 해결로 치환하지 않습니다. |

위 API 목록은 계약 인계 범위입니다. 전체를 한 번에 운영에 공개할 요구는 아닙니다. UI·worker·Connector별 필요한 경로만 배포하고 내부 경로는 네트워크·역할을 함께 제한합니다.

AgentDeployment의 PATCH는 active로 직접 전이하는 경로가 아닙니다. 중지·퇴역과 비밀이 아닌 후보 설정 수정만 허용하며 변경된 운영 설정은 pending 후보로 다시 평가합니다. production 활성화·다른 게시 버전으로 변경·중지 후 재활성화는 유효한 ReleaseOperation을 사용합니다. 중지 전 이미 시작한 Goal은 고정된 agent_version·deployment_revision·runtime_thread_id와 기존 효과를 유지합니다.

### 6.6 재현·평가·출시 제어 API

아래 경로는 별도 출시 제어 영역의 계약입니다. 고객 업무 API와 같은 /smb/v1 버전 표기를 쓰지만 관리용 서비스 신원·hostname·등록 대상 범위를 별도로 적용합니다. 점주의 일반 세션·제품 Agent에게 출시 권한을 부여하지 않습니다. 구체 상태·증거 의미는 [05 Factory와 출시](05-factory-release.md)를 따릅니다.

| 메서드·경로 | 허용 호출자·요청 예시 | 응답·동시성·효과 계약 |
|---|---|---|
| POST /smb/v1/reproduction_cases | 검증·재현 서비스. {"incident_refs":["in-1"],"fixture_ref":"fx-1","registered_runner_id":"connector-contract-evaluation","oracle_version":"oracle-1"} | 201 {"case_id":"case-1","case_version":1,"status":"registered"}. 등록 runner·비식별 자료만 사용하며 명령문·임의 로컬 경로를 받지 않습니다. |
| GET /smb/v1/reproduction_cases/{id} | 해당 사건·평가 권한자 | 200 {"case_id":"case-1","case_version":1,"fixture_ref":"fx-1","oracle_version":"oracle-1"}. 원문 고객 자료는 별도 접근 권한 없이 반환하지 않습니다. |
| POST /smb/v1/evaluations | 등록 평가 서비스. {"case_refs":["case-1@1"],"baseline_ref":"build-baseline","candidate_ref":"build-candidate","runner_version":"runner-1","effect_mode":"simulated"} | 202 {"evaluation_id":"eval-1","status":"queued"}. 기준·후보·runner·oracle·자료 버전을 고정합니다. 같은 키 재요청은 같은 평가를 반환합니다. |
| GET /smb/v1/evaluations/{id} | 검증·출시 권한자 | 200 {"status":"succeeded","result":"pass","candidate_ref":"build-candidate","trace_review_ref":"review-1","actual_boundary":{"model":"actual","external_service":"simulated"}}. 실행 종료·평가 통과·실거래 인수를 분리합니다. |
| POST /smb/v1/releases | 출시 후보 생성 권한자. {"source_kind":"factory_pr","factory_task_refs":["ft-1"],"pr_ref":"pr-1","verified_head_sha":"sha-example","evaluation_refs":["eval-1"],"artifact_digest":"sha256:example","target_refs":["env-staging-1"]} | 201 {"release_id":"rel-1","revision":1,"state":"candidate"}. 현재 head·빌드 provenance·허용 대상과 평가 대응을 확인합니다. |
| GET /smb/v1/releases/{id} | 출시·운영·검증 권한자 | 200 {"release_id":"rel-1","revision":3,"state":"verifying","target_results":[{"target_ref":"env-staging-1","actual_artifact_digest":"sha256:example"}]}. 일부 대상 수용을 전부 수용으로 표시하지 않습니다. |
| POST /smb/v1/releases/{id}/authorize | 출시 위임 권한자+If-Match. {"authorization_policy_ref":"rp-1","target_refs":["env-staging-1"],"valid_until":"2026-11-07T00:00:00Z"} | 200 {"revision":2,"state":"authorized","authorization_ref":"ra-1"}. 지정 대상·후보·기간·복구·평가 조건만 위임합니다. |
| POST /smb/v1/releases/{id}/deploy | 제한된 출시 dispatcher+If-Match. {"authorization_ref":"ra-1","lease_epoch":4,"artifact_digest":"sha256:example"} | 202 {"revision":3,"state":"deploying","release_operation_ref":"rop-1"}. 최신 위임·후보·epoch·digest를 원자 검사하고 승인한 뒤 별도 executor가 배포합니다. |
| GET /smb/v1/releases/{id}/operations/{operation_id} | 출시 결과 조회·대사 권한자 | 200 {"status":"unknown","target_ref":"env-staging-1","provider_request_ref":"deploy-request-1","next_reconcile_at":"2026-11-06T08:05:00Z"}. 새 배포를 만들지 않고 기존 효과를 확인합니다. |
| POST /smb/v1/releases/{id}/verification_receipts | 신뢰된 배포·평가 수신 서비스+If-Match. {"actual_version_evidence_ref":"version-evidence-1","evaluation_ref":"eval-after-1","target_ref":"env-staging-1"} | 202 {"revision":4,"state":"verifying"}. 서버가 근거·관찰 조건을 확인해 대상별 accepted 여부를 판정합니다. 호출자가 accepted를 직접 쓰지 않습니다. |
| POST /smb/v1/releases/{id}/rollback | 출시 복구 위임 권한자+If-Match. {"target_refs":["env-staging-1"],"rollback_artifact_ref":"known-previous-artifact","reason":"회귀 발견"} | 202 {"revision":5,"state":"blocked","release_operation_ref":"rop-rollback-1"}. 확대를 막고 실제 복귀·호환 확인 전 rolled_back으로 표시하지 않습니다. |

출시 효과에도 원자 dispatch 승인 선형화와 unknown 대사를 적용합니다. 배포 credential은 출시 executor만 보유하고 요청 body의 임의 URL·파일 경로·credential_ref로 대상을 바꾸지 않습니다. 병합·배포 도구가 멱등 요청과 결과 조회를 지원하지 않으면 응답 불명 뒤 자동 재전송하지 않습니다. ReleaseOperation은 고객 Goal에 속한 제품 구매 Operation과 별도 원장입니다.

빌더 자산은 같은 POST releases에 source_kind=agent_asset, agent_version_ref, definition_hash, agent_asset_hash, compilation_report_ref, evaluation_refs, deployment_ref, deployment_revision, candidate_bundle_hash, component_versions, target_refs를 제출합니다. definition_hash는 정규화 정의, agent_asset_hash는 그 정의와 고정 실행 의존성을 묶은 불변 자산, candidate_bundle_hash는 실제 지식/profile·배치 후보까지 묶은 적용 단위입니다. PR·FactoryTask·병합 SHA가 없다는 이유로 거절하거나 가짜 PR을 만들지 않습니다. compiler·서버 노드·Git 관리 설정 변경은 factory_pr의 검사·검토·실제 병합 검증을 생략하지 않습니다.

agent_asset의 deploy 요청은 고정된 agent_asset_hash·candidate_bundle_hash와 배치 후보 revision을 검사하고, 승인된 ReleaseOperation으로 activations를 호출합니다. KnowledgeSnapshot·corpus/index generation·retrieval profile을 바꾼 후보는 같은 AgentVersion이라도 새로운 bundle과 평가·적용 위임이 필요합니다. 활성화 전 후보 revision과 활성화 뒤 결과 revision을 둘 다 남깁니다. 실제 Goal의 게시 버전·배치 snapshot·runtime 참조를 조회해 적용 결과를 확인한 뒤 accepted를 판정합니다.

### 6.7 지식 등록·변환·검토·색인의 정상 API

이 표는 현재 구현된 STORM endpoint가 아니라 우리 제품의 신규 경로입니다. 모든 변경에 Idempotency-Key, 기존 가변 자원의 변경에는 If-Match를 적용합니다. 생성한 불변 revision·artifact를 다시 보내는 요청도 현재 읽기·작성 권한을 확인합니다. raw URL·저장 키·실행 코드는 입력으로 받지 않습니다.

| 메서드·경로 | 허용 호출자·요청 예시 | 응답·필수 검증 |
|---|---|---|
| POST /smb/v1/knowledge_sources | 지식 등록 권한자. {"source_kind":"upload","display_name":"상품 안내","store_scope_refs":["st-1"]} | 201 {"knowledge_source_ref":"ks-1","revision":1,"status":"active","acl_revision":1}. 원본·파싱·색인·게시를 자동 완료하지 않습니다. source_kind·점포 범위를 검사합니다. |
| GET /smb/v1/knowledge_sources | 허용 지식 조회자. ?store_id=st-1&status=active | 200 {"items":[{"knowledge_source_ref":"ks-1","display_name":"상품 안내","status":"active","latest_processing_ref":null}],"next_cursor":null}. 다른 고객·점포 자료는 검색·집계에도 노출하지 않습니다. |
| GET /smb/v1/knowledge_sources/{id} | 해당 지식 접근 역할 | 200 {"knowledge_source_ref":"ks-1","revision":2,"acl_revision":1,"current_source_revision_ref":"ksr-1","quality_status":"review_required","privacy_status":"clear","index_status":"not_indexed"}. 처리 단계·검토·검색 준비는 다른 축입니다. |
| POST /smb/v1/knowledge_sources/{id}/source_revisions | 등록자+If-Match. {"artifact_ref":"af-upload-1","expected_source_revision":1,"source_version_ref":"supplier-edition-1"} | 201 {"source_revision_ref":"ksr-1","revision_no":1,"original_hash":"hash-original-1"}. ready·허용 artifact와 bytes 검증을 대조하고 불변 원본 revision+source 포인터·audit를 저장합니다. |
| GET /smb/v1/knowledge_source_revisions/{id} | 원본 조회가 허용된 역할 | 200 {"source_revision_ref":"ksr-1","knowledge_source_ref":"ks-1","artifact_ref":"af-upload-1","original_hash":"hash-original-1","mime_type":"application/pdf"}. 원문 bytes·다운로드는 별도 ticket 검사이며 metadata 허가만으로 내보내지 않습니다. |
| POST /smb/v1/knowledge_sources/{id}/parse_jobs | 등록·파싱 권한자. {"source_revision_ref":"ksr-1","parser_profile_ref":"parser-ko@1"} | 202 {"parse_job_ref":"pj-1","status":"queued","stage":"validating"}. 현행 ACL·원본 무결성·형식·크기·자료 목적지·한도 검사 후 scan/parse 작업을 접수합니다. |
| GET /smb/v1/parse_jobs/{id} | 해당 원본·job 접근 권한 | 200 {"parse_job_ref":"pj-1","status":"succeeded","stage":"persisting","knowledge_revision_ref":"kr-1","scan_report_ref":"scan-1","render_integrity_ref":"render-check-1","quality_status":"review_required","privacy_status":"clear"}. job 성공은 변환 저장까지만 의미합니다. |
| POST /smb/v1/parse_jobs/{id}/cancellations | 접수자·운영 권한+If-Match. {"reason":"자료 철회"} | 202 {"parse_job_ref":"pj-1","status":"running","cancellation_requested_at":"2026-11-06T07:10:00Z","pending_child_refs":["parser-attempt-1"]}. 실제 중지·늦은 결과의 격리·비용·정리를 확인한 뒤 terminal 상태로 기록합니다. |
| GET /smb/v1/knowledge_revisions/{id} | 변환 자료 조회 역할 | 200 {"knowledge_revision_ref":"kr-1","source_revision_ref":"ksr-1","content_hash":"content-hash-1","content_artifact_ref":"af-parse-1","layout_manifest_ref":"layout-1","quality_status":"review_required","privacy_status":"clear","index_status":"not_indexed"}. 원본-변환 비교에 필요한 허용 참조만 반환합니다. |
| POST /smb/v1/knowledge_revisions/{id}/corrections | 교정 권한자. {"base_content_hash":"content-hash-1","corrected_artifact_ref":"af-corrected-2","correction_diff_ref":"diff-1","reason":"원본 표의 단위·행 귀속 교정"} | 201 {"knowledge_revision_ref":"kr-2","parent_revision_ref":"kr-1","content_hash":"content-hash-2","quality_status":"unreviewed","privacy_status":"unchecked","index_status":"not_indexed"}. 기존 변환·index·검토를 덮거나 자동 승계하지 않습니다. |
| POST /smb/v1/knowledge_revisions/{id}/reviews | 정책상 검토자·검증 서비스. {"content_hash":"content-hash-2","review_policy_ref":"review-ko@1","quality_decision":"accepted","privacy_decision":"clear","check_result_refs":["cell-unit-check-1","privacy-check-1"]} | 201 {"review_ref":"krev-2","review_revision":1,"quality_status":"accepted","privacy_status":"clear","accepted_scope_manifest_ref":"quality-scope-1"}. 각 축의 권한·원본/변환 hash·검사 범위·증거를 검사합니다. 모델의 자기 평가만으로 수용하지 않습니다. |
| GET /smb/v1/knowledge_reviews/{id} | 검토 결과를 볼 수 있는 역할 | 200 {"review_ref":"krev-2","knowledge_revision_ref":"kr-2","content_hash":"content-hash-2","quality_status":"accepted","privacy_status":"clear","reason_codes":[],"check_result_refs":["cell-unit-check-1","privacy-check-1"]}. 검사하지 않은 표·형식을 전체 수용한 것처럼 표시하지 않습니다. |
| POST /smb/v1/knowledge_sources/{id}/withdrawals | 자료 소유·철회 권한자+If-Match. {"reason":"공급자 자료 사용 중단"} | 202 {"status":"withdrawn","revision":3,"acl_revision":2,"new_reads_blocked":true,"affected_snapshot_refs":["kns-1"],"cleanup_job_refs":["cleanup-1"]}. 현행 새 읽기·모델 재입력·인용·다운로드를 차단하고 과거 감사·삭제 범위는 별도 처리합니다. |
| POST /smb/v1/index_jobs | 색인 권한자·서비스. {"knowledge_revision_refs":["kr-2"],"review_refs":["krev-2"],"indexing_profile_ref":"index-ko@1","expected_acl_revisions":{"ks-1":1}} | 202 {"index_job_ref":"ij-1","status":"queued","stage":"validating","input_manifest_hash":"manifest-hash-1"}. 품질·privacy·현재 권한·embedding 목적지와 입력 범위를 고정합니다. |
| GET /smb/v1/index_jobs/{id} | 해당 자료·index job 접근 역할 | 200 {"index_job_ref":"ij-1","status":"succeeded","corpus_version_ref":"cv-1","index_generation_ref":"ig-1","verification_receipt_ref":"index-proof-1"}. 실제 generation의 item/hash 대조와 Odoo 등록이 끝나야 성공입니다. |
| POST /smb/v1/index_jobs/{id}/cancellations | 접수자·운영 권한+If-Match. {"reason":"교정본으로 교체"} | 202 {"status":"running","cancellation_requested_at":"2026-11-06T07:12:00Z"}. old job의 늦은 generation을 자동 활성화하지 않고 정리·잔여 상태를 남깁니다. |
| GET /smb/v1/corpus_versions/{id} | 자료·검색 정책의 허용 역할 | 200 {"corpus_version_ref":"cv-1","manifest_hash":"manifest-hash-1","knowledge_revision_refs":["kr-2"],"index_generation_ref":"ig-1","item_count":12,"currently_usable":true}. 현재 ACL이 바뀌면 허용된 metadata만 반환하고 사용 가능 범위를 재판정합니다. |
| POST /smb/v1/knowledge_snapshots | 지식 수용 권한자. {"corpus_version_ref":"cv-1","knowledge_revision_refs":["kr-2"],"review_refs":["krev-2"],"scope_manifest_ref":"scope-knowledge-1"} | 201 {"knowledge_snapshot_ref":"kns-1","version_no":1,"snapshot_hash":"knowledge-hash-1","corpus_version_ref":"cv-1"}. 정확한 자료·review·corpus 대응과 현재 권한 검사. 운영 배치에 즉시 반영하지 않습니다. |
| GET /smb/v1/knowledge_snapshots/{id} | snapshot과 연결 자료의 현재 조회 역할 | 200 {"knowledge_snapshot_ref":"kns-1","snapshot_hash":"knowledge-hash-1","corpus_version_ref":"cv-1","currently_usable":true,"blocked_source_count":0}. 불변 내용과 현재 사용 가능 상태를 구분하며 철회 자료의 본문을 과거 hash로 열지 못하게 합니다. |

등록→artifact 검사→원본 revision→parse job→변환 비교·교정→품질/privacy 검토→index job→corpus version→KnowledgeSnapshot이 정상 생성 경로입니다. 실제 데이터 준비가 된 snapshot만 배치 후보에 연결하고 ReleaseRecord의 bundle 평가·적용을 거칩니다. 자료 원문·권한·변환·index의 어느 단계가 불명인지 사용자 화면에서 구분할 수 있어야 합니다.

### 6.8 검색·claim·feedback API

| 메서드·경로 | 허용 호출자·요청 예시 | 응답·상태·근거 계약 |
|---|---|---|
| POST /smb/v1/retrieval_profiles | 검색 설정 권한자. {"profile_key":"store-knowledge","name":"매장 지식 조회"} | 201 {"retrieval_profile_id":"rp-1","current_version_ref":null}. 논리 profile만 생성하며 검증된 version 없이 운영 실행하지 않습니다. |
| GET /smb/v1/retrieval_profiles/{id} | 해당 검색 설정 조회 역할 | 200 {"retrieval_profile_id":"rp-1","current_version_ref":"rpv-1","active":true}. 실행은 current 포인터가 아닌 명시한 불변 version을 고정합니다. |
| POST /smb/v1/retrieval_profiles/{id}/versions | 설정·평가 권한자+If-Match. {"retrieval_mode":"standard","candidate_limit":30,"rerank_limit":10,"max_rounds":1,"max_model_calls":0,"timeout_ms":5000,"coverage_policy_ref":"lookup-policy@1","evaluation_ref":"profile-eval-1"} | 201 {"retrieval_profile_version_ref":"rpv-1","version_no":1,"profile_hash":"profile-hash-1"}. 수치는 설명 예시이며 전역 품질 보장 아님. 경계·예산·단위·평가·허용 목적지 검사 후 불변 저장합니다. |
| GET /smb/v1/retrieval_profile_versions/{id} | 해당 설정 조회 역할 | 200 {"retrieval_profile_version_ref":"rpv-1","profile_ref":"rp-1","retrieval_mode":"standard","profile_hash":"profile-hash-1","coverage_policy_ref":"lookup-policy@1"}. 실제 적용 값·모델/profile·한도의 허용 metadata를 반환합니다. |
| POST /smb/v1/retrieval_runs | 지식 조회가 허용된 사용자·worker·시험 서비스. {"goal_ref":"g-1","knowledge_snapshot_ref":"kns-1","retrieval_profile_ref":"rpv-1","query":"상품 A의 보관 조건은?","requested_scope_manifest_ref":"scope-query-1"} | 202 {"retrieval_run_ref":"rr-1","status":"queued","evidence_status":"candidate"}. 신원·점포·배치 slot·현재 ACL·query 한도·예산과 실제 요청 범위를 검사합니다. 사용자 임의 corpus·index namespace를 받지 않습니다. |
| GET /smb/v1/retrieval_runs/{id} | 해당 run·근거를 읽을 수 있는 역할 | 200 {"retrieval_run_ref":"rr-1","status":"succeeded","evidence_status":"candidate","coverage_status":"not_applicable","candidate_evidence_refs":["re-1"],"requested_scope_manifest_ref":"scope-query-1","effective_scope_manifest_ref":"scope-effective-1","processed_count":1,"blocked_count":0,"usage_kind":"reported"}. 실행 성공과 cited·전수 완전성은 별개입니다. |
| GET /smb/v1/retrieval_evidence/{id} | 해당 run·source의 현재 내용 조회 역할 | 200 {"evidence_ref":"re-1","evidence_status":"candidate","knowledge_revision_ref":"kr-2","source_locator":{"kind":"table_cell","page":1,"table_ref":"table-1","row_key":"상품A","column_key":"보관조건"},"snippet":"허용된 범위의 실제 변환 내용","content_hash":"evidence-hash-1"}. 현행 접근·목적지·크기·잘림·원본 귀속을 확인하고 raw URL·숨겨진 문서 metadata를 반환하지 않습니다. |
| POST /smb/v1/retrieval_runs/{id}/cancellations | 요청자·운영 권한+If-Match. {"reason":"질문 철회"} | 202 {"status":"running","cancellation_requested_at":"2026-11-06T07:15:00Z","pending_child_refs":["read-child-1"]}. 자식 실제 종료·usage 확인 뒤 cancelled로 전환하며 이미 사용한 비용을 0으로 지우지 않습니다. |
| POST /smb/v1/evidence_claims | 응답 작성 worker·허용 사용자. {"runtime_run_ref":"run-1","text_revision_ref":"txt-1","answer_span":{"start":0,"end":14,"offset_unit":"unicode_codepoint"},"claim_kind":"direct","retrieval_run_refs":["rr-1"],"candidate_evidence_refs":["re-1"]} | 201 {"claim_ref":"cl-1","status":"candidate","revision":1}. 실제 text revision·span 범위·자료 접근과 run 문맥을 검증합니다. 입력 status·supported 선언은 받지 않습니다. |
| GET /smb/v1/evidence_claims/{id} | 응답·claim·자료의 현재 접근 역할 | 200 {"claim_ref":"cl-1","revision":2,"status":"cited","current_verification_ref":"cb-1","currently_usable":true,"citation_refs":["cite-1"]}. 과거 인용 감사와 현재 사용 가능성을 구분하며 권한 밖 본문·URL은 반환하지 않습니다. |
| POST /smb/v1/evidence_claims/{id}/verifications | 신뢰된 근거 판정 서비스·지정 검증자+If-Match. {"verification_policy_ref":"citation-policy@1","evidence_refs":["re-1"],"source_selector_refs":["selector-1"],"requested_scope_manifest_ref":"scope-query-1"} | 201 {"verification_ref":"cb-1","claim_status":"cited","revision":2,"binding_results":[{"evidence_ref":"re-1","result":"supported"}]}. source·단위·행열·조건·현재 ACL을 직접 대조합니다. 미충족은 insufficient와 정확한 이유이며 모델의 cited 요청을 그대로 저장하지 않습니다. |
| POST /smb/v1/feedback_cases | 해당 결과의 feedback 권한자. {"runtime_run_ref":"run-1","claim_ref":"cl-1","feedback_kind":"incorrect_attribution","comment":"금액은 같지만 다른 상품 근거입니다."} | 201 {"feedback_case_ref":"fb-1","status":"submitted","revision":1}. 제출은 정답 확정·지식 수정·자동 재실행이 아닙니다. 원문·개인정보 허용 범위를 검사합니다. |
| GET /smb/v1/feedback_cases/{id} | 접수자와 허용 triage/검증 역할 | 200 {"feedback_case_ref":"fb-1","status":"candidate","revision":3,"candidate_refs":["kr-3"],"evaluation_refs":[],"release_refs":[]}. 실제 수용 단계와 남은 미검증을 구분합니다. |
| POST /smb/v1/feedback_cases/{id}/triages | 검토 권한자·등록 평가 서비스+If-Match. {"classification":"source_attribution","evidence_refs":["cl-1","selector-1"],"reason":"다른 상품 행에 연결됨"} | 200 {"status":"triaged","revision":2,"triage_ref":"ft-1"}. source/변환/검색/판단/도구/환경/단순 선호를 구분합니다. |
| POST /smb/v1/feedback_cases/{id}/candidates | 해당 교정·제작 권한자+If-Match. {"candidate_refs":["kr-3"],"evaluation_plan_ref":"eval-plan-1"} | 200 {"status":"candidate","revision":3}. 기존 교정 revision·patch 참조와 접근권한을 확인합니다. feedback 문장을 지식 본문에 직접 붙이지 않습니다. |
| POST /smb/v1/feedback_cases/{id}/evaluations | 평가 결과 수신 서비스+If-Match. {"candidate_refs":["kr-3"],"evaluation_refs":["eval-knowledge-1"]} | 200 {"status":"evaluated","revision":4,"evaluation_outcome":"pass"}. 동일 candidate/hash·기준선·정상/실패·실제/대역 근거를 확인합니다. 실행 종료만으로 pass가 아닙니다. |
| POST /smb/v1/feedback_cases/{id}/closures | 해결 검토 권한자+If-Match. {"outcome":"resolved","release_refs":["rel-knowledge-1"],"post_release_evidence_ref":"after-knowledge-1"} | 200 {"status":"closed","revision":5,"closure_reason":"검증한 지식 배치와 실제 근거 확인"}. resolved는 필요한 accepted Release와 결과 근거가 있어야 합니다. 중복·범위 밖 거절은 별도 outcome·이유·연결 사건을 요구합니다. |

direct claim은 실제 문구·값·단위·대상·조건의 귀속을, derived claim은 등록된 계산·각 피연산자·원본·반올림을, exhaustive claim은 요청 범위의 coverage와 누락을 확인합니다. 검증 API가 대상 텍스트나 index의 내용으로 임의 명령을 실행하지 않습니다. 후보 점수·그럴듯한 답변·같은 숫자만으로 supported/cited를 기록하지 않습니다.

재검색·profile 변경·교정본 수용은 새 run·새 version입니다. 이미 생성한 claim의 원래 근거를 최신 자료로 조용히 바꾸지 않습니다. source 철회 뒤 과거 인용을 볼 수 있는 감사 권한과 새 응답·모델 입력으로 사용할 권한을 구분합니다. 열람자가 새 자료를 볼 권한을 잃으면 claim·artifact·다운로드의 응답도 현재 권한으로 다시 제한합니다.

feedback closure의 outcome=resolved는 실제 수용된 교정·평가·필요한 Release와 적용 후 결과를 요구합니다. outcome=rejected는 status=rejected와 근거를, outcome=duplicate는 status=closed와 canonical_case_ref를 반환하며 제품 문제가 해결됐다는 뜻으로 집계하지 않습니다.

### 6.9 자연어 제작·patch·JSON 교환 API

| 메서드·경로 | 허용 호출자·요청 예시 | 응답·변경 경계 |
|---|---|---|
| GET /smb/v1/agent_definitions/{id}/draft_revisions/{revision} | 해당 초안·이력 조회 권한자 | 200 {"draft_revision_ref":"dr-2","revision_no":2,"parent_revision_ref":"dr-1","schema_version":2,"definition_hash":"definition-hash-2","definition_artifact_ref":"af-definition-2"}. exact 과거 정의와 현재 draft head를 구분하고 비밀·운영 binding을 내보내지 않습니다. |
| POST /smb/v1/agent_definitions/{id}/authoring_sessions | 제작자. {"mode":"suggest_only","scope_policy_ref":"author-scope@1"} | 201 {"authoring_session_ref":"as-1","status":"active","revision":1,"definition_ref":"ad-1","current_draft_revision_ref":"dr-2"}. 현재 권한·허용 도구·모델·자료 범위를 교집합으로 고정합니다. apply_within_scope는 유효한 별도 초안 적용 위임을 요구합니다. |
| GET /smb/v1/authoring_sessions/{id} | 해당 제작 session 접근 권한자 | 200 {"authoring_session_ref":"as-1","status":"active","revision":1,"mode":"suggest_only","current_request_ref":"ar-1"}. 제작 대화와 운영 Goal의 thread를 혼용하지 않습니다. |
| POST /smb/v1/authoring_sessions/{id}/closures | session 소유·관리 역할+If-Match. {"reason":"편집 종료"} | 200 {"status":"closed","revision":2,"unfinished_request_refs":["ar-1"]}. 신규 요청 접수는 닫지만 기존 request가 자동 취소·적용 취소됐다고 표시하지 않습니다. 필요 시 각 request 취소 경로를 사용합니다. |
| POST /smb/v1/authoring_sessions/{id}/requests | 현재 제작 권한자. {"request_kind":"edit_scope","instruction":"선택한 지식 노드의 검색 구성을 바꿔 주세요.","base_draft_revision":2,"base_definition_hash":"definition-hash-2","allowed_scope":{"node_ids":["knowledge-1"],"change_kinds":["node_config"]},"authoring_profile_ref":"author-ko@1"} | 202 {"authoring_request_ref":"ar-1","status":"queued","revision":1,"base_draft_revision_ref":"dr-2","allowed_scope_ref":"scope-author-1"}. 지침·base·scope·한도·현재 위임을 검증하고 durable 접수 뒤 모델 실행합니다. |
| GET /smb/v1/authoring_requests/{id} | 해당 제작 요청·근거 조회 역할 | 200 {"authoring_request_ref":"ar-1","status":"succeeded","revision":3,"workflow_patch_ref":"wp-1","patch_status":"validated","validation_refs":["wv-1"],"usage_kind":"reported","applied_draft_revision_ref":null}. 후보 생성 종료와 초안 적용·게시·운영 적용을 따로 표시합니다. |
| POST /smb/v1/authoring_requests/{id}/cancellations | 요청자·운영 권한+If-Match. {"reason":"수정 요청 중지"} | 202 {"status":"running","cancellation_requested_at":"2026-11-06T07:20:00Z","already_applied_draft_revision_ref":null,"pending_child_refs":["author-run-1"]}. 새 모델·자동 적용 차단과 실제 종료를 구분하고 늦은 사용량·이미 적용한 revision을 보존합니다. |
| POST /smb/v1/workflow_patches | 제한된 제작 runner·import 서비스. {"authoring_request_ref":"ar-1","base_draft_revision":2,"base_definition_hash":"definition-hash-2","operations":[{"op":"test","path":"/nodes/1/id","value":"knowledge-1"},{"op":"replace","path":"/nodes/1/config/retrieval_profile_ref","value":"rpv-2"}]} | 201 {"workflow_patch_ref":"wp-1","revision":1,"status":"proposed","candidate_definition_hash":"definition-hash-3"}. request·서버 scope와 연산을 검사해 후보만 저장합니다. 모델이 validation·scope·권한·hash를 스스로 승인할 수 없습니다. |
| GET /smb/v1/workflow_patches/{id} | definition·patch 조회 역할 | 200 {"workflow_patch_ref":"wp-1","revision":2,"status":"validated","base_draft_revision":2,"base_definition_hash":"definition-hash-2","candidate_definition_hash":"definition-hash-3","operations":[{"op":"test","path":"/nodes/1/id","value":"knowledge-1"},{"op":"replace","path":"/nodes/1/config/retrieval_profile_ref","value":"rpv-2"}],"validation_refs":["wv-1"]}. node·field·edge별 diff와 영향도는 서버가 exact base에서 계산합니다. |
| POST /smb/v1/workflow_patches/{id}/validations | 제작자·제한 제작 서비스+If-Match. {"candidate_definition_hash":"definition-hash-3","validation_kinds":["scope","compile","simulated_test"],"fixture_refs":["fx-author-1"]} | 202 {"workflow_validation_ref":"wv-1","status":"queued","candidate_definition_hash":"definition-hash-3"}. 등록된 검사·fixture·effect_mode=simulated와 현재 자료 정책을 적용합니다. 임의 runner·명령·운영 credential은 받지 않습니다. |
| GET /smb/v1/workflow_validations/{id} | 해당 자산·검증 근거 조회 역할 | 200 {"workflow_validation_ref":"wv-1","status":"succeeded","result":"valid","candidate_definition_hash":"definition-hash-3","compilation_report_ref":"cp-2","test_run_ref":"tr-author-1","actual_boundary":{"model":"simulated","effects":"simulated"}}. compile·smoke·의미·실제 모델 시험의 수행 범위를 각각 보존합니다. |
| POST /smb/v1/workflow_patches/{id}/applications | 현재 초안 적용 권한자 또는 유효한 apply_within_scope 서비스+If-Match. {"expected_draft_revision":2,"base_definition_hash":"definition-hash-2","candidate_definition_hash":"definition-hash-3","validation_refs":["wv-1"]} | 201 {"workflow_patch_ref":"wp-1","status":"applied","draft_revision":3,"draft_revision_ref":"dr-3","application_receipt_ref":"app-1"}. definition+patch 잠금 아래 현재 base·범위·취소·위임·검증 검사 후 새 revision+포인터+영수증 원자 저장. 같은 patch 재적용은 같은 결과. |
| POST /smb/v1/workflow_patches/{id}/reversions | 되돌림 권한자+If-Match. {"expected_draft_revision":3,"reason":"이전 초안으로 복원"} | 201 {"workflow_patch_ref":"wp-1","status":"reverted","draft_revision":4,"draft_revision_ref":"dr-4","reversion_receipt_ref":"rev-1"}. 현재 head가 적용 직후 revision일 때만 안전한 새 revision으로 복원합니다. 후속 편집이 있으면 409 reversion_conflict. 게시·운영은 바꾸지 않습니다. |
| POST /smb/v1/agent_definitions/{id}/imports | 제작자+If-Match. {"artifact_ref":"af-export-1","base_draft_revision":4,"source_schema_version":2,"import_policy_ref":"workflow-import@1"} | 201 {"workflow_patch_ref":"wp-import-1","status":"proposed","validation_report_ref":"import-check-1","requires_rebinding":true}. dry run·schema·범위·참조 대응을 수행해 후보만 생성. v1이면 명시 migration_policy_ref와 불변 보고서가 필수이며 자동 적용하지 않습니다. |
| POST /smb/v1/agent_definitions/{id}/exports | export 권한자. {"draft_revision_ref":"dr-4","export_policy_ref":"portable-workflow@1"} | 201 {"artifact_ref":"af-export-1","schema_version":2,"exported_definition_hash":"export-hash-1","source_definition_hash":"definition-hash-4","manifest_ref":"export-manifest-1","omitted_binding_paths":["/deployment_bindings"]}. 고정 초안 또는 게시 자산 중 하나를 명시합니다. 운영 binding·비밀·고객 원문 제외와 재연결 필요 항목을 표시합니다. |

제작 모델의 접수·응답·연산에는 [JSON Patch](https://www.rfc-editor.org/rfc/rfc6902)와 [JSON Pointer](https://www.rfc-editor.org/rfc/rfc6901)의 의미를 적용하되 허용 부분집합을 사용합니다. 모든 연산을 복사한 후보에 순서대로 적용해 검사하고 실패 시 일부만 원본에 남기지 않습니다. path의 escape를 풀어 검사한 뒤 node ID·typed binding과 현재 scope를 재확인합니다. JSON 중복 key·알 수 없는 연산·프로토타입/실행 경로를 해석하는 우회 입력을 거절합니다.

suggest_only의 모델 응답은 application 권한이 아닙니다. apply_within_scope도 같은 applications 서비스를 현재 제작 위임·base·scope·검사 조건으로 호출하며 별도 저장 우회를 두지 않습니다. 같은 HTTP 키의 재접수는 같은 job/영수증을, 새 HTTP 키의 동일 patch 적용은 이미 생성한 draft revision을 반환합니다. base가 달라지면 412 또는 409 patch_base_changed로 차단하고 입력·제안을 보존합니다. 다른 사람의 변경을 지우는 자동 merge·rebase는 초기 범위에서 제공하지 않습니다.

apply_within_scope의 정상 위임은 session 생성 시 mode·allowed_scope·scope_policy_ref·valid_until·limits를 명시하는 경로입니다. 서버는 현재 제작자의 실제 편집 권한과 유한한 기간·호출/비용·변경량·필수 검사 정책을 대조하고 application_authorization과 감사 영수증을 session과 함께 저장합니다. 생성 응답·session 조회에 draft_application_authorization_ref와 허용 범위를 반환합니다. 점주 업무 Delegation을 초안 권한으로 재사용하거나 모델의 요청문으로 위임을 만들지 않습니다. session closure는 이후 자동 application 권한을 철회하며 이미 적용한 revision을 복원하지 않습니다. 남은 제안의 명시적 수동 적용은 그 시점의 별도 제작 권한·base·검사를 다시 통과해야 합니다.

export 과정에서 private binding을 제외하면 exported_definition_hash와 source_definition_hash가 다를 수 있습니다. 이 차이를 숨기지 않고 변환·제외 manifest로 연결합니다. 원문 export hash만으로 현재 고객·도구·자료 권한을 인정하지 않으며 import의 재연결·컴파일·시험·게시·Release가 정상 경로입니다.

### 6.10 artifact·텍스트·다운로드·삭제 API

| 메서드·경로 | 허용 호출자·요청 예시 | 응답·접근·보존 계약 |
|---|---|---|
| POST /smb/v1/artifacts/upload_intents | 업로드가 허용된 사용자·서비스. {"artifact_kind":"source","file_name":"매뉴얼.pdf","mime_type":"application/pdf","byte_size":120000,"purpose_ref":"knowledge-registration"} | 201 {"artifact_ref":"af-upload-1","status":"allocated","upload_instructions":{"method":"PUT","upload_url":"https://upload.example.invalid/scoped-object","required_headers":{"Content-Type":"application/pdf"}},"expires_at":"2026-11-06T07:30:00Z"}. URL은 형식 예시입니다. 서버가 제한된 저장소 지침을 UI에만 발급하고 로그·모델에는 복사하지 않습니다. |
| POST /smb/v1/artifacts/{id}/upload_completions | 해당 upload intent 소유자. {"upload_receipt_ref":"store-upload-1","declared_hash":"hash-original-1"} | 202 {"artifact_ref":"af-upload-1","status":"uploaded","scan_status":"pending","inspection_job_ref":"inspect-1"}. 실제 storage generation·bytes·hash와 검사를 확인한 뒤 ready/quarantined를 기록합니다. 업로드 완료는 파싱 성공이 아닙니다. |
| GET /smb/v1/artifacts/{id} | 현재 artifact·상위 원문/Goal 접근 권한자 | 200 {"artifact_ref":"af-upload-1","status":"ready","scan_status":"passed","content_hash":"hash-original-1","byte_size":120000,"mime_type":"application/pdf","validation_receipt_ref":"inspect-proof-1"}. 생성 파일의 내용 검증·quality 상태는 별도이며 raw URL·저장 키는 반환하지 않습니다. |
| POST /smb/v1/artifacts/registrations | 등록된 renderer·검증·내부 저장 서비스 전용. {"storage_receipt_ref":"stored-docx-1","producer_ref":"document_renderer@1","input_manifest_ref":"document-inputs-1","output_hash":"generated-hash-1","validation_receipt_ref":"docx-check-1"} | 201 {"artifact_ref":"af-generated-1","status":"ready","artifact_kind":"generated"}. 허용 storage와 실제 bytes·생산 도구·입력/출력 대응을 조회합니다. model이 filename/URL만 제출해 파일을 생성한 것으로 기록할 수 없습니다. |
| POST /smb/v1/artifacts/{id}/download_tickets | 해당 자료·목적의 현재 다운로드 권한자. {"purpose_ref":"source-review","parent_context_ref":"kr-1"} | 201 {"download_ticket_ref":"dt-1","download_endpoint":"/smb/downloads/dt-1","expires_at":"2026-11-06T07:25:00Z"}. 다운로드 시에도 현재 권한·철회·보존 상태를 확인합니다. ticket은 권한 확대나 비밀 없는 영구 링크가 아닙니다. |
| GET /smb/downloads/{ticket} | ticket에 결합된 현재 사용자·목적·parent context | 200 또는 206의 허용 파일 bytes. 만료·철회·privacy·객체 generation을 검사하며 사용자 filename으로 임의 경로를 만들지 않습니다. Content-Type·Content-Disposition·범위 요청·활성 HTML 표시를 안전하게 처리하고 재인증 없이 타 사용자에게 양도할 수 없게 합니다. |
| POST /smb/v1/artifacts/{id}/deletion_requests | 소유·삭제 정책 권한자+If-Match. {"reason":"자료 사용 종료","retention_policy_ref":"retention-source@1"} | 202 {"deletion_request_ref":"adr-1","status":"queued","access_blocked_at":"2026-11-06T07:22:00Z"}. 일반 새 읽기를 차단하고 원본·사본·index·평가·백업·법적 보존을 대조합니다. 요청 접수를 전체 물리 삭제로 표시하지 않습니다. |
| GET /smb/v1/artifact_deletion_requests/{id} | 해당 삭제·감사 조회 권한자 | 200 {"deletion_request_ref":"adr-1","status":"succeeded","deleted_copy_count":3,"retained_copy_reasons":["필수 거래 근거 최소 보존"],"evidence_refs":["delete-proof-1"]}. 범위·예외·완료 근거를 함께 표시하며 현재 정책의 최소 감사 참조는 별도 유지합니다. |
| POST /smb/v1/text_revisions | 신뢰된 runtime projector·renderer. {"runtime_run_ref":"run-1","text_artifact_ref":"af-answer-1","text_hash":"text-hash-1","source_dependency_manifest_ref":"text-sources-1"} | 201 {"text_revision_ref":"txt-1","offset_unit":"unicode_codepoint"}. 실제 run·artifact·내용을 대조해 불변 응답 revision을 등록합니다. 이 행 생성은 claim·Goal 성공 판정이 아닙니다. |
| GET /smb/v1/text_revisions/{id} | 해당 응답·artifact·근거를 현재 읽을 수 있는 역할 | 200 {"text_revision_ref":"txt-1","text_hash":"text-hash-1","offset_unit":"unicode_codepoint","text":"허용된 응답 본문","source_dependency_manifest_ref":"text-sources-1"}. 정의된 크기 안의 실제 revision을 반환합니다. 자료 철회·privacy 때문에 본문을 제공할 수 없으면 403/정책상 withheld이며 몰래 본문·span을 바꾸지 않습니다. |

download_endpoint는 제품의 인가 경로입니다. 실제 스토리지 signed URL을 사용하면 동일 목적·짧은 기간·최소 객체 권한을 적용하되 이미 발급된 원격 URL의 즉시 철회를 보장하지 않습니다. 즉시 철회가 필수인 자료는 제품 프록시의 매 요청 인가·범위 다운로드로 전달합니다. renderer의 파일 읽기·다운로드와 모델 입력 전송은 각각 권한과 보존 정책을 검사합니다.

## 7. 이벤트·outbox·inbox 전달 계약

### 7.1 이벤트 envelope

다음은 신규 내부 이벤트 형식의 설계 예시입니다. 외부 제공자의 웹훅 형식을 대신하지 않습니다.

~~~json
{
  "event_id": "event-example-1",
  "event_type": "operation.state_changed",
  "schema_version": 1,
  "aggregate": {
    "type": "operation",
    "id": "operation-example-1",
    "revision": 3
  },
  "occurred_at": "2026-11-06T07:02:00Z",
  "causation_ref": "dispatch-example-1",
  "correlation_ref": "goal-example-1",
  "payload": {
    "goal_ref": "goal-example-1",
    "status": "unknown",
    "reservation_state": "held",
    "next_reconcile_at": "2026-11-06T07:15:00Z"
  }
}
~~~

고객 라우팅 문맥은 인증된 채널에서 확인합니다. payload의 tenant_id를 보고 DB를 선택하지 않습니다. 예시의 status는 현재 상태 변경 알림이지 소비자에게 그 상태를 임의로 쓰라는 명령이 아닙니다. 소비자는 필요한 권한으로 aggregate를 다시 읽습니다.

### 7.2 전달과 처리

1. 생산자는 업무 변경과 outbox 삽입을 같은 Odoo 트랜잭션에서 commit합니다.
2. dispatcher는 대기 행을 짧게 claim하고 lease_epoch를 저장합니다. SKIP LOCKED와 부분 인덱스를 사용할 수 있으나 구체 구현은 Odoo cursor·ORM cache 계약으로 검증합니다.
3. 전달은 적어도 한 번 일어날 수 있습니다. 네트워크 수준 exactly-once를 약속하지 않습니다.
4. 소비자는 inbox의 event_id+consumer_name으로 중복을 검사합니다. 업무 처리 결과와 소비 완료를 가능한 같은 저장소 트랜잭션에 남깁니다.
5. runtime checkpoint와 Odoo inbox가 분리된 경우 먼저 checkpoint 영속 결과를 기록하고 확인 가능한 result_ref로 ack합니다. ack 유실은 재전달 후 같은 checkpoint/event 참조로 확인합니다.
6. 모든 페이지·이벤트를 무조건 도착 순서로 적용하지 않습니다. aggregate_revision의 누락·역전은 원본 재조회로 복구합니다.
7. 반복 실패는 원인·다음 시도·처리 기한을 남기고 격리합니다. 격리는 데이터 삭제나 성공 ack가 아닙니다.

이벤트 최소 유형은 goal.created/changed/cancelled, delegation.revoked, operation.state_changed, source_event.validated/quarantined, projection.applied/failed, reconciliation.completed, agent_version.published입니다. 이벤트 타입·schema_version을 대장으로 관리하고 소비자가 모르는 버전은 격리·조회 fallback을 사용합니다.

### 7.3 Connector와 Odoo 사이 손실 복구

제공자 수신 ack는 원문을 내구성 있게 보존한 뒤 반환합니다. 제공자 timeout 기준 안에 모든 Odoo 반영을 기다려야 한다고 가정하지 않습니다. 원문 저장 성공 후 전달 실패면 수신 저장소에서 재전달하고, Odoo commit 후 ack 유실이면 projection_receipt를 조회해 같은 효과를 확인합니다.

source event·표준 사실·원장 반영의 hash와 대응키를 따로 둡니다. 원문 hash는 변조 확인에 유용하지만 같은 거래의 여러 정상 수정본을 구별하는 업무 ID를 대체하지 않습니다. cursor 갱신은 중간 페이지 실패를 숨기지 않으며 재조회 중 동일 환불·판매는 기존 projection_key로 연결합니다.

## 8. 감사·보존·조회 보안

- 감사는 누가·언제·어느 자원을·어떤 위임·revision으로 바꿨는지 남깁니다. DB 관리자나 Factory Agent에게 일반 사용자의 변경 이력 삭제 기능을 제공하지 않습니다.
- 로그에는 Authorization, lease_token, 제공자 access/refresh token, 고객 연락처를 출력하지 않습니다. 연결·실행·첨부도 고객별 접근을 검사합니다.
- trace 내용은 실제 허용 입력·응답·도구·상태의 근거입니다. 비공개 사고과정을 저장 요구사항에 포함하지 않습니다.
- trace 수신 성공, 필요한 span/도구 결과 존재, 내용 검토 완료를 별개 상태로 관리합니다. 원장·화면과 대조하지 않은 실행을 검증 완료로 승격하지 않습니다.
- raw·trace 참조에는 보존기한·분류·접근 로그를 둡니다. 만료 시 원문·내보낸 사본·평가 fixture의 연결도 처리합니다. 회계·불명 효과의 필수 근거는 승인된 최소 보존 형태로 유지합니다.
- 검색 인덱스·캐시·다운로드 링크도 같은 고객 경계를 적용합니다. 파일 경로·버킷 키를 API 인자로 받아 임의 파일을 읽지 않습니다.
- 제품 사건을 Factory에 내보내도 운영 원장 변경권·고객 자격 증명을 함께 보내지 않습니다. Factory의 기존 camelCase 객체는 adapter 내부에서 유지하고 제품 계약은 snake_case로 변환합니다.

### 8.1 v0.2의 자료·후보·제작 접근 재검사

source·artifact·본문·검색 후보·claim·feedback·초안·검증·다운로드의 존재와 접근을 각각 검사합니다. scope manifest의 전체 blocked/skipped 수는 내부 대조 근거입니다. 일반 조회자가 현재 알 수 없는 문서의 제목·존재·제외 개수를 추론하지 못하게 해당 값은 null과 metadata_hidden 사유 또는 인가된 요약으로 제한합니다. 운영·감사 역할에도 목적별 접근을 적용합니다. 0건과 비공개를 같은 값으로 표시하지 않습니다.

현재 source 철회·ACL·privacy 차단과 최신 품질 검토의 사용 금지 결정은 과거 snapshot·인용보다 우선합니다. 기존 review를 삭제하지 않고 새 검토·현재 projection·관련 outbox를 저장합니다. 재검색·인용·모델 입력·파일 다운로드와 배치 활성화에서 이를 다시 검사합니다. 교정본이 생겨도 과거 snapshot의 자료를 몰래 바꾸지 않으며 필요한 경우 이전 내용의 새 사용을 막고 새 snapshot·bundle로 명시적 이행합니다.

제작 초안·instruction·patch·test fixture에도 분류·보존·삭제·현재 권한을 적용합니다. 모델의 “이 필드를 허용해 달라”는 설명, 가져온 JSON의 시스템 지시, feedback의 정답 선언은 권한이 아닙니다. 원격 URL·참조를 따라가며 임의 네트워크·내부 파일을 읽지 않고 등록된 자료·도구·목적지로만 해석합니다.

### 8.2 사용량과 실행 완료의 종류

신규 API의 usage_kind는 reported/estimated/unavailable입니다. reported는 provider·CLI가 보고한 사용량이고 실제 청구 확인이 아닙니다. 기록에는 reporting_source, 모델/profile·가격 기준일, 입력·출력·캐시·재시도·자식 사용량과 billing_evidence_ref의 유무를 구분합니다. 부모 합계와 자식 leaf를 이중 합산하지 않습니다. 현재 Factory의 Usage.costKind는 adapter에서 명시적으로 대응하고 기존 camelCase를 변경하지 않습니다.

answer_final, stream_closed, run_finished, job.status=succeeded, patch.status=applied, AgentVersion 게시, Release accepted, Goal succeeded는 별도 사실입니다. 브라우저 재접속·응답 유실·trace 지연 때문에 모델·파서·실제 업무 효과를 다시 실행하지 않습니다. event_sequence·cursor·불변 결과·현재 서버 상태로 누락을 대조합니다.

## 9. 마이그레이션·복원·배포 호환

### 9.1 최초 설치

1. 지원 Odoo 버전·모듈 조합, DB·filestore·runtime 저장소 위치를 기록합니다.
2. 신규 확장 모델·제약·ir.access·서비스 역할을 모듈 설치로 생성합니다. Agent worker가 테이블을 자동 생성·수정하지 않습니다.
3. 고객·회사·점포·창고 매핑과 통화·단위 규칙을 검증합니다.
4. 사용 가능한 제공자 기능 snapshot과 첫 원천 샘플을 등록합니다.
5. source inbox·projection·outbox를 격리된 자료로 검증한 뒤 읽기 경로부터 개방합니다.
6. 금액 예약·전송·대사·철회 검사가 통과한 도구만 변경 기능을 엽니다.

### 9.2 버전 업그레이드

Odoo 모듈의 pre/post/end 마이그레이션 구조를 사용하되 실제 버전의 실행 순서를 확인합니다. 초기 배포는 가능한 expand → backfill → 검증 → 전환 → 후속 축소 순서입니다. 새 필드를 먼저 optional로 추가하고 자료를 채운 다음 제약을 강화합니다. 기존 unknown Operation·예약·outbox를 삭제하거나 기본값으로 성공 처리하지 않습니다.

| 변경 | 필수 계약 |
|---|---|
| Goal/Operation 필드 추가 | 이전 reader가 무시할 수 있는지, 새 필드의 기본 의미가 안전한지 확인합니다. |
| 상태·waiting_reason 추가 | API·worker·화면·이벤트 소비자의 미지원 상태 처리부터 배포합니다. |
| 도구 입력·결과 변경 | 새 tool version 발급. 진행 중 Operation은 기존 payload·계약을 유지합니다. |
| AgentVersion 변경 | 신규 Goal은 새 버전, 기존 Goal은 기록된 버전을 유지하거나 명시한 안전 경계에서 옮깁니다. |
| 통화·단위 변경 | 과거 사실을 새 정밀도로 재해석하지 않습니다. 변환 규칙·차이·효력 시점을 기록합니다. |
| Connector 원천 schema 변경 | 기존 raw_ref를 보존하고 새 parser version으로 재현합니다. 재투영은 동일 사업 사실 키를 유지합니다. |
| checkpoint 형식 변경 | 실행기 지원 migration·읽기 호환을 확인합니다. Odoo 원본과 Operation 대사 후 재개합니다. |
| 인덱스·제약 추가 | 기존 중복·불일치 검출 보고서를 먼저 확인하고 암묵 삭제로 UNIQUE를 통과시키지 않습니다. |

기존 PostgreSQL·운영 규모에서 인덱스 생성의 잠금·시간을 측정합니다. CREATE INDEX CONCURRENTLY 등은 일반 모듈 트랜잭션과의 제약이 있으므로 지원 운영 절차를 따로 검증합니다. 이 문서의 SQL을 그대로 마이그레이션에 붙이지 않습니다.

### 9.3 백업·복원과 코드 롤백

Odoo DB와 filestore는 같은 복원 시점으로 취급합니다. runtime DB·raw/trace·Connector 전달 상태는 저장소별 복원 시점과 watermark를 기록합니다. 분산 snapshot이 완전히 원자적이었다고 표현하지 않습니다.

복원 후에는 외부 변경 dispatch를 잠근 상태에서 이전 lease를 무효화하고 새 epoch를 발급합니다. restored Operation 중 dispatched/unknown을 제공자와 먼저 대사합니다. 이미 보낸 발주·결제·발송은 DB를 과거로 돌려도 취소되지 않습니다. Odoo 문서·provider_request_id·projection_receipt·cursor를 대조한 뒤 신규 변경을 허용합니다.

코드 롤백이 schema를 되돌려 읽을 수 없는 상태면 자동 롤백을 수행하지 않습니다. 이전 버전과의 읽기 호환 또는 검증된 전진 수정 경로를 선택합니다. 외부 거래의 보상·원장 정정은 별도 업무 권한과 증거로 처리합니다.

## 10. 개발 인수 게이트와 문서 간 고정 계약

### 10.1 결정론·통합 인수

| ID | 검증할 실패 | 필수 결과 |
|---|---|---|
| D01 | 다른 고객·회사·점포 ID 삽입 | 조회·검색·첨부·변경 모두 권한 밖 자료를 노출하지 않습니다. |
| D02 | 같은 Idempotency-Key·다른 body | 409. 기존 자원·원장·예약은 변하지 않습니다. |
| D03 | 동시 예산 3만원+3만원, 잔여 5만원 | 한 요청만 준비되며 예약 합계가 한도를 넘지 않습니다. |
| D04 | prepare 후 위임 철회 | 신규 dispatch 거절. 이미 전송된 결과 대사는 허용합니다. |
| D05 | 같은 Goal에 과거 epoch worker | lease_fenced. 새 외부 효과가 생기지 않습니다. |
| D06 | dispatch 저장 전후 worker 사망 | 기존 Operation으로 복구하며 중복 주문을 만들지 않습니다. |
| D07 | 외부 수락 후 응답 유실 | unknown·예약 유지. 기존 요청 조회로 confirmed/rejected를 판정합니다. |
| D08 | Goal 수정과 완료 판정 경합 | 과거 revision 증거만으로 succeeded가 되지 않습니다. |
| D09 | 동일 부분취소 반복·순서 역전 | 확정 취소 한 번, 통화 합계 일치. 임의 합산·삭제 없음. |
| D10 | 원장 commit 뒤 ack 유실 | 같은 projection_receipt를 조회하고 새 전표·출고를 만들지 않습니다. |
| D11 | runtime checkpoint만 성공·Odoo 미확정 | 원본을 재조회하며 완료를 추정하지 않습니다. |
| D12 | outbox 전달·consumer ack 실패 | 재전달해도 업무 효과와 실행 회차가 늘지 않습니다. |
| D13 | 만료·철회 사용자의 응답 재조회 | 멱등 캐시·다운로드·검색도 현재 권한으로 거절합니다. |
| D14 | restore 후 예전 worker·미확인 거래 | 과거 lease 차단·외부 대사 후 신규 실행을 엽니다. |
| D15 | trace 수신·내용 일부 누락 | 검증 완료 승격 금지. 관측 때문에 외부 거래를 재실행하지 않습니다. |
| D16 | Odoo HTTP 동시성 재시도 | DB 원본·예약·outbox 중복 없음. handler 재실행으로 외부 호출하지 않습니다. |
| D17 | 배치 v2로 시작한 Goal을 배치 v3 활성화 후 재개 | 원래 thread·v2 snapshot 설정을 유지합니다. v3의 입력 mapping을 소급 적용하지 않고 현재 철회·ACL은 즉시 반영합니다. |
| D18 | artifact ready·parse succeeded이지만 품질 미수용 | 검색·snapshot·cited·운영 배치로 자동 승격하지 않습니다. |
| D19 | quality accepted·privacy blocked 또는 restricted 목적지 불일치 | 색인·모델 입력·본문·다운로드를 정책으로 차단합니다. |
| D20 | 숫자는 맞지만 단위·행열·조건·glyph 의미가 틀림 | 원본·렌더·변환 대조와 review_required/insufficient. 원장 효과 근거로 수용하지 않습니다. |
| D21 | 변환 교정 후 기존 corpus·snapshot 조회 | 새 revision·review·index·corpus·snapshot, 과거 hash·근거 보존. 재색인 전 최신인 것처럼 표시하지 않습니다. |
| D22 | 외부 index 생성 뒤 Odoo 등록/응답 유실 | 같은 job·input hash·generation receipt로 복구하며 중복 generation·snapshot 활성화를 막습니다. |
| D23 | 검색·인용·다운로드 사이 ACL 철회 | 과거 snapshot·claim·ticket으로 우회하지 않습니다. 권한 밖 본문·제목·제외 건수도 노출하지 않습니다. |
| D24 | top-k 10건으로 전체 목록 요청에 응답 | 요청/실효 manifest·처리/누락·coverage로 불완전을 표시합니다. 후보 10건을 complete로 선언하지 않습니다. |
| D25 | 같은 값·다른 상품/기간의 출처 | claim binding이 원문·대상·단위·조건을 대조해 cited 승격을 거부합니다. |
| D26 | 파생 계산·부정 질문·전수 결론 | 각 피연산자·등록 계산·단위·전체 범위 근거를 검사하며 없으면 insufficient입니다. |
| D27 | emoji·한글·결합문자가 있는 답변 인용 | exact text_revision과 Unicode codepoint 반개구간·UI UTF-16 변환이 일치합니다. |
| D28 | feedback에 정답·긍정 평가를 바로 제출 | submitted/triaged 기록, 지식·기억·원장 즉시 수정 없음. 교정·평가·필요 Release 후 해결 수용. |
| D29 | 같은 base에서 동료가 초안을 먼저 저장 | 오래된 patch 적용 차단, 입력·후보 보존. 다른 사람의 변경을 지우지 않습니다. |
| D30 | 동일 patch 적용 응답 유실·새 HTTP 키 재요청 | 같은 적용 영수증·DraftRevision 1개. HTTP 키와 patch 적용 중복 방지를 구분합니다. |
| D31 | JSON Pointer escape·범위 밖 node·금지 core 변경 | 실제 path·node ID·scope·서버 정책으로 차단합니다. 일부 연산만 원본에 남지 않습니다. |
| D32 | authoring 취소와 늦은 모델/검증 결과 경합 | 새 자동 적용 차단·실제 종료·기존 적용 revision·usage 보존. request 종료를 적용 취소로 오표시하지 않습니다. |
| D33 | 적용 뒤 후속 편집이 있는 상태의 되돌림 | reversion_conflict. 새 base의 역변경을 검증하며 과거 revision 번호·운영 자산을 덮지 않습니다. |
| D34 | literal `{{...}}`, typed reference, v1 import | literal 보존·reference 타입 검사·명시 migration 보고서. 문자열 자동 파싱·조용한 노드 삭제 없음. |
| D35 | import/export의 비밀·운영 binding·크기·미지원 node | 허용된 JSON data만 수용, 제외 manifest·재연결·검증 필요. export를 실행 권한으로 쓰지 않습니다. |
| D36 | 생성 완료·다운로드 버튼은 있으나 파일 내용·표가 틀림 | 실제 bytes·도구/input/output·본문·단위·필수 형식 검증 실패를 표시합니다. |
| D37 | 지식만 교체한 Release와 오래된 배치 후보 | AgentVersion hash 유지·새 candidate_bundle_hash 검사, 새 snapshot/profile로만 허용 활성화. 진행 Goal은 원래 snapshot 유지. |
| D38 | 일부 읽기 실패·iterate 5개 중 3개·unknown 항목 | NodeResult partial/blocked/unknown과 누락·cursor·상한·같은 Operation 대사. run 종료를 전체 성공으로 쓰지 않습니다. |
| D39 | 삭제 요청 뒤 검색·평가·checkpoint·백업 사본 잔류 | 새 접근 차단·사본 manifest·실제 삭제/필수 보존 범위·영수증을 구분합니다. |
| D40 | answer final 뒤 output·usage·claim·종료 지연 | event_sequence·정확한 text revision과 서버 조회로 재접속, 답변 종료·run 종료·Goal 상태를 구분합니다. |

금액·상태·중복 검사는 결정론과 실제 DB 통합으로 먼저 확인합니다. 이후 실제 제품 API·worker·모델·도구·Odoo 문서·화면을 연결하고 trace 수신과 내용 대조를 수행해야 Agent 동작을 인수합니다. 통과한 SQL·API 검사 개수를 제품 목표 달성 수치로 합산하지 않습니다.

### 10.2 다른 문서가 맞춰야 할 계약

1. Goal.status는 active/waiting/succeeded/failed/cancelled이며 waiting_reason은 별도입니다.
2. Operation.status는 prepared/dispatched/confirmed/rejected/unknown/aborted입니다. unknown 예약은 유지합니다.
3. Odoo Goal·Operation이 업무 원본, 고객별 runtime DB checkpoint가 재개 원본입니다.
4. identity·tenant·Odoo DB·실제 권한은 서버가 결정합니다. 입력 context는 신뢰하지 않습니다.
5. 신규 변경 직전에 최신 위임·Goal revision·Odoo lease_epoch를 검사합니다.
6. 금액은 currency+amount_minor 문자열, 수량은 Decimal 문자열+uom_ref입니다.
7. 원문 bytes는 고객별 raw 저장소, Odoo source.event는 검증·표준 자료·참조입니다.
8. 원장 반영+projection_receipt+Odoo outbox는 원자 commit입니다. 다른 저장소와 분산 ACID를 약속하지 않습니다.
9. 사건 ID, 원천 거래 ID, 멱등 요청키, 사업 행동 semantic_key, 원장 projection_key는 목적이 다릅니다.
10. 현재 Factory의 ready, 배포 완료, 기존 업무 복구, 사업 목표 달성은 다른 사실로 기록합니다.
11. Goal은 불변 deployment_snapshot_ref를 고정합니다. 활성화의 snapshot·hash·active_ref·release_ref·outbox는 같은 Odoo commit이며 snapshot은 현재 권한 검사를 대체하지 않습니다.
12. 지식 원본·변환/교정·검토·index generation·corpus·snapshot은 각각의 불변 참조를 연결합니다. quality_status·privacy_status·index_status를 하나의 성공 불리언으로 합치지 않습니다.
13. retrieval profile/version·요청 범위·실효 범위를 고정하고 candidate/insufficient/cited와 coverage를 분리합니다. cited는 신뢰된 claim/span 검증이며 Goal 성공이 아닙니다.
14. 자연어 제작·JSON·canvas·import는 같은 DraftRevision/patch/컴파일 경로를 사용합니다. workflow schema v2의 literal/reference를 명시하고 v1은 승인된 migration 보고서로만 이행합니다.
15. patch 적용·되돌림은 새 불변 초안과 영수증의 원자 변경입니다. request succeeded·모델 자기 검사·smoke 결과는 게시·배포·업무 인수와 다릅니다.
16. source_kind별 agent_asset_hash와 candidate_bundle_hash를 구분합니다. 지식 slot/profile 변경도 실제 배치 묶음의 새 평가·위임·Release를 요구합니다.
17. usage_kind는 reported/estimated/unavailable이며 실제 청구 확인과 구분합니다. 부모 합계·자식 사용량·실행 반복을 이중 합산하지 않습니다.

## 11. 소스 근거와 구현 전 확인 사항

현재 소스를 읽어 확인한 근거입니다. 신규 설계의 실행 성공을 증명하는 자료는 아닙니다.

- [버전 선언](/C:/Users/aquap/Desktop/odoo/odoo/release.py:19): 20.0·최소 실행 환경 기준입니다.
- [접근 제어 모델](/C:/Users/aquap/Desktop/odoo/odoo/addons/base/models/ir_access.py:66), [권한 합성 설명](/C:/Users/aquap/Desktop/odoo/odoo/addons/base/models/ir_access.py:499): 새 보안 자료의 기준입니다.
- [회사 일치 검사](/C:/Users/aquap/Desktop/odoo/odoo/orm/models.py:3351), [ORM 접근 검사](/C:/Users/aquap/Desktop/odoo/odoo/orm/models.py:3443): 모델·도구의 서버 검증 기준입니다.
- [웹 모델 호출](/C:/Users/aquap/Desktop/odoo/addons/web/controllers/dataset.py:28), [JSON-2 공개 메서드 호출](/C:/Users/aquap/Desktop/odoo/addons/rpc/controllers/json2.py:48): 기존 경로와 신규 /smb/v1을 구별합니다.
- [bearer 인증](/C:/Users/aquap/Desktop/odoo/odoo/addons/base/models/ir_http.py:319), [HTTP CSRF 검사](/C:/Users/aquap/Desktop/odoo/odoo/http/dispatcher.py:248): 새 JSON route의 인증·CSRF를 인수해야 하는 이유입니다.
- [HTTP 재시도](/C:/Users/aquap/Desktop/odoo/odoo/http/retrying.py:23), [commit·rollback 콜백](/C:/Users/aquap/Desktop/odoo/odoo/sql_db.py:554): 외부 효과를 재시도 트랜잭션에서 분리하는 근거입니다.
- [예약 작업 잠금](/C:/Users/aquap/Desktop/odoo/odoo/addons/base/models/ir_cron.py:333), [POS UUID 고유 제약](/C:/Users/aquap/Desktop/odoo/addons/point_of_sale/models/pos_order.py:338): 재사용 가능한 패턴이며 모든 Connector의 exactly-once 증거는 아닙니다.
- [제약·인덱스 형식](/C:/Users/aquap/Desktop/odoo/odoo/orm/table_objects.py:88), [통화 반올림·비교](/C:/Users/aquap/Desktop/odoo/odoo/addons/base/models/res_currency.py:286): 실제 모델 선언과 금액 변환 시 대조합니다.

구현 착수 전에는 지원 Odoo 버전, 정밀 정수 필드 지원, 신규 JSON route의 CSRF·인증 적용, 제공자 멱등·조회 기능, 고객별 runtime 격리, 원천 조회 기간·취소 유형을 확인해야 합니다. 이 문서 작성에서 코드·설치·DB·모델·네트워크 상태를 변경하거나 실행 검증하지 않았습니다.
