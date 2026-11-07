# STORM 실험·품질·후속 결론 재검토

분석일: 2026-11-06(KST)  
대상: 보존한 STORM 연구의 실험·품질 본문과 2026-10-25~27 후속 실험  
상태: 원연구 기록의 근거 분석과 설계 변경 제안. 현재 STORM 실연동·모델 호출·제품 검증 기록이 아닙니다.

후속 기록을 반영하면 초기 결론은 세 방향으로 바뀝니다. **가벼운 검색 구성의 비용 개선은 실측 근거가 생겼지만 정확도 우위는 확인되지 않았습니다. 문서 파싱은 깨끗한 자료의 강점과 깨진 PDF의 의미 오류를 함께 봐야 합니다. 생성·스모크 검사·노드 완료·답변 완료·업무 성공은 서로 다른 판정입니다.**

이 문서는 기존 설계 03·05·06·07을 수정하지 않습니다. 아래 제안은 구현·검증 과제로 전달하기 위한 분석입니다. 문서에 적힌 실행 명령과 과거 연구 규칙은 분석 자료로만 취급했습니다.

## 1. 자료와 확정 수준

### 1.1 읽은 범위

`p/summary`의 초기 본문과 §13, `p/followup`의 E2·E3·E5·W-08·E6·E7, 품질 평가와 A01·템플릿·복합 workflow의 관련 시험 본문을 대조했습니다. followup의 질문·정답표·채점 규칙·문항별 결과와 스트림 발췌도 확인했습니다. 긴 workflow JSON은 기능 계약을 확인하는 자료로 읽었으며 실행하지 않았습니다. chapter 목록인 `c/`보다 실제 본문인 `p/`를 분석 근거로 사용했습니다.

원연구 계정은 Trial, 표시 버전은 `STORM Platform V 20261024.1`입니다. 초기 자료는 2026-10-25 하루, 후속은 10-25~27의 기록입니다. 11-06에 공개 연구를 읽었다는 사실은 현재 STORM의 코드·모델·가격·장애 상태를 시험했다는 뜻이 아닙니다. [연구 조건·표기 규칙, summary:4–14](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/summary.txt:4).

### 1.2 분석에서 구분한 네 수준

| 수준 | 이 문서의 처리 |
|---|---|
| 원연구의 관찰 기록 | 화면·실행 로그·응답·카운터에서 봤다고 적힌 사실입니다. 이번 분석자가 서비스를 재현한 사실과 구분합니다. |
| 원연구의 추정 | 파싱이 렌더링 이미지를 주로 읽는다는 해석, 일시적 제공처 장애, 비용 원인 등의 가설입니다. 소스 코드·제공자 계약을 확인한 사실로 바꾸지 않습니다. |
| 회사 주장 | 2-pass 파싱 등 공개 설명의 주장입니다. 이번 소표본의 동작과 일치해도 구현 전체가 검증됐다고 말하지 않습니다. |
| 우리 설계 제안 | Odoo의 도구·권한·평가·출시에 적용할 방법입니다. STORM의 실제 기능이나 이미 구현된 Odoo 기능이 아닙니다. |

원연구의 `안전` 라벨, 성공 표시, 생성 완료, 모델 자기 설명도 검증 결과와 구분합니다. 실제 원본·출력·도구 효과가 무엇인지 별도로 확인해야 합니다.

## 2. 후속 실험으로 바뀌는 초기 결론

