# I6 게시 자산의 합성 환경 적용·실제 업무 확인·복귀

기준일: 2026년 11월 7일  
모듈: `agentic_smb 20.0.8.0.0` · 검증 정본: [verification-i6.json](verification-i6.json)  
이전 단계: [I5 실패 재현·자산 개선](07-feedback-improvement.md)  
설계 정본: [05 Factory와 출시](../../design/agentic-smb-os/05-factory-release.md), [07 제작·배치 계약](../../design/agentic-smb-os/07-builder-contract.md)  
독립 대조: [실제 출시·업무 결과 JSON](../../../.local/smb-os/i6/verified-55550146-4779-43a5-a47d-53da91949003.json)

## 1. 구현 결과와 대상

**검증한 불변 Agent 자산을 하나의 로컬 합성 환경에 적용하고, 실제 모델의 업무 결과를 확인한 뒤 이전 자산으로 복귀하는 경로를 연결했습니다.** 게시, 환경 적용, 업무 결과 확인을 서로 다른 기록으로 남깁니다.

대상은 `local-synthetic` 환경의 `smb_os_dev` DB, 합성 매장과 배치 한 개입니다. 기존 게시 자산 A에서 새 게시 자산 B로 전환합니다. B를 실제로 적용한 뒤에도 전환 전에 시작한 Goal은 A의 불변 snapshot과 thread를 유지합니다. 복귀는 과거 기록을 덮지 않고 A를 참조하는 새 snapshot과 적용 영수증을 만듭니다.

이번에 적용하는 것은 Agent 정의·고정 자료·모델 profile을 포함한 **게시 자산**입니다. Docker 이미지를 배포하거나 Odoo 실행 코드를 교체하는 작업이 아닙니다. 실제 모델은 기존 Windows 환경에서 실행하며, Docker는 분리한 Linux 회귀 검사에 사용합니다. 실제 매장·POS·결제·발주·회계·재고와 운영 경보 인수는 I7의 별도 범위입니다.

| 구분 | 이번에 구현한 경로 |
|---|---|
| 적용 후보 | 현재 자료·컴파일·정확한 실제 모델 평가를 확인한 불변 `published_asset` |
| 대상 위임 | 관리자·매장·회사·허용 기한과 정확한 배치 revision을 고정한 요청 |
| 출시 원장 | 고객 Odoo DB와 분리한 로컬 SQLite의 release·operation·사건 이력 |
| 대상 변경 | 전용 bearer·별도 역할, 현재 권한·기한·revision·epoch를 검사한 활성화 |
| 응답 불명 | 이미 저장한 같은 operation의 대상 영수증 조회. 자동 재전송 없음 |
| 수용 판단 | 현재 활성 자산·snapshot·revision과 실제 모델 업무·trace·금액 결과 대조 |
| 복귀 | 현재 권한·호환을 재검사한 새 operation·새 snapshot·복귀 후 업무 확인 |

## 2. 사용자가 확인하는 화면

1. 불변 게시 Agent 화면에서 `합성 환경 적용 요청`을 엽니다.
2. 허용한 합성 배치와 적용 목적을 선택합니다. 서버가 대상·후보·이전 구성·기한·허용 revision을 저장합니다.
3. `환경 적용·복귀` 화면에서 고정 후보와 적용·복귀 영수증을 확인합니다. 선택한 환경의 링크를 열면 현재 활성 자산과 snapshot을 확인할 수 있습니다.
4. 별도 출시 제어 프로그램이 적용 intent를 먼저 저장한 뒤 제한된 대상 API를 호출합니다. 일반 제품 Agent와 브라우저 세션에는 적용 executor 권한이 없습니다.
5. 적용 영수증을 확인하면 화면에서 `적용 후 확인 업무 만들기`로 해당 배치의 새 Goal을 만듭니다. 같은 버튼을 다시 눌러도 이미 만든 확인 Goal을 돌려줍니다.
6. 기존 SDK worker로 실제 모델 업무를 실행합니다. 출시 제어 프로그램은 현재 활성 구성과 실제 업무 근거가 모두 맞을 때만 `accepted`로 기록합니다.
7. 복귀는 별도 operation으로 실행합니다. 대상에서 이전 자산이 확인돼도 업무 결과를 확인하기 전에는 출시 원장의 `rolled_back`으로 표시하지 않습니다.
8. `복귀 후 확인 업무 만들기`로 복귀 snapshot에 고정한 새 Goal을 만들고, 실제 실행 결과를 대조합니다.

