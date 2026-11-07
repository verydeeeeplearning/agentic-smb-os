# Agentic SMB OS 전체 설계

현재 구현은 별도 [구현 현황](../../implementation/agentic-smb-os/README.md)에서 관리합니다. 2026년 11월 7일에는 [재고용 GUI Workflow Studio](../../implementation/agentic-smb-os/12-workflow-studio.md)의 노드 편집·실제 모델 시험·불변 게시와 게시본 실행을 연결했습니다. 이 문서 묶음의 전체 기능이 구현됐다는 뜻은 아닙니다.

이후 [자연어 제작과 GUI 왕복 편집](../../implementation/agentic-smb-os/13-natural-workflow-studio.md)을 같은 재고 정의·초안·시험·게시 경로에 연결했습니다. 자연어 생성이 채팅 답변으로 끝나지 않고 실제 노드·연결·설정으로 캔버스에 나타나는 경로입니다.

앞선 [조건 분기·입고 재확인 구현](../../implementation/agentic-smb-os/14-conditional-workflow-studio.md)은 GUI와 자연어의 같은 schema 4 정의를 실제 SDK 조건부 연결과 영속 대기에 연결했습니다. 부족·충분·예산 초과, 모델 없는 재확인·상한, 부분 입고·재시작·게시 실행을 대조했습니다. 아래 후속 구현과 당시 범위를 구분합니다.

이후 [직접 조건식·중첩 반복](../../implementation/agentic-smb-os/15-expression-nested-workflow-studio.md)을 schema 5로 확장했습니다. 등록된 업무 값의 직접 비교·산술·논리식과 최대 3단계/24회의 구조화된 재확인을 GUI·자연어에서 제작합니다. 실제 차수 전환·방문 번호·입고 commit 뒤 복구·게시 결과를 대조했으며 임의 코드·병렬·범용 교차 순환은 별도입니다.

설계일: 2026년 11월 6일  
상태: 개발 인계를 위한 설계 기준선 v0.2 · STORM 상세 연구 반영  
범위: 제품·GUI 제작·지식·자연어 제작 보조·Odoo·데이터·API·Agent·Connector·Factory·배포·운영·검증

구현 현황: [우선순위·진행 기록](../../implementation/agentic-smb-os/README.md)에서 실제 코드·시험·미구현을 구분합니다. I0의 매장 권한·로컬 진단, I1의 합성 POS 정합성, I2의 합성 실행 제어·worker 복구와 I3의 작은 실제 모델 업무·수신 trace 대조를 검증했습니다. 이후 [I4](../../implementation/agentic-smb-os/05-knowledge-builder.md)에서 UTF-8 자료·교정/검수·키워드 검색과 순차 목록 GUI/JSON·컴파일·정확 후보의 실제 평가·합성 자산 게시·게시본 실행을 연결했습니다. 이 설계 전체가 실행 가능해졌다는 뜻은 아닙니다. 이전 v0.2 전달 ZIP은 설계 시점의 보존본입니다.

## 1. 읽는 순서와 정본

후속 대표 업무로 [가상 매장 재고 보충](../../implementation/agentic-smb-os/10-virtual-replenishment.md)을 추가했습니다. 한 상품의 목표를 실제 모델 판단과 Odoo 발주·부분 입고·재고 확인·복구에 연결하는 제한된 구현입니다. 도착 증거는 독립된 가상 사실이며, 전체 설계의 일반 빌더·다매장 운영·실제 공급자 인수가 완료됐다는 뜻은 아닙니다.

후속 [상시 업무 감지·여러 상품 재고 판단](../../implementation/agentic-smb-os/11-continuous-inventory.md)은 상품별 기준에 따른 자동 업무 발견과 지속 실행 서비스를 연결합니다. 개별 상품의 모델 판단·정상 문서·다음 업무 차수와 실제 실행 검증은 해당 구현 기록을 따릅니다. 사업 전체의 우선순위·공급자 대안 탐색·자율 재계획과 운영 인수는 별도입니다.

후속 I4a에서는 선택 단계의 자연어 변경 제안·검증·초안 적용·되돌림과 동시 수정·취소·재접속을 [실제 trace·저장·화면으로 검증](../../implementation/agentic-smb-os/06-natural-authoring.md)했습니다. 현재 구현과 전체 설계의 차이는 구현 현황을 따릅니다.

I5에서는 [검색 설정 회귀의 고정 재현·개선 비교와 Linux Docker 검사](../../implementation/agentic-smb-os/07-feedback-improvement.md)를 연결했습니다. 실제 Factory 코드 수정·운영 적용·전체 자율 개선 품질의 완료와 구분합니다.

