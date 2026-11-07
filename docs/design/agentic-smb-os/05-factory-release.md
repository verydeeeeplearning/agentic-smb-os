# 05. 기존 Factory Loop 연결과 출시·업무 결과 확인 설계

작성일: 2026년 11월 6일  
상태: 구현 전 상세 설계 기준선 v0.2  
책임 범위: 제품 사건→재현→기존 개발 Factory→출시→결과 확인·복구  
연결 문서: [데이터·API](02-data-api.md), [Agent 실행](03-agent-runtime.md), [Connector](04-connectors.md), [지식 생명주기](08-knowledge-lifecycle.md), [제작 보조](09-authoring-assistant.md)

후속 구현 안내: I5의 첫 경로로 검색 설정 회귀의 실제 실패·피드백→고정 사례→I4a 개선→같은 기준의 실제 모델 비교→Linux Docker 보호 검사→합성 자산 게시를 연결했습니다. 현재 범위는 [I5 기록](../../implementation/agentic-smb-os/07-feedback-improvement.md)을 따릅니다. 기존 Factory는 상태만 조회했고 미연결 상태입니다. 아래 코드 수정·PR·ReleaseRecord·운영 적용 전체가 구현됐다는 뜻은 아닙니다.

이후 I6에서 [별도 SQLite 출시 제어·로컬 합성 자산 적용·실제 업무 확인·복귀](../../implementation/agentic-smb-os/08-release-application.md)를 구현했습니다. 정본 출시 원장과 Odoo 대상 기록을 분리하고 같은 operation의 응답 유실 대사·현재 적용 버전·진행 Goal pin·복귀 후 실제 업무를 확인했습니다. 구현 대상은 게시 자산과 한 개의 로컬 합성 환경입니다. 아래의 factory_pr·코드 artifact·다중 고객 운영 적용·원장 정정·상시 관측 전체를 완료한 것으로 확대하지 않습니다.

## 1. 목표와 변경하지 않을 기반

Odoo 업무 Agent가 매장 목표를 수행하면서 발견한 소프트웨어 문제를 기존 Factory Loop 0.3.0에 연결합니다. 새 모델 harness를 만들지 않습니다. 현재 로컬 데몬·SQLite·네이티브 Codex/Claude Code·작업별 worktree·검사·독립 검토·draft PR·현재 head CI 흐름을 재사용합니다. Warp는 비교 자료이며 구현의 출발점은 사용자 Factory입니다.

이 문서에서 제품 사건, 재현 자료, 평가 기록과 ReleaseRecord는 추가 설계입니다. 지금 플러그인에 배포·운영 데이터 복구 기능이 구현돼 있다고 해석하지 않습니다. 목표는 코드 수정의 반복뿐 아니라 실제 실패의 해소, 기존 정상 업무 유지와 비용 확인까지 연결하는 것입니다.

출시 후보는 `source_kind=factory_pr / agent_asset`으로 구분합니다. 애플리케이션 코드·compiler·Git 관리 설정은 기존 Factory의 ready와 실제 PR·병합 검증을 거칩니다. 빌더가 만든 불변 게시 자산은 정상 컴파일·평가·배치 위임을 확인해 별도 자산 후보로 적용하며 불필요한 PR을 요구하지 않습니다. 두 경로 모두 운영 AgentDeployment 활성화 전에 ReleaseRecord의 적용 정책을 통과합니다.

v0.2는 지식 교정·index·snapshot, 자연어 제작 patch와 피드백의 개선 경로를 위 두 출처에 연결합니다. STORM의 생성·실행 검사 통과 뒤 빈 결과, 파싱 라벨 오류, Dev/Live 복귀 범위와 비용 차이를 고정 회귀로 다룹니다. 당시 연구 수치는 06의 시험 자료 설명이며 우리 제품의 성능 보장이 아닙니다. 기존 native Codex/Claude의 실행·상태·검사·게시 계약은 바꾸지 않습니다.

## 2. 기준 패키지와 검증 수준

| 항목 | 정적 조사 기준 |
|---|---|
| 전달 패키지 | `C:\Users\aquap\Desktop\Factory-Loop\artifacts\plugins\factory-loop-codex-0.3.0.zip` |
| 패키지 버전 | `0.3.0+build.a60123ddbdf0` |
| ZIP SHA-256 | `e0c192f15bed19f22ba29396ed39666ab108a7b919a540d44ccc1bd7625296f7` |
| 실행 번들 SHA-256 | `2c5a4591134c8f6ed344c4411caecb7737208d514ed15031cac08bc5d4c5d327` |
| 설치본과의 관계 | 보존된 설치 근거의 `build.63bbd685b6c6`과 전달 ZIP을 구분 |
| 소스 기준 | Factory Loop 저장소의 HEAD·변경 여부를 조사 시점별로 기록 |
| 현재 개발 계약 | 연결 저장소 1개·직렬 작업, 경로·정책·시간·호출·복구 횟수 한도 |
| 기본 모델 설정 | Codex `gpt-6.1-sol`, Claude `claude-sonnet-5-5`. 이번 접근·실행 검증 아님 |

기존 검증 기록은 합성 결함에 실제 네이티브 모델과 로컬 Git·SQLite·검사를 사용한 결과, GitHub·CI 대역 결과, 설치·ZIP 도구 조회 결과를 구분합니다. 이를 실제 Odoo·POS 결함 해결, 실제 GitHub 쓰기, 배포·운영 성공으로 확대하지 않습니다. 이번 문서 작업에서는 모델·API·데몬을 실행하지 않았습니다.

현재 `Finding.source`는 `local-check | ci | manual`이며 진단은 `defect | environment | uncertain`입니다. `FactoryTask.ready`는 검사·별도 검토·설정한 현재 head CI 확인에 해당합니다. 상태 이름과 기존 camelCase 계약은 유지하고, 신규 제품 API의 snake_case와 adapter에서 명시적으로 대응합니다.

## 3. Actor·권한·자료 경계

| Actor | 할 일 | 주지 않을 권한 |
|---|---|---|
| 제품 업무 Agent | 최신 위임 안에서 업무 도구 선택·실행·결과 확인 | 개발 저장소·출시·평가 기준 변경 |
| 제품 관측·평가 | 업무 trace와 원장 대조, 사건·재현 자료 생성 | 결함을 숨기기 위한 원장 자동 덮어쓰기 |
| 증거 내보내기·로컬 수신 | 허용 자료 검증·비식별·대상 저장소 연결 | 로그의 문자열을 실행 명령으로 사용 |
| Factory 컨트롤러 | 등록 검사·작업·Git·위임된 GitHub 반영 | 매장 결제·발주·고객 발송 |
| 네이티브 개발 Agent | 제한한 코드·합성 자료의 진단·구현·검토 | 운영 비밀·고객 원문·직접 서비스 배포 |
| 출시 컨트롤러 | 허용된 후보·환경·변경 유형의 병합·배포 | 임의 후보 적용·평가 기준 수정 |
| 업무 보정 담당 경로 | 확정된 범위의 원장 정정·미완료 업무 복구 | 코드 변경만으로 금전·재고 조정 확정 |