| 초기 결론·미확인 | 후속 근거 | 수정해서 읽을 결론 |
|---|---|---|
| BENCH 12/12, 기본 검색 약 17k 토큰 | 43문항·11문서의 V0~V4 비교 | 초기 12문항 성공은 유지되지만 고객·문서 전체 정확도로 일반화하지 않습니다. top_k 축소의 큰 비용 차이는 후속 표본에서 확인됐습니다. |
| 경량 구성 7.1k와 비용 개선은 1회·추정 중심 | V1 2,840, V3 2,677 토큰/질의 | 같은 후속 표본의 Dev 로그값으로 갱신합니다. 실과금·다른 corpus의 숫자와 섞지 않습니다. |
| 표를 문장화한 파싱이 정확도를 받친다는 추정 | strict 100/116, 값만 112/116, S10에서 귀속 오류 | 값·단위·행/열 귀속·원문 충실도를 분리합니다. 문장화가 검색 정확도의 원인이라는 독립 인과 실험은 여전히 없습니다. |
| Act 실패가 제공처 500에 집중 | 재시험에서 500은 없지만 빈 결과와 문자열 검증 실패 발생 | 제공처 장애와 생성물·검증기·변수 전달의 결함을 따로 진단합니다. 시간대 변경만으로 해결된다고 보지 않습니다. |
| W-08 미시험 | xlsx 두 시트·메모 결합과 수치 응답 통과 | 보고서형 분석 가능성은 추가됐습니다. 일부 병렬 오류·원시 파일 내용·성능 일반화는 별도입니다. |
| 롤백 미시험 | 과거 버전의 새 Live 행·Live 응답 확인 | Live 배포본 전환은 관찰됐습니다. Dev 복원·문서 rollback·진행 thread migration을 확인한 것은 아닙니다. |
| 에이전틱 비용 약 27k, UI에서만 관찰 | 같은 질문 API 26,715·41,738, 실제 누적 차감 | 호출 수·평균만으로 예산을 보장할 수 없습니다. 실제 quota와 usage를 대조합니다. |

근거: [summary §13:470–479](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/summary.txt:470), [튜닝:5–128](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:5), [파싱:773–821](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:773).

## 3. 검색 튜닝: 수치와 의미

### 3.1 43문항 비교의 정확한 범위

자료는 11건 약 26쪽, 질문은 HARD 31개+기존 BENCH P0 12개입니다. 문항마다 새 대화, Dev 빌더 시험이며 한 문항·한 변형당 1회입니다. 자동 핵심 값/거절 판정 후 의심 사례를 사람이 보정했습니다. 아래 토큰은 **빌더 로그값**이며 과금 차감이 아닙니다. [followup:5–9, 124–128](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:5).

| 변형 | 설정 | 정답/부분/오답 | 토큰 평균/최대 | 시간 평균/최대 |
|---|---|---|---|---|
| V0 | top_k 30, 기본 확장, vision on | 40 / 0 / 3 | 11,779 / 20,965 | 7.7 / 12.5초 |
| V1 | top_k 10, 나머지 기본 | 41 / 0 / 2 | 2,840 / 5,452 | 6.9 / 12.4초 |
| V2 | top_k 10, 확장 160/320 | 40 / 0 / 3 | 2,791 / 5,223 | 6.9 / 11.1초 |
| V3 | V2+vision off+엄격 인용·근거 없는 수치 금지 | 40 / 0 / 3 | 2,677 / 5,142 | 5.4 / 7.9초 |
| V4 | 에이전틱 RAG, max_round 5·90초·all·표 검색 | 40 / 1 / 2 | 28,211 / 83,675 | 15.3 / 51.5초 |

원문 표: [followup:10–77](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:10). 40·41은 **43문항의 개수**입니다. V4의 부분 1개를 정답에 더해 41/43으로 쓰지 않습니다.

### 3.2 채택할 해석

- top_k 30→10의 비용 차이가 가장 큽니다. 이 표본에서는 정답 손실이 없었지만, V1의 한 문항 우위는 1회 실행의 변동일 수 있습니다.
- 확장 크기 변경은 2,840→2,791로 작았습니다. “확장 튜닝은 모든 자료에서 무효”라는 결론은 아닙니다. 필드의 정확한 내부 의미도 연구 과제로 남았습니다.
- V3는 정확도 최고가 아닙니다. 비용·속도·인용·근거 없는 숫자 대신 거절한다는 행동이 개선됐습니다. 인용은 38/43이며, 정당한 파생 계산도 거절하는 손실이 있습니다.
- V3는 vision·프롬프트 등 여러 설정이 함께 바뀌었습니다. 개선을 vision off 하나의 효과로 분해하지 않습니다.
- V4는 이 단순 사실·표 질문 묶음에서 평균 토큰이 크고 정확도 이득이 없습니다. 이것을 모든 자율형 업무 Agent가 불필요하다는 증거로 사용하지 않습니다. 업무 행동 선택과 지식 검색 내부의 반복 탐색은 다른 설계입니다.

근거: [followup:79–88](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:79). V0 앞 36문항은 P02 재학습 전, 해당 P02 7문항은 학습 후 재실행됐습니다. V1~V4와 완전히 같은 corpus 시점이 아니며 연구도 이 영향이 작다는 판단을 미검증으로 남겼습니다.