I6에서는 [하나의 로컬 합성 배치에 게시 자산 적용·실제 업무 확인·복귀](../../implementation/agentic-smb-os/08-release-application.md)를 연결했습니다. 별도 SQLite 출시 원장과 Odoo 대상 영수증을 대사하고, 응답 유실 복구·진행 Goal pin·복귀 후 실제 결과를 검증했습니다. 아래 v0.2의 실제 매장·다중 환경·코드 배포·운영 경보 전체를 인수했다는 뜻은 아닙니다.

I7은 실제 매장이 없는 조건에 맞춰 [공개 공급자 규격 개발·모의 운영 검증](../../implementation/agentic-smb-os/09-public-provider-operations.md)을 진행했습니다. 로컬 HTTP 가상 매장·별도 조회 자료·앱 수신함·재수집·실제 모델 진단을 대조했으며 실제 매장·공급자 계정·운영 경보의 인수는 미검증입니다. 아래 v0.2의 운영 요구는 그대로 유지합니다.

이 설계는 한국 SMB의 실제 업무를 수행하는 제품 Agent와, 해당 소프트웨어를 개선하는 기존 Factory Loop를 하나의 제품 구조로 연결합니다. 구현·배포가 완료됐다는 문서가 아닙니다. 아래의 선택은 설계를 구체화하기 위한 기준선이며, 고객 계약·실제 실행 권한·비용 한도를 대신하지 않습니다.

| 문서 | 답하는 질문 | 주요 내용 |
|---|---|---|
| [01 제품과 사용자 경험](01-product-ux.md) | 누가 어떤 일을 어떻게 맡기고 확인하는가 | 제품 범위, 사용자 여정, 화면·상태·행동, 빌더, 업무 예시 |
| [02 데이터와 API](02-data-api.md) | 무엇을 어디에 저장하고 어떤 계약으로 변경하는가 | Odoo 모델·제약·권한, API, 동시성, 이벤트, 마이그레이션 |
| [03 Agent 실행](03-agent-runtime.md) | Agent가 판단·실행·대기·복구를 어떻게 이어가는가 | 실행 엔진, 상태, 도구·기억·위임, 모델·trace |
| [04 Connector](04-connectors.md) | POS·네이버 데이터를 어떻게 정확하게 연결하는가 | 인증·수신·변환·투영·대조·복구 |
| [05 Factory와 출시](05-factory-release.md) | 실패가 어떻게 코드 개선과 실제 적용으로 이어지는가 | 기존 Factory 재사용, 재현·평가, 적용·복구 |
| [06 보안·운영·검증](06-security-operations-evaluation.md) | 무엇을 확인해야 운영·검증이 완료되는가 | 위협·권한·증거, 환경·장애·복구, 평가·인수·구현 순서 |
| [07 빌더 정의와 실행 계약](07-builder-contract.md) | 시각적으로 만든 Agent가 실제 실행으로 어떻게 바뀌는가 | JSON 정의, 허용 노드, 타입·제어 검증, 컴파일·게시·배치 |
| [08 지식 생명주기](08-knowledge-lifecycle.md) | 자료를 어떻게 등록·검수·교정·검색·인용하는가 | 원문·변환·품질·민감정보·색인, corpus·snapshot, 검색·인용·피드백 |
| [09 자연어 제작 보조](09-authoring-assistant.md) | 말로 요청한 변경을 어떻게 안전한 초안으로 만드는가 | 범위 위임, patch·검증·비교·적용·되돌림, JSON 동등성 |
| [10 STORM 반영과 인수 대조](10-storm-traceability.md) | 어떤 연구 근거가 어디에 반영됐고 무엇을 확인해야 하는가 | 관찰·실험·추정의 구분, ST01~ST14 반영, 수용·변형·제외 결정 |

문서 간 용어·상태·경계의 공통 기준은 이 README입니다. 필드·API의 상세 계약은 02, Agent 실행은 03, 공급자별 데이터 처리는 04, 기존 Factory와 적용 기록은 05, 운영·평가는 06, 제작 정의와 컴파일은 07, 지식 처리는 08, 자연어 초안 변경은 09가 정본입니다. 10은 연구 근거와 설계·인수의 연결표입니다. 같은 내용의 서로 다른 구현을 만들지 않습니다.

