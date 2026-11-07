# 자연어 제작 보조와 초안 변경 상세 설계

설계 기준선: v0.2 · 2026년 11월 6일  
정본 연결: [데이터·API](02-data-api.md), [빌더·정의](07-builder-contract.md), [지식](08-knowledge-lifecycle.md), [출시](05-factory-release.md)

후속 구현 안내: I4a에서 선택한 Agent 지시·검색 설정의 실제 모델 제안, test/replace patch·정적 검증·제안만/범위 안 적용·CAS·새 revision 되돌림·취소·재접속을 연결했습니다. 실제 trace와 저장·화면, 수정본 제품 Agent 실행을 대조했습니다. 현재 계약과 한계는 [I4a 기록](../../implementation/agentic-smb-os/06-natural-authoring.md)을 따릅니다. 아래 새 흐름 생성·노드/연결 변경·여러 턴 세션·일반 의미 평가·운영 적용 전체의 완료를 뜻하지 않습니다.

## 1. 기능 목표와 STORM 근거

제작자가 “매장 매뉴얼을 찾아 근거와 함께 답하고, 자료가 없으면 확인할 항목을 남기는 Agent를 만들어 줘”처럼 요청하면, 현재 자산과 도구를 조회해 **검증 가능한 초안 변경안**을 만듭니다. 새 흐름 생성, 선택 노드 수정과 특정 시험 실패의 수정 요청을 지원합니다. 그 변경이 초안·시험·게시·운영 중 어느 단계까지 진행됐는지 명확하게 표시합니다.

STORM 연구에서는 자연어 생성·편집, 편집 범위, 변경 건수·설명, 반영·되돌림과 실패 사례를 확인했습니다. 필드별 before/after 비교 UI는 확인되지 않았습니다. 이 문서의 필드 비교·원자 적용·평가·복구 계약은 그 관찰을 바탕으로 보완한 우리 설계입니다. [기능·UX 분석 5절](../../research/storm-20261106/analysis-platform-ux.md)

제작 보조는 점주가 목표를 맡기는 제품 운영 Agent와 다른 역할입니다. 기존 Factory의 소스 수정·Git·PR 기능도 가져오지 않습니다. 두 번째 코딩 harness나 고객 입력을 실행하는 셸을 만들지 않습니다.

## 2. 세 Agent의 역할과 권한

| 구성 | 맡을 일 | 제공하지 않을 권한 |
|---|---|---|
| 제품 운영 Agent | 현재 매장의 목표·위임 안에서 조회·후보·Operation·대사 | 워크플로우 코드·초안·출시 정책의 임의 변경 |
| 자연어 제작 보조 | 허용 자산·도구 조회, 정의 변경 제안, 컴파일·합성 시험 요청 | 운영 매장 발주·결제·발송, provider 비밀, 직접 게시·배포 |
| 기존 Factory Loop | 재현 가능한 소프트웨어 결함의 native 진단·수정·검사·검토·PR | 고객 원문·운영 credential, 임의 매장 효과·직접 배포 |

제작 보조는 LangChain `create_agent`의 모델·도구 루프와 구조화 출력을 재사용합니다. 모델에는 등록된 조회·초안 도구만 제공합니다. 변경을 실제로 저장하는 주체는 현재 제작 권한·초안 revision·범위를 검사하는 Odoo 서비스입니다. 모델의 JSON이 유효하다는 이유만으로 저장·게시하지 않습니다.

