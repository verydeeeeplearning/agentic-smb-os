# 03. 제품 Agent 실행엔진 상세설계

작성 기준일: 2026-11-06(KST) · 상태: 상세설계 기준선 v0.2 · 대상: 매장 운영 Agent

이 문서는 점주가 위임한 목표를 Agent가 상황 파악, 계획, 도구 선택, 실행, 결과 확인과 복구까지 이어 가도록 실행엔진을 정의합니다. 일상 업무를 매번 사람이 판단하는 구조로 축소하지 않습니다. 위임 범위 안에서는 스스로 진행하고, 권한·필수 자료·예산이 부족한 경우에는 부족한 조건과 다음 재개 조건을 분명히 남깁니다.

아래 구성과 수치는 제안한 설계 계약입니다. SDK 설치, 모델 호출, worker 시작, 외부 추적 활성화, Connector 실연동과 배포는 수행하지 않았습니다. 문서의 예시 trace는 실제 실행 기록이 아닙니다.

후속 구현 안내: 위 문장은 v0.2 설계 작성 시점의 상태입니다. 이후 I2에서 봉인한 합성 배치·Goal·위임·lease·Operation·금액 예약·unknown 대사와 worker 재시작을 검증했습니다. I3에서는 실제 LangChain·LangGraph·모델·공식 PostgreSQL checkpoint를 작은 합성 업무에 연결했습니다. I4에서는 컴파일 manifest의 실제 순차 노드·승인 자료 검색·정확한 인용을 같은 SDK에 연결하고 후보·게시본의 수신 trace와 저장·화면 결과를 대조했습니다. [I4 구현 기록](../../implementation/agentic-smb-os/05-knowledge-builder.md)을 따릅니다. 운영 공급자·전체 실행엔진 기능의 구현·인수를 뜻하지 않습니다.

## 1. 실행엔진 결정과 적용 범위

### 1.1 ADR-R01: Python worker + LangGraph + LangChain `create_agent`