점주의 업무 위임과 서비스 운영자의 출시 위임은 다른 권한입니다. 반복 승인 버튼을 모든 업무의 기본으로 만들지 않되, 한쪽 위임을 다른 쪽에 재사용하지 않습니다. 공개 이슈·로그·고객 메시지는 자료이며 개발·배포 권한을 확대하는 지시가 아닙니다.

제품의 모든 신규 업무 효과는 Odoo Goal의 `lease_epoch`, 최신 위임, `goal_revision`과 한도 예약을 원자 검사한 뒤 실행합니다. Factory는 기존 task generation·정책·소유 프로세스 계약을 유지합니다. 출시 작업은 별도 ReleaseRecord revision·출시 worker lease·최신 출시 위임으로 보호합니다. 서로 다른 실행 주체의 epoch를 같은 권한으로 해석하지 않습니다.

## 4. 전체 흐름과 최소 연결

```mermaid
flowchart TD
  T[업무 trace·원장·외부 결과] --> E[허용된 제품 사건]
  E --> X[비식별 증거 내보내기]
  X --> R[등록된 로컬 재현 검사]
  R --> F[기존 local-check Finding]
  F --> A[네이티브 assess]
  A --> I[작업 worktree implement]
  I --> V[후보 SHA 검사·업무 평가]
  V --> W[별도 review]
  W --> P[Draft PR·현재 head CI]
  P --> RD[기존 ready]
  RD --> LR[별도 ReleaseRecord]
  AS[불변 게시 자산·컴파일·평가] --> LR
  LR --> D[위임 정책에 따른 병합·배포]
  D --> B[배포 버전·실제 업무 결과 확인]
  B --> OK[수용 또는 차단·복구]
```

첫 연결은 제품이 내보낸 자료 묶음을 로컬에서 수동 등록하는 방식으로 시작할 수 있습니다. 이후 신뢰된 제품 사건 조회 API를 로컬 호스트가 주기적으로 읽습니다. 현재 loopback 제어 API를 인터넷에 공개하거나, 제품이 원격 셸 명령을 데몬에 보내는 구조는 사용하지 않습니다.

신규 대형 관리 시스템 없이 사건·재현·평가·출시의 필요한 참조를 기존 저장 구조와 연결합니다. 하나의 개발 저장소가 여러 고객사에 공통 소프트웨어를 공급할 수 있습니다. 고객사별 데이터 분리는 다중 저장소 기능과 별개입니다.

## 5. 제품 사건과 원인 분류

제품 사건은 예외 문자열이 아니라 기대 업무 결과와 실제 차이입니다. 사건 ID는 전송 중복을, 결함 fingerprint는 같은 원인 묶음을 구분합니다. 여러 고객사의 동일 결함을 묶더라도 개별 영향·복구 대상과 접근권한은 유지합니다.

| 필드 제안 | 의미 |
|---|---|
| `incident_id`·`occurred_at`·`received_at` | 발생·전송·수신과 중복 구분 |
| `trusted_source_ref` | 허용 제품·환경·저장소 연결. body가 권한 선택 불가 |
| `tenant_evidence_ref`·`store_evidence_ref` | 비식별 참조와 권한 있는 조회 위치 |
| `goal_ref`·`runtime_thread_id`·`run_refs` | 한 목표·안정된 thread·하위 실행 연결 |
| `operation_refs`·`external_effect_refs` | 불명·완료·중복 외부 효과 확인 |
| `expected`·`observed`·`impact` | 잘못된 결과와 업무·금전·권한 영향 |
| `version_refs` | 코드·모델 profile·prompt·tool·정책·자료 버전 |
| `evidence_refs`·`redaction_report_ref` | 실제 조회 가능한 증거와 가림 결과 |
| `fingerprint`·`reproduction_ref` | 원인 묶음과 재현 자료 연결 |

원인 분류는 기존 assess의 세 가지 판정을 유지합니다. 상세 사유에는 자료 누락·모델 판단·도구 계약·권한·상태 저장·API/화면·환경·관측 누락을 구분합니다. 자료가 올바르게 제공됐는지 확인하지 않고 프롬프트 결함으로 단정하지 않습니다.

| 상황 | 우선 경로 | 개발 과제로 만들 조건 |
|---|---|---|
| 공급자 일시 장애·인증 만료 | 제한된 갱신·대기·재수집 | 복구·차단·상태 표시가 계약과 다를 때 |
| 실제 재료 납기 지연 | 업무 대안·재계획 | 지연 누락·잘못된 완료 선언이 있을 때 |
| 직원이 이미 처리 | 현재 상태·효과 대사 | 동시성 때문에 같은 효과를 다시 만들 때 |
| 올바른 자료에서 잘못된 도구 선택 | 실제 입력·도구·응답 대조 | 재현 평가로 판단·도구 설명의 문제 확인 |
| trace 수신 누락 | 관측 장애 복구 | 설정·전송·조회 코드 결함이 재현될 때 |

관측 장애 때문에 원래 업무를 다시 실행하지 않습니다. 업무가 이미 끝났을 수 있으므로 trace 누락은 `waiting_reason=trace_unavailable` 또는 검증 미완료로 남기고 실제 효과를 우선 대사합니다.

## 6. 증거 내보내기·비식별·재현

### 6.1 내보내기 허용 조건

원본 trace의 허용된 모델 입력·응답, 도구 인자·결과, 상태 전이·지연·사용량을 확인합니다. 비공개 사고과정 수집을 요구하지 않습니다. 해시나 최종 성공 표시만 남겨 의미 검토를 완료 처리하지 않습니다.

- 제품 관측 목적지와 보존·외부 전송 정책을 먼저 확인합니다. 새 자동 exporter를 임의로 켜지 않습니다.
- 고객 원문·이름·연락처·결제 식별자·인증정보는 제거하거나 권한 있는 참조로 치환합니다.
- 여러 참조의 대응관계가 재현에 필요하면 합성 ID를 일관되게 매핑합니다. ID를 모두 지워 중복 원인을 없애지 않습니다.
- 비식별 후에도 고객사·점포 접근 경계를 유지합니다. 이슈·PR에는 공개 가능한 요약과 합성 재현만 넣습니다.
- 원본과 내보낸 사본·평가 자료·조회 기록의 보존·삭제를 연결합니다. 사본 삭제가 원장 삭제를 의미하지 않습니다.

재현 묶음에는 schema version, 허용 runner 참조, 초기 상태, 사건 순서·시간, 기대 원장·화면, 금지 효과, 원천·모델·평가 모드와 버전을 둡니다. 자료가 명령·개발 PC 경로·환경변수를 지정하지 못하게 합니다. `registered_runner_id`도 자료가 임의 선택하는 권한이 아니라 신뢰된 등록표와 출처 정책으로 검증합니다.

### 6.2 재현 전략

정확한 금액·상태·권한·중복은 결정론 검사로 판정합니다. Agent 선택·재계획은 같은 자료·도구 계약과 실제 모델을 포함한 제품 경로로 평가합니다. 결정론 모델 대역의 통과를 실제 판단 품질로 표시하지 않습니다.

외부 결제·발송·삭제는 대역이나 허용된 시험 환경을 사용합니다. 테스트라는 이름만으로 실제 효과가 없는 환경이라 가정하지 않습니다. 기존 성공 거래를 다시 실행해 재현하지 않고 원문·영수증·합성 사건을 사용합니다.