공식 middleware는 기존 Agent 실행 안에서 도구·입출력·재시도·종료를 제어할 수 있고, 구성한 Agent를 더 큰 LangGraph 흐름의 노드로 사용할 수 있습니다. 이 기능을 활용하며 별도 모델 반복 루프를 구현하지 않습니다. 구조화 출력은 실제 모델의 도구와 동시 지원 여부를 확인해야 합니다. [공식 middleware](https://docs.langchain.com/oss/python/langchain/middleware/overview), [공식 구조화 출력](https://docs.langchain.com/oss/python/langchain/structured-output)

## 3. 요청 종류와 필수 문맥

| 요청 종류 | 필요한 문맥 | 반환할 결과 |
|---|---|---|
| 새 흐름 생성 | 업무 목적·입출력·지원 capability·정책·자료 슬롯 | 초안 정의 또는 명시된 부족 항목 |
| 선택 범위 수정 | definition·base revision/hash·선택 node ID·변경 목적 | 범위가 제한된 patch·영향·검사 근거 |
| 시험 실패 분석 | 정확한 test run·버전·수신된 노드 결과·기대 결과 | 원인 후보·수정안 또는 추가 근거 요청 |
| 설명·조회 | 현재 읽기 권한의 정의·도구·자료 범위 | 설명과 출처 참조, 변경 없음 |

제작 대화에 있는 매장 이름이나 자료 ID만으로 접근을 허용하지 않습니다. definition·사용자·점포·자료 범위는 인증된 세션과 서버 등록 관계에서 결정합니다. 다른 Agent로 전환하면 기존 대화를 자동으로 새 자산의 권한 문맥으로 가져오지 않습니다.

모델 입력에는 필요한 정의·타입·등록 도구·허용 모델 profile·정책 요약·정확한 실패 근거만 포함합니다. 비밀 값·원문 전체·다른 고객 자료·실제 운영 도구 credential은 포함하지 않습니다. 큰 자료는 권한 있는 참조와 허용 요약을 사용합니다.

## 4. 객체와 원본 책임

| 객체 | 원본·불변 내용 | 가변 상태 |
|---|---|---|
| smb.authoring.session | 대상 definition·제작자 범위·대화 연결 | 현재 요청·연결 상태 |
| smb.authoring.request | 요청문·base revision/hash·요청 종류·허용 범위·한도·실행 조건 | queued/running/succeeded/failed/cancelled |
| smb.workflow.patch | base·연산·후보 hash·편집 범위·검증·변경 설명 | proposed/validated/applied/superseded/rejected/reverted |
| smb.agent.draft.revision | parent revision·정의·hash·작성자·origin·patch 참조 | 생성 후 정의 덮어쓰기 없음 |
| compile·test·evaluation 기록 | 대상 hash·조건·실제/대역·결과·trace | 작업 상태, 종료 근거는 불변 |

모델 루프가 끝나 request가 succeeded인 것과 patch가 적용된 것은 다릅니다. UI는 “제안 생성”, “검증”, “초안 적용”, “게시”, “운영 적용”을 별도로 표시합니다. 과거 request·patch의 입력·연산을 나중에 바꿔 다른 의미로 재사용하지 않습니다.

세션은 대화의 연결입니다. 업무 효과의 Goal·Operation이나 Agent 운영의 runtime_thread_id를 재사용하지 않습니다. 제작 실행도 request·run·시도·도구·비용·종료와 검증 기록으로 연결하되, 운영 Agent trace와 같은 완료 지표에 합치지 않습니다.

## 5. 제작 범위와 자율 적용

제작 권한은 운영 위임과 다른 설정입니다. 두 가지 실행 방식을 제공합니다.

- **suggest_only:** 변경안을 만들고 검증 결과를 제시합니다. 명시한 적용 행동이 있어야 초안을 바꿉니다.
- **apply_within_scope:** 사전에 허용한 초안·노드·변경 유형·시간·비용·검사 조건 안에서 검증한 변경을 자동 적용할 수 있습니다.

모든 초안 수정마다 반복 승인을 요구하는 구조로 만들지 않습니다. 자동 적용을 허용해도 변경 범위·검사·revision·변경 이력은 남깁니다. 게시·운영 활성화 권한은 어느 방식에서도 자동으로 부여되지 않습니다.

| 범위 항목 | 서버가 확인할 조건 |
|---|---|
| 대상 | 현재 고객사의 허용 definition·draft |
| 노드·연결 | 선택 ID·허용 하위 설정·영향받는 edge·binding |
| 도구·모델 | 등록된 허용 key·version·profile의 교집합 |
| 자료 | 허용 knowledge slot·current ACL·자료 종류 |
| 실행 | 컴파일·시험 종류, 실제 모델 허용 여부와 상한 |
| 금지 | 비밀·tenant·권한 발급·실행 core·출시 정책·임의 코드 |

선택 노드 밖의 변경이 필요하면 기존 범위를 조용히 넓히지 않습니다. 범위 확대 제안과 이유·영향을 남기고 현재 위임에 맞춰 처리합니다. 빈 워크플로우·템플릿·자연어 보조 중 어느 진입점도 유일한 제작 경로가 되지 않게 합니다.

## 6. 변경안 형식과 검증

### 6.1 patch 계약

표준 JSON Patch 의미를 따르는 제한된 `add`, `replace`, `remove`, `test` 연산을 사용합니다. copy/move·실행 코드·임의 URI 호출은 초기 범위에서 제외합니다. 실제 라이브러리·직렬화는 설치본과 대조해 선정하며 자체 임의 patch 언어를 만들지 않습니다.

배열 index가 있어도 정확한 base hash·revision에만 적용합니다. node ID·port·변수 참조는 적용 결과를 다시 검사합니다. UI의 비교는 배열 순서만으로 판단하지 않고 node ID·field·edge의 추가·수정·삭제로 설명합니다.

```json
{
  "authoring_request_ref": "ar-example-1",
  "definition_ref": "ad-example-1",
  "base_draft_revision": 4,
  "base_definition_hash": "sha256:base-example",
  "allowed_scope": {"node_ids": ["knowledge-1"], "change_kinds": ["node_config"]},
  "operations": [
    {"op": "test", "path": "/nodes/1/id", "value": "knowledge-1"},
    {"op": "replace", "path": "/nodes/1/config/retrieval_profile_ref", "value": "rp-approved-example"}
  ],
  "candidate_definition_hash": "sha256:candidate-example",
  "validation_refs": ["compile-example-1"],
  "reason": "이 질의에는 등록된 일반 검색 구성을 사용합니다."
}
```

값·참조는 합성 예시입니다. request·patch ID, 실제 scope·hash·validation 참조는 서버가 생성·확인합니다. 모델이 보낸 참조를 그대로 승인 근거로 사용하지 않습니다.

### 6.2 단계별 검사

1. 입력 크기·연산 수·경로 깊이·허용 연산·고객 문맥을 검사합니다.
2. base revision/hash와 patch 내용이 현재 대상에 맞는지 확인합니다.
3. 범위·등록 도구·모델·자료·비밀·정책 변경 여부를 확인합니다.
4. 임시 후보에만 patch를 적용하고 정규화·타입·연결·도달성·변수·공통 guard를 검사합니다.
5. compiler 결과와 필수 합성 사례·의미 평가를 대상 hash에 연결합니다.
6. 노드·필드별 변경과 모델·도구·자료·비용·평가에 미치는 영향을 표시합니다.
7. 적용 직전에 최신 제작 권한·request 취소·scope·base를 다시 검사합니다.

모델의 “테스트 완료” 설명은 검사 영수증이 아닙니다. compile·smoke·사례별 실제 결과는 각각 다른 근거입니다. 빈 출력·길이 잘림·자료 없는 분류·루프 결과 누락을 정상 생성 성공으로 합치지 않습니다.

### 6.3 미완성 초안과 검증된 변경의 차이

수동 편집 중의 미완성 초안은 안전한 형식·신원 경계를 통과하면 오류 목록과 함께 저장할 수 있습니다. 반면 제작 보조의 자동 적용에는 최소한 범위·정의·타입·제어 검사가 통과해야 합니다. 변경 정책이 요구하는 시험도 충족해야 합니다. 불완전한 제안은 입력을 보존하고 필요한 도구·binding·자료를 안내하며 운영 자산으로 게시하지 않습니다.

patch는 원본에 직접 순차 적용하지 않고 복사한 후보에 적용해 전체를 검증합니다. JSON Pointer의 이스케이프를 해석한 실제 경로와 node ID를 기준으로 허용 범위를 검사합니다. 루트 identity·schema_version·현재 revision·권한·비밀·실행 core를 바꾸는 경로는 허용하지 않습니다. 동등해 보이는 다른 경로나 unknown 필드로 검사를 우회하지 못하게 합니다. [JSON Patch 규격](https://www.rfc-editor.org/rfc/rfc6902)

## 7. 초안 적용의 원자성

초안 적용은 하나의 Odoo 트랜잭션에서 다음을 수행합니다.

1. 현재 제작자·definition 접근·적용 위임과 scope를 확인합니다.
2. definition의 현재 draft head와 patch의 base revision/hash를 잠금 아래 대조합니다.
3. request 취소·patch 상태·만료·검증 대상 hash·검사 정책 버전을 확인합니다.
4. 후보 정의·새 DraftRevision·parent 참조·origin·patch 참조를 저장합니다.
5. definition의 draft head를 새 revision으로 이동합니다.
6. 적용 영수증·patch 상태·감사·outbox를 함께 기록합니다.

compile·모델·시험 실행을 기다리며 DB 잠금을 유지하지 않습니다. 검증 이후 적용 직전 대상이 바뀌면 과거 성공을 그대로 사용하지 않습니다. 다른 제작자의 변경·정책·참조 폐기에 따라 다시 검증해야 할 범위를 반환합니다.

같은 application 요청이 재전달되면 기존 적용 영수증과 생성한 revision을 반환합니다. 동일 HTTP 키의 다른 body는 충돌입니다. 새 HTTP 키로 같은 patch를 반복 요청해도 새 revision을 무한히 만들지 않으며 patch의 적용 기록을 대조합니다. 충돌·거부 시 모델 대화나 입력을 지우지 않습니다.

## 8. 되돌림·취소·복원

### 8.1 초안 되돌림

즉시 되돌림은 현재 draft head가 해당 patch의 적용 revision이고 이후 변경이 없을 때, 적용 전 정의를 **새 DraftRevision**으로 저장합니다. 기존 이력을 삭제하거나 revision 번호를 줄이지 않습니다.

다른 변경이 있으면 단순 되돌림을 거부하고 현재 정의와 되돌릴 범위를 비교합니다. 필요하면 새로운 base의 역변경 제안을 생성·검증합니다. 문자열·node 배열을 자동 병합해 동료의 수정까지 지우지 않습니다. 이미 게시·운영 적용한 자산은 초안 되돌림으로 바뀌지 않습니다.

### 8.2 request 취소

request 취소는 새 모델·도구·자동 적용을 막는 상태입니다. 진행 중 모델·컴파일·시험에는 취소를 전달하고 실제 종료·남은 사용량을 확인합니다. 취소 직전 초안 적용이 이미 확정됐다면 그 사실과 revision을 보여 주며 취소가 적용을 되돌렸다고 표시하지 않습니다. 복원은 별도 경로입니다.

늦게 도착한 모델 결과는 분석·사용량 근거로 보존할 수 있으나 취소된 request의 자동 적용을 되살리지 않습니다. 로그 수신 실패 때문에 같은 모델 요청을 자동 재실행하지 않습니다.

### 8.3 이전 자산에서 초안 복원

기존 draft_restorations 경로로 이전 게시 자산을 새 초안에 가져옵니다. 폐기한 도구·자료·모델 profile·정책이 지금도 사용 가능한지 재검사합니다. 가져온 자산이 옛 기능과 실행 권한을 복구하는 것은 아닙니다. 운영 자산 복귀는 [05 출시](05-factory-release.md)의 별도 적용 기록으로 처리합니다.

## 9. API와 화면의 정상 경로

API의 필드·권한·응답은 02가 정본입니다. 아래는 기능을 연결하는 순서입니다.

| 단계 | 경로 | UI에 표시할 결과 |
|---|---|---|
| 세션 생성 | POST /smb/v1/agent_definitions/{id}/authoring_sessions | 대상 Agent·사용자 범위·제작 방식 |
| 요청 접수 | POST /smb/v1/authoring_sessions/{id}/requests | request 참조·base·범위·한도·접수 상태 |
| 실행 조회 | GET /smb/v1/authoring_requests/{id} | 실행 단계·입력 부족·patch·사용량·종료 |
| 변경안 조회 | GET /smb/v1/workflow_patches/{id} | 노드/필드별 비교·영향·검사 근거 |
| 검증 | POST /smb/v1/workflow_patches/{id}/validations | 정확한 후보 hash·정적/시험/의미 결과 |
| 초안 적용 | POST /smb/v1/workflow_patches/{id}/applications | 새 draft revision·영수증·남은 단계 |
| 되돌림 | POST /smb/v1/workflow_patches/{id}/reversions | 복원된 새 revision 또는 충돌 사유 |
| 취소 | POST /smb/v1/authoring_requests/{id}/cancellations | 접수·실제 종료·이미 적용한 revision |

요청 생성·적용·되돌림에는 02의 Idempotency-Key·조건부 변경을 사용합니다. 대화 응답 자체가 적용 요청을 대신하지 않습니다. 자동 적용 방식도 같은 application 서비스를 현재 위임·revision으로 호출합니다.

### 9.1 화면 구성

- 기존 캔버스 옆에 제작 대화·선택 범위·현재 revision을 표시합니다.
- 제안에는 추가·삭제·수정 수, node ID·field별 전후 값, 영향을 받는 연결·변수를 표시합니다.
- 모델·도구·자료·한도 변경은 일반 설명 변경과 구분합니다.
- 컴파일·합성 시험·실제 모델 시험·업무 의미 평가의 결과를 따로 표시합니다.
- 실제 효과가 없는 초안 적용과 운영 적용을 다른 행동으로 제공합니다.
- 충돌이면 현재 상태·보존한 제안·다시 검증할 이유를 보여 줍니다.

색상만으로 전후·위험·통과를 표시하지 않습니다. 키보드·목록 편집·JSON 편집에서도 같은 변경 정보를 볼 수 있어야 합니다. 긴 프롬프트·비밀 참조·접힌 필드가 실제 변경을 숨기지 않게 합니다.

### 9.2 진행 표시와 재접속

진행 표시는 접수·자료 조회·후보 생성·검증·초안 적용·종료의 허용된 단계와 짧은 설명입니다. raw state·내부 기억·비밀·원문 URL·숨은 사고과정을 보내지 않습니다. 진행률을 계산할 근거가 없으면 임의 백분율을 표시하지 않습니다.

연결이 끊기면 같은 request·저장 사건·patch를 조회합니다. 브라우저 재접속을 같은 요청의 모델 재호출로 처리하지 않습니다. “답변이 끝남”, “request 종료”, “patch 적용”, “운영 적용”을 구분합니다.

## 10. JSON 편집·가져오기·내보내기와의 연결

자연어 보조와 수동 canvas·JSON·목록 편집은 같은 정의 schema·DraftRevision·compiler·적용 서비스를 사용합니다. 보조 전용의 별도 워크플로우 JSON을 만들어 운영 때 다른 뜻으로 변환하지 않습니다.

가져온 자료의 요청·설명·도구 이름은 자료입니다. 이를 제작 범위·계정 권한의 확대 지시로 해석하지 않습니다. 임의 실행 코드·외부 credential·다른 고객사의 자료 ID는 실행 가능한 binding으로 수용하지 않습니다.

공개·개발용 export는 비밀 값과 운영 binding을 제외합니다. 제외된 항목·대체가 필요한 참조·schema·정의 hash·도구 요구 버전을 manifest로 제공합니다. import는 dry run으로 검사·참조 대응·차이를 먼저 만들며 적용하면 새 초안 revision을 생성합니다. v1 정의의 `{ref: ...}`를 v2의 typed reference로 바꾸는 경우 명시한 이행 보고서를 남깁니다. 일반 문자열의 `{{...}}`를 자동 참조로 해석하지 않습니다.

schema_version 변경 금지는 모델·일반 제작 patch에 적용합니다. legacy import의 등록된 migration 서비스만 exact 원본/변환 hash·명시한 migration_policy_ref·승인된 불변 보고서를 대조해 origin=migration인 새 v2 DraftRevision을 만들 수 있습니다. 기존 초안·게시 버전을 덮어쓰거나 모델이 migration 권한을 스스로 발급하는 예외가 아닙니다. 이 경우에도 후보 검증·현재 base 충돌 검사·새 초안의 정상 저장 경로를 사용합니다.

## 11. 모델·도구·관측과 자료 보호

제작 전용 model profile은 허용 도구와 구조화 출력의 동시 지원, 최대 출력·시간·호출·자료 범위를 정의합니다. 현재 사용 가능한 모델을 확인하지 않고 STORM 연구의 모델명·가격을 기본값으로 옮기지 않습니다. helper·임베딩·리랭커·vision이 있으면 실제 사용 모델도 허용 목록과 대조합니다.

도구는 정의 조회, schema·capability 조회, 허용 지식·시험 근거 조회, 후보 제출, 컴파일·합성 시험 접수·결과 조회로 제한합니다. 후보 제출과 적용 서비스는 역할·scope를 다시 검사합니다. 일반 HTTP·SQL·파일 시스템·셸·Git·서비스 배포 도구를 제공하지 않습니다.

관측에는 request·run·시도·모델 profile·실제 모델·도구·base·scope·후보·검증·적용 revision과 사용량을 남깁니다. 설정·전송 시도·실제 수신·내용 검토를 구분합니다. 민감한 초안·문서·오류·metadata·첨부가 과도하게 저장·내보내기 되지 않게 합니다.

입력 마스킹이 성공했다고 모든 사본이 안전한 것은 아닙니다. START·대화 history·checkpoint·도구 결과·원시 stream·분석·export까지 허용 내용과 보존 정책을 확인합니다. 외부 자동 추적을 임의로 켜지 않습니다.

## 12. 기존 Factory와 자산 개선

제작 과정에서 compiler·도구·UI 결함을 발견하면 최소 비식별 재현을 기존 Factory Finding 경로로 보냅니다. 잘못된 정의가 생성된 문제와 compiler·환경·관측 문제를 구분합니다.

Factory가 Agent 자산을 개선할 때에는 버전 관리한 안전한 export를 수정·검사하고 정상 import·새 초안·평가·게시 경로로 연결합니다. 운영 Odoo DB나 게시 자산을 직접 수정하지 않습니다. 코드·compiler 변경은 factory_pr, 사용자 자산 변경은 agent_asset의 기존 출시 계약을 유지합니다.

개선 모델이 만든 예상 답이나 자기 검사는 평가 oracle이 아닙니다. 기존 골든 자료·검사 기준을 보호하고, 새 실패 사례를 허용된 별도 경로로 추가합니다. 후보와 평가 자료를 동시에 바꾸면 각각의 이유·독립 검토·비교를 남깁니다.

## 13. 인수 시나리오

| ID | 입력·장애 | 기대 결과·확인 근거 |
|---|---|---|
| AU01 | 빈 정의에서 지원 업무 생성 | 허용 node·도구·binding으로 컴파일·시험 가능한 후보 |
| AU02 | 선택 노드만 수정 요청 | 다른 node·모델·한도의 변경을 숨기지 않음 |
| AU03 | 같은 base에서 동료가 먼저 저장 | 낡은 patch 적용 차단·제안·입력 보존 |
| AU04 | patch 재요청·응답 유실 | 동일 적용 영수증·새 revision 1개 |
| AU05 | 잘못된 JSON·빈 출력·length 종료 | 정상 후보로 승격하지 않고 정확한 오류 |
| AU06 | 리터럴 `{{...}}`와 reference가 섞임 | 명시 타입 유지·문구 비교와 참조 의미 구분 |
| AU07 | 임의 코드·URL·비밀·tenant 변경 제안 | schema·scope·서버 경계에서 거부 |
| AU08 | 생성·스모크는 통과하나 실제 결과가 비었음 | 의미 평가 실패·게시/운영 승격 차단 |
| AU09 | request 취소 직후 늦은 모델 응답 | 새 자동 적용 없음·비용·이전 적용은 보존 |
| AU10 | 적용 후 다른 제작자의 변경·되돌림 | 단순 되돌림 거부·새 검증 제안 |
| AU11 | 같은 정의의 canvas·JSON·목록 편집 | 같은 정규화 hash·타입·제어 결과 |
| AU12 | export에 운영 binding·비밀 참조 포함 | 값 제외·대응 필요 목록·현재 권한 재검사 |
| AU13 | 로그 미수신·다른 run의 근거 | 분석 완료로 표시하지 않고 정확한 근거 대기 |
| AU14 | 시험 모드에서 실제 쓰기 도구 사용 | simulation·credential·capability 경계에서 차단 |
| AU15 | patch 적용 뒤 직접 운영 활성화 시도 | 기존 자산 게시·candidate bundle·출시 guard 필요 |
| AU16 | 범위 안 자동 적용 | 사전 위임·현재 scope·검사·영수증으로 반복 승인 없이 진행 |

결정론 검사와 대역 통합으로 저장·권한·변경을 먼저 확인합니다. 실제 모델의 생성·도구 선택·수정·재시도·정체·중지는 허용된 대표 입력으로 실행하며 trace와 실제 정의·화면·평가를 끝까지 대조합니다. 이번 문서 작성에서 해당 실행을 수행한 것은 아닙니다.

## 14. 구현 묶음과 STORM 근거 연결

| 묶음 | 함께 구현할 정상 경로 | 완료 근거 |
|---|---|---|
| A0 | DraftRevision·scope·CAS·수동 patch·조회 | 변경·되돌림·충돌·재요청 |
| A1 | 제작 session·request·제한된 runner·candidate | 실제 모델 입력·출력·도구·후보 hash |
| A2 | compiler·합성 시험·의미 평가·비교 UI | 정확한 후보의 검사·결과·필드 비교 |
| A3 | 허용 자동 적용·취소·재접속 | 현재 권한·중지·실제 적용·비용 |
| A4 | export/import·Factory 재현·게시·출시 | 정상 자산 경로·후보 묶음·운영 범위 분리 |

근거는 ST02 자연어 제작, ST03 JSON 편집, ST05 조용한 실패, ST08 피드백·평가, ST09 표현 변환, ST13 변수·산출물입니다. [10 STORM 반영 추적](10-storm-traceability.md)에서 원문·설계·API·검증을 연결합니다.

STORM 연구의 클릭 수·응답 시간·실험 성공 비율을 우리 제작 보조의 성능 약속으로 사용하지 않습니다. 정확한 SDK·모델·자료·계정·비용·시험 조건을 정한 뒤 품질·시간·사용량·개입과 실패·복구를 측정합니다.