**설계 제안:** `knowledge`/조회 도구는 먼저 필요한 문서·범위·coverage를 좁히고, 단순 조회와 다문서 탐색의 profile을 나눕니다. top_k=10을 제품 전역의 불변 기본값으로 복제하지 않습니다. 문서 수·중복·부정 질문·전체 열거 과제를 포함한 고정 corpus로 품질·거절·인용·평균과 꼬리 비용을 같이 비교합니다.

## 4. 파싱: 숫자가 맞아도 의미가 틀릴 수 있음

### 4.1 116셀의 서로 다른 지표

| 구분 | 값 | 판정 범위 |
|---|---|---|
| ours 최선 추출 | 112/116, 96.6% | 문서별로 다른 로컬 추출기를 고른 기준선입니다. 단일 제품·자동 pipeline 점수가 아닙니다. |
| STORM strict | 100/116, 86.2% | 값·단위·행/열 귀속까지 맞아야 합니다. |
| STORM 값만 | 112/116, 96.6% | 머리글 귀속을 포함한 정확도와 다릅니다. |
| S10 제외 | STORM 100/100, ours 96/100 | 차이가 한 문서에 집중됐다는 민감도 확인입니다. 표본의 우열 순위가 안정적이지 않습니다. |

원문: [followup:774–821](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:774). 11문서·문서당 1회·단일 비블라인드 채점입니다. 규칙 보충과 부분점이 있으며 P02는 STORM에 재렌더 PDF, ours에 원본 PDF를 넣었습니다. 원본 학습 실패의 비용·시간도 위 점수에 포함하지 않았습니다. [한계:1102–1109](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:1102).

### 4.2 S10 glyph와 머리글 오류

S10 PDF는 한글이 텍스트층에 있으나 화면에 그려지지 않는 자료입니다. 원본 뷰어에서도 한글 머리글·단위·할인·가산 설명이 보이지 않았습니다. 변환본은 보이는 숫자에 다른 머리글을 붙였고 남녀 구분과 일부 조건을 잃었습니다. 숫자 12개가 맞아도 strict는 0/16입니다. “안전” 표시도 있었습니다. **깨진 입력에서 의미를 추정해 채운 오류**이지 정상적인 병합표 전체의 정확도를 대표하는 시험이 아닙니다. [followup:816–821, 1176–1207](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:816).

또한 S01과 S10의 숫자가 같아 검색 답이 S01에서 우연히 맞을 수 있습니다. 이 질문 세트로 S10 단독 RAG 정확도를 판정하지 않습니다. 렌더링 이미지 중심 처리라는 설명은 관찰에 맞는 **원연구의 추정**이며 파서 소스를 확인한 사실은 아닙니다. [followup:2175–2180](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:2175).

### 4.3 보존할 강점과 별도 검사가 필요한 부분

구 HWP·HWPX·스캔·DOCX·XLSX에서 좋은 값 보존이 기록됐습니다. 구 HWP 박스표는 STORM이 로컬 단일 추출기보다 나았고, 스캔 1쪽은 8/8줄 일치했습니다. 이를 지원 형식 전체·모든 스캔의 정확도로 확대하지 않습니다. 한컴 Type 3 PDF는 두 번 학습 실패했지만 재렌더 뒤 성공했습니다. [followup:1079–1109, 1120–1210](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:1079).

표·목차의 문장화는 검색에 유리할 수 있으나 수식 기호·시트 이름·원문 인용을 잃을 수 있습니다. 단어 탈락·치환·문장 삽입도 기록됐습니다. “숫자 오류 0”을 본문 충실도나 의미 보존의 통과로 쓰지 않습니다. [오류 E0~E11:1011–1077](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:1011).

**설계 제안:** 원문·시각 렌더·추출 텍스트·정형 표·검색용 서술문을 구분합니다. 금액·수량·단위·행/열 식별·조건 귀속은 정형 도메인 결과로 검증하고 설명용 문장만으로 원장 효과를 준비하지 않습니다. 변환 결과 정정은 parser/content version·재색인 완료·사용 Goal의 근거와 연결해야 합니다. “안전”과 “변환 정확도 확인”은 별도 표시입니다.

## 5. Act: 일시 장애 해소 뒤에도 의미 검증이 필요

초기 W 계열 기록은 7회 중 성공 2·간소판 1·실패 4이며 실패는 같은 시각 제공처 500으로 설명됐습니다. A01 2회까지 합친 summary의 9회 통계와 분모가 다릅니다. 평상시 성공률로 읽지 않습니다. [quality:296–350](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/quality.txt:296), [summary:11](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/summary.txt:11).