수정 전 후보에서 동일 차이가 재현되지 않으면 원인 확정과 자동 구현을 보류합니다. 불확실 상태를 없애려고 보호 조건을 낮추지 않습니다. 외부 환경이 막혀도 형식·계약·로컬 데이터 불변식 등 독립 작업은 계속합니다.

### 6.3 지식·제작·피드백 실패의 무손실 재현

여기서 무손실은 실제 실패의 인과관계·타입·버전·사건 순서를 보존한다는 뜻입니다. 고객 원문·비밀을 전부 복사한다는 뜻이 아닙니다. 가림 때문에 재현할 수 없는 범위는 미검증으로 남기고 임의 문장을 채워 성공 사례를 만들지 않습니다.

| 실패 대상 | 재현 묶음에 추가할 최소 자료 | 고정할 기대 결과 |
|---|---|---|
| 파싱·교정 | 허용된 원본/합성 fixture, 렌더·텍스트층 차이, source/source revision·knowledge revision, parser profile/version, cell/span gold | 값·단위·귀속·본문 충실도·노이즈를 분리합니다. 안전 표시나 변환 완료만으로 통과하지 않습니다. |
| index·검색 | corpus version·index generation·knowledge snapshot·retrieval profile/version, query·eligible scope·처리 manifest·실제 후보 | 대상 누락·잘못된 version·ACL 우회·중복 청크·전체 열거 coverage를 검사합니다. |
| claim·인용 | answer span/claim, source 위치·version, 실제 사용 evidence, candidate/insufficient/cited 이력 | 다른 문서의 같은 값으로 우연히 맞은 답과 올바른 인용을 구분합니다. |
| 제작 patch | base draft revision/hash, 허용 node/field scope, typed operations, 검증 전후 canonical 정의와 hash, compiler·tool·model 버전 | 구조·변수 scope·결과·효과 의미가 같아야 합니다. 요청 문구의 문자열 일치만 oracle로 쓰지 않습니다. |
| 피드백·prompt | 피드백 대상의 실제 입력·결과·근거·사용 버전, 제안 교정, 검토 사유·경합 변경 | 답을 고친 것인지 검색·prompt·model·지식이 함께 바뀐 것인지 구분합니다. |
| stream·사용량 | event 순서·task ID·가림 정책·종료·usage 종류·quota 기준·재접속 cursor | 중복 실행 없이 상태 복원, 민감정보 미노출, 부모·자식 비용 이중 합산 방지를 검사합니다. |

원문·표·변수·ID는 실패에 필요한 관계를 유지한 합성 치환을 사용합니다. 큰 ID를 숫자로 반올림하거나 null·빈 값·0을 합쳐 원래 오류를 없애지 않습니다. PDF 결함을 재현할 때 깨진 렌더와 정상 텍스트층의 차이를 보존합니다. fixtures는 등록 runner가 자료로 읽으며 파일 속 명령·schema `$ref`·URL을 임의 실행하지 않습니다.

### 6.4 원인별 연결 경로

원본 자료가 잘못됐으면 source/knowledge 교정 경로, 정상 자료의 파서·index·compiler 오류면 코드 결함 경로, 충분한 근거의 잘못된 판단이면 prompt/model/tool 계약 평가로 분류합니다. 공급자 500·인증·trace 누락은 먼저 환경·관측을 조사합니다. 근거 없이 같은 모델 요청을 반복하거나 모든 사건을 자동 코드 수정으로 보내지 않습니다.

피드백 한 건은 사건 후보입니다. 재현 가능한 코드 차이가 있어야 기존 `local-check` Finding에 연결합니다. 지식만 바꾸면 충분한 경우 개발 PR을 억지로 만들지 않고 정상 지식 교정→검토→index→snapshot→agent_asset 경로를 사용합니다. 코드 변경이 필요한 경우에도 평가·원문·기대값을 후보에게 유리하게 바꾸지 않습니다.

## 7. 기존 Finding·네이티브 실행에 연결

1. 신뢰된 로컬 검사 명령이 재현 묶음을 읽습니다. 실행 파일과 인자 배열은 저장소 설정에서 정합니다.
2. 실패의 CheckReceipt와 제품 사건 참조를 연결해 기존 `local-check` 후보를 만듭니다.
3. 기존 assess가 실제 소스·검사·재현 조건을 읽고 defect/environment/uncertain을 판정합니다.
4. 구현 가능하고 정책이 허용하면 작업별 worktree에서 기존 implement를 실행합니다.
5. 컨트롤러가 수정 commit에서 등록 검사와 업무 평가를 수행합니다.
6. 별도 review 실행이 diff·요구·검사·평가 근거를 읽습니다. 구현자가 쓴 성공 요약만으로 pass를 판단하지 않습니다.
7. 기존 외부 반영·중복 방지·draft PR·CI 흐름으로 연결합니다.

새 Finding source enum이나 별도 코딩 Agent 루프는 첫 단계의 필수 요소가 아닙니다. 기존 camelCase 필드는 adapter 내부에서 유지합니다. 제품 `incident_id`와 Factory `sourceFindingId`·`runIds` 등은 명시적 연결표로 대응하며 포맷을 조용히 바꾸지 않습니다.

실제 GitHub·대상 CI 연결은 기존 합성 검증과 별도 인수합니다. 첫 조회의 기준선, 이슈 표식, 외부 반영 intent/uncertain/applied와 현재 head를 대조해 응답 유실 후 중복 게시를 막습니다. 사용자가 만든 일반 PR을 팩토리 소유 작업처럼 수정하지 않습니다.

Factory가 빌더 자산의 개선안을 만들 때도 운영 DB나 AgentDeployment를 직접 수정하지 않습니다. 허용된 versioned export에서 변경안을 만들고 정상 import로 새 초안을 생성합니다. 고객 문맥·원본 자산 revision·정의 schema를 검사한 뒤 컴파일·평가·불변 게시를 거쳐 agent_asset 후보로 연결합니다. 개발용 PR이 있으면 provenance로 보존하되 그것을 운영 자산의 import·게시·적용 권한으로 해석하지 않습니다.

### 7.1 authoring assistant와 Factory의 분리

자연어 제작 보조는 `create_agent`와 read·draft patch·compile·simulated test의 제한된 도구를 사용하는 별도 제작 scope입니다. 제품 Goal의 매장 효과·출시 자격증명·native 개발 CLI를 받지 않습니다. 생성한 patch를 실제 초안에 적용하는 권한과 운영 배치 활성화 권한도 구분합니다. 정본은 09입니다.

제작 보조의 실패가 compiler·schema·입출력 노드 코드 결함이면, 비식별 versioned export와 재현 사례를 기존 Factory에 전달합니다. Factory는 이미 있는 네이티브 assess/implement/check/review를 사용합니다. 개발 Agent가 운영 초안을 직접 덮어쓰거나 임시 SQL·API로 상태를 건너뛰지 않습니다.

수정 export의 정상 import는 base draft revision/hash, typed binding의 literal/reference, allowed scope와 candidate definition hash를 검사합니다. 충돌이면 기존 초안·제작자의 입력을 보존하고 새 후보로 재계산합니다. apply와 revert는 각각 새 불변 DraftRevision을 만들며 과거 이력을 지우지 않습니다. compile·simulated test 결과는 정확한 후보 hash에 연결합니다. 운영 적용은 게시 자산과 별도 release 인가가 있어야 합니다.

