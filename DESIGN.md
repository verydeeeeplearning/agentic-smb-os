---
name: Agentic SMB OS
description: Odoo 안에서 쓰는 제품 화면 전체의 디자인 기준입니다. Odoo 웹 클라이언트의 구조와 디자인 변수에 맞추고, 브랜드는 변수만 덮어씁니다.
colors:
  action: "#71639e"
  action-hover: "#5a4f7f"
  navbar: "#71639e"
  navbar-text: "rgba(255, 255, 255, 0.9)"
  ink: "#212529"
  muted: "#495057"
  subtle: "#6c757d"
  border: "#dee2e6"
  webclient-background: "#f8f9fa"
  view-background: "#ffffff"
  secondary-button: "#dee2e6"
  success: "#28a745"
  success-text: "#008818"
  info: "#17a2b8"
  info-text: "#0180a5"
  warning: "#ffac00"
  warning-text: "#9a6b01"
  danger: "#dc3545"
  danger-text: "#d23f3a"
  node-neutral: "#64748b"
  node-read: "#2675cb"
  node-agent: "#7461d2"
  node-action: "#c67c23"
  node-verify: "#248267"
typography:
  body:
    fontFamily: '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Ubuntu, "Noto Sans", Arial, sans-serif'
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.5
  small:
    fontFamily: '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Ubuntu, "Noto Sans", Arial, sans-serif'
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.5
  smaller:
    fontFamily: '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Ubuntu, "Noto Sans", Arial, sans-serif'
    fontSize: "12px"
    fontWeight: 400
    lineHeight: 1.5
  touch:
    fontFamily: '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Ubuntu, "Noto Sans", Arial, sans-serif'
    fontSize: "16px"
    fontWeight: 400
    lineHeight: 1.5
  heading:
    fontFamily: '"SF Pro Display", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif'
    fontSize: "20px"
    fontWeight: 500
    lineHeight: 1.25
rounded:
  small: "3px"
  default: "4px"
  large: "6px"
  extra-large: "12px"
spacing:
  form-unit: "5px"
  compact: "4px"
  small: "8px"
  spacer: "16px"
  section: "24px"
components:
  navbar:
    backgroundColor: "{colors.navbar}"
    textColor: "{colors.navbar-text}"
    height: "46px"
  control-panel:
    backgroundColor: "{colors.view-background}"
    borderBottom: "1px solid {colors.border}"
  button-primary:
    backgroundColor: "{colors.action}"
    textColor: "#ffffff"
    rounded: "{rounded.default}"
  button-primary-hover:
    backgroundColor: "{colors.action-hover}"
    textColor: "#ffffff"
  button-secondary:
    backgroundColor: "{colors.secondary-button}"
    textColor: "{colors.ink}"
    rounded: "{rounded.default}"
  statusbar:
    height: "33px"
    rounded: "{rounded.default}"
  workflow-node:
    backgroundColor: "{colors.view-background}"
    textColor: "{colors.ink}"
    rounded: "{rounded.extra-large}"
    padding: "14px 14px 10px"
    width: "224px"
    height: "116px"
---

# Design System: Agentic SMB OS

## Overview

**Creative North Star: "Odoo 안에서 원래 있던 화면처럼 보이는 Agent 화면"**

이 문서는 제품의 모든 화면이 따르는 디자인 기준입니다. 2026-11-20에 사용자와 함께 정한 방향(Odoo 디자인에 정렬하고, 브랜드는 디자인 변수만 덮어씀)에 따라, 이전의 Workflow Studio 전용 기준을 제품 전체 기준으로 바꿨습니다. 결정의 이유는 [UX 방향 문서](docs/design/b2b-custom-package/ux-direction-20261120.md)의 E25와 E26에 있습니다.

고객은 우리 화면만 쓰지 않습니다. 판매 주문, 재고, 구매, 회계 같은 Odoo 기본 화면을 매일 함께 씁니다. 따라서 우리 화면(오늘, 결정함, 대화, 자료 올리기, 단계 카드 등)은 Odoo의 상단 메뉴, 상단 줄, 목록과 양식 구조, 버튼과 배지를 그대로 씁니다. 그래서 별도 앱처럼 보이지 않아야 합니다.

**Key Characteristics:**

