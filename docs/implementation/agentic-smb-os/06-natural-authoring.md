# I4a 자연어 제작 보조·변경 검증·초안 적용·되돌림

기준일: 2026년 11월 7일  
모듈: `agentic_smb 20.0.6.0.0`  
이전 단계: [I4 자료·제작·게시](05-knowledge-builder.md) · 검증 정본: [verification-i4a.json](verification-i4a.json)

## 1. 구현 결과와 범위

**자연어 요청으로 선택한 Agent 단계의 변경안을 만들고, 전후 비교·정적 검증·새 초안 적용·되돌림까지 연결했습니다.** 실제 모델이 읽은 정의·권한 범위·도구 결과와 제안 연산을 저장값·화면과 대조했습니다. 적용한 정의로 만든 제품 Agent도 실제 모델로 실행했습니다.

이번 범위는 기존 I4 Agent의 `agent.instruction`, `knowledge.query`, `knowledge.top_k` 변경입니다. 제작자는 수정할 단계 ID와 적용 방식을 먼저 정합니다. 모델은 그 범위를 넓히거나 노드·연결·자료 binding·도구·모델·권한·게시 정책을 바꿀 수 없습니다.

| 기능 | 구현한 결과 | 별도로 남은 범위 |
|---|---|---|
| 자연어 제안 | 현재 초안과 허용 범위를 실제 도구로 읽고 제한된 JSON Patch 반환 | 빈 흐름 생성, 노드 추가·삭제, 연결·분기·반복 생성 |
| 변경 검증 | node/field별 전후 비교, 현재 자료·범위·기존 컴파일러 검사 | 일반 의미 평가기·자동 회귀시험 계획 |
| 초안 적용 | 제안만 또는 범위 안 자동 적용, CAS·새 불변 revision·출처 | 자동 게시·운영 적용 |
| 되돌림 | 적용 직후 정의를 새 revision으로 복원, 후속 수정 충돌 차단 | 다른 수정과 섞인 역변경 자동 병합 |
| 취소·재접속 | 새 호출·적용 차단, 늦은 결과 보존·사용량 정산, 같은 요청 조회 | provider 호출의 즉시 중단 보장, 상시 worker·실시간 대화 UI |

기존 LangChain `create_agent`, LangGraph, 공식 PostgreSQL checkpointer와 Odoo 제작 서비스를 재사용했습니다. 제작 실행은 제품 업무 Goal·Operation과 별도입니다. 별도 코딩 harness·Factory 실행기·셸·임의 SQL 도구를 만들지 않았습니다.

## 2. 화면에서 사용하는 순서

1. `Agent 제작 → Agent 정의`에서 기존 정의를 열고 `자연어로 변경 요청`을 누릅니다.
2. 수정할 단계 ID, 변경할 내용과 적용 방식을 저장합니다. 허용 단계는 기존 Agent 판단·지식 검색 단계 중 최대 3개입니다.
3. `제안만`은 제안·정적 검증 결과를 남기고 초안을 바꾸지 않습니다. `범위 안 자동 적용`은 사전 범위·현재 권한·자료·검사·초안 버전이 모두 맞을 때 새 초안을 저장합니다.
4. 별도 시험 worker가 요청을 실행합니다. 현재 버튼은 요청을 저장하며 상시 worker를 시작하지 않습니다. 목록과 요청 참조로 같은 요청을 다시 찾을 수 있습니다.
5. 요청 화면의 제안을 열면 단계·필드별 변경 전후 값과 정적 검사 결과를 볼 수 있습니다. 제안만 방식에서는 `검증한 초안 적용`을 누릅니다.
6. 다른 수정이 먼저 저장되면 `초안 충돌`을 표시합니다. 기존 제안을 보존하고 현재 정의에서 새 요청을 만들도록 안내합니다.
7. 적용한 제안에서 `이 변경 되돌리기`를 누르면 이전 정의를 새 revision으로 저장합니다. 적용 후 다른 수정이 있으면 단순 되돌림을 거절합니다.
8. 요청 화면의 `새 작업·적용 취소`는 새 호출과 적용을 막습니다. 취소 접수와 worker 종료 확인 시각을 따로 표시합니다. 이미 적용한 초안은 취소만으로 되돌리지 않습니다.

