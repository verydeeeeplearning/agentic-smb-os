# Store OS 시험 모듈

로컬 시험 DB에 `agentic_smb_lab`을 설치하면 합성 POS, 합성 정산, 기반 진단, 합성 실행과 모델 진단을 사용할 수 있습니다. 시험 모듈은 [Store OS 코어](../agentic_smb/README.md)에 의존합니다. 아래는 두 모듈을 함께 사용하는 시험 환경의 기존 범위입니다.

로컬 시험을 실행할 때 `Start-Local.ps1 -Mode test -Modules 'agentic_smb,agentic_smb_lab'`로 두 모듈을 설치합니다. 기존 합성 업무 스크립트를 실행하려면 로컬 개발 DB에도 시험 모듈을 설치합니다.

- 매장 관리자: 매장 생성·편집·사용자 배정
- 매장 사용자: 배정 매장 조회·기반 진단·저장 결과 확인
- 회사·매장 전역 접근 제한과 서버 생성 참조
- 불변 진단·멱등 재요청·현재 권한 재검사
- Odoo 목록·form과 세션/CSRF 기반 API
- 합성 결제·금전 취소, 사건/거래 중복 방지·순서 역전 복구
- 원문·거래·투영·영수증·inbox/outbox·HTTP 멱등 기록
- 부분/전액 취소·취소 선도착 시나리오와 실제 저장 결과 대조
- 봉인한 시험 자산·불변 배치 snapshot과 Goal·안정된 실행 참조
- 현재 위임·lease·revision 검사, Operation·금액 예약·서명 증거 대사
- worker/executor 역할·좁은 bearer 키, unknown 예약 유지·재시작 복구
- Odoo 시험 Goal 생성·상태·예산 조회·기한 수정·중지·위임 철회 화면
- LangChain·LangGraph·공식 PostgreSQL checkpointer와 실제 모델·읽기 도구 연결
- Goal 단위 모델 예산 예약·보고 사용량 정산·실제 trace 수신·저장 결과 대조
- UTF-8 텍스트·Markdown·HTML 원문 보존, 변환 검수·교정·승인·불변 색인
- 현재 매장 권한·철회 검사, PostgreSQL 키워드 검색·실제 인용 출처 대조
- 같은 정의를 편집하는 단계 목록 GUI/JSON, CAS 수정 이력·순차 컴파일
- 정확한 후보의 실제 모델 평가를 요구하는 불변 합성 자산 게시·게시본 실행
- 선택 단계의 자연어 변경 제안·필드 비교·정적 검사, CAS 적용·되돌림·취소·같은 요청 재접속
- 검색 실패 피드백·고정 사례, 같은 자산 버전의 기준선/후보·예산 보호 비교, Linux 검사와 게시 조건
- 별도 출시 제어와 분리한 Odoo 대상 위임·원자 적용 snapshot·불변 영수증·실제 업무 확인·이전 자산 복귀
- 적용 중 기존 Goal의 snapshot/thread 유지, 현재 대상과 실제 업무를 함께 확인하는 수용 조건
- 토스플레이스 공개 계약의 GET·페이지 원문·매장 대응과 별도 읽기 전용 수집 구간·결제 상태 snapshot
- 현재 자료 지연·인증 장애의 담당자 앱 수신함·수신 확인·재수집 복구 이력
- 자동 현재성·동일 실행 키 중복 시작 차단, 읽기 전용 Agent의 실제 수신 trace·사용량·저장 보고 대조

실제 모델은 작은 시험 업무의 조회·인용·행동 후보와 허용 범위의 제작 제안을 선택합니다. 자료·제작은 [I4 기록](../../docs/implementation/agentic-smb-os/05-knowledge-builder.md), 자연어 변경은 [I4a 기록](../../docs/implementation/agentic-smb-os/06-natural-authoring.md)의 과제와 환경에 한정합니다. canvas·임의 분기/반복·PDF/OCR·의미 검색·새 노드/연결 생성과 실제 POS·발주·결제·회계·재고·운영 환경 출시·상시 worker는 포함하지 않습니다.

설치·실행·검증과 다음 순서는 [구현 문서](../../docs/implementation/agentic-smb-os/README.md)를 따릅니다. 이 addon은 ``custom_addons``를 addons_path에 포함해 설치합니다. 기존 Odoo 코어는 수정하지 않습니다.

후속 [가상 재고 보충 addon](../agentic_smb_replenishment/README.md)은 별도 설치하며 `purchase_stock`에 의존합니다. core의 합성 Goal을 바꾸지 않고 공통 추론 예산·수신 trace만 재사용해 실제 Odoo 발주·부분 입고·재고를 연결합니다. 이 선택 모듈의 결과와 경계는 [대표 업무 기록](../../docs/implementation/agentic-smb-os/10-virtual-replenishment.md)을 따릅니다.

I5의 실제 범위와 Linux Docker 사용법은 [실패 재현·개선 기록](../../docs/implementation/agentic-smb-os/07-feedback-improvement.md)을 따릅니다. 기존 Factory 활성화·자동 코드 수정·운영 배포는 포함하지 않습니다.

I6의 [합성 환경 적용·실제 업무 확인·복귀](../../docs/implementation/agentic-smb-os/08-release-application.md)는 하나의 로컬 배치에 한정합니다. 출시 정본은 addon 밖의 SQLite 원장이고, 대상 API에는 `smb_release` bearer scope와 별도 역할을 사용합니다. Windows 실제 모델 실행과 Linux Docker 회귀 검사를 구분하며 실제 매장·운영 경보 인수는 포함하지 않습니다.

I7의 [공개 규격 개발·모의 운영 검증](../../docs/implementation/agentic-smb-os/09-public-provider-operations.md)은 실제 매장이 없는 조건에서 진행했습니다. `smb_operations` scope의 별도 읽기 전용 경로이며 가상 공급자와 실제 모델을 구분합니다. 승인 상태·취소 상태 금액은 관측한 주문의 현재 상태이고 현금 정산·이익을 뜻하지 않습니다. 실제 매장 활성화·외부 경보 전달·상시 감시·운영 I7 인수는 미검증입니다.