Odoo 화면의 상태는 해당 대상에서 확인한 결과입니다. 별도 SQLite 출시 원장의 상태와 구분합니다. 예를 들어 대상 영수증이 저장됐어도 제어 프로그램의 응답이 유실되면, 대상 화면은 적용 결과를 보여주고 출시 원장은 `dispatched` 또는 `unknown`일 수 있습니다. 두 기록은 같은 operation 참조로 대사합니다.

## 3. 별도 출시 원장과 Odoo 기록

정본 출시 기록은 [.local/smb-os/i6/release-control.sqlite](../../../.local/smb-os/i6/release-control.sqlite)에 둡니다. 고객 업무의 Goal·Operation·금액 예산으로 소프트웨어 적용 권한을 대신하지 않습니다.

| 저장소·객체 | 보존하는 내용 |
|---|---|
| SQLite `releases` | release/request 참조, 고정 manifest와 hash, revision·상태·사유 |
| SQLite `operations` | apply/rollback 의도, semantic 중복 방지, payload/hash, owner·epoch·기한, 대상 영수증·업무 검증 근거 |
| SQLite `events` | 후보 생성·위임·dispatch·불명·확인·업무 수용의 순서와 시각 |
| Odoo `smb.release.target.request` | 해당 매장에 허용한 대상·후보·이전 구성, 위임자·기한, 현재 대상 결과의 투영 |
| Odoo `smb.release.target.receipt` | 같은 operation의 불변 대상 영수증, 실제 snapshot·자산·revision·시각 |
| Odoo `smb.agent.deployment.snapshot` | 실제 실행 설정과 hash, release/request/operation·bundle 참조 |
| Odoo Goal·run·기존 업무 Operation | 각각의 업무 pin·현재 권한·모델 trace·인용·합성 효과·예산 |

SQLite는 별도 파일과 프로세스의 원장입니다. 다른 호스트나 별도 클라우드 보안 경계로 분리했다는 뜻은 아닙니다. Odoo와 SQLite 사이의 분산 트랜잭션을 전제하지 않습니다. 대상 commit 뒤 응답을 잃어도 대상 영수증을 다시 조회해 기록을 맞춥니다.

manifest는 후보의 자산·정의·컴파일·knowledge snapshot·profile, 대상 DB·매장·배치, 이전 snapshot·자산·설정, 허용 revision·위임 기한을 고정합니다. `artifact_hash`는 게시 자산이고 `candidate_bundle_hash`는 대상·후보·배치 조건을 함께 묶은 값입니다. 두 hash를 같은 뜻으로 사용하지 않습니다. 복귀 영수증은 원래 적용 요청의 bundle과 실제 복귀 구성의 `target_bundle_hash`를 각각 남깁니다.

## 4. 권한·동시성·중복 방지

대상 API는 `/smb/v1/release-target/requests/{request_ref}/{action}`입니다. 기존 JSON-RPC·오류·매장 권한 처리를 재사용하되 bearer scope는 `smb_release`, 역할은 별도 `release_executor`입니다. 일반 worker·업무 executor·점주의 일반 브라우저 세션으로 이 경로를 호출할 수 없습니다.