요청의 `제안 완료`, 제안의 `정적 검증 통과`·`초안 적용`·`되돌림 완료`, 기존 I4의 게시를 구분합니다. 실행 근거에 남은 결과는 **worker 종료 당시 결과**입니다. 이후 사용자가 적용·되돌림을 수행하면 제안의 현재 상태와 적용/되돌림 revision을 확인합니다.

## 3. 저장 모델과 불변 연결

| 모델 | 주요 내용 |
|---|---|
| `smb.authoring.request` | 대상 정의·제작자, 요청문·허용 단계·방식, 불변 base revision, thread·기한·고정 profile, 실행·취소·종료 |
| `smb.workflow.patch` | 원래 제안 연산·설명, 후보 hash·정의·전후 비교·검증, 적용·되돌림 revision |
| `smb.authoring.call` | 호출 전 예약, provider 응답 ID·토큰·계산 비용, held/settled/unknown·초과 |
| 기존 `smb.agent.draft.revision` | 새 `origin`, `authoring_patch_id`, 기존 parent·definition·hash |
| 기존 `smb.control.event` | 제작 요청 FK, request·thread·base·run·SDK 부모 실행 참조와 수신 사건 |

제작 요청 하나가 실행·재접속의 단위입니다. 별도 대화 세션 엔터티를 추가하지 않았습니다. 여러 턴의 제작 대화나 자동으로 범위를 넓히는 대화 기억은 아직 없습니다. 새 요청은 새 base를 봉인하고, 재접속은 기존 요청과 체크포인트를 조회합니다.

원래 제안과 설명은 변경하지 않습니다. 검증 상태·현재 처리 안내와 적용/되돌림 영수증을 별도로 갱신합니다. 적용 결과는 기존 `_save`를 통해 새 DraftRevision으로 생성합니다. `origin=authoring` 또는 `authoring_revert`와 patch 참조를 저장합니다. 원문 정의·이전 revision·게시 자산을 덮어쓰지 않습니다.

회사·매장 전역 규칙과 현재 배정 검사를 적용합니다. 요청 생성·명시적 적용·되돌림·취소에는 제작자 본인의 관리자 권한이 필요합니다. 같은 매장의 다른 제작자는 정의를 수동 편집할 수 있지만 다른 사람의 제작 요청을 적용하는 권한을 자동으로 얻지 않습니다. 이력 읽기는 기존 매장 단위 공개 범위를 따릅니다.

worker는 현재 허용된 매장에서 실행을 맡고 해당 요청의 실행 소유자로 고정됩니다. 자동 적용에서는 요청을 만든 제작자의 **현재** 관리자·회사·매장 권한도 다시 확인합니다. 서비스는 그 제작자 문맥으로 기존 저장 경로를 사용하며, 운영 위임이나 발주·결제 권한을 발급하지 않습니다.

개발 검증은 기존 I2/I3의 같은 매장에 제한된 시험 worker 신원을 재사용했습니다. 모델에 제공하는 제작 도구는 두 조회 도구로 제한합니다. 운영용 제작 worker의 별도 계정·키·호스트 격리는 아직 인수하지 않았습니다.

## 4. 제안·검증의 계약

모델은 `read_draft()`와 `read_authoring_rules()`만 사용할 수 있습니다. 첫 도구는 정확한 시작 정의·배열 위치·base hash를 반환합니다. 두 번째는 허용 node ID·필드·연산·초안 한정 권한·적용 방식·예산을 반환합니다. 신원·점포·대상을 모델 인자로 받지 않습니다.

