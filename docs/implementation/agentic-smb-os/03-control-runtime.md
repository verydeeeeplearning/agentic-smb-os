# I2 실행 제어·불변 배치·복구 구현 기록

기준일: 2026년 11월 6일  
모듈: `agentic_smb 20.0.3.0.0` · 기반: Odoo Community 20.0  
설계: [02 데이터·API](../../design/agentic-smb-os/02-data-api.md), [03 Agent 실행엔진](../../design/agentic-smb-os/03-agent-runtime.md)  
검증 정본: [I2 검증 결과·코드 hash](verification-i2.json)

## 1. 구현 결과와 적용 범위

**I2의 합성 실행 경로를 구현하고 실제 PostgreSQL·HTTP·worker 프로세스·Odoo 화면으로 확인했습니다.** 불변 배치 snapshot에 연결한 Goal에서 위임과 예산을 검사하고, lease를 획득한 worker가 Operation을 준비·인가합니다. 별도 executor 역할이 합성 공급자 효과를 실행하고 서명된 결과를 대사합니다. 불명확한 결과는 `unknown`으로 남기며 금액 예약을 유지합니다.

I0·I1 회귀 63개와 I2 신규 28개를 합친 **Odoo 검사 91개가 실패·오류 없이 통과**했습니다. 별도 합성 공급자 검사 1개도 통과했습니다. 정상 실행과 세 지점의 실제 worker 강제 종료·재시작을 확인했으며, 각 사례의 공급자 효과·Operation·예약·확정 증거가 각각 하나로 수렴했습니다.

이번 배치는 `builtin_test_fixture`로 봉인한 시험용 자산입니다. 도구는 `synthetic.spend`, 대상은 `synthetic-supplier`, 통화는 KRW로 고정합니다. 일반 제작기의 게시·운영 ReleaseRecord·임의 도구 활성화는 구현하지 않았습니다. 시험 Goal 생성 화면이 실제 운영 출시 인가를 대신하지 않습니다.

worker는 정해진 절차를 실행하는 결정론 프로그램입니다. LangChain·LangGraph 설치, 모델 판단, SDK checkpoint와 실제 모델 trace는 I3의 검증 대상입니다. 이번 제어 사건 기록을 제품 Agent의 판단 trace로 계산하지 않습니다. 실제 POS·발주·결제·회계 전표·재고 이동·외부 배포도 수행하지 않았습니다.

## 2. 사용자 흐름

1. Odoo의 **Agentic SMB OS → 시험 Goal 만들기**에서 배정 매장, 금액, 합성 예산, 기한과 업무 번호를 입력합니다.
2. 서버가 시험용 불변 자산·배치 snapshot·위임·예산·Goal을 함께 생성합니다. 기존 배치·위임을 선택하면 같은 예산을 공유하는 추가 Goal을 만듭니다.
3. **합성 Goal** 화면에서 상태, 금액, 기한, 고정 snapshot, 현재 위임, 예산, 지속 실행 참조와 Operation을 봅니다. 이번 단계의 worker 실행은 로컬 검증 명령으로 시작합니다.
4. 실행 결과를 새로고침해 확인합니다. 예산 링크에서 예약 유지액·실제 확정액·초과액을 조회할 수 있습니다.
5. 관리자는 기한 수정·새 실행 중지·위임 철회를 할 수 있습니다. 이미 인가한 요청의 결과 확인은 이어집니다.
6. **시험 배치 → 새 시험 snapshot**은 새 불변 설정을 활성화합니다. 시작한 Goal은 원래 snapshot과 실행 참조를 유지합니다. **신규 Goal 중지**는 해당 배치로 새 Goal을 시작하는 것을 막습니다.

실제 브라우저에서 만든 Goal `45583a86-5d42-40d3-9d1c-ec4414d7c058`을 실행했습니다. 화면·독립 세션 GET·DB·합성 공급자 기록에서 Operation 하나와 확정액 `10000`, 예약액 `0`을 확인했습니다. snapshot은 `9dc37c7a-228a-466d-be6b-cb668cd1eefe`, 지속 실행 참조는 `f921a3f1-6d92-4383-be7e-e94a848a53d4`로 유지됐습니다.

1440×900과 390×844에서 결과 화면을 확인했습니다. 좁은 화면의 Operation 표는 Odoo의 표 스크롤을 사용합니다. 확인한 좁은 화면의 문서 폭은 390px였으며, 이번 조회의 브라우저 오류는 0개였습니다. 모든 기기·확대 비율의 사용성을 인수한 결과는 아닙니다.

## 3. 저장 모델과 불변 경계