후속 E5의 두 재시험에서는 500이 재현되지 않았습니다. 이는 일시 장애 가설과 맞지만 제공자 원인을 독립적으로 입증한 통계는 아닙니다.

| 사례 | 후속 관찰 | 수정된 결론 |
|---|---|---|
| W-03 | 1분 51초에 생성·실행 검사·반영 성공. 실제 표는 머리글만 있고 본문이 비었습니다. | 생성·스모크 통과와 업무 성공이 다릅니다. 변수 scope/반환 누락은 원인 가설이며 확정 전입니다. |
| W-05 | 정적·실행 검사 통과 후 요청 문구 검증이 두 번 실패해 반영하지 않았습니다. 변수 문법 교정과 리터럴 비교가 충돌했습니다. | 제공처 정상화만으로 해결되지 않습니다. 의미 검증과 문구 그대로 표시 검증을 구분해야 합니다. |
| CONCAT | 초기 ADD 문자열 문제와 달리 후속 Act가 CONCAT을 선택했습니다. | “문자열 누적 기능이 없다”는 초기 결론은 수정해야 합니다. 다만 loop 안팎 값 전달의 실제 실패는 남습니다. |

근거: [followup:2181–2219](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:2181). 원연구의 재시험 “1/2 성공”은 **반영 성공**의 집계입니다. W-03의 실제 결과가 불합격이므로 이를 기능 성공률 50%로 가져오지 않습니다. W-05의 최종 분류·이관 경로는 이번에도 실행하지 못했습니다.

A01에서는 추론형 모델에 output 한도 32가 적용돼 reasoning token에 소진되고 content가 비었습니다. 경고·length 종료가 있었지만 정상 ELSE로 빠져 근거 없는 응답이 나왔습니다. 수정 뒤 분기·응답이 개선됐습니다. “토큰을 무제한으로 늘린다”를 답으로 복제하지 않고 모델별 output/reasoning 한도·빈 결과·도구/구조화 계약을 함께 검증합니다. [exp_act:50–77](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/exp_act.txt:50).

**설계 제안:** 빌더 생성물과 Factory 후보 모두 schema→compile→smoke→사례별 의미·효과→실제 결과의 판정을 분리합니다. 모델이 생성한 예상 답이나 자기 설명은 oracle이 아닙니다. 기존 native Codex/Claude harness는 유지하며, 실패를 환경·계약·변수·모델로 분류한 최소 회귀 자료를 추가합니다.

## 6. W-08과 병렬 실패

W-08은 Act 생성물이 아니라 수작업 JSON입니다. S04의 분기·연간·메모를 결합한 질문에서 기대 수치와 일치했고 28,366 토큰·41.9초가 기록됐습니다. docx 다운로드 버튼은 보았지만 파일을 내려받아 본문·폰트·표를 검증하지는 않았습니다. [followup:2489–2516](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:2489).

참고 환율 API를 500으로 바꾼 시험에서는 전체 사용자 응답이 약 1초에 일반 오류로 끝났지만 다른 에이전틱 갈래는 45.6초까지 계속됐습니다. 필수 호출과 참고 호출의 실패 정책이 구분되지 않았고 자식 취소·잔여 비용 확인이 필요하다는 근거입니다. [followup:2517–2564](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:2517).

문서 표 크래시는 초기 W-02의 Act 표 구성에서 재현됐지만 W-08의 Markdown 표 문자열에서는 재현되지 않았습니다. 같은 입력·구성이 아니므로 “수정됐다” 또는 “모든 표가 깨진다”로 결론 내리지 않습니다. 또한 해설에 원자료에 없는 가정 계산이 추가됐습니다. 수치 정답과 근거 충실도를 별도 평가해야 합니다.

**설계 제안:** 필수 읽기 실패 시 남은 읽기 자식을 취소하고 실제 종료·사용량을 확인합니다. 참고 읽기 실패는 사전 정의된 누락 표시·저하 경로로 진행할 수 있습니다. 이미 dispatched된 쓰기는 병렬 부모 실패 때문에 “취소 완료”로 처리하지 않고 기존 Operation 대사를 유지합니다. 빌더 node fail policy·join policy는 허용된 정형 enum으로 정하고 임의 코드 fallback을 받지 않습니다.