공식 `ToolStrategy`로 `DraftPatchProposal`을 받습니다. 제안은 설명과 최대 8개 연산입니다. 이번에는 [RFC 6902](https://www.rfc-editor.org/rfc/rfc6902)의 **test·replace**만 허용합니다. JSON Patch 적용은 SDK에 이미 설치된 `jsonpatch 1.44`를 Odoo 환경에도 맞춰 사용했습니다. 새 파서나 임의 patch 언어를 만들지 않았습니다. Odoo용 추가 의존성과 hash는 [requirements-addon.in](../../../dev/smb_os/requirements-addon.in), [requirements-addon.lock](../../../dev/smb_os/requirements-addon.lock)에 고정했습니다.

서버는 다음을 검사합니다.

1. 요청·출력 크기, 연산 수·형식과 정확한 허용 경로를 확인합니다. 선택 단계 밖의 경로, 이스케이프로 우회한 경로, ID·schema·binding·tool 변경은 거절합니다.
2. 시작 정의의 hash를 확인하고 복사본에 patch를 적용합니다. 원래 초안에 연산을 하나씩 직접 쓰지 않습니다.
3. 기존 I4 `smb-linear-1` 컴파일러로 후보를 정규화하고 필드 타입·흐름·등록 도구·검증 순서를 검사합니다.
4. 자료 참조가 현재 매장에 속하고 최신 승인 색인인지 확인합니다. 자료가 철회됐으면 적용하지 않습니다.
5. 변경 전후 값을 node ID·필드로 표시합니다. 변화가 없거나 같은 경로를 중복 수정하는 제안은 거절합니다.
6. 모델 출력의 제안과 제출한 연산·설명이 같은지 확인합니다. 해당 호출의 수신 입력·응답·사용량·두 조회 도구 근거가 없으면 적용하지 않습니다.
7. 적용 직전에 현재 권한·취소·기한·초안 head·후보/연산 hash를 다시 확인합니다.

정적 검증에는 `runtime_evaluation=not_run`, `semantic_evaluation=requires_case_review`를 명시합니다. 검사 당시의 후보가 정적으로 유효한 것과 지금 적용할 수 있는 것은 다릅니다. 초안 충돌 후에도 과거 검사 기록을 보여 주지만, 현재 상태와 base 검사를 통과하지 않으면 적용하지 않습니다.

이번 고정 사례의 의미는 실제 요청과 결과를 직접 대조했습니다. 지정한 두 필드만 바뀌었고 기존 지시·검색어·연결·자료·도구가 보존됐습니다. 모든 자연어 요청의 의도 충족이나 개선 효과를 자동 판정하는 기능으로 확대하지 않습니다.

## 5. CAS 적용·충돌·되돌림

적용은 definition을 먼저 잠그고 request를 잠근 뒤 수행합니다. 현재 head가 요청의 base revision과 정확히 같아야 합니다. 내용 hash가 같아졌더라도 revision이 달라졌으면 과거 제안을 자동으로 재해석하거나 병합하지 않습니다.

후보 저장·parent/origin/patch 연결·현재 head 이동·적용 영수증·감사 사건을 같은 Odoo 트랜잭션에 저장합니다. 모델 호출이나 체크포인트를 기다리며 이 잠금을 유지하지 않습니다. 같은 patch를 다시 적용하면 이미 만든 영수증을 반환하고 새 revision을 만들지 않습니다.

실제 동시성 시험에서는 같은 base에서 만든 두 제안을 별도 PostgreSQL Repeatable Read 트랜잭션으로 읽었습니다. 첫 트랜잭션이 적용·커밋한 뒤, 이전 snapshot의 다른 트랜잭션은 직렬화 충돌을 만났습니다. Odoo의 기존 재시도로 최신 상태를 읽은 결과 `conflict`가 됐습니다. 시도는 2회였고 head는 첫 적용의 revision 2를 유지했습니다. 두 번째 제안은 삭제하지 않았습니다.

되돌림은 현재 head가 해당 patch의 적용 revision일 때만 허용합니다. base 정의를 새 revision으로 저장하며 번호를 낮추거나 과거 기록을 삭제하지 않습니다. 뒤에 수동 수정이 있으면 거절합니다. 같은 되돌림 재요청도 영수증을 재사용합니다. 이미 만든 불변 후보·게시 자산·실행 Goal은 초안 되돌림의 영향을 받지 않습니다.

## 6. 취소·lease·재접속·사용량

실행은 worker instance와 세대·만료 시각·서명 token으로 구분합니다. 다른 프로세스가 유효한 점유를 가진 동안 중복 실행을 거절합니다. 일시 정지 후 새 프로세스가 맡으면 세대를 올리고 오래된 worker의 새 호출·제안을 막습니다. token은 trace·checkpoint·문서에 넣지 않습니다.

모델 호출 전에 서버에 11,500토큰·계산액 0.001750 USD를 예약합니다. 요청별 상한은 호출 4회·46,000토큰·0.006 USD입니다. 출력은 최대 1,500토큰이며 직렬화한 입력도 12,000 UTF-8 bytes로 제한합니다. 실제 사용량으로 정산하고, timeout·결과 불명은 `unknown` 예약으로 유지합니다. 중단·재접속으로 예산을 초기화하지 않습니다.

profile은 `i4a-luna-1`, 모델은 GPT-6 Luna, Responses API·`reasoning.effort=none`·`store=false`입니다. SDK 자동 API 재시도와 외부 자동 trace 전송을 끕니다. 기존 로컬 비밀 파일을 재사용하며 모델에 비밀·파일/셸·일반 HTTP·SQL·업무 쓰기 도구를 주지 않습니다. [모델 공식 설명](https://developers.openai.com/api/docs/models/gpt-6-luna)과 [공식 단가](https://developers.openai.com/api/docs/pricing)를 확인했습니다. 계산액은 기존 표준 단가와 호출별 올림을 사용하며 실제 최종 청구액은 확인하지 않았습니다.

취소가 확정되면 새 예약·새 도구 작업·자동 적용을 차단합니다. 이미 시작한 모델 호출이 즉시 중단된다고 표시하지 않습니다. 늦은 응답과 사용량은 수신하고 정산할 수 있지만 취소된 요청의 제안으로 새 초안을 만들지 않습니다. 이미 적용이 먼저 확정됐다면 그 revision을 남기고 별도 되돌림을 사용합니다.

재접속은 같은 request·thread·저장 사건을 조회합니다. 실제 검증에서는 모델이 제안을 만든 뒤 `submit` 이전 체크포인트에 정지했습니다. 화면 새로고침 두 번에서 호출 3회·사용량·초안이 그대로였습니다. 새 프로세스가 같은 공식 PostgreSQL checkpoint를 이어받아 추가 모델 호출 없이 제안 제출·검증·자동 적용을 마쳤습니다. 완료·취소 요청의 새 프로세스 재실행도 모델을 다시 호출하지 않았습니다. [LangGraph 지속 저장](https://docs.langchain.com/oss/python/langgraph/persistence), [구조화 출력](https://docs.langchain.com/oss/python/langchain/structured-output) 계약을 설치본과 대조했습니다.

## 7. 실제 실행과 trace 대조

| 사례 | 실제 결과 | 사용량·수신 trace |
|---|---|---|
| 자연어 제작·중단/재접속·자동 적용 | 검색 결과 수 1→2, 기존 지시 보존 후 요청 문장 추가. 새 초안 revision 2 | 실제 모델 3회, 입력 2,662·출력 208토큰, 계산액 0.000372 USD, SDK 사건 34건 |
| 모델 호출 중 화면 취소 | 취소 뒤 늦은 응답을 정산하고 제안 적용 차단. 초안 변화 없음 | 실제 모델 3회, 입력 2,574·출력 109토큰, 계산액 0.000314 USD, SDK 사건 32건 |
| 적용한 정의의 제품 Agent | 변경 지시·검색 결과 수를 실제 실행에 사용. 승인 자료 인용·10,000원 합성 효과 1회·저장 확인 | 실제 모델 3회, SDK 사건 37건, 계산액 0.000477 USD |
| 제안만·오래된 base·동시성 | SDK 대역 제안 3건, 명시적 적용·충돌·보존 | 실제 DB/HTTP/SDK, 모델 대역. 실제 모델 사용량 합계에 넣지 않습니다. |

실제 제작 모델의 사건 66건과 제품 Agent 사건 37건, 총 **103건**을 수신 payload와 대조했습니다. 실제 모델 호출은 총 9회·계산액 0.001163 USD입니다. 같은 요청의 적용 전/되돌림 후 보고서를 두 번의 모델 실행으로 합산하지 않습니다.

취소는 서버 기준 `2026-11-06T16:16:15.253200Z`에 확정됐습니다. 당시 세 번째 호출이 예약된 상태였고 입력 3건이 이미 수신됐습니다. worker 종료 확인은 `16:16:16.743088Z`입니다. 그 사이 늦은 응답의 사용량을 정산했습니다. 취소 이후 새 모델 예약이 없고 patch·적용 revision이 생성되지 않은 것을 사건 시각과 DB로 확인했습니다. 시각은 UTC이며 화면에서는 한국 시간으로 표시합니다.

| 연결 대상 | 실제 참조 |
|---|---|
| 제작 정의 | `757cdb0f-31bd-458a-b488-fa73a867d672` |
| 실제 제작 요청·trace | `0b26c259-8e58-4326-a31e-8a4ccbe64579` |
| 시작 revision 1 | `3557fbb9-724f-404b-8513-71af474b9abd` |
| 변경 제안 | `fea30b14-67af-43c8-b43d-48094fce804a` |
| 적용 revision 2 | `384c8653-e14c-44b1-9bbf-6d0c40992a29` |
| 되돌림 revision 3 | `95701c4f-252f-431d-9717-2c71929a0c68` |
| 취소 요청·trace | `ea4d7140-1ae9-4bb1-9aaf-6d01e2ea2979` |
| 수정본 제품 Goal / run | `91627832-53a1-4505-8b27-2ec5ad3b9448` / `94d79caf-efc9-46c4-b69a-e679cb0aed2c` |

독립 대조기는 로컬 event key와 Odoo ack·본문, 호출별 응답 ID·토큰·계산액, 조회 도구 결과가 다음 모델 입력에 들어갔는지, 모델 제안과 저장 patch가 같은지 확인합니다. 공식 checkpoint의 구조화 제안·결과, 적용·되돌림 revision의 parent·origin·hash, 최종 head도 SQL 조회로 대조합니다.

브라우저에서는 요청 입력·범위/방식 선택·접수, 중단 상태 재접속, 적용 결과의 전후 비교, 오래된 제안의 충돌, 호출 중 취소·실제 종료 확인, 되돌림과 새 revision을 확인했습니다. 수정본 제품 Goal의 저장 결과·인용도 다시 조회했습니다. 데스크톱 1440×900에서 검사했으며 폭·확대율·모바일 전체나 일반 사용자 사용성을 인수한 것은 아닙니다.

## 8. 회귀 검사와 남은 한계

Odoo **148개**가 실패·오류 없이 통과했습니다. 이전 I0~I4의 129개와 I4a 신규 19개입니다. 신규는 저장/권한/변경 검사 15개, 실제 HTTP 검사 4개입니다. 별도 SDK 경계·공급자·검사 판정기 10개도 통과했습니다. DB 동시성은 별도 두 snapshot 실행 증거로 보존합니다.

검사에는 범위 밖·이스케이프 경로·ID 변경·잘못된 값·실패한 test, 현재 제작자 권한 철회·자료 철회, 오래된 worker, unknown 사용량·예산 부족, 취소 뒤 늦은 결과·이미 적용한 변경, 적용/되돌림 재요청·후속 수동 수정 충돌, bearer 역할·매장·신원 주입·쿠키 대체 차단이 포함됩니다.

현 시점의 새 흐름 생성·노드/연결 변경, 자동 범위 확대·병합, 여러 턴 대화·상시 worker, 일반 의미/품질 평가, 자동 게시·운영 Release는 미구현입니다. 제작자 소유권 이전·여러 worker 호스트의 운영 인수, 실제 timeout 중 provider 중단과 과금, 운영 경보도 검증하지 않았습니다. 고정 요청의 성공을 전체 자연어 제작 품질로 일반화하지 않습니다.

## 9. 코드·API·재현·다음 단계

| 책임 | 구현 |
|---|---|
| 요청·범위·점유·사용량·patch·CAS·되돌림 | [authoring.py](../../../custom_addons/agentic_smb/models/authoring.py) |
| 기존 revision 저장 연결 | [agent_builder.py](../../../custom_addons/agentic_smb/models/agent_builder.py) |
| worker API·인증 조회 | [controllers/authoring.py](../../../custom_addons/agentic_smb/controllers/authoring.py) |
| 자연어 요청·비교·적용·취소·되돌림 화면 | [smb_authoring_views.xml](../../../custom_addons/agentic_smb/views/smb_authoring_views.xml) |
| SDK 실행·중단/재개·수신 trace | [i4a_worker.py](../../../dev/smb_os/i4a_worker.py), 기존 [agent_trace.py](../../../dev/smb_os/agent_trace.py) |
| 합성 준비·독립 대조·DB 동시성 | [prepare_i4a.py](../../../dev/smb_os/prepare_i4a.py), [verify_i4a.py](../../../dev/smb_os/verify_i4a.py), [verify_i4a_concurrency.py](../../../dev/smb_os/verify_i4a_concurrency.py) |
| 회귀 검사 | [test_authoring.py](../../../custom_addons/agentic_smb/tests/test_authoring.py), [test_authoring_http.py](../../../custom_addons/agentic_smb/tests/test_authoring_http.py), [test_authoring_worker.py](../../../dev/smb_os/test_authoring_worker.py) |

worker는 `POST /smb/v1/authoring/requests/{ref}/{action}`의 `read/start/draft/rules/reserve/event/propose/validate/apply/finish`를 사용합니다. 변경 작업은 현재 실행 token을 검사합니다. 호출 정산은 `/smb/v1/authoring/calls/{ref}/settle|unknown`으로 분리해 취소 뒤의 사실도 기록합니다. 인증된 브라우저의 `GET /smb/v1/authoring_requests/{ref}`는 실행을 시작하지 않습니다. 사용자 변경·적용·되돌림·취소는 Odoo 표준 화면 서비스를 사용합니다.

`.venv-smb-agent`에서 `i4a_worker.py --request <ref> --mode real`로 한 요청을 실행합니다. `--stop-after-plan`은 재접속 검증용 정지 지점입니다. 같은 요청으로 다시 실행하면 저장된 checkpoint를 잇습니다. `verify_i4a.py --request <ref> --label <label>`은 모델을 실행하지 않고 기존 증거만 대조합니다. 동시성 대조기는 별도 합성 draft의 검증된 두 제안을 실제로 적용하므로, 일반 업무의 읽기 대조기로 사용하지 않습니다.

원문 trace·비밀·DB·화면 증거는 `.local/smb-os/i4a/`에 보존하고 Git에서 제외합니다. 검증 JSON에는 비밀이 없는 참조·hash·결과를 남깁니다. 기존 I0~I4 증거는 각 시점의 기록으로 보존했습니다. Odoo 코어 변경, Git commit/push, 외부 배포·발송·실제 POS·발주·결제·회계·재고 효과는 수행하지 않았습니다.

다음 우선순위는 **I5의 실패·피드백→고정 재현→지식/Agent 자산 개선 또는 기존 Factory 연결**입니다. 이번 요청·patch·실행 증거와 불변 후보를 재사용하되, 개발 Factory의 코드 변경과 제품 초안 변경을 별도 권한으로 유지해야 합니다.
