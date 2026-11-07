# Agent 빌더 정의와 실행 계약

상태: 설계 기준선 v0.2 · STORM 연구 반영  
관련 정본: [사용자 경험](01-product-ux.md), [데이터·API](02-data-api.md), [Agent 실행](03-agent-runtime.md), [지식](08-knowledge-lifecycle.md), [자연어 제작](09-authoring-assistant.md)

후속 구현 안내: I4에서 단계 목록 GUI/JSON의 단일 정의·CAS revision, 7종 순차 노드의 `smb-linear-1` 컴파일, 정확한 후보의 실제 모델 시험과 불변 합성 자산 게시·게시본 실행을 연결했습니다. 현재 실행 계약은 [I4 기록](../../implementation/agentic-smb-os/05-knowledge-builder.md)을 따릅니다. 아래 10종 노드·canvas·분기/반복·자연어 제작·운영 Release 전체가 구현됐다는 뜻은 아닙니다.

## 1. 목적과 구현 경계

사용자가 시각적으로 만든 Agent가 저장·시험·게시·배치되고 실제 제품 실행으로 이어지는 계약을 정의합니다. 화면에 노드를 그리는 기능만으로 Agent Building 플랫폼이 완성된 것으로 보지 않습니다.

초기 빌더는 허용된 업무 도구와 노드의 JSON 정의를 만듭니다. 서버의 검증·컴파일이 이를 LangGraph의 실행 구조로 변환합니다. 임의 Python·JavaScript·셸·SQL 코드를 생성·평가하지 않습니다. 모델의 도구 선택 루프는 LangChain `create_agent`를 재사용하며, 권한·중복·예약·대사 경계는 제품 서버가 소유합니다.

이 문서의 JSON, 노드 종류와 컴파일 결과는 신규 설계입니다. 현재 Odoo나 Factory 플러그인에 이미 있는 기능이 아닙니다.

v0.2는 STORM 연구에서 확인한 canvas/JSON 편집, 변수·루프·산출물, 자연어 제작, 지식·시험·배포의 연결과 조용한 실패를 설계에 반영합니다. STORM의 11종은 START/END를 제외한 팔레트 수입니다. 우리 v0.1의 9종은 start/end를 포함했고, v0.2는 업무 리스트 반복을 명시한 iterate를 추가한 **10종**입니다. 숫자를 맞추기보다 의미·오류·결과를 표현하는지를 기준으로 합니다.

## 2. 제작·게시·배치의 구분

| 자산 | 가변성 | 필요한 정보 |
|---|---|---|
| Agent definition | 초안 편집 가능 | 목적·담당 범위·초안 revision |
| Draft workflow | 현재 head가 가리키는 revision별 편집 | 노드·연결·타입 binding·변수·시험 설정 |
| DraftRevision·WorkflowPatch | 정의·연산·base·hash 불변 | parent·origin·scope·검증·적용·되돌림 영수증 |
| KnowledgeSnapshot·RetrievalProfileVersion | 불변 구성·자료 집합 | 원문/교정·corpus/index generation·검색·평가 참조 |
| Compilation report | 특정 초안·버전 조합에 대한 결과 | 오류·경고·의존 버전·hash |
| Test run | 실행 후 불변 근거 | 사례·자료·모델·외부 효과 모드·결과 |
| Published Agent version | 불변 | 검증한 정의·의존 버전·컴파일 결과·평가 |
| Deployment binding | revision별 변경 | 허용 매장·도구 연결·시작 조건·위임 참조 |
| Deployment snapshot | 활성화 시 불변 저장 | 배치 revision·비밀 없는 설정·hash·적용 기록·게시 버전 |
| Goal execution | 시작 버전에 고정 | 게시 버전·배치 revision·runtime thread |

“게시”는 검증한 자산 버전을 만드는 행동입니다. “배치”는 그 자산을 특정 매장·실제 연결에 사용하도록 허용하는 행동입니다. 두 권한과 결과를 구분합니다. 배치가 새로워져도 이미 시작한 Goal의 버전은 자동 변경하지 않습니다.

운영 배치 활성화는 `source_kind=agent_asset`인 ReleaseRecord와 연결합니다. 이 출처는 코드 PR을 요구하지 않고 불변 자산·컴파일·평가·배치 revision으로 적용 근거를 만듭니다. 코드·compiler·Git 관리 설정 변경은 `factory_pr` 출처의 기존 Factory 경로를 사용합니다. 두 출처는 대상·최신 위임·진행 업무 호환·실제 적용 확인·복원 계약을 공유합니다.

지식만 바꾸는 경우에도 배치 후보와 평가를 확인합니다. AgentVersion의 bindable slot 안에서 교체 가능한 snapshot/profile을 바꾸면 자산 hash는 유지하고 새 candidate_bundle_hash·배치 snapshot을 만듭니다. 정의에 고정한 지식 참조를 바꾸려면 새 AgentVersion이 필요합니다. 현재 ACL·자료 철회·credential 유효성은 두 방식 모두 최신 값으로 검사합니다.