## 8. 평가 기준·보호 경로·예산

### 8.1 보호된 검사와 신규 사례

기본 보호 경로의 테스트·스크립트·정책을 자동화 편의를 위해 통째로 풀지 않습니다. 새로운 실패를 회귀 자료로 추가하는 일과 기존 기대값·임계값을 바꾸는 일은 권한과 검토를 구분합니다.

| 변경 | 처리 |
|---|---|
| 데이터 형식의 합성 사례 추가 | 지정 경로·schema·크기·금지 정보 검사 뒤 허용 |
| 기존 기대값·평가 임계값 수정 | 별도 기준 변경으로 분류하고 후보 코드와 독립 검토 |
| 검사 삭제·실행 제외·정책 완화 | 통과를 위한 구현 수정에 포함할 수 없음 |
| 새 실행 스크립트·의존성 | 자료 추가로 위장하지 않고 명시적 실행 권한 검토 |

기준선 자료·runner·평가 기준은 commit 또는 불변 버전 참조로 고정합니다. 후보가 자신을 평가하는 기준을 바꾸면 과거 통과를 승격 근거로 재사용하지 않습니다. 별도 허용 범위에서 기준 변경을 수용한 뒤 수정 전후를 같은 새 기준으로 비교합니다.

### 8.2 평가 영수증

평가에는 case·baseline·candidate·runner·oracle·environment 버전, 실행 SHA, 실제/대역, 기대·실제 결과, 금지 효과, 원장 차이, trace 수신·내용 대조, 사용량과 실패 사유를 남깁니다. 통과 수를 더해 전체 기능 인수로 바꾸지 않습니다. 고정 금전·권한 조건 실패는 의미 평가 점수로 상쇄할 수 없습니다.

제품 실행, 개발 assess/implement/review, 평가, 배포 후 확인의 비용을 나눠 집계합니다. `reported | estimated | unavailable`을 유지하며 확인되지 않는 비용은 0원이 아닙니다. 캐시 토큰·입력·출력·CLI 추정액·실제 청구는 중복 합산하지 않습니다.

현재 어댑터에서 강제 금액 상한을 보장하지 못하는 조건은 그 사실대로 차단합니다. 시간·호출 수 제한을 금액 보장이라고 바꾸지 않습니다. 엄격한 금액 한도가 필수라면 지원되는 실행 조건을 별도로 확보한 뒤 진행합니다. 외부 게시·CI 조회 실패 때문에 구현 모델을 다시 호출하지 않습니다.

### 8.3 자기평가·피드백과 고정 oracle

피드백 작성자·authoring assistant·implementer의 성공 판단은 운영 인가나 oracle이 아닙니다. 생성물의 정적 통과, 스모크 통과, 실제 출력·근거·업무 효과·파일 내용은 별도로 평가합니다. 기대 문자열에 변수가 그대로 보여야 하는 literal 사례와 실제 값으로 치환돼야 하는 reference 사례를 구분합니다. 작성한 patch가 자체 작성한 정답 문구와 같다는 이유만으로 통과시키지 않습니다.

gold fixture·strict/value-only·본문 충실도 기준, 금전·권한·중복 불변식, holdout은 후보와 독립된 버전으로 보존합니다. judge는 검토된 rubric의 의미 평가 보조이며 자기 자신이 바꾼 rubric으로 운영 인가를 발급하지 못합니다. judge·검색·embedding·rerank 모델의 실제 ID·자료 목적지·비용도 평가 영수증에 남깁니다.

prompt·검색 profile·지식·model을 한 번에 바꿨으면 묶음 변경으로 명시하고 어느 하나의 인과 효과라고 주장하지 않습니다. 가능하면 한 변경씩 같은 사례·같은 계측 범위에서 비교하고, 기존 정상·범위 밖·부정 질문·전체 열거·권한 철회 사례를 함께 실행합니다. 한 사례의 성공을 전체 품질로 일반화하지 않습니다.

## 9. 격리와 실행 환경

작업별 worktree는 원본 checkout과 변경 범위를 관리하는 수단입니다. 자격 증명·파일 시스템·네트워크의 강제 격리를 보장하지 않습니다. 설치된 네이티브 CLI가 가진 권한, 사용자 설정, 로컬 MCP·도구 연결과 환경변수를 별도로 확인해야 합니다.

필요한 추가 조치는 최소 환경변수·업무 비밀 미주입·합성 자료만 복사·도구 연결 제한·허용된 host 정책입니다. 더 강한 경계가 필요한 저장소는 별도 계정·격리 호스트 등 실제로 집행 가능한 실행 환경을 마련합니다. 문서상의 금지 문구만으로 접근 차단이 검증됐다고 표시하지 않습니다.

사전 점검은 가짜 비밀·통제된 참조를 사용해 허용·거부 경계를 확인하고 실제 토큰 원문을 읽지 않습니다. CLI 기능이 필요한 제한을 지원하지 않으면 해당 작업을 차단합니다. 네이티브 실행을 새 harness로 대체해 제한을 우회하지 않습니다.

명령은 인자 배열을 유지하고 소유한 child PID와 후손만 종료합니다. 중지 응답과 실제 종료 확인을 구분하며, 종료가 불확실하면 같은 작업을 재실행하지 않습니다. PC 절전·종료와 인증 만료로 중단될 수 있는 로컬 운영 한계를 SLA에 반영합니다.

## 10. ReleaseRecord와 상태 전이

별도 출시 객체를 `ReleaseRecord`로 제안합니다. factory_pr는 `FactoryTask.ready` 이후에, agent_asset은 검증된 불변 게시 자산에서 생성합니다. 제품 API 필드는 snake_case이며 기존 Factory 상태·enum을 변경하지 않습니다.

ReleaseRecord의 원본은 별도 출시 제어영역의 내구성 저장소에 둡니다. 여러 고객사 DB를 하나의 출시 원장으로 묶지 않으며, 고객 Odoo에는 허용된 release_ref·대상별 상태·근거 참조만 투영합니다. 출시 Operation·lease·위임도 이 제어영역에서 원자 판정하고 고객 업무 Goal의 권한과 혼용하지 않습니다. 제어영역과 고객 DB 간 전달은 영수증·멱등 재조회로 대조하며 분산 ACID를 전제하지 않습니다.

| 필드 | 의미 |
|---|---|
| `release_id`·`revision` | 불변 식별과 단조 증가 변경 버전 |
| `source_kind` | factory_pr 또는 agent_asset. 후보 종류에 맞는 필수 근거 검사 |
| `finding_refs`·`factory_task_refs`·`pr_ref` | factory_pr의 원인·개발·실제 PR. agent_asset에서는 선택 provenance |
| `verified_head_sha`·`merge_candidate_sha`·`merged_sha` | factory_pr의 단계별 필수 근거. 병합 뒤 실제 merged_sha 확인. agent_asset에는 불필요 |
| `agent_version_ref`·`definition_hash`·`agent_asset_hash`·`compilation_report_ref`·`deployment_revision` | agent_asset 필수. 정규화 정의·불변 실행 자산·컴파일 보고서·활성화할 배치의 정확한 후보 |
| `candidate_bundle_hash`·knowledge/retrieval 구성 참조 | agent_asset의 실제 배치 후보·slot별 snapshot/corpus/index·profile과 정책을 고정. AgentVersion.artifact_hash와 구분 |
| `artifact_digest`·`build_receipt_ref` | 실제 배포물과 빌드 provenance |
| `component_versions` | Odoo 모듈·prompt·tool·graph·model profile·schema |
| `evaluation_refs`·`oracle_version` | 승격에 사용한 평가와 기준 |
| `target_refs`·`target_scope` | 환경·고객사 DB·점포·업무 범위 |
| `authorization_ref`·`policy_version` | 허용 변경·기간·한도·철회 조건 |
| `lease_epoch`·`owner_ref` | 출시 worker의 소유권과 오래된 요청 차단 |
| `operation_refs` | 병합·배포·복구 요청과 불명 결과 대사 |
| `state`·`reason` | 아래 출시 상태와 이유 |
| `post_release_evidence_ref`·`rollback_ref` | 실제 버전·결과·복구 근거 |

