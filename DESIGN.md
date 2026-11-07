---
name: Agentic SMB OS Workflow Studio
description: Odoo 안에서 재고 업무 흐름을 만들고 시험하는 제작 화면입니다.
colors:
  primary: "#2563eb"
  primary-hover: "#1d4ed8"
  ink: "#1f2937"
  muted: "#5e6c80"
  border: "#e2e6ec"
  canvas: "#f7f9fc"
  surface: "#ffffff"
  success: "#157b50"
  warning: "#9a6c13"
  node-neutral: "#64748b"
  node-read: "#2675cb"
  node-agent: "#7461d2"
  node-action: "#c67c23"
  node-verify: "#248267"
typography:
  title:
    fontFamily: '"Segoe UI", "Malgun Gothic", sans-serif'
    fontSize: "16px"
    fontWeight: 650
    lineHeight: 1.5
    letterSpacing: "-0.015em"
  body:
    fontFamily: '"Segoe UI", "Malgun Gothic", sans-serif'
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.5
  label:
    fontFamily: '"Segoe UI", "Malgun Gothic", sans-serif'
    fontSize: "12px"
    fontWeight: 550
    lineHeight: 1.5
  button:
    fontFamily: '"Segoe UI", "Malgun Gothic", sans-serif'
    fontSize: "13px"
    fontWeight: 550
    lineHeight: 1.5
rounded:
  small: "5px"
  field: "7px"
  control: "8px"
  node: "12px"
spacing:
  compact: "4px"
  small: "8px"
  control: "12px"
  section: "16px"
  panel: "20px"
  generous: "24px"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.surface}"
    typography: "{typography.button}"
    rounded: "{rounded.field}"
    padding: "8px 12px"
    height: "36px"
  button-primary-hover:
    backgroundColor: "{colors.primary-hover}"
    textColor: "{colors.surface}"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "#344259"
    typography: "{typography.button}"
    rounded: "{rounded.field}"
    padding: "8px 12px"
    height: "36px"
  field:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.field}"
    padding: "9px 10px"
  workflow-node:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.node}"
    padding: "14px 14px 10px"
    width: "224px"
    height: "116px"
---

# Design System: Agentic SMB OS Workflow Studio

## Overview

**Creative North Star: "작업 흐름이 보이는 제작 화면"**

재고 업무의 흐름, 선택한 노드의 설정, 실제 시험 결과를 한 작업 공간에서 확인하는 화면입니다. 사용자가 선택한 Dify 참고 범위는 연결된 캔버스와 설정·시험 패널의 구성입니다. 브랜드와 화면을 그대로 복제하는 기준은 아닙니다.

현재 기준은 `custom_addons/agentic_smb_replenishment/static/src/studio/studio.scss`와 같은 폴더의 Owl 화면입니다. 이 문서는 Studio의 디자인 기준입니다. Odoo 전체 메뉴와 기존 업무 폼의 디자인을 바꾸지는 않습니다.

**Key Characteristics:**

- 제작 대상과 저장·시험·게시 상태를 상단에 표시합니다.
- 왼쪽은 워크플로와 노드, 가운데는 연결된 흐름, 오른쪽은 설정과 시험 결과에 사용합니다.
- 밝은 표면과 얇은 경계선으로 업무 내용을 구분합니다.
- 색과 아이콘은 노드 종류와 실행 상태를 구분할 때 사용합니다.

## Colors

주요 행동과 선택 상태에는 `primary`를 사용합니다. 본문과 보조 설명에는 `ink`와 `muted`를 사용하고, 패널의 경계는 `border`로 표시합니다. 캔버스의 작은 점은 실제 노드 작업 공간에만 사용합니다.

노드 색은 조회·모델 판단·업무 처리·결과 확인을 구분합니다. 같은 종류의 노드는 같은 색을 사용합니다. 성공과 대기는 텍스트로도 함께 표시합니다. 단계 실행이 끝난 표시를 업무 목표 달성과 같은 의미로 사용하지 않습니다.

## Typography