점주 경험을 먼저 보려면 01, 전체 아키텍처는 이 문서와 02·03, 제작 플랫폼 개발은 01·07·08·09 순서로 읽습니다. 실험 수치와 적용 한계는 06·10을 함께 읽습니다.

## 2. 사용자 요청과 설계 범위

사용자가 요청한 세 가지 목표를 유지합니다.

1. Odoo 오픈소스 ERP에 STORM 연구를 활용한 Agent Building 기능을 추가하고 Dify형 제작 경험을 참고합니다.
2. 사용자가 만든 Factory Loop를 바탕으로 소프트웨어가 지속적으로 개선되는 체계를 구축합니다.
3. 토스플레이스와 네이버의 대상 서비스를 구분해 한국 SMB 데이터를 연결합니다.

대표 검증 업무는 재고·부분 입고·부족분 대응과 거래 중복·취소 정합성으로 잡습니다. 이는 평가 자료와 최초 구현을 구체화하기 위한 선택입니다. 사용자가 첫 고객·업종을 확정한 사실이 아니며, 전체 제품을 단일 품목 도구로 한정하지 않습니다.

### 2.1 이번 설계의 산출물과 실행 범위

- 업무·화면·데이터·API·실행·배포 경계를 개발 가능한 계약으로 정의합니다.
- 정상·실패·대기·중지·복구와 버전 변경을 포함합니다.
- 기존 구현과 신규 기능, 외부 조건과 실제 인수 기준을 구분합니다.
- 제품 코드·DB·클라우드·데몬·저장소 자동 처리·모델 호출·실제 외부 거래를 시작하지 않습니다.

## 3. 주요 설계 결정

| ID | 설계 기준선 | 선택 이유 | 다시 검토할 조건 |
|---|---|---|---|
| D01 | 고객사별 Odoo DB, 고객사 내부 다점포 | 고객사 경계와 Odoo 회사·창고 경계를 구분하고 고객별 복구를 단순화합니다. | 측정된 고객 수·운영비·DB 수용 한계 |
| D02 | Odoo Owl 확장 UI, 기존 세션·업무 화면 재사용 | 별도 React 앱·BFF·로그인 체계를 초기부터 만들지 않습니다. | 독립 배포·상호작용·성능 요구를 Owl 확장으로 충족하지 못할 때 |
| D03 | 별도 Python 제품 Agent worker | ERP HTTP 요청을 장시간 점유하지 않고 상태 실행을 분리합니다. | 실제 배포 조건·운영 복잡도 평가 |
| D04 | LangGraph의 지속 실행과 LangChain `create_agent` 재사용 | 업무 제어와 모델의 도구 선택을 구분하고 새 모델 루프를 중복 구현하지 않습니다. | 공식 API·설치본 대조 또는 대표 업무 평가에서 부적합할 때 |
| D05 | 고객사별 별도 runtime DB | 체크포인트와 업무 원장의 권한·수명·복구를 분리합니다. | 규모·운영비와 실제 격리 요구 |
| D06 | Odoo Goal·Operation이 업무 상태·효과의 원본 | 체크포인트의 성공을 업무 완료·외부 효과로 오해하지 않게 합니다. | 원본 책임을 바꾸는 별도 아키텍처 변경 |
| D07 | inbox/outbox와 멱등 전달 | Odoo·수신 저장소·runtime DB 사이 분산 트랜잭션을 만들지 않습니다. | 수용량·지연의 측정된 병목 |
| D08 | Connector 원문 보존·정규화·Odoo 투영을 구분 | 원천 대조와 재처리, 회계·재고의 이중 반영을 방지합니다. | 공급자 계약·자료 보존 조건 변경 |
| D09 | 기존 로컬 Factory와 native Codex·Claude 실행 유지 | 사용자가 구현한 자산과 검증 경로를 재사용합니다. | 처리량·호스트 가용성의 구체적 요구 |
| D10 | 별도 적용 기록에 `factory_pr`·`agent_asset` 출처 구분 | 코드 후보는 Factory ready·PR을, 빌더 게시 자산은 불변 hash·컴파일·평가를 근거로 적용합니다. | 기존 Factory·제품 게시 경로의 명시적 확장 |
| D11 | 허용된 관측 저장소와 내용 참조 | 개인정보·비밀을 임의의 외부 추적기에 보내지 않습니다. | 사용자·프로젝트의 목적지·보존 정책 변경 |
| D12 | 모델·Agent·워크플로우·도구·정책·평가 버전을 분리 | 어떤 변경이 행동·비용을 바꿨는지 재현할 수 있습니다. | 단순화가 동일한 재현·복구를 보장하는 경우 |
| D13 | 원문·변환/교정·검수·corpus/index·검색 snapshot 분리 | 처리 성공·정확성·민감정보·검색 가능을 다른 축으로 검사하고 인용·복구를 재현합니다. | 자료·권한·보존 정책 또는 실제 처리 비용 변경 |
| D14 | 자연어 제작도 같은 불변 DraftRevision·검증·patch 적용 경로 사용 | GUI·JSON·제작 보조가 다른 정의를 만들거나 운영 권한을 우회하지 않게 합니다. | 실제 제작 업무에서 경로·협업 계약의 확장 필요 |
| D15 | standard/iterative/exhaustive 검색과 범위별 평가 | top_k를 전체 열거로 오해하지 않고 품질·누락·시간·실제 사용량을 함께 비교합니다. | 같은 고정 사례·corpus에서 더 나은 구성이 검증될 때 |

