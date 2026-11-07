# Agentic SMB OS 제품 맥락

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

제품의 대상은 한국 SMB입니다. 점주는 운영 목표와 실행 위임을 정하고 결과를 확인합니다. 직원은 자신의 현장 업무와 관련 기록을 처리합니다. Agent 제작자와 플랫폼 운영자는 업무 Agent와 실행 환경을 관리합니다. 첫 업종·고객·매장은 아직 확정되지 않았습니다.

## Product Purpose

Odoo 기반 업무 기록, Agent 제작·실행, 한국 POS·판매 서비스 연결과 기존 Factory Loop를 결합합니다. Agent가 상황 파악, 필요한 업무 발견, 우선순위·대안 판단, 실행, 결과 확인과 복구를 위임 범위 안에서 이어가는 제품을 지향합니다.

## Operating Context

- 사용자는 Odoo 오픈소스 기반, STORM 역공학 연구 활용, Dify형 제작 경험, 토스플레이스·네이버 연동을 요청했습니다.
- 사용자는 제작 UI/UX의 주요 참고로 Dify를 재확인했습니다. GUI로 직접 만드는 경로와 Agent에게 제작을 요청하는 경로가 같은 워크플로 내용·수정 이력·시험·게시 경로를 공유하도록 설계합니다.
- 사용자가 구현한 Factory Loop Codex 플러그인 `0.3.0+build.a60123ddbdf0`를 소프트웨어 개선 기반으로 재사용합니다.
- 제품 업무의 자율성과 개발·출시 변경 권한은 별개입니다.
- 최초 요청은 상세 설계였습니다. 운영 연결·유료 모델 실행·외부 배포는 별도의 확인 범위입니다.
- 후속 사용자 요청으로 v0.2의 구현을 시작했습니다. 첫 I0은 매장 권한·로컬 기반 진단·저장/조회·Odoo 화면이며 실제 모델·POS·운영 배포는 별도 미검증 범위입니다. [구현 우선순위](docs/implementation/agentic-smb-os/README.md)를 따릅니다.
- I1은 합성 POS 사건·결제·금전 취소를 Odoo 정합성 투영과 대조까지 구현했습니다. 중복·취소·순서 역전·원자 저장·현재 ACL을 실제 DB/HTTP/화면으로 확인했으며 실제 공급자·회계·재고 posting은 포함하지 않습니다.
- I2는 봉인한 시험 자산·불변 배치 snapshot, Goal·위임·lease·Operation·금액 예약과 unknown 대사를 구현했습니다. 실제 worker 강제 종료·재시작과 화면 결과까지 확인했습니다. 제어 사건은 실제 모델의 판단 trace와 구분하며 일반 게시·운영 Release·실제 모델·공급자 연결은 후속 범위입니다.
- 후속 I3에서 실제 모델·SDK·두 읽기 도구와 별도 모델 예산을 연결했습니다. 화면 입력→모델의 조회·행동 선택→I2 합성 효과→결과 확인을 실행하고 실제 수신 trace·사용량·DB·공급자·checkpoint·화면을 대조했습니다. [I3 기록](docs/implementation/agentic-smb-os/04-sdk-agent.md)을 따릅니다. 실제 공급자 쓰기·운영 배포·일반 제작기는 여전히 후속 범위입니다.
- I4에서 UTF-8 자료 등록·변환 검수·교정·색인·키워드 검색과 목록 GUI/JSON 제작·컴파일·불변 합성 자산 게시를 연결했습니다. 정확한 후보와 게시본을 실제 모델로 실행하고 승인 본문·인용·trace·DB·checkpoint·합성 효과·화면을 대조했습니다. [I4 당시 기록](docs/implementation/agentic-smb-os/05-knowledge-builder.md)을 보존합니다. canvas·분기/반복·PDF/OCR·의미 검색·운영 배포는 후속 범위입니다. 자연어 제작 보조는 이후 I4a에서 연결했습니다.
- I4a에서 선택 단계의 자연어 변경 제안·정적 검증·제안만/범위 안 자동 적용·되돌림을 연결했습니다. 실제 모델·중단 후 재개·호출 중 취소, 현재 권한·동시 수정 충돌, 수정한 정의의 제품 Agent 실행을 trace·저장·화면과 대조했습니다. [I4a 당시 기록](docs/implementation/agentic-smb-os/06-natural-authoring.md)을 보존합니다. 새 흐름/노드 생성·일반 의미 평가·상시 worker·운영 배포는 후속 범위입니다.
- I5에서 실제 검색 회귀의 피드백·고정 기준·별도 초안 개선·동일 사례 비교·Linux 보호 검사·불변 합성 자산 게시를 연결했습니다. 모듈 검사 160개를 native Windows와 격리 Linux Docker에서 확인했습니다. [I5 기록](docs/implementation/agentic-smb-os/07-feedback-improvement.md)을 보존합니다. 코드/지식 개선과 기존 Factory 실행·운영 배포는 아직 수행하지 않았습니다.
- I6에서 하나의 로컬 합성 배치를 대상으로 별도 SQLite 출시 원장·불변 자산 적용·실제 업무 확인·이전 자산 복귀를 연결했습니다. 대상 commit 뒤 실제 프로세스 종료·같은 operation의 조회 복구, 현재 버전·진행 Goal pin·Dev와 기존 효과 보존을 검증했습니다. 실제 모델 호출 12회·SDK 수신 사건 148건과 네 업무의 저장·합성 효과·화면을 대조했습니다. [I6 당시 기록](docs/implementation/agentic-smb-os/08-release-application.md)을 보존합니다.
- 사용자는 실제 매장이 없어 공개 자료 기반 개발을 요청했습니다. I7에서는 토스플레이스 공개 규격의 GET 클라이언트·로컬 HTTP 가상 매장·읽기 전용 Odoo 자료·앱 경보 수신함·재수집 복구·실제 모델 진단을 연결했습니다. 12회 모델 호출·76건 수신 사건과 저장·화면을 대조했고 당시 Odoo 검사 200개를 Windows·Linux Docker에서 확인했습니다. [I7 공개 규격 개발 기록](docs/implementation/agentic-smb-os/09-public-provider-operations.md)을 보존합니다. 실제 매장·공급자 계정·외부 경보 전달·상시 운영·I7 인수는 미검증입니다.
- 후속 대표 업무는 가상 매장의 재고 부족부터 필요 수량 판단·발주·부분 입고·목표 확인·복구까지 연결합니다. 별도 `agentic_smb_replenishment`가 Odoo의 실제 발주·재고 모델과 기존 SDK·예산·trace를 사용합니다. [재고 보충 구현 기록](docs/implementation/agentic-smb-os/10-virtual-replenishment.md)을 보존합니다. 도착 증거는 별도로 입력한 가상 사실이며 실제 공급자 주문 발송·물품 도착·결제를 뜻하지 않습니다.
- 이후 [상시 업무 감지·여러 상품 재고 판단](docs/implementation/agentic-smb-os/11-continuous-inventory.md)을 추가했습니다. 지속 실행 서비스가 상품별 현재고·예정 입고와 위임 기준을 확인하고 부족 상품의 Task를 자동으로 시작합니다. 모델은 기존 도구로 각 상품의 다음 행동을 판단합니다. 감시 중지·재개, 새 부족의 다음 차수, 동일 업무 복구와 누적 업무 상한을 구분합니다. 여러 상품 사이의 예산 배분·수요 예측·공급자 대안 선택·일반적인 자율 재계획은 후속 범위입니다.