설치된 시스템 서체를 사용합니다. 기본 본문과 제목은 같은 서체 계열이며, 크기와 굵기로 위계를 구분합니다. 외부 웹 폰트는 불러오지 않습니다.

화면 제목은 `title`, 기본 본문은 `body`, 설정 항목과 보조 행동은 `label`을 기준으로 합니다. 노드 제목은 14px, 요약은 11px입니다. 모바일의 입력 필드는 14px이며, 상단 Agent 이름은 16px입니다. 긴 지시문과 실행 근거는 패널에서 줄바꿈합니다. 노드 요약은 한 줄로 줄이고 전체 내용은 설정 패널에서 제공합니다.

## Layout

데스크톱은 세 영역을 사용합니다. 왼쪽 목록은 224px, 오른쪽 설정 패널은 304px이며 가운데 캔버스가 남는 공간을 사용합니다. 상단 도구 모음의 기본 높이는 72px입니다. 화면 폭이 1100px 이하면 왼쪽 목록은 198px, 오른쪽 패널은 288px로 줄어듭니다.

화면 폭이 760px 이하면 두 옆 패널은 버튼으로 여는 서랍이 됩니다. 서랍은 화면 폭에서 24px을 뺀 너비를 사용하며 최대 340px입니다. 화면 전체의 가로 스크롤 대신 캔버스 안에서 흐름을 이동합니다. 모바일은 노드 선택 목록도 제공합니다. 서랍 닫기, 저장, 시험과 게시 버튼의 터치 높이는 44px입니다.

모바일 서랍을 열면 포커스를 안쪽으로 옮기고 Tab 이동을 서랍 안에 한정합니다. 가려진 캔버스와 다른 패널은 조작할 수 없게 합니다. Escape나 닫기를 누르면 서랍을 연 위치로 포커스를 돌려줍니다. 데스크톱의 세 영역에는 이 제한을 적용하지 않습니다.

노드의 기본 크기는 `workflow-node`를 따릅니다. 위치를 끌어 바꿀 때 8px 간격에 맞춥니다. 확대·축소와 전체 흐름 보기는 저장할 노드 좌표를 바꾸지 않습니다. 연결선은 실제 저장된 간선에 따라 그립니다.

## Elevation & Depth

그림자 대신 표면색과 경계선으로 영역을 나눕니다. 선택한 노드는 주요 색의 2px 경계로 표시합니다. 모바일 서랍 뒤에는 반투명 가림막을 둡니다. 포커스는 주요 색의 2px 외곽선과 3px 간격으로 표시합니다.

## Shapes

노드는 `node`, 입력과 일반 버튼은 `field`, 캔버스 제어 모음은 `control` 모서리를 사용합니다. 연결점은 작은 원이며 선택할 수 있는 버튼 영역을 따로 확보합니다. 색이 채워진 사각 아이콘은 노드 종류를 구분합니다.

## Components

**상단 행동:** 저장·시험 실행·게시를 나란히 제공합니다. 저장하지 않은 변경, 저장된 초안 번호, 게시된 버전을 구분합니다. 게시 가능 여부는 서버가 확인한 현재 초안의 시험 결과를 따릅니다.

**노드와 연결:** 종류 아이콘, 이름, 설정 요약, 처리 역할을 표시합니다. 노드 추가·삭제·이동과 연결·해제를 실제 정의에 반영합니다. 연결점 조작 외에도 시작·도착 노드 선택과 연결 해제 목록을 제공합니다. 키보드로 노드를 선택하고 방향키로 이동할 수 있습니다.

**실행 복원:** 재접속하면 진행 중인 목표와 마무리 중인 Run을 먼저 표시합니다. 모두 끝났다면 현재 초안의 시험과 과거 게시본을 구분합니다. 같은 초안의 완료 결과끼리는 게시본을 기본으로 표시합니다. 이전 게시본 때문에 새 시험의 도착 입력·결과 확인 경로가 가려지지 않아야 합니다.

**설정 패널:** 선택한 노드의 목표 수량·허용액·조회 도구·지시문을 수정합니다. 미지원 기능을 동작하는 버튼처럼 표시하지 않습니다. 현재 실행 범위에서 고정된 설정은 설명으로 제공합니다.