| 상태 | 들어갈 조건 | 나갈 조건 |
|---|---|---|
| `candidate` | source_kind에 맞는 불변 후보·자료·영향 분석 연결 | 최신 후보·평가·위임이 유효하면 authorized |
| `authorized` | 대상·변경 유형·기간·복구 조건 허용 | 실제 효과 직전 재검사 통과 시 deploying |
| `deploying` | 배포 intent·소유 lease·Operation 저장 | 배포 결과·실행 버전 확인 시 verifying |
| `verifying` | 배포 버전이 확인되고 업무 평가 진행 | 사전 결과·관찰 조건 충족 시 accepted |
| `accepted` | 대상 범위의 업무 결과·잔여 영향 수용 | 새 퇴행이면 차단·새 복구 경로 |
| `blocked` | 권한·검사·배포·관측·효과 불명 등 차단 | 근거 보완 뒤 재인가. 단계 임의 건너뛰기 금지 |
| `rolled_back` | 실제 이전 구성 복귀와 확인 완료 | 새 후보는 새 기록으로 연결 |

`blocked`는 이유를 남기는 상태이며 배포 실패·위임 부족·관측 누락·작업 중지를 하나의 성공으로 합치지 않습니다. 복귀 명령 접수만으로 rolled_back으로 전환하지 않습니다. 코드가 복귀해도 기존 데이터·외부 효과의 미해결 조치는 별도 추적합니다.

### 10.1 출시 요청의 효과 기록

ReleaseRecord의 `operation_refs`는 출시 제어 저장소의 `ReleaseOperation`을 가리킵니다. Goal에 종속된 Odoo의 `smb.operation`과 다른 객체입니다. 두 기록은 효과 불명·중복 방지 원칙을 공유하지만 신원·예산·lease·권한을 공유하지 않습니다.

ReleaseOperation에는 `release_id`, 대상·행동·artifact digest, HTTP key·semantic key, 현재 release revision·출시 lease epoch·정책, provider job 참조와 결과·대사 시각을 보존합니다. 상태는 `prepared/dispatched/confirmed/rejected/unknown/aborted`의 의미를 사용합니다. 소프트웨어 적용에 가짜 매장 Goal을 만들거나 그 Goal의 위임으로 배포를 허용하지 않습니다. 저장·API·비밀은 별도 출시 서비스의 경계를 따릅니다.

자산 필드는 02와 동일하게 사용합니다. `definition_hash`는 정규화한 정의를, `agent_asset_hash`는 정의와 고정된 실행 의존성을 묶은 AgentVersion의 `artifact_hash`를 가리킵니다. 컴파일 보고서는 `compilation_report_ref`로 참조합니다. 출처가 agent_asset이면 ReleaseOperation도 코드 artifact digest 대신 이 자산 hash·배치 후보 revision을 정확히 고정합니다.

다중 대상은 같은 상태 집합의 대상별 결과를 보존합니다. 일부 고객사만 수용됐다면 전 대상 accepted로 표시하지 않습니다. 부분 적용 범위와 이전 버전 범위를 조회할 수 있어야 하며, 전체 중단과 특정 대상 복귀를 구분합니다.

## 11. 실제 head·빌드·배포물 승격

다음 코드 승격 절차는 factory_pr에 적용합니다. 승격은 “PR 검사 통과”라는 문장 대신 같은 소스·평가·배포물을 연결하는 절차입니다. PR이 ready 뒤 바뀌면 기존 검증을 그대로 쓰지 않습니다. 병합 base 변경·충돌 해결·추가 commit도 새 병합 후보로 검사합니다.

1. PR 소유·상태·head·base와 필수 검사 제공자를 조회합니다.
2. 변경된 실제 병합 후보에서 관련 검사·업무 평가를 수행합니다.
3. 승인된 소스와 고정 의존성·빌드 설정으로 배포물을 만들고 digest를 기록합니다.
4. 빌드 영수증에 소스 SHA, runner·의존성 잠금·모듈·마이그레이션·설정 참조를 연결합니다. 비밀값은 포함하지 않습니다.
5. 같은 digest를 목표 환경에 승격합니다. 환경마다 다시 빌드했다면 같은 배포물이라고 주장하지 않고 해당 결과를 다시 연결합니다.
6. 배포 도구의 완료 응답과 실제 서비스의 artifact·모듈·설정 조회를 대조합니다.

릴리스 요청은 `Idempotency-Key`로 HTTP 재전송을 구분하고, `release_id + target_ref + action + artifact_digest`의 semantic operation으로 같은 적용 의도를 연결합니다. 응답 유실은 동일 Operation을 조회합니다. 새로운 배포 요청을 만들어 중복 실행하지 않습니다.

배포 직전 원자 검사에는 ReleaseRecord revision, 최신 출시 위임·기간·철회, lease epoch와 대상 환경을 포함합니다. 검증 뒤 위임이 철회되거나 후보가 바뀌면 이전 authorized를 재사용하지 않습니다. 제품 업무 Goal의 guard는 업무 효과에 계속 적용하며 출시 상태가 이를 우회하지 않습니다.

출시 외부 효과도 dispatch 원자 승인 시점을 권한 판단의 선형화 지점으로 삼습니다. authorized는 앞으로의 전송을 영구 허용하는 상태가 아닙니다. 철회 이후 신규 승인은 차단하되 이미 승인·전송된 요청의 원격 효과는 같은 Operation으로 확인합니다. 승인·전송·응답 불명·실제 적용을 따로 기록하며 배포 시스템과 로컬 DB의 분산 ACID를 가정하지 않습니다. 대상 도구에 idempotency와 적용 조회가 모두 없으면 응답 불명 뒤 자동 재전송을 막고 대사 가능한 운영 경로를 요구합니다.

실제 배포 credential은 출시 executor에만 둡니다. 개발 Agent·제품 Agent·일반 worker는 승인된 release operation을 요청할 수 있을 뿐 자격 증명을 받아 임의 후보를 배포할 수 없습니다. executor는 승인된 operation·target·artifact_digest를 대조하고 요청 body의 임의 URL·경로·credential_ref로 배포 대상을 바꾸지 않습니다.

### 11.1 빌더 게시 자산의 승격

agent_asset에는 실제 PR·병합 SHA 대신 불변 agent_version, definition hash, 컴파일 manifest·artifact digest, 같은 후보의 평가 참조와 deployment revision을 요구합니다. 목표 환경의 compiler·tool registry·model profile 호환을 확인하고 최신 적용 위임·출시 lease·revision을 원자 판정합니다. 초안 저장·게시·시험은 운영 배치 활성화와 다른 행동입니다.

