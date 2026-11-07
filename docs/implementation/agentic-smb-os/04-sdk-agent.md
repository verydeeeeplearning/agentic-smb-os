# I3 SDK·실제 모델·도구·예산·trace 검증 기록

기준일: 2026년 11월 6일  
모듈: `agentic_smb 20.0.4.0.0` · 상태: 작은 합성 업무의 실제 모델 경로 검증 완료  
이전 단계: [I2 실행 제어](03-control-runtime.md) · 검증 정본: [verification-i3.json](verification-i3.json)

## 1. 구현 결과

**실제 모델이 현재 목표와 정책을 조회하고 행동을 선택한 뒤, I2의 권한·예산 경계를 거쳐 합성 업무를 실행하고 결과를 확인하는 경로를 연결했습니다.** 화면에서 입력한 요청, SDK의 모델·도구 실행, Odoo 업무 기록, 별도 공급자 기록과 화면 재조회를 대조했습니다.

검증 업무는 “현재 목표와 위임·예산을 직접 조회한 뒤 허용 범위 안에서 10,000원 합성 요청을 한 번 실행하고 결과를 확인해 주세요”입니다. 모델이 실제로 `read_goal → read_policy → SpendDecision`을 선택했습니다. 서버는 증거·금액·목표 revision·lease·현재 위임·업무 예산·모델 예산을 확인한 뒤 합성 효과를 한 번 만들었습니다.

Odoo 검사 **105개**, 별도 SDK 경계 검사 **4개**, 합성 공급자 검사 **1개**가 통과했습니다. 실제 모델 정상 실행 두 건, 실제 응답 한 번 뒤 호출 한도로 멈춘 사례, 호출 전 비용 한도로 멈춘 사례를 구분해 기록했습니다. 완료 업무의 새 프로세스 재실행에서는 모델 호출과 효과가 추가되지 않았습니다.

이 단계는 실제 모델과 합성 업무 효과를 결합한 검증입니다. 토스플레이스·네이버·실제 공급자, 발주·결제·회계·재고 posting, 상시 worker·운영 배포는 검증하지 않았습니다. 작은 업무의 성공을 전체 가게 운영 품질이나 일반 Agent 제작 플랫폼의 완료로 확대하지 않습니다.

## 2. SDK와 실행 구조

Odoo 환경 `.venv-smb`와 SDK worker 환경 `.venv-smb-agent`를 분리했습니다. Odoo 프로세스에 모델 SDK 의존성을 추가하지 않았습니다. 직접 의존성은 [requirements-agent.in](../../../dev/smb_os/requirements-agent.in), 전이 의존성과 다운로드 hash는 [requirements-agent.lock](../../../dev/smb_os/requirements-agent.lock)에 고정했습니다.

| 구성요소 | 실제 설치·사용 버전 | 역할 |
|---|---|---|
| LangChain | 1.4.9 | 공식 `create_agent`의 모델·도구 반복과 구조화 출력 |
| LangChain Core | 1.7.6 | 메시지·도구·callback 계약 |
| LangGraph | 1.2.20 | `plan → execute → verify`와 지속 실행 상태 |
| LangChain OpenAI | 1.7.4 | OpenAI Responses 모델 adapter |
| OpenAI Python SDK | 3.46.0 | 실제 모델 API 호출 |
| PostgreSQL checkpointer | 3.2.0 | 공식 `PostgresSaver`의 checkpoint 저장·조회 |