## 7. 실제 API 사용량·한도·스트림

### 7.1 Dev 수치와 과금 수치 분리

E7은 동일한 쉬운 S04 질문을 두 경로에서 각각 한 번 호출했습니다. 첫 호출은 `/api/v2/answer/stream`, 두 번째는 OpenAI 호환 stream입니다. 답은 둘 다 맞았으나 탐색은 1라운드와 2라운드로 달랐습니다. endpoint 차이와 비결정적 실행이 섞여 있으므로 지연·비용 차이를 endpoint의 인과 효과로만 계산하지 않습니다. [followup:3202–3248](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:3202).

| 지표 | 호출 1 | 호출 2 |
|---|---|---|
| usage prompt/completion/total | 25,463 / 1,252 / 26,715 | 37,840 / 3,898 / 41,738 |
| 탐색 라운드 | 1+최종 | 2+최종 |
| 첫 진행 | 573ms | 없음 |
| 첫 답변 token | 8,863ms | 30,033ms |
| 마지막 답변 delta | 9,124ms | 30,467ms |
| stream 종료 | 10,883ms | 35,219ms |

이 값은 해당 API 실행의 usage와 월 토큰 차감의 관찰이며, 원화 청구 단가·회사 원가·고객 ROI가 아닙니다. 두 호출 합은 68,453입니다. 기존 36,693에 더하면 105,146으로 기록된 월 누적과 일치합니다. “한 번에 68k” 또는 V3의 Dev 비용 2.7k가 실제 API 비용이라고 쓰지 않습니다. [ops:102](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/ops.txt:102).

summary는 시작 때 한도를 검사해 완료 뒤 초과할 수 있었고 이후 API가 즉시 `403 TRIAL_PLAN_TOKEN_LIMIT_EXCEEDED`였다고 기록합니다. 이것은 당시 관찰·연구 해석이지 내부 admission 코드나 현행 약관을 확인한 사실은 아닙니다. 한도 뒤 빌더 시험은 하지 않았고 나머지 API 후속도 중단됐습니다. [summary:478](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/summary.txt:478).

**설계 제안:** 평균 예상량·호출 횟수만 보지 않고 최대 토큰 예약·전역 admission·실제 usage 대사를 사용합니다. 입장 검사 뒤의 단일 호출·병렬 자식이 한도를 넘는 사례를 포함합니다. provider의 강제 상한이 없으면 이를 보장한다고 표시하지 않습니다. 비용·quota·Dev 로그·노드별 합계의 기준을 저장합니다.

### 7.2 스트림의 완료와 내용 공개

원연구의 네이티브 진행 이벤트는 round_start·task_result·round_result·final_start·final_result 5종입니다. force_start·max_round_start는 문서상 이름만 있으며 이 두 호출에서는 보지 못했습니다. OpenAI 호환에는 답변 delta만 오고 상세 결과가 마지막에 모였습니다. final_result·답변 delta 완료 뒤에도 outputs·contexts·종료 이벤트가 이어졌습니다. 답변 끝과 요청 끝·업무 완료를 구분해야 합니다. [followup:3205–3267](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:3205).

원시 frame에는 큰 청크·기억·내부 모델·사용량과 120초 presigned 원본 URL이 포함됐습니다. 이 분석은 그 URL·비밀을 복사하거나 사용하지 않았습니다. [followup:4143–4154](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:4143).

**설계 제안:** Owl에는 허용된 단계·task ID·요약·답변 delta만 projection합니다. raw state·기억·다운로드 bearer URL·숨은 사고과정을 전달하지 않습니다. 실제 내부 모델 ID는 권한 있는 trace에 남기고 허용 model profile과 대조합니다. stream 재접속은 저장 상태 조회이며 같은 질문 자동 재호출이 아닙니다. 진행률 %가 없으면 임의 비율 대신 단계 목록을 사용합니다.

## 8. 롤백의 확인 범위

후속 E6은 V0 배포→V3 배포→이전 v1의 Live 재배포를 수행했습니다. 새 이력 행이 생겼고 과거 Agent version 번호를 다시 사용했으며 Dev와 checkpoint 목록은 그대로였습니다. Live 패널의 응답·17,982 토큰·7.4초가 V0 방식으로 돌아간 것을 확인했습니다. [followup:3145–3194](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:3145).