| 모델 | 저장하는 사실 | 변경 규칙 |
|---|---|---|
| `smb.agent.version` | 봉인한 시험 정의·자산 hash·게시 종류 | 생성 후 수정·삭제를 차단합니다. |
| `smb.agent.deployment` | 활성 snapshot을 가리키는 배치와 revision | 관리 서비스만 활성 설정과 상태를 바꿉니다. |
| `smb.agent.deployment.snapshot` | 정규화한 설정·자산 hash·매장·활성화 revision·bundle hash | 새 활성화마다 행을 만들며 기존 행을 덮어쓰지 않습니다. |
| `smb.goal` | 목표·수용 기준·기한·금액·snapshot·위임·예산·thread·revision·lease | 서비스가 상태를 바꾸며, 이번 수정 화면은 기한만 지원합니다. |
| `smb.delegation` | 위임자·허용 도구·대상·한도·유효 기간·철회 | 현재 상태와 위임자 권한을 새 실행 경계에서 확인합니다. |
| `smb.budget.account` | 한도·예약 유지액·확정액·초과액·revision | 잠금 안에서 예약과 정산을 원자 처리합니다. |
| `smb.operation` | 업무 의미키·고정 payload/hash·인가·전송 참조·효과 상태 | 같은 업무를 새 lease나 revision마다 새로 만들지 않습니다. |
| `smb.operation.reservation` | Operation의 금액 예약과 정산 | 준비 시 `held`, 확정 시 `committed`, 확실한 거절·준비 취소 시 `released`입니다. |
| `smb.operation.evidence` | 검증한 공급자 사실과 증거 hash | 추가 저장만 허용하며 같은 증거는 중복 저장하지 않습니다. |
| `smb.control.request` | 사용자·행동·키 hash·요청 hash와 안전한 응답 | 같은 키의 다른 요청을 거절합니다. lease·dispatch 비밀은 저장하지 않습니다. |
| `smb.control.event` | 요청·사용자·Goal·Operation·thread·snapshot·세대·상태 전이 | DB 트랜잭션과 함께 추가하며 기존 기록을 바꾸지 않습니다. |

모든 제어 모델에는 회사·배정 매장 제한을 적용합니다. 화면의 readonly와 별개로 모델의 일반 `create/write/unlink`를 막고, 검사한 서비스 경로에서만 저장합니다. 비밀을 제외한 결과를 화면과 API에서 다시 조회할 수 있습니다.

Goal은 매장·업무 번호의 고유 제약으로 중복 생성을 막습니다. Operation의 의미키는 서버가 매장·도구·대상·업무 번호로 계산합니다. Goal revision, lease epoch와 배치의 새 head가 이 키를 바꾸지 않습니다. 동일 업무의 요청 내용이 바뀌면 충돌로 거절합니다.

## 4. 위임·lease·권한

새 실행을 인가하기 전에 다음 조건을 함께 확인합니다.

- 현재 호출자의 회사·매장 접근과 역할
- Goal의 실행 가능 상태·현재 revision·기한·추가 확인 필요 여부
- lease 소유자·세대·서명 토큰·서버 시각 기준 만료
- 위임의 현재 상태·기간·도구·대상·금액 한도
- 위임자의 활성 상태·현재 매장 배정·회사 접근·관리자 역할
- Goal이 고정한 snapshot의 hash와 도구 설정
- 현재 예산과 이미 잡힌 예약

lease epoch는 PostgreSQL `bigint`로 저장합니다. JSON 정수의 정확성을 위해 `2^53−1`에서 새 획득을 중지하고 순환시키지 않습니다. TTL은 1~120초로 제한하며 갱신은 Goal의 업무 revision을 올리지 않습니다. 만료·재획득 후 오래된 worker의 준비·인가는 거절합니다. 같은 claim 키의 재전달은 세대를 추가로 올리지 않습니다.

**인가 트랜잭션의 확정이 새 실행 허용 시점입니다.** 그 전에 위임을 철회하면 새 전송 인가가 거절됩니다. 인가 후에는 외부 효과가 이미 생겼을 수 있으므로 철회·Goal 중지·lease 교체만으로 예약을 풀거나 결과 수신을 막지 않습니다. executor는 원래 Operation·dispatch·payload에 묶인 서명 증거를 제출합니다.

worker와 executor는 다른 Odoo 사용자·역할·API 키를 사용합니다. 키 범위는 `smb_control`로 제한했고 범용 `/json/2` 호출과 브라우저 세션 대체를 차단했습니다. body의 tenant·사용자·DB 선택은 허용하지 않습니다. 시험 CLI 설정 파일에는 두 역할의 키와 합성 서명 키를 함께 보관하므로, 운영 수준의 OS·프로세스 비밀 격리를 구현했다고 보지는 않습니다.