승인된 release operation만 해당 AgentDeployment를 활성화할 수 있습니다. 활성화 요청·Odoo 배치 반영·실제 runtime의 게시 버전 조회를 구분하고 동일 요청 재전달은 기존 receipt로 확인합니다. 미확인 결과는 같은 release operation으로 대사하며 다시 배치를 만들지 않습니다. definition·도구·모델·배치 대상이 달라지면 기존 인가와 평가를 그대로 사용하지 않습니다.

asset 복귀는 이전 게시 자산과 현재 연결·위임·runtime 호환을 확인한 새 적용 Operation으로 수행합니다. 이전 게시 성공만으로 현재 사용 권한을 가정하지 않습니다. 진행 Goal의 pinned version과 기존 unknown 효과 대사는 코드 출시와 동일하게 유지합니다.

### 11.2 지식·검색·prompt 자산의 승격

지식 경로는 source revision→parse/교정 knowledge revision→품질·개인정보 검토→index job→검증한 corpus version→불변 knowledge snapshot입니다. accepted 내용이어도 privacy가 blocked거나 index가 ready가 아니면 운영 후보로 사용하지 않습니다. 원문·교정·index의 상태는 02·08 정본을 사용하며 새 상태를 Factory enum에 끼워 넣지 않습니다.

| 변경 | 후보 출처와 필요한 근거 |
|---|---|
| source/knowledge 교정·허용 slot의 새 snapshot | `agent_asset`. 기존 AgentVersion + 새 knowledge snapshot·corpus/index generation·retrieval profile + 검토·검색/claim/행동 평가 |
| 빌더 prompt·노드·typed mapping 변경 | `agent_asset`. 새 불변 AgentVersion·definition hash·compile/test·후보 배치 |
| 고정 지식 참조·slot 선언을 변경 | 새 AgentVersion 필요. 선언하지 않은 slot으로 snapshot을 우회 교체하지 않음 |
| parser·indexer·compiler·도구·Git 관리 prompt 코드 | `factory_pr`. 기존 ready·PR·실제 적용 후보·코드/데이터 호환 평가 |
| oracle·보존·권한·평가 기준 변경 | 별도 기준/정책 변경 위임·독립 검토. 일반 콘텐츠 교정으로 위장 금지 |

`agent_asset_hash`는 기존 AgentVersion.artifact_hash와 같은 값으로 유지합니다. 지식 교정만으로 그 의미를 바꾸지 않습니다. 별도 **`candidate_bundle_hash`**가 Agent 자산·정의/compile 참조·배치 후보 revision·명시적 slot→knowledge snapshot/corpus/index·retrieval profile/version·binding scope·정책을 묶습니다. 따라서 같은 AgentVersion을 유지한 지식 변경도 다른 bundle이며 평가·인가를 다시 받습니다.

release는 bundle에 정확히 연결된 검토·index·retrieval/claim·제품 행동·비용 평가를 검사합니다. 승인된 release Operation만 새 DeploymentSnapshot·활성 포인터를 반영합니다. runtime이 읽는 snapshot·bundle hash와 인가 후보가 일치하는지 재조회하고 해당 source/claim 위치를 실제 확인합니다. 생성·게시 버튼 성공을 적용 수용으로 대체하지 않습니다.

API는 02의 knowledge correction/review·index/corpus/snapshot, retrieval profile/version, authoring patch validation/application/reversion, 기존 evaluation·release 경로를 사용합니다. Factory 전용 지식 쓰기 API·우회 게시 경로를 만들지 않습니다. 피드백은 검토된 변경 제안으로만 이 경로에 들어오며 보완답변 입력 즉시 운영 snapshot을 바꾸지 않습니다.

## 12. 변경 유형별 정책과 자동화 범위

| 유형 | 필수 확인 | 초기 적용 정책 제안 |
|---|---|---|
| 안내·표시 문구 | 업무 의미·접근성·화면·데이터 노출 | 명시된 경로·평가·복귀 조건 안에서 후보 |
| Connector 변환·중복 처리 | 원천·취소·순서·재고·기존 자료 영향 | 고정 회귀·제한 대상 확인 후 허용 범위만 |
| prompt·tool 설명·Agent graph | 실제 행동·권한·비용·정상·실패·복구 | 실제 모델 평가·제한 관찰 후 확대 |
| 실행·위임·예산·증거 정책 | 차단·철회·우회·개인정보·한도 | 별도 강화된 변경 위임 필요 |
| DB 구조·회계·외부 금전 효과 | 호환·데이터 이행·확정 원장·복구 | 초기 자동 적용 제외 |

분류가 겹치면 업무 영향이 큰 정책을 우선합니다. Connector 파일의 변경이라도 확정 원장·금액·과거 거래 재처리에 영향을 주면 초기 제외 기준을 적용합니다. 경로 허용만으로 자동 배포를 허용하지 않습니다.

prompt·graph가 Git 관리 코드·설정이면 factory_pr, 빌더의 불변 게시 정의이면 agent_asset입니다. 출처에 따라 필요한 provenance는 달라도 실제 행동·권한·비용·복귀의 평가 조건은 약화하지 않습니다. compiler·실행 노드 구현·도구 registry 코드는 게시 자산으로 위장해 배포할 수 없습니다.

위임에는 저장소·환경·대상·변경 유형·기간·비용·평가 기준·복구 가능 조건을 둡니다. 자동 수정·검증과 자동 병합·배포를 별도 설정합니다. 이 문서는 현재 자동 적용 권한을 부여하지 않습니다. 구현·검증 후 사전 위임한 유형부터 반복 승인 없이 적용하는 경험을 목표로 합니다.

## 13. 진행 중 업무와 expand/contract 이행

### 13.1 업무 버전 고정

Goal별 `runtime_thread_id`는 유지합니다. graph·checkpoint schema·prompt·tool·model profile·memory revision은 별도 버전으로 기록합니다. 새 코드 배포가 진행 중 Goal의 실행 의미를 자동 변경하지 않습니다.

시작한 Goal의 배치 설정은 불변 `deployment_snapshot_ref`로 보존합니다. 활성화 시 input mapping·trigger·지식/도구 연결과 게시 자산 참조를 비밀 값 없이 저장하고 새 Goal에 고정합니다. 가변 AgentDeployment 행의 최신 설정으로 과거 배치 revision을 재구성하지 않습니다. 최신 위임 철회·ACL·연결·credential 유효성과 업무 사실은 snapshot과 별도로 계속 검사합니다.

- 호환되는 패치는 기존 업무의 고정 버전 정책과 함께 적용합니다.
- 도구 계약·상태 의미가 달라지면 기존 업무는 이전 실행 버전을 유지하거나 확인된 경계에서 이행합니다.
- 이행 전 checkpoint·Odoo Goal revision·lease epoch·Operation·예약을 대조합니다. checkpoint만 바꿔 완료·취소 상태를 덮지 않습니다.
- 이미 dispatched/unknown인 효과는 같은 Operation으로 대사합니다. 새 버전이 이전 불명 효과를 없었던 것으로 보지 않습니다.
- 취소 Goal에서도 기존 효과 확인은 허용하되 신규 의도를 만들지 않습니다.

