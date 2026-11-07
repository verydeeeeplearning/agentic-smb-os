# I4 자료·검색·Agent 제작·컴파일·게시 구현 기록

모듈: `agentic_smb 20.0.5.0.0`  
상태: 작은 자료 기반 업무의 제작→실제 후보 시험→합성 자산 게시→실제 게시본 실행을 연결하고 대조했습니다.  
이전 단계: [I3 SDK Agent](04-sdk-agent.md) · 검증 정본: [verification-i4.json](verification-i4.json)

## 1. 구현 결과와 범위

**Odoo 화면에서 자료를 등록하고 변환·교정·승인·색인한 뒤, 같은 자료를 쓰는 Agent를 제작·컴파일·시험·게시하고 실행하는 경로를 연결했습니다.** 원문, 승인 본문, 검색 결과, 모델의 실제 인용, 불변 제작 자산, 업무 결과와 화면 재조회를 대조했습니다.

대표 자료는 일부러 금액을 잘못 적은 합성 HTML 매뉴얼입니다. 원문과 최초 변환에는 `100,000원`이 있습니다. 제작자가 화면에서 `10,000원`으로 교정하고 승인했습니다. 검색과 실제 모델에는 승인한 교정본만 들어갔으며, 모델은 이를 인용하고 현재 위임·예산을 확인한 뒤 10,000원 합성 요청을 제안했습니다. 서버가 I2 인가와 결과 대사를 수행했습니다.

이번 구현은 전체 v0.2 설계의 첫 실행 범위입니다. 지원 형식은 UTF-8 텍스트·Markdown·HTML이고, 검색은 PostgreSQL 키워드 검색입니다. 제작 화면은 **Odoo의 단계 목록 GUI와 같은 정의를 편집하는 JSON 화면**입니다. canvas, PDF/OCR, 벡터 검색, 임의 분기·반복·코드 실행과 운영 배포는 후속 범위입니다.

| 연결한 단계 | 저장·화면의 실제 결과 | 검증 경계 |
|---|---|---|
| 등록·변환 | 원문 bytes/hash, 변환 본문·보고서, 검수 대기 | 변환 종료는 내용 승인과 다릅니다. |
| 교정·검수 | 부모 본문과 교정 이유, 새 본문 revision, 승인자·시각 | 원문과 이전 본문을 덮어쓰지 않습니다. |
| 색인·검색 | 승인 본문의 불변 색인, 출처 위치·hash, 검색 영수증·hit | 상위 결과이며 전체 자료 열거·의미 검색이 아닙니다. |
| 제작·컴파일 | 목록/JSON의 단일 초안, 수정 이력, 검증 보고서·불변 manifest | 허용한 순차 노드와 등록 도구만 실행합니다. |
| 후보 시험·게시 | 정확한 후보의 실제 실행 근거, 불변 게시 버전 | 대역 성공이나 정적 검사만으로 게시할 수 없습니다. |
| 게시본 실행·확인 | 고정 자료·자산·모델 설정, 실제 trace, 합성 효과·조회 화면 | 실제 POS·발주·결제 효과와 운영 인수는 포함하지 않습니다. |

## 2. 사용자가 따라가는 화면

### 2.1 자료 등록부터 검색까지

1. `Agentic SMB OS → 지식 → 자료 등록`에서 허용된 매장과 이름을 선택합니다. 파일 하나를 올리거나 원문을 붙여 넣습니다. 두 입력을 함께 넣으면 거절합니다.
2. 자료 화면에서 변환을 실행합니다. 변환 본문과 검수 대기 상태를 확인합니다. HTML의 script·style·iframe·object·svg는 본문에서 제거합니다.
3. `교정`에서 새 본문과 교정 이유를 저장합니다. 이전 본문은 남고 새 본문은 다시 검수 대기가 됩니다.
4. 현재 본문을 검수 승인한 뒤 색인을 만듭니다. 대기·거절·이전 본문으로 새 색인을 만들 수 없습니다.
5. 색인 화면의 검색 미리보기에서 검색어와 최대 결과 수를 입력합니다. 결과에 자료 이름, 승인 본문, 출처 참조와 검색 본문이 표시됩니다.