## 5. 트랜잭션·예산·중복 처리

잠금 순서는 Goal → 위임 → 예산 → Operation입니다. 준비 시 Operation·예약·예산 증가·제어 사건·멱등 응답을 한 트랜잭션으로 저장합니다. DB 동시성 충돌은 Odoo의 전체 요청 재시도 계약을 사용합니다. 잠금이나 재시도되는 Odoo 요청 안에서 공급자 호출을 실행하지 않습니다.

금액은 KRW 정수 문자열로 받으며 소수·음수·잘못된 형식·정수 범위 초과를 거절합니다. Python 정수로 계산해 부동소수점 반올림을 피합니다. 새 예약 조건은 다음과 같습니다.

```text
현재 확정액 + 현재 예약 유지액 + 이번 요청액 <= 현재 한도
```

예를 들어 50,000원 예산에 30,000원을 예약하면 다른 Goal의 30,000원 요청은 거절됩니다. `unknown`의 30,000원도 예약 유지액에 포함합니다. 확실히 거절됐다는 증거가 있어야 예약을 해제합니다.

실제 공급자 증거의 확정액이 예약보다 커도 금액을 한도에 맞춰 줄이지 않습니다. 확인한 실제 금액·초과액을 저장하고 Goal을 `waiting/manual_review`로 둡니다. 이미 확정한 결과와 상충하는 유효 증거는 추가 보존하고 성공 표시를 거둡니다. 이때 기존 확정액을 두 번 더하지 않으며, 상충 증거를 자동으로 정정 전표나 새 지출로 해석하지 않습니다.

## 6. Operation과 unknown 대사

```mermaid
stateDiagram-v2
    [*] --> prepared: 예약·고정 payload 저장
    prepared --> dispatched: 현재 권한·lease로 인가
    prepared --> aborted: 인가 전 중지·예약 해제
    dispatched --> unknown: 응답 불명·복구 필요
    dispatched --> confirmed: 검증한 효과 증거
    dispatched --> rejected: 확실한 거절 증거
    unknown --> confirmed: 같은 요청의 효과 확인
    unknown --> rejected: 같은 요청의 거절 확인
```

`dispatched`는 인가를 저장했다는 뜻입니다. 실제 네트워크 전송이나 공급자 효과가 확인됐다는 뜻으로 쓰지 않습니다. executor ticket도 인가된 payload를 가져왔다는 기록이며 효과 증거와 구분합니다.

복구는 기존 Operation으로 공급자를 먼저 조회합니다. 결과가 있으면 서명 증거를 수신해 같은 예약을 정산합니다. 결과가 없다는 응답만으로 실패·미전송·예약 해제를 확정하지 않습니다. 이번 고정 합성 adapter는 같은 Operation·dispatch·payload의 재요청을 멱등 처리하므로, 허용된 경우에만 원래 식별자로 재요청합니다. 중지한 Goal에서 조회 결과가 없으면 `unknown`을 유지합니다.

SQLite 합성 공급자는 Odoo DB 밖에 효과를 영속 저장합니다. Operation 키의 고유 제약과 트랜잭션으로 효과를 한 번만 만들고 동일 요청에는 원래 증거를 돌려줍니다. 같은 키의 변경 payload는 거절합니다. 이 보장은 해당 합성 adapter에서 검증했으며 실제 공급자의 중복 처리·상태 조회 보장으로 일반화하지 않습니다.

확정된 증거는 HMAC, Operation 참조, dispatch 참조, payload hash, 결과, 금액과 공급자 요청 번호를 검사합니다. 동일 증거 재수신은 재정산하지 않습니다. Goal이 중지됐더라도 실제 효과가 확인되면 예산 사실은 저장하고 Goal의 중지 상태는 유지합니다.

## 7. 현재 API

서비스 요청은 JSON-RPC envelope, `Authorization: Bearer ...`, `Idempotency-Key`를 사용합니다. 인증·전송 오류와 업무 오류를 구분하며, 업무 오류는 응답 `error.code/status`로 확인합니다. 성공 응답에는 서버가 만든 `request_id`와 합성 실행 경계를 포함합니다.