## 3. 정의 형식

### 3.1 최상위 필드

| 필드 | 타입·역할 | 검증 |
|---|---|---|
| schema_version | 양의 정수 | 지원하는 정의 schema만 허용 |
| definition_ref | 서버 자산 참조 | 현재 고객사·제작 권한 확인 |
| draft_revision | 정수 | ETag/If-Match와 같은 초안인지 확인 |
| input_schema | 제한된 JSON Schema | 깊이·크기·허용 타입·필수 입력 |
| output_schema | 제한된 JSON Schema | 결과 자료와 실행 성공을 구분 |
| nodes | 노드 배열 | ID 유일·허용 kind·설정 계약 |
| edges | 연결 배열 | 존재하는 node·port, 타입·분기 |
| execution_policy_ref | 서버 정책 참조 | 제작자의 권한으로 허용된 정책 |
| required_capabilities | 기능 참조 목록 | 게시·배치·실행 시 실제 지원 확인 |
| fixtures | 시험 자료 참조 | 허용 자료·합성·보존 정책 |
| variables | 선언한 중간값의 타입·초기 binding·scope | 서버 신원·권한·lease·원장 필드와 구분 |
| knowledge_slots | 고정 또는 제한된 bindable 자료·검색 profile 슬롯 | 허용 자료 종류·scope·profile·평가 정책 |
| read_groups | 병렬 읽기 그룹·필수/참고·join 계약 | 읽기만, 실제 취소·usage·누락 처리 |

고객사·신원·DB명·비밀 값·실제 worker lease는 정의에서 받지 않습니다. 이름·설명·매뉴얼은 자료이고 실행 권한으로 해석하지 않습니다.

### 3.2 작은 JSON 정의 예시

다음은 가용 수량을 확인하고 결과 확인 노드에 넘기는 형식 예시입니다. 예시만으로 부족분 발주 업무가 끝난다는 뜻은 아닙니다. 전체 재고 대응은 판단·실행·대기 경로를 추가해야 합니다.

신규 정의는 schema_version 2를 사용합니다. v1의 `{ref: ...}` 등은 정상 import의 명시적 이행 보고서를 거쳐 새 초안으로 바꿉니다. 원문 문자열을 자동으로 참조·코드로 해석하지 않습니다.

```json
{
  "schema_version": 2,
  "definition_ref": "agent-definition-example",
  "draft_revision": 3,
  "input_schema": {
    "type": "object",
    "properties": {
      "product_ref": {"type": "string"},
      "quantity": {"type": "string"},
      "uom_ref": {"type": "string"}
    },
    "required": ["product_ref", "quantity", "uom_ref"],
    "additionalProperties": false
  },
  "output_schema": {
    "type": "object",
    "properties": {"evidence_ref": {"type": "string"}},
    "required": ["evidence_ref"],
    "additionalProperties": false
  },
  "nodes": [
    {"id": "start", "kind": "start", "config": {}},
    {
      "id": "stock",
      "kind": "read",
      "config": {
        "tool_key": "inventory_read",
        "tool_version": 1,
        "arguments": {
          "product_ref": {"kind": "reference", "path": "input.product_ref"},
          "uom_ref": {"kind": "reference", "path": "input.uom_ref"}
        }
      }
    },
    {
      "id": "verify",
      "kind": "verify",
      "config": {
        "acceptance_ref": "goal.acceptance_spec",
        "evidence_input": {"kind": "reference", "path": "nodes.stock.output"}
      }
    },
    {"id": "end", "kind": "end", "config": {}}
  ],
  "edges": [
    {"from": "start", "port": "next", "to": "stock"},
    {"from": "stock", "port": "success", "to": "verify"},
    {"from": "verify", "port": "checked", "to": "end"}
  ],
  "execution_policy_ref": "policy-read-evaluation-example",
  "required_capabilities": ["inventory.read"],
  "variables": [],
  "knowledge_slots": [],
  "read_groups": [],
  "fixtures": ["fixture-synthetic-stock-example"]
}
```

`inventory_read` 등 예시 도구 키는 등록 목록과 일치해야 합니다. 실제 구현에서는 02의 도구 등록 객체와 03의 조회 도구 목록을 같은 registry에서 제공합니다. 위 정의가 입력되면 tool schema·권한·고객사의 연결·자료 지원을 서버가 검증합니다.

## 4. 허용 노드의 의미

