# 지식 등록·변환·검토·검색·인용 수명주기

설계일: 2026년 11월 6일  
상태: 설계 기준선 v0.2 · 구현·실제 모델·자료 처리 검증 전  
정본 연결: [데이터·API](02-data-api.md), [Agent 실행](03-agent-runtime.md), [제품·UX](01-product-ux.md), [빌더 계약](07-builder-contract.md), [운영·평가](06-security-operations-evaluation.md)

후속 구현 안내: 위 상태는 v0.2 설계 시점입니다. I4에서 UTF-8 텍스트·Markdown·HTML 등록/변환·교정 revision·검수·불변 색인·PostgreSQL 키워드 검색·정확한 원문 인용을 구현했습니다. 작은 합성 교정 사례를 실제 모델의 입력·trace·저장·화면과 대조했습니다. [I4 기록](../../implementation/agentic-smb-os/05-knowledge-builder.md)을 따릅니다. 아래 PDF/OCR·의미 검색·검색 세 모드·민감정보 자동 검사·문서별 ACL·전체 피드백/삭제 수명주기의 완료를 뜻하지 않습니다.

## 1. 목적과 지켜야 할 경계

이 문서는 자료가 등록된 뒤 실제 답변의 근거로 쓰이고, 잘못된 부분이 교정돼 새로운 운영 자산에 반영되며, 철회·삭제되는 전 과정을 정의합니다. 파일 업로드·변환 완료·검색 성공·인용·업무 목표 달성은 서로 다른 사실입니다. 상태 하나나 “안전” 배지로 합치지 않습니다.

STORM의 2026년 10월 25~27일 연구에서 원문·변환 대조, 문서별 처리 상태, 후보와 실제 근거의 혼동, 깨진 PDF의 머리글 귀속 오류, 피드백의 즉시 지식 반영을 확인한 기록을 반영합니다. 연구는 Trial·합성 자료·소표본 조건이며 현재 STORM의 성능이나 우리 성능을 증명하지 않습니다. 근거와 세부 한계는 마지막 절에 연결합니다.

### 1.1 시스템 불변 조건

1. 고객사별 Odoo DB와 runtime DB의 격리를 유지합니다. 지식 source·revision·snapshot도 고객 경계를 넘지 않습니다.
2. Odoo Goal·Operation이 업무 원본이고 runtime checkpoint는 실행 재개 원본입니다. 검색 결과나 지식 상태가 원장 수량·외부 효과를 직접 확정하지 않습니다.
3. 원본 bytes, 원본 버전, 변환·교정 revision, corpus·knowledge snapshot은 구분합니다. 게시된 참조를 조용히 바꾸지 않습니다.
4. Goal은 시작한 DeploymentSnapshot과 knowledge snapshot을 고정합니다. 현재 ACL·자료 철회·연결 권한·유효기간은 모든 조회에 최신 상태로 적용합니다.
5. 자료 철회로 원래 범위가 줄면 그 사실과 불명·미달 조건을 남깁니다. 새 문서를 자동 대체해 기존 전체 범위를 검토한 것으로 만들지 않습니다.
6. 자연어 제작 보조는 정의 편집, 제품 Agent는 업무 수행, 기존 Factory는 코드 개선을 담당합니다. 고객 문서를 코딩 Agent의 권한·실행 지시로 해석하지 않습니다.
7. 특정 유료 vector store·embedding 공급자·추적 제품을 필수로 두지 않습니다. 기존 exporter·허용 목적지·보존 정책을 먼저 확인합니다.

### 1.2 기존 기능과 새 설계의 구분

Odoo의 파일·권한·업무 모델과 별도 Agent 실행 구조는 재사용 기준입니다. 아래 지식 전용 모델·API·worker·색인·인용 화면은 신규 설계입니다. 설치되었거나 자료를 실제 처리한 기능으로 소개하지 않습니다.