확인한 것은 **Live가 가리키는 배포본 변경**입니다. Dev 복원 메뉴 실행, 두 배포 사이에 바꾸지 않은 지식 문서의 복원, 진행 중 thread의 상태 migration은 확인하지 않았습니다. 이전 배포본의 모델·검색이 비싸면 기능 복귀와 함께 비용도 되돌아갈 수 있습니다. §13의 “Dev·checkpoint 그대로”를 모든 저장소의 rollback 보장으로 확장하지 않습니다.

**설계 제안:** 05의 새 ReleaseRecord/ReleaseOperation과 07의 불변 자산·deployment snapshot을 유지합니다. 운영 배치 복귀는 새 적용 기록으로 남기고 Dev 초안을 몰래 바꾸지 않습니다. 대상 artifact·workflow·모델·도구·knowledge 참조/본문 버전 중 무엇이 복귀하는지 명시하며, 최신 ACL·철회·credential·업무 사실은 재검사합니다. 진행 Goal의 pin과 unknown 대사는 유지합니다.

## 9. 원문 내부의 갱신·집계 차이

| 항목 | 대조 결과 | 분석 처리 |
|---|---|---|
| 최종 Live 버전 | ops:40은 v2=V3, followup:3197은 10-27 마지막 v3=V4 | 추천 V3와 API 시험용 최종 배포 V4를 구분합니다. 늦고 상세한 E7을 해당 시험 provenance로 사용합니다. 현재 계정 Live라고 주장하지 않습니다. |
| 한도 초과 단위 | summary:478은 잔량 6.3만에서 시작한 호출로 압축, followup:3248·ops:102는 2회 합 68,453 | 26,715+41,738의 두 호출과 기존 누적을 보존합니다. |
| W-08 토큰 합 | 총량은 28,366, 노드 표는 27,823+542+1,701=30,066 | 원문 총량과 세부 불일치를 함께 남깁니다. “RAG 98%”를 확정 과금 배분으로 사용하지 않습니다. |
| TP01 토큰 | 헤더 42,049, 노드 81,273 | 단계·부모/자식 범위가 다른 가능성이 있습니다. 사용량 원본·중복 합산 규칙 확인 전 하나로 정정하지 않습니다. |
| 일부 제목·집계 | HARD 제목은 28문항이나 후속 실행은 31+12=43. 초기 일부 표에는 W-08 미시험 | 제목·초기 집계보다 실제 후속 실행 명세·표본 행을 기준으로 읽습니다. |

근거: [ops:40](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/ops.txt:40), [followup:3195–3248](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:3195), [W-08 세부:2523–2556](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:2523), [TP01:33–40](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/exp_tp.txt:33).

이 차이는 기록의 재검토 항목입니다. 서비스 현재 동작의 결함이나 제공자가 usage를 잘못 청구했다는 확정 근거로 사용하지 않습니다.

## 10. 현재 설계 03·06·07·05와 대조

| 주제 | 현재 설계에서 유지할 것 | 추가·명확화 제안 | 연결 문서 |
|---|---|---|---|
| 의미적 성공 | Goal·Operation·run·화면 완료 분리 | 빈 content·length·미완료 loop를 정상 success port로 보내지 않는 사례 | 03 §5·6·14, 07 §4·10 |
| 검색 비용 | 작은 도구 집합·제한 반복·profile | 조회형/탐색형 분리, corpus·retrieval profile·근거 coverage 버전, top_k 비교 평가 | 03 §6·9·11, 06 §12 |
| 전체 자료 열거 | 실제 원본과 근거 대조 | top_k 축소와 “모든 조항/모든 거래” 누락 검사를 함께 수행 | 03 §6·10, 07 knowledge/verify |
| 파싱 | 원문 참조·신뢰 수준·자료 가림 | 글꼴/렌더/텍스트층 불일치, 표 귀속·단위·본문 충실도 gate, 정정 후 재색인 증거 | 06 자료/평가, 07 knowledge |
| 생성·정적 검사 | compile·시험·게시 분리 | 리터럴 문구와 변수 참조의 명시 타입, 생성물의 실제 출력·효과 oracle | 07 §3·5·7, 05 평가 |
| 병렬 실행 | stop·하위 실행 종료 확인 | 필수/참고 읽기·join·취소 정책, dispatched 효과의 대사 예외 | 03 §5·8·10, 07 노드 정책 |
| 토큰 한도 | 예약·actual/estimated/unavailable | 입장 후 초과·다중 자식·공통 계정 동시성·헤더/노드/quota 대조 | 03 §7·11·12, 06 §4.4 |
| 관측 | 내용 조회·수신/검토 분리 | stage allowlist projection, 답변/stream/run/Goal 종료 분리, 재연결 무재실행 | 03 §12, 06 §7 |
| 모델 정책 | profile·실제 응답 model 기록 | 노드 내부 보조 모델·라우팅도 허용 범위 확인; fallback의 목적지 변경 검증 | 03 §11, 06 §5.3 |
| 개인정보 | START·metadata·오류·첨부까지 가림 | LLM 입력 마스킹 성공과 trace·대화 원문 잔존을 별도 검사 | 03 §12, 06 §8 |
| 중복 효과 | semantic key·Operation·unknown 유지 | 슬롯 변경·후속 질문·stream retry가 새 접수를 만들지 않는 회귀 | 03 §7·8, 06 외부 효과 |
| rollout/rollback | 불변 자산·snapshot·새 적용 이력 | Dev 불변·Live 실제 hash·지식 복귀 범위·비용 회귀·진행 Goal pin 확인 | 05 §11·13·14, 07 §8 |