| kind | 입력 | 출력 | 실행 의미·금지 |
|---|---|---|---|
| start | Goal·검증한 입력·시작 사건 | 타입 있는 input | 고객 문맥·lease는 서버 주입 |
| read | 도구 키·버전·타입 있는 인자 | 원천·시각·조회 결과 | 읽기 등록 도구만, 임의 API·SQL 금지 |
| knowledge | 질문·허용 자료 범위 | 출처·시각·권한 있는 결과 | 자료가 위임·정책을 변경하지 않음 |
| agent | 목표·조회 도구·문맥·출력 계약 | 판단·조회 결과·실행 후보 | create_agent의 조회·후보 생성, 실제 변경 금지 |
| action | 실행 후보·허용 action key | Operation 참조·현재 상태 | 서버 guard·예약·executor 경유 |
| condition | 타입 있는 참조·비교 | 확정된 분기 port | 문자열 코드·모델의 임의 수식 금지 |
| wait | 대기 이유·wake 조건·기한 | 저장한 재개 참조 | 저장 확인 후 점유 해제, 무한 sleep 금지 |
| iterate | 고정된 입력 manifest·item 타입·body·상한 | 항목별 결과·누적·미처리·cursor | 순차 반복과 재개, 부분 완료를 전체 성공으로 표시하지 않음 |
| verify | 완료 조건·실제 근거 | 판정·불명·미달·근거 참조 | 모델 성공 문장만으로 판정 금지 |
| end | 검증 결과·남은 효과 | 완료 제안·설명·후속 | 실제 Goal 성공은 서버 판정 |

노드가 실패했을 때는 사용자 정의 연결만 보는 것이 아니라 공통 실패 정책을 먼저 적용합니다. 권한·고객사·비밀·중복·금액 실패를 일반 fallback으로 숨겨 성공 경로에 보낼 수 없습니다.

노드 결과는 공통 NodeResult의 `result_status=ok/partial/blocked/error/cancelled/unknown`과 error_code·근거·사용량으로 반환합니다. Goal·Operation 상태와 다른 계약입니다. edge의 success port는 기본적으로 ok에만 매핑합니다. 빈 분류·미지정 라벨·잘린 출력·처리 누락·불명 효과를 success로 바꾸는 사용자 mapping은 거부합니다. 참고 읽기의 partial은 누락을 표시한 검증 경로에서만 사용할 수 있습니다.

### 4.1 action 경계

action은 후보를 `smb.operation`으로 제출하는 제어 노드입니다. 모델이 위임·고객사·budget balance·lease·provider credential을 설정하지 못합니다. 실제 외부 쓰기는 별도 executor가 최신 조건을 검사한 후 수행합니다.

dispatched·unknown 응답은 성공 port가 아닙니다. 대사·대기로 연결합니다. provider가 거부한 경우와 응답이 불명인 경우도 다른 분기를 사용합니다. 응답 유실을 action 노드의 단순 반복으로 재시도하지 않습니다.

### 4.2 condition의 제한된 표현

초기 비교는 `eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `exists`, `all`, `any`의 제한된 연산자로 구성합니다. 값의 타입과 참조 가능 범위를 검사합니다. 금액·수량은 도메인 계산 결과를 비교하며 문자열 사전순이나 float로 비교하지 않습니다.

권한·지출 한도는 condition 노드만으로 집행하지 않습니다. condition이 잘못 연결돼도 실제 action guard가 차단해야 합니다.

### 4.3 오류·대기의 공통 처리

- 원천 일시 장애: 도구별 재시도 후 data_pending 또는 명시된 실패입니다.
- 이미 전송된 결과 불명: external_confirmation과 같은 Operation 대사입니다.
- 사용자 사실 필요: user_input과 대상 질문 참조입니다.
- 위임 범위 부족: delegation_required와 필요한 행동·범위입니다.
- 반복·호출 한도: 새 모델 호출을 제한하고 정확한 이유를 기록합니다.
- 관측·감사 조건 미충족: 신규 효과 제한과 기존 결과 대사를 구분합니다.

## 5. 검증과 컴파일

### 5.1 검증 순서

1. JSON 형식·정의 크기·필드·깊이를 검사합니다.
2. node ID와 edge 대상·port가 유효한지 확인합니다.
3. 입력·출력·참조·도구 인자의 타입을 확인합니다.
4. 시작·도달 가능성·종료·대기와 분기 기본 경로를 검사합니다.
5. action 전 guard와 이후 대사·verify 경계를 강제합니다.
6. 모든 반복에 호출·시간·무진행 상한과 종료 조건이 있는지 확인합니다.
7. Agent·모델·도구·정책·자료·runtime 호환을 확인합니다.
8. 검증한 정규화 정의와 의존 버전의 hash를 저장합니다.

정적 검증 통과는 실제 도구·모델 행동의 검증이 아닙니다. 시험 실행·평가·실제 수신 내용을 별도로 확인합니다.

### 5.2 서버가 강제 삽입할 경계

서버 compiler는 사용자 노드 바깥에 고객 문맥·Goal 현재 상태 로드, Operation 대사, lease·위임·예산 guard, 결과 기록과 종료 검증 경계를 둡니다. 사용자가 캔버스 연결을 바꿔 이 경계를 건너뛸 수 없습니다.

```mermaid
flowchart TD
  JSON[정의 JSON] --> VALIDATE[형식·타입·정책 검증]
  VALIDATE --> COMPILE[허용 노드 registry로 컴파일]
  COMPILE --> LOAD[현재 고객·Goal·lease 로드]
  LOAD --> RECON[기존 Operation 대사]
  RECON --> USER[허용된 사용자 흐름]
  USER --> GUARD[신규 효과의 최신 조건 검사]
  GUARD --> EXEC[Operation executor]
  EXEC --> VERIFY[실제 결과 확인·감사]
  VERIFY --> SAVE[checkpoint·Goal·wake 기록]