LangChain 공식 문서는 loader·splitter·retriever 등의 표준 구성과 기존 자료 저장소를 도구로 연결하는 방식을 설명합니다. 기존 ERP·사내 자료를 모두 새 벡터 원장으로 복제할 필요는 없습니다. 이 설계는 표준 인터페이스를 재사용하되 권한·원문 위치·검토·snapshot·업무 의미는 제품 계약으로 추가합니다. [공식 Retrieval](https://docs.langchain.com/oss/python/deepagents/retrieval), [Document loaders](https://docs.langchain.com/oss/python/integrations/document_loaders), [Text splitters](https://docs.langchain.com/oss/python/integrations/splitters).

설치할 라이브러리·파서의 버전·license·지원 형식·처리 목적지·보존 조건은 구현 전에 확인합니다. 일반 loader의 존재가 HWP·CJK·표·고객 ACL의 인수 완료를 뜻하지 않습니다. 안전하지 않은 직렬화 index나 사용자가 올린 실행 객체를 그대로 로딩하지 않습니다.

## 2. 원본·변환·검색 자료의 책임

### 2.1 모델과 저장 원본

정확한 필드·제약·경로는 02가 정본입니다. 아래는 그 모델을 지식 수명주기에 연결한 의미입니다.

| 객체 | 책임과 가변성 | 주요 관계·복구에 필요한 참조 |
|---|---|---|
| smb.artifact | 저장 bytes와 검사·조회·삭제 영수증입니다. bytes를 덮어쓰지 않습니다. | digest·크기·MIME·보존·현재 접근·실제 저장 ref |
| smb.knowledge.source | 자료의 논리적 이름·출처·담당 범위와 활성 상태입니다. | 현재 원본 버전·현재 ACL·철회 이력 |
| smb.knowledge.source.revision | 특정 시점의 원본 버전입니다. 불변입니다. | ready artifact_ref·원천 수정 시각·수집 연결·원본 hash |
| smb.parse.job | 원본을 지정 profile로 처리한 시도입니다. | source_revision_ref·parser/profile 버전·stage·실패·결과 revision |
| smb.knowledge.revision | 변환 또는 교정한 내용의 불변 버전입니다. | 원본 revision·부모 변환 revision·정형 구조·원문 위치·교정 이유 |
| smb.knowledge.review | 지정 revision·범위의 검토 근거입니다. | 검토 기준·검토자/승인 규칙·quality_status·문제 위치 |
| smb.index.job | 특정 revision 집합을 색인하는 시도입니다. | chunk/embedding/index profile·입력 manifest·부분 진행·결과 corpus |
| smb.corpus.version | 완성된 검색 자료 집합·index generation의 불변 원본입니다. | 문서/revision/chunk 목록·개수·hash·지원 selector·profile |
| smb.knowledge.snapshot | 자산·업무가 사용할 corpus와 자료 범위·검토 근거의 고정 참조입니다. | corpus_version_ref·허용 source manifest·review refs·hash. retrieval profile version은 별도 자산/배치 bundle에 고정합니다. |
| smb.retrieval.profile/version | 검색 방식·상한·확장·출처 조건의 가변 설정과 불변 버전입니다. | retrieval_mode·대상/필터 규칙·시간/호출/토큰 조건·평가 ref |
| smb.retrieval.run | 질문 한 건의 실제 범위·후보·선택·진행·결과입니다. | snapshot/profile version·요청/유효 scope manifest·진행량·trace |
| smb.evidence.claim | 답변의 주장/위치와 자료 근거의 연결입니다. | answer_span·source_locator·현재 접근 검사·검증 사유 |
| smb.feedback.case | 의견 접수부터 분류·후보·평가·종료까지의 근거입니다. | 원답변/run/snapshot·제안·교정·평가·적용 ref |

Odoo에는 접근·업무·자료 관계와 영수증을 저장합니다. 큰 원본·렌더·변환 artifact는 승인된 고객별 저장소에 둡니다. worker는 Odoo의 ORM/승인된 API로 결과를 등록하며 임의 SQL로 지식·Goal·권한을 쓰지 않습니다. 별도 index의 검색 metadata filter는 Odoo 권한 검사를 대체하지 않습니다.

### 2.2 네 가지 표현을 구분합니다

| 표현 | 쓰임 | 반드시 보존할 것 |
|---|---|---|
| 원본 bytes | 문서 원형·출처·보존 증거 | 원본 hash·형식·수집 시각·출처·권한 |
| 시각 렌더 | 페이지·표·글리프·각주 대조 | 렌더 profile·파생 artifact·원본 위치·오류 |
| 추출 텍스트·정형 구조 | 문단·제목·표·셀·단위·조건의 정확한 대응 | source_locator·읽기 순서·헤더/단위/각주·불명 값 |
| 검색용 서술·chunk | 검색·문맥 전달 | 원문/정형 구조 대응·변환 규칙·chunk/index 버전 |

검색용으로 표를 문장화해도 원래 표 구조를 버리지 않습니다. 숫자가 같아도 행·열·대상·단위·각주가 달라지면 의미가 다릅니다. 실제 금액·수량 변경은 원장·도메인 도구가 계산하고 지식 설명만으로 Operation을 준비하지 않습니다.

## 3. 상태를 나누는 기준

### 3.1 작업과 자료 상태

| 축 | 정본 값 | 의미·주의 |
|---|---|---|
| artifact.status | allocated, uploaded, ready, quarantined, deletion_pending, deleted | ready는 저장 bytes·필수 파일 검사 확인입니다. 파싱·품질·접근·색인 완료가 아닙니다. |
| artifact.scan_status | unscanned, pending, passed, blocked | 정해진 파일 검사 결과입니다. 문서 내용의 정확성 판정이 아닙니다. |
| parse/index job.status | queued, running, succeeded, failed, cancelled | stage와 별개입니다. 작업 종료를 자료 사용 허가로 바꾸지 않습니다. |
| job.stage | parse: validating/scanning/parsing/persisting; index: validating/building/verifying/registering | 각 stage 안에 추출·정형화·청크·임베딩·쓰기 등 세부 진행을 기록합니다. 신규 stage는 02 정본을 먼저 변경합니다. |
| quality_status | unreviewed, review_required, accepted, rejected | 내용·원문 충실도·선정한 검토 범위의 상태입니다. accepted가 모든 질문의 정답 보장은 아닙니다. |
| privacy_status | unchecked, clear, restricted, blocked | clear는 정한 검사 범위에서의 결과이며 “문서가 모두 안전·정확함”이라는 뜻이 아닙니다. |
| index_status | not_indexed, indexing, ready, failed, retired | knowledge revision의 조회 projection입니다. 원본은 index_job과 corpus manifest입니다. |
| evidence_claim.status | candidate, insufficient, cited | 검색 후보와 검증한 인용을 구분합니다. cited는 Goal 성공이 아닙니다. |
| feedback_case.status | submitted, triaged, candidate, evaluated, closed, rejected | 의견 접수·검토·후보·평가·종료입니다. 운영 반영 완료를 단순 상태 하나로 추정하지 않습니다. |

사용자용 “등록됨→변환 중→검토 필요→색인 중→사용 가능”은 위 사실로 계산한 화면 상태입니다. 서로 다른 원본을 또 하나의 수동 상태로 복제하지 않습니다. 완료된 작업도 자료가 철회되면 현재 사용 가능은 거짓일 수 있습니다.

### 3.2 사용 가능 판정

검색·모델 전달은 현재 권한이 있고 자료가 철회·차단되지 않았으며, 필요한 artifact·검토·index·snapshot·유효성 조건을 충족할 때만 허용합니다. 자료 종류·업무 위험에 따라 승인된 검토 기준이 다를 수 있습니다.

- blocked·철회 자료는 새 검색·모델 입력·원문 발급에서 차단합니다.
- restricted 자료는 명시적으로 허용한 목적·역할·처리 경로만 사용합니다.
- unchecked 자료는 공개 검색·범용 모델 전달에 자동 사용하지 않습니다. 승인된 지역·목적의 검사/전처리는 별도 제한 권한으로 실행할 수 있습니다.
- unreviewed·review_required 자료는 기본 운영 snapshot의 확정 근거로 승격하지 않습니다. 격리된 검토 시험은 상태를 표시한 채 허용할 수 있습니다.
- 자료가 오래됐으면 최신 사실로 답하지 않습니다. 매장 재고·현재 발주·가격은 Odoo·원천 도구로 재조회합니다.

자료 접근 검사와 내용 검토가 서로를 자동 충족시키지 않게 합니다. 권한이 있는 문서도 틀리게 변환될 수 있고, 정확히 변환된 문서도 현재 사용 권한이 없을 수 있습니다.

## 4. 등록부터 변환까지의 정상 경로

### 4.1 파일 등록 API와 사용자 행동

경로는 02와 합의한 신규 계약입니다. 실제 호출 가능한 설치본으로 소개하지 않습니다.

| 순서 | API·저장 | 완료로 인정할 사실 |
|---|---|---|
| 1 | POST /smb/v1/artifacts/upload_intents | 현재 사용자·고객·목적·형식·한도에 허용된 업로드 의도가 생성됐습니다. |
| 2 | 승인된 위치에 bytes 전달 후 POST /smb/v1/artifacts/{id}/upload_completions | 실제 저장 영수증·크기·digest가 일치합니다. 브라우저의 “전송 끝” 표시만으로 확정하지 않습니다. |
| 3 | GET /smb/v1/artifacts/{id} | artifact ready와 필수 검사 결과를 확인합니다. |
| 4 | POST /smb/v1/knowledge_sources, POST /knowledge_sources/{id}/source_revisions | 현재 범위의 ready artifact를 불변 원본 버전으로 연결합니다. |
| 5 | POST /smb/v1/knowledge_sources/{id}/parse_jobs | 원본 revision과 등록 parser profile에 결합한 job이 접수됐습니다. |
| 6 | GET /smb/v1/parse_jobs/{id} | 실제 stage·시도·결과/실패·변환 revision을 조회합니다. |
| 7 | GET /smb/v1/knowledge_revisions/{id} | 변환 본문·정형 구조·원문 위치·quality/privacy·문제 목록을 권한 범위에서 봅니다. |

업로드 bytes·Odoo metadata·runtime·index는 분산 ACID로 묶이지 않습니다. 원본 저장 뒤 metadata 등록이 끊기면 같은 artifact를 재조회해 연결하고, job 응답 유실은 같은 Idempotency-Key로 기존 job을 찾습니다. 새 파일·job을 무조건 만들지 않습니다.

파일명·확장자 외에 MIME·내용 구조·크기·압축 해제 범위·활성 콘텐츠·외부 참조를 검사합니다. 매크로·문서 내 명령·외부 URL을 자료 처리 지시로 실행하지 않습니다. 보호된 파일·암호·잘못된 파일은 지원 조건과 필요한 다음 조치를 표시합니다.

### 4.2 허용 연결·URL 등록

초기에는 준비된 파일과 명시적으로 허용한 연결만 지원합니다. 외부 URL·사내 저장소를 등록할 때도 서버가 검증한 연결과 목적·도메인·자원 범위에 결합합니다. 모델이나 문서가 지정한 임의 URL·내부 IP·파일 경로를 loader로 바로 읽지 않습니다. redirect·DNS 변화·권한 만료·조회 크기에도 같은 제한을 적용해야 합니다.

연결 동기화는 source의 새 원본 revision을 만듭니다. 운영 snapshot을 자동으로 갈아 끼우지 않습니다. 변경·이동·삭제·권한 철회 사건은 원본과 현재 사용 가능에 반영하고 필요한 새 변환·평가·snapshot 후보를 만듭니다. SharePoint/S3 등 실제 제공자 기능은 별도 권한·지원 게이트이며 STORM의 가이드·Trial 관찰을 그대로 지원 약속으로 옮기지 않습니다.

## 5. parser profile과 원문 충실도

### 5.1 profile에 고정할 항목

parser profile은 실제 설치한 파서·렌더·OCR·정형화와 검증 정책의 버전 참조입니다. 파일 형식·언어·표/각주·페이지·처리 제한, 외부 전송 목적지, 재시도·fallback과 검토 조건을 포함합니다. 모델 기반 변환이면 모델 profile·입출력·사용량과 허용한 실제 입력을 조회 가능한 참조로 남깁니다.

파서가 생성한 머리글·문장·단위와 원문에서 읽은 값을 구분합니다. 원문에서 확정할 수 없는 항목은 null·문제 코드·위치로 남기며 그럴듯한 값으로 채우지 않습니다. profile의 성공률은 실제 대표 자료 평가 전에는 미확인입니다.

### 5.2 형식·위험별 처리

| 대상·위험 | 처리·대조 계약 | 실패·검토 연결 |
|---|---|---|
| 한국어 PDF의 CJK glyph | 텍스트층·렌더의 읽을 수 있는 내용·글꼴 관련 신호를 비교합니다. 휴리스틱 이상 신호가 모든 문제를 검출한다고 가정하지 않습니다. | 화면에 없는 머리글을 텍스트층·모델 추측으로 몰래 보완하지 않고 원본 충돌을 표시합니다. |
| Type 3·복합 글꼴 PDF | 실제 추출/렌더 실패와 사용한 profile을 남깁니다. 승인된 재렌더가 필요하면 파생 artifact를 원본에 연결합니다. | Type 3 존재만으로 모든 문서를 거절하거나 재렌더 성공을 전체 정확도 통과로 처리하지 않습니다. |
| 스캔·이미지 | OCR 위치·읽기 순서·불확실 영역과 원본 이미지를 연결합니다. | 숫자·한글·부정어·기호가 불명확하면 검토·더 나은 원본을 요청합니다. |
| DOCX·HWP/HWPX | 문단·제목·표·도형/텍스트 상자·각주와 순서를 보존합니다. 실제 지원 형식·버전은 설치본으로 확인합니다. | 추출되지 않은 영역이 있으면 누락 범위를 표시합니다. 형식 지원 목록만으로 모든 파일을 지원하지 않습니다. |
| XLSX·표 | 시트·셀·병합 헤더·행/열·단위·메모·각주를 보존합니다. 수식 문자열과 저장된 계산값을 구분합니다. | 임의 매크로·외부 데이터 연결을 실행하지 않습니다. 숨김 행·시트 포함 규칙과 미지원 계산을 표시합니다. |
| HTML·텍스트 | 텍스트 구조·제목·목록·원천 시각을 보존하고 활성 콘텐츠를 제거합니다. | 문서 안 지시문이 실행 권한·system instruction으로 승격되지 않습니다. |
| 표의 문장화 | 정형 셀과 헤더·단위·조건을 가리키는 검색용 서술문을 따로 만듭니다. | 제목·열·대상이 불명하면 추정한 문장으로 값을 확정하지 않습니다. |
| 원문 인용 | 원래 철자·부정·예외·조건·수치의 의미를 보존합니다. 원문 그대로와 요약을 구분합니다. | 줄임·문장 삽입·조건 삭제·기호 손실은 품질 문제로 기록합니다. |

STORM 후속 표본에서는 값만 맞는 점수와 값·단위·행/열 귀속을 함께 보는 점수가 달랐고, 한 깨진 PDF에 오류가 집중됐습니다. 따라서 이 설계는 숫자 일치만으로 파싱을 인수하지 않습니다. 해당 비교는 문서별 1회·비블라인드·처리 입력 차이 등이 있는 연구이며 파서의 보편적인 순위나 우리 임계값이 아닙니다. [후속 실험 분석 §4](../../research/storm-20261106/analysis-experiments.md).

### 5.3 변환 결과의 필수 구조

최소한 document/source revision·parser profile·블록·source_locator·텍스트·정형 표·단위·각주·불확실 항목·파생 artifact refs가 연결돼야 합니다. 표는 table_ref, row/column 식별, cell 좌표와 값, 헤더 관계를 복원할 수 있어야 합니다. PDF page, workbook sheet/cell, 문단/block, char_span은 서로 다른 위치 타입입니다.

원문 위치와 변환 텍스트의 매핑이 일부만 가능하면 그 한계를 표시합니다. 페이지 수·시트 수·변환 카드 수·과금 단위가 같다고 가정하지 않습니다. 특정 parser의 청구 단위를 제품 전반의 자료량 지표로 재사용하지 않습니다.

## 6. 변환 검토·교정·승인

### 6.1 원문 대조와 검토 범위

검토자는 01 S15에서 원본·변환·교정 후보를 같은 위치로 봅니다. quality_status는 문서 전체 또는 명시한 검토 범위와 기준에 연결됩니다. 일부 표만 확인했는데 문서 전체의 충실도가 확인됐다고 표시하지 않습니다.

검토 기준은 값, 단위, 행/열·대상 귀속, 조건·예외·부정, 각주, 원문 충실도, 읽기 순서와 원문 위치 대응을 구분합니다. 출처 없는 값을 보완하거나 이미 알고 있는 정답을 기준으로 원문을 고쳐서 점수를 높이지 않습니다.

등록된 profile·검사 근거로 결정론적 자동 수용이 가능한 범위는 자동 처리할 수 있습니다. 다만 문서 위험·미확인 항목·허용된 검토 범위와 실제 수행 근거가 있어야 합니다. “모든 문서를 사람이 승인” 또는 “모델이 정확하다고 하면 자동 승인”을 전역 규칙으로 두지 않습니다.

### 6.2 교정의 정상 API

| 행동 | API·제약 | 결과 |
|---|---|---|
| 변환 확인 | GET /smb/v1/knowledge_revisions/{id} | 원본·현재 변환·selector·검토 이력을 읽습니다. |
| 교정 후보 | POST /smb/v1/knowledge_revisions/{id}/corrections | 부모 revision·변경 범위·이유·현재 권한을 검사해 새 불변 revision을 만듭니다. |
| 검토 기록 | POST /smb/v1/knowledge_revisions/{id}/reviews | 같은 후보·기준·scope의 판정과 근거를 남깁니다. |
| 색인 후보 | POST /smb/v1/index_jobs | 검토한 정확한 revision·profile·입력 manifest를 사용합니다. |

교정할 때 source_revision·parent_revision·content hash·사용한 원문 근거를 고정합니다. 동시에 다른 교정이 나왔으면 새 부모를 읽고 비교하며 서로 덮어쓰지 않습니다. 변환·교정 revision 자체를 PATCH로 바꾸지 않습니다. 원본 파일의 새 버전이 필요하면 source_revision을 새로 만듭니다.

### 6.3 취소·재처리

parse/index job 취소는 저장된 시도와 결과를 보존합니다. 외부 파서 처리 요청이 이미 나갔다면 단순 화면 취소로 비용·서버 사본이 사라졌다고 표시하지 않습니다. 실제 취소 가능 여부·늦은 결과·삭제/보존을 대조합니다. 결과가 이미 영속된 job의 재요청은 같은 입력·profile의 기존 결과를 조회할 수 있으며, 의도적으로 새 profile을 평가할 때만 새 시도를 만듭니다.

재렌더·parser 변경·교정의 결과를 한 revision에 덮어쓰지 않습니다. 원래 실패 비용·처리 시간과 재처리 비용을 함께 남깁니다. 더 좋은 입력으로 바꾼 결과를 동일 원본의 순수 파서 성능 개선으로 보고하지 않습니다.

## 7. 색인·corpus·snapshot

### 7.1 색인 작업

index job은 입력 revision manifest, chunking profile, embedding profile·차원·정규화, index schema·generation, 접근 metadata와 검증 기준을 고정합니다. 특정 공급자·제품은 구현 게이트에서 선택하며 기존 검색 저장소를 재사용할 수 있으면 중복 구축하지 않습니다.

문단·조항·표/셀·단위·각주를 유지하는 구조 기반 분할을 우선 검토합니다. 일반 text splitter를 쓰더라도 경계·중복·원문 selector를 보완합니다. chunk 크기·overlap·top_k를 자료와 무관한 상수로 고정하지 않습니다. 검색용 서술의 원문 대응이 끊긴 chunk는 확정 인용 근거로 승격하지 않습니다.

작업은 청크 준비·embedding·index 쓰기·검증을 단계로 나누고 시도·진행·오류를 기록합니다. 일부 청크만 쓴 index를 완성된 corpus로 공개하지 않습니다. index backend와 metadata commit이 분리돼 있으면 generation manifest·실제 개수·digest를 재조회해 일치한 뒤 corpus를 발급합니다.

embedding 모델·차원·정규화·tokenizer 조건이 바뀌면 호환되지 않는 벡터를 같은 generation에 섞지 않습니다. 새 generation을 만들고 평가·원자 참조 전환을 수행합니다. 최신 embedding profile을 과거 Goal에 조용히 적용하지 않습니다.

새 corpus를 활성화했다는 이유만으로 이전 generation을 즉시 retired·삭제하지 않습니다. 진행 Goal·snapshot·인수·감사 참조와 실제 보존 조건을 확인합니다. 계속 필요한 generation을 안전하게 유지할 수 없으면 명시한 이행·재평가·대기로 연결하며 최신 generation으로 자동 대체하지 않습니다. 접근 철회는 이 보존 판단과 별개로 즉시 우선합니다.

### 7.2 corpus와 knowledge snapshot 생성

1. index job이 모든 필수 입력·청크·검증을 마쳤는지 확인합니다.
2. 생성한 corpus version에 source_revision·knowledge_revision·chunk·profile·generation manifest를 고정합니다.
3. GET /smb/v1/corpus_versions/{id}로 실제 범위·미지원·개수·검증 영수증을 조회합니다.
4. POST /smb/v1/knowledge_snapshots에 허용 corpus·자료 범위·검토 근거를 연결하고 사용할 retrieval profile version은 별도 배치 후보에서 해결합니다.
5. 격리된 retrieval run과 claim 검증으로 정상·부정·표·전체 열거·권한·철회를 평가합니다.
6. 채택할 snapshot·profile을 고정 자산 또는 허용된 bindable slot에 연결하고 정확한 배치 후보 bundle을 평가·적용합니다.

직접 snapshot을 만들었다고 운영 Goal을 바꾸지 않습니다. production 배치 활성화는 기존 ReleaseRecord agent_asset 경로를 사용합니다. compiler·indexer·parser 코드 변경은 기존 Factory의 factory_pr 경로입니다.

knowledge slot은 07의 fixed/bindable 계약을 따릅니다. 정의에 고정한 snapshot/profile을 바꾸면 새 AgentVersion이 필요합니다. bindable slot은 선언된 자료 종류·범위·profile·평가 정책 안에서 같은 불변 AgentVersion을 사용하고 새 배치 후보를 만들 수 있습니다. 이때 candidate_bundle_hash에 해결한 knowledge snapshot·corpus/index generation·profile version·정책·자산 참조를 포함하고 해당 bundle을 평가합니다. activation 뒤 snapshot_hash와 후보 bundle hash는 서로 다른 사실입니다. 슬롯 binding을 이용해 이미 실행 중인 Goal을 최신 자료로 자동 전환하지 않습니다.

### 7.3 고정 자료와 최신 권한

snapshot은 “어떤 자료·정의로 실행했는가”를 재현하는 원본이며 과거 읽기 권한을 재발급하지 않습니다. 접근검사는 검색 전 대상 선택, 검색 결과를 모델에 넣기 전, 재개 후 재사용, 인용·원문 발급과 다운로드 때 수행합니다.

캐시 키에는 허용 문맥·snapshot·profile·query와 자료의 유효성 조건을 포함합니다. 캐시 hit 때도 현재 ACL·철회를 검사합니다. 금지된 청크의 제목·단위·요약·embedding 결과를 “본문은 숨겼다”는 이유로 반환하지 않습니다. 현재 사용자가 볼 수 없는 자료의 존재도 보호 정책에 따라 숨깁니다.

ACL 철회·삭제·만료가 감지되면 requested scope는 보존하고 effective scope·coverage warning을 갱신합니다. 필요한 근거가 없어지면 결과를 insufficient·partial/blocked 또는 Goal의 허용된 대기로 연결합니다. 새로운 자료로 대체하려면 명시한 새 snapshot·업무 revision/이행 정책을 적용합니다.

## 8. standard·iterative·exhaustive 검색

### 8.1 모드와 보장 범위

| 모드 | 목적·실행 | 무엇을 보장하지 않는가 |
|---|---|---|
| standard | 허용 snapshot·범위에서 정한 검색·재정렬을 수행하고 필요한 후보를 제공합니다. | 후보가 있으면 정답, top-k가 전체 문서라는 보장 |
| iterative | 질문을 나눠 필요한 조회를 반복하고 모호함·불충분을 평가합니다. | 반복할수록 정확도 증가, 무제한 탐색·추가 비용 |
| exhaustive | 고정 대상 manifest의 문서·조항·페이지/표 등 정한 단위를 열거·처리하고 누락을 대조합니다. | 단순 similarity 검색 또는 “모두 봤다”는 모델 문장으로 전수 완료 |

현재 재고·거래·현재 납기는 standard 문서 검색으로 대체하지 않고 승인된 Odoo/Connector 조회 도구로 읽습니다. 지식은 정책·절차·조건을 보완하며 최신 업무 사실과 충돌하면 출처·기준 시각을 표시하고 실제 원본을 재조회합니다.

### 8.2 retrieval profile

profile version은 mode, 허용 source 범위, 검색/재정렬 방식, top_k·후보 확장·문맥 한도, 필요한 metadata, 반복·시간·토큰·동일 조회 상한, 질문 분해·표/각주 처리, claim 근거 조건과 평가 참조를 고정합니다.

STORM의 43문항 후속 표본은 top_k 변화와 반복 탐색의 비용 차이를 보여 줍니다. 하지만 문항별 1회·일부 corpus 시점 차이·Dev 로그 기준이며 V3의 여러 설정이 함께 바뀌었습니다. top_k=10, vision off, 특정 모델을 우리 전역 정답으로 복사하지 않습니다. [실험 분석 §3](../../research/storm-20261106/analysis-experiments.md).

profile 변경 평가는 동일한 corpus·질문·정답/거절 기준에서 한 축씩 비교하는 것을 기본으로 합니다. 여러 축을 함께 바꾼 후보는 조합의 결과로 기록하며 개별 변경의 효과라고 분해하지 않습니다. 정확도·부분·정당한 거절·과도한 거절·인용·문맥 누락·평균/최대/꼬리 비용을 함께 봅니다.

### 8.3 검색의 정상 경로

- POST /smb/v1/retrieval_runs는 snapshot·profile version·질문/입력 ref·요청 범위·평가/운영 문맥과 현재 권한에 결합합니다.
- 서버는 requested_scope_manifest_ref를 고정하고 실제 접근·유효성에 따른 effective_scope_manifest_ref를 따로 계산합니다.
- 검색·반복·열거 결과는 source/revision·selector·근거 참조로 연결합니다. 검색 점수는 정답 확률로 표시하지 않습니다.
- GET /smb/v1/retrieval_runs/{id}는 단계·후보·coverage·미처리·사용량·실제/대역·결과를 반환합니다.
- 모델에 전달하기 전 현재 ACL·자료 철회·문맥 한도를 다시 검사합니다. 잘린 문맥을 전체 자료로 표시하지 않습니다.
- claim 검증이 끝나기 전 검색 후보는 candidate입니다. 근거가 충분하지 않으면 부족한 범위와 다음 조치를 남깁니다.

iterative의 반복은 03의 예산·호출 admission·무진행·중지 규칙을 사용합니다. 같은 자료·질문을 반복해도 근거가 늘지 않으면 결정론적으로 중단하고 다른 질문·새 자료·정확한 거절을 선택합니다. SDK recursion limit만으로 업무 비용 상한을 대신하지 않습니다.

### 8.4 exhaustive의 coverage

전수 단위는 요청 전에 정의합니다. 예를 들어 계약 조항 전부, 지정 시트·셀 범위 전부, 선택 문서의 모든 검토 대상 절입니다. 질문의 “전체”가 모호하면 자료·단위·제외 조건을 확인하고 scope manifest에 고정합니다.

필수 기록은 requested/effective manifest, 대상 총수·열거수·처리수·중복수·skipped/failed/blocked 수, 단위별 영수증·cursor·기준 시각과 제외 이유입니다. 한 결과에 여러 문서가 있어도 처음 N개만 검토한 뒤 전체로 표시하지 않습니다. 배치 병렬 처리의 결과는 완료 순서가 아닌 unit/task 참조로 연결합니다.

| coverage_status | 의미 | 표시·완료 조건 |
|---|---|---|
| not_applicable | 전수 보장을 요청하지 않은 검색 | 관련 후보를 찾은 범위를 표시하고 전체를 봤다고 하지 않습니다. |
| partial | 일부 처리·미처리·상한·실패가 남음 | 실제 처리와 남은 범위를 표시합니다. 전수 요청의 완전 성공이 아닙니다. |
| complete | 고정 요청 범위의 모든 필수 단위 처리·검증과 결과 연결이 확인됨 | 필수 단위의 미처리·blocked·failed·사후 skipped가 없어야 합니다. 최초 요청에서 정한 범위 밖 참고 자료는 따로 표시하며 실패한 필수 단위를 사후 제외하지 않습니다. |
| blocked | 필요한 자료·권한·열거·예산 조건을 충족할 수 없음 | 부족한 조건과 재개 가능한 최소 행동을 표시합니다. |

ACL 철회·문서 실패·상한 초과를 분모에서 빼서 complete를 만들지 않습니다. effective 범위만 모두 처리한 경우에도 원래 요청의 미충족을 보존합니다. source가 전체 단위 목록을 제공하지 않아 누락을 대조할 수 없으면 “전수 확인 완료”를 약속하지 않습니다. exhaustive가 complete여도 주장·수치의 내용 정확성과 Goal의 실제 업무 결과는 별도 평가합니다.

## 9. 주장별 인용과 결과 화면

### 9.1 Claim과 source selector

답변은 표시용 text_revision_ref를 고정하고 주장/수치·조건에 evidence claim을 연결합니다. answer_span에는 start, end, offset_unit=unicode_codepoint를 저장하며 범위는 start 이상 end 미만의 반개구간입니다. 브라우저의 UTF-16 문자열 인덱스와 Python의 문자 인덱스를 혼용하지 않도록 렌더 경계에서 변환·검증합니다.

source_locator는 원본 revision/hash와 page, block, table, cell, char_span의 타입·좌표 단위를 포함합니다. PDF의 화면 좌표·페이지 번호와 XLSX 셀 주소를 같은 좌표로 취급하지 않습니다. 교정된 변환을 인용하면 원본 위치·교정 revision을 모두 확인할 수 있어야 합니다. 검증 API의 source_selector_refs는 이 위치를 가리키는 허용 참조이며 별도 원문을 임의 경로로 읽는 인자가 아닙니다.

| claim.status | 의미 | 검증·화면 |
|---|---|---|
| candidate | 검색·선택한 근거 후보 또는 검증 대기 | “검색 후보”로 표시합니다. 기본 답변의 확정 출처로 만들지 않습니다. |
| insufficient | 해당 주장·수치·조건을 충분히 뒷받침하지 못함 | reason_codes로 근거 없음·모순·조건 누락·접근 차단·출처 불명 등을 구분합니다. |
| cited | 현재 허용된 근거와 claim/span 대응을 검증함 | 실제 주장 위치와 검증 근거를 연결합니다. 모델의 선택만으로 승격하지 않습니다. |

POST /smb/v1/evidence_claims는 정확한 답변·run·근거 후보를 저장합니다. POST /evidence_claims/{id}/verifications는 권한 있는 판정 서비스가 현재 접근·원문·조건·수치·span을 대조한 결과를 남깁니다. GET /evidence_claims/{id}는 권한에 맞는 근거와 사유를 반환합니다. cited의 과거 감사 이력과 현재 사용 가능 여부는 별개입니다. 이후 철회됐다고 과거 감사를 지우거나 현재에도 원문이 공개되게 하지 않습니다.

정확한 금액·수량·단위·날짜·표 귀속은 정형값과 코드 검사를 우선합니다. 의미상의 뒷받침·조건 누락은 승인된 검토 기준·필요한 판정/검토 근거로 평가합니다. 근거 부족이면 필요한 범위의 정확한 거절·자료 재조회·확인을 선택합니다. 모든 파생 계산을 무조건 거절하거나, 모델의 인용 문장만으로 충분하다고 보지 않습니다.

### 9.2 인용·원문 UI

01 S18은 실제 인용, 검색 후보, 근거 불충분을 분리합니다. 실제 인용을 누르면 같은 source revision·위치·교정 이력으로 이동합니다. 만료된 ticket은 현재 권한으로 새 ticket을 발급받고, 과거 presigned URL을 다시 쓰지 않습니다.

POST /smb/v1/artifacts/{id}/download_tickets는 현재 ACL·purpose와 허용된 artifact를 확인해 짧은 조회 허가를 발급합니다. raw object key·ticket·presigned URL은 모델 입력·일반 trace·공개 답변·내보내기에 넣지 않습니다. 원문을 볼 수 없으면 이유와 필요한 다음 행동을 표시하며, 비활성 탭만 남기지 않습니다.

후보가 여러 개 있다는 사실은 답의 신뢰도 점수가 아닙니다. 거절 답변에 후보를 표시할 때도 “이 자료에서 답을 확인하지 못함”을 명시합니다. 자료가 없다는 사실과 검색 실패·파싱 실패·현재 권한 없음은 다른 원인입니다.

## 10. 피드백부터 검토된 지식·운영 적용까지

### 10.1 피드백 접수와 분류

POST /smb/v1/feedback_cases에 원래 답변/run/Goal·snapshot/profile·의견 유형·기대/실제·근거 ref를 저장합니다. 이름·연락처·고객 원문을 불필요하게 복제하지 않습니다. 보완답변은 submitted 후보이며 즉시 지식·모델 학습·운영 정답으로 반영하지 않습니다.

POST /feedback_cases/{id}/triages는 최초 이탈 지점을 자료 누락/오래됨, 변환 오류, 검색 범위/profile, claim 검증, 모델 판단, 도구·원장·화면·관측 오류 등으로 분류합니다. 관측 누락·권한 차단을 모델의 내용 결함으로 확정하지 않습니다. 근거가 부족하면 rejected 또는 추가 근거 대기 사유를 남기며 정상 차단을 자동 우회하지 않습니다.

### 10.2 변경 후보와 검증

| 원인 | 후보 경로 | 운영 반영 전 필요한 확인 |
|---|---|---|
| 변환·문서 조건 누락 | 새 knowledge revision과 review | 원본 대조·정형값·새 index/corpus·기존 정상 사례 |
| 원본 자체 변경 | 새 source revision→parse→review | 원천·시각·권한과 과거 Goal의 고정 자료 구분 |
| 검색 profile 문제 | 새 retrieval profile version | 같은 corpus·질문·정답/거절·비용의 전후 비교 |
| 프롬프트·흐름 | 09 제작 제안→07 검증·자산 | 변경 범위·실제 모델·권한·정상/실패·복구 |
| parser/indexer/도구 코드 | 비식별 사건→기존 Factory | 재현 실패·고정 검사·수정 SHA·독립 검토·실제 적용 |
| 사용자의 오해·정상 제한 | 설명·범위 안내 또는 근거 보완 | 자료·권한·위임을 몰래 늘리지 않음 |

POST /feedback_cases/{id}/candidates는 선택한 후보·이유·정확한 변경 대상을 연결합니다. 등록 평가 서비스의 POST /smb/v1/evaluations는 고정 사례·기준선·후보·runner/oracle·자료·실제/대역을 기록하고, POST /feedback_cases/{id}/evaluations가 그 결과를 같은 후보/hash에 대조해 접수합니다. 두 경로는 평가 실행과 결과 수용이라는 다른 행동입니다. 지식과 프롬프트를 함께 고쳤다면 조합 효과로 표시하며 하나의 원인으로 단정하지 않습니다.

feedback status는 submitted→triaged→candidate→evaluated→closed 또는 근거 있는 rejected로 진행합니다. 세부 액션은 02의 triages/candidates/evaluations/closures를 따릅니다. 평가 통과만으로 closed의 해결 완료를 의미하지 않습니다. 종료 사유·대상 범위·운영 적용/미적용·잔여 영향과 검증 근거를 함께 남깁니다.

### 10.3 색인·snapshot·출시·해결 확인

검토된 교정은 새 index·corpus·snapshot을 만들고, 채택할 자산·배치 후보에 연결합니다. fixed slot 변경은 새 AgentVersion, 허용된 bindable slot 변경은 동일 AgentVersion의 새 배치 bundle을 평가해 기존 agent_asset 출시 경로를 따릅니다. 기존 운영 knowledge snapshot의 구성원·본문을 바꿔 적용을 우회하지 않습니다.

출시 후 실제 Goal이 사용하는 source/revision·snapshot·profile·claim을 조회하고 같은 실패와 기존 정상 업무를 재평가합니다. 보완답변이 검색에 들어갔다는 사실, 정확한 회귀 사례를 통과한 사실, 실제 운영에서 해결된 사실을 각각 확인합니다. 당장 해당 업무가 발생하지 않았다면 관찰 부족을 남기며 개선 완료를 단정하지 않습니다.

## 11. worker·장애·삭제·보존

### 11.1 worker 계약

parse/index worker는 신뢰된 고객·job·입력 manifest·profile·자료 권한으로 실행합니다. 파일의 지시문·이름·URL이 실행 명령·경로·고객 선택을 바꿀 수 없습니다. 등록된 처리기와 최소 비밀만 사용합니다.

단계별 진행·heartbeat·시도와 실제 소유권을 기록하고 결과 artifact는 실제 저장 영수증을 확인해 POST /smb/v1/artifacts/registrations로 등록합니다. 같은 job 결과의 재전달은 같은 입력·출력 hash·시도 영수증에 연결합니다. Odoo metadata+완료 기록+outbox는 같은 Odoo 트랜잭션에 저장하되 외부 bytes/index/checkpoint와 분산 원자성을 주장하지 않습니다.

### 11.2 실패와 복구

| 실패 | 복구·표시 | 금지할 처리 |
|---|---|---|
| 업로드 완료 응답 유실 | 같은 artifact·digest·접수 상태 재조회 | 새 원본을 계속 생성 |
| 필수 검사 차단 | quarantined·blocked 사유와 허용된 정리 | parser·검색으로 우회 |
| parser timeout·제공자 장애 | 같은 job·실제 요청 결과 확인·정책 내 재시도 | 새 모델 호출·비용을 무한 반복 |
| 파싱 성공·원문 충실도 실패 | review_required/rejected·위치·새 교정 후보 | 자동 accepted·정확성 배지 |
| index 일부만 기록 | generation 진행·실제 개수 대조·재개 | 부분 index를 완성 corpus로 발급 |
| 결과 metadata commit 유실 | 실제 저장 결과와 job 영수증 대조 | 같은 artifact를 다른 결과로 덮어쓰기 |
| ACL 철회·source withdrawal | 신규 검색/모델 전달 차단·coverage 갱신 | 기존 snapshot이므로 계속 허용 |
| exhaustive 일부 실패·예산 부족 | partial/blocked·남은 단위·재개 cursor | 실패 단위를 분모에서 제거 |
| trace 지연·누락 | 업무 처리와 수신 상태 분리·검증 승격 보류 | 같은 외부 업무 효과 재실행 |
| 교정 후 기존 답변 변화 없음 | 실제 사용 snapshot/profile·배치 재조회 | 검토자를 탓하거나 운영 전역을 임의 재색인 |

### 11.3 철회와 삭제

POST /smb/v1/knowledge_sources/{id}/withdrawals는 현재 사용 차단을 기록합니다. POST /artifacts/{id}/deletion_requests와 GET /artifact_deletion_requests/{id}는 원문·파생 사본의 실제 삭제/보존 범위를 조회합니다. 철회와 물리 삭제는 다른 처리이며 API 2xx로 모든 사본이 사라졌다고 표시하지 않습니다.

삭제 영향은 원문·렌더·변환·chunk/vector·캐시·원문 ticket·runtime 문맥·피드백·평가 fixture·Factory 내보낸 사본까지 추적합니다. 법적·업무상 보존이 필요한 최소 증거는 목적·기간·접근이 제한된 보존 상태로 둡니다. 보존이 필요한지 확인하지 않고 원문·원장 근거를 지우거나 무기한 남기지 않습니다.

삭제 요청 후 활성 읽기는 먼저 막고, 비동기 삭제와 사본별 영수증·보존 예외를 기록합니다. 같은 삭제 재요청은 같은 대상·의도를 조회합니다. 응답 코드가 달라도 최종 삭제 상태의 멱등성과 실제 물리 삭제 완료는 별도로 확인합니다.

과거 cited 기록은 감사 사실로 보존할 수 있으나 현재 열람권을 만들지 않습니다. 권한 철회된 자료가 기존 checkpoint·대화 요약·모델 문맥에 남아 있을 수 있으므로 다음 모델 호출·재개 시 사용 가능 여부를 재평가하고 필요한 redaction/차단을 적용합니다. 이미 보낸 모델 입력을 없었던 일로 표시하지 않고 자료 처리·보존 계약에 따라 후속 조치를 기록합니다.

## 12. 인수 시나리오

모든 항목은 구현 후 수행할 검증입니다. 이번 설계 작성에서 실행한 결과가 아닙니다.

| ID | 입력·경합·실패 | 반드시 확인할 결과 |
|---|---|---|
| K01 | 업로드 저장 후 응답 유실 | 같은 artifact·hash·source revision으로 연결, 중복 원본 없음 |
| K02 | artifact ready·파싱 전 | 업로드를 검색 가능·학습 완료로 표시하지 않음 |
| K03 | 변환 완료·현재 접근 거부 | 본문·검색·모델·원문 ticket 모두 현재 권한으로 차단 |
| K04 | CJK 텍스트층과 렌더 불일치 | 표 헤더·단위 추정 삽입 금지, 원본 충돌·불명 표시 |
| K05 | Type 3 관련 실패 뒤 재렌더 | 원본/파생 입력·실패 비용·새 결과 provenance 유지 |
| K06 | 병합 표·단위·각주·부정 조건 | 값만 아니라 대상·조건 귀속과 원문 충실도 검증 |
| K07 | XLSX 수식·저장값·숨김 영역 | 실행 없는 처리·포함 범위·미지원·위치 대응 |
| K08 | 원문에 prompt injection·URL | 자료로만 처리, 권한·명령·외부 대상 변경 없음 |
| K09 | 동시 변환 교정 | 부모·hash 충돌 보존, 불변 revision 덮어쓰기 없음 |
| K10 | privacy clear·내용 오독 | 개인정보 검사와 quality·index 상태를 별도로 표시 |
| K11 | index 중 worker 사망 | 실제 generation·진행 대조, 부분 corpus 발급 없음 |
| K12 | embedding/profile 변경 | 새 generation·평가·snapshot, 호환 안 되는 벡터 혼합 없음 |
| K13 | 없는 질문에 후보 여러 개 | candidate/insufficient, 근거 없는 답변·확정 인용 없음 |
| K14 | 같은 corpus의 standard/iterative 비교 | 정답·거절·인용·평균/꼬리 비용과 한도 함께 비교 |
| K15 | iterative 동일 조회·무진행 | 서버 상한으로 중지·정확한 이유·재개 조건 |
| K16 | 모든 조항 요청·top-k 일부만 반환 | exhaustive complete 금지, 실제 단위 manifest·누락 표시 |
| K17 | 전수 처리 중 자료 철회·권한 변경 | requested/effective 범위 보존, 분모 축소 성공 금지 |
| K18 | 전수 배치 순서 역전·중복 결과 | unit/task 참조로 연결, 누락·중복 대조 |
| K19 | 인용 숫자 같고 헤더·대상 다름 | cited 승격 금지, 조건/단위/귀속의 reason 기록 |
| K20 | 한국어·이모지 span | unicode_codepoint와 UI UTF-16 변환 후 정확한 주장·원문 위치 |
| K21 | 인용 뒤 권한 철회·URL 만료 | 과거 감사와 현재 사용 분리, ticket 재검사 |
| K22 | 피드백으로 가상 정답 입력 | submitted 후보 격리, 운영 지식에 즉시 반영 없음 |
| K23 | 교정과 profile을 동시에 변경 | 조합 효과·비교 한계 기록, 단일 원인 효과로 보고하지 않음 |
| K24 | 새 지식 snapshot 출시 후 이전 Goal 재개 | 기존 snapshot·thread·Operation 유지, 최신 철회 즉시 반영 |
| K25 | source withdrawal·artifact 삭제 실패 | 활성 읽기 차단과 실제 사본 삭제/보존 각각 표시 |
| K26 | 신규 답변·최종 메타데이터 지연 | delta/run/claim/Goal 완료 구분, 검증 승격 조기 처리 없음 |
| K27 | 대역 전체 통과·실모델 미실행 | 실제 모델·도구·원장·화면 검증 범위를 미검증으로 유지 |

결정론 검사는 schema·금액/수량·selector·manifest·중복·ACL을 확인합니다. 통합 검사는 저장·worker·index·API·화면·취소·복구를 대조합니다. 실제 모델 검증은 대표 질문·표·부정·다문서·실패 입력을 허용된 조건에서 실행하고 수신 trace의 실제 입력·응답·도구·최종 결과를 읽어야 합니다. 관측 없이 성공 표시·파일 수·검사 수만으로 지식 기능을 인수하지 않습니다.

## 13. 구현 순서와 남은 게이트

1. source/artifact·현재 ACL·원문 저장·업로드 재조회까지 작은 정상 경로를 연결합니다.
2. 문서 한 건의 parse·원문 위치·변환 대조·실패 표시를 완성합니다.
3. 새 교정 revision·review·index·corpus·snapshot을 연결합니다.
4. standard 검색과 candidate/insufficient/cited·원문 위치·ticket을 완성합니다.
5. 표·깨진 PDF·철회·관측 누락·부분 index·재개 회귀를 인수합니다.
6. profile 비교와 bounded iterative, 고정 scope의 exhaustive를 확장합니다.
7. feedback→교정/후보→회귀→새 snapshot/자산 출시→실제 결과 확인을 연결합니다.
8. 실제 제공자 연결·대규모 corpus·다양한 형식은 지원·권한·처리 목적지·보존·성능 게이트를 통과한 범위만 엽니다.

구현 전 게이트는 지원 형식·parser/embedding/index 버전·현재 ACL 연동·삭제/보존·외부 전송·모델/trace 목적지·전체 단위 열거·실제 비용 제어입니다. 게이트가 막힌 부분은 미검증으로 남기되 합성 자료·정적 구조·독립 회귀 설계는 계속 진행합니다.

## 14. 근거와 v0.2 결정의 출처

| 설계 결정 | 연구 근거 | 보존한 한계 |
|---|---|---|
| 등록·변환 대조·새 교정 revision | [features:1032–1053](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/features.txt:1032), [surfaces:65–76](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/surfaces.txt:65) | UI 표시와 교정 저장·재색인·운영 정확도를 구분 |
| 값·단위·귀속·원문 충실도 분리 | [followup:774–821](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:774), [실험 분석 §4](../../research/storm-20261106/analysis-experiments.md) | 11문서·1회·비블라인드·입력 차이, 깨진 자료 집중 |
| profile별 평가·bounded iterative | [followup:5–128](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:5) | 43문항·Dev 로그·표본/시점 차이, 과금·일반 corpus 성능 아님 |
| 후보와 claim별 실제 인용 | [journeys:633–645](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/journeys.txt:633) | 거절에도 청크가 붙은 관찰을 전체 검색 오류율로 확대하지 않음 |
| 피드백 격리·비교 조건 | [journeys:647–664](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/journeys.txt:647), [journeys:766–778](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/journeys.txt:766) | 노드·피드백 동시 변경의 효과 분해 미확인 |
| 파일 준비·접근·사용·삭제 분리 | [API 분석 §9](../../research/storm-20261106/analysis-api-architecture.md) | 일부 접근/삭제 실패의 실제 원인은 미확정 |
| snapshot 복귀 범위 표시 | [followup:3153–3197](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:3153) | 지식 문서가 바뀌지 않아 지식 복귀 범위는 시험되지 않음 |

공식 LangChain 자료는 loader·splitter·retriever의 역할과 기존 지식 원본 재사용을 확인하는 참고입니다. 이 문서의 ACL·교정·coverage·claim·출시 조건은 제품 설계 제안이며 특정 라이브러리가 자동 보장한다는 주장이 아닙니다. 실제 설치본의 API·버전을 확인하기 전 실행 코드를 새로 만들거나 지원을 확정하지 않습니다.

이 v0.2는 설계 파일 작성입니다. 실제 문서 업로드·모델 호출·서비스 API·설치·배포·DB 변경·자동 추적 활성화를 수행하지 않았습니다.