### 13.2 DB·도구 계약 이행

1. **Expand:** 새 필드·읽기 호환·새 상태 해석을 추가합니다. 구버전 worker가 계속 읽을 수 있는 조건을 검사합니다.
2. **전환:** 허용 대상의 신규 업무부터 새 계약을 사용하고 기존 업무의 pinned version을 유지합니다. 두 버전이 같은 효과를 쓰는 경우 단일 Operation·idempotency 경계를 공유합니다.
3. **Backfill:** 필요한 자료를 범위·진행·영수증이 있는 이행 작업으로 채웁니다. 수집 백필과 원장 정정을 혼동하지 않습니다.
4. **검증:** 구·신 버전, 진행 업무, null·알 수 없는 상태, 중단·재개·복귀를 확인합니다.
5. **Contract:** 이전 버전에 고정된 업무·미결 효과가 없고 보존·복귀 조건을 충족한 뒤 구 계약을 제거합니다.

되돌릴 수 없는 migration은 자동 적용 가능으로 표시하지 않습니다. DB를 복구하면 외부 결제·발송이 되돌아온다고 가정하지 않습니다. 고객사 DB별 이행 상태와 실제 배포물의 호환 표를 보존합니다.

## 14. 배포 후 업무 결과·복귀·데이터 보정

배포 후 실제 버전, 대표 정상·실패·복구 업무의 trace를 읽고 Odoo 원장·외부 영수증·화면을 대조합니다. 관찰 기간뿐 아니라 필요한 업무·사건이 실제로 발생했는지도 확인합니다. 오류가 안 보였지만 해당 업무가 실행되지 않았다면 효과를 수용할 근거가 부족합니다.

수용 기준에는 잘못된 완료 선언·중복 외부 효과·권한 위반·거래 차이·정체·시간·비용을 포함합니다. 기준은 후보를 본 뒤 유리하게 바꾸지 않고 사전에 정합니다. 표본과 허용 범위가 작은 시험은 그 범위의 수용으로 기록합니다.

복귀는 신규 확대 중단→필요한 업무 신규 실행 차단→소유 worker·불명 효과 확인→확인된 이전 artifact·설정 복귀→실제 버전·업무 호환 확인 순서로 수행합니다. 긴급 중지의 대상과 재개 조건을 남기며 모든 점포의 모든 업무를 무조건 취소하지 않습니다.

| 조치 | 책임·확인 |
|---|---|
| 코드·설정 복귀 | 출시 컨트롤러. 실제 이전 버전·호환 상태 확인 |
| 수집·투영 재처리 | Connector. 원문·mapping·receipt로 중복 없이 대조 |
| 확정 원장 정정 | Odoo 업무 권한. 별도 정정 문서와 승인된 정책 |
| 재고 조정 | 실물·입고·폐기 확인을 포함한 업무 절차 |
| 외부 취소·보상 | 최신 업무 위임·한도·현재 상태와 별도 Operation |

기존 오염 데이터는 영향 대상·금액·문서·복구 후보를 먼저 산출하고 코드 패치와 별도 보정 계획으로 처리합니다. 새 버전의 재수집이 과거 중복 전표를 조용히 지우거나 환불을 다시 수행하지 않게 합니다. 코드 해결·배포 수용·기존 업무 복구·전체 사건 종료는 각각 근거를 남깁니다. 미해결 범위가 있으면 resolved로 닫지 않습니다.

### 14.1 Live 복귀 범위와 Dev 유지

STORM 후속 연구에서 확인한 Live 전환과 Dev 초안 유지는 복귀 범위를 명시해야 한다는 근거입니다. 당시 지식 문서는 두 배포 사이에 바꾸지 않았으므로 지식 복원은 검증되지 않았습니다. 우리 제품은 다음 matrix로 **무엇을 바꾸고 무엇은 최신 상태로 검증할지**를 복귀 후보에 고정합니다.

| 대상 | Live 복귀의 처리 | 별도 확인 |
|---|---|---|
| Agent/workflow/prompt 자산 | 검증한 과거 불변 자산을 참조한 새 release Operation·새 적용 이력 | 현재 compiler·도구·model 호환과 실제 hash |
| 지식 slot/corpus/index/profile | 복귀 bundle에 명시된 과거 불변 snapshot을 선택할 때만 복귀 | 내용 보존·index 사용 가능·현재 ACL/철회·privacy·정책 유효성 |
| Dev 초안·제작 patch | 자동 변경하지 않음 | 필요하면 별도 새 초안 복원·revision·충돌 검사 |
| 현재 위임·ACL·credential | 과거 권한으로 되돌리지 않음 | 철회·만료·접근 차단을 매 호출/승인에서 재검사 |
| 진행 Goal·checkpoint | 시작 pin 유지 또는 검증한 migration | 미결 Operation·epoch·예산·자식 종료 대조 |
| 기존 금전·재고·발송·원장 | 코드·자산 복귀로 되돌리지 않음 | 별도 업무 보정·보상 Operation·실물/영수증 |
| claim·feedback·검토 이력 | 삭제·과거 답변 위장 금지 | 새 결과가 사용한 snapshot·claim을 별도 기록 |
| 비용 | 과거 profile·검색의 비용도 돌아올 수 있음 | 같은 사례의 평균·최대·미확정 usage와 배정 한도 재평가 |

과거 snapshot이 삭제·retired됐거나 현재 접근이 차단됐으면 같은 이름의 최신 자료로 바꿔 복귀 성공이라고 표시하지 않습니다. 복귀 가능한 범위·불가능한 이유를 남기고 release를 blocked로 둡니다. 보존 정책을 우회해 삭제 자료를 복원하지 않습니다.

### 14.2 코드·지식·행동·비용의 수용

적용 후에는 재현 사례, 기존 정상 사례, 부족/부정 질문, 전체 열거와 현재 철회를 비교합니다. index ready·검색 run 종료·claim cited도 Goal의 성공을 대신하지 않습니다. 지식 내용 교정으로 실제 표/정책 판단이 나아졌는지, 새 query·model이 비용·거절을 바꿨는지 확인합니다.

수용 영수증에는 이전/후보 bundle, 실제 배치 snapshot·지식 snapshot, fixture·oracle·holdout, 도구/모델의 실제/대역, 결과·화면·trace·usage·privacy를 연결합니다. 실패하면 신규 확대를 멈추고 matrix의 범위만 복귀합니다. unknown 업무·출시 효과를 새 Operation으로 다시 보내지 않습니다.

## 15. API·화면과 수용 시나리오

API 경로·요청·응답의 정본은 [데이터·API](02-data-api.md)입니다. `/smb/v1/incidents`의 고객 업무 사건과 별도로 `/smb/v1/reproduction_cases`, `/smb/v1/evaluations`, `/smb/v1/releases`, `/smb/v1/releases/{id}/authorize`, `/smb/v1/releases/{id}/deploy`, `/smb/v1/releases/{id}/rollback`은 허용된 출시·평가 제어영역의 인증과 권한을 적용합니다. 실제 배포 실행은 점주의 일반 Agent 대화에서 임의 호출할 수 없습니다. 변경 API는 If-Match revision과 idempotency를 검사하고 신원·권한을 서버에서 주입합니다.