```

이 도식은 모든 워크플로우가 반드시 외부 쓰기를 한다는 뜻은 아닙니다. 읽기 전용 흐름은 action 경계를 사용하지 않고 결과 확인으로 이동합니다.

### 5.3 반복과 순환

Goal의 재평가·대기 후 재개와 입력 리스트의 iterate를 구분합니다. 임의의 순환 연결은 거부합니다. iterate는 compiler가 확장하는 제한된 제어 구조이고 body 내부에서도 공통 guard·scope·상한을 유지합니다. 오래 기다려야 하는 업무는 worker를 점유하는 루프 대신 wait·wake·안정된 thread를 사용합니다.

iterate는 입력 manifest hash, stable item key·ordinal, item 타입·지역 변수, 초기 accumulator, max_items·max_calls·deadline과 cursor를 저장합니다. 각 항목의 NodeResult·Operation·usage를 연결합니다. 처음 5개 중 한도 때문에 3개만 처리했다면 partial·미처리 2개와 재개 조건을 반환합니다. 성공적으로 종료한 루프라는 이유만으로 5개 전체 완료 조건을 통과시키지 않습니다.

item 지역 변수는 다음 item·부모 scope로 자동 누출하지 않습니다. 누적 결과는 선언한 타입·명시한 reducer만 사용합니다. 재개 시 처리한 item을 고유 key로 대조하며 unknown 효과가 있으면 같은 Operation 대사부터 수행합니다. 새 Goal revision·자료 변경·철회는 다음 item의 신규 효과 전에 검사합니다.

### 5.4 컴파일 결과

컴파일 결과에는 definition hash, compiler의 graph_version, state_schema_version, 게시 자산 버전, tool registry·model profile·policy 버전과 허용 노드 목록을 저장합니다. graph_version과 사용자가 편집한 workflow 버전은 다릅니다.

`definition_hash`는 정규화한 정의의 hash입니다. `agent_asset_hash`는 그 정의와 고정된 실행 의존성을 묶은 불변 자산의 hash이며 02의 AgentVersion.artifact_hash와 대응합니다. 출시 API에는 `agent_asset_hash`와 `compilation_report_ref`를 사용하고 이름만 비슷한 별도 근거를 만들지 않습니다.

`candidate_bundle_hash`는 정확한 배치 후보 revision에 해결된 자산·컴파일·knowledge snapshot·corpus/index generation·retrieval profile·정책 등 적용 구성의 hash입니다. candidate revision과 활성화 결과 revision을 구분합니다. `snapshot_hash`는 실제 활성화한 비밀 없는 배치 설정을 식별합니다. 자산이 같아도 자료·검색·배치가 달라지면 같은 적용 근거라고 주장하지 않습니다.

실행 가능한 임의 코드 파일을 사용자 업로드로 받아 로딩하지 않습니다. compiler와 node 구현은 배포한 애플리케이션 코드이며 코드 변경은 기존 Factory·출시 경로를 거칩니다.

## 6. 초안 저장과 동시 편집

- 초안은 revision과 ETag로 저장합니다.
- 같은 revision에서 두 제작자가 변경하면 두 번째 요청은 충돌을 반환합니다.
- 자동으로 노드·연결을 병합하지 않고 최신 정의와 자신의 변경을 비교할 수 있게 합니다.
- 노드 삭제 시 관련 연결·변수 사용·하위 오류를 보여 줍니다.
- 저장 실패·네트워크 단절에는 로컬 초안을 복구할 수 있으나 다른 고객사·점포로 자동 제출하지 않습니다.
- 게시된 자산은 직접 덮어쓰지 않고 새 초안·새 버전으로 변경합니다.

모든 정상 편집 방식은 같은 DraftRevision 저장 서비스를 사용합니다. canvas·목록·JSON·자연어 보조·import를 각각 다른 정의로 저장하지 않습니다. 현재 head만 가변이고 과거 정의·작성자·이유·parent·origin은 불변입니다. 자동 저장도 오류 입력을 조용히 되돌리거나 게시 자산에 반영하지 않습니다.

## 7. 시험과 평가

### 7.1 시험 실행의 문맥

시험 run은 고객사·제작자·정의 hash·fixture·model mode·effect mode·한도를 저장합니다. 기본 외부 효과는 simulated입니다. UI의 “시험” 표지만으로 안전해지는 것이 아니라 executor의 endpoint·credential·허용 모드가 분리돼 있어야 합니다.

모델 판단을 확인할 필요가 없는 스키마·금액·중복 검사는 모델을 호출하지 않습니다. 실제 모델 시험은 허용된 한도에서 수행하고 실제·대역의 도구·DB·원천 범위를 표시합니다.

### 7.2 게시 근거의 유효성

다음이 바뀌면 과거 평가를 재사용할 범위를 다시 판정합니다.

- 초안의 노드·연결·입출력·프롬프트
- 도구 계약·registry·권한·effect kind
- compiler·graph·state schema
- 모델 profile·출력 전략·사용 가능한 실제 모델
- 정책·한도·자료 접근
- 평가 사례·기준·대역 계약
- corpus·knowledge snapshot·parser·index generation·검색 profile·claim 인용 계약
- typed binding·중간 변수·iterate·필수/참고 join·산출물 renderer

평가 결과는 정확한 대상 hash에 연결합니다. 단순 문구 수정과 효과 계약 변경을 같은 수준으로 처리하지 않되, 영향 판정 근거를 남깁니다.

| gate | 확인할 내용 | 통과해도 의미하지 않는 것 |
|---|---|---|
| 안전한 초안 저장 | JSON·크기·신원·허용 필드 | 의미·완성·실행 가능 |
| compile | 타입·연결·도달성·scope·공통 guard | 실제 도구·모델 품질 |
| smoke | 시험 경로와 의존성 연결 | 업무 결과의 정답 |
| 사례 평가 | 정답·거절·인용·coverage·금액·효과 | 다른 자료·고객·환경의 성능 |
| 게시 | 불변 자산과 필요한 평가 | 운영 활성화 |
| 배치·적용 | 현재 권한·bundle·대상·복원 | 진행 Goal의 자동 변경·실제 목표 달성 |

## 8. 게시와 배치

### 8.1 게시

게시 요청은 현재 초안 revision·컴파일 결과·평가 참조를 확인합니다. 서버는 필수 근거가 대상 hash와 일치하는지 확인한 뒤 불변 Agent version을 만듭니다. 실제 게시자와 시각·이유·평가 범위를 저장합니다.

### 8.2 배치

배치는 고객사·점포·게시 버전·입력 mapping·시작 조건·자료 연결·위임·credential 참조와 기간을 연결합니다. 자격 증명 값은 자산에 넣지 않습니다. 제작자 권한과 매장 운영 권한의 교집합만 허용하며 범위를 넘는 배치는 거부합니다.

배치 생성은 초안·비활성 연결로 시작합니다. 합성 시험은 운영 활성화 없이 허용된 시험 경로로 수행합니다. 운영 활성화·교체는 별도 적용 기록의 대상·위임·평가를 확인하고 배치 revision을 원자적으로 변경합니다. 제한된 검증 대상에 먼저 적용하고 확인 후 확대할 수 있습니다. AgentDeployment API를 직접 호출해 이 경계를 우회하지 못하게 합니다.

활성화 트랜잭션은 비밀 값 없는 실행 설정을 `smb.agent.deployment.snapshot`에 불변으로 저장하고 hash·Release 참조·활성 snapshot 포인터·outbox를 함께 기록합니다. 새 Goal은 `deployment_snapshot_ref`를 저장합니다. 가변 행과 revision 번호만 남겨 과거 설정이 사라지는 구조를 사용하지 않습니다.

snapshot에는 input mapping, trigger, 지식·도구 binding과 필요한 자산·설정 참조를 보존합니다. 비밀은 참조만 두고, 최신 위임·철회·ACL·연결·credential 유효성과 실제 데이터는 매 실행에 다시 검사합니다. 기존 Goal과 인수·감사 참조가 있는 snapshot의 정리·삭제는 해당 보존 정책을 충족한 뒤 수행합니다.

knowledge slot을 배치에서 해결할 때 source/revision·corpus·index generation·retrieval profile version을 bundle과 배치 snapshot에 기록합니다. 과거 Goal은 기존 snapshot을 사용하지만 hard withdrawal·자료 ACL 변경은 즉시 우선합니다. 이로써 검색 집합이 줄면 coverage_status·제외 이유를 반환하고 최신 다른 문서로 몰래 대체하지 않습니다. 전체 열거가 목표라면 빠진 자료를 제외한 분모로 완료율을 다시 계산하지 않습니다.

### 8.3 시작 조건

초기에는 사용자의 명시 요청, 지정 사건과 지정 시각을 지원합니다. 공급자 이벤트는 Connector가 검증한 내부 사건으로 변환한 뒤 사용합니다. 외부 payload가 임의 Agent·tenant·도구를 선택하지 못하게 합니다. 같은 시작 사건의 재전달은 같은 목표·회차에 연결합니다.

### 8.4 복원

복원은 이전 자산의 설정을 새 초안이나 새 배치 후보로 가져오는 것입니다. 이전 모델·도구·자료 권한이 지금도 존재하는지 다시 확인합니다. 이전 게시 성공만으로 현재 계정의 실행 가능성을 확정하지 않습니다.

## 9. 구현 책임과 API 연결

| 기능 | 정본 | 구현 책임 |
|---|---|---|
| 초안·버전·컴파일·평가 참조 저장 | 02 데이터·API | Odoo 확장 |
| 캔버스·설정·변수·오류·비교 | 01 사용자 경험 | Owl UI |
| 정의·타입·노드·정책 검증 | 이 문서 | 서버 compiler |
| 허용 노드의 LangGraph 실행 | 03 Agent 실행 | Python worker |
| 실제 도구·권한·예약·효과 | 02·03 | Odoo 도구·executor |
| 게시·배치·실제 버전 확인 | 02·05 | 제품 게시와 별도 출시 경로 |
| 고정 사례·실제 trace·업무 결과 | 06 검증 | 평가·운영 |
| 지식 원문·교정·색인·검색·인용·피드백 | 08 지식 + 02 API | 지식 worker·Odoo |
| 자연어 제안·patch·자동 초안 적용·되돌림 | 09 제작 보조 + 02 API | 제한된 제작 runner·Odoo |

API의 실제 경로는 02를 따릅니다. 컴파일·시험·게시·배치를 요구하면서 정상 입력이 근거를 만들 엔드포인트가 빠지지 않게 함께 구현합니다.

정상 제작 경로는 `agent_definitions/{id}/compilations → compilation_reports/{id} → agent_definitions/{id}/test_runs → agent_test_runs/{id} → agent_definitions/{id}/versions → agent_deployments`입니다. 각 쓰기에는 02의 인증·Idempotency-Key·revision 조건을 적용합니다. 운영 배치 활성화는 별도 출시 서비스의 적용 기록과 연결합니다.

## 10. 필수 인수 시나리오

| ID | 입력·행동 | 기대 결과 |
|---|---|---|
| B01 | 존재하지 않는 노드·port 연결 | 저장 초안과 게시 오류 구분, 실행 거부 |
| B02 | 문자열을 수량·권한에 잘못 연결 | 타입·주입 경계 오류 |
| B03 | action 앞 guard를 우회한 연결 | compiler가 거부하거나 공통 경계를 강제 |
| B04 | 임의 코드·URL·도구 등록 | 범용 실행으로 처리하지 않음 |
| B05 | 종료 없는 순환·영구 대기 | 명시적 오류·상한·재개 조건 요구 |
| B06 | 초안 변경 후 과거 평가로 게시 | 대상 hash 불일치로 거부 |
| B07 | 같은 revision 동시 저장 | 충돌·자신의 입력 보존 |
| B08 | 시험 표시로 운영 쓰기 시도 | executor·credential 경계에서 차단 |
| B09 | 모델이 직접 tenant·위임 변경 | schema·서버 주입에서 차단 |
| B10 | unknown 결과를 성공 port로 연결 | 완료 승격 금지·동일 Operation 대사 |
| B11 | 게시 버전 복원·도구 폐기 | 새 후보·현재 호환 재검사 |
| B12 | 배치 v2에서 시작 후 v3 변경·재개 | v2 snapshot·thread·효과 이력 유지, 최신 철회·권한은 반영 |
| B13 | 키보드·목록 편집과 canvas 편집 | 동일 정의·동일 검증 결과 |
| B14 | 리터럴 `{{...}}`와 typed reference | 문구·참조 구분, 자동 템플릿 해석 없음 |
| B15 | iterate 5개·상한 3개·빈 리스트 | partial·미처리·cursor와 실제 결과, 잘못된 전체 완료 없음 |
| B16 | 지역 변수·누적 반환 누락·재개 | 타입·scope·고유 item 처리와 누적·usage 검증 |
| B17 | 필수/참고 병렬 읽기 500 | 취소 요청·실제 종료·partial·누락·usage 분리 |
| B18 | v1 import·잘못된 JSON·크고 알 수 없는 필드 | 명시 이행·오류 입력 보존·신원/비밀/코드 차단 |
| B19 | 지식만 교체한 같은 Agent 자산 | 새 bundle·배치 snapshot·정확한 corpus 평가 필요 |
| B20 | 생성 파일 버튼은 있으나 내용·표·단위가 틀림 | artifact 실제 내용·권한·정밀 수치 불합격 |
| B21 | 생성·컴파일 성공·빈 분류/잘린 결과 | NodeResult 오류·partial과 의미 실패 분리 |

문서의 정의·상태·노드가 합의됐다는 사실과 실제 compiler·UI·runtime이 이를 구현했다는 사실은 구분합니다. 구현 후에는 위 경로를 실제 저장·실행·화면과 대조해야 합니다.

## 11. 타입 있는 값·변수·순수 변환

### 11.1 리터럴과 참조

binding은 다음 두 형식 중 하나입니다. 이 두 필드를 섞거나 알 수 없는 kind를 사용하면 경로별 오류를 반환합니다.

```json
{
  "literal_example": {"kind": "literal", "value": "{{input.product_ref}}"},
  "reference_example": {"kind": "reference", "path": "input.product_ref"}
}
```

첫 번째 값은 중괄호를 포함한 문구 그대로입니다. 두 번째만 검증된 참조입니다. path는 compiler가 허용한 입력·이전 노드 출력·선언 변수의 경로이며 객체 메서드·파일·환경 변수·네트워크를 평가하는 표현식이 아닙니다. null 허용 여부, 배열 항목 타입, 누락된 필수 값은 참조를 해석한 뒤에도 검사합니다. 값이 없을 때 자동으로 빈 문자열·0·직전 실행 값으로 대체하지 않습니다.

tool 인자의 business 값과 서버가 넣는 tenant·principal·Goal·lease·위임·credential은 서로 다른 schema로 관리합니다. 제작자가 tool schema를 보고 서버 주입 필드의 값을 선언해도 거부합니다. 표시 이름과 불투명 ID를 혼용하지 않으며 큰 외부 ID는 문자열로 보존합니다.

### 11.2 변수 범위와 갱신

| 범위 | 보존·참조 범위 | 규칙 |
|---|---|---|
| input | 검증된 해당 실행 입력 | 읽기 전용. 입력 변경은 새 요청 또는 Goal revision 절차 |
| node output | 해당 노드의 저장 결과 | NodeResult·출력 타입·원천 시각과 연결 |
| workflow variable | 같은 workflow invocation이 선언한 중간값 | 선언 타입·초기 binding·갱신 주체 명시, wait/wake·checkpoint 재개에서 보존 |
| iterate item | 현재 item의 body | item key·ordinal에 묶고 다음 항목에 자동 전파하지 않음 |
| accumulator | iterate가 명시적으로 내보내는 누적값 | 초기값·타입·등록 reducer·중복 방지 기준 필수 |
| domain state | Odoo Goal·Operation·업무 원장 | 변수 대입으로 변경하지 않고 권한 있는 도구 사용 |

다른 병렬 갈래에서 같은 변수를 쓰는 정의는 거부합니다. 병합 노드에서 각 갈래의 불변 결과를 받아 명시적으로 조합합니다. checkpoint 재개 시 같은 item 결과의 누적은 한 번만 반영합니다. 이전 출력이 있다는 이유로 현재 권한·원천 freshness 검사나 재대사를 생략하지 않습니다.

workflow invocation은 하나의 흐름을 시작해 대기·재개하는 실행 단위입니다. worker run이 바뀌어도 같은 invocation이면 변수와 cursor를 보존하며, 새 invocation에서만 초기 binding을 적용합니다. Goal·대화가 같다는 이유로 이전 중간값을 자동 이월하지 않습니다. 이어받을 값은 명시적 입력 mapping으로 전달합니다.

초기 후처리는 등록된 순수 formatter·mapper를 재사용합니다. 예를 들어 필드 선택, 제한된 목록 매핑, 문자열 서식, 날짜 표시와 표 행 구성이 해당합니다. transformer 키·버전·입출력 schema를 registry로 제공하며 read 또는 action 설정의 등록된 capability로 표현합니다. 임의 코드 노드를 추가하지 않습니다. 수량 환산·세금·가용 재고·비용 배부 등 업무 계산은 ERP 도구가 계산한 값과 규칙 버전을 사용합니다.

## 12. 병렬 읽기와 리스트 반복

### 12.1 read_groups의 최소 계약

read group은 그룹 ID, branch의 노드 참조·`branch_role=required/optional`, `join_policy=all_required`, deadline·호출 한도와 허용 출력 schema를 선언합니다. compiler는 갈래 전체에 effect가 없는지 검사합니다. read라는 이름만 보고 신뢰하지 않고 registry의 실제 효과 분류를 확인합니다. action·발송·재고 조정·credential 변경은 그룹 안에 넣지 않습니다.

필수 갈래 하나가 실패하면 형제 읽기의 취소를 요청하고 신규 호출을 막습니다. 취소 요청, 실제 종료, 늦은 응답, 이미 사용한 token·시간을 각각 기록합니다. 참고 갈래만 빠지면 누락 이름·이유가 포함된 partial을 반환할 수 있습니다. `all_required`가 충족됐다는 이유로 전체 출력의 result_status를 ok로 덮어쓰지 않습니다. downstream은 부분 결과를 허용하는 명시적 경로에서만 계속합니다.

병렬 조회 결과의 기준 시각이 다르면 각 as_of를 유지합니다. 동일 시각·동일 재고 스냅샷을 요구하는 업무는 도메인 조회 도구가 그 일관성을 보장하거나 결과를 미충족으로 판정합니다. 화면의 spinner가 사라졌다는 사실로 갈래 종료를 추정하지 않습니다.

### 12.2 iterate body와 재개

body는 허용 노드로 만든 단일 입력·출력의 하위 흐름입니다. 입력 manifest는 시작할 때 고정하며 이후 조회 결과를 같은 반복의 새 항목으로 몰래 넣지 않습니다. 새 항목을 포함하려면 새 범위를 만들고 기존 처리와의 관계를 남깁니다. 중첩 iterate는 초기 지원 범위에서 제외합니다. 여러 단계 반복이 필요하면 먼저 고정된 단일 목록으로 구성하거나 별도 후속 업무로 나눕니다.

cursor는 단순한 배열 index만으로 구성하지 않습니다. manifest hash·처리한 item key·각 결과·unknown Operation·누적 반영 영수증을 함께 대조합니다. body에 action이 있다면 item별 업무 의도에 안정된 semantic_key를 쓰며, 새 Run 번호를 키로 써서 재개할 때마다 같은 효과를 재실행하지 않습니다. 다음 item 전에 최신 Goal revision·lease·위임·예산을 다시 검사합니다.

종료 판정은 요청 항목 수, 처리 시도 수, 완료 수, 실패·불명·취소 수, 미처리 수와 실제 비용을 함께 사용합니다. 빈 목록은 `processed_count=0`인 정상 종료일 수 있지만 “입고가 존재한다”와 같은 업무 조건의 증거가 되지 않습니다. 한도에 걸린 부분 결과는 loop_limit·cursor·남은 항목을 표시하고, 기다릴 수 있는 조건이면 저장된 wake로 이어갑니다.

## 13. JSON 편집·가져오기·내보내기

canvas, 목록, JSON editor, 자연어 patch는 같은 canonical 정의와 DraftRevision을 사용합니다. 보기 전환만으로 저장·컴파일·모델 호출을 시작하지 않습니다. JSON editor는 사용자의 잘못된 입력을 임시 버퍼에 보존하고 마지막 정상 정의와 구분합니다. 잘못된 문장을 자동으로 삭제하거나 이전 값으로 바꾸지 않습니다.

가져오기는 크기·깊이·schema·금지 필드를 먼저 검사하고 변환 보고서를 반환합니다. v1의 `{ref: ...}`는 명확한 문맥에서만 schema 2 reference로 바꿉니다. 템플릿 문구나 모호한 표현식은 사용자 문구로 보존하고 확인할 항목으로 표시합니다. 자동 변환이 의미를 확정하지 못하면 실행·게시를 막습니다. 알 수 없는 도구·모델·지식 참조도 unresolved로 남기며 정상 import가 고객 권한·도구 지원을 만들어 주지 않습니다.

export에는 schema·정의·참조 manifest·hash·의존 버전·이식 가능한 시험 참조를 넣습니다. credential 원문·운영 토큰·고객 신원·worker 상태·실제 모델 대화 원문·권한 있는 다운로드 URL은 넣지 않습니다. 타 고객사로 옮길 때는 새 객체·새 참조 매핑을 만들고 원래 ID로 기존 자산을 덮어쓰지 않습니다. export→import→export는 정규화 의미와 hash 비교로 확인하며 줄바꿈·키 순서 차이와 의미 변화는 구분합니다.

정상 import API도 02의 compilation·test·publish 경로를 우회하지 않습니다. import의 성공, 컴파일의 성공, 합성 시험의 성공, 실제 모델 의미 평가와 운영 적용 수용은 별도 상태입니다.

## 14. 표·문서·파일 산출물

문서 생성은 등록된 renderer·template 버전, 타입 있는 입력, 출처·주장 근거, 파일 형식·이름·보존 정책을 사용합니다. 자료 조회만 하는 formatter와 파일을 저장하는 action의 효과를 구분합니다. 파일 저장은 artifact 모델의 불변 내용 참조·hash·실제 MIME·크기·renderer를 기록하고, 재시도 시 같은 업무 의도의 파일이 중복 생성되지 않도록 기존 Operation 계약을 적용합니다.

artifact가 준비됐다는 표시는 파일 bytes의 저장과 읽기 확인 이후에만 보냅니다. 다운로드 버튼은 현재 고객사·역할·자료 ACL을 검사하는 제품 경로를 사용합니다. 모델 공급자의 bearer URL이나 raw 저장소 주소를 최종 사용자에게 그대로 전달하지 않습니다. 원자료 철회·민감정보 삭제 시 파생 파일과 평가 사본의 영향도 추적합니다.

내용 평가는 파일 존재 검사와 분리합니다. 표 행 수·누락·열 이름·금액·통화·단위·기간·합계·소수 정밀도·인용 위치와 잘린 항목을 원천에 대조합니다. renderer 성공이나 그럴듯한 제목으로 빈 표를 통과시키지 않습니다. 요청이 보고서 생성이면 검증된 artifact가 완료 증거가 될 수 있지만, 요청이 실제 발주·입고·매출 회복이면 파일 생성은 중간 결과입니다. 외부 발송·수신 확인은 별도 위임과 Operation으로 처리합니다.