공식 가이드의 `create_agent`, `ToolStrategy`, middleware, checkpointer API를 확인하고 설치본의 함수 서명과 대조했습니다. 일반 JSON 모델 응답 파서나 별도 checkpoint 엔진을 만들지 않았습니다. [LangChain Agents](https://docs.langchain.com/oss/python/langchain/agents), [구조화 출력](https://docs.langchain.com/oss/python/langchain/structured-output), [호출 한도 middleware](https://docs.langchain.com/oss/python/langchain/middleware/built-in), [LangGraph checkpointer](https://docs.langchain.com/oss/python/langgraph/checkpointers)를 기준으로 했습니다.

```mermaid
sequenceDiagram
    participant U as Odoo 화면
    participant O as Odoo Goal·위임·예산
    participant W as SDK worker
    participant M as 실제 모델
    participant P as 합성 공급자
    U->>O: 요청·금액·기한·모델 한도 저장
    W->>O: Goal 조회·lease·SDK 실행 등록
    W->>M: 예약 후 모델 호출
    M-->>W: 현재 목표·정책 조회 도구 선택
    W->>O: 범위가 고정된 읽기
    W->>M: 실제 도구 결과 재입력
    M-->>W: 구조화 행동 후보
    W->>O: 수신 trace·증거·현재 권한 검사
    W->>P: I2 인가를 받은 같은 Operation 실행
    P-->>O: 서명된 합성 결과 대사
    W->>O: 결과 재조회·trace/저장 대조
    U->>O: 새로고침·실행 근거 확인
```

checkpoint는 같은 격리 PostgreSQL 클러스터의 별도 `smb_os_runtime_dev` DB에 저장합니다. Odoo Goal의 `runtime_thread_id`를 그대로 SDK thread에 사용합니다. SDK 상태에는 메시지·구조화 결정·결과를 저장하며 API 키·lease token·dispatch token·공급자 키를 넣지 않습니다. Odoo의 Goal·Operation·예약이 업무 원본입니다.

### 2.1 저장과 API

`smb.agent.run`은 Goal·실행자·실제/대역 구분·SDK 버전·고정 profile·시작/종료·검증 결과를 저장합니다. `smb.agent.model.call`은 호출별 예약·상태·provider 응답 ID·입출력 토큰·계산 비용·초과 여부를 저장합니다. 실제 trace는 기존 불변 `smb.control.event`에 `agent.*` 사건으로 추가합니다. Goal에는 봉인한 요청과 모델 한도, 연결된 실행·호출을 저장합니다.

| 경로 | 행동 | 보호 조건 |
|---|---|---|
| `POST /smb/v1/sdk/goals/{ref}/{action}` | `start`, `policy` | 현재 worker·매장 범위, 시작 시 현재 lease와 고정 profile |
| `POST /smb/v1/sdk/runs/{ref}/{action}` | `reserve`, `event`, `finish`, `read` | 예약·기록·종료의 실행 소유자 검사, 현재 권한·인가 조건 |
| `POST /smb/v1/sdk/calls/{ref}/{action}` | `settle`, `unknown` | 같은 실행 소유자, 중복 정산·변경 사용량 충돌 검사 |
| 기존 `GET /smb/v1/goals/{ref}` | 업무·모델 예산·실행 결과 | 로그인한 현재 배정 사용자의 조회 권한 |

서비스 POST는 JSON-RPC, `smb_control` 범위의 bearer 키와 `Idempotency-Key`를 사용합니다. body의 tenant·actor 선택과 브라우저 쿠키 대체는 허용하지 않습니다. 모델 사용량 수신은 현재 lease가 끝났더라도 같은 실행자의 사실을 정산할 수 있게 했으며, 새 모델 호출 인가는 현재 lease로 다시 검사합니다. 모델·실행 기록의 일반 생성·수정·삭제는 차단합니다.

주요 코드는 [Odoo 저장·예산 서비스](../../../custom_addons/agentic_smb/models/agent_runtime.py), [SDK API](../../../custom_addons/agentic_smb/controllers/agent_runtime.py), [SDK worker](../../../dev/smb_os/i3_worker.py), [실제 trace 수집](../../../dev/smb_os/agent_trace.py), [독립 대조기](../../../dev/smb_os/verify_i3.py)입니다.

## 3. 고정 profile·도구·실행 인가

불변 DeploymentSnapshot에 `i3-luna-1` profile을 포함합니다. 모델 ID는 `gpt-6-luna`, API는 Responses, `reasoning.effort=none`, `store=false`입니다. prompt·도구 registry·가격 확인일·입출력 한도도 profile에 저장합니다. 공급자 모델 ID가 alias이므로 모델 가중치의 영구 동일성까지 보장하는 snapshot으로 해석하지 않습니다.

현재 모델의 function calling·추론 설정·가격은 [GPT-6 Luna 공식 설명](https://developers.openai.com/api/docs/models/gpt-6-luna)을 확인했습니다. 이 설정의 실제 지원은 이번 모델 응답과 trace에서도 확인했습니다. 자동 모델 대체와 SDK의 자동 API 재시도는 사용하지 않습니다.

모델에 공개한 읽기 도구는 두 개입니다.

| 도구 | 반환하는 사실 | 고정한 경계 |
|---|---|---|
| `read_goal()` | 금액·상태·revision·snapshot hash와 근거 참조 | 신원·매장·Goal을 모델 인자로 받지 않습니다. |
| `read_policy()` | 현재 위임·허용 도구/대상·업무 예산·모델 예산 | 현재 사용자와 배정 Goal의 API만 호출합니다. |

`SpendDecision`은 `spend/wait`, 금액, 관찰한 Goal revision, 근거 참조와 짧은 설명을 반환하는 공식 구조화 출력입니다. 모델은 공급자 쓰기 도구·비밀·SQL·임의 URL·쉘에 접근하지 않습니다. `spend`는 행동 후보이며 전송 허가가 아닙니다.

서버는 SDK Goal의 dispatch 전에 해당 실행의 모델 입력·출력과 사용량, 두 도구 결과, 결정의 수신을 확인합니다. 결정의 금액·revision·근거가 실제 Goal·snapshot·위임과 일치해야 합니다. 이후 I2의 최신 회사/매장 권한·위임·lease·업무 예약 검사를 적용합니다. 수신 trace 없이 I2의 일반 prepare/dispatch만 호출해 SDK 실행 조건을 건너뛰는 경로도 차단했습니다.

최종 `verified` 역시 worker의 성공 선언만으로 저장하지 않습니다. 수신한 모델 출력의 응답 ID·토큰과 사용량 행, 도구 증거, 실제 Goal 상태·Operation 참조·snapshot·thread·예산 결과가 맞는지 서버가 검사합니다. 모델 응답의 완료 주장과 합성 효과 확인은 다른 사실로 보존합니다.

## 4. 두 종류의 예산과 불명확한 사용량

업무 예산은 기존 I2의 KRW 금액 예약입니다. 모델 예산은 Goal 단위의 호출 수·토큰·USD 계산 비용으로 따로 관리합니다. 재시작하거나 새 SDK run을 만들어도 같은 Goal의 모델 사용량을 초기화하지 않습니다.

기본 상한은 최대 모델 4회, 도구 4회, 총 44,000토큰과 계산 비용 0.006 USD입니다. 한 번 호출하기 전에 입력 최대 10,000토큰과 출력 최대 1,000토큰에 해당하는 11,000토큰·0.0015 USD를 서버에 예약합니다. worker는 직렬화한 입력 크기도 제한합니다. 예산이 부족하면 provider 호출을 시작하지 않습니다.

응답이 오면 provider가 보고한 입력·출력 토큰으로 예약을 정산합니다. 확인한 사용량이 예상보다 크면 실제 보고량을 보존하고 초과를 표시하며 새 호출·효과를 막습니다. timeout·사용량 누락은 `unknown`으로 남기고 예약을 유지합니다. 결과를 모르는 호출을 실패로 단정해 예약을 풀거나 다른 run에서 다시 청구하지 않습니다.

비용 계산은 2026-11-06에 확인한 표준 단가, 입력 100만 토큰당 0.10 USD·출력 100만 토큰당 0.50 USD를 사용합니다. 호출별 백만분의 1 USD 단위로 올림하며 cached input 할인은 적용하지 않은 보수적 계산액입니다. **사용량에 따른 계산액이며 공급자의 최종 청구서를 확인한 금액은 아닙니다.** 정책·계산 버전은 profile과 함께 보존합니다. [공식 가격](https://developers.openai.com/api/docs/pricing)

## 5. 실제 trace의 수신과 내용 대조

실제 관측 경로는 **SDK callback → 로컬 JSONL의 동기 저장·flush → 좁은 bearer API → Odoo 불변 제어 사건 → 수신 참조 기록**입니다. 실제 worker에 LangSmith 자동 추적을 끄고 `tracing_context(enabled=False)`를 적용했습니다. 환경에 LangSmith 키가 있다는 이유로 외부 전송을 활성화하지 않았습니다.

모델 호출의 실제 메시지·도구 정의, 모델의 도구 선택·인자·구조화 결정, 도구 결과, SDK 부모/자식 실행 ID, provider 응답 ID·사용량·지연, 상태 전이·오류·종료와 결과를 기록합니다. 비밀과 모델의 비공개 사고과정은 기록하지 않습니다.

추적 전송이 실패하면 원래 event key로 같은 사건만 재전송할 수 있습니다. trace 재전송이 모델·업무를 다시 실행하지 않는지 별도 검사했습니다. 수신에 실패하면 다음 효과로 넘어가지 않으며, 이미 발생한 모델 사용량·외부 효과는 별도 원본으로 대사합니다. 외부 exporter·상시 모니터링·경보 수신은 이번 검증 범위가 아닙니다.

완료 후 `verify_i3.py`는 모델을 다시 호출하지 않고 다음을 독립적으로 조회합니다.

1. 로컬 사건마다 Odoo의 수신 사건 참조·본문·Goal·thread·snapshot이 일치하는지 확인합니다.
2. 각 모델 응답 ID·입출력 토큰을 DB의 같은 model-call 행과 대조합니다.
3. 도구 결과의 호출 ID·내용이 다음 실제 모델 입력에 포함됐는지 확인합니다.
4. 공식 checkpointer에서 저장한 결정·최종 결과를 읽고 Odoo 결과와 비교합니다.
5. Odoo의 Operation·예산과 별도 SQLite 공급자 receipt를 대조합니다.
6. 화면 세션으로 별도 GET을 수행하고 사용자에게 표시한 결과와 비교합니다.

### 5.1 화면에서 입력한 대표 실행

| 항목 | 확인한 값 |
|---|---|
| Goal | `f8ead581-67b7-4e2f-8239-ed348dddcd0b` |
| SDK run·trace 참조 | `348a7cf1-877e-4450-9627-ed35ed024361` |
| thread | `ba136b51-77a2-4346-b247-d0a9df59c9db` |
| snapshot | `910e3288-57e5-4f20-8147-57e07d936081` |
| Operation | `e8850459-e510-4848-8741-e1ccad191fce` |
| 최종 checkpoint | `1f1d9eb6-d3f1-6925-8003-2aa54aae8696` |
| 결과 | Goal `succeeded`, SDK run `verified`, 합성 공급자 효과 1개 |
| 업무 예산 | 확정 10,000원 · 예약 0원 |
| trace | 로컬 32개 · Odoo 수신·본문 대조 32개 |

실제 모델 입력의 업무 요청은 화면에 입력한 한국어 문장과 같았습니다. 첫 응답은 인자가 없는 `read_goal`, 다음 응답은 `read_policy`를 선택했습니다. 두 도구 결과를 재입력한 뒤 모델이 요청 금액 10,000원·관찰 revision 1·실제 snapshot/위임 근거를 가진 `spend` 결정을 반환했습니다. 모델 설명은 활성 위임과 50,000원 한도 안에 들어간다는 내용이었습니다. 서버의 결과 확인 문구는 실제 저장된 금액을 읽어 생성했습니다.

| 실제 호출 | 선택한 결과 | 입력 토큰 | 출력 토큰 | 모델 지연 | 계산액(USD) |
|---|---|---:|---:|---:|---:|
| 1 | `read_goal` | 379 | 14 | 2,150ms | 0.000045 |
| 2 | `read_policy` | 493 | 14 | 1,062ms | 0.000057 |
| 3 | `SpendDecision` | 793 | 139 | 2,216ms | 0.000149 |
| **합계** | 모델 3회 · 읽기 도구 2회 | **1,665** | **167** | 모델 호출 합계 5,428ms | **0.000251** |

지연 합계는 callback으로 관찰한 모델 호출 구간의 합계입니다. 사용자 체감 전체 시간이나 운영 성능 목표로 일반화하지 않습니다. 모델 사용량을 부모 graph·도구·자식 run에 중복 합산하지 않았습니다.

실제 원본은 [로컬 trace](../../../.local/smb-os/i3/traces/348a7cf1-877e-4450-9627-ed35ed024361.jsonl)와 [독립 대조 결과](../../../.local/smb-os/i3/verified-348a7cf1-877e-4450-9627-ed35ed024361.json)에 있습니다. 이 경로는 Git 제외 로컬 자료이며 외부 공유본에 포함하지 않습니다.

### 5.2 예산·중복·실패 경계

| 사례 | 실제 실행 범위 | 확인한 결과 |
|---|---|---|
| 초기 정상 실행 | 실제 모델 3회, 합성 효과 | 입력 1,643·출력 176토큰, 계산액 0.000254 USD, 효과 1개 |
| 화면 입력 정상 실행 | 실제 모델 3회, 최종 코드·정상 UI 생성 경로 | 위 대표 실행과 DB·checkpoint·화면 일치 |
| 비용 한도 0 | 실제 adapter 경로, provider 호출 0회 | 예약·호출 전에 차단, 비용 0, 효과 0, Goal은 `waiting/budget_exhausted` |
| 호출 한도 1 | 실제 모델 1회 | 첫 사용량을 저장한 뒤 다음 호출 차단, 계산액 0.000045 USD, 효과 0 |
| 완료 Goal 재실행 | 새 worker 프로세스·기존 checkpoint | 호출 3→3, 같은 Operation·효과 1개, 저장 결과 변화 없음 |
| 모델 대역 통합 | 공식 SDK + 결정론 fixture | 모드 `stub`을 별도 기록하며 실제 모델 품질 근거에 합산하지 않음 |
| trace 전송 장애 | 대역으로 수신 실패 주입 | 같은 사건만 재전송, 모델·업무 재실행 없음 |
| 모델 응답 불명 | 대역 timeout·DB 모델 검사 | 사용량 예약 유지·새 호출 차단 |

비용 한도 0과 호출 한도 1의 run/trace 참조는 각각 `6155b94f-8e25-4d9b-945f-5d0a977a4ac0`, `8cb12d83-dde9-486a-b0d9-7ce7ba6a93d7`입니다. 예산 차단은 실패를 숨긴 성공으로 처리하지 않았습니다. 실제 모델이 호출된 전체 검증의 계산액 합계는 0.000550 USD입니다. 대역의 가상 토큰은 여기에 포함하지 않았습니다.

### 5.3 검사와 검증 범위

Odoo 105개는 이전 91개와 I3 모델·Form 12개, 신규 HTTP 경계 2개를 합친 수입니다. 모델 예산의 멱등 정산·공유된 Goal 한도·unknown 유지·초과 보존·기록 수신·lease·정상 생성·우회 인가 차단을 확인했습니다. 실제 HTTP 검사에서 좁은 bearer 역할과 다른 매장·신원 주입 거절, 예약·정산을 확인했습니다.

별도 SDK 경계 4개는 예산 차단 시 모델 미호출, 입력 크기 차단, timeout 시 unknown 유지, trace 전송만 재시도하는 계약입니다. 기존 공급자 계약 1개도 통과했습니다. I2 실제 강제 종료·복구 네 사례를 현재 코드로 다시 확인했습니다. 이번 I3 자체의 모델 호출 도중 강제 종료·미확정 원격 과금 대사는 실모델로 재현하지 않았습니다.

## 6. 화면과 재현 방법

Odoo의 **모델 시험 Goal 만들기**에서 요청·합성 금액·업무 예산·모델 한도를 저장합니다. 현재 로컬 검증에서는 별도 SDK worker 명령으로 실행을 시작합니다. 모델의 도구 선택과 실행 중 업무 판단을 사람이 대신하지 않습니다. 결과는 **합성 Goal → Agent 업무·실행 근거**와 실행 상세에서 조회합니다.

화면 생성→실제 모델 실행→새로고침→실행 상세의 provider 응답/사용량→별도 세션 GET을 확인했습니다. 이번 I3 화면 검사는 1440×900 데스크톱에 한정합니다. 자동 상시 배차·알림과 여러 기기 UX 인수는 남아 있습니다.

```powershell
# worker 전용 의존성 설치
uv venv --python 3.12 .venv-smb-agent
uv pip install --python .venv-smb-agent/Scripts/python.exe --require-hashes -r dev/smb_os/requirements-agent.lock

# 격리 runtime DB와 공식 checkpointer 준비
& .\.venv-smb-agent\Scripts\python.exe -X utf8 dev/smb_os/prepare_i3_runtime.py

# Odoo 개발 서버와 전체 검사: 각각 별도 터미널
& .\dev\smb_os\Start-Local.ps1 -Mode serve -HttpPort 8069
& .\dev\smb_os\Start-Local.ps1 -Mode test -HttpPort 8071

# 화면에서 만든 새 Goal의 참조를 사용합니다.
& .\.venv-smb-agent\Scripts\python.exe -X utf8 dev/smb_os/i3_worker.py --goal '<새_GOAL_참조>' --mode real

# 아래 검증 명령은 모델·업무를 다시 실행하지 않습니다.
& .\.venv-smb-agent\Scripts\python.exe -X utf8 dev/smb_os/verify_i3.py --goal '<검증할_GOAL_참조>'
& .\.venv-smb-agent\Scripts\python.exe -X utf8 dev/smb_os/test_agent_worker.py
```

모델 키는 사용자가 저장한 `.local/smb-os/i3/model.env`에서 읽습니다. 이 파일은 Git 제외 대상이며, SDK state·trace·검증 문서에 키를 복사하지 않았습니다. Odoo 역할 키·합성 공급자 키도 기존 제외 경로에 유지합니다. 개발 환경을 운영 비밀 격리·보존 정책의 인수로 해석하지 않습니다.

## 7. 다음 단계와 남은 범위

I3의 완료 범위는 한 개의 고정 profile·두 읽기 도구·한 종류의 합성 효과를 가진 작은 업무입니다. 다음 I4에서는 자료 등록·변환 검수/교정·색인·검색/claim과 제작 정의·컴파일·게시를 연결합니다. 이번 시험 자산이 일반 Agent 게시·운영 ReleaseRecord를 대신하지 않습니다.

실제 POS·공급자 쓰기, 모델 profile의 운영 승인·회전, 원격 청구 내역 대사, 호출 도중 프로세스 상실 후 실제 모델 usage 복구, 상시 worker·운영 경보·부하·운영 배포는 남아 있습니다. 로컬 PostgreSQL과 trace의 운영 접근·암호화·보존·삭제 정책도 별도로 인수해야 합니다. 기존 Windows Odoo filestore GC 권한 경고는 유지되며 이번 addon 검사 실패는 없었습니다.

이번 변경은 로컬 구현입니다. Git commit·push·외부 배포·문서 공유는 수행하지 않았습니다. 이전 verification 파일은 해당 시점의 기록으로 보존하고 현재 코드·실제 실행 근거는 I3 검증 정본을 사용합니다.