화면 검증에서는 `I4 화면 검증 매뉴얼`을 HTML 붙여넣기로 등록했습니다. 최초 본문 1을 본문 2로 교정한 뒤 승인하고 검색했습니다. 파일 업로드 서비스는 DB 검사로 확인했으며, 브라우저의 운영체제 파일 선택 창은 이번에 검사하지 않았습니다.

### 2.2 제작부터 게시본 실행까지

1. `Agent 제작 → 새 Agent 정의`에서 매장, 이름과 승인된 자료 색인을 고릅니다. 화면 폭에 따라 `Agent 제작` 메뉴는 상단 추가 메뉴 안에 있습니다.
2. 단계 목록에서 단계 ID·종류·검색어·결과 수·Agent 지시를 편집하고 순서를 조정합니다. 단계 ID는 실제 실행 노드 ID로 이어집니다.
3. JSON 방식으로 전환해 같은 정의를 확인하거나 붙여 넣습니다. 저장 전 목록 수정도 JSON에 반영하며 JSON에서 고친 지원 필드는 목록으로 돌아올 때 유지합니다. 지원하지 않는 JSON은 강제로 목록으로 바꾸지 않습니다.
4. `정의 저장` 후 `검증·컴파일`을 실행합니다. 실패한 정의는 오류 보고서로 남고 실행 후보가 되지 않습니다.
5. 유효한 컴파일에서 `후보 시험 Goal 만들기`로 시험 업무를 만듭니다. 별도 SDK 시험 worker가 그 Goal을 실행합니다. 현재 화면 버튼이 상시 worker를 시작하는 것은 아닙니다.
6. 실제 후보의 trace·인용·업무 저장 결과를 확인한 뒤 `검증한 합성 자산 게시`를 실행합니다. 게시 버전에 실제 평가 run과 자산 hash가 표시됩니다.
7. 게시 버전에서 `10,000원 합성 시험 Goal`을 만들고 SDK worker로 실행합니다. Goal의 실행 행을 열어 저장 결과·인용·모델 사용량을 확인합니다.

브라우저에서는 Agent 노드 ID를 `planner`에서 `decision`으로 바꾸고 검색어를 `합성 요청 기준`, 결과 수를 `1`로 저장했습니다. JSON과 목록을 오가며 수정이 보존되는지 확인했습니다. 실제 trace도 `start → manual → decision → apply → check → end` 순서로 실행됐습니다. 기본 템플릿을 별도로 실행한 결과를 제작 결과로 대신하지 않았습니다.

## 3. 자료 저장·현재 권한·불변 이력

| Odoo 모델 | 저장하는 사실 |
|---|---|
| `smb.knowledge.document` | 매장·원문 파일명·bytes·hash, 현재 본문/색인, 새 사용 철회 여부 |
| `smb.knowledge.rendition` | 변환/교정 본문·hash·부모·revision·이유, 검수 상태·승인자·시각 |
| `smb.knowledge.index` | 승인 본문, 분할 profile, 청크 집합 fingerprint |
| `smb.knowledge.chunk` | 색인·순번·본문 문자 시작/끝·내용·hash |
| `smb.knowledge.snapshot` | 선택한 색인 세대와 검색 profile·fingerprint |
| `smb.knowledge.query` | snapshot·검색어·결과 수·노드·Goal/run·검색 시각 |
| `smb.knowledge.hit` | 검색 영수증과 반환 청크·점수의 연결 |