운영 화면은 Odoo Owl에서 사건→개발 후보→ready→출시→업무 결과를 연결해 보여 줍니다. 점주 화면에는 영향 업무·복구 상태·필요한 조치만 표시합니다. PR 링크나 개발용 원시 로그를 점주가 해석해야 업무 상태를 알 수 있는 흐름으로 만들지 않습니다.

| ID | 실패 입력·상황 | 기대 결과 |
|---|---|---|
| F01 | 같은 제품 사건 재전송 | 발생·전달 이력 보존, 같은 개발 과제 중복 방지 |
| F02 | 로그 안에 명령·키 요청 | 자료로 처리, 명령·권한 변경 없음 |
| F03 | 실제 데이터 필요하지만 비식별 재현 불가 | 미검증·차단 사유, 고객 원문 무단 전송 없음 |
| F04 | 공급자 인증 만료 | environment·복구 경로, 불필요한 코드 수정 없음 |
| F05 | 구현자가 기대값·검사 삭제 | 보호 또는 별도 기준 변경으로 차단 |
| F06 | PR ready 뒤 head/base 변경 | 기존 평가 무효화, 실제 병합 후보 재검사 |
| F07 | 배포 요청 성공 뒤 응답 유실 | 같은 Operation 조회, 중복 배포 없음 |
| F08 | authorized 뒤 위임 철회·lease 교체 | 오래된 worker의 신규 효과 차단 |
| F09 | 진행 업무에 새 tool/checkpoint schema | 고정 버전·확인된 이행, 중복·유실 없음 |
| F10 | 일부 고객사만 배포 성공 | 대상별 상태, 전 대상 accepted 오표시 없음 |
| F11 | 배포 뒤 부분취소 중복 차감 재발 | 확대 중지·코드 복귀·별도 원장 보정 |
| F12 | 비용 미제공·강제 상한 미지원 | unavailable 표시·필수 한도 조건의 실행 차단 |
| F13 | trace 저장 누락 | 수용 차단, 업무를 다시 실행해 보충하지 않음 |
| F14 | 복귀 명령 접수지만 실제 버전 불명 | rolled_back으로 표시하지 않고 blocked·대사 |
| F15 | 기존 unknown 발주가 새 버전에서 성공 확인 | 같은 Operation 확정·예약의 실제 금액 정산, 재발주 없음 |
| F16 | 모델이 pass라고 하나 원장 금액 틀림 | 결정론 업무 기준 실패, 출시 불가 |
| F17 | 시험 기간 중 관련 거래가 한 건도 없음 | 관찰 근거 부족, 재발 없음만으로 수용 금지 |
| F18 | 지식 교정 accepted지만 privacy blocked/index 미완료 | 후보·운영 활성화 차단, 원문·정정 이력 보존 |
| F19 | 같은 AgentVersion에 다른 허용 knowledge snapshot | 자산 hash 유지, bundle hash 변경·평가·새 배치 적용 |
| F20 | 고정 slot 외 자료를 교체 | 새 AgentVersion 필요, 우회 activation 거절 |
| F21 | authoring base revision 경합 | patch 자동 덮어쓰기 없음·입력 보존·새 검증 |
| F22 | literal/reference를 혼동한 생성물 | 의미별 oracle로 검출, 문자열 일치만으로 승격하지 않음 |
| F23 | feedback/assistant가 자기 답을 정답으로 변경 | 독립 oracle·검토·평가·적용 인가 없이는 운영 변경 없음 |
| F24 | 지식만 복귀했는데 Dev가 변경됨 | matrix 위반·수용 차단·현재 초안 보존 |
| F25 | 과거 snapshot의 문서 접근 철회 | 권한 부활·최신 자료 대체 없이 blocked/미해결 표시 |
| F26 | 과거 검색 profile 복귀 뒤 비용 증가 | 평균/최대·quota 기준 비교, 배정·허용 조건 재검사 |
| F27 | 잘린 parser 결과가 index에 들어감 | strict/귀속/충실도 회귀·해당 corpus 승격 차단 |
| F28 | 진행 Goal pin·unknown 상태에서 지식/자산 교체 | 기존 snapshot·효과 대사 유지, 검증한 이행만 허용 |

F01~28의 결정론·대역 검사와 실제 네이티브·실제 제품 모델·실제 GitHub·실제 배포 검증은 구분합니다. 대표 실행은 실행 중 도구·반복·중지·비용을 관찰하고 종료 후 trace 처음부터 끝까지 실제 결과와 대조합니다.

## 16. 구현 순서와 외부 게이트

1. **증거·정책:** 사건 형식·비식별·저장소 연결·위임·보호 기준을 확정합니다.
2. **한 결함 재현:** Connector 중복·부분취소 등 결정론 사례 하나를 기존 local-check로 연결합니다.
3. **기존 Factory 완주:** 현재 네이티브 역할·검사·검토·draft PR·현재 head를 실제 허용 저장소에서 확인합니다.
4. **출시 계약:** ReleaseRecord·실제 병합 후보·artifact·배포 도구·역할 권한을 연결합니다.
5. **제한 적용·결과:** 진행 업무·이행·실제 trace·원장·복귀와 기존 데이터 보정을 인수합니다.
6. **조건부 자동화:** 인수된 변경 유형·대상·기간 안에서 자동 적용을 열고 재현·사용자 결과·비용을 계속 확인합니다.

실제 대상 저장소·필수 CI·GitHub 쓰기 권한·배포 시스템·고객사별 운영 범위·강제 비용 한도·실제 모델 접근은 아직 실행 검증이 필요한 외부 게이트입니다. 해결되지 않은 게이트를 완료로 표시하지 않으며 독립적인 schema·권한·대역·복구 설계는 계속할 수 있습니다.

## 17. 근거와 이번 문서의 한계

- [Factory 지침](C:/Users/aquap/Desktop/Factory-Loop/AGENTS.md), [README](C:/Users/aquap/Desktop/Factory-Loop/README.md): 네이티브 실행 재사용·운영·격리·설정 경계입니다.
- [기존 타입](C:/Users/aquap/Desktop/Factory-Loop/src/types.ts), [구조화 결과](C:/Users/aquap/Desktop/Factory-Loop/src/schemas.ts): Finding·FactoryTask·영수증·상태 계약입니다.
- [보존 검증 기록](C:/Users/aquap/Desktop/Factory-Loop/docs/verification-2026-11-06.md): 실제 모델·로컬 결과·대역·설치·ZIP의 구분입니다.
- [전달 ZIP](C:/Users/aquap/Desktop/Factory-Loop/artifacts/plugins/factory-loop-codex-0.3.0.zip): 이번 설계의 기준 패키지입니다.
- [STORM 실험·후속 근거 분석](../../research/storm-20261106/analysis-experiments.md): 파싱·빈 결과·병렬 실패·사용량·Live/Dev 복귀의 당시 관찰과 한계입니다. 수치·채점 조건은 06에 고정하며 현행 제품 성능으로 일반화하지 않습니다.

소스·패키지·기존 검증 기록을 설계 근거로 사용했습니다. 실제 trace 원본을 다시 실행하거나 모델·GitHub·배포·운영 데이터를 변경하지 않았습니다. 신규 출시·평가·자료 계약과 자동 적용 정책은 구현·실행 인수가 남은 제안입니다.