| 검사 지점 | 확인하는 조건 |
|---|---|
| 적용 요청 생성 | 현재 관리자·회사·매장, 합성 활성 배치, 서로 다른 게시 자산, 현재 컴파일·자료·정확 후보의 실제 평가 |
| 별도 프로그램 설정 | loopback URL·고정 SQLite 경로·`local-synthetic` 환경·허용 DB·매장·배치 |
| dispatch 직전 | 고정 manifest·bundle, 현재 대상 snapshot/revision, 위임 기한, 원장의 revision·owner·epoch |
| 대상 commit 직전 | 현재 위임자 권한·회사·매장·기한, 별도 executor, 배치 revision, 단조 증가 epoch와 정확한 후보 |
| 업무 수용 직전 | 대상이 여전히 같은 활성 snapshot·자산·hash·revision인지와 실제 업무 근거 |

로컬 설정의 허용 대상은 **신뢰하는 제어 프로그램의 설정 검사**입니다. bearer 키 자체에 원격 서버가 배치별 IAM 제한을 부여한 것은 아닙니다. 개발용 loopback·관리자 fixture와 파일 보관을 운영 배포의 비밀 관리로 해석하지 않습니다.

출시 원장은 SQLite `BEGIN IMMEDIATE` 안에서 현재 revision을 확인하고 intent를 저장합니다. 네트워크 호출 중에는 DB 트랜잭션을 잡고 있지 않습니다. `release + action`은 한 operation만 가질 수 있습니다. 같은 적용 요청은 기존 operation을 반환하며, 다른 payload·revision·대상으로 바꾸면 충돌로 막습니다. 적용은 epoch 1, 복귀는 epoch 2처럼 같은 release 안에서 증가합니다.

Odoo는 배치 변경과 Goal 시작이 같은 배치 행을 잠그도록 연결했습니다. 새 Goal이 시작되는 순간의 활성 snapshot을 고정하므로, 배치 교체 도중 자산과 snapshot이 서로 다른 Goal을 만들지 않습니다. 배치가 바뀌어도 기존 Goal의 thread·snapshot·업무 Operation을 덮지 않습니다.

릴리스로 관리하기 시작한 배치는 기존 `새 시험 snapshot` 버튼으로 우회 변경할 수 없습니다. 기존의 단순 합성 fixture 생성·시험 경로는 유지합니다.

## 5. 불명 결과와 실제 프로세스 복구

상태는 `candidate → authorized → deploying → verifying → accepted` 순서입니다. 권한 부족·응답 불명·검증 불일치는 `blocked`와 사유를 남깁니다. 복귀도 intent·대상 확인·업무 확인을 거친 뒤 `rolled_back`으로 전환합니다.

operation은 `prepared/dispatched/confirmed/rejected/unknown`을 구분합니다. `dispatched`는 호출을 시도할 권한과 intent가 저장됐다는 뜻이며, 실제 적용 성공 표시가 아닙니다. 명시적 대상 거절은 `rejected`, 응답을 확인하지 못하면 `unknown`으로 기록합니다.

이번 실제 복구 시험에서는 다음을 확인했습니다.

1. 제어 프로그램이 apply operation을 저장하고 대상 API를 호출했습니다.
2. Odoo가 자산 B의 snapshot과 불변 영수증을 commit했습니다.
3. `--crash-after-target`으로 제어 프로그램만 종료코드 **86**으로 종료했습니다. SQLite에는 `dispatched`가 남았고 아직 영수증은 없었습니다.
4. 새 프로세스의 `reconcile`은 **read와 read-receipt만 호출**했습니다. 같은 operation의 영수증을 받아 `confirmed/verifying`으로 대사했습니다.
5. 대상 snapshot 수는 최초 A와 적용 B의 **2개**로 유지됐습니다. 같은 body의 직접 HTTP 재전달도 정확히 같은 영수증을 돌려줬습니다.

영수증 조회 결과가 비어 있으면 `receipt_absent_no_resend`로 차단합니다. 빈 조회를 미적용의 확정 증거로 보거나 새 operation으로 재전송하지 않습니다. 위임이 만료·철회돼도 이미 발생한 효과의 영수증 조회는 유지하며, 새로운 적용은 막습니다. 복구를 위해 모델 업무를 다시 실행하지 않습니다.

## 6. 적용·진행 업무·복귀의 실제 근거