설계 정본: [03 실행](C:/Users/aquap/Desktop/odoo/docs/design/agentic-smb-os/03-agent-runtime.md), [06 보안·운영·검증](C:/Users/aquap/Desktop/odoo/docs/design/agentic-smb-os/06-security-operations-evaluation.md), [07 빌더](C:/Users/aquap/Desktop/odoo/docs/design/agentic-smb-os/07-builder-contract.md), [05 Factory·출시](C:/Users/aquap/Desktop/odoo/docs/design/agentic-smb-os/05-factory-release.md). 위 제안은 기존 통제를 교체하거나 native Factory 실행을 새로 만들자는 요청이 아닙니다.

## 11. 추가할 인수·회귀 사례

| ID | 입력·실패 주입 | 기대 결과·증거 |
|---|---|---|
| E01 | 같은 corpus에 기본/축소 검색, 사실·부정·다문서·전체 열거 | 정답·거절·인용·coverage·사용량 평균/최대와 반복 분산을 비교합니다. top_k 하나로 승격하지 않습니다. |
| E02 | 한글 glyph 누락·텍스트층만 정상인 PDF | 의미 미확정을 표시하고 표 머리글을 생성해 확정값으로 쓰지 않습니다. 원문·렌더·추출 비교 근거를 남깁니다. |
| E03 | 같은 숫자·다른 단위/행열/상품 | 숫자 일치만으로 성공하지 않습니다. strict 귀속과 실제 도메인 금액·수량을 대조합니다. |
| E04 | 쪽 경계·수식·HWPX/PDF 동일 자료 | 값과 원문 충실도·기호·시트·각주를 별도 채점합니다. 정정 후 검색 결과 버전도 확인합니다. |
| E05 | 구조화 모델의 빈 content·length·거절·schema 오류 | 일반 ELSE의 정상 입력으로 흘리지 않습니다. 재시도 한도와 분류 실패를 기록합니다. |
| E06 | 루프의 입력 5개·한도 3회·빈 목록·subgraph 반환 누락 | 결과 3개를 전체 완료로 표시하지 않습니다. 누락·잘림·반환 계약 오류가 verify에 잡혀야 합니다. |
| E07 | 리터럴 `{{...}}`와 typed 변수 참조 | 리터럴은 그대로 표시하고 참조는 타입 검사합니다. 문자열 동일성만으로 올바른 바인딩을 거부하지 않습니다. |
| E08 | 필수 병렬 읽기 500·참고 읽기 500 | 필수 실패는 필요한 자식 취소·실제 종료 확인, 참고 실패는 명시된 저하 경로로 분리합니다. |
| E09 | 병렬 실패 시 다른 갈래가 이미 dispatched | 쓰기 취소를 가정하지 않고 같은 Operation의 결과·예약을 대사합니다. |
| E10 | 작은 잔여 예산에서 큰 단일 호출·동시 자식 | admission·예약·출력/시간 상한·미확정 usage·실제 quota를 대조합니다. 계정 전체 보장 여부도 표시합니다. |
| E11 | SSE 응답 완료 후 contexts·종료 event 지연, 연결 중단 | 저장한 run을 조회하고 자동 모델 재호출 없이 재접속합니다. 답변·stream·Goal 종료가 섞이지 않습니다. |
| E12 | raw progress의 기억·원문 URL·model metadata | Owl projection·로그·내보내기에서 비허용 내용이 빠집니다. source 내용 조회 권한은 별도 확인합니다. |
| E13 | 실제 내부/보조 model이 profile 허용과 다름 | 요청·응답 model·라우팅을 기록하고 무단 fallback을 막습니다. |
| E14 | 입력 마스킹 뒤 START·history·trace 확인 | 모델 입력만이 아니라 모든 보존·전송 사본을 대조합니다. 오탐·미탐을 분리합니다. |
| E15 | 접수 후 같은 대화의 슬롯 변경·후속 질문 | 수정 의도와 새 업무를 구분하며 기존 semantic key·Operation을 확인합니다. |
| E16 | 같은 작업에 과거 자산 Live 복귀 | 새 적용 영수증, 실제 Live hash·비용·회귀·진행 Goal pin·unknown 대사를 확인합니다. Dev는 명시 요청 없이 바뀌지 않습니다. |
| E17 | 문서 생성 표시와 실제 파일의 차이 | 허용 시험에서 실제 파일 내용·페이지·폰트·표를 확인합니다. 버튼 표시만으로 산출물 인수하지 않습니다. |
| E18 | provider 500·compiler 오류·값 전달·oracle 오류 | 서로 다른 원인으로 분류하고 최소 실패 사례를 기존 Factory 경로에 연결합니다. 실제 제품 trace 대조로 닫습니다. |