원문은 최대 128,000 bytes이며 `.txt`, `.md`, `.html`, `.htm`만 받습니다. UTF-8 디코딩과 제어문자·빈 입력을 검사합니다. 원문 bytes는 보존하고 변환/교정 본문만 NFC와 줄바꿈을 정규화합니다. 변환 profile은 `utf8-html-text-1`입니다. 복잡한 HTML 표·레이아웃의 의미 보존을 보장하지 않으며 변환 보고서는 내용 검수가 필요하다고 표시합니다.

교정에는 문서의 예상 revision을 받습니다. 다른 교정이 먼저 저장됐다면 충돌로 거절합니다. 교정 전 본문을 수정하지 않고 새 자식 본문을 만들며 현재 색인 연결을 해제합니다. 이후 검수 승인과 새 색인이 필요합니다. 검수 승인·거절은 현재 검수 대기 본문에만 적용합니다.

회사·매장 규칙과 현재 배정 검사를 모든 서비스에 적용합니다. 등록·검수·교정·색인·미리보기·제작·게시에는 관리자 역할이 필요합니다. SDK 검색은 현재 worker와 실행 소유자를 검사합니다. 원문 bytes 필드는 관리자에게만 공개합니다. 변환/검색 본문과 이력은 현재 해당 매장에 배정된 SMB 사용자가 읽을 수 있습니다. **문서별 비공개 ACL·민감정보 자동 판별은 아직 없습니다.**

철회는 새 검색·인용 검증·실행·게시를 차단합니다. 캐시 재전달도 최신 철회와 접근권한을 다시 검사합니다. 같은 매장 권한으로 읽는 과거 감사 기록까지 삭제하거나 이미 수신한 모델 입력을 회수하는 기능은 아닙니다. 운영 개인정보 자료를 투입하기 전에는 세부 공개 범위와 보존·삭제 정책을 추가해야 합니다.

## 4. 색인·검색·인용의 계약

분할 profile은 `chars-800-overlap-80@1`입니다. 최대 800문자를 80문자 겹쳐 분할하고 위치·본문 hash를 저장합니다. 색인 세대와 청크는 수정하지 않습니다. 승인 본문과 청크 내용·위치·fingerprint를 매번 대조합니다.