D04는 제품 Agent에 대한 설계입니다. 개발 Factory의 기존 코딩 Agent를 LangGraph로 교체하는 결정이 아닙니다. 라이브러리 버전은 아직 설치·검증하지 않았으므로 구현 착수 시 공식 문서·잠금 파일·설치 API를 대조해 고정합니다.

## 4. 시스템 구성과 신뢰 경계

```mermaid
flowchart LR
    subgraph U[사용자 영역]
      OWNER[점주 운영 화면]
      STAFF[직원 업무 화면]
      STUDIO[제작자 Studio]
    end
    subgraph T[고객사별 업무 영역]
      ODOO[Odoo 확장 API와 업무 도구]
      ERPDB[(고객사 Odoo DB)]
      WORKER[Python Agent worker]
      RUNTIMEDB[(고객사 runtime DB)]
      RAW[(고객사 분리 원문 저장)]
      INBOX[Connector 수신·동기화]
      KNOWLEDGE[지식 처리·색인 worker]
      INDEX[(고객사 분리 corpus·검색 index)]
      AUTHOR[범위가 제한된 제작 보조]
    end
    subgraph P[외부 업무 서비스]
      POS[토스플레이스·네이버 대상 서비스]
      VENDOR[허용된 거래처·업무 채널]
      MODEL[선택한 모델 공급자]
    end
    subgraph F[개발·출시 영역]
      EVIDENCE[비식별 증거·재현 자료]
      FACTORY[기존 Factory Loop]
      PR[Draft PR와 검사·검토]
      RELEASE[별도 출시 연결과 적용 기록]
    end
    OWNER --> ODOO
    STAFF --> ODOO
    STUDIO --> ODOO
    STUDIO --> AUTHOR
    AUTHOR -->|초안 patch만| ODOO
    AUTHOR --> MODEL
    ODOO <--> ERPDB
    WORKER <--> RUNTIMEDB
    WORKER --> ODOO
    WORKER --> MODEL
    POS --> INBOX
    INBOX --> RAW
    INBOX --> ODOO
    ODOO --> KNOWLEDGE
    KNOWLEDGE --> RAW
    KNOWLEDGE --> INDEX
    KNOWLEDGE --> ODOO
    WORKER -->|권한 있는 검색 도구| INDEX
    ODOO --> VENDOR
    ODOO --> EVIDENCE
    WORKER --> EVIDENCE
    EVIDENCE --> FACTORY
    FACTORY --> PR
    PR --> RELEASE
    ODOO -->|불변 게시 자산| RELEASE
    RELEASE --> ODOO
```

초기에는 고객사별 Odoo 프로세스·설정·DB 역할도 분리해 DB 선택 실수를 줄입니다. 단일 PostgreSQL 호스트를 쓰더라도 고객 DB·runtime DB별 역할과 비밀을 구분합니다. 고객사 수가 늘면 프로세스·호스트 배치를 바꿀 수 있으나 DB 라우팅·권한·복구 계약을 먼저 유지합니다.

중앙에 필요한 고객 디렉터리는 첫 단계에서 배포자가 관리하는 읽기 전용 구성으로 시작합니다. 외부 hostname, 내부 고객 참조, 허용 서비스 연결과 비밀 참조만 둡니다. 고객 원장·대화·모델 입력을 공통 디렉터리에 모으지 않습니다. 셀프서비스 고객사 생성 기능은 별도 확장입니다.