자료·금액·중복·권한은 결정론 oracle, 판단·재계획·인용은 실제 모델을 포함한 제품 경로로 평가합니다. 공급자 시험·고객 자료 사용·비용·배포 조건은 기존 권한을 따릅니다. 이번 분석에서 위 시험을 실행하지 않았습니다.

## 12. 원문 URL과 로컬 근거

| 자료 | 원문 | 로컬 시작점 |
|---|---|---|
| 공개 연구 진입점 | [Claude artifact](https://claude.ai/artifact/TEQFyKxtVk2fKDzYpuUNct) | [보존 pages.json](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/pages.json) |
| 종합·§13 | [종합 본문](https://d46c9b84-f4e0-4fde-92b6-e668a941262d.frame.claudeusercontent.com/_f/1793957377-3400/p/summary.html) | [summary:4, §13:470](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/summary.txt:470) |
| 후속 E2·E3·E5·W08·E6·E7 | [후속 실험 본문](https://d46c9b84-f4e0-4fde-92b6-e668a941262d.frame.claudeusercontent.com/_f/1793957377-3400/p/followup.html) | [followup:5](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/followup.txt:5) |
| 초기 BENCH·품질 종합 | [품질 평가 본문](https://d46c9b84-f4e0-4fde-92b6-e668a941262d.frame.claudeusercontent.com/_f/1793957377-3400/p/quality.html) | [quality:5](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/quality.txt:5) |
| A01 생성·빈 출력·수정 | [Act 체험](https://d46c9b84-f4e0-4fde-92b6-e668a941262d.frame.claudeusercontent.com/_f/1793957377-3400/p/exp_act.html) | [exp_act:50](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/exp_act.txt:50) |
| TP01·TP05·TP08·TP11 등 | [템플릿 체험](https://d46c9b84-f4e0-4fde-92b6-e668a941262d.frame.claudeusercontent.com/_f/1793957377-3400/p/exp_tp.html) | [exp_tp:5](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/exp_tp.txt:5) |
| W01~W09 | [workflow 체험](https://d46c9b84-f4e0-4fde-92b6-e668a941262d.frame.claudeusercontent.com/_f/1793957377-3400/p/exp_w.html) | [exp_w:5](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/exp_w.txt:5) |
| 운영·한도·미실시 | [연구 운영](https://d46c9b84-f4e0-4fde-92b6-e668a941262d.frame.claudeusercontent.com/_f/1793957377-3400/p/ops.html) | [ops:102](C:/Users/aquap/Desktop/odoo/docs/research/storm-20261106/text/p/ops.txt:102) |

원문 URL은 보존한 공개 연구의 provenance입니다. 현재 STORM의 기능 보증·공식 규격·재현된 실행 근거를 대신하지 않습니다. 회사 주장·추정·연구자의 권고는 각각의 확정 수준으로 유지했습니다.