- 화면의 틀은 Odoo 웹 클라이언트의 것을 씁니다. 상단 메뉴(navbar), 경로와 버튼이 있는 상단 줄(control panel), 흰 보기 영역이 그 틀입니다.
- 색과 크기는 Odoo의 디자인 변수(`addons/web/static/src/scss/primary_variables.scss`)를 따릅니다. 값을 직접 적지 않고 변수를 씁니다.
- 브랜드는 우리 모듈이 `web._assets_primary_variables` 묶음의 앞에 변수 파일을 추가해(`prepend`) 덮어씁니다. Odoo의 색 변수는 `!default`이고 버튼과 링크 색이 web 파일을 읽는 순간 계산되므로, 뒤에 추가하면 상단 메뉴와 버튼 색이 바뀌지 않습니다(`addons/web/static/src/scss/primary_variables.scss:104-114`, 구현 설계 문서 E42). Odoo 화면 전체를 다시 칠하지 않습니다.
- 사람에게는 결정과 예외만 보여 줍니다. 장식, 반복되는 설명, 의미 없는 강조를 넣지 않습니다.

## Colors

행동 색(`action`)은 주요 버튼, 선택 상태, 링크에만 씁니다. 현재 값은 Odoo Community 기본값 `#71639e`입니다(`primary_variables.scss:104,109,114`). 브랜드 색은 제품 이름(U6)과 함께 정하며, 정하기 전까지는 이 기본값을 씁니다(U13). 브랜드 색을 바꿀 때도 `$o-community-color`, `$o-brand-primary`, `$o-action` 변수만 바꿉니다.

본문은 `ink`(`$o-gray-900`), 보조 설명은 `muted`(`$o-gray-700`)를 씁니다. 바탕은 웹 클라이언트 배경(`$o-gray-100`)이고, 실제 내용은 흰 보기 영역에 둡니다. 영역의 경계는 `border`(`$o-gray-300`) 1px 선으로 나눕니다.

상태 색(success, info, warning, danger)은 상태를 표시할 때만 씁니다. 글자에는 대비가 충분한 글자용 값(`success-text` 등, `primary_variables.scss:123-128`)을 씁니다. 또한 상태는 색만으로 표시하지 않고 글자를 함께 씁니다. 연한 색 바탕의 안내 상자는 되돌릴 수 없는 일이나 사람이 처리해야 할 예외를 알릴 때만 쓰며, 한 화면에 1개를 넘기지 않습니다.

노드 종류 색(node-*)은 workflow의 단계 종류를 구분할 때만 씁니다. 같은 종류는 같은 색을 쓰고, 색 옆에 종류 이름을 글자로 함께 씁니다.

## Typography

Odoo의 시스템 서체 묶음(`$o-system-fonts`)을 씁니다. 한글은 운영체제의 기본 한글 서체(Windows의 맑은 고딕, macOS의 Apple SD Gothic Neo)로 표시됩니다. 외부 웹 서체는 불러오지 않습니다.

기본 글자는 14px(`$o-font-size-base`)이고, 보조 정보는 13px, 표의 머리글과 작은 표시는 12px입니다. 휴대폰의 입력 글자는 16px(`$o-font-size-base-touch`)입니다. 굵기는 400, 500, 700 세 가지만 씁니다(`primary_variables.scss:45-47`). 화면 제목은 Odoo의 경로(breadcrumb) 자리에 두고, 본문 안에 큰 제목을 따로 만들지 않습니다.

## Layout

모든 화면은 Odoo 웹 클라이언트 안의 화면입니다. 우리가 새로 만드는 화면은 Odoo의 클라이언트 동작(client action)으로 만들고, Odoo의 `Layout`과 `ControlPanel` 컴포넌트로 틀을 구성합니다.

- **상단 메뉴:** 높이 46px, 브랜드 색 바탕, 흰 글자입니다(`navbar.variables.scss:3,7,12`). 앱 이름과 앱의 메뉴를 보여 줍니다.
- **상단 줄:** 흰 바탕에 아래 구분선이 있습니다(`control_panel.variables.scss`). 왼쪽에 경로(breadcrumb)와 주요 버튼을, 오른쪽에 검색과 보기 전환을 둡니다. 주요 버튼(btn-primary)은 한 화면에 1개만 둡니다.
- **기록 화면:** 여러 건은 목록(list) 보기, 한 건은 양식(form) 보기로 보여 줍니다. 상태가 있는 기록(초안, 시험 완료, 사용 중 등)은 양식 위쪽의 상태 단계(statusbar)로 표시합니다.
- **카드:** 테두리와 둥근 모서리가 있는 카드는 '한 건을 다루는 단위'(결정 카드, 칸반의 한 건)에만 씁니다. 화면의 구역을 나눌 때는 카드 대신 구분선, 제목, 간격을 씁니다.
- **밀도:** Odoo 기본 밀도를 유지합니다. 간격은 16px(`$o-spacer`)과 그 배수, 양식 안의 간격은 5px 단위(`$o-form-spacing-unit`)를 씁니다.
- **휴대폰:** Odoo의 휴대폰 화면 구조를 따릅니다. 대표용 화면(오늘, 결정함, 대화)은 360px 폭에서 먼저 확인하고, 터치 영역은 44px 이상으로 합니다.