**제작 보조 패널:** 같은 오른쪽 영역에서 자연어로 새 Agent 생성이나 현재 흐름 수정을 요청합니다. 기본 방식은 구조 검증 후 초안 자동 적용이며, 제안만 받는 방식도 선택할 수 있습니다. 변경 전후의 노드·연결·설정을 보여주고, 적용한 정의를 같은 캔버스에 표시합니다. 반영된 초안마다 한 번 전체 흐름을 맞춰 보여줍니다. 모델이 실행되는 동안 사용자가 GUI를 바꾸었다면 입력을 보존하고 최신 초안을 불러올 수 있게 안내합니다. 제안 거절·취소·적용 되돌림과 재접속은 같은 요청의 상태를 사용합니다. 구조 검증, 초안 적용, 업무 시험과 게시를 구분합니다.

**시험 패널:** 환경, 현재 재고, 예정 입고, 목표 재고, 발주 문서와 단계별 내역을 함께 제공합니다. 가상 도착 입력은 실제 물품 도착과 구분해 표시합니다. 이전 초안이나 게시본의 결과에는 버전 차이를 표시합니다. 실행 참조와 상세 JSON은 접힌 근거 영역에서 제공합니다.

**조건·재확인:** schema 4의 조건 노드는 출력 포트마다 이름과 연결점을 표시합니다. 여러 경로의 합류를 허용하고, 예약 재확인 연결은 바깥쪽 점선 경로로 그립니다. 선택 경로는 수신 trace와 최신 서버 관측으로 표시합니다. 서버 확인을 모델 실행으로 표시하지 않으며, 미선택 노드는 중립 상태를 유지합니다. 대기 패널에는 업무 전체의 수락 횟수·상한·다음 시각을 표시합니다. 상한 뒤에도 도착 대기는 유지하고 목표 달성과 구분합니다. 게시에 필요한 부족·충분·허용액 초과 시험은 서로 다른 환경의 실제 판정을 사용합니다.

**직접 조건식·중첩 반복:** schema 5에서는 조건식 입력·지원 업무 값·형식 검사와 실제 실행 평가를 구분합니다. 형식 통과를 업무 성공으로 표시하지 않습니다. 반복 설정은 상위 반복·상한을 명시하고, 전체 상한은 각 단계 상한의 곱으로 갱신합니다. 진행 패널에는 깊이·차수·상한·부모를 표시합니다. 동일 노드를 두 번 방문하면 실제 방문 횟수와 방문한 두 출구를 함께 표시합니다. 화면·재접속이 업무의 반복 횟수나 비용을 초기화하지 않습니다.

**오류와 복구:** 오류를 본문 가까이 표시하고 입력을 보존합니다. 다른 창과 수정이 충돌하면 최신 초안을 불러오거나 보관한 입력을 다시 볼 수 있습니다. 요청을 처리하는 동안 편집을 막아 입력이 덮어써지는 일을 방지합니다.

**아이콘과 움직임:** 로컬 SVG를 사용합니다. 외부 아이콘 폰트에 의존하지 않습니다. 상태 전환은 배경·경계색의 150ms 전환을 사용합니다. 실행 중에는 회전 표시를 사용하며, 움직임 줄이기 설정을 적용합니다.

## Do's and Don'ts

- 초안과 게시본, 단계 실행 완료와 업무 목표 달성을 구분합니다.
- 캔버스에서 한 편집을 저장·시험·게시 경로에 연결합니다.
- 모바일과 키보드에서 같은 편집 행동을 제공합니다.
- 실제 상태를 알 수 있는 텍스트와 아이콘을 함께 사용합니다.
- 제작 화면에 마케팅 문구나 관계없는 성과 지표를 넣지 않습니다.
- 지원하지 않는 분기·반복·범용 도구·제작 Agent 기능을 동작하는 제어처럼 표시하지 않습니다.
- 가상 매장의 Odoo 문서 처리를 실제 공급자 발송·결제·물품 도착으로 표현하지 않습니다.