| 경로 | 역할 | 행동 |
|---|---|---|
| `POST /smb/v1/runtime/goals/{ref}/{action}` | worker | `read`, `events`, `claim`, `renew`, `prepare`, `dispatch` |
| `POST /smb/v1/executor/operations/{ref}/{action}` | executor | `ticket`, `unknown`, `evidence` |
| `GET /smb/v1/goals/{ref}` | 로그인한 배정 사용자 | 현재 권한으로 안전한 Goal·예산·Operation 결과 조회 |
| Odoo 시험 Goal wizard | 관리자 | 정상 생성 서비스로 배치·위임·예산·Goal 생성 |
| Odoo 공개 action | 관리자 | Goal 기한 수정·중지, 위임 철회, 새 시험 snapshot·신규 Goal 중지 |

`dispatch`는 worker에 공급자 비밀이나 dispatch capability를 주지 않습니다. executor ticket만 인가된 고정 요청을 반환합니다. 요청 기록·제어 사건·화면 결과에는 lease token과 dispatch token의 평문을 남기지 않습니다.

## 8. 실제 검증 결과

### 8.1 Odoo DB·HTTP 검사

| 묶음 | 검사 수 | 확인한 내용 |
|---|---:|---|
| 기존 I0·I1 | 63 | 기존 매장·진단·합성 POS·정합성·권한·HTTP 회귀 |
| I2 모델·Form | 21 | 정상 생성·고정 snapshot·revision·lease·금액 예약·철회·중지·늦은 증거·초과·상충 증거·권한·롤백 |
| I2 HTTP | 6 | 실제 bearer 흐름, 역할 분리·매장 제한·신원 주입 거절·쿠키 대체 차단·범용 API 차단·멱등 충돌 |
| I2 실제 동시 DB | 1 | 두 개의 겹치는 RR 트랜잭션이 같은 Operation으로 수렴하고 공유 예산 초과를 거절 |
| **합계** | **91** | 실패 0 · 오류 0 · 프로세스 종료 0 |

동시 DB 검사는 두 독립 cursor로 이미 시작한 snapshot을 겹칩니다. 먼저 커밋한 결과와 충돌한 두 번째 요청이 실제 serialization 재시도 후 같은 Operation을 얻는지 확인합니다. 다른 Goal의 공유 예산 경합에서는 재시도 후 `budget_exhausted`가 발생하는지 확인합니다. 동시성을 메모리 대역이나 단순 반복 호출만으로 대체하지 않았습니다.

추가로 별도 공급자 검사 1개에서 동일 요청의 원래 증거 반환, 변경 payload 충돌, 미존재 조회와 파일 연결 종료를 확인했습니다. 이 수는 Odoo 91개에 합산하지 않습니다. 실행 통계의 setup/teardown 포함 수치도 검사 수에 합산하지 않습니다.

### 8.2 실제 worker 강제 종료·재시작

worker는 지정 지점에서 `os._exit(86)`으로 종료합니다. 프로세스를 새로 시작하고 독립 DB 연결로 커밋된 중간·최종 상태를 읽었습니다. 임시 메모리에 남은 값을 이어 쓰지 않았습니다.

| 사례 | 종료 시 Odoo·공급자 상태 | 새 프로세스의 복구 | 최종 결과 |
|---|---|---|---|
| 정상 | 바로 확정 | 완료 Goal 재실행은 조회로 끝납니다. | 효과 1 · 증거 1 · 확정 10,000원 |
| 준비 직후 | `prepared`, 예약 10,000원, 공급자 효과 0 | 실제 TTL 만료 후 epoch 1→2, 같은 Operation·예약 재사용 | 효과 1 · 증거 1 · 예약 0 |
| 인가 직후 | `dispatched`, 예약 10,000원, 공급자 효과 0 | `unknown` 기록·공급자 조회 후 원래 요청의 멱등 재전달 | 효과 1 · 증거 1 · 예약 0 |
| 공급자 기록 직후 | Odoo 증거 0, 공급자 효과 1, 예약 10,000원 | 기존 공급자 결과 조회·증거 수신, 공급자 재실행 없음 | 효과 1 · 증거 1 · 예약 0 |

세 강제 종료 프로세스의 종료코드는 86, 새 프로세스는 0이었습니다. 정상·복구 완료 후 다시 실행해도 DB 결과와 공급자 시도 횟수는 바뀌지 않았습니다. snapshot·thread·Operation 참조도 유지됐습니다. 상세 PID, run 참조, request ID, 사건 순서와 DB·공급자 결과는 검증 JSON과 로컬 원본에 남겼습니다.

### 8.3 실행 근거 대조와 발견한 결함

각 실제 실행의 worker 시작→API 요청→준비→인가→공급자 효과→증거 수신→완료 기록을 읽었습니다. API의 서버 request ID를 DB 제어 사건과 연결하고 snapshot·thread·payload hash·공급자 receipt·예산을 대조했습니다. 특히 공급자 기록 후 종료한 사례는 재시작 시 `lookup_existing → unknown → evidence`로 끝났으며 새 효과 실행이 없었습니다.