## Elevation & Depth

그림자 대신 바탕색 차이(웹 클라이언트 배경과 흰 보기 영역)와 1px 경계선으로 영역을 나눕니다. 선택한 항목은 행동 색의 테두리나 Odoo의 활성 배경(`$o-component-active-bg`)으로 표시합니다. 포커스는 행동 색 외곽선으로 표시합니다.

## Shapes

입력, 버튼, 배지는 4px 모서리(`$o-border-radius`)를 씁니다. 6px은 대화 상자와 드롭다운, 12px은 workflow 캔버스의 노드에만 씁니다. 배지는 Odoo의 둥근 배지(`rounded-pill`, `text-bg-*`)를 상태 표시에만 씁니다.

## Components

**버튼:** 주요 행동은 btn-primary, 그 밖의 행동은 btn-secondary(`$o-gray-300` 바탕)를 씁니다(`primary_variables.scss:272-306`). 할 수 없는 행동은 숨기거나 비활성으로 두고, 비활성 이유를 바로 옆에 짧게 적습니다.

**입력과 빈칸:** Odoo 양식의 입력 모양(아래 경계선 중심)을 씁니다. 문장 속의 빈칸(단계 카드의 시각, 금액, 담당)도 같은 입력 모양으로 표시하고, 색 칩으로 만들지 않습니다.

**목록:** 표는 Odoo 목록 보기의 형태(12px 머리글, 행 구분선, 오른쪽 정렬 숫자)를 씁니다. 순서를 바꾸는 목록은 Odoo의 순서 손잡이(handle) 모양을 씁니다.

**상태 단계:** 초안, 시험 완료, 사용 중처럼 순서가 있는 상태는 statusbar(높이 33px, `primary_variables.scss:235`)로 보여 줍니다. 현재 상태만 강조합니다.

**결정 카드:** 무엇을 결정하는지 한 문장, 이유, 영향(금액과 수량), 기한, 근거 연결, 버튼 2개와 '나중에'로 구성합니다. 기한 줄에는 기한이 지나면 일어나는 일(예: '기한이 지나면 발주하지 않고 다시 알립니다')을 함께 적습니다(UX 문서 E27). 결정 카드는 카드 모양을 쓰는 몇 안 되는 요소입니다.

**대화:** Odoo의 대화(Discuss) 화면처럼 보낸 사람, 시각, 내용 순서로 보여 줍니다. Agent의 답에 결과물(초안, 단계 목록)이 있으면 답 아래에 한 덩어리로 붙이고, 열어 보는 연결을 둡니다.

**문구:** 버튼과 제목은 짧은 동사와 명사로 씁니다. 설명 문장은 처음 보는 사람이 판단하는 데 필요한 곳에만 씁니다. 개발 용어와 영문 이름을 보여 주지 않습니다. 따라서 고객 화면에서는 '게시'를 '사용 시작'(버튼)과 '사용 중'(상태)으로, '게시된 버전'을 '사용 중인 버전'으로, 'workflow'를 '맡긴 일'로 표시합니다. 문서와 코드에서는 '게시'와 'publish'를 그대로 씁니다(UX 문서 E28).

**아이콘과 움직임:** Odoo가 쓰는 아이콘(Font Awesome)을 씁니다. 상태 전환은 Odoo 기본 전환을 쓰고, 움직임 줄이기 설정을 따릅니다.

## Workflow Studio

Workflow Studio는 숙련 사용자와 공급사가 쓰는 고급 보기입니다(UX 문서 E10, 고객 주도 구성 문서 E22). 고객의 기본 편집 화면은 단계 카드이며, Studio는 같은 workflow 자료를 노드 캔버스로 보여 줍니다. 위의 제품 기준을 따르되, 캔버스에만 아래 기준을 더합니다.