| 대상 | 참조·확인 내용 |
|---|---|
| 기존 게시 자산 A | `ceeb5c58-4499-4683-aa81-2f19e44e188b` · artifact `68944aad9c40c68c00eb9da3d21a1b9b450bbe0a034829a193d40957612aa362` |
| 새 게시 자산 B | `783cc88b-5a75-4204-b2b6-0fb66096c2dc` · artifact `e69ba9cc2afbae8d8be681af3fdc882d61b519c377d5d1fce906052a76d67495` |
| B 컴파일 | `278e6aae-0682-4cd2-9f96-24a221438ffc` |
| 합성 배치 | `b1503e2e-5340-400e-90ed-48cfb4c5a9ca` |
| GUI 적용 요청 | `cf5705ae-785a-42d0-889e-7b0e7dd7a258` |
| 별도 출시 원장 | `55550146-4779-43a5-a47d-53da91949003` |
| 적용 operation | `3e70a2c0-4919-47c2-8415-83d31555ec59` · epoch 1 |
| 적용 B snapshot | `f2513e02-e3c1-411a-adda-29cf0213322b` · revision 3 |
| 복귀 operation | `7d7db735-0f1c-44be-8c9b-55744841f7dc` · epoch 2 · A의 새 snapshot·revision 4 |
| 복귀 A snapshot | `dc394831-e2ea-43d5-bc74-2285ac8683cc` · 최초 A와 다른 새 기록 |

적용 전에 시작한 Goal `33fb559e-f832-4430-9d5a-7adac80ca3df`는 최초 snapshot `08c85f8f-6ca5-4363-89ff-e39a61a4627e`와 thread `2eb3d8ff-54e8-4a30-89de-7b2b7dc7af62`를 유지했습니다. 현재 배치가 B일 때도 이 Goal은 A의 자료·설정으로 실제 업무를 수행했습니다. 새 Goal이 B를 사용하는 것과 기존 Goal의 pin을 보존하는 것을 각각 확인했습니다.

| 실행 목적 | Goal | 실제 모델 run | 확인한 결과 |
|---|---|---|---|
| B 게시 전 정확 후보 평가 | `f83a6b2f-5a20-4fbc-a068-5466eacdc19c` | `495483f6-cedf-4a5f-83c9-5720c39c3655` | 호출 3회·trace 37건·계산액 477 microUSD |
| 적용 B의 실제 업무 | `b0e9d4b2-2be1-4acc-8ba4-7830206bba47` | `a9d50955-8974-4f2e-9e24-5db6d927eb18` | 호출 3회·trace 37건·계산액 472 microUSD |
| B 적용 중 기존 A 업무 | `33fb559e-f832-4430-9d5a-7adac80ca3df` | `91d5e570-988e-4815-8ff5-c500004d4e59` | 호출 3회·trace 37건·계산액 462 microUSD |
| A 복귀 후 실제 업무 | `3ea4afcd-335f-4712-b801-5f9f939f44ed` | `4e09c9c8-e84e-43a6-93c2-4a6dff27d58e` | 호출 3회·trace 37건·계산액 472 microUSD |

네 실행의 실제 모델 호출은 **12회**, SDK 수신 사건은 **148건**, 계산액 합계는 **0.001883 USD**입니다. 보고된 사용량으로 계산한 값이며 공급자 청구서를 확인한 금액은 아닙니다. 복귀 후 현재 대상과 실제 업무 결과까지 맞춘 뒤 별도 출시 원장은 **`rolled_back`, revision 8**로 수렴했습니다. 대상에서 이전 구성을 선택한 시점과 최종 업무 확인을 완료한 시점을 구분했습니다.

각 업무는 승인 자료의 `10,000` 원문 인용, 합성 금액 10,000원 효과 한 번, 예약 0원·확정 10,000원을 독립 대조했습니다. 서로 다른 네 Goal의 정상 효과를 같은 의도의 중복 실행으로 합치지 않습니다. 자산 복귀는 이 효과를 취소·환불하거나 원장을 되돌리지 않습니다.