검색 profile은 `pg-simple-fts@1`입니다. PostgreSQL의 `to_tsvector('simple', content)` GIN 색인과 `websearch_to_tsquery`, `ts_rank_cd`를 사용합니다. 먼저 ORM 권한으로 허용한 청크 ID를 구하고, 매개변수를 바인딩한 SQL 검색에 그 ID만 전달합니다. 한국어 형태소 분석·동의어·embedding·rerank를 수행하지 않습니다. 이번 `합성 요청 기준`은 본문의 같은 단어와 일치하는 작은 사례입니다. [PostgreSQL 색인 구성](https://www.postgresql.org/docs/18/textsearch-tables.html), [검색어·순위](https://www.postgresql.org/docs/18/textsearch-controls.html)를 따랐습니다.

한 자료 slot에 색인 1~4개를 고정하고 검색 노드는 1~2개, 노드별 `top_k`는 1~3입니다. run당 검색 영수증은 최대 4개입니다. query/hit에 Goal·run·노드·snapshot을 저장하므로 다른 실행에서 검색한 인용을 재사용할 수 없습니다. 같은 멱등 키는 같은 영수증을 돌려주며 변경 검색 요청은 충돌로 거절합니다.

SDK에는 컴파일한 검색어와 결과 수를 서버가 적용합니다. 모델이 tenant·다른 Goal·SQL·URL을 지정하지 않습니다. 지식 노드가 공식 LangChain 도구로 검색하고, 그 실제 도구 결과가 모델 입력에 들어갑니다. **검색 노드 실행은 작성한 흐름으로 결정되며 모델의 자율적 도구 선택으로 기록하지 않습니다.** 모델은 이후 `read_goal`, `read_policy`를 선택하고 구조화 결정을 반환합니다. 기존 SQL 지식 저장소를 도구로 연결하는 방식을 재사용했습니다. [LangChain retrieval](https://docs.langchain.com/oss/python/langchain/retrieval), [도구 계약](https://docs.langchain.com/oss/python/langchain/tools)을 참고했습니다.

`KnowledgeDecision`은 I3 결정에 `citations[{hit_ref, quote}]`를 추가합니다. 인용문은 실제 반환 본문 안의 8~300문자여야 합니다. 모든 필수 지식 노드를 인용해야 하며 다른 Goal/run/snapshot의 hit는 거절합니다. 효과 준비 전, dispatch 전, 최종 결과 확정과 게시 때 현재 자료·권한·내용 hash를 다시 검사합니다.

이 검사는 인용의 출처와 원문 일치를 확인합니다. 임의 주장에 대한 의미적 뒷받침을 일반적으로 평가하는 기능은 아닙니다. 이번 고정 사례에서는 인용한 10,000원 기준과 현재 정책을 실제로 읽어 행동의 의미까지 검토했습니다. 표본 밖의 정확도·검색 재현율·운영 판단 품질로 일반화하지 않습니다.

검색 결과가 없고 모델이 대기를 반환하면 Goal을 `waiting / data_pending`으로 저장하고 run은 `stopped`로 종료합니다. 성공·효과·게시로 진행하지 않습니다. 결과가 있는 상황에서 모델이 다른 이유로 대기한 것을 자료 없음으로 바꾸지 않습니다. 대기 후 새 자료 도착을 감지해 자동 재평가하는 상시 실행은 후속 범위입니다.

## 5. 단일 제작 정의와 컴파일

제작 이력은 `smb.agent.definition`, 불변 `smb.agent.draft.revision`, 불변 `smb.agent.compilation`에 저장합니다. 저장은 예상 수정 번호를 받아 새 revision을 만듭니다. 목록과 JSON은 같은 schema 2 정의를 저장합니다. JSON 가져오기·내보내기는 편집창에서 복사·붙여넣기 방식이며 별도 파일 패키지 교환은 없습니다.

| 지원 노드 | 의미와 제한 |
|---|---|
| `start`, `end` | 시작·끝 각 1개 |
| `knowledge` | 승인 자료 검색 1~2개, 고정 slot·검색 profile |
| `read` | 선택적 현재 정보 조회 0~2개, `read_goal`·`read_policy`만 허용 |
| `agent` | Agent 지시를 받는 판단 노드 1개, 공식 `create_agent` 재사용 |
| `action` | `synthetic.spend` 1개, I2 권한·예약·대사 재사용 |
| `verify` | `spend_with_citation@1` 1개, 저장 금액·효과·인용 대조 |

노드는 총 6~10개이며 순차 흐름만 허용합니다. 노드 ID, 허용 config 키, 포트, 단일 시작·끝, 전체 도달 가능성, 순환·분기 부재와 마지막 `agent → action → verify → end`를 검사합니다. 정의의 노드 배열 순서가 달라도 실제 edge 순서로 정규화합니다. 알 수 없는 필드·도구·노드, 상태 필드와 충돌하는 ID와 임의 코드는 실패로 남깁니다.

컴파일러 `smb-linear-1`은 정규화한 정의와 definition hash, 고정 지식 fingerprint, 모델 profile, 합성 실행 모드, compiler version을 묶어 artifact hash를 만듭니다. manifest는 지식 snapshot 참조를 함께 저장합니다. 런타임은 manifest의 실제 노드 ID와 edge로 LangGraph를 구성합니다. 모델의 응답 반복·구조화 파싱·checkpoint 저장을 새로 구현하지 않았습니다.

최신 본문으로 교정·색인했다면 새 컴파일/후보/게시에는 그 최신 세대를 요구합니다. 기존 Goal은 고정한 승인 자료를 계속 참조할 수 있지만 자료 철회는 즉시 새 사용을 차단합니다. 초안 head가 바뀌면 이전 컴파일로 새 후보·게시를 만들 수 없습니다. 이미 게시한 자산은 바뀌지 않습니다.

## 6. 후보 평가·게시·실행 버전

`evaluation_candidate`와 `published_asset`는 기존 불변 `smb.agent.version`을 재사용합니다. 컴파일별 단계 중복은 DB 제약으로 차단합니다. 게시에는 같은 컴파일의 **실제 모델 `verified` run**, 같은 artifact hash·지식 snapshot, 수신 trace와 현재 유효한 인용이 필요합니다. 대역 run, 미실행 후보, 정적 통과, 다른 자산의 성공은 게시 근거가 되지 않습니다.

게시 버전에는 `evaluation_run_id`를 남깁니다. Goal 생성은 그 버전을 I2 배치와 불변 DeploymentSnapshot에 연결하고, 자료 snapshot·게시 단계·모델 profile을 고정합니다. 현재 회사·매장·위임·lease·업무 예산·모델 예산 검사는 계속 적용합니다.

모델 profile은 `i4-luna-1`이며 I3의 SDK·실제 GPT-6 Luna·Responses 설정과 예산을 재사용합니다. 기본 상한은 모델 4회·44,000토큰·계산액 0.006 USD입니다. 외부 자동 추적은 끄고 로컬 JSONL과 Odoo 수신 ack를 사용합니다. 모델 API 키는 기존 로컬 비밀 파일에서 읽으며 제작 정의·자료·trace·문서에 넣지 않습니다.

여기서 게시란 로컬 DB에 합성 실행용 불변 Agent 자산을 만드는 것입니다. 운영 환경의 ReleaseRecord·실제 외부 쓰기 권한·배포·상시 실행을 뜻하지 않습니다. 현재 worker는 별도로 실행하는 제한된 시험 프로세스입니다.

## 7. 실제 trace·저장·화면 대조

주요 참조는 다음과 같습니다. 최종 코드 실행의 run·checkpoint·사용량은 [검증 JSON](verification-i4.json)의 `cases`를 정본으로 사용합니다.

| 대상 | 실제 참조 |
|---|---|
| 화면 등록 자료 | `1d23d2c7-ed7b-4802-9166-4859e7d596c5` |
| 승인 교정본 2 | `56bfaefc-1b50-4b6e-b31e-368ef6858927` |
| 승인 색인 | `86509d61-5c05-4d99-b303-d0d919af454c` |
| 제작 초안 | `ea123356-813d-4b73-84d3-e08ae846fe23` · revision 2 |
| 컴파일 | `aed27798-5131-4c30-916b-67b283ed86c9` |
| 지식 snapshot | `6c7393e5-24e3-414f-a727-28a4b2aa9103` |
| 게시 버전 | `ceeb5c58-4499-4683-aa81-2f19e44e188b` |
| 게시 평가 근거 run | `f175bac5-f34b-4288-806b-d0114848d409` |
| 최종 코드의 게시본 Goal | `07abd39f-c9b8-4870-99c3-c5cd269c4e6e` |
| 최종 코드의 게시본 run | `fa88039b-24c6-4760-9012-b62c977fa89a` |
| artifact hash | `68944aad9c40c68c00eb9da3d21a1b9b450bbe0a034829a193d40957612aa362` |

1. 원문 bytes/hash와 잘못된 100,000원 표기를 확인했습니다. 최초 변환에서 script가 빠졌는지, 이전 본문이 보존됐는지 확인했습니다.
2. 승인 교정본의 10,000원 본문·hash·부모·교정 이유, 청크 위치·hash와 색인·snapshot fingerprint를 독립 SQL 조회로 대조했습니다.
3. 목록/JSON으로 바꾼 노드·검색어·결과 수가 revision 2와 컴파일 manifest에 저장됐는지 확인했습니다.
4. 실행 중 별도 DB 조회로 검색 영수증 생성, 모델 예산 예약·정산, Operation 생성과 종료를 관찰했습니다. 각 관측의 시각과 프로세스 실행 여부를 보존했습니다.
5. 종료 후 모델 입력·응답·도구 이름/인자/결과·결정·지연·사용량과 부모 실행 참조를 처음부터 끝까지 읽었습니다. 로컬 event key별 ack와 Odoo 수신 payload를 대조했습니다.
6. 실제 검색 결과가 모델 입력에 들어갔고, 모델의 hit_ref와 정확한 인용문이 같은 run·Goal·자료 snapshot에 속하는지 확인했습니다.
7. 공식 PostgreSQL checkpoint의 최종 결정·결과를 Odoo run·Goal·예산·Operation과 대조했습니다. 합성 SQLite 공급자에서도 같은 Operation의 효과와 시도 수가 1인지 확인했습니다.
8. 인증된 브라우저에서 게시 버전·평가 run·Goal·실행 상세를 다시 열고 인용 본문·출처 hash·금액·상태·사용량을 대조했습니다. Goal GET도 같은 세션에서 200 응답을 확인했습니다.

후보 실행은 모델 3회, 입력 3,385·출력 236토큰, trace 37건과 계산액 0.000457 USD를 기록했습니다. 첫 게시본 실행도 모델 3회와 trace 37건을 기록했습니다. 대기 처리 수정 후 최종 코드의 게시본은 모델 3회, 입력 3,383·출력 246토큰, trace 37건과 계산액 0.000462 USD를 기록했습니다. 실제 모델 실행은 총 3건·9회 호출·trace 111건·계산액 0.001376 USD이며, 각 Goal의 합성 효과는 1건씩입니다. 비용은 provider 보고 토큰을 profile 단가로 계산한 값이며 최종 청구서를 확인한 금액은 아닙니다.

브라우저는 데스크톱 1440×900에서 검사했습니다. 최종 조회 화면의 가로 넘침과 콘솔 오류가 없었습니다. 다른 크기·확대율·모바일과 일반 사용자 사용성 전체를 검증한 것은 아닙니다. 화면 캡처·응답 대조는 `.local/smb-os/i4/`에 보존합니다.

## 8. 회귀 검사·실패와 복구

Odoo **129개**가 실패·오류 없이 통과했습니다. I0~I3의 105개와 I4 신규 24개입니다. 신규 검사는 자료·제작 DB 검사 21개와 SDK 지식 HTTP 검사 3개입니다. 별도 SDK 경계 검사 5개·공급자 검사 1개·검사 로그 판정기 1개, 합계 7개도 통과했습니다.

| 검증한 실패·복구 | 기대·실제 결과 |
|---|---|
| 미승인·과거 본문 색인, 잘못된 UTF-8·형식 | 거절하고 게시 자료로 쓰지 않았습니다. |
| 교정 CAS 충돌·현재 초안 변경 | 기존 원문/이력을 보존하고 오래된 수정을 거절했습니다. |
| 목록↔JSON 저장 전 수정 | 양방향 수정과 지원하지 않는 정의를 보존했습니다. |
| 다른 매장 자료·실행 소유자·body 신원 주입 | DB/HTTP에서 거절했습니다. |
| 철회 후 캐시 검색·인용 검증 | 최신 철회를 적용해 거절했습니다. |
| 잘못된 quote·다른 실행의 hit | 출처/본문 계약을 검사하고 거절했습니다. |
| 분기·순환·알 수 없는 노드/도구/포트 | 실패 컴파일 보고서를 남기고 실행 자산을 만들지 않았습니다. |
| 정적 통과·대역 성공만 있는 후보 | 실제 정확 후보 평가가 없어 게시를 거절했습니다. |
| 실제 DB 검색 결과 없음 + 대역 모델 | `waiting/data_pending`, 효과 0건, 성공·게시로 진행하지 않았습니다. |
| 결과가 있는데 모델이 대기 | 자료 없음으로 오분류하지 않고 효과를 실행하지 않았습니다. 별도 SDK 회귀 검사입니다. |
| 완료한 게시본 Goal 새 프로세스 재실행 | 같은 checkpoint를 확인하고 모델 호출·검색·효과를 추가하지 않았습니다. |

개발 중 Odoo의 예약 ORM 이름과 충돌한 메서드, 빈 JSON 저장, 편집 방식 전환의 수정 유실, 대기 사유 오분류를 찾아 수정했습니다. 코드/검사 과정의 실패와 제품 Agent의 판단 실패를 구분했습니다. 고정 교정 사례 외의 의미적 오판율이나 일반 검색 품질은 측정하지 않았습니다.

## 9. 코드·재현·다음 단계

| 책임 | 코드 |
|---|---|
| 자료·검수·청크·검색·출처 | [knowledge.py](../../../custom_addons/agentic_smb/models/knowledge.py) |
| 제작·컴파일·게시·Goal 인용 경계 | [agent_builder.py](../../../custom_addons/agentic_smb/models/agent_builder.py), [agent_compiler.py](../../../custom_addons/agentic_smb/models/agent_compiler.py) |
| 자료·제작 GUI/JSON | [knowledge_authoring.py](../../../custom_addons/agentic_smb/models/knowledge_authoring.py), [지식 화면](../../../custom_addons/agentic_smb/views/smb_knowledge_views.xml), [제작 화면](../../../custom_addons/agentic_smb/views/smb_agent_builder_views.xml) |
| worker 검색·인용·대기 API | [knowledge.py](../../../custom_addons/agentic_smb/controllers/knowledge.py) |
| 기존 SDK의 제작 정의 실행 | [i3_worker.py](../../../dev/smb_os/i3_worker.py) |
| 합성 재현·실행 중 관측·독립 대조 | [prepare_i4.py](../../../dev/smb_os/prepare_i4.py), [run_i4_case.py](../../../dev/smb_os/run_i4_case.py), [verify_i4.py](../../../dev/smb_os/verify_i4.py) |
| DB/HTTP·SDK 회귀 | [test_knowledge_builder.py](../../../custom_addons/agentic_smb/tests/test_knowledge_builder.py), [test_control_http.py](../../../custom_addons/agentic_smb/tests/test_control_http.py), [test_agent_worker.py](../../../dev/smb_os/test_agent_worker.py) |

`prepare_i4.py`는 새 합성 자료와 후보 Goal을 만듭니다. `--empty-search`는 고정 빈 검색 사례를 만듭니다. `--draft-ref`는 기존 정의를 사용하고 `--publish`는 실제 검증된 정확 후보만 게시합니다. 새 Goal을 만들면 별도 업무입니다. 관측 실패를 복구하려고 같은 외부 효과를 다시 만들지 않습니다. 기존 실행의 대조만 필요하면 `verify_i4.py --goal <ref>`를 사용합니다.

Odoo 검사는 `Start-Local.ps1 -Mode test -HttpPort 8071`로 실행합니다. SDK 실행은 기존 로컬 설정을 가진 `.venv-smb-agent`에서 `run_i4_case.py --goal <ref> --mode real`을 사용합니다. 로컬 비밀 파일·DB·원문 trace는 Git에서 제외합니다. 검증 JSON에는 비밀이 없는 참조·hash·결과만 기록합니다. Odoo 코어 변경, Git commit/push, 외부 배포·발송은 수행하지 않았습니다.

다음 우선순위는 I4a의 자연어 제작 보조입니다. 현재 제작 정의의 CAS·불변 revision·컴파일·정확 후보 평가를 재사용해 변경 patch·적용·되돌림을 연결해야 합니다. 이후 I5의 실패 재현·지식/Agent 자산 개선과 기존 Factory 연결을 진행합니다. canvas·분기/반복, PDF/OCR·의미 검색, 세부 자료 ACL·보존/삭제·자동 재평가, 운영 Release·상시 worker·실제 POS와 운영 경보는 별도 미구현 범위입니다.