- **영역:** 데스크톱은 세 영역을 씁니다. 왼쪽 목록은 224px, 오른쪽 설정 패널은 304px이며, 가운데 캔버스가 남는 공간을 씁니다. 화면 폭이 1100px 이하면 왼쪽 목록은 198px, 오른쪽 패널은 288px로 줄어듭니다. 화면 폭이 760px 이하면 두 옆 패널은 버튼으로 여는 서랍이 됩니다. 서랍은 화면 폭에서 24px을 뺀 너비이고 최대 340px입니다. 서랍 닫기, 저장, 시험, 게시 버튼의 터치 높이는 44px입니다.
- **서랍과 포커스:** 휴대폰에서 서랍을 열면 포커스를 서랍 안으로 옮기고, Tab 이동을 서랍 안으로 한정합니다. Escape나 닫기를 누르면 서랍을 연 위치로 포커스를 돌려줍니다.
- **노드와 연결:** 노드의 기본 크기는 `workflow-node`를 따릅니다. 노드에는 종류 아이콘, 이름, 설정 요약을 표시합니다. 위치를 끌어 바꿀 때는 8px 간격에 맞추고, 연결선은 저장된 간선에 따라 그립니다. 키보드로 노드를 고르고 방향키로 옮길 수 있어야 하며, 연결점 조작 외에 시작·도착 노드 선택과 연결 해제 목록도 제공합니다.
- **상태 구분:** 초안과 게시본, 단계 실행 완료와 업무 목표 달성을 구분합니다. 게시 가능 여부는 서버가 확인한 현재 초안의 시험 결과를 따릅니다.
- **제작 보조와 시험:** 오른쪽 영역에서 자연어로 새 Agent를 만들거나 현재 흐름을 고치도록 요청합니다. 변경 전후의 노드, 연결, 설정을 보여 줍니다. 구조 검증, 초안 적용, 업무 시험, 게시를 구분합니다. 시험 패널의 실행 참조와 상세 자료는 접힌 근거 영역에 둡니다.
- **조건과 반복:** 조건 노드는 출력마다 이름과 연결점을 표시합니다. 형식 검사 통과를 업무 성공으로 표시하지 않습니다. 반복 설정은 상위 반복과 상한을 명시합니다.
- **오류와 복구:** 오류는 본문 가까이 표시하고 입력을 보존합니다. 다른 창의 수정과 충돌하면 최신 초안을 불러오거나 보관한 입력을 다시 볼 수 있게 합니다.

### 현재 코드와 다른 점

| 항목 | 이 기준 | 현재 코드 | 처리 |
|---|---|---|---|
| 행동 색 | Odoo 변수 `$o-action` | `#2563eb`를 직접 적음(`custom_addons/agentic_smb_replenishment/static/src/studio/studio.scss:5,112-113,133,138`) | 다음에 Studio 화면을 고칠 때 변수로 바꿉니다. |
| 모서리 | 입력과 버튼 4px | 입력과 버튼 7px, 로고 8px(`studio.scss:29,46,54`) | 같은 때 바꿉니다. 노드의 12px은 유지합니다. |
| 회색과 경계선 | Odoo 회색 변수(`$o-gray-*`) | `#cdd5e0`, `#d5dce6`, `#344259` 같은 값을 직접 적음(`studio.scss:29,54`) | 같은 때 바꿉니다. |

## Do's and Don'ts

- Odoo의 상단 메뉴, 상단 줄, 목록, 양식, statusbar, 버튼, 배지를 씁니다. 같은 역할의 요소를 새로 만들지 않습니다.
- 색, 크기, 모서리는 Odoo 변수로 씁니다. 값을 직접 적지 않습니다.
- 주요 버튼은 한 화면에 1개만 둡니다.
- 상태는 글자와 색을 함께 써서 표시합니다.
- 화면의 구역을 카드로 나누지 않습니다. 모든 구역을 같은 흰 카드로 만들거나, 알약 배지와 연한 색 안내 상자를 반복하지 않습니다.
- 흔한 대시보드 틀(숫자 타일 4개를 나란히 두는 배치)을 기본으로 쓰지 않습니다. 숫자는 역할이 정한 아침 숫자처럼 의미가 정해진 것만 보여 줍니다.
- 지원하지 않는 분기, 반복, 범용 도구를 동작하는 제어처럼 표시하지 않습니다.
- 가상 매장의 Odoo 문서 처리를 실제 공급자 발송, 결제, 물품 도착으로 표현하지 않습니다.
- 제작 화면에 마케팅 문구나 관계없는 성과 지표를 넣지 않습니다.