## Capabilities and Constraints

- [직접 조건식·중첩 반복](docs/implementation/agentic-smb-os/15-expression-nested-workflow-studio.md)은 같은 GUI·자연어 정의에서 업무 값의 비교·정수 산술·논리를 설정합니다. schema 5의 최대 3단계/24회 재확인, 차수 전환·방문별 trace와 같은 업무의 입고 복구를 연결했습니다. 기존 schema 3·4도 유지합니다. 임의 코드·새 도구·교차 순환·병렬 반복과 다른 업무 유형은 후속 범위입니다.

- [조건 분기·입고 재확인](docs/implementation/agentic-smb-os/14-conditional-workflow-studio.md)은 GUI와 자연어에서 같은 schema 4 정의를 만듭니다. 재고·예산·도착 조건과 제한된 예약 재확인을 실제 SDK 실행에 연결했습니다. 입고 없는 재확인은 모델을 부르지 않고, 상한 뒤에도 같은 업무에서 도착 증거를 받아 이어 처리합니다. 직접 조건식·중첩 반복은 이후 schema 5에 연결했습니다. 병렬·임의 코드는 후속 범위입니다.

- [자연어 제작](docs/implementation/agentic-smb-os/13-natural-workflow-studio.md)은 재고 흐름 전체 생성·수정, 검증 후 초안 자동 적용과 제안만 받기를 제공합니다. 같은 GUI로 이어 편집하고 실제 재고 Agent 시험·게시를 진행합니다. 제작 권한은 초안 범위이며, 운영 도구·한도·게시 권한을 자연어로 새로 부여하지 않습니다.

- [Workflow Studio](docs/implementation/agentic-smb-os/12-workflow-studio.md)는 재고 보충 템플릿을 기본 진입으로 제공합니다. GUI 노드·연결·지시문을 기존 제작 저장소에 저장하고 공식 SDK 그래프로 실행합니다. 이후 자연어의 전체 재고 흐름 제작과 등록 조건·재확인을 같은 경로에 연결했습니다. 범용 그래프와 다른 업무 유형의 전체 생성은 후속 범위입니다.