지식 처리와 제작 보조는 별도 책임 경계입니다. 초기 배포에서 반드시 각각 새 서비스·DB를 만들라는 뜻은 아닙니다. 기존 Python worker의 분리된 job·권한·큐를 재사용할 수 있습니다. 지식 검색은 현재 ACL을 검사하는 도구를 통하며 모델이 index에 직접 접속하지 않습니다. 제작 보조는 허용한 초안 도구만 사용하고 운영 Goal·원장·위임·배포를 변경하는 도구를 갖지 않습니다. parsing/embedding 비용도 고객·작업 예산에 포함합니다.

## 5. 업무·실행·효과·적용의 구분

| 개념 | 의미 | 원본 |
|---|---|---|
| Goal | 맡긴 목표·기한·완료 조건·진행 상태 | Odoo |
| Run | 한 번의 실행 시도·재개 단위 | 제품 실행 기록 |
| Runtime thread | Goal의 지속 실행 문맥 | runtime DB와 서버 매핑 |
| Checkpoint | SDK가 저장한 실행 재개 지점 | runtime DB |
| Deployment snapshot | 활성화한 배치 revision의 비밀 없는 불변 실행 설정 | 고객사 Odoo DB |
| Operation | 실제 변경 의도·권한 판정·효과·대사 | Odoo |
| Source event | 공급자 사건·원문 참조·처리 근거 | Connector 저장소와 Odoo 메타 |
| Finding·FactoryTask | 개발 결함 후보와 코드 수정 작업 | 기존 Factory |
| Release record | 검증 후보의 적용·확인·복구 | 별도 출시 기록 |
| DraftRevision·WorkflowPatch | 제작 정의의 불변 이력과 범위 있는 변경 제안·적용 | 고객사 Odoo DB |
| Knowledge revision·review | 원문에서 파생한 변환·교정과 품질·민감정보 판정 | 고객사 Odoo DB와 분리된 파일 저장 |
| Corpus·knowledge snapshot | 검색할 자료·색인 generation·권한 범위의 고정 구성 | 고객사 지식 메타·index |
| Retrieval run·evidence claim | 검색 후보·범위·실제 주장별 인용 | 고객사 실행·지식 기록 |
| Artifact | 실제 저장한 산출물·내용 hash·현재 조회 권한 | 고객사 메타·파일 저장 |

Goal 하나에 여러 Run·Operation이 연결될 수 있습니다. Run이 끝나도 Goal이 외부 결과를 기다릴 수 있습니다. Goal이 취소돼도 이미 전송한 Operation의 결과 대사는 이어질 수 있습니다. PR의 `ready`는 Goal 달성이나 Release 수용을 뜻하지 않습니다.

### 5.1 공통 상태 계약

| 객체 | 상태 |
|---|---|
| Goal | `active`, `waiting`, `succeeded`, `failed`, `cancelled` |
| Operation | `prepared`, `dispatched`, `confirmed`, `rejected`, `unknown`, `aborted` |
| 신규 Release record | `candidate`, `authorized`, `deploying`, `verifying`, `accepted`, `blocked`, `rolled_back`. 출처는 `factory_pr` 또는 `agent_asset`입니다. |

Goal 대기 사유는 `data_pending`, `external_confirmation`, `budget_exhausted`, `delegation_required`, `user_input`, `scheduled`, `goal_conflict`, `manual_review`, `trace_unavailable`입니다. 화면의 한국어 설명은 이유·다음 행동·시각을 포함하며 내부 enum을 그대로 보여 주지 않습니다.

기존 Factory의 camelCase와 상태를 그대로 유지합니다. 신규 제품 API는 snake_case를 사용하며 연결 어댑터에서 명시적으로 매핑합니다.

지식·제작의 상태를 Goal·Operation 상태로 합치지 않습니다. parse/index job은 `queued/running/succeeded/failed/cancelled`이며 처리 단계는 stage로 둡니다. 지식 검수의 `quality_status=unreviewed/review_required/accepted/rejected`와 `privacy_status=unchecked/clear/restricted/blocked`를 따로 관리합니다. 화면의 index_status는 index job·corpus manifest에서 계산한 투영입니다. 처리·내용 검토·민감정보·검색 가능을 단일 “완료” 배지로 바꾸지 않습니다.

NodeResult의 `ok/partial/blocked/error/cancelled/unknown`, evidence claim의 `candidate/insufficient/cited`, feedback case의 `submitted/triaged/candidate/evaluated/closed/rejected`도 각 객체의 계약입니다. 상세 상태 전이와 권한은 02·03·08·09를 따릅니다. 노드 종료·응답 표시·stream 종료·run 종료·Goal 완료는 별개 사건입니다.

