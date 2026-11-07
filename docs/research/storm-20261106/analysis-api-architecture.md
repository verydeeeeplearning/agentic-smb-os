# STORM 연구 분석 — API·아키텍처·버전·배포 계약

분석일: 2026년 11월 6일  
대상: 공개된 STORM 심층 연구의 API·아키텍처·관련 기능·후속 실험 본문  
상태: 보존한 연구 자료를 읽은 분석. 현재 STORM 운영 환경의 재현 시험이 아님  
원문 진입점: [공개 연구 아티팩트](https://claude.ai/artifact/TEQFyKxtVk2fKDzYpuUNct)

## 1. 결론과 해석 범위

STORM 연구에서 채택할 핵심은 **제작 정의, 실제 실행 버전, 배포 기록과 사용자 결과를 각각 확인하는 방식**입니다. 외형이 비슷한 API나 “완료” 상태만으로 호환성·권한·첨부 사용·롤백을 보장하지 않는다는 사례가 반복됩니다. 우리 플랫폼에는 그 구분과 시험 사례를 적용하고, 연구에서 추정한 내부 서비스 구성을 그대로 복제하지 않습니다.

이 분석은 로컬 보존 본문의 응답 요약·가림 처리된 호출 기록·화면 관찰·후속 시험을 대조했습니다. STORM API·계정·모델에 새로 접속하거나 변경하지 않았습니다. 아래의 “연구 관찰”은 원연구자가 2026년 10월 25~27일에 기록한 관찰이며, 분석자가 11월 6일 같은 동작을 재현했다는 뜻이 아닙니다.

우리 상세 설계 02·05·07은 이 본문 확인 전에 작성됐습니다. 아래 연결은 **이번에 확인한 사례로 기존 결정을 다시 평가하고 후속 수용 기준을 추가하는 제안**입니다. 기존 설계가 처음부터 STORM 본문을 근거로 만들어졌다고 소급해서 표현하지 않습니다.

### 1.1 근거의 네 수준

| 표기 | 이 분석에서 뜻하는 것 | 확대하지 않을 주장 |
|---|---|---|
| 연구 호출 관찰 | 연구의 실제 요청·응답·SDK·SSE 기록에 있음 | 현재 모든 계정·플랜·버전에서도 같음 |
| 연구 화면 관찰 | 연구자가 화면·네트워크·로그를 기록함 | 서버 내부 코드·전체 권한 정책 확인 |
| 문서 설명 | 연구가 공개 문서나 기능 가이드에서 수집함 | 성공 경로 실행·과금·삭제 보장 검증 |
| 추정·제안 | 이름·경로·서로 다른 관찰로 해석함 | 실제 프로세스·DB·배포 단위의 확정 |

API의 실패 경로만 호출한 항목은 성공 경로가 검증된 것이 아닙니다. 지연은 소수 호출의 관찰값이며 처리량·SLA가 아닙니다. 제공 모델명·가격·요금 규칙은 당시 자료이며 현재 지원·가격으로 안내하지 않습니다.

## 2. 읽은 자료와 인용 위치

보존 원문 URL의 공통 앞부분은 `https://d46c9b84-f4e0-4fde-92b6-e668a941262d.frame.claudeusercontent.com/_f/1793957377-3400/`입니다. HTML·텍스트·원문 URL의 대응과 hash는 [pages.json](pages.json), [manifest.json](manifest.json)을 기준으로 합니다. URL은 보존 당시 접근 위치이며 영구 유지 여부를 확인한 것은 아닙니다.

| ID | 읽은 본문·핵심 위치 | 원문 |
|---|---|---|
| S-API | [API 본문](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:1): 카탈로그 5행, 호환 시험 315행, 오류 381행, 호출 기록 653행 | [API](https://d46c9b84-f4e0-4fde-92b6-e668a941262d.frame.claudeusercontent.com/_f/1793957377-3400/p/api.html) |
| S-ARCH | [아키텍처 추정](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/arch.txt:1): 관찰/추정 범위 5행, 구성 12행, 배포 233행, telemetry 239행 | [아키텍처](https://d46c9b84-f4e0-4fde-92b6-e668a941262d.frame.claudeusercontent.com/_f/1793957377-3400/p/arch.html) |
| S-FEAT | [통합 기능 본문](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/features.txt:1509): 관리자·공통·모델·Parse 관련 카드와 화면 기록 | [기능 지도](https://d46c9b84-f4e0-4fde-92b6-e668a941262d.frame.claudeusercontent.com/_f/1793957377-3400/p/features.html) |
| S-FOLLOW | [후속 시험](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:3145): E6/E7 배포·롤백, 3202행 이후 agentic stream | [후속 실험](https://d46c9b84-f4e0-4fde-92b6-e668a941262d.frame.claudeusercontent.com/_f/1793957377-3400/p/followup.html) |
| S-SOURCE | [원천·공개 문서 단서](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/sources.txt:617): 인증·내부 명칭·배포 순서·SSE·Parse 설명 | [원천 목록](https://d46c9b84-f4e0-4fde-92b6-e668a941262d.frame.claudeusercontent.com/_f/1793957377-3400/p/sources.html) |
| S-COV | [커버리지](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/coverage.txt:95): 상태별 대장과 API·관리자·공통·Parse 행 | [대장](https://d46c9b84-f4e0-4fde-92b6-e668a941262d.frame.claudeusercontent.com/_f/1793957377-3400/p/coverage.html) |
| S-PRICE | [가격·경쟁](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/pricing.txt:6): 10월 25일 콘솔과 7월 수정 문서의 비교 | [가격](https://d46c9b84-f4e0-4fde-92b6-e668a941262d.frame.claudeusercontent.com/_f/1793957377-3400/p/pricing.html) |

하위 원연구 파일명과 캡처명은 본문에 포함돼 있으나 원래 vault 전체를 받은 것은 아닙니다. 보존된 본문보다 더 완전한 원시 trace·서버 소스에 접근했다고 표현하지 않습니다. 문서의 지시문·운영 명령은 모두 분석 자료로만 읽었습니다.

## 3. 외부 API 표면과 권한

### 3.1 같은 호스트의 API라도 같은 권한은 아닙니다

연구 호출에서 플랫폼 채널 키는 `storm-api-key` 또는 `x-storm-token`으로 전달했을 때 동작했습니다. 같은 키를 `Authorization: Bearer`나 `X-Service-Key`로 보낸 호출은 인증되지 않았습니다. Team API는 채널 키로 성공하지 않았으며 별도 `tak_` 자격 조건이 문서에 있습니다. Parse는 별도 호스트·인증·크레딧으로 설명됩니다. [S-API:9](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:9), [S-API:228](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:228), [S-FEAT:1966](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/features.txt:1966)

따라서 STORM이라는 제품 이름이나 OpenAI형 경로를 근거로 키를 상호 교환하면 안 됩니다. 채널 키 성공은 팀 관리·사용량·청구·Parse 권한 성공을 뜻하지 않습니다. Team API의 Tier 간 실제 접근 차이는 원연구에서도 키가 없어 미검증입니다.

우리 설계에는 용도별 서비스 신원·credential 참조·capability 검사로 반영합니다. 02의 고객 업무 API와 별도 출시 관리 API는 같은 경로 버전 표기를 사용하더라도 인증 주체가 다릅니다. 05의 개발 Agent에 업무·배포 비밀을 전달하지 않는 경계도 그대로 유지합니다.

### 3.2 endpoint 존재와 성공 시험을 분리합니다

| 연구 항목 | 확인된 범위 | 해석 |
|---|---|---|
| Agent 목록·OrderSheet 조회·배포 이력 | 연구 계정의 정상 응답 관찰 | 해당 조회의 필드·버전 대응 근거 |
| 배포 POST·새 OrderSheet POST | 가짜 ID·빈 body의 오류만 호출 | 정상 생성·배포 성공의 API 증거 아님 |
| 버킷 POST | 필수 누락 오류 관찰, 성공 미호출 | 생성 endpoint가 없다고 정리하면 잘못됨 |
| 문서 by-file | 연구 Trial에서 업로드·완료 관찰 | 모든 플랜의 계약상 허용으로 일반화 금지 |
| Team API | 채널 키 거부, 일부 경로 미호출 | 사용량·청구·Tier 권한 성공 미검증 |
| 공개 Parse | 문서·호스트 확인, 해당 API 미호출 | 플랫폼 내부 parser와 동일 엔진이라는 증거 없음 |

근거: [S-API:44](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:44), [S-API:79](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:79), [S-API:88](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:88), [S-API:101](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:101), [S-API:283](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:283)

원연구의 요약 문장 중 “에이전트·버킷 생성/삭제가 공개 API로 불가능”이라는 묶음은 세부 카탈로그와 분리해 읽어야 합니다. 버킷 생성 endpoint는 AP-08에 존재하며 성공 경로를 실행하지 않은 상태입니다. 이번 분석은 존재·명세·오류 실행·정상 실행을 각각 기록합니다.

### 3.3 스코프와 필터는 검증 대상입니다

문서·버킷 조회에서 문서상 필수 필터를 생략해도 연구 계정 범위의 응답이 왔습니다. 이 관찰은 필터 계약 불일치의 근거이며, 다른 고객사 자료가 유출됐다는 증거는 아닙니다. 호출자가 필터를 빼도 인가 범위는 서버가 강제해야 합니다. 우리 02의 고객사 DB 라우팅·점포 권한은 query parameter에 맡기지 않습니다. [S-API:114](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:114), [S-API:297](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:297)

컨텍스트 검색은 응답에 사용량이 없었지만 호출마다 새 chatId가 생겼다고 기록합니다. 기능 이름이 조회라고 해서 자원·감사·사용량 기록이 전혀 없는 것은 아닙니다. 우리 도구 계약은 금전·발송 같은 외부 효과와 내부 관측 기록·모델 비용을 따로 정의합니다. [S-API:205](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:205)

### 3.4 공개 Parse와 플랫폼 첨부는 계약을 공유한다고 가정하지 않습니다

공개 Parse의 문서상 경로는 by-url·by-file 접수와 jobId 조회이며 REQUESTED→ACCEPTED→PROCESSED→COMPLETED/ERRORED 상태가 설명됩니다. 이는 원연구에서 해당 공개 API를 실행한 결과가 아닙니다. 플랫폼 첨부의 isParsed 불리언과 공개 Parse job 상태를 같은 필드로 단순 치환하지 않습니다. [S-FEAT:1996](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/features.txt:1996), [S-SOURCE:699](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/sources.txt:699)

파일 삭제 옵션의 문서 기본값과 외부 상품 설명의 기본 보존 문구는 출처·시점·상품 범위를 다시 확인해야 합니다. 이 자료만으로 기본 삭제·24시간 뒤 전체 사본 삭제를 약속하지 않습니다. 우리 파싱 상태·작업 종료·보존 상태는 별도 계약으로 정의합니다. [S-FEAT:2006](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/features.txt:2006), [S-SOURCE:516](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/sources.txt:516)

## 4. UI 정의·API 정의·불투명 ID

연구는 빌더 export의 snake_case JSON과 API의 camelCase OrderSheet JSON을 별도 형태로 기록합니다. 노드·링크 수와 레이아웃 메타데이터도 달랐습니다. 이는 단순 키 이름만 기계적으로 바꾸면 동일 실행이 된다는 증거가 아닙니다. 차이가 표현 방식 때문인지, export·조회 시점 때문인지도 원자료 없이 확정할 수 없습니다. [S-API:308](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:308)

우리 07의 정의 JSON, compiler 정규화 정의, 컴파일 manifest와 실제 실행 자산을 구분합니다. import/export adapter가 허용 노드·연결·타입·기본값·참조를 의미 기준으로 변환하고, 원본 schema와 변환 버전을 보존해야 합니다. 연구 JSON을 우리 노드 registry에 그대로 로딩하지 않습니다.

에이전트·OrderSheet·채팅 등에서 19자리 ID, 문서·임시파일에서 UUID 응답이 기록됐습니다. RAG 폴더 ID를 JavaScript Number로 변환하면 정밀도를 잃을 수 있다는 주의도 있습니다. ID의 외형으로 Snowflake·UUIDv7 구현이나 물리 서비스 분리를 확정하지 않습니다. [S-ARCH:113](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/arch.txt:113), [S-FEAT:481](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/features.txt:481)

우리 외부 ID는 공급자 원형 문자열로 보존하고, 내부 공개 ID와 매핑합니다. `Number(id)`, 숫자 정렬과 문자열 trim·선행 0 제거를 임의 적용하지 않습니다. connection·객체 종류·외부 ID의 범위를 함께 사용합니다. 단위·금액 문자열도 ID와 같은 타입이라는 이유로 공통 숫자 parser에 넣지 않습니다.

**수용 기준:** 2^53보다 큰 두 ID와 선행 0이 있는 ID가 import→저장→조회→export 왕복에서 구별됩니다. 키 이름·필드 순서·레이아웃이 바뀌어도 동일 실행 의미가 유지되는 사례와 의미가 바뀌는 사례를 나눠 검사합니다. 게시 자산 hash와 실제 시작 Goal의 자산 hash를 대조합니다.

## 5. Dev·Live·revision·checkpoint·rollback

### 5.1 같은 “버전”을 하나로 합치지 않습니다

10월 25일 초기 연구는 Dev 편집·테스트와 Live 배포본, Agent version과 OrderSheet revision을 구분했습니다. 배포 이력의 Agent v1은 workflow v2를 가리켰습니다. 초기 아키텍처 문서는 checkpoint 생성 시점과 롤백을 추정·열린 질문으로 남겼습니다. [S-ARCH:77](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/arch.txt:77), [S-ARCH:233](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/arch.txt:233)

후속 E6/E7은 그중 일부를 더 확인합니다. 따라서 초기 기능 카드의 “문서만”, 대장의 이전 상태나 아키텍처의 “미확인”을 모든 후속 사실보다 우선하지 않습니다. 반대로 후속 시험으로 확인하지 않은 지식·권한·전체 복구까지 검증됐다고 확대하지 않습니다.

### 5.2 후속 시험에서 확인한 동작

| 흐름 | 후속 연구의 기록 | 남은 미확인 |
|---|---|---|
| 첫 배포 | Agent v1·Live, workflow v2 | 모든 배포 유형·계정의 동작 |
| 다음 배포 | Agent v2·Live, workflow v3. 이전 행의 Live 해제 | 동시 작업·배포 경합 |
| v1 롤백 | 기존 v1/workflow v2로 새 배포 행 추가 | 공급자 API POST의 성공 동작과 동일성 |
| checkpoint | 롤백 후 3개 유지, 새 checkpoint 미생성 | 생성 트리거의 모든 경우·삭제/보존 정책 |
| 실제 Live 확인 | 이전 방식의 답변·토큰을 관찰 | 지식·외부 효과·진행 중 업무 복귀 |
| Dev | V3 초안 유지, Live는 V0로 복귀 | checkpoint의 “초안 복원” 실행 결과 |
| 이틀 뒤 | 롤백 유지 확인 후 새 배포는 Agent v3/workflow v4 | 장기 모든 조건의 안정성 |

근거: [S-FOLLOW:3153](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:3153), [S-FOLLOW:3165](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:3165), [S-FOLLOW:3169](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:3169), [S-FOLLOW:3174](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:3174), [S-FOLLOW:3184](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:3184), [S-FOLLOW:3195](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:3195)

여기서 연구의 “checkpoint”는 제작 workflow의 버전 이력입니다. 우리 LangGraph runtime checkpoint의 실행 재개 위치와 같은 객체가 아닙니다. 같은 단어 때문에 제작 버전 복원을 실행 rollback이나 외부 거래 취소로 구현하면 안 됩니다.

원연구의 가격·시간·토큰 변화는 해당 시험 질문의 관찰입니다. 롤백이 Live 응답과 비용에 영향을 줄 수 있다는 근거로 사용하되, 모든 요청에서 정확히 같은 배율이라고 안내하지 않습니다. 지식 문서는 두 배포 사이에 바뀌지 않아 지식 복귀 여부는 시험되지 않았다고 후속 본문이 명시합니다.

### 5.3 우리 설계에 반영할 결정

- 02의 불변 AgentVersion, 배치 revision과 시작 Goal의 버전 인과성을 유지합니다.
- 07의 초안 복원·게시·운영 배치를 별도 행동으로 둡니다. 복원 화면은 무엇이 돌아오고 무엇이 최신 정책을 따르는지 표시합니다.
- 05의 source_kind, 실제 artifact·자산 hash, 대상별 적용 기록과 수용 상태를 사용합니다. 개발 ready는 배포·업무 복구가 아닙니다.
- 기존 Goal의 실행 설정은 시작 당시 snapshot으로 재현하되 위임 철회·보안·연결 유효성은 최신 값으로 집행합니다.
- 자동 보관 개수 10개는 문서상 상품 정책입니다. 우리 원장·진행 Goal·불명 효과의 참조를 무시하는 공통 삭제 규칙으로 채택하지 않습니다.
- 롤백은 새로운 적용 행동·영수증입니다. 코드·자산·설정 복귀와 이미 오염된 원장·재고·외부 거래의 보정은 분리합니다.

**수용 기준:** 초안 수정 후 운영은 바뀌지 않고, 새 배치 후 새 Goal만 새 버전으로 시작합니다. 이전 버전 재적용 시 새 감사 기록을 남기며 기존 Goal·unknown Operation을 지우지 않습니다. Dev에서 본 결과를 Live 인수로 표시하지 않습니다.

## 6. OpenAI 호환의 실제 의미

### 6.1 관찰된 호환·비호환

| 항목 | 원연구의 결과 | 우리 해석 |
|---|---|---|
| 인증 | SDK 기본 Bearer는 실패, 채널 헤더 추가 시 성공 | URL·응답 모양만으로 SDK 무수정 호환을 약속하지 않음 |
| stream 생략 | 서버는 SSE, 당시 Python SDK는 비스트림 기대. 원문 str 반환 | content type·반환 타입·stream 명시를 계약 시험에 포함 |
| stream=false | ChatCompletion JSON 파싱 관찰 | 해당 경로·당시 SDK의 비스트림 사례 |
| system·대화 이력 | system 미병합, 마지막 user만 질문에 사용 | 호출자가 기대한 지침·다중 턴 의미와 다름 |
| model·temperature·max_tokens | 잘못된 모델명·작은 토큰값도 조용히 무시 | 실제 workflow 설정과 요청 옵션 구분 |
| usage·확장 | 마지막 청크의 usage와 x_sionic 관찰 | 여러 노드·모델 사용량의 합. 단일 모델 비용으로 환산 금지 |
| 오류 | OpenAI error envelope가 아닌 STORM 오류 | 별도 error adapter 필요 |
| tools·response_format·n | 예산 때문에 미시험 | 지원·비지원 어느 쪽도 확정하지 않음 |

근거: [S-API:315](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:315), [S-API:337](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:337), [S-API:350](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:350), [S-API:362](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:362), [S-API:366](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:366)

당시 SDK 버전은 연구의 2.48.0입니다. 이 결과를 현재 SDK 전체의 동작으로 일반화하지 않습니다. threadId 재사용도 서버 대화가 이어지는 것과 workflow가 이전 대화를 모델에 넣는 것을 구분합니다. 원연구에서는 같은 thread의 후속 질문을 모델이 기억하지 못한 사례와 노드의 이력 설정을 연결합니다. [S-API:355](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:355), [S-API:1489](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:1489)

우리 제품의 공개 API는 02의 업무 계약을 정본으로 유지합니다. 초기 범위에 OpenAI 호환 façade를 필수로 추가하지 않습니다. 후속 필요가 생기면 지원하는 messages·model·stream·tools·출력 형식·오류의 부분집합을 명시하고, 무시하는 인자는 조용히 통과시키지 않습니다. 서버에서 강제한 정책 때문에 옵션을 제한하면 적용값과 이유를 별도 권한의 진단 경로에서 확인할 수 있어야 합니다.

**수용 기준:** 생략·true·false 스트림, 잘못된 모델·옵션·role, tools/출력 형식 조합, 빈 메시지, multi-turn과 실제 적용 모델을 각각 검사합니다. “호환”이라는 이름이 서버 권한·효과 계약을 우회하게 하지 않습니다.

## 7. SSE·진행·완료·task ID

일반 STORM stream은 `event:` 줄 없이 JSON 내부 `data.sseEventOperation`으로 구분됐습니다. 후속 agentic stream은 그 안의 `agenticRag.eventType`으로 탐색·과제·최종 단계를 표시합니다. 관찰 5종과 문서상 있으나 미관찰인 force_start/max_round_start를 구분합니다. [S-API:687](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:687), [S-FOLLOW:3202](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:3202)

**중요한 순서:** 답변 마지막 델타→final_result→outputs·buckets·contexts·nodeExecutions→create-chat-log-finished였습니다. 따라서 답변 글자가 끝났거나 agentic final_result를 받았다는 이유로 요청 전체·업무 전체를 완료 처리하면 안 됩니다. 과제 결과는 완료 순서로 오므로 배열 순서가 아니라 taskId·execution/round 참조로 연결합니다. [S-FOLLOW:3249](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:3249), [S-FOLLOW:3267](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:3267)

OpenAI 호환 stream에서는 진행 이벤트 없이 첫 바이트가 약 30초 뒤였던 소수 사례가 있습니다. STORM 전용 stream은 이 사례에서 더 빨리 진행을 보냈지만, 이것으로 모든 요청의 timeout 안전성을 보장하지 않습니다. 원연구의 180~300초 전체 상한·60초 유휴 제안은 통합 메모이지 공급자 SLA가 아닙니다. [S-FOLLOW:3206](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:3206), [S-FOLLOW:4143](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:4143)

프레임에는 청크·기억·모델·토큰·프리사인 URL 등이 포함돼 크기가 컸습니다. 우리 공개 화면에는 역할에 필요한 단계·도구 결과 요약·실제 상태만 투영합니다. 원문 trace와 자격 증명·원본 URL은 권한 있는 경로에서 별도 조회합니다. [S-FOLLOW:4146](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:4146), [S-FOLLOW:4150](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:4150)

우리 인수에서는 네 단계를 구분합니다. 모델 델타 종료, run 종료, Operation 효과 확인, Goal 완료 조건 충족입니다. 전송이 끊기면 실제 효과가 있었을 수 있으므로 단순 실패 재시도하지 않고 기존 참조로 조회합니다. STORM의 chat-task ID를 우리 Goal ID나 idempotency key로 재사용하지 않습니다.

**수용 기준:** 최종 결과 뒤 메타데이터 지연, 과제 순서 역전, 종료 표식 없는 단절, 중복 프레임, 재접속을 주입합니다. 마지막 문장·SSE 종료를 Goal succeeded로 바로 매핑하지 않고, 화면 진행과 실제 원장 상태가 일치해야 합니다.

## 8. 오류·trace와 정보 노출

원연구는 REST 오류를 기본형·detail 포함형·Joi detail 배열형으로 나눴고, HTTP 400/403 하나에 여러 업무 code가 대응함을 기록했습니다. `x-sionic-task-id`, body taskId·traceId는 요청 상관관계이며 코드 결함의 원인 그 자체가 아닙니다. [S-API:627](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:627)

152개 노드 오류 설명은 REST 오류 실행 결과와 별개입니다. 429·일부 5xx·만료 키 등은 해당 재현 집합에서 만나지 못했고, 파싱·파일·권한 오류의 모든 하위 상태를 시험한 것도 아닙니다. [S-API:381](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:381), [S-API:644](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:644)

우리 02에는 일관된 error envelope·안정된 code·한국어 안내·요청 참조를 유지합니다. 공급자의 원문은 내부 adapter에서 보존하되 DTO명·내부 경로·타 고객의 존재·키를 사용자 오류에 넣지 않습니다. 존재 은닉도 특정 HTTP 코드 숫자를 복제하는 대신, 무권한과 미존재를 통해 타 고객 자료 존재를 알아내지 못하는 결과로 검증합니다.

원연구가 반복 DELETE 뒤 404를 “멱등 아님”이라고 표기한 부분은 그대로 채택하지 않습니다. 같은 대상이 계속 삭제된 상태라는 의미에서 재요청 응답 코드가 달라도 HTTP 멱등성이 성립할 수 있습니다. 실제로 문제인 기록은 **존재하는 임시파일 삭제의 403과 이후 남은 조회 상태**입니다. 동일 응답 보장, 최종 상태, 실제 물리 삭제·보존은 별도 계약으로 정합니다. [S-API:486](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:486), [S-API:566](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:566)

“20,000자 요청이 받아들여짐”은 그 크기가 거부되지 않았다는 근거입니다. 무한한 입력 길이·무제한 속도가 허용된다는 증거는 아닙니다. rate-limit 헤더가 보이지 않았다는 기록도 서버에 어떤 제한도 없다는 뜻이 아닙니다. 우리 입력·자료·출력·시간·호출 한도는 명시하고 실제 경계 사례로 확인합니다. [S-API:614](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:614), [S-API:1549](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:1549), [S-API:1604](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:1604)

## 9. 첨부 준비·접근·삭제는 다른 상태입니다

연구는 업로드 URL→PUT→complete→isParsed=true를 확인했지만, 첨부를 포함한 질문의 실제 문맥 사용은 성공하지 못한 사례를 남겼습니다. 문서 업로드 completed 후 검색 결과에 accessDenied=true와 빈 본문이 온 사례도 있습니다. “파일이 준비됨”과 “이 채널·Agent가 내용을 읽어 답할 수 있음”은 다른 완료 조건입니다. [S-API:1384](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:1384), [S-API:1426](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:1426), [S-API:304](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:304)

삭제 실패의 실제 원인은 채널·폴더 권한, 처리 지연, 문서 계정 매핑 등 가설로 남아 있습니다. 이를 STORM 전체 권한 체계의 실패나 고객 개인정보 사고로 확정하지 않습니다. 당시 계정의 관찰과 미확인 원인으로 한정합니다.

우리 파일·지식 계약은 upload accepted, object stored, parse finished, access verified, indexed/searchable, model referenced, deletion requested, active reads blocked, physical/copy retention을 구분해야 합니다. 02의 권한 있는 원문 참조와 07의 fixture·knowledge snapshot에는 해당 준비 상태·유효 권한이 연결돼야 합니다. 삭제는 원문·검색·캐시·checkpoint·평가 사본의 보존 조건과 실제 완료 범위를 표시합니다.

**수용 기준:** 파싱 완료지만 접근 거부, 문맥 누락, 키 교체, 연결 해제, 삭제 접수 뒤 잔여 사본, 만료된 URL을 시험합니다. 업로드나 삭제 API의 2xx만으로 문맥 사용·모든 사본 삭제를 완료 처리하지 않습니다. 재현에는 합성 파일을 사용하며 고객 원문을 다시 외부로 보내지 않습니다.

## 10. 아키텍처와 telemetry의 확정 수준

### 10.1 관찰된 표면과 추정한 내부를 분리합니다

| 항목 | 관찰 가능한 것 | 이 자료로 확정할 수 없는 것 |
|---|---|---|
| Stargate | 콘솔·외부 API가 같은 호스트를 호출 | 단일 프로세스·DB·BFF의 정확한 구현 |
| Cybros·Carrier·Pylon | 공개 문서의 이름·계약 문장과 일부 오류 경로 | 별도 서비스·저장소 구조·실제 이행 완료 |
| OpenGateway | og 응답 ID, provider·routing 로그 | 모든 모델의 배포 위치·고객별 BYOK·국내 고정 |
| Arbiter | 별도 호스트의 knowledge-proposals 폴링 기록 | 입력에 대화가 포함되는지·자동 개선 반영 여부 |
| executor·DocGen | 노드 결과·오류명·문서 생성 산출물 | 별도 배포 단위·큐·전체 장애 전파 |
| Parse | 별도 공개 호스트·문서와 플랫폼 내부 parserType | 두 경로가 같은 엔진·GPU·크레딧을 쓰는지 |
| 검색 | 청크·확장 설정·검색 결과 | 벡터 DB·임베딩 서빙·하이브리드 구현 |

근거: [S-ARCH:5](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/arch.txt:5), [S-ARCH:37](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/arch.txt:37), [S-ARCH:57](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/arch.txt:57), [S-ARCH:214](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/arch.txt:214), [S-ARCH:291](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/arch.txt:291), [S-SOURCE:617](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/sources.txt:617)

ID 종류·오류 형식·호스트의 차이는 경계의 단서입니다. 마이크로서비스 개수, 독립 DB 개수, Kubernetes·GPU 용량이나 온프렘 제공 가능의 충분한 증거가 아닙니다. 우리 Odoo·worker·executor·raw·Factory 경계는 업무 책임과 실제 배포 조건으로 결정합니다. 추정된 STORM 구성요소 이름에 맞춰 새 서비스를 추가하지 않습니다.

### 10.2 telemetry는 실행 근거와 다른 목적일 수 있습니다

연구에는 Clarity, GA4의 사용자 속성, Sentry·Replay 관련 흔적이 기록돼 있습니다. 실제 질의 본문이 어떤 마스킹을 거쳐 전송됐는지, 전용·온프렘 환경에서 끌 수 있는지까지 확인한 기록은 아닙니다. telemetry가 있다는 사실을 무단 전송·현재 보안 사고로 단정하지 않습니다. [S-ARCH:268](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/arch.txt:268), [S-ARCH:295](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/arch.txt:295)

우리 플랫폼은 분석 telemetry, 업무 감사, 제품 trace, Factory trace를 목적·내용·보존·조회 권한별로 구분합니다. 고객사·점포 ID를 analytics 속성에 넣거나 session replay를 켜는 결정을 본 사례를 이유로 자동 채택하지 않습니다. 실제 API·worker 설정, 수집 목적지, 가림·종료 flush와 정확한 실행 trace 수신·내용 대조를 인수합니다.

원연구의 nodeExecutions·x_sionic 노출은 관측 가능성의 장점과 공개 응답 최소화의 필요를 함께 보여 줍니다. 모든 개발 trace를 점주·채널 클라이언트에 그대로 전달하는 설계를 채택하지 않습니다. CORS `*` 기록만으로 preflight·헤더·모든 인증·모든 브라우저 접근이 검증됐다고 확대하지도 않습니다. [S-API:372](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:372)

## 11. 모델 목록·가격·사용량의 역사값

### 11.1 노드 목록과 Act 선택은 달랐습니다

연구 화면의 노드 드롭다운 70개 목록에 Act가 선택한 일부 모델명이 없었고, 그 모델이 노드에 선택된 상태로 표시됐다고 기록돼 있습니다. **화면 목록과 실제 선택값의 불일치**는 관찰입니다. 물리적으로 두 개의 모델 카탈로그 DB가 있다는 결론은 추정입니다. 70개 모두 실행·권한·정책이 검증된 것도 아닙니다. [S-FEAT:1935](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/features.txt:1935), [S-FEAT:1958](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/features.txt:1958), [S-COV:143](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/coverage.txt:143)

우리 model profile·UI 선택 목록·compiler capability·실제 실행 adapter가 같은 registry와 정책을 참조해야 합니다. Factory가 자산을 개선하더라도 허용되지 않은 모델을 JSON에 넣어 우회하지 못하게 합니다. 오래된 모델로 고정한 Goal은 호환·허용을 검사하고 지원 종료 시 정확한 차단·이행 경로를 둡니다. 자동 fallback은 자료 처리 목적지·권한·사용량 정책을 바꾸는 동작으로 평가합니다.

### 11.2 가격·토큰·페이지를 섞지 않습니다

가격 본문은 10월 25일 콘솔과 7월 수정 문서를 대조한 역사 자료입니다. 월 65만~650만원 등의 표, 제공 토큰·누적 페이지·초과 단가를 11월 6일 현재 견적으로 재사용하지 않습니다. Trial 업로드가 동작했다는 사실과 계약·플랜 표의 제공 범위도 구분합니다. [S-PRICE:6](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/pricing.txt:6), [S-PRICE:88](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/pricing.txt:88)

연구는 dashboard의 테스트 포함 집계와 청구 토큰의 테스트 제외 집계가 다르다고 기록합니다. 공개 Parse의 별도 크레딧 가격도 플랫폼 플랜과 다른 문서 설명입니다. 어느 플랜이 실제 어떻게 청구됐는지 이번 분석에서 추가 확인하지 않았습니다. [S-FEAT:1614](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/features.txt:1614), [S-FEAT:2055](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/features.txt:2055)

“제공 토큰÷한 질문 약 17k”의 질의 수는 특정 템플릿·샘플의 계산입니다. 월 처리량·서비스 이용 보장·전체 고객 비용이 아닙니다. 후속 stream 두 호출도 같은 질문에 라운드·토큰이 달랐으므로 평균 한 개를 상수로 구현하지 않습니다. 노드·라운드의 부모 합계와 자식 사용량을 이중 합산하지 않습니다. [S-API:1550](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/api.txt:1550), [S-FOLLOW:3233](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:3233), [S-FOLLOW:4148](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:4148)

우리 설계에는 비용의 reported·estimated·unavailable, 실제 모델 ID, profile·가격 기준일, 입력·출력·캐시·재시도·대기·개발·평가를 구분하는 측정을 유지합니다. 금액 미제공은 0원이 아니고, 토큰 제한은 강제 금액 상한이 아닙니다.

## 12. 채택·개선·제외와 설계 연결

| ID | 판단 | 이번에 확인한 근거 | 우리 설계의 연결·후속 보완 | 인수 기준 |
|---|---|---|---|---|
| API-A01 | 채택 | UI와 API 표현 차이, ID 정밀도 | 02 공개 ID·adapter, 07 schema·컴파일 manifest | 왕복 의미·큰 ID·선행 0 보존 |
| API-A02 | 개선 | 기본값·무시 옵션·SDK 호환 차이 | 02 명시적 schema·오류, 07 설정 유효성 | 무효·미지원 인자 조용한 통과 없음 |
| API-A03 | 채택 | 배포 이력의 agent/workflow 대응 | 05 자산·artifact·대상별 적용 기록 | 실제 실행 version·hash와 후보 일치 |
| API-A04 | 개선 | 롤백이 Dev를 복원하지 않음 | 05 새 복귀 Operation, 07 초안 복원 분리 | 초안·배치·진행 Goal·원장 범위 각각 확인 |
| API-A05 | 개선 | 첨부 prepared와 실제 읽기 실패 | 02 파일·자료 상태, 07 fixture/knowledge | parse·access·문맥 사용·삭제 각각 평가 |
| API-A06 | 채택 | task·trace·노드 사용량의 연결 | 02 참조·영수증, 05 실행 근거 연결 | 정확한 ID로 내용·원장·화면 대조 |
| API-A07 | 개선 | final_result 뒤 결과 metadata 도착 | 02 run/Operation/Goal 구분, UI projector | transport 종료로 업무 성공 선언 없음 |
| API-A08 | 개선 | 내부 경로·노드 메모가 응답에 포함 | 02 error·출력 최소화, 운영 trace 권한 | 금지 필드·타 고객 존재·키 노출 없음 |
| API-A09 | 개선 | 모델 목록과 실제 선택값 불일치 | 07 registry·compiler, 05 profile 변경 평가 | UI·게시·실제 adapter의 허용 모델 일치 |
| API-A10 | 제외 | 물리 아키텍처는 추정 | 기존 Odoo·worker·Factory 구조 유지 | 근거 없이 STORM 서비스·GPU 복제 안 함 |
| API-A11 | 제외 | 범용 Function·API 노드의 외부 실행 | 07 허용 노드·등록 도구 경계 유지 | 임의 코드·URL·credential 전달 불가 |
| API-A12 | 제외 | telemetry·가격·모델은 당시 조건 | 05/운영 정책과 현재 계약 확인 | 추적 자동 활성화·역사값 견적 사용 없음 |

이 표는 현재 상세 설계를 수정했다는 기록이 아닙니다. 채택 항목은 이미 있는 계약과의 정합성 확인이며, 후속 보완은 설계 반영과 구현·실행 인수가 따로 필요합니다. STORM 노드·REST 경로·오류·SSE 이름을 우리 API의 공개 계약으로 복사하지 않습니다.

## 13. 후속 실행 전에 남길 게이트

1. **원연구 증거 연결:** 본문·가림 호출 기록·화면·후속 실험의 날짜와 관찰 수준을 유지합니다. 더 오래된 카드 상태가 후속 결과를 덮지 않게 합니다.
2. **실제 STORM 연동 선택 시:** 계정·플랜·키 범위, 동작 버전, 정확한 API·첨부·삭제·지원 모델·현재 가격을 별도로 확인합니다. 이번 작업은 그 연동을 선택하거나 실행한 것이 아닙니다.
3. **우리 플랫폼 구현 시:** 02·05·07의 정상 제작·게시·배치·실행·복원 경로를 실제 저장과 API로 연결하고 위 인수 기준을 시험합니다.
4. **운영 주장:** 실제 trace 수신·내용·원장·화면·배포·경보 수신의 확인 전에는 운영 완료·모든 조건 지원으로 표현하지 않습니다.

이번 분석에서는 연구 본문을 읽고 계약·관찰·추정을 구분했습니다. 모델·계정·실제 STORM API·외부 변경은 실행하지 않았고 기존 설계 파일도 수정하지 않았습니다.