복귀는 A의 당시 실행 설정·자료·자산을 새 이력으로 선택하되 현재 권한과 호환을 다시 확인합니다. 기존 Dev 초안·제작 patch·자료 교정 이력은 유지합니다. 진행 중 Goal과 이미 확인된 업무 효과도 유지합니다. dispatched/unknown 업무 효과가 남아 있으면 복귀 전에 같은 Operation의 대사를 요구합니다.

## 7. trace와 저장·화면의 대조 방법

기존 SDK `create_agent`·LangGraph·공식 PostgreSQL checkpointer를 재사용했습니다. 별도 모델 루프·새 parser·새 checkpoint 저장 엔진을 만들지 않았습니다. 설치본은 LangChain `1.4.9`, LangGraph `1.2.20`, `langchain-openai 1.7.4`, `langgraph-checkpoint-postgres 3.2.0`, OpenAI SDK `3.46.0`입니다.

실행 source hash는 worker 파일뿐 아니라 addon의 모델·컨트롤러도 합쳐 계산합니다. 게시 전 후보 평가는 `e0cf6d4119d46620841d83c717caf5fc22c8d57321ce2472a5867b77cc9bd9d1`에서 실행했습니다. 이후 적용 guard·표시 관련 수정을 마친 **최종 코드**의 hash는 `831b29645ebe6d7c08ddf209fff1734cb1f5b054c66abf430819b5981f76dbad`입니다. 실제 적용 B·기존 A의 pin·복귀 A를 확인한 세 실행은 모두 이 최종 코드와 일치합니다. 게시 전 평가와 최종 세 실행의 코드가 같다고 합치지 않습니다. 같은 B 자산의 최종 코드 업무 결과를 수용 전에 다시 확인했습니다.