### 5.2 숫자·시각·동시성 계약

- 금액은 `currency`와 `amount_minor`의 정수 10진 문자열로 전달합니다. 예: `{"currency":"KRW","amount_minor":"50000"}`. 표시·합계·반올림은 통화 규칙을 따릅니다.
- 수량은 10진 문자열 `quantity`와 `uom_ref`로 전달합니다. 품목별 단위 변환은 명시적으로 저장합니다.
- 시각은 timezone이 있는 RFC 3339와 UTC 저장을 기준으로 하고, 매장의 시간대·영업일·취소일·정산일은 별도 필드로 보존합니다.
- Goal·Operation의 `revision`은 각각 단조 증가합니다. API 변경은 ETag/If-Match로 낡은 화면·요청을 검출합니다.
- `Idempotency-Key`는 같은 HTTP 재요청을 구분하고, `semantic_key`는 같은 업무 의도의 중복 효과를 막습니다.
- Odoo의 `lease_epoch`가 worker fencing의 최종 기준입니다. checkpoint나 늦게 도착한 응답이 이를 덮어쓰지 않습니다.
- 시작한 Goal은 `deployment_snapshot_ref`로 과거 배치의 실제 설정을 고정합니다. 현재 위임·철회·자료 ACL·자격 증명 유효성과 업무 사실은 최신 값으로 다시 확인합니다.
- `unknown`은 실패·미실행이 아닙니다. 기존 효과를 확인할 때까지 예약·중복 차단을 유지합니다.
- `definition_hash`, `agent_asset_hash`, `candidate_bundle_hash`, `snapshot_hash`를 구분합니다. 같은 자산도 배치 revision·knowledge snapshot·corpus/index generation·검색 profile·정책이 바뀌면 적용 bundle과 평가 근거를 다시 판정합니다.
- 초안은 schema_version 2의 literal/reference binding과 불변 DraftRevision을 사용합니다. canvas·목록·JSON·자연어 변경·import는 같은 정의·검증·저장 경로를 사용합니다.

## 6. 대표 흐름의 연결

### 6.1 목표 수행

1. 점주가 목표와 기한을 전달합니다. 기존 자료·위임으로 알 수 있는 값은 직접 조회합니다.
2. Odoo가 Goal과 완료 조건을 저장하고 실행 사건을 outbox에 남깁니다.
3. worker가 신뢰된 고객 문맥과 lease를 받아 기존 Goal thread를 실행합니다.
4. Agent는 사실 조회·대안 비교와 실행 후보를 만듭니다.
5. Odoo 도구가 최신 목표·위임·예산·현재 상태·lease를 확인하고 Operation을 준비합니다.
6. 허용된 변경을 실행하고 결과를 저장·조회·대사합니다.
7. 실제 완료 조건을 만족하면 Goal을 성공으로 처리하고 근거를 표시합니다.
8. 기다려야 하면 이유·깨울 사건·다음 확인 시각을 저장하고 worker를 놓아줍니다.

### 6.2 실패와 소프트웨어 개선

1. 제품 trace와 원천·원장 결과의 최초 불일치를 확인합니다.
2. 운영 복구·외부 대기·권한 문제와 코드 결함을 구분합니다.
3. 허용된 비식별 증거와 재현 사례를 내보냅니다.
4. 로컬 재현 실패를 기존 Finding·FactoryTask에 연결합니다.
5. 기존 native 진단·수정·검사·새 세션 검토·Draft PR·CI를 수행합니다.
6. 별도 출시 연결이 검증 후보와 실제 배포 버전을 확인합니다.
7. 적용 후 같은 실패와 기존 정상 업무를 평가합니다.
8. 코드 복구·기존 원장 정정·업무 재개가 각각 확인돼야 문제를 닫습니다.

빌더에서 만든 불변 게시 자산은 `agent_asset` 출처로 컴파일·평가·배치 revision을 연결해 같은 적용 경로를 사용합니다. 코드·compiler를 바꾸지 않는 제작자 자산에 불필요한 PR을 요구하지 않습니다. 운영 배치 활성화는 최신 위임·평가·대상·복원 조건을 검사하며, 단순 초안 저장·합성 시험과 구분합니다.

### 6.3 지식과 GUI 제작