- Odoo의 업무 처리와 기존 Factory의 네이티브 Codex·Claude 실행을 재사용합니다.
- 실제 업무 결과와 실행 trace를 대조해야 Agent 동작을 검증했다고 판단합니다.
- 공급자별 실제 접근권한·계약·설치 버전과 운영 조건을 확인해야 합니다.
- STORM 첨부는 목차입니다. 후속 웹 아티팩트에서 상세 본문과 참조 이미지를 보존하고 기능·UX·실험·API를 대조했습니다. 실제 STORM 재시험과 현재 제품 검증은 수행하지 않았습니다.
- 전체 설계 v0.2에 지식 등록·원문/변환 검수·교정·색인·검색·인용·피드백, 자연어 제작 보조, canvas/목록/JSON의 단일 정의·import/export와 실제 의미 평가를 반영했습니다. 설계에 추가한 기능이 구현돼 있다는 뜻은 아닙니다.
- standard/iterative/exhaustive 검색과 bounded iterate·필수/참고 병렬 읽기를 구분합니다. 처리 일부·빈 출력·잘림·불명 효과를 전체 성공으로 표시하지 않습니다.
- 고객·배포 환경·금액 한도·첫 업종은 확정 전입니다. 상세 설계의 기술 선택은 검토 가능한 설계 기준선이며 사용자 확정 사실과 구분합니다.

## Evidence on Hand

- Odoo Community 소스와 `docs/rea`의 기존 제품 검토
- 사용자 제공 Factory Loop ZIP, 로컬 개발 소스와 보존된 검증 기록
- [STORM 원문 보존·확인](docs/research/storm-20261106/README.md)과 공식 Dify·Warp·POS 자료
- 전체 설계 정본: [설계 문서 모음](docs/design/agentic-smb-os/README.md)

## Product Principles

1. 사람의 반복 판단을 대신할 수 있는 목표·위임·결과 확인 경로를 만듭니다.
2. 코드·도구·실행 종료와 업무 목표 달성을 구분합니다.
3. 모르는 결과와 미확인 외부 효과를 숨기지 않고 같은 업무에서 대조·복구합니다.
4. 기존 모듈과 실행 체계를 재사용하고 필요 없는 실행기·서비스를 추가하지 않습니다.
5. 고객사 격리, 권한, 비용과 실행 근거를 제품 기능에 함께 연결합니다.
6. 지식의 처리·내용 정확성·민감정보·검색 가능을 구분하고, 인용·고정 범위·현재 권한을 확인합니다.
7. 제작 보조는 범위 안의 초안을 바꾸고 제품 Agent는 위임한 업무를 수행합니다. 두 역할과 기존 개발 Factory의 권한을 구분합니다.

## Brand Commitments

제작 Studio의 주요 UI/UX 참고는 [Dify Workflow Studio](https://www.dify.ai/workflows)입니다. 연결된 노드 캔버스, 선택한 노드의 설정 패널, 같은 작업 공간의 시험·단계별 실행 내역, 초안과 게시 상태의 구분을 기준으로 삼습니다. 현재 재고 보충용 Workflow Studio는 Odoo 안의 별도 GUI로 구현했습니다. 템플릿 또는 빈 캔버스에서 노드를 추가·연결·설정하고, 기존 재고 Agent로 시험·게시·게시본 실행을 이어갑니다. 구현·검증 범위는 [GUI 제작 기록](docs/implementation/agentic-smb-os/12-workflow-studio.md)을 따릅니다.

주요 제작 진입점은 `직접 만들기`와 `Agent에게 제작 맡기기`입니다. 재고용 schema 3·4·5에서 두 경로가 같은 정의·초안 이력·컴파일·시험·게시 경로를 공유합니다. 자연어로 생성·수정한 결과가 노드·연결·설정으로 같은 캔버스에 나타나며, GUI에서 고친 내용도 다음 자연어 요청에 들어갑니다. [자연어 제작 기록](docs/implementation/agentic-smb-os/13-natural-workflow-studio.md), [조건·재확인 기록](docs/implementation/agentic-smb-os/14-conditional-workflow-studio.md), [직접 조건식·중첩 반복 기록](docs/implementation/agentic-smb-os/15-expression-nested-workflow-studio.md)에 실제 왕복 편집·분기·재고 업무 결과를 보존했습니다. 기존 I4a의 정의 변경 경로도 유지합니다. 임의 코드·새 외부 도구·교차 순환·병렬 반복과 다른 업무 유형의 전체 생성은 후속 범위입니다. Dify의 Workflow/Chatflow 실행 유형과 두 제작 경로를 같은 분류로 취급하지 않습니다.

참고 범위는 제작 화면의 정보 구조와 상호작용입니다. Dify 소스 사용·복제와 우리 제품의 로고·정밀한 색상·서체·간격은 확정하지 않았습니다. 세부 반영 기준과 현재 구현의 차이는 [제품·UX 설계 S06~S10·S16](docs/design/agentic-smb-os/01-product-ux.md)을 따릅니다.