공식 [Agent 가이드](https://docs.langchain.com/oss/python/langchain/agents), [영속 저장 가이드](https://docs.langchain.com/oss/python/langgraph/persistence), [LangChain trace 가이드](https://docs.langchain.com/langsmith/trace-with-langchain)를 설치본·기존 계약과 대조했습니다. 관측은 기존 허용 로컬 JSONL과 Odoo의 동기 수신 ack를 사용하며 자동 외부 trace 전송을 켜지 않았습니다.

실행 중 별도 DB 조회로 모델 호출·예약·검색·Operation·종료를 관찰했습니다. 종료 후 실제 모델 입력·읽기 도구와 결과·구조화 결정·정확 인용·사용량을 읽고 다음 기록을 대조합니다.

- 로컬 event key별 payload와 Odoo 수신 ack·payload
- Goal의 pinned snapshot·게시 자산·thread와 공식 checkpoint
- 모델 예산의 예약·정산, 실제 호출·보고 토큰과 계산 비용
- 업무 Operation·예약·확정 금액과 합성 SQLite 공급자의 단일 효과
- 별도 출시 원장·Odoo 대상 영수증·실제 활성 배치·확인 Goal
- 브라우저의 적용·복귀 상태·영수증·업무 링크와 새로고침 후 재조회

[verify_i6.py](../../../dev/smb_os/verify_i6.py)는 같은 출시 원장의 manifest·두 operation·대상 영수증·현재 배치와 snapshot, 보존한 Dev·기존 Goal, 네 실제 실행의 독립 대조 결과를 다시 읽습니다. 최종 세 실행의 source hash가 현재 코드와 같아야 하며 게시 전 평가는 별도 hash로 남깁니다. 모델을 다시 호출하거나 업무 효과를 새로 발생시키지 않고 [검증 JSON](../../../.local/smb-os/i6/verified-55550146-4779-43a5-a47d-53da91949003.json)에 결과를 저장했습니다.

출시 제어 사건과 제품 Agent의 판단 trace를 같은 것으로 세지 않습니다. 적용 버튼·API 응답·종료코드만으로 Agent의 업무 성공이나 출시 수용을 판정하지 않습니다. [적용 수용 화면](../../../.local/smb-os/i6/applied-accepted.png), [복귀 업무 확인 화면](../../../.local/smb-os/i6/rollback-verified.png), [현재 복귀 구성 화면](../../../.local/smb-os/i6/current-restored-target.png)을 보존했습니다. 최종 요청 화면은 `복귀 업무 확인`을 현재 상태로, 배치 화면은 복귀한 A의 새 snapshot을 표시했습니다.

[최종 요청 화면 조회](../../../.local/smb-os/i6/browser-final.json)와 [현재 대상 조회](../../../.local/smb-os/i6/browser-current-target.json)는 데스크톱 **1440×900**에서 외부 가로 넘침이 없음을 확인했습니다. 모바일·다른 배율·모든 화면 크기를 인수한 것은 아닙니다.

## 8. 회귀 검사와 환경 구분

| 검사 | 범위·판정 |
|---|---|
| Windows Odoo | 기존 160개와 I6 신규 19개를 합친 **179개** 통과 |
| Linux Docker Odoo | 최종 소스 고정 상태에서 **179개**, 실패·오류 0개·종료코드 0·전후 fingerprint 일치 |
| 신규 I6 검사 | 19개. 고정 요청·불변 기록·게시/실제 평가 요구, 권한·철회·만료·epoch·revision, 같은 영수증·snapshot, 복귀 pin, 우회 차단, 실제 겹친 DB 트랜잭션과 HTTP 5개 포함 |
| 독립 Python 검사 | 기존 10개와 외부 출시 제어 12개를 합친 **22개** 통과 |
| 외부 제어 검사 | 응답 유실·재시작·없는 영수증 무재전송·거절, 허용 대상·기한·manifest 손상·lease fence, 다른 snapshot 업무와 변경된 현재 대상의 수용 차단 |
| 화면·표시 | 실제 적용 후 읽기, 확인 업무 생성·재조회, 모델 결과와 현재 자산의 대조 |

Windows 검사 요약은 [.local/smb-os/test-20261106T233236328Z-37944-d190f5a4.summary.json](../../../.local/smb-os/test-20261106T233236328Z-37944-d190f5a4.summary.json)입니다. 이후 추가한 표시명 assertion은 별도 최신 검사 1개로 확인했고, 최종 Linux 검사는 해당 assertion을 포함한 전체를 실행했습니다. 서로 다른 검사 묶음이나 과거 단계의 통과 수를 더해 새 전체 검사 수로 표시하지 않습니다.

Docker 검사는 기존 `.local`·모델 키·Windows DB를 연결하지 않는 내부 네트워크·별도 PostgreSQL·읽기 전용 소스 구성입니다. 실행 전후 addon fingerprint가 다르면 테스트 자체가 통과해도 묶음 gate는 실패합니다. 개발 중 소스가 바뀐 실행은 이 조건으로 거절했고, 최종 후보는 소스를 고정한 별도 실행으로 통과했습니다. 이 거절은 제품 Agent의 판단 실패가 아니라 검증 대상이 바뀐 개발 검사 실패입니다.

최종 Linux [검사 요약](../../../.local/smb-os/i5/docker-output/20261106T233653Z-df21c23f.summary.json)의 fingerprint는 `ee378758067f546eadebfb1a898adf957b6d2f999de066050639e0f0de61a75e`, 로그 SHA-256은 `4098811d9474aafecd79670bc0a0d6082e5a3d05f69528866950c9bb8fffaefb`입니다. 이 fingerprint는 addon 코드·검사·XML 등을 묶은 Docker 검사 기준이며 SDK 실행 source hash와 범위가 다릅니다. framework 결과의 179개와 module 통계의 215개도 의미가 다르므로 합산하지 않습니다.

## 9. 재조회·검사 명령과 코드

모든 명령은 저장소 루트에서 실행합니다. 비밀 키는 채팅·문서·trace에 기록하지 않고 무시된 로컬 `release-config.json`에 보관합니다. 설정은 `url`, `ledger`, `release_executor_key`, `environment`, `allowed_database`, `allowed_store_ref`, `allowed_deployment_ref`를 받으며 고정된 로컬 허용 대상만 사용합니다.

```powershell
# 이미 저장한 적용·복귀 원장을 조회합니다. 모델·배치를 다시 실행하지 않습니다.
.\.venv-smb-agent\Scripts\python.exe -X utf8 dev/smb_os/release_control.py inspect --release 55550146-4779-43a5-a47d-53da91949003

# 미확인 결과가 있으면 기존 operation의 대상 영수증만 조회합니다.
.\.venv-smb-agent\Scripts\python.exe -X utf8 dev/smb_os/release_control.py reconcile --release 55550146-4779-43a5-a47d-53da91949003

# 별도 제어 프로그램의 고정 경계 검사를 실행합니다. 실제 HTTP·모델 효과가 없습니다.
.\.venv-smb-agent\Scripts\python.exe -X utf8 -m unittest discover -s dev/smb_os -p test_release_control.py -v

# 실제 실행의 저장 결과를 독립 대조합니다. 모델·업무는 재실행하지 않습니다.
.\.venv-smb-agent\Scripts\python.exe -X utf8 dev/smb_os/verify_i6.py --release 55550146-4779-43a5-a47d-53da91949003

# 고정한 현재 소스의 분리 Linux 모듈 검사를 실행합니다.
.\dev\smb_os\Test-Docker.ps1
```

새 위임을 저장한 경우에만 `register --request {request_ref}`로 출시 후보를 등록합니다. `execute --release {release_ref} --action apply|rollback`은 intent를 먼저 저장한 뒤 허용한 대상에 적용합니다. `verify --release {release_ref} --action apply|rollback --goal {goal_ref}`는 이미 실행한 확인 업무의 결과를 대조하며 모델이나 업무 효과를 새로 실행하지 않습니다. `--crash-after-target`은 격리 시험의 실제 종료 재현 옵션이며 일반 실행에 붙이지 않습니다.

| 코드 | 책임 |
|---|---|
| [release_control.py](../../../dev/smb_os/release_control.py) | 별도 SQLite 출시 정본·기한/대상 검사·intent·대사·업무 수용 |
| [test_release_control.py](../../../dev/smb_os/test_release_control.py) | 실제 외부 효과 없는 제어 경계 회귀 |
| [verify_i6.py](../../../dev/smb_os/verify_i6.py) | 별도 원장·Odoo·현재 적용·네 실제 업무 대조 |
| [release_target.py 모델](../../../custom_addons/agentic_smb/models/release_target.py) | Odoo 대상 요청·현재 권한·원자 적용·불변 영수증·확인 업무 |
| [release_target.py API](../../../custom_addons/agentic_smb/controllers/release_target.py) | 별도 scope/역할·엄격 입력과 같은 대상의 적용/조회/검증 |
| [control_deployment.py](../../../custom_addons/agentic_smb/models/control_deployment.py) | 적용 snapshot과 활성 포인터·revision의 원자 저장 |
| [control_goal.py](../../../custom_addons/agentic_smb/models/control_goal.py) | 배치 행 잠금 뒤 새 Goal의 정확한 실행 pin |

## 10. 남은 범위와 I7 경계

이번 수용 범위는 하나의 로컬 합성 대상과 게시 자산 전환·복귀입니다. 다중 고객·환경의 부분 적용, 출시 제어의 별도 호스트·서비스 인증·운영 백업, 자동 배포 스케줄, 코드 artifact 배포·DB 이행은 검증하지 않았습니다.

Factory 데몬·저장소를 활성화하거나 코드 PR·병합·자동 배포를 수행하지 않았습니다. 실제 POS·결제·발주·회계·재고·기존 오염 자료의 원장 정정·외부 취소/보상도 수행하지 않았습니다. 이번 자산 복귀가 그 업무 효과까지 되돌린다고 표시하지 않습니다.

I7에서는 허용된 실제 공급자·매장·환경을 정하고 원천→Odoo→Agent→실제 외부 결과→화면을 대조해야 합니다. 지속 모니터링의 담당·조회 경로·경보 조건·실제 수신·복구, 운영 비밀과 백업·복원까지 인수한 뒤에만 운영 중이라고 보고합니다.