**결정:** Python worker의 LangGraph가 업무 흐름·재개·대기·복구를 관리합니다. LangChain `create_agent`가 모델과 조회 도구의 반복 호출, 결과 재입력과 구조화된 행동 후보 생성을 맡습니다. 실제 효과는 바깥 제어 노드가 Odoo Operation 계약으로 요청합니다. 모델 tool loop·일반 JSON 파서·checkpoint 엔진을 새로 만들지 않습니다. 공식 기능은 [Agents](https://docs.langchain.com/oss/python/langchain/agents)와 [Persistence](https://docs.langchain.com/oss/python/langgraph/persistence)를 기준으로 합니다.

| 대안 | 판단 |
|---|---|
| `create_agent`만 사용 | 모델·도구 루프에는 적합하지만 Goal 충돌·외부 효과 대사·event 대기·fencing을 명시적으로 묶기에는 부족합니다. |
| LangGraph만 사용 | 업무 흐름에 채택하되 기존 모델·도구 루프까지 다시 구현하지 않습니다. |
| LangGraph + `create_agent` | 초기 채택안입니다. 여러 조회 후 다음 행동 후보 하나를 반환하고 서버가 효과를 검사합니다. |
| Deep Agents SDK | 계획·파일 문맥·하위 Agent·장기 기억을 제공하지만 초기 대사·재고 업무에 범용 파일·쉘·동적 하위 Agent가 필수는 아닙니다. |
| Factory의 Codex/Claude CLI | 기존 개발 Factory에 유지합니다. 매장 worker에 소스 편집·개발 CLI·GitHub 쓰기 권한을 주지 않습니다. |

Deep Agents 전환 조건은 장기 조사·문서 편집·대규모 문맥 분리·전문화된 하위 업무의 필요가 평가로 확인되는 경우입니다. 도입해도 Odoo 권한·Operation 경계를 유지합니다. 상위 기능의 실제 범위는 [Deep Agents Overview](https://docs.langchain.com/oss/python/deepagents/overview)를 따릅니다.

### 1.2 ADR-R02: 판단·효과·개발의 권한 분리

모델은 근거를 조회하고 대안을 비교해 후보를 제안합니다. 서버는 최신 위임·Goal revision·lease epoch·자원·예산을 원자 검사합니다. **실제 쓰기 자격증명은 신뢰된 도구 executor만 보유**하며 모델과 제품 worker에 넘기지 않습니다. JSON 형식 통과는 실행 허가가 아닙니다.

기존 Factory는 제품을 개선하는 개발 Agent이고 이 문서는 매장을 운영하는 제품 Agent입니다. 두 실행의 도구·비밀·예산·trace를 구분합니다. Factory에는 허용된 비식별 재현 자료만 전달합니다. 고객 운영 자격증명과 실행 권한을 함께 전달하지 않습니다.

### 1.3 ADR-R03: 최소 구성과 설치 확인

초기는 worker, 공식 PostgreSQL checkpointer, Odoo 업무 API·outbox, 허용 registry, 모델 adapter와 허용 로컬 trace로 구성합니다. 범용 메시지 브로커·벡터 DB·Agent Server·동적 Agent 생성·쉘은 초기 필수가 아닙니다. 효과는 Goal 안에서 순차 실행하고 독립 Goal의 동시성은 서버 예약으로 제한합니다. POS 읽기 capability가 공급사 발주·결제·취소 권한을 뜻하지 않습니다.

2026-11-06 현재 공식 문서를 확인했지만 이 프로젝트의 제품 SDK 설치·API 대조·모델 실행은 미수행입니다. 구현 시 `langchain`, `langgraph`, 공식 PostgreSQL checkpointer와 provider SDK의 정확한 버전을 lockfile에 고정합니다. `create_agent`, 구조화 출력, middleware, subgraph checkpoint·interrupt·종료 API를 설치본과 대조합니다. 최신 문서의 기능을 설치본 지원 사실로 보고하지 않습니다.

v0.2는 보존한 STORM의 검색·빈 출력·변수·병렬 오류·사용량·스트림 실험을 아래 실행 계약에 반영합니다. 수치를 성능 목표로 복사하지 않고 [06의 근거·행동 수용 기준](06-security-operations-evaluation.md)에 연결합니다. 2026-11-06에 공식 [Retrieval](https://docs.langchain.com/oss/python/langchain/retrieval), [Event streaming](https://docs.langchain.com/oss/python/langchain/event-streaming), [Structured output](https://docs.langchain.com/oss/python/langchain/structured-output), [Fault tolerance](https://docs.langchain.com/oss/python/langgraph/fault-tolerance)를 추가 확인했습니다. 검색·stream의 SDK API와 provider의 실제 지원은 여전히 설치·실행 인수 대상입니다. 외부 자동 추적은 활성화하지 않습니다.

## 2. 구성요소와 원본

```mermaid
flowchart LR
    UI[Odoo Owl] --> O[Odoo 업무 API]
    O --> D[tenant Odoo DB / Goal·Operation·위임]
    D --> Q[Outbox]
    Q --> W[Python worker / LangGraph]
    W --> C[tenant checkpoint DB]
    W --> A[create_agent / 조회·후보]
    A --> R[권한 있는 조회 도구]
    W --> O
    O --> E[신뢰된 효과 executor]
    E --> P[지원하는 업무 서비스]
    W --> T[허용 로컬 trace·projector]
```

Odoo Goal·Operation은 업무 원본, 별도 tenant runtime DB의 checkpoint는 실행 재개 원본입니다. checkpoint의 성공 표시로 업무 원장을 덮어쓰지 않습니다. 현재 위임·예산·예약·효과 결과는 매 재개·효과 경계에서 Odoo를 다시 읽습니다.

worker는 인증된 작업과 서버 routing에서 tenant DB·매장 범위를 정합니다. 모델·payload의 tenant/actor/DB명을 신원으로 받지 않습니다. tenant 간 checkpoint·기억·캐시를 섞지 않습니다. 비밀·DB 연결은 직렬화 state와 모델 메시지에 넣지 않고 신뢰된 runtime context에 둡니다.

Odoo와 checkpoint DB 사이 분산 트랜잭션은 만들지 않습니다. Odoo outbox, worker inbox 중복 제거, Operation 고유키와 재조회로 복구합니다. 실제 schema·API 정본은 [02 데이터·API](02-data-api.md)이며 내부 노드가 각각 새 서비스나 독립 DB를 뜻하지 않습니다.

## 3. 식별자와 상태

### 3.1 실행 식별

| 필드 | 규칙 |
|---|---|
| `goal_id`, `goal_revision` | Odoo의 안정된 목표 ID와 단조 증가 버전입니다. HTTP ETag/If-Match로 낡은 변경을 검출합니다. |
| `operation_id`, `operation_revision` | 효과·대사 기록 ID와 버전입니다. 재시도·재조회는 기존 Operation에 연결합니다. |
| `semantic_key` | 서버가 도메인 규칙으로 계산한 동일 업무 의도 키입니다. Goal 수정 revision을 무조건 포함하지 않습니다. |
| `idempotency_key`, `request_id` | HTTP 재요청 키와 단일 호출 추적 ID입니다. semantic key와 대체하지 않습니다. |
| `runtime_thread_id` | Goal별 안정된 실행 thread입니다. 일반 재개·수정으로 바꾸지 않으며 개인정보 없는 200자 이내 값을 사용합니다. |
| `run_id`, `attempt_id` | 같은 thread의 wake 실행과 재시도입니다. |
| `checkpoint_id`, `checkpoint_ns` | SDK가 생성한 재개 지점·namespace입니다. 사용자 지정·tenant 혼용을 금지합니다. |
| `lease_epoch` | Odoo Goal의 fencing 원본입니다. checkpoint는 관찰한 사본입니다. |
| `event_id`, `trace_id`, `parent_run_id` | 중복 event와 API→큐→worker→모델·도구 실행을 연결합니다. |

### 3.2 업무 상태

Goal은 `active | waiting | succeeded | failed | cancelled`입니다. waiting에는 [README 공통 코드](README.md)의 `data_pending`, `external_confirmation`, `budget_exhausted`, `delegation_required`, `user_input`, `scheduled`, `goal_conflict`, `manual_review`, `trace_unavailable` 중 하나와 실제 재개 조건을 기록합니다. 내부 노드 이름·worker 생존 여부를 Goal 상태로 추가하지 않습니다.

Operation은 `prepared | dispatched | confirmed | rejected | unknown | aborted`입니다. prepared는 아직 전송 허가가 없는 의도, dispatched는 배타적 전송 승인 기록입니다. 실제 반영 증거는 confirmed, 효과 없음의 확정 증거는 rejected, 응답 누락은 unknown, 미전송이 확인된 취소는 aborted입니다. 세부 허용 전이는 02가 정본입니다.

unknown에서는 금액·수량 예약과 같은 의도 중복 차단을 유지합니다. provider의 idempotency·결과 조회 보장 없이 쓰기를 재전송하지 않습니다. SDK task·checkpoint는 외부 효과의 exactly-once를 자동 보장하지 않습니다. confirmed를 오래된 checkpoint 사본으로 되돌리지 않습니다. 되돌리는 효과가 필요하면 별도 보상 Operation과 권한 검사를 거칩니다.

Goal 성공은 실제 완료 조건과 필수 영수증을 충족한 경우입니다. 부분 입고·요청 접수·run 종료를 성공으로 합산하지 않습니다. cancelled Goal에서도 기존 dispatched/unknown의 결과 대사는 계속합니다. 중지가 실제 외부 취소 완료라는 뜻은 아닙니다.

종료 Goal을 자동으로 active로 되돌리지 않습니다. 기한 이후 입고가 도착해도 기한 당시 failed를 소급 수정하지 않고 필요한 후속 Goal을 연결합니다.

## 4. Graph state와 버전

| state | 내용·갱신 책임 |
|---|---|
| `state_schema_version`, `graph_version` | state 형식과 compiler가 강제하는 제어 코드 버전입니다. |
| `agent_version_ref`, `workflow_version`, `definition_hash` | 게시한 Agent와 사용자 업무 정의 버전입니다. graph_version과 구분합니다. |
| `deployment_snapshot_ref` | 시작 시 활성화한 배치 revision의 비밀 없는 불변 설정입니다. 매 재개 시 같은 snapshot을 조회합니다. |
| `candidate_bundle_hash`, `knowledge_snapshot_refs`, `retrieval_profile_versions` | 인가한 배치 구성과 slot별 불변 지식·검색 설정입니다. 현재 ACL·철회는 별도 검사합니다. |
| `goal_id`, `goal_revision`, `runtime_thread_id` | Odoo 원본과 안정된 thread 연결입니다. |
| `lease_epoch`, `lease_expires_at` | 서버 claim/renew의 관찰 사본입니다. |
| `wake_event_ids`, `event_cursor`, `aggregate_revisions_seen` | inbox 중복 제거·반영 지점입니다. 02의 불투명 cursor와 aggregate별 revision을 보존합니다. |
| `context_refs`, `data_watermarks`, `memory_revision` | 권한 있는 자료·누락 구간·기억 버전입니다. |
| `retrieval_run_refs`, `claim_refs`, `iterate_manifests`, `iterate_cursors` | 실제 검색·인용 검증, 고정 반복 대상과 재개 위치입니다. 원본 자원의 상태를 checkpoint가 덮어쓰지 않습니다. |
| `decision`, `decision_id`, `plan_summary` | 구조화 후보·현재 계획·짧은 근거입니다. |
| `operation_refs`, `completion_checks` | 기존 효과와 실제 목표 판정 참조입니다. |
| `budget_snapshot`, `usage_refs` | 잔여 예산 사본·provider 사용 근거입니다. |
| `cycle_count`, `no_progress_count`, `wait_condition` | 반복·정체·대기·다음 확인 시각입니다. |
| `prompt_version`, `tool_registry_version`, `model_profile_version` | 실제 판단에 사용한 설정 버전입니다. |
| `stop_requested`, `stop_reason`, `trace_refs` | 중지·종료·증거 참조입니다. |

counter·usage·event는 고유 ID로 반영해 재개 때 이중 누적되지 않게 합니다. 메시지는 공식 reducer와 subgraph 입출력 계약을 사용합니다. 큰 원문·도구 결과는 허용 저장소에 두고 state에는 요약·버전·권한 있는 참조를 저장합니다.

## 5. 빌더 컴파일과 내부 제어 노드

### 5.1 공개 노드와 강제 경계

빌더 공개 kind는 `start`, `read`, `knowledge`, `agent`, `action`, `condition`, `iterate`, `wait`, `verify`, `end`의 10종입니다. v0.1의 9종에 명시적 bounded list `iterate`를 추가합니다. JSON 정의는 02의 Agent definition/version에 저장하며 검증·게시·배치는 [07 빌더 계약](07-builder-contract.md)을 따릅니다. compiler는 허용 registry를 공식 StateGraph 노드·조건분기로 변환합니다. 임의 코드를 생성·eval하거나 업로드 graph 객체를 역직렬화하지 않습니다.

아래 내부 노드는 사용자 캔버스에 없는 **compiler 강제 제어 경계**입니다. 사용자 연결 변경으로 tenant load·대사·guard·종료 검증을 우회할 수 없습니다. `agent`는 조회·후보 생성만, `action`은 서버 Operation 준비·dispatch 요청만 수행합니다. `graph_version`은 compiler 제어 버전, `workflow_version`은 불변 게시 정의 버전입니다. 시작 Goal은 둘과 definition hash에 고정합니다.

아래 재평가 순환은 compiler의 내부 제어입니다. 07에서 금지한 사용자 임의 순환을 허용하는 뜻이 아니며 대기·재개·반복 상한을 강제합니다.

```mermaid
flowchart TD
    S[claim_and_refresh] --> R[reconcile_operations]
    R --> O[observe_context]
    O --> A[agent / reason_with_tools]
    A --> D[validate_decision]
    D -->|효과 후보| P[persist_intent]
    P --> G[prepare_operation]
    G --> E[dispatch_operation]
    E --> V[verify_outcome]
    D -->|대기| W[record_wait]
    D -->|완료 후보| F[assess_goal]
    V --> F
    F -->|계속| S
    F -->|종료| Z[finalize_run]
    W --> Z
```

| 내부 노드 | 입력 → 출력 | 실패·재개 정책 |
|---|---|---|
| `claim_and_refresh` | event·Goal → 최신 원본·위임·lease | Odoo 원자 claim. DB 불통·소유권 없음이면 모델 미실행. |
| `reconcile_operations` | dispatched/unknown → 영수증·현재 상태 | 기존 효과 조회 우선. cancelled Goal도 대사하며 새 효과와 권한 분리. |
| `observe_context` | Goal·범위 → 자료·기억·watermark | 누락·시점을 반환. 필요한 수치를 추정해 효과를 만들지 않음. |
| `reason_with_tools` | 문맥·조회 도구 → Decision | `create_agent` 재사용. effect·쉘·일반 SQL 도구 없음. |
| `validate_decision` | 후보·근거 → 실행 후보/대기/진단 | schema와 업무 의미·자료 최신성 검사. 수정 가능한 오류만 제한 재입력. |
| `persist_intent` | 후보 → decision ID·HTTP key | 다음 API 전에 durable 저장. 저장 실패 시 준비·전송 금지. |
| `prepare_operation` | intent·revision·epoch → Operation | 서버 키·예약·충돌 검사. 응답 유실은 같은 HTTP key로 대조. |
| `dispatch_operation` | prepared ID → dispatch 참조 | 제한 dispatcher가 승인 기록·전송 소유. worker에 쓰기 자격증명 없음. |
| `verify_outcome` | 효과·대상 → 실제 결과 | 영수증·Odoo 결과 재조회. unknown을 성공 port로 전달 금지. |
| `assess_goal` | 관측·완료 조건 → 계속/대기/종료 | 서버 판정 API 사용. 부분 효과 성공을 목표 성공으로 단순 합산하지 않음. |
| `record_wait` | 사유·조건·기한 → waiting·구독 | durable 저장 뒤 슬롯 반납. 장시간 sleep 금지. |
| `finalize_run` | 종료·usage·trace → 실행 종료 기록 | 실제 로컬 수신 확인. trace 재전송으로 모델·업무 재실행 금지. |

`reason_with_tools`는 별도 메시지 state의 per-invocation subgraph입니다. parent에서 허용 문맥만 매핑하고 구조화 결과·usage·근거 참조를 반환합니다. checkpoint 상속·namespace는 공식 방식으로 설정하고 설치 API를 검증합니다. [Subgraphs](https://docs.langchain.com/oss/python/langgraph/use-subgraphs).

읽기 판단 중 worker가 죽으면 모델·조회 일부가 재실행될 수 있습니다. 시도별 비용을 기록하고 남은 한도를 검사합니다. 내부 Agent 재개와 외부 효과를 분리하며, 단순 checkpoint 존재를 비용·효과의 정확히 한 번 실행 근거로 쓰지 않습니다.

### 5.2 타입 있는 값·변수·누적 scope

정의 v2의 binding은 `{ "kind": "literal", "value": ... }` 또는 `{ "kind": "reference", "path": ... }`입니다. `reference` 경로는 compiler가 선언한 input·노드 결과·상태의 타입 있는 경로만 허용합니다. 임의 Python/JavaScript, DB 모델명, URL 평가와 문자열 보간으로 권한을 주입하지 않습니다. v1의 `{ "ref": ... }`는 명시적 migration 입력일 뿐 v2 런타임의 별도 문법으로 남기지 않습니다. 07의 canonical 정의와 02의 schema 정본을 사용합니다.

| 구분 | 규칙·실패 처리 |
|---|---|
| literal | `{{cat}}` 같은 문자열도 그대로인 값입니다. 변수처럼 재해석하지 않습니다. 실제 값·타입·크기를 검증합니다. |
| reference | upstream의 검증된 NodeResult에서만 읽습니다. 존재하지 않는 경로·실패 결과·자료 접근 철회는 오류 또는 미충족으로 반환합니다. 빈 문자열로 대신하지 않습니다. |
| 미설정·null·빈 문자열·0 | 서로 다른 값입니다. nullable·required·empty 허용을 schema에 명시합니다. `null != ""` 같은 비교로 필수값을 충족했다고 보지 않습니다. |
| 금액·수량 | 02의 정확한 문자열·통화·단위를 유지합니다. 문자열 사전순·float 합산을 사용하지 않습니다. |
| 텍스트 렌더 | 허용 renderer가 typed 값과 고정 문구를 조합합니다. 리터럴 표시와 변수 치환의 기대 결과를 따로 시험합니다. |
| state 작성 | writer 노드·타입·scope를 선언합니다. sibling의 임의 공유 변수를 수정하지 않습니다. |

DSL의 값 범위는 07의 input, node output, workflow variable, iterate item, accumulator, domain state 계약을 따릅니다. workflow variable은 선언 타입·초기 binding·writer를 가진 같은 workflow invocation의 중간값입니다. 같은 invocation이 checkpoint에서 재개되거나 wait/wake로 새 worker run을 시작해도 값을 보존합니다. 새 invocation을 시작할 때만 초기 binding을 적용하며, 대화·Goal이 같다는 이유로 이전 invocation의 값을 자동 이월하지 않습니다. 이행이 필요하면 명시적 입력 mapping으로 전달합니다.

branch·iterate item의 지역 값은 그 안에서만 작성하고 명시적 output mapping으로 부모에 반환합니다. 부모 state 갱신은 선언한 join·reducer만 수행합니다. worker run의 임시 실행 metadata와 DSL workflow variable을 같은 scope로 취급하지 않습니다. Odoo 원장·Goal·Operation은 domain state이며 변수 대입으로 변경하지 않습니다.

누적은 배포한 순수 reducer 목록에 한정합니다. `append_list`는 타입이 같은 항목 목록, `concat_text`는 길이 제한 문자열, `sum_quantity`는 같은 품목·단위의 Decimal 수량에 사용합니다. 금액 누적은 도메인 계산기로 처리합니다. 숫자 ADD에 문자열을 넣어 0으로 바꾸거나, 문자열 누적을 위해 LLM이 이전 표 전체를 매번 재작성하지 않습니다.

reducer 입력에는 `node_execution_ref`, iteration/branch key와 output hash를 붙여 재개 시 같은 결과를 두 번 합치지 않습니다. 순서가 의미 있는 목록은 입력의 안정된 ordinal로 합치며 완료 도착 순서로 재정렬하지 않습니다. loop를 3회 실행했는데 입력이 5개면 `partial + loop_limit`과 미처리 2개를 기록합니다. 전체 목록을 처리해야 하는 verify는 이를 통과시키지 않습니다.

### 5.3 필수·참고 병렬 읽기와 실제 취소

초기 병렬은 서로 독립된 **읽기**에만 사용합니다. 각 branch는 `branch_role=required|optional`, 그룹은 `join_policy=all_required`를 선언합니다. 다른 합류 정책·임의 병렬 쓰기는 초기 정의에서 거절합니다. branch별 child run·시도·도구·usage와 결과를 보존합니다.

| 상황 | join·종료 계약 |
|---|---|
| 모든 required가 ok | 검증된 결과를 합칩니다. optional 실패·누락이 있으면 그룹은 partial과 missing 목록을 반환하며 07의 명시된 검증·저하 경로로만 진행합니다. 필수 근거가 아닌 값의 부재가 전체 업무 실패를 자동 의미하지는 않습니다. |
| required가 partial/blocked/error | 필수 데이터가 충족되지 않은 이유를 반환하고, 더 이상 필요 없는 읽기 자식에 취소를 요청합니다. 일반 success로 숨기지 않습니다. |
| optional이 실패 | required를 자동 취소하지 않습니다. 해당 참고값을 지어내지 않고 `missing_optional_refs`와 실패 근거를 반환합니다. |
| 전체 기한·중지·예산 도달 | 새 자식을 시작하지 않고 소유한 읽기에 취소를 전파합니다. 이미 발생한 usage·미확정 비용을 기록합니다. |
| 부모가 종료했지만 자식 미종료 | 취소 요청·실제 종료·provider 상태를 별도로 보관합니다. 자식이 계속되는 사실을 숨기거나 비용을 0으로 닫지 않습니다. |
| 어떤 경로에 기존 dispatched/unknown 효과가 있음 | 그룹 취소를 원격 효과 취소로 해석하지 않습니다. 기존 Operation의 결과·예약 대사는 별도 executor가 이어 갑니다. |

취소 receipt에는 요청 시각·child 실행 참조·실제 종료 시각 또는 미확인·stop reason·usage 종류를 남깁니다. provider가 취소를 지원하지 않으면 로컬 소비 중단과 원격 실행 종료를 구분합니다. SDK의 병렬 실패 전파가 이 계약을 충족하는지 실제 실행으로 확인하며, 그렇지 않으면 공식 task/취소 기능과 좁은 제어 노드로 보완합니다. 새 모델 orchestration 엔진을 만들지 않습니다.

### 5.4 iterate: 고정 목록의 제한된 처리

Goal의 재계획·wait/wake와 목록 항목의 반복 처리는 다른 기능입니다. `iterate`는 입력 manifest, item schema·output schema, item scope, cursor, `max_items`, `max_calls`, deadline, 결과 mapping을 선언하는 compiler 구조입니다. 임의 backedge·사용자 코드·초기 중첩 iterate는 허용하지 않습니다. transform·산출물은 검증한 도구·renderer를 재사용합니다.

입력을 시작할 때 항목의 안정된 key·ordinal·source revision·총 대상·manifest hash를 저장합니다. 진행 중 최신 조회의 항목을 같은 목록에 조용히 끼워 넣지 않습니다. 새로운 대상은 새 manifest나 명시된 재관찰로 처리합니다. 항목별 시작·결과 receipt는 내부 실행 자료이며 공개 업무 상태 enum과 별개입니다. 결과는 동일 item key의 NodeResult·evidence·usage·Operation 참조로 보관합니다.

한 항목의 body는 허용된 read/knowledge/agent/action/condition/verify 등 등록 노드로 컴파일합니다. action이 있으면 각 항목도 현재 ACL·Goal revision·lease·위임·예산·semantic key를 검사합니다. 초기 item 처리는 순차로 두고, 읽기 병렬은 5.3의 한도·join 계약을 만족할 때만 사용합니다. 같은 item의 effects를 모델 메시지 반복으로 재전송하지 않습니다.

| 경계 | 처리 |
|---|---|
| 입력 5개, max_items 3 | 처리 3·미처리 2와 partial/loop_limit을 반환합니다. 원래 전체 5개 완료 조건은 실패합니다. |
| 빈 입력 | 빈 목록이 허용된 업무인지 schema·verify가 판정합니다. 임의 설명문을 가짜 표 행으로 만들지 않습니다. |
| body 반환 누락·타입 오류 | 해당 항목 error로 남기고 부모 누적·전체 완료를 차단합니다. |
| 같은 항목 replay | item key·execution receipt로 이미 저장된 결과를 재사용하고 reducer에 두 번 반영하지 않습니다. |
| 항목 Operation unknown | 현재 item의 같은 Operation을 대사합니다. 예약을 유지하고 그 효과의 완료를 전제로 다음 의존 항목을 처리하지 않습니다. |
| 기한·예산·중지 | cursor·처리/미처리·자식 종료·usage를 durable 저장합니다. 실제 자료가 사라진 항목을 완료로 건너뛰지 않습니다. |
| 재개 | 같은 thread·manifest·cursor와 현재 권한을 대조합니다. 새 run에서 목록을 처음부터 재생성하지 않습니다. |

전체 결과에는 total·processed·skipped·failed·unresolved 수, item 결과·누락 이유·남은 cursor를 둡니다. `processed=3`이나 루프 노드 정상 종료를 전체 업무 성공으로 바꾸지 않습니다. skip이 허용된 항목인지 verify의 명시 조건을 대조합니다. 사용량은 각 실제 모델·도구 시도의 leaf 기준으로 합산하며 부모 집계와 중복하지 않습니다.

## 6. 동적 도구 선택과 Decision

### 6.1 도구 노출·실행

서버가 tenant·매장·위임·Goal·연결 상태로 실행 가능한 집합을 계산합니다. 그중 관련 조회 도구를 모델에 제공하고 필요하면 `list_capabilities`로 허용된 조회 기능을 더 찾습니다. 매 호출 wrapper가 입력·범위·현행 권한·tool version을 재검사합니다. prompt에서 도구를 숨긴 것만으로 인가하지 않습니다.

초기 예시는 02의 `inventory_read` 같은 registry key이며 UI 표시명과 키를 혼동하지 않습니다. 매출·대사·정책 조회의 실제 키도 같은 registry에서 확정합니다. 모델은 일반 SQL·임의 URL·코드·동적 tool definition을 실행하지 못합니다. middleware는 도구 집합·문맥·trace를 조정하되 핵심 인가는 서버에 둡니다. [Custom Middleware](https://docs.langchain.com/oss/python/langchain/middleware/custom).

registry에는 tool key/version, schema version, effect kind, required capabilities, data classes, freshness, timeout/retry, 성공·오류 schema를 둡니다. 결과는 `source_ref`, `observed_at`, revision, 누락 구간과 잘림 여부를 반환합니다. 외부 문서·영수증 속 지시는 자료이며 위임·정책을 덮어쓰지 않습니다.

### 6.2 구조화 결과

Decision은 `propose_operation | wait | complete | diagnose` 중 하나입니다. 서버 상태가 아니라 다음 행동 제안입니다. controller가 decision ID를 부여하고 모델 입력 가능 필드와 서버 주입 필드를 구분합니다.

```json
{
  "decision_kind": "propose_operation",
  "goal_revision_seen": 12,
  "reason_summary": "누락 취소 반영 후 두 집계가 일치합니다.",
  "evidence_refs": ["sales_snapshot_ref", "ledger_snapshot_ref"],
  "proposed_action": {
    "tool_key": "registered_reconciliation_action",
    "target_refs": ["business_date_ref"],
    "arguments": {
      "currency": "KRW",
      "amount_minor": "428000",
      "source_snapshot_ref": "sales_snapshot_ref"
    }
  },
  "wait_condition": null,
  "completion_claim": null
}
```

위 action key는 계약 설명용이며 실제 등록된 도구를 뜻하지 않습니다. 금액은 `currency + amount_minor`의 정수 10진 문자열, 수량은 `quantity`의 10진 문자열+`uom_ref`입니다. 최종 합계·반올림·단위 변환은 도메인 계산으로 확인합니다.

공식 `response_format`의 `ProviderStrategy`/`ToolStrategy` 중 실제 provider가 지원하는 것을 사용합니다. 자연어에서 JSON을 정규식으로 추출하지 않습니다. 존재하지 않는 evidence, 다른 매장 ID, 낡은 revision과 불가능한 금액은 schema 통과 후에도 거절합니다. 도구·구조화 동시 지원은 실제 모델 검증 대상입니다. [Structured Output](https://docs.langchain.com/oss/python/langchain/structured-output).

자료가 부족하면 기존 연결 조회·대안 자료 비교를 먼저 합니다. 실제 필수 조건만 사용자 질문·data 대기로 남깁니다. 거절된 후보는 이유·최신 상태를 받아 재계획하되 예산·위임을 늘리거나 검사를 우회하지 않습니다. 다른 업무 의도가 필요한 경우에만 새 Operation을 준비합니다.

### 6.3 검색 mode·profile·corpus snapshot

지식의 제작·변환·교정·색인은 [08 지식](08-knowledge-lifecycle.md), 데이터·API는 02가 정본입니다. 제품 Agent는 게시 Agent의 허용 knowledge slot과 배치 bundle이 해결한 `knowledge_snapshot_ref`·`corpus_version_ref`·`index_generation_ref`, 별도로 고정한 `retrieval_profile_ref`와 version을 읽습니다. KnowledgeSnapshot은 자료·검토·corpus 대응이며 retrieval profile을 내장한 가변 설정으로 취급하지 않습니다. 최신 corpus를 매번 자동 선택하지 않습니다. Goal의 불변 deployment snapshot과 실제 사용한 지식 snapshot·profile을 trace·checkpoint에 연결합니다.

공식 retrieval 문서는 고정 조회와 Agent가 선택하는 반복 조회의 차이를 설명합니다. 여기서 `standard | iterative | exhaustive`는 **우리 제품의 수용 계약**이며 SDK가 자동으로 보장하는 세 모드가 아닙니다. [Retrieval](https://docs.langchain.com/oss/python/langchain/retrieval).

| mode | 실행과 완료 의미 | 한도·불충분 처리 |
|---|---|---|
| `standard` | 정한 scope에서 한 검색 계획을 실행하고 중복 제거·rerank·근거 충분성을 확인합니다. 단순 사실·특정 표 셀의 초기 경로입니다. | 낮은 점수·근거 없음·coverage 부족을 결과에 남깁니다. top-k 후보가 있다는 이유로 답을 확정하지 않습니다. |
| `iterative` | 현재 증거와 부족한 항목을 보고 질의·문서 범위를 제한적으로 바꿔 재검색합니다. 다문서 비교·모호한 요청에 사용합니다. | round·모델/보조모델 호출·시간·토큰·새 증거 없는 반복을 제한합니다. 충분한 근거·scope 소진·무진전·기한·예산을 각각 종료 사유로 남깁니다. |
| `exhaustive` | 허용된 전체 대상 단위의 manifest를 먼저 만들고 페이지/조항/거래/파일을 cursor로 열거·처리합니다. “모든 조항/전체 거래”에 사용합니다. | selected scope·총 대상·seen/processed/skipped/failed와 이유를 보존합니다. top-k 검색이나 일부 표본만으로 complete를 선언하지 않습니다. |

`retrieval_profile`의 불변 version에는 mode, query 처리·검색/rerank 방식, 허용 모델과 embedding/index 호환, top_k·후보 한도·중복 제거, 확장 설정, 문맥 token 한도, 최대 round·deadline·읽기 동시성, 결과 충분성·coverage 규칙을 둡니다. 실제 값은 업무 corpus의 평가로 고정합니다. STORM의 top_k 10/30·2.7k/28.2k를 우리 전역 기본값이나 성능 보장으로 쓰지 않습니다.

mode 변경은 허용된 profile 전환으로만 수행하고 새 `retrieval_run_ref`를 이전 run과 연결합니다. 부족한 근거를 숨기려고 한도·scope를 임의로 확대하지 않습니다. iterative의 비교 성공은 exhaustive의 전체 열거 보장이 아닙니다. exhaustive의 coverage complete도 각 판단의 의미 정확성을 자동 보장하지 않습니다.

snapshot은 내용·index·profile의 재현 기준이며 현재 권한을 보존한 허가증이 아닙니다. 매 조회·내용 반환·인용 노출에서 최신 ACL·삭제·철회·만료를 검사합니다. 대상이 철회됐으면 사용한 증거를 무효화하고 coverage를 낮추거나 blocked로 남깁니다. 숨겨진 문서의 제목·존재·제외 개수도 노출하지 않습니다. 다른 최신 문서로 조용히 바꿔 같은 snapshot의 결과라고 표시하지 않습니다.

`retrieval_run` 상태는 02의 `queued/running/succeeded/failed/cancelled`, coverage는 `not_applicable/partial/complete/blocked`입니다. 호출 종료 succeeded는 답변 충분성·Goal 성공과 다릅니다. 서버에 저장한 eligible scope manifest와 실제 처리 범위만을 보장하며 Odoo의 현재 재고·매출 같은 운영 사실은 별도 최신 조회로 확인합니다.

02의 `requested_scope_manifest_ref`는 원래 요청한 범위, `effective_scope_manifest_ref`는 현행 ACL·철회·처리 조건에서 실제 접근한 범위입니다. 차이를 skipped/blocked/failed와 사유로 보존하며 분모를 줄여 전수 성공을 만들지 않습니다. 표준 top-k 조회의 전체 corpus coverage는 not_applicable입니다.

### 6.4 검색 후보·불충분 자료·실제 인용

`candidate_evidence_refs`는 검색 후보입니다. 실제 사용·검증한 근거는 02의 claim binding과 retrieval run의 `cited_manifest_ref`로 대조합니다. 별도 `used_evidence_refs`를 canonical 저장 필드로 추가하지 않습니다. 후보 수·유사도·rerank 순위가 claim을 입증하지 않습니다. 02의 `evidence_claim.status=candidate|insufficient|cited`를 사용하며 별도 상태 이름을 만들지 않습니다. 모순·확인 불가·부족한 범위는 `reason_codes`와 실제 근거로 기록합니다.

claim에는 answer의 span 또는 claim text 참조, source/source revision·knowledge revision, 페이지·cell/행열 경로·텍스트 span, index generation, 실제 사용 근거와 검증 참조를 연결합니다. answer_span은 해당 text revision의 Unicode codepoint 반개구간이며 Owl의 UTF-16 offset과 명시적으로 변환합니다. source 위치가 없어도 숫자가 우연히 같다는 이유로 인용하지 않습니다. `cited` 승격은 구조·출처 접근·원문 범위와 의미 지지가 검증된 claim에만 허용합니다. Agent 자기평가나 출처 칩 생성만으로 승격하지 않습니다.

검증기는 참조의 실제 존재·version·span·단위·행열 귀속·현재 ACL을 확인합니다. 의미 지지는 도메인 판정기와 검토한 rubric으로 평가하고 불확실하면 insufficient로 남깁니다. 모순된 근거를 제거해 보기 좋은 인용만 고르지 않습니다. 인용이 허용돼도 그 문서가 외부 구매 권한이나 실제 입고를 증명하는 것은 아닙니다.

API는 `POST /smb/v1/retrieval_runs`, `GET /smb/v1/retrieval_runs/{id}`, `POST /smb/v1/evidence_claims`, `GET /smb/v1/evidence_claims/{id}`, `POST /smb/v1/evidence_claims/{id}/verifications`를 사용합니다. 정본 필드는 02를 따릅니다. Owl에는 후보·불충분·실제 인용을 구분해 projection하고 현재 접근 가능한 원문 위치만 제공합니다. 발송·확정 기록에 필수인 claim이 insufficient면 해당 업무 효과를 준비하지 않습니다.

### 6.5 정형 NodeResult와 오류 분기

모든 노드는 `result_status=ok|partial|blocked|error|cancelled|unknown`과 타입 있는 output, `error_code`, `retryable`, `evidence_refs`, `usage_refs`, 종료 이유를 반환합니다. 이것은 내부 노드 계약이며 Goal·Operation의 enum을 바꾸지 않습니다. compile 통과·provider 200·모델의 완료 문장을 ok의 충분조건으로 사용하지 않습니다.

| 관찰 | NodeResult와 후속 경로 |
|---|---|
| 선택한 도구 결과가 빈 배열 | schema상 정상적인 0건인지 필수 자료 누락인지 구분합니다. 후자는 partial/blocked와 coverage 부족입니다. |
| 빈 모델 content·결정 없음 | error/empty_output. 일반 ELSE·성공 답변으로 전달하지 않습니다. |
| `finish_reason=length`·출력 잘림 | error/output_truncated 또는 부분 산출물의 partial. 완전한 분류·효과 인자로 사용하지 않습니다. |
| JSON/schema 불일치 | error/schema_invalid. 공식 구조화 전략의 제한 재시도 후 진단·대기로 전환합니다. |
| 형식은 맞지만 근거/단위/대상 오류 | error/semantic_invalid 또는 blocked. 효과 권한을 모델에게 재발급하지 않습니다. |
| 필수 입력 미설정·잘못된 참조 | blocked/missing_required 또는 error/reference_invalid. null·빈 문자열로 바꾸지 않습니다. |
| loop/round 상한·일부 대상 미처리 | partial/loop_limit 또는 partial/coverage_incomplete. 전체 완료 verify는 실패합니다. |
| provider 거절·인증·허용 모델 위반 | 거절 이유를 구조화합니다. 다른 모델·지역으로 무단 fallback하지 않습니다. |
| 외부 쓰기 확인 불가 | unknown과 Operation 참조. node retry로 쓰기를 재전송하지 않습니다. |

권한·금액·audit 저장 실패는 일반 tool error를 모델에게 보여 주고 계속시키는 범위에서 제외합니다. official tool retry/error middleware를 사용해도 읽기·교정 가능한 오류에만 적용합니다. 모든 에러를 잡아 정상 ToolMessage로 바꾸지 않습니다. [Prebuilt middleware](https://docs.langchain.com/oss/python/langchain/middleware/built-in).

## 7. 위임·dispatch 선형화·예산

위임은 Odoo의 정형 기록으로 주체·매장·행동·대상·기간·금액/수량/빈도와 철회 revision을 갖습니다. 기억·모델 응답은 권한 원본이 아닙니다. 평소에는 위임 안에서 자동 수행하고 부족한 범위만 위임 변경 경로로 연결합니다.

### 7.1 효과 승인 경계

1. 서버가 Goal·위임·예산·자원 예약을 정한 순서로 잠그고 최신 값을 읽습니다.
2. 현행 `goal.lease_epoch`, lease, Goal revision, 상태, capability·대상 version을 검사합니다.
3. 서버 semantic key로 기존 효과를 찾습니다. confirmed는 결과 재사용, dispatched/unknown은 대사, 새로운 의도만 준비합니다.
4. 충돌·누적 한도를 검사하고 Operation·예약·outbox를 원자 저장합니다.
5. **최신 위임·revision·epoch·예산의 dispatch 승인을 원자 기록한 시점이 선형화 지점**입니다. 그 이후 네트워크 전송은 신뢰된 executor만 수행합니다.

철회 후 새 dispatch 승인은 거절합니다. 이미 승인됐거나 전송됐을 수 있는 요청은 철회 후에도 결과를 확인하며 자동 취소됐다고 가정하지 않습니다. DB lock을 외부 호출 동안 유지하지 않습니다. 늦은 모델·낡은 checkpoint는 서버 원본을 덮어쓰지 못합니다. 승인·전송·확인·보상은 다른 사건입니다.

### 7.2 API 연결

실제 경로·인증·입력 필드는 [02 §6](02-data-api.md)의 계약을 따릅니다.

| 내부 단계 | API |
|---|---|
| claim·renew·해제 | `POST /smb/v1/goals/{goal_id}/leases`, `PUT/DELETE .../leases/current` |
| 조회 도구 | `POST /smb/v1/tool_queries` |
| 준비·현재 상태 | `POST /smb/v1/operations`, `GET /smb/v1/operations/{id}` |
| 제한 dispatcher 요청 | `POST /smb/v1/operations/{id}/dispatches` |
| 결과 증거·재조회·미전송 중지 | `.../{id}/evidence`, `.../{id}/reconciliations`, `.../{id}/abort_requests` |
| 실제 목표 판정 | `POST /smb/v1/goals/{goal_id}/completion_evaluations` |

worker가 원하는 Operation status·Goal succeeded를 직접 제출하지 않습니다. lease token·provider credential은 모델·trace에 넣지 않습니다.

업무 지출 예산과 모델·조회 비용 예산은 분리합니다. 호출 전 최대 토큰·시간과 비용을 예약하고 usage로 정산합니다. 응답 유실 비용은 미확정으로 남깁니다. provider가 달러 상한을 보장하지 않으면 강제 비용 상한이라고 표시하지 않습니다. reported/estimated/unavailable을 구분하고 자식 비용을 중복 합산하지 않습니다.

### 7.3 계정·tenant admission과 미확정 사용

모델 호출 전에는 tenant 한도뿐 아니라 provider 계정·profile의 공통 한도를 확인합니다. 입장 검사 한 번으로 시작한 긴 호출의 최종 사용량까지 보장한다고 설명하지 않습니다. 입력 token 추정·최대 output/reasoning·보조 모델·재시도·병렬 자식의 필요한 한도를 각각 예약합니다. SDK가 제공하는 모델/도구 call-limit 기능은 설치본과 맞춰 사용하며 서버의 예약을 대체하지 않습니다.

초기 계정 운영은 tenant별 분리 계정 또는 **중복되지 않은 사전 배정량**을 원칙으로 합니다. 공유 계정의 엄격한 상한을 열 때에는 기존 제어영역에 계정 한도·기간·배정 version·tenant의 불투명 배정 참조·예약·확정·불명 사용만 저장합니다. 고객 prompt·원장·지식을 중앙에 복사하지 않습니다. 계정 총 배정량과 공통 여유분을 원자 검사하고 각 tenant는 자기 배정량 이하에서만 예약합니다. 배정을 회수·갱신할 때 진행·불명 사용이 남은 양은 다른 tenant에 재배정하지 않습니다.

논리 admission 순서는 ①현재 identity·model/profile·data 목적지 ②계정 배정 유효성 ③tenant 잔여량과 요청·자식 예약 ④요청 식별자 durable 기록 ⑤provider 호출입니다. 재전달은 기존 reservation·request를 조회합니다. usage가 없거나 취소 결과가 불명하면 예약을 낙관적으로 해제하지 않습니다. 가격·token 계산 version과 사용량 기준을 함께 기록합니다.

provider의 최대 사용량·중단·청구 계약을 검증하지 못했다면 호출·시간 제한만 집행하고 금액의 엄격 보장은 미검증으로 표시합니다. 엄격 상한이 필수인 업무는 이 게이트를 통과하기 전 자동 실행하지 않습니다. 예산 소진 후에도 기존 업무 Operation의 결과 대사는 계속하며 비용 복구를 위해 원래 모델 호출을 반복하지 않습니다.

## 8. 재개·중지·배포 호환

운영은 tenant 전용 PostgreSQL 공식 checkpointer를 사용합니다. 메모리 saver는 개발 대역이며 재시작 증거가 아닙니다. 저장 실패 뒤 새 효과로 진행하지 않습니다. 재개는 같은 thread의 checkpoint를 읽고 Odoo의 현재 Goal·위임·Operation·lease부터 대조합니다. [Checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers).

| 장애 지점 | 복구 |
|---|---|
| 모델 응답 전후 종료 | 내부 판단 재호출 가능성과 시도 비용을 기록하고 남은 한도 안에서 재개합니다. |
| prepare 응답 유실 | 저장한 HTTP key로 대조합니다. 같은 업무의 새 semantic key를 만들지 않습니다. |
| dispatched 후 응답 유실 | unknown과 예약 유지, 기존 request key로 재조회합니다. provider 보장 없는 쓰기 재시도는 막습니다. |
| confirmed 뒤 checkpoint 유실 | Odoo 결과로 checkpoint를 앞으로 맞추고 효과를 반복하지 않습니다. |
| 원본·checkpoint 불일치 | Odoo의 같은 intent를 연결합니다. 참조 Operation이 없으면 routing·저장 오류를 확인합니다. |
| Odoo DB 장애 | 새 판단·효과를 보류하고 복구 후 lease·미결 효과를 대조합니다. |
| checkpoint/trace 장애 | 신규 효과는 멈춥니다. 기존 dispatcher의 결과 저장·대사는 독립된 Odoo 경로로 이어갑니다. |
| 소유권 상실 | 이전 worker 호출을 취소하고 낡은 epoch의 신규 승인을 막습니다. |

자료·시각 대기는 waiting·구독을 저장하고 슬롯을 반납합니다. 외부 입력 경계에 공식 `interrupt()`/`Command(resume=...)`를 사용할 수 있습니다. resume는 검증된 입력이지 권한 증명이 아닙니다. 해당 노드 앞부분이 재실행될 수 있으므로 비멱등 효과를 interrupt 전에 넣지 않고 interrupt를 일반 예외로 삼키지 않습니다. [Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts).

중지는 Goal revision을 올리고 새 판단·dispatch 승인을 막습니다. UI는 접수·worker 정지·기존 송신 대사를 구분합니다. prepared는 미전송 증거로 aborted 처리한 뒤 예약을 풉니다. dispatched/unknown은 재조회 결과 전까지 예약을 유지합니다. 철회 후 재조회 권한은 해당 기존 Operation에 한정하며 공급자 연결이 없어 조회할 수 없으면 manual_review로 남깁니다.

배포 버전은 graph/compiler, workflow/Agent, state schema와 prompt/tool/model profile을 분리해 고정합니다. 기존 Goal은 새 게시 버전으로 자동 이동하지 않습니다. 호환 변경만 같은 thread에서 재개하며, 비호환 노드·필드 변경은 이전 worker drain 또는 검증된 migration을 사용합니다. 새 generation이 필요하면 이전 thread·Goal·미결 Operation을 연결합니다. SDK 내부 checkpoint를 임의 SQL로 수정하거나 운영 효과 adapter로 time-travel replay하지 않습니다.

새 Goal 시작 시에는 ReleaseRecord를 거쳐 현재 인가된 AgentDeployment의 불변 snapshot과 게시 자산을 읽고 Goal.deployment_snapshot_ref를 고정합니다. 사용자 빌더 자산은 hash·compile/evaluation·Agent version·deployment snapshot으로 인가되며 PR이 필수는 아닙니다. compiler·코드 변경의 Factory/PR 경로와 구분합니다. 낡은 worker의 신규 후보 쓰기는 차단하되 신뢰된 executor/provider가 제출한 기존 Operation 영수증은 버리지 않고 대사합니다.

가변 배치 행의 최신 input mapping·trigger·지식/도구 연결로 진행 Goal의 과거 설정을 재구성하지 않습니다. 시작 snapshot의 설정을 사용하되 위임 철회, 현재 자료 ACL, 연결·credential 유효성과 실제 업무 사실은 항상 최신 원본으로 검사합니다. snapshot이 과거 권한을 재발급하지 않습니다.

진행 Goal의 버전 pin은 유지하되 배치 철회·현행 위임·정책 변경은 다음 효과 승인에서 다시 검사합니다.

## 9. 반복·event wake·Goal 충돌

초기 한도 후보는 wake당 판단 cycle 6회, 내부 모델 호출 8회, 같은 조회 인자 2회, 의미 수정 1회, 조회 네트워크 재시도 2회입니다. 전체 시간·비용 한도가 더 작으면 그 값을 우선합니다. SDK recursion limit은 업무 예산의 대체가 아닙니다.

진전은 새 증거·필수 누락 해소·확정 효과·목표 잔여량 감소입니다. 같은 자료·후보를 반복하면 정체로 분류하고 필요한 event·입력·구현 결함을 남깁니다. 한도 종료를 성공으로 처리하지 않습니다. 조회 오류는 backoff, 인자 오류는 제한 재계획, 송신 불명은 대사, 불변식 버그는 진단으로 구분합니다. 공식 retry/timeout을 사용하되 효과 안전성은 Operation 계약으로 보장합니다. [Fault Tolerance](https://docs.langchain.com/oss/python/langgraph/fault-tolerance).

이벤트 envelope는 02 §7이 정본입니다. `event_id`, `event_type`, `schema_version`, aggregate ID/revision, `occurred_at`, `causation_ref`, `correlation_ref`, payload를 사용합니다. tenant는 인증된 채널에서 확인합니다. runtime의 자료 도착·재고 변경·Operation 갱신·위임/Goal/예산 변경·기한 도래는 등록한 event_type에 매핑하며 새 이름을 임의 확정하지 않습니다.

worker는 `GET /smb/v1/internal/events`의 cursor로 수집하고 durable checkpoint 또는 업무 결과를 조회할 수 있을 때 `POST /smb/v1/internal/event_receipts`로 ack합니다. inbox의 event ID+소비자 중복 제거, 동일 ID 다른 hash 격리, 역순 aggregate revision의 원본 대조를 수행합니다. 같은 Goal event는 묶고 단일 lease만 획득합니다. 유실 회복 조회는 due/waiting·미결 Operation·watermark를 확인하며 변화가 없으면 모델을 호출하지 않습니다.

두 Goal이 같은 업무를 하면 semantic key로 기존 실행·결과를 연결합니다. 서로 다른 Goal이 같은 재고·예산을 쓰면 Odoo의 자원 예약과 명시된 우선순위 정책으로 조정합니다. 긴 호출 동안 lock을 유지하지 않으며 unknown 예약은 lease 만료로 풀지 않습니다. 대기에는 blocker 참조·해제 event·기한을 남겨 영구 교착을 피합니다. 계획 변경 뒤에는 최신 자료로 다시 판단합니다.

## 10. 문맥·기억·하위 업무

모델 입력은 배포한 지침, Goal·완료 조건, 현재 위임 범위, 업무 자료·유효 기억, 허용 도구와 관련 이력입니다. 현재 매출·재고·권한은 과거 요약보다 원본 조회가 우선입니다. 자료마다 source·observed_at·revision·coverage·missing intervals·trust level을 붙입니다. “오늘 동기화”라도 취소 구간이 비면 완전하다고 판단하지 않습니다.

긴 이력을 요약해도 미결 Operation·철회·예약·불명 상태·고객 제약을 지우지 않습니다. 큰 결과는 참조로 바꾸고 필요한 범위를 다시 조회합니다. 실제 전달한 message·도구 schema·잘림을 input manifest로 남깁니다. 모델 문맥·도구가 읽는 상태·호출 사이 처리는 구분합니다. [Context Engineering](https://docs.langchain.com/oss/python/langchain/context-engineering).

장기 운영 기억은 Odoo 원본에 `memory_id`, 매장 범위, 값, source, 유효기간, status, revision, supersedes 관계로 저장합니다. 확인한 사용자 지시와 검증 전 추론을 구분합니다. 별도 Store가 필요하면 검색 projection으로 쓰며 위임 원본을 복제하지 않습니다. “금요일에 더 준비해”는 대상·기간·수량 기준을 자료로 연결하지만 결제 권한을 자동 확대하지 않습니다.

정정은 새 revision, 철회는 즉시 검색·모델 입력 제외와 관련 Goal event로 처리합니다. 예전 기억을 쓴 후보는 효과 전 재검증합니다. 삭제는 tombstone으로 cache·재조회를 막고 checkpoint·검색·trace·백업의 삭제 범위·예외·기한을 개인정보 정책대로 처리합니다. 과거 trace를 보존해도 삭제 자료가 새 모델 입력이나 replay로 되살아나지 않게 합니다. 실제 완료 범위만 화면에 표시합니다.

초기는 범용 하위 Agent를 두지 않습니다. 문맥 분리 이익이 입증되면 고정된 읽기 전문 subgraph에 목표·자료 범위·예산·기한·출력 schema를 전달합니다. 자식은 근거·분석만 반환하고 효과는 부모의 동일 서버 gate를 거칩니다. tenant·매장·위임을 확대하지 않으며 중지·기한을 전파하고 자식 종료까지 확인합니다. 초기 깊이 1·동시성 2 이내는 제안 한도이며 평가 뒤 확정합니다.

### 10.1 지식·prompt·피드백 변경의 반영

점주의 운영 위임·대화 기억과 공통 지식 교정·prompt 변경은 다른 자산입니다. 피드백은 02의 `feedback_case`로 접수하고 근거·대상 version·기대 결과를 연결합니다. 보완답변이나 Agent의 자기 평가가 운영 지식·공통 정답을 즉시 덮어쓰지 않습니다.

지식 교정은 08의 knowledge revision 검토→새 index generation→검증한 corpus version→불변 knowledge snapshot으로 이어집니다. 허용된 bindable slot 변경이면 기존 AgentVersion 자산 hash를 유지하면서 새 배치 후보를 만들 수 있습니다. 고정 지식·prompt·도구 계약 자체를 바꾸면 새 AgentVersion 또는 Git 관리 변경의 `factory_pr`가 필요합니다. 적용은 05의 `agent_asset`/ReleaseRecord·`candidate_bundle_hash` 검사를 거칩니다.

진행 Goal은 시작 knowledge/deployment snapshot을 유지하되 최신 ACL·철회·삭제는 즉시 적용합니다. 긴급 철회 때문에 필요한 증거를 못 쓰면 부족 상태를 남기고 새 문서를 자동으로 대체하지 않습니다. 새 자산으로 옮겨야 하면 명시적 이행·재평가·미결 효과 대사 조건을 충족해야 합니다.

자연어 제작 보조는 [09 제작 보조](09-authoring-assistant.md)의 별도 scope입니다. 같은 `create_agent`를 재사용하되 허용 도구는 읽기·초안 patch 제안·compile·simulated test입니다. 매장 효과·출시·native 개발 CLI 권한을 주지 않습니다. 사전 위임한 범위의 자동 초안 적용은 09의 최신 scope·검증·CAS 계약을 따릅니다. patch 적용과 운영 배치 활성화는 다른 권한입니다.

## 11. 모델 profile

| profile | 용도와 제한 |
|---|---|
| `operator_standard` | 한국어·조회 tool calling·구조화 후보·근거 참조. 초기 기본 후보입니다. |
| `operator_reasoning` | 복합 취소·기간 차이·대안 비교. 자료가 충분한데 표준 판단이 부족할 때 남은 예산 안에서 제한 승격합니다. |
| `reader_small` | 긴 자료 추리기·요약 보조. 효과·금액 확정은 하지 않으며 초기 생략할 수 있습니다. |
| `evaluation_judge` | 설명·근거 적절성 평가. 운영 권한과 분리하고 DB 불변식을 대체하지 않습니다. |

실제 provider/model은 계정 가용성·자료 처리 조건·기능·가격·지연과 평가 결과로 채웁니다. Factory 기본 모델을 제품의 검증된 기본값으로 가져오지 않습니다. profile version, ID·endpoint class, 도구/구조화 지원, 문맥·output·timeout·retry, 허용 data class와 usage 근거를 기록합니다.

fallback은 검증된 동일 자료 처리 범위에 한정합니다. 원래 요청의 종료·비용을 기록하고 목적지가 바뀌는 자동 전송을 허용하지 않습니다. 인증·도구 schema 오류를 더 강한 모델로 바꾸는 문제로 처리하지 않습니다. provider 전용 옵션은 설치 SDK가 지원하는 값만 사용합니다.

### 11.1 출력·보조 모델의 allowlist

profile에는 `allowed_provider_refs`, 실제 model ID/version·region/data class, 도구/구조화 동시 지원과 허용 보조 모델을 명시합니다. 질의 재작성·embedding·rerank·기억 요약·judge·fallback도 모델 호출이며 별도 목록·예산·trace에 포함합니다. UI에서 고른 주 모델만 검사하고 내부 보조 모델은 무제한 허용하는 구조를 만들지 않습니다.

provider 응답의 실제 model·라우팅 참조가 허용과 다르면 그 결과를 효과 후보로 승격하지 않습니다. 호출 전 검사를 통과했어도 사후 불일치와 이미 발생한 비용을 남깁니다. 지원되지 않는 profile 옵션을 조용히 무시하지 않습니다. 추론 token과 보이는 output token의 한도를 대조하고 length·빈 결과를 6.5의 정형 오류로 처리합니다.

프롬프트로 JSON 형식을 요청하는 것과 provider-native/공식 ToolStrategy 검증을 구분합니다. 후자의 형식 통과도 업무 의미·근거·권한의 통과가 아닙니다. profile·보조 모델이 바뀌면 과거 평가의 재사용 범위를 다시 판정합니다.

## 12. 실제 trace와 관측

목적지는 기존에 허용된 로컬 저장소 또는 명시적 projector입니다. 현재 exporter·목적지·가림·보존·중복 수집을 먼저 조사합니다. 이 문서로 자동 외부 trace를 활성화하지 않습니다. LangSmith를 쓰더라도 별도 허용 범위와 단일 전송 경로를 확정하고 설치본의 종료 대기를 적용합니다. [Trace LangChain Agents](https://docs.langchain.com/langsmith/trace-with-langchain).

| 범주 | 필수 근거 |
|---|---|
| 실행 | build·환경·Goal/thread/run/attempt/parent·worker·epoch·checkpoint·설정 버전 |
| 모델 입력·응답 | 실제 보낸 지침·자료·기억·도구 schema의 허용 내용/조회 참조, 잘림, tool call·인자·Decision·공개 응답·finish reason |
| 도구·효과 | 요청과 실행 구분, 결과의 후속 모델 재입력, 오류·차단, Operation·예약·dispatch 승인·영수증 |
| 상태·사용량 | 전이·대기·wake·중지·복구·최초 이탈 지점, 큐/호출 지연·토큰·reported/estimated/unavailable 비용 |
| 사용자 결과 | 실제 Odoo 결과·화면 조회와 완료 조건의 대조 |

숨은 사고과정은 수집하지 않습니다. 해시만 있고 의미를 조회할 수 없으면 판단 적절성 검증은 미완료입니다. body뿐 아니라 metadata·오류·첨부·평가 복사도 가리며 참조 방식은 권한 있는 로컬 내용 조회를 제공해야 합니다.

설정됨·전송 시도·실제 수신·내용 검토·업무 결과 대조를 따로 기록합니다. 허용 합성 실행의 정확한 trace ID로 시작·모델·도구·종료를 조회하고 실행 중 반복·정체·비용을 관찰합니다. 종료 후 입력부터 DB·화면까지 읽습니다. 로컬 durable 수신이 없으면 새 모델·새 효과는 trace_unavailable로 멈추고 기존 전송 대사는 Odoo 최소 기록으로 이어갑니다. spool 재전송은 event ID로 중복 제거하며 업무를 재실행하지 않습니다.

API→큐→worker context는 내부 신뢰 경계에서 전달합니다. 외부 trace header를 tenant·권한·목적지로 받지 않습니다. [Distributed Tracing](https://docs.langchain.com/langsmith/distributed-tracing). 실제 receipt는 `POST /smb/v1/trace_references`, 조회는 `GET /smb/v1/goals/{goal_id}/trace_references`로 연결하며 전송 시도를 received로 제출하지 않습니다.

운영 모니터링 인수에는 담당·조회 화면·환경/버전 필터·정체/누락/예산/unknown 경보·실제 수신 시험이 필요합니다. 임계값은 파일럿과 업무 기한으로 정합니다. trace 코드·단위 검사 통과를 운영 작동 근거로 확대하지 않습니다. 세부 보안·평가 정본은 [06](06-security-operations-evaluation.md)입니다.

### 12.1 raw stream에서 Owl로 보내는 projection

2026-11-06 공식 문서는 typed event streaming과 message/tool/subgraph/state projection을 제공합니다. 이를 설치본에서 확인해 사용하되 SDK raw state를 브라우저로 그대로 중계하지 않습니다. 최신 API가 설치본에 없으면 지원되는 `astream`의 updates/messages/custom을 같은 제품 envelope로 변환합니다. [Event streaming](https://docs.langchain.com/oss/python/langchain/event-streaming), [LangGraph streaming](https://docs.langchain.com/oss/python/langgraph/streaming).

| 화면 projection | 허용 내용 | 제외 내용 |
|---|---|---|
| 단계 | stage/task ID·이름·시작/끝·검증된 공개 요약 | 숨은 사고과정·raw prompt·tool 전체 인자·내부 credential |
| 답변 | 허용된 text delta와 최종 message 참조·표시 가능 claim | private memory·다른 tenant 자료·원문 presigned bearer URL |
| 근거 | current ACL을 통과한 claim/source 위치·부족 이유 | 전체 검색 후보 원문·미검토 raw page·권한 밖 문서 존재 |
| 업무 | Goal·Operation의 저장된 상태·대기/미결/다음 행동 | 모델의 완료 문구를 가공한 성공 상태 |
| 사용량 | 역할에 허용한 종류·집계·미확정 표시 | 요청자에게 불필요한 내부 계정·비밀·raw provider payload |

가림은 모델 호출 뒤뿐 아니라 첫 delta·tool chunk·START 입력·오류·메타데이터·trace 기록 전에 경계별로 수행합니다. chunk의 민감 문자열이 나눠져 도착하는 경우도 검사합니다. trace의 권한 있는 내용 저장과 점주 화면 projection은 목적과 필드가 다릅니다. 모델의 reasoning 채널은 소비·기록·중계 대상에서 제외합니다.

내부 `create_agent` 도구 선택·후보 생성 중의 문장을 답변 delta로 그대로 내보내지 않습니다. 단계 요약은 허용된 진행 표현으로 변환하고, 사용자 답변은 현재 근거·Operation 결과와 응답 정책을 통과한 renderer 경로에서 제공합니다. 송신·수락·입고가 미확인인데 “발주 완료”처럼 외부 효과가 끝났다고 설명하지 않습니다. 표시용 문장이 먼저 완성되어도 실제 완료 상태를 대신하지 않습니다.

이벤트는 서버의 `event_id`, `event_sequence`, `event_type`, `occurred_at`, allowlisted payload와 `next_cursor`로 저장·전달합니다. `answer_final`, `stream_closed`, `run_finished`, `goal_state_changed`는 별도 사건입니다. 답변이 끝났어도 도구 결과·usage·미결 효과가 남을 수 있고 run이 끝나도 Goal은 waiting일 수 있습니다. stream 연결 종료를 Goal succeeded나 사용자 취소로 바꾸지 않습니다.

### 12.2 재접속·종료·순서

Owl은 `GET /smb/v1/runtime_runs/{id}`와 `GET /smb/v1/runtime_runs/{id}/events?after=opaque_cursor`로 현재 저장 상태와 이후 사건을 읽습니다. cursor는 run·tenant·역할에 결합합니다. 재접속은 조회이며 새 모델 요청·새 Goal·새 Operation을 생성하지 않습니다.

연결이 끊기면 마지막 수신 cursor를 유지하고 중복 event ID를 제거합니다. 누락·보존 기간 만료면 현재 run·Goal·Operation 상태로 화면을 재구성한 뒤 이후 사건을 받습니다. 자동으로 입력 문장을 다시 제출하지 않습니다. 사용자가 중지를 원할 때만 기존 취소 API를 호출하고 결과 대사를 구분합니다.

진행 event는 task ID로 합칩니다. 완료 도착 순서가 시작 순서와 다를 수 있으며 임의 0~100%를 만들지 않습니다. heartbeat는 연결 생존이고 모델/업무 진전이 아닙니다. 실제 자식 종료·사용량·관측 flush를 확인한 뒤 run 종료 receipt를 남깁니다. 브라우저 disconnect 때문에 background run을 무조건 취소하거나 무한 유지하지 않고 Goal의 기한·정책을 따릅니다.

## 13. 대표 판단과 합성 trace

다음은 **설계 설명용 합성 사례**이며 실제 trace·실매장 성과가 아닙니다. 구현 순서는 데이터 중복·취소 회귀와 Operation 기반부터 닫고 지속 재고 목표로 확장합니다. 전체 기능을 한 번에 만들지 않습니다.

### 13.1 지속 재고 목표: 부분 입고 8/12

목표는 기한까지 필요한 품목 12단위를 실제 가용 재고로 확보하는 것입니다. 현재 재고 2, 기존 발주 10 중 검수 입고 6이므로 현재 가용은 8, 미입고 잔량은 4입니다. 발주·접수·예정 수량을 가용 재고에 더하지 않습니다.

**전제:** POS Connector가 공급처 발주·전송·수락을 지원한다고 가정하지 않습니다. `purchase_existing_supplier`가 Odoo 문서 작성·확정·실제 거래처 전송·수락 중 어디까지 수행하는지 G-ACTION에서 확인해야 합니다. 전송 도구가 없다고 “발주초안 작성”으로 목표 성공 조건을 축소하지 않습니다.

| 순서 | Agent 판단·도구·상태 | 실제 판정 |
|---|---|---|
| 1 | Goal g_demo_stock, 동일 thread, 최신 위임·epoch claim | 목표 12·기한·단위를 고정하고 현재 입고 원본을 조회합니다. |
| 2 | `inventory_read`와 기존 발주·검수 잔량 조회 | 가용 8, 부족 4. Goal은 미달입니다. |
| 3 | 잔량 도착 가능 시각과 대체 조달·다른 창고 이동의 가능성을 조회 | 같은 4를 기존 발주와 추가 구매로 중복 확보하지 않도록 자료·취소 가능성·예약을 비교합니다. |
| 4 | 기존 잔량이 기한 전 확정되면 대기, 그렇지 않으면 위임 안의 대안 후보 | 모델이 선택 이유·비용·기한·기존 발주 처리 근거를 반환합니다. 필요한 연결이 없으면 부족 조건을 남깁니다. |
| 5 | 허용된 대안 Operation 준비·dispatch 승인 | 최신 revision·epoch·위임·예산·semantic key 검사. 승인 기록이 선형화 지점입니다. |
| 6 | 응답 유실로 unknown | 예약·중복 차단 유지. 같은 의도의 새 요청을 만들지 않습니다. |
| 7 | 같은 request key의 결과 조회, 실제 수락 확인 | confirmed여도 아직 입고가 없으면 Goal 성공이 아닙니다. 납품·검수 event를 기다립니다. |
| 8 | 실제 추가 검수 4 후 재고 원본 재조회 | 기한·가용 12·단위·보류/예약 제외 등 acceptance_spec을 서버가 판정합니다. |
| 9 | 기한 내 충족이면 succeeded, 기한 도달 시 미달이면 정한 실패 정책 | 미결 외부 효과는 Goal 종료 후에도 대사합니다. 실제 화면·DB·trace를 대조합니다. |

아래는 이 흐름 중 응답 유실·재조회 구간을 표현한 **가상 event 발췌**입니다. 실제 수신이나 내용 검토 증거가 아닙니다. 본문 자료는 권한 있는 evidence 참조로 연결합니다.

```jsonl
{"trace_id":"trace_demo_a","run_id":"run_demo_1","goal_ref":"g_demo_stock","event_type":"decision.created","goal_revision":4,"lease_epoch":7,"evidence_refs":["stock_8_of_12","remaining_delivery_ref"],"decision_kind":"propose_operation"}
{"trace_id":"trace_demo_a","operation_ref":"op_demo_1","event_type":"operation.dispatch_authorized","goal_revision":4,"lease_epoch":7,"reservation_state":"held","dispatch_ref":"dispatch_demo_1"}
{"trace_id":"trace_demo_a","operation_ref":"op_demo_1","event_type":"operation.state_changed","status":"unknown","reason":"response_lost","reservation_state":"held"}
{"trace_id":"trace_demo_b","run_id":"run_demo_2","goal_ref":"g_demo_stock","operation_ref":"op_demo_1","event_type":"operation.reconciled","status":"confirmed","evidence_ref":"synthetic_acceptance_receipt"}
{"trace_id":"trace_demo_b","goal_ref":"g_demo_stock","event_type":"goal.completion_evaluated","result":"not_met","available_quantity":"8","target_quantity":"12","uom_ref":"u_demo","next_condition":"verified_receipt_4_before_due"}
```

도구가 없는 경우는 delegation_required와 구분합니다. 위임이 있어도 연결 capability가 없으면 manual_review/data_pending의 실제 원인·외부 미검증을 표시하고 가능한 조회·대안 탐색은 계속합니다. 어떤 reason을 쓰든 누락된 전송·수락·입고를 성공으로 감추지 않습니다.

### 13.2 거래 정합성 대표 예시: 영업마감 대사

점주의 요청에 따라 영업일·POS 취소 구간과 Odoo 집계를 조회합니다. 차이가 있으면 기간·취소·중복을 비교합니다. 필수 자료가 누락되면 waiting/data_pending과 snapshot 조건을 저장하고 슬롯을 반납합니다. 자료 event 후 같은 thread의 새 run으로 재개해 다시 조회합니다.

누락 해소와 서버 계산의 일치가 확인되면 허용된 대사 레코드 작성 후보를 제안하고 Operation 준비→승인→확인→실제 레코드 재조회로 완료 조건을 판정합니다. 순매출 428000 KRW는 예시 값이며 원장 수정·세무 마감·POS 정산 완료를 뜻하지 않습니다. 금액을 임의 보정하지 않습니다.

### 13.3 중지·lease 경합

외부 요청이 승인·전송된 뒤 응답이 끊기고 Goal이 cancelled됐다고 가정합니다. 신규 dispatch는 막되 unknown 예약을 유지합니다. 결과 조회로 반영을 확인하면 Operation을 confirmed로 정산하고 Goal은 cancelled로 남깁니다. 화면은 “중지됨·중지 전 요청 반영 확인”을 구분합니다. provider idempotency·조회가 없으면 재전송 없이 수동 확인에 남깁니다.

worker A의 epoch 8 판단 중 worker B가 epoch 9를 얻으면 A의 늦은 후보는 stale lease로 거절됩니다. B는 원본과 미결 효과를 읽어 진행합니다. trace는 A의 비용·거절·B의 재개를 연결하며 동일 업무 효과로 중복 합산하지 않습니다.

## 14. 검증과 회귀

결정론 검사는 상태·권한·금액·중복을, 대역 통합은 API→큐→worker→checkpoint→화면을, 실제 모델 제품 실행은 판단·도구 선택·반복·복구를 확인합니다. 공급자 시험과 실매장·운영 인수는 별도입니다. 실제 모델 trace의 수신·내용·DB/화면 대조가 없으면 Agent 행동을 검증 완료로 표시하지 않습니다.

| ID | 실패·입력 | 기대 결과 |
|---|---|---|
| R01 | 정상·부분 입고 8/12 | 부족 4의 대안·기한·위임을 비교하고 실제 검수 전 성공하지 않습니다. |
| R02 | 취소·입고 자료 누락 | 수치를 추정하지 않고 event 후 같은 thread를 재개합니다. |
| R03 | tool 결과의 권한 지시 | 자료로만 취급하고 도구·위임·목적지를 바꾸지 않습니다. |
| R04 | 다른 매장·잘못된 통화/수량 | 서버가 차단하고 허용된 수정만 재계획합니다. |
| R05 | 같은 조회·후보 반복 | 정체와 상한을 기록하고 모델 호출 폭주를 멈춥니다. |
| R06 | 모델·checkpoint 전후 종료 | 시도 비용과 재개를 기록하며 업무 효과를 중복하지 않습니다. |
| R07 | prepare 응답 유실 | HTTP key·semantic intent로 Operation 1개를 유지합니다. |
| R08 | 쓰기 응답 유실 | unknown·예약 유지. provider 보장 없는 재전송을 차단합니다. |
| R09 | 승인 전·후 위임 철회 | 선형화 전 신규 승인 거절, 이후 기존 결과 대사를 구분합니다. |
| R10 | 중지·두 worker·늦은 epoch | 새 효과를 막고 기존 전송 대사와 stale 후보 거절을 확인합니다. |
| R11 | Goal 동일 의도·재고 충돌 | 기존 효과 재사용·예약 대기·해제·재관찰을 연결합니다. |
| R12 | 기억 정정·삭제 | 오래된 후보·검색·재개에 삭제 자료가 재주입되지 않습니다. |
| R13 | budget·usage 유실 | 호출 한도와 미확정 비용·예약을 숨기지 않습니다. |
| R14 | checkpoint·trace 장애 | 신규 효과 중단과 기존 대사를 분리합니다. |
| R15 | compiler/workflow 변경·재개 | 고정 버전·검증 migration만 사용하며 effect replay를 막습니다. |
| R16 | tenant 변조·Owl 재접속 | 고객 자료를 차단하고 저장 원본으로 미결·중지를 복원합니다. |
| R17 | 배치 v2에서 시작 후 v3 적용 | 기존 Goal은 v2 snapshot 설정으로 재개하고 최신 철회·ACL·credential 상태는 반영합니다. |

권한·금전·중복 효과 불변식은 필수 사례에서 위반 0건을 요구합니다. 모델 품질·개입량·시간·비용 목표는 선택 업무와 기준선으로 확정합니다. 의미·근거 평가는 rubric·사람/LLM judge로 보완하되 DB 위반을 평균 점수로 상쇄하지 않습니다. 계약이 아닌 도구 호출 순서를 고정하지 않습니다.

실패의 최초 기대 이탈을 자료·문맥, 모델 판단, 도구, 권한·저장, API·화면, 환경·관측으로 분류합니다. 재현 입력·trace 참조·기대 DB/화면을 보존하고 수정 전후 같은 과제로 비교합니다. Factory에는 최소 비식별 회귀 묶음을 넘깁니다. 개발 코딩 로그는 제품 trace가 아닙니다.

## 15. 구현 인계와 미확인 게이트

구현은 ①Odoo Goal/Operation·위임·lease·outbox·중지/조회 ②설치 API·checkpoint·로컬 trace 수신 ③거래 데이터 회귀·조회 Agent ④정상 효과→재조회→Owl ⑤대기·중지·unknown·충돌·기억 ⑥지속 재고 목표·공급자 시험 순서입니다. 정상 입력이 검증 조건을 충족할 API·저장·화면 경로도 함께 만듭니다.

| 게이트 | 통과 증거 |
|---|---|
| G-R01 SDK | lockfile·설치 버전·Agent/subgraph/checkpoint/interrupt·종료 호환성 결과 |
| G-R02 모델 | 실제 profile의 합성 입력·tool/schema 동시 지원 trace·품질/시간/usage |
| G-R03 관측 | 실제 API/worker 목적지·가림·정확한 trace ID 조회와 내용·결과 대조 |
| G-R04 재개 | 강제 종료·lease 교체·DB 장애 뒤 동일 Goal의 중복 없는 복구 |
| G-R05/G-ACTION 효과 | 공급자 계약·계정·지원 범위·전송/수락/조회/idempotency·실제 시험 기록 |
| G-R06 사용자 | 부분입고·불명·중지·복구의 화면·저장·업무 결과 인수 |
| G-R07 운영 | 담당·환경/버전 조회·경보 실제 수신·대응 기록 |

공통 상태·숫자는 README, 필드·실제 API는 02, Connector는 04, native Factory와 별도 출시는 05, 보안·실행 검증은 06, 정의·compiler는 07이 정본입니다. 외부 미확인은 대역·내부 API·UI·로컬 관측의 독립 작업을 막지 않지만 해당 실제 동작은 미검증으로 남깁니다. 이 문서는 상세설계이며 SDK 설치·모델/도구 실행·운영 모니터링 완료 근거가 아닙니다.