검증 중 위임자 배정 철회가 캐시된 접근 검사만으로 차단되지 않는 사례를 발견해 현재 배정·회사·역할 검사를 보강했습니다. lease 획득 뒤 worker의 매장 배정을 없앤 경우도 회귀 검사에 넣었습니다. 또한 상충하는 유효 증거가 들어오면 성공을 유지하던 표시를 확인 대기로 바꿨습니다. 합성 공급자의 SQLite 연결이 Windows에서 닫히지 않던 문제는 명시적으로 닫도록 고쳤고 같은 검사를 통과했습니다.

이 기록은 실제 수신한 **제어 경로의 근거**입니다. 모델 입력·모델 판단·도구 선택·토큰 사용량이 없는 실행이므로 실제 모델 Agent trace 검증으로 보고하지 않습니다. 외부 자동 추적·운영 경보·상시 worker는 켜지 않았습니다. 제어 사건의 `delivery_status=pending`도 외부 관측 수신 완료를 뜻하지 않습니다.

## 9. 재현 방법과 증거 위치

저장소 루트의 PowerShell에서 실행합니다. 기존 격리 개발 환경을 사용하며 실제 고객 DB와 외부 API를 대상으로 바꾸지 않습니다.

```powershell
# Odoo 테스트 DB의 전체 addon 검사
& .\dev\smb_os\Start-Local.ps1 -Mode test -HttpPort 8071

# 별도 터미널에서 로컬 개발 서버
& .\dev\smb_os\Start-Local.ps1 -Mode serve -HttpPort 8069

# 로컬 공급자 계약 검사와 정상·세 강제 종료/복구 사례
& .\.venv-smb\Scripts\python.exe -X utf8 dev/smb_os/test_i2_provider.py
& .\.venv-smb\Scripts\python.exe -X utf8 dev/smb_os/verify_i2.py
```

`verify_i2.py`는 격리 PostgreSQL의 실제 데이터 경로를 먼저 확인하고 새 합성 Goal을 생성합니다. 이미 완료한 실제 업무를 재실행하지 않습니다. `.local/smb-os/i2/worker-config.json`의 시험 키는 1일 유효이며 화면·검증 문서에 내보내지 않습니다. 만료 후에는 새 로컬 서비스 키를 발급해 설정을 갱신해야 합니다.

| 증거 | 위치 |
|---|---|
| 코드·환경·검사·사례별 요약 | [verification-i2.json](verification-i2.json) |
| 실제 subprocess·제어 사건·중간/최종 상태 원본 | `.local/smb-os/i2/process-verification.json` 및 사례별 `.jsonl` |
| 화면 Goal의 독립 GET 결과 | `.local/smb-os/i2/browser-summary.json` |
| 화면 캡처 | `.local/smb-os/i2/goal-desktop.png`, `goal-mobile.png` |
| 최종 Odoo 검사 로그 | `.local/smb-os/test-20261106T132149539Z-33184-5c0d992f.log`와 같은 이름의 `.summary.json` |

비밀이 없는 요약과 hash는 검증 문서에 남기고 로컬 DB·키·상세 실행 파일은 Git 제외 경로에 둡니다. 기존 I0·I1 verification 파일은 해당 시점의 기록으로 보존합니다. 이번 작업은 로컬 구현이며 Git commit·push·외부 공유·운영 배포를 수행하지 않았습니다.

## 10. 남은 범위와 다음 단계

다음 I3는 설치한 SDK·모델 profile·허용 도구와 실제 trace를 확인하면서 작은 업무의 입력→판단→도구→저장→사용자 결과를 연결하는 단계입니다. I2의 thread 참조를 SDK checkpoint 자체로 해석하지 않으며 별도 모델 루프나 checkpoint 엔진을 이번에 만들지 않았습니다.

운영 적용 전에는 실제 공급자의 멱등키·결과 조회·서명 계약, 운영 비밀 격리, 일반 AgentVersion 게시·ReleaseRecord, 지속 대사 스케줄·경보 수신과 운영 복구를 구현·검증해야 합니다. 상충 증거의 실제 업무 정정과 고객별 운영 정책도 이번 합성 대사의 완료 범위에 포함하지 않습니다.

격리 Windows 환경의 기존 Odoo filestore GC에서 파일 이동 권한 경고가 남습니다. 이번 addon의 검사 실패는 없지만 Linux 운영 환경·파일 정리·다중 프로세스 부하·실제 배포 마이그레이션은 인수하지 않았습니다.
