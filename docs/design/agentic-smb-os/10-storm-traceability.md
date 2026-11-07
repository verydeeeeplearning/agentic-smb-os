# STORM 연구 반영과 전체 설계 인수 대조

작성일: 2026년 11월 6일  
상태: 설계 기준선 v0.2 · 연구 반영 완료 · 제품 구현·실제 실행 인수 전  
연결 정본: [전체 설계](README.md), [연구 원문 목록](../../research/storm-20261106/README.md)

## 1. 이번 개정의 의미

v0.1은 STORM 첨부 Markdown의 목차를 확보한 시점의 설계였습니다. 이후 사용자가 제공한 [공개 아티팩트](https://claude.ai/artifact/TEQFyKxtVk2fKDzYpuUNct)를 실제 브라우저로 열어 연결 본문을 확인했습니다. HTML 35개, 통합 상세 본문 19개, 참조 이미지 475개와 추출 텍스트를 보존하고 길이·hash·이미지 형식을 대조했습니다. 수집 실패는 0개입니다. 이는 원래 vault·시험 원본·raw trace 전체를 확보했다는 뜻은 아닙니다.

이번 v0.2는 그 연구에서 확인한 기능·사용 흐름·실험 실패를 제품·데이터/API·실행·Connector·Factory/출시·보안/평가·빌더 계약에 반영한 개정입니다. 지식 생명주기와 자연어 제작 보조는 별도 상세 문서로 추가했습니다. 기존 고객 격리·위임·Operation·미확인 효과 대사·불변 배치·native Factory 구조를 유지했습니다.

이 문서의 “반영 완료”는 정상 입력부터 저장·화면·실행·평가·출시까지 설계 계약과 인수 조건을 연결했다는 뜻입니다. UI·API·worker·모델·배포가 구현되거나 실행됐다는 뜻은 아닙니다. 문서 안의 지시·명령 예시는 분석 대상 자료로 읽었으며 실행 권한으로 사용하지 않았습니다.

## 2. 근거의 종류와 정본

| 구분 | 이 설계에서 사용하는 방식 | 확대하지 않는 주장 |
|---|---|---|
| 연구자의 관찰 | 당시 화면·API 응답·행동 기록에서 기능·마찰·실패를 추출 | 오늘의 제품에서 동일하게 동작한다는 보장 |
| 원 연구의 실험 | 자료·문항·구성·시점·분모·계측 범위를 함께 인용 | 모든 고객·업종·문서·모델의 성능 순위 |
| 회사 설명·지원 표기 | 해당 시점의 주장·기능 후보로 표시 | 실제 계정 권한·품질·모든 형식 보장 |
| 아키텍처 추정 | 재현할 필요가 있는 설명으로 유지 | 확인하지 못한 내부 DB·서비스의 실재 |
| 우리 설계 결정 | Odoo·기존 Factory·업무 권한에 맞춰 채택·변형 | STORM에서 이미 확인한 기능이라는 소급 |
| 구현 후 인수 | 고정 사례·실제 모델 trace·DB·원천·화면으로 확인 | 문서 수·검사 계획·단위 테스트만으로 검증 완료 |

연구는 주로 2026년 10월 25~27일 Trial·합성/공개 자료 조건입니다. 이번에는 현행 STORM의 플랜·가격·보안·모델·채널을 재시험하지 않았습니다. 원문 취득 당시의 [설계 공백 보고서](../../research/storm-20261106/STORM_원문확인_및_설계대조_20261106.md)는 과거 상태를 보존합니다. 현재 설계의 반영 여부는 이 문서와 v0.2 정본을 따릅니다.

| 근거 묶음 | 로컬 정본 | 사용하는 내용 |
|---|---|---|
| 기능·여정·디자인 | [기능 분석](../../research/storm-20261106/analysis-platform-ux.md), [features](../../research/storm-20261106/text/p/features.txt), [journeys](../../research/storm-20261106/text/p/journeys.txt), [design](../../research/storm-20261106/text/p/design.txt) | 제작·지식·시험·배포 흐름, 실제 UI 조작과 마찰 |
| Act·워크플로우 | [Act](../../research/storm-20261106/text/p/exp_act.txt), [W](../../research/storm-20261106/text/p/exp_w.txt), [TP](../../research/storm-20261106/text/p/exp_tp.txt) | 자연어 변경, 적용/결과 차이, 변수·루프·오류 |
| 품질·후속 실험 | [실험 분석](../../research/storm-20261106/analysis-experiments.md), [followup](../../research/storm-20261106/text/p/followup.txt), [quality](../../research/storm-20261106/text/p/quality.txt) | 검색 구성·파싱·비용·롤백·API 실행의 조건 |
| API·아키텍처 | [API 분석](../../research/storm-20261106/analysis-api-architecture.md), [api](../../research/storm-20261106/text/p/api.txt), [arch](../../research/storm-20261106/text/p/arch.txt) | canonical 변환, stream·usage·노출, 버전·복귀 범위 |
| 모순·누락 | [review](../../research/storm-20261106/text/p/review.txt), [ops](../../research/storm-20261106/text/p/ops.txt), [coverage](../../research/storm-20261106/text/p/coverage.txt) | 후속 기록 우선순위·계측 누락·미시험 구분 |

## 3. 기능·UI/UX의 수용·변형·제외 결정

| 연구에서 확인한 대상 | 결정 | Agentic SMB OS의 구체 설계 |
|---|---|---|
| 지식 등록→변환→미리보기→검색 | 수용·보완 | 원문/변환 대조·교정 revision·quality/privacy/index 축·corpus/snapshot·현재 ACL |
| canvas와 설정 패널·시험 패널 | 수용·보완 | Owl 기반 GUI, 목록/키보드 대체 편집·오류 위치 이동·좁은 컨테이너 적응 |
| 자연어 제작·변경 요약·적용·되돌림 | 수용·보완 | 제한된 authoring session·불변 patch·base CAS·scope·필드 diff·원자 적용·새 revision 되돌림 |
| Act의 필드별 before/after | 신규 개선안으로 구분 | 원 연구는 요약·개수·적용/되돌림을 확인했습니다. 세부 필드 diff는 우리 설계입니다. |
| JSON 편집·가져오기·내보내기 | 수용·보완 | schema 2 canonical 정의·오류 버퍼 보존·명시적 v1 이행·참조 재연결·비밀 제외 |
| 11종 팔레트 | 의미별로 변형 | 연구의 11종은 START/END 제외입니다. 우리 10종은 start/end 포함이며 직접 숫자를 비교하지 않습니다. |
| 변수 대입·후처리 | 제한해 수용 | typed literal/reference·변수 scope·등록 pure formatter/mapper·업무 계산은 ERP 도구 |
| 루프·병렬 실행 | 제한해 수용 | bounded iterate·고정 manifest/cursor·필수/참고 read join·취소 실제 종료/usage |
| Function 노드 | 임의 코드 실행 제외 | 연구에서 실제 Python 실행·출력이 확인되지 않았습니다. 등록 도구와 배포된 compiler만 사용합니다. |
| 일반 검색·agentic RAG | 작업에 맞게 수용 | standard/iterative/exhaustive, profile·고정 범위·coverage·실제 인용 평가 |
| 피드백의 지식 반영 | 검토 경로로 변형 | 접수→분류→교정 후보→고정 평가→index/snapshot→asset 출시→결과 확인 |
| 문서·표 산출물 | 수용·보완 | 실제 파일 bytes·내용·단위·표·인용·권한·다운로드·삭제 영향 확인 |
| 버전·Live 복귀 | 수용·범위 명확화 | 새 ReleaseRecord·배치 snapshot, Dev·기존 Goal·unknown·지식·원장 복귀 각각 구분 |
| STORM 내부 구조·API 이름 | 복제하지 않음 | 기존 Odoo 데이터·SDK·Factory 정본에 맞는 신규 계약으로 작성 |
| 전체 지원 형식·모델/채널·가격 표기 | 확인 게이트 유지 | parser profile·실제 계정·서비스 capability·가격/usage 확인 뒤 활성화 |

### 3.1 노드 의미의 대응

| STORM 팔레트 의미 | 우리 노드·계약 | 추가 보호 조건 |
|---|---|---|
| LLM | agent | 조회·구조화 후보만 생성, 실제 쓰기는 최신 guard를 통과한 신뢰된 executor에서 수행 |
| 검색·agentic RAG | knowledge + retrieval profile | 후보/실제 인용·표·다문서·전체 범위·한도 구분 |
| IF/ELSE | condition | 타입·빈 분류·미정의 라벨 검사, 임의 표현식 금지 |
| 루프 | iterate 또는 wait | 리스트 항목 반복과 장기 대기·Goal 재계획 구분 |
| API | read/action | 등록 effect·인증·최신 위임·멱등/대사 검사 |
| Function | 등록 pure transformer 또는 도구 | 자유 코드·셸·SQL·임의 URL 실행 없음 |
| 변수 대입 | typed variable/binding | 선언 scope·단일 writer·명시 reducer |
| 후처리 | 등록 formatter/mapper | null·단위·정밀도·출처 보존 |
| 문서 생성 | action + artifact | 파일 저장·내용 평가·현재 ACL·별도 발송 효과 |
| 응답 | verify/end + 응답 projection | 답변 종료와 업무 완료 구분 |

start·wait·verify 등은 우리 업무 실행 경계에서 필요한 공개 의미입니다. 팔레트를 늘리는 것보다 같은 의미가 GUI·JSON·runtime·평가에서 일치하는지를 우선합니다.

## 4. ST01~ST14 반영 대조

각 행의 상태는 **설계 반영**입니다. 인수 사례는 구현 후 확인할 기준이며 현재 통과 결과가 아닙니다. 모델·API 필드는 [02](02-data-api.md), 상태 실행은 [03](03-agent-runtime.md), 전체 수용은 [06](06-security-operations-evaluation.md)이 정본입니다.

| ID | 연구 교훈 | 반영한 정상 경로·계약 | 문서·인수 연결 |
|---|---|---|---|
| ST01 | 업로드·변환 완료와 정확성·검색 준비가 다름 | artifact 저장·검사→source/source_revision 연결→parse job→교정/review→index job→corpus→snapshot | [08](08-knowledge-lifecycle.md) K01~K12, [01](01-product-ux.md) UX13~15, T34~36 |
| ST02 | 자연어 적용이 업무 결과 성공을 뜻하지 않음 | authoring session/request→patch→scope/compile/test→application/reversion→새 DraftRevision | [09](09-authoring-assistant.md) AU01~10·AU15~16, UX17~18, T50 |
| ST03 | 시각·JSON 편집 사이 표현·오류 차이 | 같은 schema 2 정의·CAS·오류 버퍼·import/export·v1 이행 보고 | [07](07-builder-contract.md) B13·B18, AU11~12, UX19~20 |
| ST04 | 검색 후보가 정답 근거처럼 보일 수 있음 | retrieval run→candidate/insufficient/cited claim→답변 span·source selector·현재 권한 | 08 K13·K19~21, UX16, T45·T48 |
| ST05 | 빈 출력·length·한도 종료의 조용한 성공 | NodeResult 6종·error_code·성공 port 기본 ok·의미 verify·iterate 미처리 목록 | 07 B10·B15~16·B21, 03 제어, T37~40 |
| ST06 | 부모 오류 뒤 자식 실행·일반 오류만 표시 | required/optional all_required join·실제 cancel/usage·권한/원천/불명 효과 분류 | 07 B17, 06 R02·R09, T41~43 |
| ST07 | agentic 검색의 큰 평균/꼬리 사용량·보조 모델 | retrieval profile·actual/helper/vision/embedding/rerank allowlist·배정/예약·usage 대사 | 08 K14~15, 03 예산·모델, T33·T44·T47·T53 |
| ST08 | 피드백·oracle·지식 변경의 혼입 | feedback case→triage→교정 후보·독립 평가→새 index/snapshot/bundle→운영 확인 | 08 K22~23, [05](05-factory-release.md) 개선 경로, T49·T51 |
| ST09 | UI/API/JSON 값·큰 ID·호환성 차이 | canonical adapter·typed 값·문자열 ID·round-trip·명시 capability·실제 SDK 시험 | 02 API·migration, 07 B14·B18, AU06·AU11 |
| ST10 | Dev·Live·체크포인트·복원 범위 혼동 | 불변 AgentVersion·candidate bundle·새 ReleaseRecord·DeploymentSnapshot·기존 Goal pin | 05 복귀 matrix, 07 B11~12·B19, K24, T51~53 |
| ST11 | raw stream·로그·원문 URL 정보 노출 | 모델/trace/화면/export별 projection·현재 ACL ticket·삭제 사본 추적·재접속 cursor | 06 보호·관측, 08 K03·K21·K25~26, T45~46·T48 |
| ST12 | 채널 표기·문서·실제 계정 권한 차이 | provider/service/account별 capability·권한 게이트·Connector 원천 대조 | [04](04-connectors.md) C14·C16~20, 01 연결 화면 |
| ST13 | 변수·루프 scope·산출물 실제 내용 실패 | typed variable·명시 accumulator·stable item·registered renderer·artifact bytes/내용/ACL | 07 11~14절·B14~B20, T39~40·T54 |
| ST14 | canvas 연결·초점·좁은 화면 마찰 | 목록/키보드 연결·오류 node/field 이동·유지되는 문맥·적응형 패널 | 01 UX10·UX13~24, 07 B13, AU11 |

## 5. 검색·파싱 실험에서 실제로 가져온 결정

### 5.1 43문항 검색 구성 비교

원 연구는 11문서·26페이지에 대한 43문항을 구성별 한 번 실행하고 Dev 로그를 비교했습니다. 아래 token은 그 범위의 보고값이며 원화 비용·실제 API 총비용·우리 제품 목표가 아닙니다.

| 구성 | 정답/부분/오답 | 평균 token | 최대 token | 해석 |
|---|---|---|---|---|
| V0 기본 검색 | 40/0/3 | 11,779 | 20,965 | 일부 문서 학습 시점 혼입이 있어 완전 통제 비교가 아님 |
| V1 top_k 10 | 41/0/2 | 2,840 | 5,452 | 이 표본의 정답 수가 가장 많음. 1문항 차이의 일반 우위는 미확정 |
| V2 확장 축소 | 40/0/3 | 2,791 | 5,223 | 설정 변화와 누락·거절·비용을 함께 확인할 필요 |
| V3 vision off·엄격 인용 등 | 40/0/3 | 2,677 | 5,142 | 품질 최고가 아니라 비용·지연·인용 행동의 절충. 여러 설정이 동시 변경됨 |
| V4 agentic RAG | 40/1/2 | 28,211 | 83,675 | 이 사실/표 묶음에서 큰 사용량과 추가 정답 이득 없음. 부분 1개를 정답으로 합치지 않음 |

따라서 우리 제품은 고정된 top_k 10·vision off·V3를 모든 업무의 최적값으로 강제하지 않습니다. 사실·표·부정·다문서·전체 열거·계산·근거 부족 사례를 고정하고 profile별 정답·거절·인용·coverage·평균/최대·반복 분산을 비교합니다. 기본값은 제한된 standard 검색에서 시작하되 실제 업무에 맞는 반복 탐색만 허용합니다.

자율적인 업무 Agent와 검색 내부의 agentic RAG는 다른 선택입니다. 반복 검색이 비싸다는 결과를 점주의 업무를 사람이 매번 판단하는 제품으로 축소하는 근거로 쓰지 않습니다. 도메인 목표 수행과 자료 검색의 제어·예산을 분리합니다.

### 5.2 116셀 파싱 비교

| 채점 | STORM | 비교 추출 | 설계에 반영한 의미 |
|---|---|---|---|
| strict | 100/116, 86.2% | 112/116, 96.6% | 숫자뿐 아니라 머리글·대상·단위·조건 귀속 확인 |
| 값만 비교 | 112/116, 96.6% | 112/116, 96.6% | strict와 다른 지표, 단순 숫자 일치로 정확성 보장 금지 |
| S10 제외 | 100/100 | 96/100 | 한 문서의 글리프·렌더 조건이 순위를 바꿀 수 있음 |

S10은 한글이 보이지 않는 렌더에서 그럴듯한 머리글이 생성된 사례입니다. Type 3 원본 오류 뒤 재렌더가 사용된 사례도 있습니다. 따라서 parser 성공·안전 배지·다운로드 가능을 내용 검토 통과로 해석하지 않습니다. 원문/변환 비교, 원본과 파생 입력 보존, 표/셀 locator, 충실도·값·귀속 채점을 별도로 둡니다. 원본 실패와 재작업의 시간·비용도 기록합니다.

이 비교는 문서별 한 번·비블라인드 채점과 입력 차이·부분점 등의 한계가 있습니다. 비교 추출은 문서별 최선 조합을 사용했으므로 단일 자동 파이프라인의 측정 결과로 표시하지 않습니다. 모든 PDF·HWP/HWPX·스캔·표의 제품별 우열로 일반화하지 않습니다. 형식별 실제 parser·표본·실패 모드를 확인해야 지원을 확정합니다.

### 5.3 Act·분기·반복·산출물

초기 제공처 500은 후속 Act 시험에서 재현되지 않았습니다. 특정 날짜의 실패율을 영구적인 기능 신뢰도로 쓰지 않습니다. W03처럼 변경이 적용됐지만 표가 비어 있거나 W05처럼 서버 검증을 통과하지 못한 사례를 별도의 회귀 유형으로 보존합니다.

제작 경로의 성공은 요청 접수→patch 생성→범위/정적 검사→초안 적용→합성 시험→실제 모델 의미 평가→게시/배치로 나눕니다. 각 단계는 정확한 candidate hash를 검사합니다. assistant의 자기 평가나 “적용했습니다” 문장으로 의미 평가를 대신하지 않습니다.

iterate 5개 중 상한 3개, 빈 분류, 잘린 구조화 출력, 참고/필수 병렬 실패, 부모 종료 뒤 자식 사용량, 실제 내용 없는 파일 버튼을 각각 인수 사례로 만들었습니다. 문서가 실제 실행되는지는 구현 후 trace와 저장·파일·화면으로 확인합니다.

## 6. API·한도·stream·복귀 기록의 해석

| 항목 | 원 연구의 관찰·차이 | v0.2에서 정한 계약 |
|---|---|---|
| API 범위 | 27개 호출·성공 경로 18개. 권한·실패 조합 전체 검증은 아님 | endpoint 개수와 인수 완료를 합산하지 않음. 정상 생성·변경·조회·취소 경로를 함께 설계 |
| OpenAI 호환 | 인증·stream·오류·무시되는 파라미터 차이 | 설치 SDK·tool/structured output 동시 지원·usage·취소를 실제로 확인. 새 호환 공개 API는 요구 범위에서 제외 |
| token 한도 | 두 호출 26,715+41,738=68,453. 이전 36,693을 더해 월 누적 105,146 | 한 호출 68k로 표현하지 않음. 계정 admission·Run/자식 예약·reported/estimated/unavailable usage 구분. reported가 청구 검증을 뜻하지 않음 |
| W08 비용 | 총 보고 28,366과 노드 합 30,066 차이 | 정확한 노드별 비용 비중을 확정하지 않음. 계측 범위·누락·합계 대사 필요 |
| 원시 stream | 답변 외 내부 문맥·모델·usage·다운로드 참조 포함 | raw를 Owl에 직접 전달하지 않음. 허용 사건 projection·현재 ACL·cursor 재조회 |
| 완료 신호 | 첫 답변 뒤 메타데이터·사용량이 늦게 도착 | answer_final·stream_closed·run_finished·Goal 상태 구분. 단절 시 새 실행 대신 저장 상태 복원 |
| 실제 모델 | UI 선택 목록과 호출 모델 ID의 차이 | 주/보조/vision/embedding/rerank allowlist·실제 응답 ID·fallback/지역 정책 검사 |
| Live 복귀 | 후속 E6은 옛 Live를 가리키는 새 배포 행. Dev 유지 | 복귀는 새 적용 기록, 초안 자동 덮어쓰기 없음. 진행 Goal snapshot·unknown 유지 |
| 지식 복귀 | 후속 E6에서 지식 변경 없음 | 해당 실험으로 지식 복귀 검증을 주장하지 않음. corpus/snapshot·현재 ACL·index generation별 별도 평가 |

운영 요약의 v2=V3와 상세 후속의 v3=V4는 추천 구성과 마지막 API 시험 배포의 차이로 남깁니다. 초기 아키텍처의 롤백 미시험과 후속 E6의 관찰도 시점별로 구분합니다. 반복 DELETE의 404는 그 자체로 비멱등의 증거가 아니며, CORS `*`나 rate-limit header 부재로 모든 인증·제한이 없다고 결론 내리지 않습니다. 내부에 물리 DB가 두 개라는 설명 역시 추정 수준을 유지합니다.

## 7. 대표 업무를 끝까지 잇는 설계 예시

### 7.1 점주 운영 매뉴얼과 실제 재고 대응 Agent

1. 점주 매뉴얼과 메뉴 레시피를 등록합니다. 잘못 읽힌 표·단위는 원문 위치와 함께 새 교정 revision으로 남깁니다.
2. 자료 검수·민감정보·index를 통과한 corpus/snapshot과 검색 profile을 만듭니다.
3. 제작자가 GUI 또는 자연어로 “부족 재료를 점검하고 위임 범위 안에서 대응”을 구성합니다. 제작 보조는 초안 patch만 만듭니다.
4. knowledge는 업무 절차·정책을 검색합니다. 현재 판매·가용 재고·확정 BOM·예산은 ERP/Connector 도구로 조회합니다.
5. 부족 품목 목록을 고정 manifest로 반복 처리합니다. 한도·미처리·unknown·누적을 명시하고 현재 위임·lease를 다음 효과 전에 확인합니다.
6. action은 같은 Operation 경로로 실행합니다. 내부 발주 문서 생성, 거래처 전송·수락, 실제 입고를 구분합니다.
7. verify가 수량·기한·남은 부족분·실제 외부 결과를 확인합니다. 안내 문서나 파일 생성만으로 입고 목표를 성공 처리하지 않습니다.
8. 지식 오독은 교정/asset 경로, 도구 결함은 기존 Factory PR 경로, 원천 지연은 운영 대기/대사 경로로 보냅니다.

### 7.2 매출 보고서의 숫자 오류 피드백

1. Connector 수집·투영·대조 범위와 artifact 생성 입력을 고정합니다. 통화·영업일·정산일·취소·채널 연결을 보존합니다.
2. “매출이 다르다”는 피드백을 submitted로 접수하고 원천 오류·기간 정책·중복·문서 설명·renderer 오류를 분류합니다.
3. 숫자만 지식 답변으로 교체하지 않습니다. 원장 정정은 별도 권한의 Operation과 대조 영수증으로 수행합니다.
4. 수정된 보고서의 실제 파일 내용·표·합계·누락·단위·원천 참조를 확인합니다. 원본과 이전 산출물은 정책에 맞게 보존합니다.
5. 같은 고정 사례와 기존 정상 보고서를 비교하고 정확한 candidate bundle을 적용합니다. 코드 복귀·자료 복귀·원장 보정은 각각 결과를 확인합니다.

## 8. 구현 우선순위와 종료 조건

| 묶음 | 끝까지 연결할 경로 | 종료 증거 |
|---|---|---|
| P0 | 기존 고객 문맥·권한·관측→작은 Goal·Operation | 실제 허용 trace 수신·내용 조회·업무 결과 대조 |
| P1 | 파일 등록→원문/변환 검수→교정→index→검색/claim | 동일 revision·현재 ACL·표/단위·coverage·원문 위치 |
| P2 | GUI/JSON→compile→시험→불변 AgentVersion→배치 | 같은 정의 hash·실제 실행 버전·simulation/실제 모델 경계 |
| P3 | 자연어 request→patch→scope/검증→자동 초안 적용/되돌림 | 정확 base·CAS·취소·적용 영수증·입력 보존·의미 결과 |
| P4 | iterate·병렬 읽기·산출물·stream 실패 | 누락/불명·실제 종료·전체 사용량·파일·재접속 대조 |
| P5 | 피드백/실패→교정 자산 또는 기존 Factory→출시/복귀 | exact bundle·고정 회귀·실제 적용·잔여 원장/외부 영향 |

이는 전체 설계를 한 번에 구현하는 일정이 아닙니다. 각 묶음 안에서 작은 정상 업무를 끝까지 연결하고 필요한 실패를 확인합니다. 실제 데이터·모델·외부 권한이 막히면 그 동작은 미검증으로 기록하되 독립적인 계약·대역·화면 작업은 계속합니다.

구현 인수에는 사용한 코드·설정·모델/profile·corpus·compiler·fixture·배포 버전, 환경과 실제/대역 경계, trace ID/허용 로컬 근거, 기대/실제 결과·비용, 확인한 실패/복구·잔여 미검증을 남깁니다. 실제 trace 내용과 DB·파일·원천·화면을 대조하지 않았다면 Agent 검증 완료로 표시하지 않습니다.

## 9. 개정 범위와 남은 확인

수정한 정본은 README·01~07·PRODUCT이며, 08 지식·09 제작 보조·이 10 대조 문서를 추가했습니다. API와 모델을 추가할 때 UI가 요구하는 정상 생성·조회·검증·적용·취소·복구 경로도 함께 정의했습니다. 기존 Factory ready를 배포 완료로 바꾸거나, STORM API를 그대로 복제하거나, 모든 초안/업무에 반복 사람 승인을 추가하지 않았습니다.

남은 확인은 실제 구현, 설치 SDK/API 대조, parser·형식별 실측, 실제 모델·도구 trace, 계정·가격·한도, 공급자 계약·원천 대조, 키보드·확대·실제 기기 UI, 허용 환경의 배포·복구·경보 수신입니다. 원문 수집·설계 정합 검토와 이러한 제품 인수를 구분합니다.