1. 제작자가 원문을 등록합니다. 허용 형식·크기·현재 자료 권한을 확인하고 고객사 분리 저장소에 원문 revision을 보존합니다.
2. parse job이 변환본·페이지/표/셀 참조를 만들고 원문·변환본 비교 화면을 제공합니다. 처리 성공과 정확성 검토를 구분합니다.
3. 오류가 있으면 새 교정 revision을 만들고 품질·민감정보 판정과 영향 범위를 남깁니다. parser 배지로 내용 정확성을 대신하지 않습니다.
4. 허용 자료로 corpus·index generation·knowledge snapshot을 만들고 검색 profile을 선택합니다. 현재 ACL·hard withdrawal은 고정 snapshot보다 우선합니다.
5. canvas·목록·JSON으로 정의를 편집하거나 제작 보조에 허용 범위를 위임합니다. 보조는 base revision에 대한 patch와 검증·변경 요약을 만들고 정식 저장 경로로 적용합니다.
6. 컴파일·합성 smoke·실제 모델 의미 평가를 구분합니다. 검색 후보·불충분 근거·실제 인용, 처리 누락·빈 출력·잘림과 비용을 확인합니다.
7. 게시 자산과 배치 후보를 만들고 정확한 candidate bundle의 평가로 적용합니다. 점주는 결과·근거·남은 항목과 실제 효과를 확인합니다.
8. 피드백은 triage·교정 후보·회귀 평가를 거쳐 새 지식/자산 후보로 이어집니다. 피드백 문구가 즉시 공통 사실·원장·운영 지식이 되지 않습니다.

모든 정상 범위의 초안 변경에 사람이 버튼을 반복해서 누르게 하지 않습니다. 제작자가 미리 허용한 범위에서는 검증된 patch를 자동 적용할 수 있습니다. 운영 업무도 유효한 사전 위임 안에서는 Agent가 진행합니다. 범위를 넘는 권한·새 외부 효과·자료 제한은 해당 경계에서만 다룹니다.

## 7. 초기 구현의 최소 완료 단위

| 순서 | 완료 단위 | 통과 증거 |
|---|---|---|
| I0 | 고객 문맥·권한·관측 수신 기반 | 권한 있는 작은 실행의 trace 조회와 고객사 차단 |
| I1 | 합성 POS 사건→Odoo 투영 | 중복·취소·순서 역전 후 원장 일치 |
| I2 | Goal·위임·Operation·대사 | 중복 효과·철회·낡은 lease·미확인 결과 처리 |
| I3 | 실제 모델의 대표 업무 | 입력·판단·도구·저장·화면·복구의 trace 대조 |
| I4 | 자료 등록·검수·색인→빌더 제작·시험·게시·복원 | 원문/교정·corpus·profile·초안/운영 버전·실제 실행 버전 일치 |
| I4a | 자연어 patch·JSON·import/export·되돌림 | 같은 정의 hash·CAS·동등성, 제한된 자동 적용과 의미 평가 |
| I5 | 제품 실패→기존 Factory PR | 재현 전후 결과·보호 기준·실제 head 근거 |
| I6 | 허용 환경 적용→업무 결과 확인 | 실제 적용 버전·회귀·복구·잔여 영향 |
| I7 | 허용된 실제 매장 인수 | 원천·Odoo·Agent·화면·운영 경보 대조 |

설계가 상세하다는 이유로 모든 모듈을 한 번에 구현하지 않습니다. I0부터 작은 업무를 끝까지 잇고, 각 단계의 실패를 다음 회귀 사례로 보존합니다.

## 8. 외부 확인 게이트

| 게이트 | 확인할 사실 | 막히더라도 진행할 수 있는 일 |
|---|---|---|
| G-ODOO | 배포용 버전·Python/PostgreSQL·모듈·지원 정책 | 현재 소스 기준 확장·도구 계약·합성 평가 |
| G-STORM | 공개 본문 수집·분석과 v0.2 설계 반영 완료. 원실험 재현·현행 제품 차이·재사용 범위는 미확인 | 10의 근거·인수 대조와 합성 구현·평가 준비 |
| G-KNOWLEDGE | 실제 parser·형식별 정확성·embedding/index·ACL 필터·OCR/vision 경로·처리 비용 | 원문/교정·job·scope·citation 계약, 합성 오류·파싱·권한 사례 |
| G-TOSS | 앱·매장·인증·검수·웹훅·조회·변경 권한 | 공식 계약 기반 대역·정규화·중복·대조 |
| G-NAVER | 대상 서비스·접근·제휴·상태 처리 주체 | 서비스별 경계·샘플·미확인 값 처리 |
| G-MODEL | 실제 계정의 모델·도구·구조화 출력·가격·한도 | 모델 교체 계약·실행 제어·대역 통합 |
| G-ACTION | Odoo 문서 생성·확정 이후 실제 거래처 전송·수락·납기·입고를 확인할 도구와 업무 계약 | 내부 문서 처리·조회·합성 executor·대사·실제 목표 판정 |
| G-TRACE | 기존 exporter·목적지·자료·보존·조회 권한 | 비식별 로컬 증거 형식·상태·인수 설계 |
| G-GITHUB | 저장소·검사·게시·구현 위임·실제 CI | 기존 Factory와 대역·로컬 재현 연결 |
| G-RELEASE | 배포 환경·적용 범위·권한·중단·복구 | 적용 기록·후보 비교·호환 평가 |

게이트는 미확인 사실을 기록하는 도구입니다. 개발 Agent가 임의로 조건을 낮추거나, 모든 설계·독립 작업을 중단하는 승인 절차로 사용하지 않습니다.

## 9. 근거와 검토 범위

### STORM 후속 자료 확인

v0.1 작성 당시에는 첨부 Markdown의 목차만 확보했습니다. 이후 사용자가 제공한 웹 링크를 실제 브라우저로 열고 상세 본문 19개를 포함한 HTML 35개와 참조 이미지 475개를 보존했습니다. [STORM 원문 확인·설계 대조](../../research/storm-20261106/STORM_원문확인_및_설계대조_20261106.md)와 [오프라인 자료 목록](../../research/storm-20261106/README.md)에 근거·추가 필요 기능·연구 한계를 정리했습니다.

v0.2는 이 대조에서 확인한 공백을 01~09에 설계·API·상태·인수 조건으로 반영했습니다. 상세한 [STORM 반영 대조](10-storm-traceability.md)에서 원 연구와 변경 위치를 확인할 수 있습니다. 기존 v0.1을 STORM 분석 완료본으로 소급하는 변경이 아니며, 이전에 제공한 v0.1 ZIP은 당시 설계의 보존본입니다. 원문 확인·분석 보고서는 확보 당시의 v0.1 공백을 기록한 연구 자료로 유지합니다. 그 보고서의 “추가 필요”는 당시 상태이며 현재 설계는 이 v0.2 문서 묶음이 정본입니다.

- [제품 맥락](../../../PRODUCT.md)
- [기존 상세 기획](C:/Users/aquap/.codex/visualizations/2026/11/06/01a1af84-9754-7982-ae4b-76c003012bb2/Agentic_SMB_OS_기획_및_Factory_Loop_고도화_상세안_20261106.md)
- [Factory 프로젝트 지침](C:/Users/aquap/Desktop/Factory-Loop/AGENTS.md), [현재 계약](C:/Users/aquap/Desktop/Factory-Loop/src/types.ts), [보존된 검증 기록](C:/Users/aquap/Desktop/Factory-Loop/docs/verification-2026-11-06.md)
- Odoo 조사 기준: Community 20.0 소스, `f6229ff5157fc3d417d3b326e1abe0dea1bf93a1`
- Factory 조사 기준: 전달 ZIP `0.3.0+build.a60123ddbdf0`, 소스 `778f2fa94f0f593c2838ce41ff184f62e297d8ff`

이 문서 묶음의 검토는 구조·계약·근거·내부 일관성에 대한 설계 검토입니다. 실제 실행·원장·화면·배포·경보 수신을 검증했다는 뜻은 아닙니다.

### v0.2 변경 이력

| 영역 | 이번 보완 | 유지한 경계 |
|---|---|---|
| GUI 제작 | 지식·자연어 보조·JSON·변수·bounded iterate·파일 결과까지 정상 여정 연결 | Owl·단일 정의·등록 도구·기존 compiler |
| 지식 | 원문/교정·검수 축·corpus/snapshot·3검색모드·주장별 인용·피드백 | 현재 ACL·자료 철회 우선, ERP 사실 별도 |
| 실행 | typed binding·NodeResult·필수/참고 병렬 join·한도·stream·모델 profile | 실제 쓰기는 기존 Operation·executor, SDK 실행기 재사용 |
| Factory/출시 | 실패 분류·자료/자산/코드 개선 경로·정확한 bundle 평가·복귀 범위 | 기존 native Factory와 ready 의미, 원장 복구 별도 |
| 검증 | 원 연구의 수치·혼입 조건·누락·조용한 실패를 구체적인 인수 사례로 변환 | 실제 제품·모델 trace 검증은 구현 후 수행 |
