# 구현 계획: SaaS 형태의 Agent 제작 플랫폼

**상태**: 0, 1, 2, 3, 4, 5, 6단계 완료
**시작일**: 2026-11-08
**최종 수정일**: 2026-11-09

**중요 지침**: 각 단계를 마칠 때마다 아래 순서를 지킵니다.

1. 완료한 작업의 체크박스를 표시합니다.
2. 품질 게이트의 검증 명령을 모두 실행합니다.
3. 품질 게이트 항목이 모두 통과했는지 확인합니다.
4. '최종 수정일'을 갱신합니다.
5. '메모와 배운 점'에 결과와 계획과 다른 점을 기록합니다.
6. 그 뒤에만 다음 단계로 넘어갑니다.

품질 게이트를 건너뛰거나 실패한 상태로 다음 단계를 시작하지 않습니다.

## 1. 개요

### 1.1 기능 설명

제품은 Odoo Community 위에 Agent를 만들고 운영하는 플랫폼이며, 사용자 매장에는 SaaS로 제공합니다. 이미 구현한 재고 보충 Agent는 제품이 아니라 플랫폼 위에서 동작하는 첫 번째 도구 팩입니다. 업종이 다양하므로 업종마다 코드를 따로 만들지 않고, 플랫폼 코어와 도구 팩을 분리합니다.

사용자는 플랜을 고르고, 플랜은 두 가지를 정합니다. 첫째는 테넌트 DB에 설치되는 Community 모듈 세트입니다. 둘째는 Agent 작성 화면에서 쓸 수 있는 도구 팩과 한도입니다. 테넌트(가입한 사업장 하나)는 자기 DB를 가지며, Agent 실행기와 모델 호출은 제어면이 관리합니다.

### 1.2 승인된 결정

| 번호 | 질문 | 결정 |
|---|---|---|
| D1 | 제품의 정체 | Agent 제작 플랫폼을 Odoo에 붙입니다. 재고 보충 Agent는 도구 팩 1번입니다. |
| D2 | 배포 형태 | SaaS입니다. 설치형은 이 계획에 넣지 않습니다. |
| D3 | 테넌트 격리 | 테넌트당 DB입니다. 여러 테넌트가 Odoo 프로세스 풀과 PostgreSQL을 공유합니다. |
| D4 | 일반성 검증 도메인 | 판매·정산(sale, account, POS) 도구 팩을 두 번째로 만듭니다. |
| D5 | 패키지 단위 | Community 앱 34개를 플랜 3단계로 나눠 묶습니다. 이름, 앱 배분, 가격은 초안이며 바꿀 수 있습니다. |

### 1.3 계획에서 정한 기본값 (승인 질문 없이 정함)

- 클라우드 공급자는 정하지 않고, 컨테이너 기반의 공급자 중립 구성으로 설계합니다.
- 테넌트는 한국 회사(통화 KRW, `l10n_kr`)를 기준으로 합니다. 다른 나라는 이 계획에 넣지 않습니다.
- 외부 효과가 있는 도구(발주 전송, 결제)는 초안 작성까지만 허용합니다. 점주 승인 뒤 전송하는 live 모드는 5단계에서 추가합니다.
- 플랜 이름은 Starter, Growth, Full로 둡니다.
- 가격, 청구서 발행, 결제 연동, 법률 검토는 이 계획의 범위 밖입니다.
- 모델 공급자 키는 제어면의 모델 게이트웨이만 보유하고, 테넌트 DB와 Agent 정의에는 저장하지 않습니다.

### 1.4 성공 기준

- [x] 플랜별 모듈 세트가 템플릿 DB로 만들어지고, 각 템플릿에서 우리 모듈 시험이 통과합니다.
- [x] 제어면 명령 한 번으로 테넌트가 만들어지고, 같은 요청을 다시 보내도 테넌트가 하나만 존재합니다.
- [x] 두 테넌트에서 Agent가 동시에 실행되어도 데이터, 체크포인트, 예산이 섞이지 않습니다.
- [x] 플랜이 허용하지 않은 도구 팩의 도구는 컴파일 단계에서 거절됩니다.
- [ ] 재고 보충과 판매·정산 두 도구 팩이 같은 컴파일러와 같은 실행기로 동작합니다. **일부만 충족했습니다.** 판매·정산 팩은 공통 실행 계층에서 돌지만, 재고 보충은 기존 실행 모델에 남아 있습니다(4단계 참고).
- [x] 승인 없이 외부로 전송된 효과가 0건입니다.
- [x] 백업에서 복원한 테넌트 DB로 읽기 검증이 통과합니다. (6단계: 실제 `pg_dump` 백업을 새 DB로 복원하고 Odoo가 연락처, 저장된 파일의 바이트, 모듈을 읽었습니다.)
- [x] 이전 단계에서 통과한 시험(Odoo 502개, Python 194개)이 계속 통과합니다.

### 1.5 이 계획이 하지 않는 것

- 가격 정책, 청구서와 결제, 이용 약관과 법률 검토
- 설치형 배포, 한국 이외 국가, 전자세금계산서와 급여 같은 한국 규정 대응
- 도구 팩 3개 이상(재고 보충과 판매·정산 외의 팩)
- 점주용 화면(매니저 화면)과 관리 콘솔의 화면 설계. 제어면은 명령줄과 API까지만 만듭니다.

### 1.6 기존 문서와의 관계

`docs/rea/Odoo-Agentic-Product-Design-ko.md`는 점주용 운영 매니저 제품을 전제로 쓰였고, 5절에서 범용 Agent 엔진 개발의 우선순위를 낮게 적었습니다. 이번 계획은 Agent 제작 플랫폼 자체를 제품으로 보므로 그 전제를 바꿉니다. 해당 문서의 위임, 예산, 승인, 복구 원칙은 이 계획에서도 그대로 사용합니다.

## 2. 현재 상태 조사 결과

2026-11-08에 코드를 읽어 확인한 내용입니다. 읽지 않은 부분은 '미확인'으로 표시합니다.

| 항목 | 확인한 사실 | 계획에 주는 영향 |
|---|---|---|
| 플랫폼 모델 | `agentic_smb`에 Agent 정의(초안, 변경 불가 수정본, 해시), 컴파일 결과, 버전, 실행, 지식(문서, 조각, 색인, 스냅샷), 통제(목표, 위임, 예산, 배포), 개선 평가, 릴리스 대상, 공급자 연동 모델이 있습니다. 모델 이름과 일부 파일만 읽었습니다. | 플랫폼 코어를 새로 만들지 않고 확장합니다. 나머지 동작은 0단계에서 확인합니다. |
| 일반 컴파일러 | [agent_compiler.py](../../custom_addons/agentic_smb/models/agent_compiler.py)의 `smb-linear-1`은 분기 없는 직선 흐름만 허용합니다. 실행 도구는 `synthetic.spend` 하나, 평가기는 `spend_with_citation@1` 하나, 지식 슬롯은 `manual` 하나입니다. [agent_builder.py:84](../../custom_addons/agentic_smb/models/agent_builder.py)의 실행 모드는 `synthetic`입니다. | 도구 팩 등록 구조가 가장 큰 신규 개발입니다(4단계). |
| 재고 보충 | [replenishment.py:11](../../custom_addons/agentic_smb_replenishment/models/replenishment.py)의 `BOUNDARY`는 `virtual_erp`이며, 환경 검사가 KRW, 1단계 입고, 입고 백오더 항상 생성, 재고 평가 방식 periodic을 요구합니다. | 재고 보충은 도구 팩 1번으로 옮기되, 이 전제 조건을 팩의 선언으로 표현합니다. |
| 실행기 | [monitor_worker.py:134](../../dev/smb_os/monitor_worker.py)는 주소가 `http://127.0.0.1:8069`가 아니면 종료합니다. 설정은 파일에서 읽고, 중복 실행은 PostgreSQL 어드바이저리 락으로 막습니다. | 로컬 주소 고정을 제거하고 제어면이 배정한 테넌트만 처리하도록 바꿉니다(3단계). |
| 실행기의 Odoo 인증 (0단계 확인) | [i2_worker.py:30](../../dev/smb_os/i2_worker.py)은 `{url}/smb/v1/<분류>/<참조>/<동작>` 경로에 역할별 키(`settings['<역할>_key']`)를 `Authorization: Bearer`로 보내고 `Idempotency-Key`를 붙입니다. 키는 작업기 설정 파일에 있습니다. Odoo의 `/json/2`는 쓰지 않습니다. | 테넌트마다 역할별 키 묶음과 주소가 필요합니다. 3단계에서 비밀 저장소가 이 설정을 공급합니다. |
| 체크포인트 저장소 (0단계 확인) | [i3_worker.py:30](../../dev/smb_os/i3_worker.py)의 `RUNTIME_DSN`은 `postgresql://smb_os@127.0.0.1:54329/smb_os_runtime_dev`로 코드에 고정되어 있습니다. 체크포인트는 `thread_id`로만 구분하고, 이 값은 Odoo가 만든 UUID입니다([control_goal.py:83](../../custom_addons/agentic_smb/models/control_goal.py), [authoring.py:68](../../custom_addons/agentic_smb/models/authoring.py)). | 테넌트 경계가 없어서 이 DB에 접속하는 작업기는 모든 체크포인트를 읽을 수 있습니다. 3단계에서 테넌트별 스키마나 DB로 나눕니다. |
| 모델 키 (0단계 확인) | `load_model_key()`([i3_worker.py:253](../../dev/smb_os/i3_worker.py))가 `.local/smb-os/i3/model.env`의 `OPENAI_API_KEY` 하나를 읽고, 작업기 4개(i3, i4a, i7, 재고 보충)가 같은 함수를 씁니다. 게이트웨이는 없습니다. | 키를 공유하는 구조는 이미 있으므로, 3단계에서 호출 경로만 게이트웨이로 옮깁니다. |
| 모델 비용 기록 (0단계 확인) | 호출마다 예약(`reserved_micro_usd`)과 실적(`actual_micro_usd`)을 기록합니다([agent_runtime.py:147](../../custom_addons/agentic_smb/models/agent_runtime.py), [agent_inference.py:98](../../custom_addons/agentic_smb/models/agent_inference.py)). 한도는 목표 또는 실행 1건 단위이며 최대 6000 micro USD입니다([agent_runtime.py:210](../../custom_addons/agentic_smb/models/agent_runtime.py)). | 테넌트 단위나 월 단위 한도는 없습니다. 테넌트마다 DB가 분리되므로 그 DB의 호출 기록을 합산하면 테넌트 사용량을 얻을 수 있습니다. 월 한도 판정은 새로 만듭니다. |
| 플랫폼 코어와 재고 보충의 결합 (0단계 확인) | `agentic_smb`의 `models`와 `controllers` Python 파일에서 `replenish`, `purchase`, `stock.`, `inventory`, `supplier`, `warehouse`가 일치하는 곳이 0건입니다. | 코어는 재고에 직접 묶여 있지 않습니다. 묶임은 컴파일러가 허용하는 도구와 작업기 쪽에 있습니다. 뷰와 데이터 파일은 확인하지 않았습니다. |
| 로컬 주소 고정 (0단계 확인) | `http://127.0.0.1:8069` 문자열이 27개 파일 29곳에 있습니다. 운영 작업기는 i2, i3, i4a, i7, 재고 보충, studio, monitor 7개이고, 나머지는 준비·검증·시험 스크립트입니다. | 3단계에서 작업기 7개가 공통 설정 읽기 함수를 쓰도록 바꿔야 합니다. |
| 도구 구현 위치 (0단계 확인) | 각 작업기가 LangChain `@tool`로 도구를 코드에 고정합니다. 예를 들어 [replenishment_worker.py:118](../../dev/smb_os/replenishment_worker.py)부터 4개, [portfolio_worker.py:102](../../dev/smb_os/portfolio_worker.py)부터 2개, [i3_worker.py:140](../../dev/smb_os/i3_worker.py)부터 2개입니다. | 도구 팩은 서버 쪽(컨트롤러와 검증)과 작업기 쪽(도구 코드)을 함께 담아야 합니다. 현재는 실행기가 도구를 동적으로 불러오지 않습니다. |
| Odoo 레지스트리 상한 (0단계 확인) | [registry.py:96](../../odoo/orm/registry.py)에서 프로세스가 보관하는 레지스트리는 `LRU(42)`입니다. | 한 프로세스에 DB 42개를 넘으면 가장 오래 쓰지 않은 레지스트리가 해제됩니다. 설정으로 바꾸는 방법은 확인하지 못했습니다. |
| Docker 구성 | [compose.yaml](../../dev/smb_os/docker/compose.yaml)은 내부 네트워크의 일회성 시험 환경이며, [README](../../dev/smb_os/docker/README.md)에 운영 배포를 인수한 구성이 아니라고 적혀 있습니다. | 운영용 이미지와 배포 구성은 새로 만듭니다. |
| 기준선 (0단계 측정) | Odoo 회귀 502개와 Python 검사 194개는 모듈 62개 구성에서 통과했습니다. 237개 구성의 복제본에서 같은 회귀를 실행한 결과는 시험 502개 중 실패 0건, 오류 2건입니다. 오류 2건은 모두 `test_monitor_concurrency`의 정리 단계에서 나왔습니다. 정리 코드([test_monitor_concurrency.py:75](../../custom_addons/agentic_smb_replenishment/tests/test_monitor_concurrency.py))가 시험용 회사를 삭제할 때 `payment_provider` 기록이 외래 키(`payment_provider_company_id_fkey`)로 막습니다. Python 검사 194개는 통과했습니다. | 새 회사를 만들면 `payment/models/res_company.py`의 `create`가 설치된 결제 공급자를 새 회사에 복사합니다. 62개 구성에서는 설치된 공급자가 없어 드러나지 않았습니다. 1단계에서 정리 코드를 고칩니다. |
| 프로비저닝 시간 (0단계 측정) | 빈 DB에서 설치하면 Starter 122초, Growth 177초, Full 233초가 걸립니다(`base` 초기화 포함). 템플릿 복제는 Starter 평균 8.1초, Full 평균 17~18초입니다. | 복제가 설치보다 약 13~15배 빠르므로 템플릿 복제를 유지합니다. |
| 에셋 번들 (0단계 측정) | 복제 직후 처음 받는 에셋 번들 3개(약 12MB)가 20.5~87.9초 걸렸고, 에셋을 미리 만든 템플릿의 복제본에서는 0.6~0.8초였습니다. | 템플릿 생성 때 에셋을 먼저 만들어 두고 복제해야 합니다(1단계). |
| 테넌트 메모리 (0단계 측정) | Windows 스레드 모드 프로세스 하나에 Full 구성 테넌트 6개를 불러왔을 때 전용 메모리(private bytes)가 85MB에서 369MB로 늘었습니다. 첫 테넌트가 약 115MB를 더했고, 이후 5개 테넌트가 합계 169MB(평균 약 34MB)를 더했습니다. 에셋을 새로 만든 테넌트 둘은 각각 +81MB와 +31MB였습니다. | 로그인과 웹 클라이언트 첫 화면만 요청한 값입니다. 실제 사용 중의 캐시 증가와 Linux prefork 프로세스별 중복은 포함하지 않으므로 상한 산정에 쓰지 않습니다. |

## 3. 아키텍처 결정 (Clean Architecture)

### 3.1 구성

```
제어면 (신규, Odoo 밖)
  테넌트 등록, 플랜 카탈로그와 권한, 프로비저닝, 비밀 저장, 사용량 집계, 업그레이드, 백업
        |
셀 (독립 운영 단위, 업그레이드와 장애 범위를 나눕니다)
  PostgreSQL 1개 + Odoo 풀 (테넌트당 DB, 서브도메인으로 구분) + Agent 실행 풀 + 모델 게이트웨이
        |
테넌트 DB 안
  플랜의 Community 모듈 세트 + agentic_smb 플랫폼 + 플랜이 허용한 도구 팩
```

### 3.2 이 기능의 계층 배치 (제어면)

제어면 코드는 저장소 루트의 `saas/` 폴더에 두는 것을 제안합니다. 폴더 이름은 2단계 시작 때 확정합니다.

| 계층 | 구성 요소 | 책임 |
|---|---|---|
| Domain | `Tenant`, `Plan`, `ModulePack`, `Entitlement`, `UsageRecord`, `ToolPackManifest` | 플랜 누적 규칙, 모듈 의존성 닫힘, 테넌트 상태 전이, 한도 판정. 외부 라이브러리를 import하지 않습니다. |
| Application | `ComputePlanClosure`, `ProvisionTenant`, `ChangePlan`, `SuspendTenant`, `DeleteTenant`, `AcquireTenantLease`·`RenewTenantLease`·`ReleaseTenantLease`·`AssignWorker`(3단계), `RelayModelCall`·`ChangeModelBudget`·`ReportModelUsage`(3단계) | 요청 순서 조정, 멱등 키 처리, 포트 호출 |
| Ports | `ManifestReaderPort`, `PlanCatalogPort`, `TenantRegistryPort`, `TenantDatabasePort`, `TenantAdminPort`(2단계에서 `OdooAdminPort` 대신 이 이름으로 구현), `SecretStorePort`, `SecretGeneratorPort`, `BackupPort`, `ClockPort`, `TenantLeasePort`·`RuntimeStorePort`·`GatewayAccountPort`·`UsageLedgerPort`·`ModelProviderPort`·`IdGeneratorPort`(3단계, `ModelGatewayPort` 하나로 계획했던 것을 책임별로 나눔) | 안쪽 계층이 정의하는 인터페이스 |
| Infrastructure | PostgreSQL 복제 어댑터, Odoo 관리 어댑터, 비밀 저장 어댑터, 모델 공급자 어댑터 | 포트의 실제 구현 |

기존 Odoo 모듈(`agentic_smb`)과 실행기(`dev/smb_os`)는 이미 `portfolio_contract.py`처럼 Odoo 없이 시험되는 순수 규칙 파일을 쓰는 방식이 있으므로, 새로 추가하는 규칙도 같은 방식을 따릅니다.

### 3.3 핵심 결정

| 결정 | 이유 | 감수하는 점 |
|---|---|---|
| 플랜은 모듈 세트, 도구 팩, 한도의 묶음입니다. | 앱 34개를 사용자가 고르게 하면 시험해야 할 조합이 늘어납니다. 플랜 3개만 시험하면 됩니다. | 사용자가 앱 하나만 추가하는 선택은 지원하지 않습니다. |
| 플랜 상향은 모듈 추가 설치이고, 하향은 모듈을 제거하지 않고 메뉴와 도구를 잠급니다. | Odoo에서 모듈을 제거하면 그 모듈의 데이터도 삭제됩니다(일반 동작이며 이 저장소에서 실행해 확인하지는 않았습니다). | 하향한 테넌트의 DB는 줄어들지 않습니다. |
| 새 테넌트는 플랜별 템플릿 DB를 복제해 만듭니다. | 처음부터 설치하면 수 분이 걸릴 수 있습니다(2절). | 템플릿을 모듈 업그레이드마다 다시 만들어야 합니다. |
| 도구 팩이 컴파일러의 확장점입니다. 팩에 등록되지 않았거나 플랜이 허용하지 않은 도구는 컴파일을 거절합니다. | 기존 컴파일러가 지원하지 않는 항목을 거절하는 방식과 같습니다. | 새 업종마다 도구 팩을 작성해야 합니다. |
| 모델 호출은 게이트웨이를 거칩니다. 테넌트는 공급자 키를 갖지 않습니다. | 테넌트별 예산을 한 곳에서 강제하고 키 유출 범위를 줄입니다. | 게이트웨이가 모든 테넌트의 공통 장애 지점이 됩니다. 셀마다 따로 둡니다. |
| 실행기는 제어면이 배정한 테넌트를 임대해 처리합니다. | 현재의 로컬 주소 고정 검사를 목록 기반 허용으로 바꿉니다. | 임대 만료와 중복 실행 처리가 필요합니다. 기존 어드바이저리 락은 재사용하지 않았습니다. 락 키가 DB 전체에서 공유되어 서로 다른 테넌트의 같은 이름이 충돌하기 때문입니다. 그래서 (테넌트, 작업 이름)마다 만료 시각과 세대 번호를 가진 임대로 바꿨습니다(3단계). |
| 외부 효과는 초안, 승인, 전송 순서로 처리합니다. | 점주가 맡긴 범위를 벗어난 지출을 막습니다. | 승인 대기 시간이 생깁니다. |

## 4. 플랜 정의

### 4.1 Community 모듈 세트

의존성(`depends`)과 자동 설치(`auto_install`) 규칙으로 빈 DB에 설치할 때의 모듈 수를 계산합니다(`saas/domain/plan.py`). 아래 수에는 `base`와 우리 모듈 2개(`agentic_smb`, `agentic_smb_replenishment`)가 포함됩니다.

| 플랜 | 추가되는 앱 | 설치 모듈 수(누적, 한국 회사 기준) |
|---|---|---|
| Starter | 10개: contacts, mail, calendar, project, project_todo, sale_management, purchase, stock, account, point_of_sale | 107 |
| Growth | 13개: crm, hr, hr_attendance, hr_holidays, hr_expense, hr_skills, mass_mailing, mass_mailing_sms, survey, website, website_sale, im_livechat, pos_restaurant | 184 |
| Full | 11개: mrp, repair, maintenance, fleet, hr_recruitment, website_hr_recruitment, lunch, website_event, website_slides, marketing_card, data_recycle | 237 |

- 앱 합계는 10 + 13 + 11 = 34개로, Community 앱 전체입니다.
- 한국 회사가 있으면 국가 전용 자동 설치 모듈 `l10n_kr`(계정과목)과 `l10n_kr_sale`이 추가됩니다. 회사 국가가 없는 계산은 Starter 105개, Growth 182개, Full 235개입니다. 한국 회사 기준 값은 0단계에서 빈 DB에 실제로 설치한 결과와 모듈 이름까지 일치하며, Full은 현재 개발 DB의 설치 목록과도 같습니다.
- 빈 DB를 만들 때는 `base`가 같은 단계에서 설치되므로, `base`에만 의존하는 자동 설치 모듈(예: `rpc`)도 포함됩니다. 이미 있는 DB에 앱을 추가할 때는 이 모듈이 포함되지 않습니다. 1단계의 계산 규칙이 이 차이를 구분합니다.
- 계산으로 확인한 배분 보정은 두 건입니다. `project_todo`가 `project`를 끌어오므로 `project`를 Starter에 넣었고, `hr_skills`가 Growth 단계의 의존성으로 확인되어 Growth에 넣었습니다.
- 외부 Python 패키지는 Starter에서 `jsonpatch`(우리 모듈)가 필요하고, Growth부터 `geoip2`가 추가로 필요합니다(요구하는 모듈은 확인하지 않았습니다). 운영 이미지에 포함해야 합니다.
- 계산 규칙은 `saas/domain/plan.py`에 있고, `saas/tests/`의 시험이 고정합니다. 플랜 이름과 앱 배분은 `saas/config/plans.json`에서 바꿀 수 있습니다.

### 4.2 Agent 플랫폼 한도

| 항목 | Starter | Growth | Full |
|---|---|---|---|
| 도구 팩 | 재고 보충, 판매·정산 | 미정 | 미정 |
| 실행 모드 | 시험(synthetic), 초안 | 미정 | 미정 |
| 게시 Agent 수 | 미정 | 미정 | 미정 |
| 월 실행 횟수 | 미정 | 미정 | 미정 |
| 월 모델 예산 | 미정 | 미정 | 미정 |
| 지식 저장 용량 | 미정 | 미정 | 미정 |

'미정'은 사용자가 정할 값입니다. 0단계 측정은 이 값을 정할 때의 입력만 제공합니다. 테넌트 하나가 Odoo 프로세스에 더하는 메모리는 30MB 안팎(로그인과 첫 화면 기준, 2절 표 참고)이고, 모델 비용은 호출마다 기록되지만 테넌트·월 단위 한도는 아직 없습니다. 이 계획에서 만드는 도구 팩은 두 개뿐이므로 Growth와 Full의 도구 팩은 후속 계획에서 정합니다. 4단계의 `plans.json`은 Starter에 두 팩을 나열했고 팩은 앞 플랜에서 누적되므로, 지금은 Growth와 Full도 같은 두 팩을 켭니다. 이 배치는 구현을 검증하기 위한 임시 값입니다. '실행 모드' 행에 대해서는 5단계에서 외부 효과를 켜는 스위치를 DB 설정 `agentic_smb.live_effects`(기본값 꺼짐)로 만들었습니다. 이 값을 플랜마다 어떻게 두고 누가 켜는지는 정하지 않았으므로 표의 '미정'은 그대로 둡니다.

## 5. 의존성

### 5.1 시작 전 확인

- [x] 로컬 격리 환경(`.local/smb-os`, `.venv-smb`, `.venv-smb-agent`)과 PostgreSQL이 있습니다.
- [x] Odoo 502개와 Python 194개 회귀가 모듈 62개 구성에서 통과한 기록이 있습니다.
- [x] 237개 모듈 구성에서의 회귀 기준선을 측정합니다(0단계). 결과: 시험 502개 중 실패 0건, 오류 2건(시험 정리 단계).
- [x] 복원 시험에 쓸 `pg_restore`가 이 컴퓨터에 없으므로, 복원 시험 환경을 정합니다(6단계 전까지). 6단계 시작 때 정했습니다(7절 6단계 참고).

### 5.2 외부 의존성

- 새 패키지는 각 단계 시작 때 필요성을 확인한 뒤 `dev/smb_os/requirements-*.in`처럼 기존 방식으로 기록합니다. 제어면 API 프레임워크 선택은 2단계에서 정합니다.
- 모델 공급자 인증은 5단계 실제 모델 시험에서만 사용합니다. 3단계의 게이트웨이 시험은 로컬 가짜 상류 서버만 호출하며, 실제 공급자를 한 번도 호출하지 않았습니다.

## 6. 테스트 전략

**TDD 원칙**: 테스트를 먼저 작성해 실패하는 것을 확인한 뒤 구현합니다.

| 종류 | 목표 | 목적 |
|---|---|---|
| 독립 Python 단위 검사 (`saas/tests/unit/`) | 규칙 90% 이상 | 플랜 누적, 의존성 닫힘, 상태 전이, 한도 판정 |
| 어댑터 통합 검사 (`saas/tests/integration/`) | 핵심 경로 | 템플릿 DB 복제, Odoo 관리 호출, 비밀 저장 |
| Odoo DB 검사 (`agentic_smb/tests`) | 신규 모델 80% 이상 | 도구 팩 등록, 플랜별 도구 허용, 컴파일 거절 |
| 여러 테넌트 동시 실행 검사 | 2개 테넌트 | 데이터, 체크포인트, 예산 분리 |
| 실제 모델 검증 (5단계) | 도구 팩 2개의 시나리오 1개씩 | 수신 trace, 정상 문서, 승인 흐름 대조 |

기존 회귀 명령은 `docs/plans/PLAN_portfolio-autonomy.md` 4절과 같습니다.

```powershell
# Odoo 회귀 (Windows, 포트 8070, smb_os_test만 사용)
.\dev\smb_os\Start-Local.ps1 -Mode test -Modules 'agentic_smb,agentic_smb_replenishment' -HttpPort 8070

# 독립 Python 검사
cd dev\smb_os
..\..\.venv-smb-agent\Scripts\python.exe -m unittest discover -s . -p "test_*.py"
```

Docker 회귀는 `Test-Docker.ps1` 대신 bash에서 `docker compose -f dev/smb_os/docker/compose.yaml run --rm --env "SMB_TEST_MODULES=agentic_smb,agentic_smb_replenishment" test`를 실행합니다.

`saas/` 검사는 저장소 루트에서 실행합니다. 어댑터 통합 검사 중 PostgreSQL을 쓰는 것은 로컬 PostgreSQL(포트 54329)이 없으면 건너뜁니다. 실제 Odoo를 여러 번 시작하는 검사(`test_odoo_shell_admin`, 약 1분)는 환경 변수 `SAAS_RUN_ODOO=1`일 때만 실행하며, 테넌트 생애주기 전체를 실제 DB에서 확인하는 스크립트는 `docs/implementation/saas-agent-platform/phase2/e2e_lifecycle.py`(약 10분)입니다.

```powershell
.\.venv-smb-agent\Scripts\python.exe -m unittest discover -s saas/tests -t . -p "test_*.py"

# 실제 Odoo 관리 호출 검사 (Git Bash에서는 SAAS_RUN_ODOO=1 을 앞에 붙입니다)
$env:SAAS_RUN_ODOO = '1'; .\.venv-smb-agent\Scripts\python.exe -m unittest saas.tests.integration.test_odoo_shell_admin -v

# 플랜 계산과 템플릿 DB 생성
.\.venv-smb-agent\Scripts\python.exe -m saas.infrastructure.cli plan-closure --plan starter --country KR
.\.venv-smb-agent\Scripts\python.exe -m saas.infrastructure.cli build-template --plan starter --database smb_os_tpl_starter
```

3단계에서 추가한 검사는 다음과 같습니다. 작업기 쪽 검사(`test_tenant_runtime.py`, `test_assigned_workers.py`)는 기존 독립 Python 검사에 함께 들어갑니다. 실제 `langchain_openai` 클라이언트를 게이트웨이에 붙이는 검사는 LangChain이 있는 `.venv-smb-agent`에서만 실행되고, 시스템 Python에서는 건너뜁니다.

```powershell
# 모델 게이트웨이: 작업기가 쓰는 langchain_openai 클라이언트 -> 게이트웨이 -> 가짜 상류 서버
.\.venv-smb-agent\Scripts\python.exe -m unittest saas.tests.integration.test_gateway_with_chat_openai -v

# 두 테넌트를 동시에 처리하는 실제 확인 (약 5분, 포트 8070·8071·8191, 만든 것은 끝에 모두 지움)
.\.venv-smb-agent\Scripts\python.exe docs\implementation\saas-agent-platform\phase3\e2e_two_tenants.py

# 제어면 명령
.\.venv-smb-agent\Scripts\python.exe -m saas.infrastructure.cli leases
.\.venv-smb-agent\Scripts\python.exe -m saas.infrastructure.cli model-usage --tenant cafe1
.\.venv-smb-agent\Scripts\python.exe -m saas.infrastructure.cli set-model-budget --tenant cafe1 --micro-usd 2000000
.\.venv-smb-agent\Scripts\python.exe -m saas.infrastructure.cli gateway --port 8090
```

Git Bash에서 Odoo `--test-tags /모듈이름`을 쓸 때는 `MSYS_NO_PATHCONV=1`을 지정해야 합니다. 지정하지 않으면 태그가 Windows 경로로 바뀌어 그 모듈의 시험이 0개로 집계됩니다. 회귀 후에는 로그에 `Invalid tag`가 없는지 확인합니다(`docs/implementation/saas-agent-platform/phase0/run_regression.sh` 참고). 이 스크립트는 `bash run_regression.sh <DB 이름> <결과 꼬리표>`로 실행하며, Odoo의 결과 줄(`N failed, N error(s) of N tests`)을 직접 읽어 마지막 줄에 `gate=PASS` 또는 `gate=FAIL`을 출력합니다. 기존 `dev/smb_os/verify_test_log.py`는 DB 이름 `smb_os_test`만 인식하므로 템플릿 복제본에는 쓸 수 없습니다.

## 7. 구현 단계

### 0단계: 측정과 기준선

**목표**: 아직 확인하지 못한 값을 측정하고, 이후 단계의 한도와 설계에 필요한 사실을 정합니다. 운영 코드는 바꾸지 않습니다.
**상태**: 완료 (2026-11-08)

#### RED: 판정 기준을 먼저 적습니다
- [x] 측정 항목, 측정 환경, 재현 명령을 이 절에 먼저 기록합니다. 측정값에 합격 기준은 두지 않고, 기록과 재현 가능 여부로 판정합니다. (2026-11-08 기록)

**측정 환경 (측정 시작 시점):** Windows 11, 논리 CPU 22개, 메모리 31.5GB(여유 6.7GB), 디스크 여유 54GB. PostgreSQL 포트 54329(`max_connections` 50, `shared_buffers` 128MB). Odoo는 `workers = 0`인 스레드 모드입니다. Windows에서는 prefork(`workers > 0`)를 쓸 수 없으므로, 운영 Linux의 프로세스당 메모리와 다릅니다. 따라서 메모리 값은 대리 지표이며 운영 값으로 쓰지 않습니다.

**격리 규칙:** 개발 DB(`smb_os_dev`)와 8069 포트의 개발 서버는 읽기 전용 조회 외에 건드리지 않습니다. 측정용 DB는 모두 `smb_os_p0_` 접두사를 쓰고, 포트 8070만 사용합니다.

| 번호 | 측정 항목 | 방법 | 기록할 값 |
|---|---|---|---|
| M1 | 237개 모듈 구성의 회귀 기준선 | 한국 회사 기준으로 Full 세트를 새 DB에 설치한 뒤, 그 복제본에서 `agentic_smb`, `agentic_smb_replenishment` 시험을 실행합니다. | 시험 수, 실패, 오류, 소요 시간. 62개 구성의 기록(502개)과 비교 |
| M2 | 처음부터 설치하는 시간 | Starter와 Full 세트를 빈 DB에 설치합니다. | 단계별 소요 시간, 모듈 수, DB 크기, 파일 저장소 크기 |
| M3 | 템플릿 복제 시간 | PostgreSQL `CREATE DATABASE ... TEMPLATE`와 파일 저장소 복사를 같은 조건에서 3회 측정합니다. | 평균, 최소, 최대, 복제된 크기 |
| M4 | 테넌트 메모리 | Full 복제본 여러 개를 한 Odoo 프로세스에 차례로 로드하고(`dbfilter = ^%d$`, 호스트 이름 첫 구간으로 DB 선택), 로드할 때마다 프로세스 메모리를 기록합니다. | 테넌트 수별 작업 집합 메모리, 첫 요청 응답 시간 |
| M5 | 실행기·플랫폼 코드 확인 | 실행기의 Odoo 인증, `RUNTIME_DSN` 테넌트 분리, 모델 호출 비용 기록, 재고 보충에 묶인 가정을 코드에서 확인합니다. | 파일과 줄 번호가 있는 사실 목록 |

**재현 명령:** 측정 스크립트는 `docs/implementation/saas-agent-platform/phase0/`에 보관합니다. 각 스크립트는 DB 이름을 인자로 받고 `smb_os_p0_`로 시작하지 않으면 종료합니다.

#### GREEN: 측정합니다
- [x] 237개 모듈 구성(별도 시험 DB, 포트 8070)에서 Odoo 회귀와 Python 검사를 실행했습니다. Odoo는 시험 502개 중 실패 0건, 오류 2건이고, Python은 194개가 통과했습니다. 오류의 원인은 2절 표의 '기준선'에 적었습니다.
- [x] 템플릿 DB 복제 시간을 Starter(3회)와 Full(에셋 없음 3회, 에셋 있음 3회)에서 측정했습니다.
- [x] Odoo 프로세스 하나에 Full 구성 테넌트 6개를 불러오며 전용 메모리와 에셋 번들 응답 시간을 측정했습니다. Windows 스레드 모드의 값입니다.
- [x] 실행기의 Odoo 인증 방식, 모델 키 위치, `RUNTIME_DSN`의 테넌트 분리 현황을 코드에서 확인했습니다(2절 표).
- [x] 모델 호출 비용의 기록 위치와 집계 가능 여부를 확인했습니다(2절 표).
- [x] `agentic_smb`에서 재고 보충에 묶인 가정을 찾았습니다. Python, 뷰, 보안, 데이터 파일(15개) 모두에서 0건입니다.
- [x] Starter, Growth, Full을 빈 DB에 실제로 설치해 모듈 수(107, 184, 237)를 확인했습니다.

#### REFACTOR
- [x] 측정 결과를 `docs/implementation/saas-agent-platform/phase0/phase0-measurements.json`에 모았습니다. 측정 스크립트(`build_tier_db.py`, `clone_timing.py`, `memory_probe.py`)와 항목별 결과 파일도 같은 폴더에 있습니다.
- [x] 4.2절의 '미정'은 사용자가 정할 값이라서 비워 두고, 입력 근거만 적었습니다.

#### 품질 게이트
- [x] 모든 측정에 환경과 재현 명령(스크립트)이 있습니다. 회귀 실행 명령은 같은 폴더의 `run_regression.sh`입니다(DB 이름과 결과 꼬리표를 인자로 받습니다).
- [x] 개발 DB(`smb_os_dev`)는 읽기 조회만 했고(설치 모듈 237개 그대로), 저장소의 운영 코드 변경은 0건입니다. 새로 생긴 파일은 이 계획 문서와 `docs/implementation/saas-agent-platform/`뿐입니다.
- [x] 미확인 항목이 '확인함' 또는 '확인 불가와 이유'로 바뀌었습니다(12절).

**측정 한계:** 측정하는 동안 이 컴퓨터의 가용 메모리가 0.1~0.8GB였고(WSL 약 5GB와 다른 앱), 에셋 생성 시간은 호스트 메모리 상태에 따라 20.5초에서 87.9초까지 달라졌습니다. 따라서 시간 값은 상한에 가까운 참고값이고, 전용 메모리(private bytes)와 모듈 수, 시험 결과는 영향이 없습니다. 운영 Linux의 prefork 프로세스 메모리는 측정하지 않았습니다.

**남긴 측정용 DB:** `smb_os_p0_` 접두사 DB 14개(`full`, `starter`, `growth`, `t1`~`t6`, `s1`~`s3`, `reg1`, `reg2`)와 파일 저장소가 남아 있습니다. 1단계에서 `full`, `starter`, `growth`는 템플릿 시험에 쓰고, 나머지는 삭제해도 됩니다.

### 1단계: 플랜 카탈로그와 템플릿 DB

**목표**: 플랜별 모듈 세트를 계산하는 규칙을 시험 가능한 코드로 만들고, 플랜별 템플릿 DB를 생성합니다.
**상태**: 완료 (2026-11-08)

#### RED: 실패하는 테스트를 먼저 작성합니다
- [x] `saas/tests/unit/domain/test_plan_catalog.py`: 플랜 누적, 의존성 닫힘, 자동 설치 규칙, 국가 규칙, 순환과 설치 불가 모듈 거절, 하향 시 잠금 목록을 시험합니다.
- [x] `saas/tests/unit/application/test_compute_plan_closure.py`와 `test_build_plan_template.py`: 가짜 포트로 플랜 계산과 템플릿 생성 순서, 이름 제한, 기존 DB 보호, 실패 시 정리를 시험합니다.
- [x] 구현 전에 시험이 모듈을 찾지 못해 모두 실패하는 것을 확인했습니다.
- [x] (대체 근거로 충족) `test_monitor_concurrency` 정리 오류의 단독 재현은 하지 못했습니다. 그 클래스만 실행하면 `cannot call Registry.new during testing`이라는 다른 오류가 먼저 나옵니다. 대신 0단계의 전체 실행 2회에서 같은 원인의 오류가 나온 기록을 RED 근거로 쓰고, Odoo 셸에서 원인(회사 생성 시 결제 공급자 3개 복사, 삭제 시 RestrictViolation)과 고친 순서를 확인했습니다.
- [x] 템플릿에서 복제한 DB의 첫 에셋 번들 요청이 1초 안에 끝납니다(0.53~0.61초).

#### GREEN
- [x] `saas/domain/plan.py`, `saas/application/compute_plan_closure.py`, `saas/infrastructure/manifest_reader.py`, `plan_catalog_json.py`, 설정 `saas/config/plans.json`
- [x] 템플릿 DB 생성: `BuildPlanTemplate` 유스케이스와 명령(`python -m saas.infrastructure.cli build-template`). 이름 접두사(`smb_os_tpl_`) 제한, 기존 DB 보호, 설치 모듈 검증, 실패 시 DB 삭제를 포함합니다.
- [x] 에셋 번들을 미리 만드는 단계를 포함했습니다. 서버를 종료한 뒤에 끝나므로 복제 원본에 접속이 남지 않습니다.
- [x] `test_monitor_concurrency` 정리 코드를 고쳤습니다([test_monitor_concurrency.py:73](../../custom_addons/agentic_smb_replenishment/tests/test_monitor_concurrency.py)). 회사 삭제 전에 새 회사에 복사된 결제 공급자를 삭제합니다.
- [x] 템플릿 3개(`smb_os_tpl_starter`, `smb_os_tpl_growth`, `smb_os_tpl_full`)를 만들었습니다. 모듈 수 107, 184, 237이 계산값과 일치했고, 총 소요 시간은 141초, 162초, 193초입니다(설치와 에셋 생성 포함).
- [x] HTTP 시험의 연결 리셋 대응: 시험 기반 클래스 `SmbHttpCase`([http_case.py](../../custom_addons/agentic_smb/tests/http_case.py))와 재시도 규칙([reset_retry.py](../../custom_addons/agentic_smb/tests/reset_retry.py))을 추가하고, HTTP 시험 클래스 12개가 이를 상속하도록 바꿨습니다. 규칙은 `dev/smb_os/test_http_reset_retry.py`(13개)로 먼저 시험했습니다(RED 확인 뒤 구현). 재시도는 로그에 `HTTP reset retried`로 남습니다.
- [x] 회귀 스크립트 `run_regression.sh`가 Odoo의 결과 줄을 직접 읽어 `gate=PASS|FAIL`을 판정합니다. 기존 `dev/smb_os/verify_test_log.py`는 DB 이름 `smb_os_test`만 인식해서 다른 DB에서는 시험 0개로 읽히므로 쓰지 않았습니다.

#### REFACTOR
- [x] 계산 규칙을 실제 설치 결과에 고정했습니다. 두 규칙이 달랐던 점은 `base`가 같은 단계에서 설치되는 빈 DB에서는 `base`에만 의존하는 자동 설치 모듈(`rpc`)이 포함된다는 것이며, 이를 시험으로 구분합니다. `saas/tests/fixtures/installed-*-kr.json`은 Odoo가 설치한 모듈 목록이고 계산 결과와 같은지 시험합니다.
- [ ] 템플릿 생성 로그 형식 정리는 하지 않았습니다.

#### 품질 게이트
- [x] 계산 결과가 한국 회사 기준 107, 184, 237이고(회사 국가가 없으면 105, 182, 235), Full이 개발 DB의 237개 목록과 같습니다. 실제 설치 목록과 모듈 이름까지 일치합니다.
- [x] 플랜 3개의 템플릿 복제본에서 우리 모듈 시험 502개가 실패 0건, 오류 0건으로 통과합니다. 아래 '회귀 결과'를 참고하세요.
- [x] Clean Architecture: `saas/domain`과 `saas/application`이 허용된 계층만 import하는지 시험으로 확인합니다(`test_architecture.py`).
- [x] `saas/` 시험 56개와 독립 Python 시험 207개(기존 194개 + 새 13개)가 통과합니다. `saas/` 시험에는 PostgreSQL 통합 시험이 포함됩니다.

**회귀 결과 (시험 502개, 플랜 템플릿의 새 복제본, 2026-11-08):**

| 실행 | Starter | Growth | Full |
|---|---|---|---|
| 정리 코드 수정 뒤 1차 (다른 작업과 동시에 실행, 재시도 없음) | 실패 0, 오류 1 | 실패 0, 오류 1 | 실패 0, 오류 2 |
| 2차 (다른 작업 없이, 재시도 없음) | 실패 0, 오류 0 | 실패 0, 오류 1 | 중단됨 |
| 3차 (재시도 2회) | 실패 0, 오류 0 | 실패 0, 오류 0 | 실패 0, 오류 1 (재시도 3번 연속 실패) |
| **최종 (재시도 8회, 다른 작업 없이)** | **실패 0, 오류 0** | **실패 0, 오류 0 (재시도 2건)** | **실패 0, 오류 0** |

- 0단계에서 나온 `payment_provider` 외래 키 오류와 `test_monitor_concurrency` 오류는 정리 코드 수정 뒤 모든 실행에서 0건입니다.
- 중간 실행의 오류는 모두 HTTP 시험의 `ConnectionResetError`였고, 실행마다 다른 시험에서 나왔습니다. 모두 오류 응답을 기대하는 시험입니다.
- 최종 실행에서 재시도가 일어난 요청은 Growth의 2건(`/json/2/res.partner/search_count`, `/smb/v1/foundation_checks`)이며 각각 1회 재시도로 통과했습니다. 8회를 모두 쓴 요청은 없습니다.
- 소요 시간은 Starter 328초, Growth 346초, Full 357초입니다(Odoo 프로세스 시작부터 종료까지).

**연결 리셋의 원인 (실측):**
- `requests`는 헤더와 본문을 서로 다른 패킷으로 보냅니다. Odoo가 헤더만 읽고 요청을 거절한 뒤 연결을 닫으면, 뒤늦게 도착한 본문 때문에 Windows가 연결을 리셋하고 클라이언트가 응답을 잃습니다.
- 서버를 직접 띄워 200회씩 측정한 결과, 잘못된 Bearer 키로 거절되는 요청은 37%, CSRF 토큰이 없는 JSON 본문은 33~50%, 200KB 본문은 86%에서 리셋되었습니다. 같은 요청을 헤더와 본문을 한 번에 보내면 0%이고, 폼 데이터 본문도 0%입니다(Odoo가 폼 본문을 CSRF 검사 전에 읽기 때문입니다).
- 코드 근거: `HttpDispatcher.dispatch`([dispatcher.py:244](../../odoo/http/dispatcher.py))의 `get_http_params()`는 폼 본문만 읽고 JSON 본문은 읽지 않은 채 CSRF 검사에서 거절합니다.
- 측정 스크립트와 결과는 `docs/implementation/saas-agent-platform/phase1/`에 있습니다(`reset_probe.py`, `result-reset-probe*.json`).
- 이 문제는 플랜 구성과 무관한 Odoo 핵심과 Windows의 동작입니다. 시험에서는 재시도 8회로 대응했습니다(요청이 50%로 리셋될 때 9번 모두 실패할 확률은 약 0.2%). Linux에서도 같은 리셋이 나는지는 확인하지 못했습니다(미확인). 운영 환경에서는 앞단 프록시가 본문을 처리하므로 영향이 없을 것으로 추정하지만 확인하지 않았습니다.
- Windows에서 실행하는 작업기가 거절 응답(예: 만료된 키)을 받을 때도 같은 리셋이 날 수 있습니다. 작업기 쪽 처리는 3단계에서 다룹니다.

### 2단계: 제어면 핵심

**목표**: 테넌트의 생성, 정지, 플랜 변경, 삭제를 멱등하게 처리하고 비밀을 안전하게 보관합니다.
**상태**: 완료 (2026-11-08)

**2단계 시작 때 정한 사항 (코드와 환경을 읽고 정함)**
- 제어면은 이 단계에서 명령줄(CLI)만 제공합니다. 제어면 API 프레임워크는 호출하는 쪽(3단계의 작업기)이 생길 때 정하며, 지금 정하지 않습니다.
- 테넌트 등록부는 PostgreSQL의 제어면 전용 DB에 둡니다. 요청 키와 테넌트 ID의 유일성은 DB 제약으로 보장합니다.
- 테넌트 템플릿은 한국 회사 기준(`KR`)만 있으므로 이 단계의 테넌트는 한국 회사로 만듭니다. 다른 국가는 템플릿이 없어 지원하지 않습니다.
- 템플릿을 복제하면 `database.secret`과 `database.uuid`가 템플릿과 똑같이 복사됩니다(Starter 템플릿 DB에서 확인함). `agentic_smb`의 능력 토큰이 `database.secret`으로 서명되므로([control_record.py:75](../../custom_addons/agentic_smb/models/control_record.py)), 프로비저닝은 이 두 값을 테넌트마다 새로 만들어야 합니다.
- 서비스 계정은 Agent 역할마다 하나이며, 비밀번호 없이 API 키로만 인증합니다. 역할과 키 범위는 코드에서 확인한 값입니다: 제어 작업기(`group_smb_worker`, 범위 `smb_control`), 효과 실행기(`group_smb_executor`, `smb_control`), 운영 작업기(`group_smb_operations_worker`, `smb_operations`), 릴리스 실행기(`group_smb_release_executor`, `smb_release`), 재고 보충 작업기(`group_replenishment_worker`, `smb_replenishment`). 운영 중인 작업기 7개가 이 역할에 어떻게 대응하는지는 확인하지 않았습니다.
- 비활성 사용자는 API 키 인증에 실패합니다(`_check_apikey_credentials`의 `u.active` 조건, [res_users.py:1832](../../odoo/addons/base/models/res_users.py)). 따라서 정지는 서비스 계정을 비활성화하는 방식으로 구현합니다.
- 키는 만료일을 둡니다(기본 90일). 만료 전 교체는 `RotateServiceKeys`로 하며, 자동 예약 실행은 이 단계에서 만들지 않습니다.
- 이 컴퓨터에는 `pg_dump`가 없고(PostgreSQL 클라이언트 도구 없음) Docker도 꺼져 있습니다. 백업은 두 종류로 나눕니다: 같은 클러스터 안의 스냅샷(`cluster_snapshot`: 데이터베이스 복제와 파일 저장소 복사, 이 단계에서 구현·검증)과 `pg_dump` 파일(6단계). 스냅샷은 클러스터 전체가 사라지는 사고를 막지 못합니다.
- 플랜 하향의 '잠금'은 하향으로 빠지는 모듈의 메뉴를 비활성화하는 것으로 구현합니다(모듈과 데이터는 그대로 둡니다). 이 잠금은 화면만 막으며, API 호출과 도구 사용의 차단은 4단계의 도구 팩 허용 목록에서 다룹니다.

#### RED
- [x] 같은 요청 키로 `ProvisionTenant`를 두 번 호출하면 테넌트가 하나입니다. 같은 키에 다른 요청 내용이면 거절합니다. (`test_provision_tenant.py`, 등록부 계약 시험에 8개 동시 호출 시험 포함)
- [x] 프로비저닝이 중간에 실패하면 만들다 만 DB와 비밀이 정리되고 상태가 `failed`로 남습니다. 새 요청 키로 다시 시도할 수 있습니다.
- [x] 새 테넌트의 `database.secret`과 `database.uuid`는 템플릿 및 다른 테넌트와 다릅니다. (실제 Odoo 시험으로 확인)
- [x] `ChangePlan` 하향은 모듈을 제거하지 않습니다. 상향은 빠진 모듈을 설치하고, 결과 모듈 집합을 계산값과 대조합니다.
- [x] `DeleteTenant`는 정지 상태가 아니면 거절합니다. 정지 이후에 만든 백업 기록이 없으면 거절하고, 테넌트 ID와 같은 확인 값이 없으면 거절합니다. 거절한 경우 DB는 그대로입니다.
- [x] 비밀(Odoo API 키, 관리자 비밀번호)이 로그, 반환값, 저장된 실패 사유에 나타나지 않습니다.
- [x] 상태 전이 표에 없는 전이는 거절합니다.
- 확인: 시험 파일을 먼저 만들고 실행하여 새 시험 모듈 5개가 모두 가져오기 오류(구현 없음)로 실패하는 것을 확인했습니다. 가짜 포트로 시험했습니다.

#### GREEN
- [x] 도메인(`Tenant`, 상태 전이, `Secret`, `ServiceRole`, `BackupRecord`), 유스케이스(`ProvisionTenant`, `ChangePlan`, `SuspendTenant`, `ResumeTenant`, `RotateServiceKeys`, `BackupTenant`, `DeleteTenant`), 포트를 구현했습니다.
- [x] 어댑터를 구현했습니다: PostgreSQL 복제와 삭제, PostgreSQL 테넌트 등록부, 파일 비밀 저장소(개발용), Odoo 셸 기반 관리 호출, 클러스터 스냅샷 백업.
- [x] 테넌트당 서비스 계정을 Agent 역할별로 만들고 최소 권한을 부여합니다. 실제 Odoo에서 계정이 역할 그룹과 하위 그룹만 갖고 관리자 그룹(`base.group_system`, `base.group_erp_manager`)이 없으며 비밀번호가 없음을 확인했습니다.
- [x] CLI(조립 지점)를 추가했습니다: `init-control`, `provision`, `change-plan`, `suspend`, `resume`, `rotate-keys`, `backup`, `delete`, `show`, `list`, `reveal-secret`.

#### REFACTOR
- [x] 상태 전이를 한 곳(`saas/domain/tenant.py`의 `TRANSITIONS` 표)으로 모았습니다. 같은 상태로 가는 전이가 둘인 경우(`activate`, `resume`)는 표만으로 구분되지 않아 각 메서드가 출발 상태를 한 번 더 확인합니다(시험이 찾아낸 결함).
- [x] 어댑터 오류를 응용 계층 오류로 변환합니다. PostgreSQL 드라이버 오류는 `DatabaseOperationError`, Odoo 프로세스 실패는 `OdooCommandError`가 되며, 둘 다 `ExternalSystemError`입니다(원인은 `__cause__`). 명령줄은 규칙 거절을 종료 코드 2, 외부 시스템 실패를 1로 구분합니다.

#### 품질 게이트
- [x] 단위 검사 90% 이상: `saas/domain`과 `saas/application`의 문장 662개 중 660개가 단위 검사로 실행됩니다(99%). 실행되지 않은 2개는 1단계의 `plan.py` 129~130행입니다. 통합 검사에서 실제 PostgreSQL 복제(파일 저장소 포함)가 통과합니다.
- [x] Clean Architecture: 유스케이스가 어댑터를 import하지 않고, 어댑터가 유스케이스를 import하지 않으며, 어댑터 생성은 `saas/infrastructure/composition.py` 한 곳에서만 합니다(`test_architecture.py`가 고정).
- [x] 삭제와 플랜 하향 경로에 데이터 손실이 없음을 시험으로 확인했습니다. 단위 시험은 하향 때 제거·삭제 호출이 없고 거절된 삭제에서 DB가 그대로임을 확인합니다. 실제 DB 시험은 하향 뒤 모듈 184개와 연락처 수와 표식 행이 그대로이고, 삭제 뒤에도 백업이 남아 새 DB로 복원되어 같은 자료를 가짐을 확인합니다.

**결과 (2026-11-08)**

| 구분 | 내용 |
|---|---|
| 자동 시험 | `saas/` 196개 통과, 1개 건너뜀(아래 실제 Odoo 시험은 환경 변수가 있을 때만 실행) |
| 실제 Odoo 관리 호출 시험 | `SAAS_RUN_ODOO=1`로 1개 통과(약 68초, 하위 확인 10개). 템플릿 복제본에서 관리자 암호 설정, 키 인증, 최소 권한, 템플릿과 다른 `database.secret`·`database.uuid`, 정지·재개, 키 교체, 메뉴 잠금·해제 |
| 전체 생애주기 확인 (`phase2/e2e_lifecycle.py`) | 확인 19개 모두 통과, 2회 실행. 결과는 `phase2/result-e2e-lifecycle.json` |
| 독립 Python 시험 (`dev/smb_os`) | 207개 통과(변경 없음) |
| Community 코드 변경 | 0건 |

전체 생애주기 확인의 소요 시간(2회차, 초): 테넌트 생성 19.1, Starter에서 Growth로 상향(모듈 77개 설치) 76.2, Growth에서 Starter로 하향(잠금) 5.7, 정지 7.6, 백업 14.2(약 130MB), 삭제 8.6, 거절되는 삭제 각 0.6 이하. 1회차의 테넌트 생성은 20.7초였습니다. 호스트 부하에 따라 달라질 수 있습니다.

**시험이 찾아낸 문제와 처리**
- 템플릿을 복제하면 `database.secret`과 `database.uuid`가 같이 복사됩니다. 프로비저닝 때 테넌트마다 새로 만들도록 했고, 템플릿은 바뀌지 않음을 확인했습니다.
- Odoo의 파일 저장소 파일은 읽기 전용이어서 Windows에서 폴더 삭제가 실패했습니다(실패한 시험이 DB만 지우고 파일 135개를 남김). 읽기 전용을 풀고 다시 지우도록 고쳤고, 실제 파일 속성으로 시험합니다.
- PostgreSQL 세션 시간대(+09:00) 때문에 같은 요청을 다시 보내면 첫 응답과 시각 표기가 달랐습니다. 등록부 연결을 UTC로 고정했습니다.
- Odoo 20에는 `Registry.clear_cache`가 없고(메뉴 캐시는 ORM이 지움), `_check_credentials`는 호출한 레코드가 아니라 환경의 사용자를 검증합니다. 두 가지 모두 실제 실행에서 확인하여 스크립트를 고쳤습니다.

**이 단계에서 만들지 않은 것 (남은 일)**
- 프로비저닝 도중 프로세스가 중단되면 테넌트가 `provisioning`으로 남습니다. 시간 초과로 `failed`로 바꾸는 절차가 없습니다.
- 키 만료 전 자동 교체 예약이 없고, 만료된 뒤 재개해도 키가 자동으로 바뀌지 않습니다(`rotate-keys`를 직접 실행).
- 정지는 서비스 계정만 막습니다. 웹 사용자의 접속 차단은 3단계의 셀 라우팅에서 다룹니다.
- 잠금은 메뉴만 숨기며 API와 도구 사용은 막지 않습니다(4단계).
- 백업은 같은 PostgreSQL 클러스터 안의 스냅샷이어서 클러스터 손실에는 소용이 없고, 삭제 뒤에도 고객 자료의 사본이 남습니다. `pg_dump` 파일, 보존 기간, 파기 절차는 6단계에서 정합니다.
- 스냅샷은 원본의 접속을 끊어야 하므로 정지 상태에서만 만듭니다. 운영 중 백업은 6단계입니다.
- 비밀 저장소는 개발용 평문 파일(`.local/smb-os/secrets`)입니다. 운영 저장소는 정하지 않았습니다.
- 테넌트 관리자가 Odoo 화면에서 직접 모듈을 설치하면, 다음 플랜 변경 때 그 모듈은 플랜 밖 모듈로 보아 잠금 대상이 됩니다. 직접 설치를 막는 방법은 정하지 않았습니다.
- 한국 회사 템플릿만 있어 다른 국가의 테넌트는 만들 수 없습니다.
- 서비스 계정을 매장(`smb.store`)에 배정하는 일은 하지 않았습니다. 계정이 실제 작업을 수행할 수 있는지는 3단계에서 확인합니다.
- 운영 중인 작업기 7개가 서비스 역할 5개에 어떻게 대응하는지는 확인하지 않았습니다.
- Linux에서의 동작은 확인하지 않았습니다(읽기 전용 파일 처리와 프로세스 시작은 Windows에서만 확인).

### 3단계: 실행기의 멀티테넌트화와 모델 게이트웨이

**목표**: 실행기가 제어면이 배정한 여러 테넌트를 처리하고, 모델 호출이 테넌트 예산 안에서만 일어납니다.
**상태**: 완료 (2026-11-08)

**3단계 시작 때 정한 사항 (코드를 읽고 정함)**
- 배정 단위는 '테넌트 + 작업 이름'입니다(예: `monitor:<monitor_ref>`). 임대는 이 쌍마다 하나이며 만료 시각과 새 보유자마다 1씩 커지는 세대 번호(epoch)를 가집니다. 임대는 활성 테넌트만 받을 수 있고, 만료된 임대는 갱신할 수 없습니다. 따라서 테넌트를 정지하거나 삭제하면 작업기가 다음 소유 확인에서 멈춥니다.
- 작업기는 제어면 라이브러리(`saas`)를 직접 불러 임대와 배정 정보를 받습니다. 2단계에서 제어면 API를 만들지 않기로 했으므로 같은 결정을 따르며, 작업기가 제어면 DB 자격 증명을 갖지 않는 구조는 API를 만들 때 정합니다.
- 체크포인트 분리는 테넌트마다 PostgreSQL 역할과 스키마(`rt_<테넌트>`)를 만들어 기존 런타임 DB(`smb_os_runtime_dev`) 안에 둡니다. 역할은 자기 스키마만 쓸 수 있으므로, 작업기가 다른 테넌트의 체크포인트를 읽는 일을 코드가 아니라 DB 권한이 막습니다. 역할의 암호는 비밀 저장소(`runtime_password`)에 둡니다.
- 설정에 `assignment` 항목이 없으면 기존 로컬 시험 모드로 동작합니다(주소 `http://127.0.0.1:8069`, 공유 `RUNTIME_DSN`, `model.env` 키). 기존 독립 Python 시험 207개는 고치지 않고 통과해야 합니다.
- 모델 게이트웨이는 새 HTTP 프로세스입니다. 새 패키지를 쓰지 않도록 표준 라이브러리 `http.server`로 만들고, 기존 작업기가 쓰는 Responses API(`POST /v1/responses`)만 중계합니다. 테넌트 토큰으로 인증하고, 호출 전에 예약하고 응답 뒤에 정산합니다. 공급자 응답을 받지 못하면 예약 금액이 그대로 남습니다(`unknown`).
- 월 예산은 UTC 달력 월 기준 테넌트별 한도(micro USD)입니다. 4.2절의 플랜별 월 예산이 '미정'이므로 개발용 임시 기본값 2,000,000 micro USD(2달러)를 설정으로 두고 계정마다 바꿀 수 있게 합니다. 단가는 [agent_profile.py](../../custom_addons/agentic_smb/models/agent_profile.py)의 값을 `saas/config/model_prices.json`에 복사합니다(두 곳이 어긋날 위험이 있어 시험으로 같은 값임을 확인합니다).
- 이 단계에서는 실제 모델 공급자를 호출하지 않습니다. 가짜 상류 서버로 시험하고, 공급자와의 프로토콜 일치는 5단계의 실제 모델 시험에서 확인합니다. 따라서 게이트웨이가 실제 공급자 응답을 올바르게 읽는지는 이 단계가 끝나도 '미확인'입니다.
- 테넌트 Odoo 주소는 설정의 주소 틀(기본 `http://{tenant_id}.localhost:8069`)로 만듭니다. 한 Odoo 서버가 `--db-filter ^smb_os_t_%d$`로 서브도메인 첫 단어를 DB 이름에 대응시킵니다(Odoo의 `%d`는 호스트의 첫 단어, [router.py:110](../../odoo/http/router.py)).

#### RED
- [x] 배정되지 않은 주소로는 실행기가 시작되지 않습니다. 기존 로컬 시험 모드는 계속 동작합니다. 배정 정보는 제어 DB 이름과 주소 틀 몇 가지만 설정 파일에서 받고, 비밀이나 데이터를 다른 곳으로 보낼 수 있는 항목은 거절합니다. 정지된 테넌트는 작업기를 받지 못합니다. (`dev/smb_os/test_tenant_runtime.py`, `test_assigned_workers.py`)
- [x] 같은 테넌트와 작업 이름의 임대는 한 보유자만 가지며, 만료된 임대는 다른 보유자가 가져가고 세대 번호가 커집니다. 만료된 임대는 갱신할 수 없고, 정지·삭제된 테넌트는 임대를 받지 못합니다. (`test_lease.py`, `test_tenant_lease.py`, PostgreSQL 계약 시험)
- [x] 두 테넌트를 동시에 처리해도 체크포인트, 잠금(임대), 예산이 섞이지 않습니다. 한 테넌트의 키로 다른 테넌트의 Odoo에 접근하면 거절되고, 한 테넌트의 DB 역할로 다른 테넌트의 체크포인트를 읽으면 거절됩니다. (`test_postgres_runtime_store.py`, `phase3/e2e_two_tenants.py`)
- [x] 게이트웨이가 테넌트 예산을 넘는 호출을 상류로 보내지 않고 거절하며, 호출마다 예약·정산·거절·불명 상태와 사용량을 기록합니다. 정지된 테넌트의 호출은 거절합니다. (`test_relay_model_call.py` 25개, `test_model_gateway_server.py`, `test_postgres_gateway_stores.py`)
- [x] 모델 공급자 키가 테넌트 DB, Agent 정의, 실행 기록, 작업기 설정 어디에도 저장되지 않습니다. 실제 두 테넌트 확인에서 테넌트 DB 2개(각 712개 테이블), 제어 DB(6개), 런타임 DB(2개)와 로그 파일 11개에서 확인용 비밀 문자열이 0건이었습니다.
- 구현 전에 시험이 실패하는 것을 확인한 실행 기록은 이 단계에서 따로 남기지 않았습니다. 2단계와 달리 단계별 수치가 없습니다.

#### GREEN
- [x] 임대(도메인 규칙, 유스케이스, PostgreSQL 저장)를 구현하고 정지·삭제와 연결합니다. 임대 판단은 테넌트 행을 `FOR SHARE`로 잠근 같은 트랜잭션에서 하므로, 정지는 판단 전에 커밋되거나 판단이 끝날 때까지 기다립니다.
- [x] 테넌트별 런타임 저장소(PostgreSQL 역할과 스키마)와 게이트웨이 계정을 프로비저닝·정지·재개·삭제에 연결합니다. 프로비저닝이 실패하면 그 호출이 만든 것만 지웁니다.
- [x] 모델 게이트웨이(가격·예산 규칙, 유스케이스, PostgreSQL 장부, HTTP 서버, 공급자 어댑터)를 구현합니다.
- [x] 계획과 다르게 구현했습니다. 배정 정보를 만드는 유스케이스(`AssignWorker`)를 추가했고, 명령 `assign`은 만들지 않았습니다. 배정 정보에 비밀이 들어 있어 명령 출력이 비밀을 찍게 되기 때문입니다. 작업기는 `assignment` 항목(테넌트 ID와 제어면 위치)만 설정에서 받고, 키와 토큰은 제어면에서 직접 읽습니다. `release-lease` 명령도 만들지 않았고, 임대는 만료로 풀립니다.
- [x] 작업기 쪽 공통 모듈 `tenant_runtime.py`를 만들고, 작업기 진입점 6개([monitor_worker.py](../../dev/smb_os/monitor_worker.py), `studio_worker`, `i3_worker`, `i4a_worker`, `i7_worker`, `replenishment_worker`)와 이 작업기들이 쓰는 `portfolio_worker`, `inventory_graph_worker`의 로컬 주소 고정, `RUNTIME_DSN` 사용, 모델 키 사용을 이 모듈로 옮겼습니다. `i2_worker`(합성 공급자를 쓰는 시험용 작업기)와 `release_control`(`local-synthetic` 환경과 SQLite 장부를 검증)은 로컬 시험 전용이어서 옮기지 않았습니다.

#### REFACTOR
- [x] 실행기 설정을 파일 하나에서 제어면이 주는 배정 정보로 옮기고, 로컬 시험 모드와 공통 경로를 정리했습니다. 작업기 역할 5개와 설정 키의 대응은 `SETTINGS_KEYS` 한 곳에 있습니다.
- [x] 작업기마다 따로 있던 주소 확인, 런타임 DSN 선택, 모델 연결 선택을 `tenant_runtime.py`의 함수 하나씩으로 모았습니다.

#### 품질 게이트
- [x] Python 207개와 새 검사가 통과했습니다(아래 결과). Odoo 모듈 코드(`addons`, `odoo`, `custom_addons`의 비시험 파일)는 바뀌지 않았습니다. Odoo 502개 회귀는 이 단계에서 다시 실행하지 않았습니다. Odoo 모듈 코드가 바이트 단위로 같기 때문입니다.
- [x] 두 테넌트 동시 실행 검사에서 교차 접근 0건입니다(25개 확인 모두 통과, 2회 실행).
- [x] Clean Architecture: 게이트웨이와 임대 규칙이 포트 뒤에 있고, 도메인에 네트워크 호출이 없습니다. `test_architecture.py`가 도메인의 표준 라이브러리 한정, 응용 계층의 도메인·응용 한정, 어댑터 생성 위치를 고정합니다.

**결과 (2026-11-08)**

| 구분 | 내용 |
|---|---|
| 자동 시험 | `saas/` 443개 통과, 8개 건너뜀. 건너뛴 8개는 `langchain_openai`가 없는 Python에서 건너뛴 7개와, 환경 변수가 있을 때만 실행하는 실제 Odoo 시험 1개입니다. |
| 실제 클라이언트 시험 | 에이전트 가상환경(`.venv-smb-agent`)에서 작업기가 쓰는 `ChatOpenAI` → 게이트웨이 → 가짜 상류 서버 시험 7개 통과 |
| 단위 시험 범위 | 단위 시험 340개. `saas/domain`과 `saas/application`의 문장 1,137개 중 1,135개 실행(99%), 분기 180개 중 일부만 실행된 것 0개. 실행되지 않은 2개는 1단계의 `plan.py`입니다. |
| 독립 Python 시험 (`dev/smb_os`) | 250개 통과(기존 207개는 고치지 않았고, 새 시험 43개 추가) |
| 정적 검사 | `ruff`(F, E9)가 `saas`, `dev/smb_os`, `docs/implementation/saas-agent-platform`에서 오류 0건. 이 단계의 변경이 아닌 기존 시험 파일 2개(`test_inventory_expression.py`, `test_monitor_worker.py`)의 안 쓰는 import 4건은 손대지 않았습니다. |
| Odoo 모듈 코드 변경 | 0건 (`addons`, `odoo`, `custom_addons`의 비시험 파일) |
| 두 테넌트 동시 실행 (`phase3/e2e_two_tenants.py`) | 확인 25개 모두 통과, 2회 실행. 결과는 `phase3/result-e2e-two-tenants.json`(2회차) |

두 테넌트 동시 실행 확인(2회차)에서 본 것은 다음과 같습니다. 이 확인은 Odoo 서버 1개(`--db-filter ^smb_os_t_%d$`)에 테넌트 A, B를 올리고, 작업기 2개를 임대 시간 6초로 60초 동안 실행합니다. 모델 공급자는 가짜 상류 서버입니다.
- 두 작업기가 같은 시각에 임대를 가졌고, 각자의 키는 자기 테넌트의 Odoo만 열었습니다. 상대 테넌트의 Odoo에 보낸 요청은 A 20회, B 78회 모두 거절되었습니다. 각자의 런타임 로그인으로 상대 스키마를 읽으려는 시도도 A 20회, B 78회 모두 권한 오류였습니다.
- 테넌트 B의 월 예산을 100 micro USD로 낮췄더니 B의 모델 호출은 4회 성공한 뒤 74회 거절되었고, 사용량은 80(보류 0)에서 멈추어 한도를 넘지 않았습니다. 같은 시간에 테넌트 A는 12회 모두 성공했고 사용량은 240 micro USD였습니다.
- 장부의 호출 수가 작업기가 본 수와 같았습니다(A는 정산 12, B는 정산 4와 거절 74). 상류 서버가 받은 요청은 장부에서 정산된 호출과 정확히 일치했고, 모든 요청에는 게이트웨이가 가진 공급자 키만 실려 있었으며 테넌트 토큰은 없었습니다.
- A를 정지하자 A의 모델 호출은 403(정지)이 되었고, A의 작업기는 정지 요청 뒤 5.4초(1회차), 7.2초(2회차)에 스스로 멈추었습니다. B의 작업기는 임대를 잃지 않고 60.7초를 끝까지 실행했습니다.
- 확인용 비밀 문자열은 테넌트 DB 2개(각 712개 테이블), 제어 DB(6개), 런타임 DB(2개)와 로그 파일 11개 어디에도 없었습니다. 실행이 끝난 뒤 임시 DB와 역할이 남지 않았습니다.

소요 시간(2회차, 초): 테넌트 생성 14.7과 16.1(1회차는 15.5와 15.2), Odoo 시작 3.7, 정지 4.2. 호스트 부하에 따라 달라질 수 있습니다.

**구현과 확인 중 찾아낸 문제와 처리**
- 어떤 시험에도 걸리지 않은 누락이 정적 검사에서 나왔습니다. `i3_worker.py`가 `tenant_runtime`을 import하지 않았는데, 이 줄을 실행하는 시험이 없었습니다. import를 추가하고, 일회성 작업기(`i3`, `i7`, `i4a`, `replenishment`)의 진입점 시험을 만들었습니다.
- 게이트웨이도 Windows에서 연결 리셋을 일으켰습니다. 요청 본문을 읽기 전에 401이나 413으로 답하면 클라이언트가 리셋을 받았습니다. 본문을 먼저 읽고(최대 16 MiB까지 비우고) 답하도록 고쳤습니다.
- 작업기가 임대를 잃은 사실이 일반 오류처럼 삼켜지지 않도록 `LeaseLostError`를 `RuntimeError`나 `requests.RequestException`의 하위 오류로 만들지 않았습니다. 작업기 반복문이 그 오류들을 처리하고 계속 실행하기 때문입니다.
- 공급자가 401이나 403으로 응답해도 공급자의 오류 문구로 키가 노출되지 않도록, 클라이언트에는 일반적인 502만 전달합니다.
- 한 테넌트의 역할로 PostgreSQL을 조회한 시험이 기본 검색 경로에 가려 실패했습니다. 제어면 테이블은 `public.`을 붙여 이름을 지정해야 읽기 거절을 올바르게 확인합니다.
- `*.localhost` 이름이 이 Windows 컴퓨터에서 해석되지 않았습니다. 개발용 `resolve_localhost_names()`가 `*.localhost`를 로컬 주소로 보내며(RFC 6761), hosts 파일은 바꾸지 않았습니다.

**거절된 요청이 어떻게 끝나는지 (2단계 미확인 항목에 대한 답)**
- 다른 테넌트의 키로 보낸 요청은 대부분 HTTP 200 안의 JSON-RPC 오류(`control_transport_error`)로 끝났습니다. 그러나 일부는 연결 단계의 오류로 끝났습니다. A는 20회 중 `ChunkedEncodingError` 6회와 `ConnectionError` 1회, B는 78회 중 `ChunkedEncodingError` 17회와 `ConnectionError` 1회였습니다.
- 따라서 Windows에서는 거절된 요청이 연결 오류로 끝날 수 있습니다. 작업기는 `requests.RequestException`을 전송 오류로 처리하므로 멈추지 않고 계속 실행되었습니다. Linux에서의 동작은 확인하지 않았습니다.

**이 단계에서 만들지 않은 것 (남은 일)**
- Odoo가 게이트웨이의 거절을 '불명 호출'로 기록합니다. `InferenceBudget`([i3_worker.py](../../dev/smb_os/i3_worker.py))이 모델 호출이 실패하면 Odoo에 `unknown`으로 알리므로, 예산 초과나 정지로 거절된 호출도 같은 취급을 받아 그 실행은 불명 호출이 해소될 때까지 새 모델 호출을 하지 못합니다. 해소에는 Odoo에 '예약 취소' 동작이 필요하며 Odoo 모듈 코드를 바꿔야 하므로 5단계 이후로 넘깁니다.
- 실제 모델 공급자를 호출하지 않았습니다. 게이트웨이가 실제 공급자 응답과 단가를 올바르게 읽는지는 5단계 전까지 확인하지 못했습니다. 단가 값(`saas/config/model_prices.json`)은 [agent_profile.py](../../custom_addons/agentic_smb/models/agent_profile.py)의 값을 복사한 것입니다.
- 게이트웨이 프로세스가 하나입니다. 셀마다 따로 두는 구조와 이중화는 만들지 않았습니다.
- 테넌트를 작업기에 자동으로 배정하는 스케줄러가 없습니다. 운영자가 작업기를 `assignment` 설정과 함께 시작합니다.
- 프로비저닝 도중 중단된 테넌트를 `failed`로 바꾸는 시간 초과 절차가 없습니다(6단계).
- `i2_worker`와 `release_control`은 로컬 시험 전용으로 남겼습니다.
- 비밀 저장소는 여전히 개발용 평문 파일입니다. 작업기가 제어면 DB 자격 증명을 갖는 구조도 그대로입니다(제어면 API를 만들 때 정합니다).
- `*.localhost` 이름 해석 보정은 개발용입니다. 운영에서는 DNS와 역방향 프록시가 필요합니다.
- 월 예산 기본값 2,000,000 micro USD는 개발용 임시 값입니다. 4.2절의 플랜별 한도는 '미정'입니다.

### 4단계: 도구 팩 구조와 컴파일러 일반화

**목표**: 컴파일러가 하드코딩된 도구 목록이 아니라 도구 팩 레지스트리에서 도구와 평가기를 읽도록 바꾸고, 재고 보충과 판매·정산 두 팩으로 일반성을 검증합니다.
**상태**: 완료 (2026-11-08)

**4단계 시작 때 정한 사항 (코드를 읽고 정함)**
- 현재 코드에는 컴파일러가 네 개 있습니다. 플랫폼의 `smb-linear-1`([agent_compiler.py](../../custom_addons/agentic_smb/models/agent_compiler.py))과 재고 보충의 `native-inventory-1`, `native-inventory-2`, `native-inventory-3`(`studio_compiler.py`, `studio_control_compiler.py`, `studio_expression_compiler.py`)입니다. 네 곳 모두 도구 이름과 평가기 이름을 코드 안의 튜플이나 문자열로 비교합니다. 2절의 조사에서는 컴파일러를 하나로 보았으므로, 이 단계는 네 곳을 모두 레지스트리 조회로 바꿉니다.
- 도메인마다 작업, 실행, 효과 모델이 따로 있습니다. 지출은 `smb.goal`과 `smb.agent.run`, 재고 보충은 `smb.replenishment.task`와 `smb.replenishment.run`을 씁니다. 모델 호출 예약, 실행 기록, 소유권 확인도 각각 따로입니다. 따라서 두 번째 팩을 위해 도구 팩 공통의 실행 계층(`smb.pack.run`, `smb.pack.call`, `smb.tool.draft`)을 새로 만듭니다. 이 계층은 읽기 도구와 초안 도구만 다룹니다.
- 재고 보충은 기존 실행 모델과 작업기(`inventory_graph_worker.py`)를 그대로 씁니다. 이 단계에서 바꾸는 것은 도구 선언과 컴파일 검사를 레지스트리로 옮기는 부분뿐입니다. 재고 보충을 공통 실행 계층으로 옮기는 일은 하지 않습니다. 이 결정에 따라 품질 게이트의 '같은 실행기' 항목을 아래와 같이 구체화했습니다.
- 팩 선언은 Odoo 없이 시험되는 순수 Python 파일(`tool_pack_contract.py`)에 둡니다. 팩 하나는 팩 ID, 필요한 Odoo 모듈, 도구(읽기, 초안, 가상 효과), 평가기를 선언합니다. 레지스트리는 같은 도구 키를 두 팩이 선언하는 것을 거절하고, 외부 효과가 있는 도구(`external`)의 등록을 거절합니다. 외부 효과는 5단계의 승인 흐름이 생기기 전에는 팩에 들어올 수 없습니다.
- 레지스트리는 Python 프로세스 전체에서 공유됩니다. 같은 프로세스가 팩 모듈이 설치된 DB와 설치되지 않은 DB를 함께 처리하므로, 팩이 켜져 있는지는 요청하는 DB마다 판단합니다. 켜지는 조건은 두 가지를 모두 만족하는 것입니다. 첫째, 팩이 필요로 하는 모듈이 그 DB에 설치되어 있어야 합니다. 둘째, 그 DB의 시스템 설정 `agentic_smb.tool_packs`(팩 ID 목록)에 팩이 들어 있어야 합니다. 이 설정이 없으면 제한이 없는 로컬 시험 모드로 보고 설치된 팩을 모두 허용합니다. 3단계의 '배정 없음은 로컬 모드'와 같은 규칙이며, 기존 Odoo 시험을 고치지 않고 통과시키기 위해서입니다.
- 기본 제공 팩 `core.synthetic`(도구 `read_goal`, `read_policy`, `synthetic.spend`, 평가기 `spend_with_citation@1`)은 항상 켜져 있습니다. 이 팩이 `smb-linear-1`의 허용 목록을 선언합니다.
- 컴파일러 버전 이름(`COMPILER_VERSION`)은 바꾸지 않습니다. 레지스트리 조회로 바꾸어도 기존 정의의 정규화 결과와 해시가 같아야 하며, 이를 변경 전에 계산해 둔 고정 해시로 확인합니다. 기존 게시 자산은 버전 이름과 해시만으로 검증되므로 해시가 같으면 유효성이 유지됩니다.
- 새 컴파일러 `smb-pack-1`(정의 형식 `schema_version` 6)은 팩 하나를 고르고 시작, 읽기(1~3개), Agent, 초안 작성, 확인, 종료를 일직선으로 잇는 흐름을 컴파일합니다. 팩 ID와 모든 도구, 평가기는 레지스트리에서 확인합니다. 정의 초안·컴파일·후보 흐름은 기존 `smb.agent.definition`을 그대로 쓰고, 형식 번호가 6일 때만 새 컴파일러로 보냅니다.
- 팩 자산의 게시는 이 단계에서 열리지 않습니다. 기존 게시 규칙은 같은 해시로 검증된 실제 모델 실행을 요구하며, 팩 실행의 실제 모델 시험은 5단계에서 합니다. 따라서 4단계의 팩 자산은 컴파일과 시험 후보까지 가능하고 게시는 거절됩니다.
- 판매·정산 팩(`sales.settlement`)은 `agentic_smb` 모듈 안에 둡니다. 합성 POS 연결과 대조 기록(`smb.connector.connection`, `smb.reconcile.job`)이 이미 이 모듈에 있기 때문입니다. 새 Odoo 모듈을 만들면 플랜의 모듈 수(107, 184, 237)와 템플릿 DB가 바뀌므로 만들지 않습니다. 이 팩이 읽는 자료는 Odoo의 `sale`, `account`, `point_of_sale` 데이터가 아니라 합성 POS의 대조 결과입니다. Odoo 판매·회계 문서를 읽는 도구는 이 단계에서 만들지 않으며 남은 일로 기록합니다.
- 판매·정산 팩의 도구는 읽기 도구 둘(`read_settlement_reconciliation`: 연결의 가장 최근 대조 결과, `read_settlement_policy`: 고정된 통화, 범위, 초안 한도), 초안 도구 하나(`draft_settlement_note`), 평가기 하나(`settlement_note_matches_reconcile@1`)입니다. 초안은 항상 `draft` 상태이며 Odoo의 회계 전표, 재고 이동, 외부 호출을 만들지 않습니다.
- 작업기 쪽은 팩 선언만으로 도구를 만드는 공통 모듈(`pack_tools.py`)과 공통 실행기(`pack_worker.py`)를 새로 만듭니다. 읽기와 초안 도구는 공통 서버 경로(`/smb/v1/packs/...`)를 호출하므로, 새 팩이 읽기와 초안 도구만 쓴다면 작업기 코드를 더하지 않아도 됩니다. 서버에서 도구마다 처리 함수와 입력 검증은 팩이 제공해야 합니다.
- 제어면은 플랜 카탈로그(`saas/config/plans.json`)에 플랜별 도구 팩 목록을 더하고, 팩 카탈로그(`saas/config/tool_packs.json`)에 팩의 필요 모듈을 둡니다. 플랜의 모듈 닫힘에 필요 모듈이 없으면 그 팩은 그 플랜에서 켜지지 않으며, 플랜 목록에 그런 팩을 적으면 오류입니다. 프로비저닝과 플랜 변경이 켜진 팩 목록을 테넌트의 `agentic_smb.tool_packs`에 기록합니다. Odoo 쪽 팩 선언과 제어면의 팩 카탈로그가 어긋나지 않도록 시험이 두 파일을 대조합니다.
- 플랜을 내려서 팩이 꺼져도 이미 만든 정의, 컴파일 결과, 초안은 지우지 않습니다. 꺼진 팩은 새 컴파일과 새 실행을 거절합니다.

#### RED
- [x] 레지스트리: 같은 도구 키를 두 팩이 선언하면 등록이 거절됩니다. 외부 효과 도구는 등록이 거절됩니다. 팩 ID와 도구 키의 형식을 검사합니다.
- [x] 회귀: 기존 컴파일러 4개가 기본 인자로 만든 정규화 정의와 해시가 변경 전 고정 값과 같습니다.
- [x] 레지스트리에 없는 도구나 평가기를 쓰는 정의는 컴파일이 거절됩니다(기존 오류 코드 유지).
- [x] 허용 팩 설정에 없는 팩, 또는 필요한 모듈이 설치되지 않은 DB의 팩은 컴파일과 새 실행이 거절됩니다. 설정이 없으면 설치된 팩이 모두 허용됩니다.
- [x] 재고 보충을 레지스트리 경유로 옮긴 뒤에도 기존 재고 보충 시험이 모두 통과합니다.
- [x] 판매·정산 팩: 합성 POS 시나리오 4개(`smb.synthetic.pos.scenario`)에서 읽기 도구가 대조 결과와 같은 값을 주고, 초안 도구는 대조 결과와 어긋난 내용을 거절하며, 평가기는 일치하는 초안만 통과시킵니다.
- [x] 공통 실행 계층: 다른 매장의 연결을 대상으로 한 실행은 거절됩니다. 읽기 결과는 처음 값으로 고정됩니다. 같은 요청의 초안은 하나만 생기고, 다른 내용으로 다시 만들면 거절됩니다. 모델 호출 한도를 넘는 예약은 거절됩니다. 초안은 항상 `draft`이고 외부 전송이 0건입니다.
- [x] 제어면: 플랜 카탈로그의 팩이 필요 모듈과 대조되고, 프로비저닝과 플랜 변경이 테넌트에 허용 팩을 기록합니다.
- [x] 작업기: 팩 선언만으로 도구를 만들어 판매·정산 정의를 모델 대역으로 끝까지 실행합니다.
- 예상: 신규 항목은 실패하고 회귀 항목은 통과합니다.

#### GREEN
- [x] 팩 선언 형식(도구, 평가기, 필요 모듈)과 레지스트리를 구현하고, 기본 제공 팩과 재고 보충 팩을 선언합니다.
- [x] 컴파일러 4개가 레지스트리와 허용 팩 판단을 쓰도록 바꿉니다.
- [x] 허용 팩 판단(설치된 모듈과 `agentic_smb.tool_packs`)과 새 컴파일러 `smb-pack-1`을 구현합니다.
- [x] 공통 실행 계층(`smb.pack.run`, `smb.pack.call`, `smb.tool.draft`), 공통 서버 경로, 판매·정산 팩의 처리 함수를 구현합니다.
- [x] 작업기의 `pack_tools.py`와 `pack_worker.py`를 구현합니다.
- [x] 제어면의 플랜별 팩 목록, 팩 카탈로그를 구현했고, 프로비저닝과 플랜 변경이 켜진 팩 목록을 테넌트 DB의 시스템 설정 `agentic_smb.tool_packs`에 기록합니다. 제어면 DB의 테넌트 기록에는 팩 목록을 따로 저장하지 않습니다. 목록은 플랜에서 언제든 다시 계산되기 때문입니다.
- 주의: 컴파일러 버전 이름을 올리지 않는 대신, 고정 해시 시험으로 기존 정의의 해시가 같음을 먼저 정합니다.

#### REFACTOR
- [x] 네 컴파일러에서 겹치던 도구·평가기 허용 확인 12곳을 `ToolPack.allows_node` 한 곳으로 모았습니다. 컴파일 결과의 해시는 그대로입니다. 팩 작성 안내는 [tool-pack-authoring-guide.md](../implementation/saas-agent-platform/tool-pack-authoring-guide.md)에 남겼습니다.

#### 품질 게이트
- [x] Odoo 시험이 통과했습니다. `smb_os_test`에서 595개와 237개 모듈 템플릿 복제본에서 595개가 모두 실패 0건, 오류 0건입니다(아래 결과).
- [x] 판매·정산 팩은 공통 컴파일러 진입점(레지스트리 조회)과 공통 실행기(`pack_worker`)로 동작하고, 재고 보충 팩은 같은 레지스트리 조회로 컴파일됩니다. 재고 보충의 실행은 기존 작업기를 쓰며, 이 차이를 남은 한계로 기록합니다. 실제 테넌트 DB에서 판매·정산 실행 2건이 `pack_worker`로 끝까지 돌았습니다(아래 결과).
- [x] 팩 선언의 필요 모듈이 플랜의 모듈 세트와 대조되어, 모듈이 없는 플랜에서는 팩이 켜지지 않습니다.
- [x] 외부 효과 도구가 등록되지 않고, 초안 외의 효과가 0건입니다.
- [x] Clean Architecture: 제어면의 팩 규칙은 도메인에 있고 표준 라이브러리만 씁니다.

**결과 (2026-11-08)**

| 구분 | 내용 |
|---|---|
| Odoo 시험 (Windows) | `smb_os_test`에서 595개, 237개 모듈 템플릿 복제본(`smb_os_t_p4full1`)에서 595개. 둘 다 실패 0건, 오류 0건이며 `Invalid tag`가 0건입니다. 3단계까지의 502개에 신규 93개가 더해졌습니다. |
| 자동 시험 (`saas/`) | 490개 통과, 1개 건너뜀. 건너뛴 1개는 환경 변수가 있을 때만 실행하는 실제 Odoo 시험(`test_odoo_shell_admin`)이며, 팩 목록의 쓰기·교체·비우기 확인을 더해 따로 실행했고 통과했습니다. |
| 단위 시험 범위 | 단위 시험 383개. `saas/domain`과 `saas/application`의 문장 1,236개 중 1,234개 실행(99%), 분기 208개 중 일부만 실행된 것 0개. 실행되지 않은 2개는 1단계의 `plan.py`(142~143행)이고, 새 파일 `tool_pack.py`와 `plan_tool_packs.py`는 100%입니다. |
| 독립 Python 시험 (`dev/smb_os`) | 311개 통과(3단계의 250개에 새 시험 61개 추가: 팩 선언·레지스트리 42개, 작업기 19개) |
| 정적 검사 | `ruff`(F, E9)가 `saas`, `dev/smb_os`, `docs/implementation/saas-agent-platform`에서 새로 만든 파일의 오류 0건입니다. Odoo 셸 스크립트(`saas/infrastructure/odoo_scripts`, `phase4/shell_*.py`)는 실행 시점에 `env`, `DATA`, `emit`이 주입되므로 제외했습니다. 3단계에서 남긴 기존 시험 파일 2개의 안 쓰는 import 4건은 손대지 않았습니다. |
| 컴파일러 출력 | 기존 4개 컴파일러의 정규화 정의와 해시가 변경 전 값과 같습니다. 변경 전에 `odoo-bin shell`로 계산해 둔 값과 레지스트리 이전 뒤, 그리고 `allows_node` 정리 뒤에 다시 계산한 값을 비교했습니다. 컴파일러 버전 이름은 바꾸지 않았습니다. |
| 템플릿 갱신 | `smb_os_tpl_starter`, `growth`, `full`을 제자리에서 `-u agentic_smb,agentic_smb_replenishment`로 갱신했습니다(26초, 31초, 44초, 오류 0건). 모듈 집합은 그대로여서 프로비저닝의 모듈 검증이 통과합니다. |
| 실제 테넌트 확인 (`phase4/e2e_tool_packs.py`) | 확인 23개 모두 통과(1회 실행). 결과는 `phase4/result-e2e-tool-packs.json`. |

실제 테넌트 확인에서 본 것은 다음과 같습니다. 이 확인은 Growth 템플릿에서 테넌트 1개를 만들고, 그 DB를 Odoo 서버 1개로 열어 `pack_worker`를 같은 프로세스에서 실제 Odoo 경로와 테넌트의 런타임 스키마에 연결해 실행합니다. 모델은 올바른 모델이 쓸 메모를 그대로 내는 고정 대역이며 공급자를 호출하지 않습니다. 따라서 구조를 확인한 것이고 모델 품질을 확인한 것이 아닙니다.
- 프로비저닝이 팩 목록 `["inventory.replenishment", "sales.settlement"]`을 테넌트 DB에 기록했습니다. 판매·정산 정의는 `smb-pack-1`로 컴파일되었고(해시 앞 12자 `e313436b9385`) 실행 2건이 대기 상태로 만들어졌습니다.
- 실행 A는 `begin`, 읽기 2회, `reserve`, `settle`, `draft`, `evaluate`, `read`, `finish` 순서로 경로를 불러 `verified`로 끝났습니다. 초안은 1건이고 상태는 `draft`이며, 모델 호출은 1건이 `settled`(입력 200, 출력 80 토큰)입니다.
- 실행 B는 작업기를 읽기 2회가 끝난 뒤 `reserve` 직전에 종료시켰습니다. 실행은 `running`이었고 모델 호출은 0건이었습니다. 새 작업기가 같은 실행을 이어받아 읽기 요청을 한 번도 다시 보내지 않고 `verified`로 끝냈습니다. 두 실행 모두 테넌트의 런타임 스키마에 체크포인트 12개씩이 남았습니다.
- 두 실행이 끝난 뒤 늘어난 표는 `smb_control_event` 88행, `smb_control_request` 78행, `smb_pack_call` 2행, `smb_tool_draft` 2행뿐입니다. `account_`, `sale_`, `purchase_`, `stock_`, `pos_`, `payment_`로 시작하는 표, `mail_message`, `mail_mail`, 그리고 다른 `smb_` 표는 행 수가 같았습니다.
- 팩을 꺼 보았습니다. 목록에 재고 보충만 있으면 판매·정산 정의의 컴파일과 새 실행이 `tool_pack_not_enabled`로 거절되었습니다. 목록이 `[]`이면 항상 켜진 `core.synthetic`만 남았고, 끝난 실행과 컴파일된 버전은 그대로 읽혔습니다. 읽을 수 없는 값을 넣으면 모두 켜는 쪽으로 풀리지 않고 `tool_pack_setting_invalid`로 새 작업이 막혔습니다. 확인이 끝나면 설정을 원래 값으로 돌렸고, 초안 2건도 그대로였습니다.
- 목록을 손으로 `[]`로 바꾼 뒤 플랜을 Starter로 내리자 모듈 77개가 잠기고 목록이 다시 두 팩으로 기록되었습니다. Growth로 올리자 잠금이 풀렸고 목록이 유지되었으며, 판매·정산 정의가 다시 컴파일되고 새 실행도 만들어졌습니다.

소요 시간(초): 테넌트 생성 62.3(Growth 복제와 Odoo 셸 2회), 정의·연결·대기 실행 만들기 17.3, Odoo 서버 시작 25.3, 실행 A 7.8, 플랜 하향 30.4.

**구현과 확인 중 찾아낸 문제와 처리**
- 모델 호출 도중 작업기가 죽은 실행은 이어서 실행할 수 없습니다. 서버가 아직 정산되지 않은 호출이 있으면 새 예약을 `model_usage_unresolved`로 거절하기 때문입니다. 작업기 시험의 가짜 서버가 이 규칙을 지키지 않아 '이어서 끝난다'는 잘못된 시험이 통과하고 있었고, 실제 확인을 설계하면서 발견했습니다. 가짜 서버가 같은 규칙을 지키게 고쳤고, 시험을 둘로 나누었습니다. 읽기가 끝난 뒤 예약 전에 죽으면 체크포인트에서 이어 끝나고, 호출 도중 죽으면 실행이 `model_usage_unresolved`로 `failed` 처리됩니다. 3단계에서 기록한 '예약 취소 동작이 없다'는 한계와 뿌리가 같습니다.
- 공통 작업기가 모델 설정을 얻으려고 `replenishment_worker`를 import하고 있었습니다. 공통 작업기의 코드에 업종 이름이 없어야 한다는 시험(`GenericityGuardTest`)이 잡아냈고, 모델 연결 설정을 공통 작업기 안에 직접 두었습니다.
- LangChain의 도구는 스키마에 없는 인자를 오류로 거절하지 않고 버립니다. 읽기 도구는 모델이 무엇을 넣어도 서버에는 `tool_key` 하나만 전달하므로 결과는 안전하지만, '인자를 거절한다'는 시험은 '모델이 덧붙인 값이 서버에 전달되지 않는다'는 시험으로 바꾸었습니다.
- `dev/smb_os/test_assigned_workers.py`가 `ProvisionTenant`를 직접 만들고 있어, 새 필수 인자 `tool_packs`가 없어 15개 시험이 오류였습니다. 제어면 시험만 실행했을 때는 드러나지 않았고 `dev/smb_os` 전체를 실행해서 발견했습니다. 인자를 추가해 고쳤습니다.
- Odoo의 JSON 필드는 빈 객체 `{}`를 NULL로 저장합니다. 필수 값으로 두면 빈 읽기 결과가 저장되지 않으므로 필수로 두지 않았습니다.
- 시험 환경에서는 `ir.config_parameter.set_str`이 접근 오류를 냈습니다. 시험은 관리자 권한으로 만들고 쓰는 보조 함수(`set_tool_packs`)를 쓰고, 제어면은 관리자 셸 스크립트로 씁니다.
- 시험 클래스의 `run` 속성이 `unittest`의 `run`을 가려 시험이 실행되지 않았습니다. 이름을 `pack_run`으로 바꾸었습니다.
- 최종 회귀의 복제본 단계에서 임시 DB 이름이 허용 접두어(`smb_os_t_`)에 맞지 않아 복제가 실패했습니다. 그런데도 Odoo가 없는 DB를 새로 만들어 모듈을 설치했고, 시험이 0개로 집계되어 게이트가 FAIL로 표시했습니다. 만들어진 DB와 파일 저장소를 지우고 올바른 이름으로 다시 실행했습니다. 회귀 절차가 '시험 0개'를 실패로 보는 이 판정이 필요하다는 것을 다시 확인했습니다.
- 실제 확인 스크립트의 표 개수 조회는 SQL 매개변수를 목록 한 겹 더 감싸 잘못 넘겼습니다. 실행 전 점검에서 고쳤습니다. 컴파일 거절이 예외가 아니라 `valid=False`인 보고서로 돌아오는 점은 기존 시험에서 확인해 확인 스크립트에 반영했습니다.

**이 단계에서 만들지 않은 것 (남은 일)**
- 재고 보충은 `own` 방식이어서 공통 작업기가 아니라 기존 작업기와 실행 모델로 돕니다. 레지스트리에서 도구를 읽는 컴파일만 공통입니다. 게이트의 '같은 실행기' 항목은 이 결정에 따라 '판매·정산은 공통 컴파일 진입점과 공통 실행기, 재고 보충은 같은 컴파일 진입점'으로 바꾸어 확인했습니다.
- 팩 자산은 게시할 수 없습니다(`pack_publication_not_open`). 기존 게시 규칙은 같은 해시로 검증된 실제 모델 실행을 요구하고, 팩의 실제 모델 시험은 5단계에서 합니다. 이 단계의 실행은 모두 고정 모델 대역입니다.
- 판매·정산 팩은 Odoo의 `sale`, `account`, `point_of_sale` 문서가 아니라 합성 POS의 대조 결과를 읽습니다. Odoo 문서를 읽는 도구와 그에 맞는 읽기 권한은 아직 없습니다.
- 모든 플랜이 두 팩을 켭니다(`plans.json`에서 Starter가 나열하고 이후 플랜이 누적). 플랜별 배치는 임시이며 4.2절의 한도와 함께 사용자가 정합니다.
- 4단계 이전에 만든 테넌트의 DB에는 `agentic_smb.tool_packs` 설정이 없어 '제한 없는 로컬 모드'로 동작합니다. 같은 플랜으로 `change-plan`을 한 번 실행하면 목록이 기록됩니다. 이를 자동으로 하는 절차는 만들지 않았습니다.
- 템플릿은 다시 만들지 않고 제자리에서 갱신했습니다. 팩 구조의 변경에는 화면 자원(JS, CSS) 변경이 없으므로 에셋은 다시 만들지 않았습니다. 새로 빌드한 템플릿에서 같은 시험을 하지는 않았습니다.
- Docker(Linux) 회귀는 다시 실행하지 않았습니다. Windows에서 두 DB의 전체 회귀만 확인했습니다.
- 제어면의 팩 카탈로그(`saas/config/tool_packs.json`)와 Odoo 선언은 사람이 두 곳에 적고, 시험이 대조합니다. 한쪽만 고치면 시험이 실패하므로 어긋남은 병합 전에 잡히지만, 하나의 원본에서 만들지는 않았습니다.

### 5단계: live 모드와 승인 단계

**목표**: 외부 효과가 있는 도구를 초안, 승인, 전송 순서로 실행하고, 승인 없이는 전송되지 않게 합니다.
**상태**: 완료 (2026-11-09), 다만 이 단계의 GREEN 항목 하나(재고 보충 팩의 실제 모델 실행)는 하지 않았습니다. 아래 '이 단계에서 만들지 않은 것'에 이유를 적었습니다.

**5단계 시작 때 정한 사항 (코드를 읽고 정함)**
- 이미 있는 것과 없는 것: 지출 흐름(`smb.goal`의 `_prepare`, `_authorize`, `_ticket`, `_unknown`, `_receive`)은 위임(`smb.delegation`), 예산 예약, 전송 인가 번호(`dispatch_ref`), 결과 불명 처리, 서명된 영수증을 이미 갖고 있습니다([control_goal.py](../../custom_addons/agentic_smb/models/control_goal.py)). 그러나 이 흐름은 합성 지출 하나(`synthetic.spend`)에 묶여 있고 점주가 효과마다 확인하는 단계가 없습니다. 위임은 미리 맡긴 범위이고 승인은 효과 하나에 대한 확인이므로 서로 다른 것이며, 전송에는 둘이 모두 필요합니다.
- 새 효과 요청 모델 `smb.pack.effect` 하나가 승인부터 전송 결과까지의 상태를 가집니다. 지출 흐름의 모델을 확장하지 않고 팩 실행 쪽에 따로 둡니다. 지출 흐름은 목표, 임대, 배포 스냅샷에 묶여 있어 팩 실행에는 맞지 않고, 이를 고치면 기존 회귀 시험 502개의 대상이 흔들리기 때문입니다. 위임·예산 모델(`smb.delegation`, `smb.budget.account`)은 그대로 공유합니다.
- 외부 효과 도구는 `generic` 팩의 '보내기 도구'(`effect: external`)로만 선언할 수 있습니다. 보내기 도구는 같은 팩의 초안 도구 하나를 가리키며(`sends`) 팩당 하나입니다. 보내기 도구는 컴파일된 흐름에 들어가지 않으므로 Agent는 이 도구를 부를 수 없고, 승인과 전송은 Agent 밖의 서버 계층이 맡습니다. 4단계에서 선언 자체를 거절하던 규칙은 이 경우에만 풀립니다.
- 상태는 `pending`(승인 대기), `approved`, `declined`, `withdrawn`, `expired`, `dispatched`(전송 인가), `unknown`(결과 불명), `confirmed`, `rejected`(공급자가 실행하지 않았다고 확정)입니다. 전이는 순수 Python 표(`pack_effect_states.py`) 한 곳에만 있고 모델과 시험이 같은 표를 씁니다.
- 승인한 사람은 매장의 manager 역할이어야 하고, 승인할 때 위임을 지정합니다. 위임은 도구, 상대(counterparty), 금액 한도, 유효 기간, 철회 여부, 위임한 사람의 현재 권한으로 판단하며, 이 판단은 승인할 때와 전송을 인가하는 순간 두 번 합니다. 금액 한도와 예산은 최소 단위 정수로 다룹니다.
- 전송은 별도 역할(executor)의 프로세스만 인가받을 수 있습니다. 인가는 서버에서 효과 요청, 위임, 예산 행을 잠근 뒤 승인 상태, 만료, 초안 해시, 팩 활성, live 설정, 위임, 예산을 다시 확인하고, 전송 인가 번호와 토큰을 한 번만 발급합니다. 같은 승인으로 두 번째 인가를 요청하면 같은 번호를 돌려주되 새로 보내도 된다는 표시(`send_allowed`)는 처음 한 번만 켭니다. 공급자도 효과 요청 번호를 멱등 키로 씁니다.
- 응답이 끊기거나 결과를 알 수 없으면 새로 보내지 않습니다. 실행기는 `unknown`을 기록하고 공급자의 조회 경로로 먼저 찾습니다. 찾으면 그 영수증으로 확정하고, 찾지 못했을 때만 같은 요청(같은 멱등 키와 같은 본문)을 다시 보냅니다. 지출 흐름의 `i2_worker`가 쓰는 순서와 같습니다.
- live 모드는 DB 설정 `agentic_smb.live_effects`가 `1`일 때만 켜집니다(기본값 꺼짐). 꺼져 있으면 효과 요청이 만들어지지 않고 전송 인가도 거절됩니다. 이 설정을 플랜별로 켜는 일은 4.2절의 '실행 모드'와 함께 사용자가 정할 사항이어서 제어면은 바꾸지 않았습니다.
- `mock_toss_place.py`는 POS 매출을 읽어 오는 쪽의 시험 서버여서 전송을 받을 수 없습니다. 그래서 전송을 받는 시험용 공급자 `mock_outbox.py`(HTTP, 멱등 키, 조회 경로, 결함 시나리오)를 새로 만듭니다. 실제 외부 공급자는 연결하지 않습니다.
- 판매·정산 팩에 보내기 도구 `send_settlement_note`를 더합니다. 초안인 정산 대조 메모를 정해진 상대(`settlement-mailbox`)에게 보내는 효과이며 금액은 0입니다. 금액이 있는 효과의 예산 확인은 시험용 팩으로 시험합니다.
- 재고 보충 팩은 자체 실행 방식이어서 이 승인·전송 계층을 쓰지 않습니다. 실제 모델 시험은 기존 실행기로 하고 trace와 Odoo 문서를 대조하지만, 승인 기록과의 대조는 할 수 없습니다. 게이트의 이 부분은 판매·정산 팩에서만 확인하고 남은 한계로 기록합니다.

#### RED
- [x] 승인 기록이 없으면 외부 전송이 0건입니다.
- [x] 승인과 위임 철회가 동시에 일어나면 철회가 앞설 때 전송이 거절됩니다(실제 동시 트랜잭션 2개).
- [x] 같은 승인으로 두 번 전송하지 않습니다(멱등 키).
- [x] 전송 응답이 끊기면 새로 보내지 않고 기존 요청 상태를 먼저 조회합니다.
- [x] 실행 직전에 예산과 위임을 다시 확인합니다.
- [x] 선언: 보내기 도구는 `generic` 팩에만, 팩당 하나, 같은 팩의 초안 도구를 가리킬 때만 선언됩니다. 컴파일러는 보내기 도구를 흐름에 넣는 정의를 거절합니다.
- [x] 승인 상태 전이 표에 없는 전이는 거절되고, 끝난 상태에서는 어떤 전이도 일어나지 않습니다.
- 예상: 모두 실패합니다.

#### GREEN
- [x] 보내기 도구 선언, 순수 상태 전이 표, `smb.pack.effect`와 영수증 모델, 승인·인가·영수증 서버 경로를 구현합니다.
- [x] 시험용 공급자 `mock_outbox.py`와 전송 실행기 `pack_executor.py`를 구현합니다.
- [x] 판매·정산 팩의 보내기 도구와 처리 함수를 구현합니다.
- [x] 판매·정산 팩 시나리오 1개를 실제 모델로 실행해 승인하고 전송한 뒤, 수신 trace, Odoo 문서, 승인 기록, 공급자가 받은 메시지를 대조합니다.
- [ ] 재고 보충 팩 시나리오 1개를 실제 모델로 실행해 수신 trace와 Odoo 문서를 대조합니다. **하지 않았습니다.** 이 단계에서 재고 보충 팩의 코드는 바꾸지 않았고, 기존 실제 모델 확인 도구가 개발 DB(`smb_os_dev`)와 `http://127.0.0.1:8069`에 묶여 있어 개발 DB를 건드리는 승인이 필요하기 때문입니다.

#### REFACTOR
- [x] 승인 상태 전이를 한 곳으로 모읍니다. 위임 범위 판단을 `smb.delegation`의 한 함수(`_usable_for`)로 모아 지출 흐름과 효과 요청이 함께 씁니다.

#### 품질 게이트
- [x] 승인 없는 외부 효과 0건, 중복 전송 0건입니다. Odoo 시험과 실제 모델 확인 모두에서 확인했습니다.
- [x] 실제 모델 실행 기록이 trace, 정상 문서, 승인 기록과 일치합니다(판매·정산 팩).
- [x] 이전 단계의 전체 회귀(Odoo, Python)가 통과합니다. Odoo는 위 표의 두 DB에서 654개, Python은 `dev/smb_os` 366개와 `saas/` 490개입니다. Docker(Linux) 회귀는 이 단계에서 다시 실행하지 않았습니다.
- [x] 실제 외부 공급자 연동은 이 단계의 범위가 아니며, 완료로 표시하지 않았습니다. 공급자 쪽은 시험용 서버(`mock_outbox.py`)뿐입니다.

**결과 (2026-11-09)**

| 구분 | 내용 |
|---|---|
| Odoo 시험 (Windows) | `smb_os_test`에서 654개(299초), 237개 모듈 템플릿 복제본(`smb_os_t_p5full1`)에서 654개(556초). 둘 다 실패 0건, 오류 0건이며 `Invalid tag`가 0건, HTTP 재시도가 0건입니다. 4단계까지의 595개에 신규 59개가 더해졌습니다. 복제본은 `smb_os_tpl_full`을 복제한 뒤 회귀 절차가 `-u`로 갱신한 것이며, 템플릿 자체는 갱신하지 않았습니다. |
| 새 Odoo 시험 | `test_pack_effects.py` 59개: 선언, 위임·예산 발급, 제안, 승인, 인가, 결과 처리, 실제 동시 트랜잭션 4개, HTTP 경로 |
| 독립 Python 시험 (`dev/smb_os`) | 366개 통과(4단계의 311개에 새 시험 55개: 상태 전이 표, 보내기 도구 선언, 시험용 공급자, 전송 실행기, 작업기 도구) |
| 자동 시험 (`saas/`) | 490개 통과, 1개 건너뜀. 제어면 코드는 이 단계에서 바꾸지 않았습니다. |
| 정적 검사 | `ruff`(F, E9)가 새로 만들거나 바꾼 파일에서 오류 0건입니다. 남은 4건은 바꾸지 않은 기존 시험 파일 2개(`test_inventory_expression.py`, `test_monitor_worker.py`)의 안 쓰는 import입니다. Odoo 셸 스크립트의 F821과 `__init__.py`의 F401은 이전 단계와 같은 이유로 제외했습니다. |
| 실제 모델 확인 (`phase5/e2e_live_effects.py`) | 확인 27개 모두 통과(최종 실행). 결과는 `phase5/result-e2e-live-effects.json`. |

실제 모델 확인에서 본 것은 다음과 같습니다. 이 확인은 `smb_os_test`의 복제본을 만들고, 그 DB를 Odoo 서버 1개로 열어 점주(manager), 작업자, 실행기(executor) 계정과 매장, 합성 POS 연결 2개, 컴파일된 판매·정산 정의를 만든 뒤 진행합니다. 전송을 받는 쪽은 같은 프로세스 안의 시험용 공급자 `mock_outbox.py`이고 외부 서비스는 호출하지 않습니다. 실행 A는 실제 모델, 실행 B는 고정 모델 대역으로 돕니다. 실제 모델은 `.local/smb-os/i3/model.env`의 키로 직접 호출했으며, 3단계의 모델 게이트웨이를 거치지 않았습니다.
- 실행 A: 실제 모델이 읽기 결과 2개를 읽고 정산 메모 1건을 썼으며 실행은 `verified`로 끝났습니다. 모델 호출은 1건(입력 782, 출력 135 토큰, 146 micro-USD)입니다. 서버는 승인 대기 효과 요청 1건을 열었고 이 시점의 전송은 0건입니다. 작업기가 디스크에 쓴 trace 이벤트는 모두 Odoo가 확인했고, Odoo의 모델 이벤트와 토큰 수는 수신 trace와 같습니다. 효과 요청의 내용은 모델이 쓴 메모와 실행의 연결을 담고 있고, 요청의 해시는 내용의 해시와 같습니다.
- 승인 전: 실행기는 인가를 거절당했고 공급자는 한 번도 호출되지 않았습니다. 인가할 대상이 없는 실행기를 돌려도 아무것도 보내지 않았습니다.
- 승인: 점주가 위임을 지정해 승인했고, 승인 기록에 점주, 위임, 예산이 남았습니다. 승인만으로는 전송이 0건입니다.
- 전송: 실행기가 인가를 한 번 받아 보냈습니다. 공급자는 메시지를 저장한 뒤 일부러 응답을 끊었습니다. 실행기는 새로 보내지 않고 `unknown`을 기록한 다음 멱등 키로 조회해 저장된 메시지를 찾았고, 서명된 영수증을 보고해 효과가 `confirmed`가 되었습니다. 공급자가 받은 전송 요청은 1건, 저장한 메시지는 1건입니다.
- 대조: 영수증은 비밀값으로 서명이 검증되고 이 효과, 이 인가, 이 내용을 가리키며 위반 표시가 없습니다. 공급자가 저장한 메시지는 승인된 내용(상대, 금액, 본문)과 같고, 본문은 실제 모델이 쓴 메모입니다. 효과의 사건은 제안, 승인, 인가 1회, 결과 불명, 확정 순서입니다. 끝난 뒤 실행기를 다시 돌려도 아무것도 보내지 않았습니다.
- 실행 B: 고정 모델 대역으로 `verified`가 되었고 승인 대기 요청이 1건 열렸습니다. 승인 전 실행기는 거절당했고, 점주가 거절한 뒤에도 다시 거절당했습니다. 이 요청에 대해 공급자가 받은 것은 0건입니다.
- 마지막 상태: 효과 요청 2건(확정 1건, 거절 1건)이고, 승인되지 않았거나 보내지 않은 채 남은 것이 없습니다. 공급자가 받은 메시지는 승인된 1건뿐입니다. 승인 없는 외부 효과 0건, 중복 전송 0건입니다. 주문, 전표, 재고 이동, 결제, 메일은 만들어지지 않았고, 늘어난 `smb_` 표는 `smb_control_event` 91행, `smb_control_request` 74행, `smb_pack_call` 2행, `smb_tool_draft` 2행, `smb_pack_effect` 2행, `smb_pack_effect_receipt` 1행, `smb_delegation` 1행, `smb_budget_account` 1행입니다.

소요 시간(초): 복제 5.9, 셸 설정 3.9, Odoo 서버 시작 3.1, 실행 A(실제 모델) 7.9.

**구현과 확인 중 찾아낸 문제와 처리**
- 실제 동시 트랜잭션 시험의 스레드가 DB 활동 없이 멈췄습니다. 스레드 호출 목록을 덤프하니 `Registry.__new__`와 `Transaction.reset()`(커밋과 롤백 시)이 `Registry._lock`을 기다리고 있었습니다. Odoo 시험 실행기가 이 잠금을 시험 스레드에서 실행 내내 쥐고 있기 때문입니다. 커서와 환경은 시험 스레드에서 만들고, 동시성 시험 4개만 시험 동안 잠금을 풀었다가 같은 깊이로 되돌리는 데코레이터(`registry_lock_released`)를 씁니다.
- 동시성 시험을 단독으로 실행하면 `cannot call Registry.new during testing`이 발생했습니다. 새 프로세스의 `registry_sequence`가 DB의 값과 달랐기 때문이며, 1단계에서 `test_monitor_concurrency`에 대해 적은 증상과 같은 뿌리입니다. 시험 데이터를 만드는 함수가 시작할 때 DB의 값으로 맞춥니다.
- 정리 단계에서 `RestrictViolation`이 났습니다. `smb_pack_run.draft_id`와 `smb_tool_draft.run_id`가 서로를 가리키므로 `draft_id`를 먼저 NULL로 바꿔야 합니다. 실패한 정리가 `smb_os_test`에 매장 4개, 사용자 8명, 효과 5건과 설정 3개(`live_effects=1`, `i2_receipt_secret`, `tool_packs`)를 남겼고, 이 설정이 다음 시험과 실제 확인을 오염시켰습니다. `odoo-bin shell` 스크립트로 지우고 확인했습니다. 지금은 시험이 시작 전의 설정을 기억해 두고, 가장 먼저 등록한 정리 함수가 가장 나중에 설정을 되돌리거나(없던 설정은 삭제) 행 삭제가 실패해도 실행됩니다.
- 실제 모델 확인의 두 번째 실행에서 확인 1개가 실패했습니다. 복제본에 앞선 실패한 시험이 남긴 '승인됨' 효과 5건이 들어 있었기 때문입니다. DB를 정리했고, 최종 확인은 이 확인이 만든 매장의 효과만 보도록 한정했습니다.
- `psycopg`는 매개변수를 넘기는 SQL 안의 리터럴 `%`를 거절합니다. LIKE 패턴을 매개변수로 넘기도록 고쳤습니다. 또한 Odoo 서버 로그 파일 핸들을 닫지 않아 Windows에서 작업 폴더 삭제가 실패했으므로, 핸들을 모아 두었다가 마지막에 닫습니다.
- `ruff`가 `control_goal.py`에서 위임 판단을 옮긴 뒤 쓰이지 않는 `AccessError` import를 찾았고 지웠습니다.

**이 단계에서 만들지 않은 것 (남은 일)**
- 재고 보충 팩은 자체 실행 방식이어서 승인·전송 계층 밖에 있습니다. 재고 보충의 실제 모델 재실행은 하지 않았고, 4단계까지의 실제 모델 확인 기록이 그대로 남아 있습니다. 재고 보충 팩에는 외부 효과를 선언할 수 없고, 승인 기록과의 대조도 할 수 없습니다.
- 실제 외부 공급자는 연결하지 않았습니다. 시험용 공급자의 멱등 키와 조회 경로는 이 계획이 정한 계약이며, 실제 공급자가 같은 계약을 지원하는지는 확인하지 못했습니다. 지원하지 않는 공급자에는 이 실행기를 그대로 쓸 수 없습니다.
- live 설정(`agentic_smb.live_effects`)은 DB마다 사람이 쓰는 값입니다. 제어면은 이 값을 읽거나 쓰지 않으며, 플랜별로 켜는 일은 4.2절의 '실행 모드'와 함께 사용자가 정할 사항입니다.
- 점주가 효과를 승인하는 화면은 만들지 않았고 서버 경로만 있습니다. (2026-11-09: 별도 계획 [PLAN_owner-approval-screen.md](PLAN_owner-approval-screen.md)에서 만들었습니다.)
- 판매·정산 팩의 보내기 도구는 금액이 0입니다. 금액이 있는 효과의 예산 예약과 한도 확인은 처리 함수를 바꿔 끼운 시험으로 확인했습니다.
- 효과 요청의 만료(24시간)는 정해진 시각에 도는 작업이 아니라 다음 승인이나 인가 호출 때 처리됩니다. 호출이 없으면 `pending` 상태로 남아 있다가 다음 접근에서 `expired`가 됩니다. (2026-11-09: 같은 별도 계획에서 15분마다 도는 예약 작업을 만들었습니다.)
- 실제 모델 호출은 로컬 키 파일 경로로 했고 3단계의 게이트웨이를 거치지 않았습니다. 게이트웨이와 실제 공급자의 단가 조합은 확인하지 못했습니다.
- 템플릿 DB(`smb_os_tpl_starter`, `growth`, `full`)는 5단계 코드로 갱신하지 않았습니다. 새 테넌트에 효과 표가 생기게 하려면 템플릿을 `-u agentic_smb`로 갱신해야 합니다.
- Docker(Linux) 회귀는 다시 실행하지 않았습니다.

### 6단계: 운영 준비

**목표**: 백업과 복원, 업그레이드, 모니터링, 사용량 내보내기를 갖춥니다.
**상태**: 완료 (2026-11-09)

**6단계 시작 때 정한 사항 (코드와 환경을 확인하고 정함)**
- 현재 백업은 `cluster_snapshot` 하나입니다. 같은 PostgreSQL 클러스터 안의 복제이므로 클러스터가 없어지면 함께 없어지고, 원본의 접속을 모두 끊어야 해서 정지된 테넌트에만 만들 수 있습니다([cluster_snapshot_backup.py](../../saas/infrastructure/cluster_snapshot_backup.py)). 도메인의 `BackupRecord.kind` 주석이 `pg_dump` 종류를 이 단계에 남겨 두었습니다.
- 복원 시험 환경: 이 컴퓨터의 `PATH`와 내장 PostgreSQL(`@embedded-postgres`, 서버 18.4)에는 `pg_dump`, `pg_restore`가 없습니다. 다른 폴더(`Desktop/AI Cost Dashboard/.data/pg18-client`)에 `pg_dump` 18.0과 EDB 바이너리 압축 파일이 이미 있어서, 압축 파일에서 `pg_restore.exe`를 꺼내 두 도구와 필요한 DLL을 `.local/smb-os/pg-client/`(Git 제외 폴더)에 두었습니다. 다운로드는 하지 않았습니다. 작은 DB(`smb_os_runtime_dev`)로 덤프와 복원을 왕복해 서버 18.4와 클라이언트 18.0이 함께 동작하고 표 수가 같음을 확인했습니다. 복원 시험은 같은 로컬 클러스터의 새 DB(`smb_os_bk_` 접두어)에 복원하고 Odoo 서버를 띄워 읽는 방식으로 합니다. 다른 호스트나 새 클러스터로 복원하는 것은 이 환경에서 확인할 수 없고 남은 일로 기록합니다.
- 새 백업 종류 `pg_dump`: 덤프(`pg_dump -Fc`), 파일 저장소 압축 파일, 그리고 `manifest.json`(종류, 테넌트, 원본 DB, 시각, 두 파일의 SHA-256, 도구 버전, 자료 지문)을 한 폴더에 둡니다. 위치는 `.local/smb-os/backups/tenants/<테넌트>/<시각>/`입니다. `pg_dump`는 접속을 끊지 않고 일관된 시점의 DB를 읽으므로 활성 테넌트에도 만들 수 있습니다. 파일 저장소는 DB와 정확히 같은 시점이 아닙니다(한계로 기록).
- 복원은 항상 새 DB로 합니다. 순서는 무결성 확인(SHA-256), `pg_restore`, 파일 저장소 풀기, 자료 지문 비교입니다. 지문이 다르면 만든 DB와 파일을 지우고 오류로 끝내므로 복원은 '검증된 DB가 생기거나 아무것도 남지 않거나' 둘 중 하나입니다. 이미 있는 DB는 덮어쓰지 않습니다. 테넌트 본래 이름으로 복원하는 것은 그 DB가 없을 때만 허용합니다. 복원 시험 결과는 새 표 `restore_checks`에 남겨 모니터링이 읽습니다.
- 자료 지문: 표마다 정확한 행 수, 선택한 표(`smb_%`, `res_users`, `res_partner`, `ir_config_parameter`, `ir_module_module`)의 내용 체크섬, 설치된 모듈 집합, 파일 수와 바이트입니다. 복원은 모두 일치해야 합니다. 업그레이드는 모듈과 뷰처럼 업그레이드가 바꾸는 표가 있으므로, 자료 표(`smb_%`, 연락처, 사용자, 회사, 판매·회계·재고·구매·POS 표)의 행 수가 줄지 않았는지만 봅니다. 줄면 자료 손실로 보고 되돌립니다.
- 보존: 정책 값은 임시이며 사용자가 정합니다. 기본은 테넌트마다 최근 7개, 14일 이내 백업은 모두 유지, 삭제된 테넌트의 백업은 삭제 30일 뒤에 파기입니다. 가장 최근 백업과, 정지 중인 테넌트의 정지 이후 백업은 어떤 경우에도 지우지 않습니다. 같은 규칙을 `cluster_snapshot`에도 적용하며, 파기는 덤프 폴더 삭제 또는 스냅샷 DB 삭제입니다. 일정은 `scheduled-backups` 명령이 맡고 운영체제 스케줄러가 부릅니다. 이 컴퓨터의 스케줄러에는 등록하지 않았습니다.
- 업그레이드의 범위는 우리 모듈(`agentic_smb`, `agentic_smb_replenishment`)의 `-u`입니다. Odoo 주 버전 업그레이드는 이 단계에 넣지 않고 위험 평가의 고정 비용 항목으로 남깁니다. 순서는 템플릿이 먼저입니다. 템플릿은 이름 접두어 보호 때문에 지우고 복원할 수 없으므로 먼저 복제본에서 갱신해 보고, 통과하면 제자리에서 갱신합니다. 그다음 테넌트를 하나씩 정지, 덤프, 갱신, 지문 비교, 재개 순서로 처리하고, 실패하면 덤프로 복원해 정지 상태로 둡니다.
- '셀'은 한 Odoo 프로세스 풀과 PostgreSQL 클러스터가 맡는 테넌트 집합입니다. 지금은 셀이 하나이므로 레지스트리 전체이며, `--tenants`로 일부만 고를 수 있습니다. 실패가 한도(기본 1건, `--max-failures N`으로 바꿉니다)에 닿으면 남은 테넌트는 건드리지 않고 중단합니다. 처음 계획에 있던 `--continue-after-failure` 플래그는 만들지 않았고, 한도를 2 이상으로 주는 것으로 대신합니다. 어느 경우든 한 테넌트의 실패가 다른 테넌트의 DB를 바꾸지 않습니다.
- 리허설은 테넌트의 최신 덤프(없으면 새로 만든 덤프)를 스크래치 DB에 복원하고 그 복사본에 갱신을 적용해 지문을 비교한 뒤 지웁니다. 실제 테넌트는 정지하거나 바꾸지 않으므로 운영 중에도 할 수 있고, 덤프가 실제로 복원된다는 것도 함께 보입니다.
- 모니터링은 `monitor` 명령이 경보 목록을 JSON과 Prometheus 텍스트로 내는 데까지 만듭니다. 이 컴퓨터에는 연결할 모니터링 서비스가 없어서 외부 서비스에는 연결하지 않았습니다. 경보는 실패한 테넌트, 오래 멈춘 프로비저닝, DB가 없는 테넌트, 만료된 작업기 임대(실행기 지연), 모델 예산 80% 도달과 소진, 오래된 백업, 오래된 복원 시험, 응답하지 않는 게이트웨이입니다. 임계값은 임시이며 사용자가 정합니다. Odoo 쪽 대기 실행의 나이는 테넌트 DB를 직접 읽어야 해서 이 단계에서 만들지 않습니다.
- 사용량 내보내기는 모델 호출 원장에서 테넌트별로 호출 수, 정산 금액, 보류 금액, 거절 수, 월 한도를 CSV나 JSON으로 냅니다. 삭제된 테넌트의 기록도 포함합니다. 월 실행 횟수처럼 테넌트 DB 안에 있는 사용량은 내보내지 않습니다(4.2절의 한도가 정해지면 정합니다).
- 이 단계는 `saas/`와 `dev/`, `docs/`만 바꾸고 Odoo 모듈 코드는 바꾸지 않습니다. 따라서 품질 게이트의 전체 회귀는 '코드가 바뀌지 않은 모듈이 계속 통과한다'를 다시 확인하는 것입니다.

#### RED
- [x] 도메인: 지문 비교(복원은 일치, 업그레이드는 자료 표 감소 없음), 보존 규칙, 롤아웃 순서와 중단 규칙, 경보 규칙이 순수 함수로 시험됩니다.
- [x] 백업에서 복원한 테넌트 DB로 읽기 검증이 통과합니다(실제 PostgreSQL의 덤프와 복원, 이어서 실제 Odoo 서버로 읽기). 변조된 덤프, 이미 있는 DB, 실패한 복원은 거절되거나 흔적을 남기지 않습니다.
- [x] 셀 단위 업그레이드 리허설에서 한 테넌트가 실패해도 다른 테넌트가 영향을 받지 않습니다. 실패한 테넌트는 덤프에서 복원되어 지문이 업그레이드 전과 같고, 템플릿 갱신이 실패하면 테넌트는 하나도 바뀌지 않습니다.
- [x] 테넌트별 사용량이 기록과 일치하게 내보내집니다. 합계가 원장 기록의 합계와 같고, 호출이 없는 테넌트와 삭제된 테넌트가 빠지지 않습니다.
- [x] 모니터링 경보가 각 조건에서 한 번씩 나오고 정상일 때는 나오지 않습니다.
- 예상: 모두 실패합니다.

#### GREEN
- [x] 백업 일정(`scheduled-backups`), 보관 기간(`prune-backups`), 복원 명령(`restore`)과 `pg_dump` 백업 종류를 구현합니다.
- [x] 템플릿 재생성과 테넌트 업그레이드 순서(`upgrade-cell`, 리허설 포함)를 구현합니다.
- [x] 셀 상태, 실행기 지연, 모델 예산 소진 알림을 모니터링(`monitor`)에 연결하고, 사용량 내보내기(`export-usage`)를 구현합니다.
- [x] 실제 Odoo로 테넌트 3개를 만들어 백업, 복원 읽기, 리허설, 실패를 넣은 업그레이드, 사용량 내보내기, 경보를 한 번에 확인합니다(`phase6/e2e_operations.py`).

#### REFACTOR
- [x] 운영 절차 문서를 정리하고 복구 목표 시간을 측정값으로 적습니다. ([operations-runbook.md](../implementation/saas-agent-platform/operations-runbook.md), 9절에 측정값. 복구 목표 시간의 목표값은 정하지 않았습니다.)

#### 품질 게이트
- [x] 복원 시험 통과 기록이 있습니다. 실제 복원 3회(수동 1회, 일정 검증 2회)가 모두 `restore_checks`에 통과로 남았고, 복구 훈련의 복원도 통과했습니다.
- [x] 업그레이드 리허설에서 데이터 손실이 0건입니다. 리허설은 실제 테넌트와 템플릿을 바꾸지 않았고, 실제 롤아웃에서 연락처 2건을 잃은 테넌트는 덤프로 돌아가 업그레이드 전 덤프와 정확히 같았으며, 나머지 2개는 잃은 행이 없었습니다.
- [x] 이전 단계의 전체 회귀(Odoo, Python, Docker)가 통과합니다. Odoo는 `smb_os_test`에서 654개, Docker(Linux)는 654개, Python은 `dev/smb_os` 366개와 `saas/` 710개입니다. Docker 회귀는 처음에 시험 이미지가 없어 실행하지 못했다가, 사용자가 내려받기를 승인한 뒤 이미지를 새로 만들어 실행했습니다(아래 '결과').

**결과 (2026-11-09)**

| 구분 | 내용 |
|---|---|
| Odoo 시험 (Windows) | `smb_os_test`에서 654개(289초), 실패 0건, 오류 0건, `Invalid tag` 0건, HTTP 재시도 0건. 이 단계는 Odoo 모듈 코드를 바꾸지 않았고, 애드온 파일의 마지막 수정(09:53)이 5단계의 마지막 전체 회귀(10:00, 10:10)보다 앞섭니다. 237개 모듈 템플릿 복제본에서는 다시 실행하지 않았습니다. |
| Odoo 시험 (Linux Docker) | 654개, 실패 0건, 오류 0건, 게이트 통과(`agentic_smb`, `agentic_smb_replenishment`, 소스가 실행 중 바뀌지 않음을 해시로 확인). 시험용 이미지 `agentic-smb-i5-odoo:local`과 기반 이미지가 이 컴퓨터에 남아 있지 않아, 사용자 승인 뒤 `docker compose build test`로 새로 만들었습니다(Python 3.12.16, 해시로 고정한 패키지 목록). 시험은 Docker 구성이 만드는 새 DB에서 돌았고, 플랜 3개 템플릿 구성에서는 실행하지 않았습니다. |
| 독립 Python 시험 (`dev/smb_os`) | 366개 통과. 이 단계에서 바꾸지 않았습니다. |
| 자동 시험 (`saas/`) | 710개 통과, 1개 건너뜀(단위 564개, 통합 146개). 5단계의 490개에 220개가 더해졌습니다. 통합 시험 32개는 실제 PostgreSQL에서 덤프, 복원, 지문, 파일 저장소를 확인합니다. |
| 시험 범위 | 도메인, 응용 계층, 명령행, 조합 루트의 문장 범위가 99%입니다(2,420문장 중 14문장 미실행). 이 단계의 코드에서 실행되지 않은 것은 3문장(지원하지 않는 백업 종류를 거절하는 두 곳과 한쪽에만 있는 체크섬 표를 보고하는 한 곳)이고, 나머지는 이전 단계의 `build-template`, `plan-closure`와 조합 루트의 템플릿 빌더입니다. |
| 정적 검사 | `ruff`(F, E9)가 `saas/`와 `phase6/e2e_operations.py`에서 오류 0건입니다. Odoo 셸 스크립트의 F821은 이전 단계와 같은 이유로 제외했습니다. |
| 실제 운영 확인 (`phase6/e2e_operations.py`) | 확인 55개 모두 통과(최종 실행). 결과는 `phase6/result-e2e-operations.json`. 끝난 뒤 이 실행이 만든 DB, 폴더, 비밀값이 하나도 남지 않았습니다. |

실제 운영 확인은 제어면 DB와 런타임 DB를 새 이름으로 만들고, `smb_os_tpl_starter`에서 테넌트 3개(A, B, C)를 프로비저닝한 뒤 진행합니다. 이 템플릿은 5단계 이전에 만들었으므로 5단계의 표 2개(`smb_pack_effect`, `smb_pack_effect_receipt`)가 없고, 그래서 모듈 갱신이 실제로 바꿀 것이 있습니다. 모델 공급자는 시험용 서버이고, 외부 서비스는 호출하지 않았습니다. 명령행이 하는 일은 실제 명령행을 새 프로세스로 실행해 확인했습니다.
- 백업: 운영 중인 테넌트 A의 `pg_dump` 백업은 3.7초, 폴더 10.0MB이고 `database.dump`, `files.zip`, `manifest.json`이 있습니다. 매니페스트의 표별 행 수와 파일 수는 같은 시점에 PostgreSQL에서 센 값과 같습니다. 테넌트는 백업하는 동안 운영 상태였습니다.
- 복원과 읽기 검증: 새 DB로 복원하는 데 14.5초, 매니페스트와 정확히 일치했습니다. 이어서 Odoo 셸이 복사본을 열어 연락처 수, 파일 저장소에 있는 첨부 파일의 바이트(SHA-256), 설치 모듈 107개, 사용자 수가 원본과 같음을 확인했습니다. 복사본은 확인 뒤 DB와 파일 저장소 모두 지웠습니다.
- 변조: 덤프의 한 바이트를 바꾼 복사본은 DB를 만들기 전에 거절됐습니다.
- 일정 백업: 이미 최근 덤프가 있는 A는 건너뛰고(`fresh`), B와 C는 새로 만들어 임시 DB에 복원해 비교한 뒤 지웠습니다(39.0초). 세 테넌트 모두 복원 시험 통과가 기록되었고 검증용 DB는 남지 않았습니다.
- 사용량: 시험용 공급자를 거친 호출을 A 3건, B 5건, C 0건 보냈고(호출당 20 micro-USD), 내보내기는 장부와 테넌트별 호출 수, 정산 금액, 보류 금액, 거절 수가 모두 같았습니다. 합계도 같고 호출이 없는 C도 포함됐으며, 명령행의 CSV도 같은 값을 냈습니다. 공급자가 받은 호출은 8건으로 장부와 같습니다.
- 경보: 게이트웨이를 끄면 `gateway_unreachable`(심각)이 나오고 명령행 종료 코드가 4, 켜면 0입니다. 만료된 작업기 임대는 `worker_lease_expired`, 예산 80% 이상은 `model_budget_near_limit`, 예산을 다 쓰면 `model_budget_exhausted`(심각)입니다. 다 쓴 상태에서 게이트웨이는 다음 호출을 429로 거절하고 공급자를 부르지 않았으며, 그 거절은 내보내기의 거절 수 1로 잡혔습니다. 정상일 때는 정보 수준의 `no_worker`뿐이었습니다. Prometheus 텍스트에 테넌트 수, 경보 수, 데이터베이스 상태, 복원 시험 결과가 나왔습니다.
- 리허설: 템플릿 복사본 3개(모듈 107, 184, 237개)와 테넌트 복사본 3개에 갱신을 적용해 모두 통과했습니다(171.4초). 실제 테넌트와 템플릿은 데이터, 표, 모듈 버전, 상태가 하나도 바뀌지 않았고, 템플릿에는 5단계 표가 여전히 없습니다. 복사본 DB는 하나도 남지 않았습니다.
- 롤아웃과 롤백: 테넌트 3개를 id 순서로 갱신하되 B의 갱신 직후 연락처 2건이 사라지게 했습니다. 결과는 A 갱신됨(26.2초), B 되돌림(41.4초, `table res_partner lost rows: 19 before, 17 after`), C 갱신됨(27.3초)이고 롤아웃은 중단되지 않았습니다. A와 C는 5단계 표가 생겼고 연락처가 그대로이며 파일이 줄지 않았고 다시 운영 상태입니다. B는 5단계 표가 없는 갱신 전 상태로 돌아갔고, 갱신 전 덤프의 지문과 정확히 같으며, 정지 상태이고, Odoo가 B의 모든 연락처와 저장된 파일을 읽었습니다. 이어서 명령행으로 B만 다시 갱신하자 종료 코드 0으로 갱신되었고(정지 상태 유지), `resume`으로 운영 상태가 되었습니다.
- 보존: 덤프가 3개, 4개, 3개인 상태에서 `--keep-last 1 --keep-days 0`의 `--dry-run`은 7건을 나열하고 지우지 않았습니다. 이어서 실제 실행은 같은 7건을 지웠고, 디스크의 폴더와 레지스트리의 기록이 같으며 테넌트마다 가장 최근 덤프 하나가 남았습니다.
- 복구 훈련: C의 DB를 지우자 모니터가 `tenant_database_missing`(심각)을 냈고 명령행 종료 코드는 4였습니다. `restore --tenant C`가 가장 최근 덤프로 본래 이름의 DB를 되살렸고(28.0초, 프로세스 시작 포함), Odoo가 C의 모든 연락처와 저장된 파일을 읽었으며, 경보가 사라졌습니다. DB 소실부터 읽을 수 있는 테넌트까지 33.1초입니다.
- 비밀값: 게이트웨이 토큰, 관리자 암호, 서비스 키가 명령 출력, 매니페스트, Odoo 셸 로그 어디에도 없었습니다.

**구현과 확인 중 찾아낸 문제와 처리**
- 덤프와 지문을 따로 만들면 일하는 중인 테넌트는 자기 복원 검사에서 떨어집니다. 변경 시험(덤프를 `--snapshot` 없이 만들기)에서 행 수가 73과 403으로 갈렸습니다. 지금은 한 연결이 `pg_export_snapshot`으로 시점을 고정하고, `pg_dump --snapshot`과 지문 계산이 그 시점을 함께 씁니다.
- 파일 저장소는 DB와 같은 시점이 아닙니다. 운영 중인 Odoo가 첨부 파일을 지우는 동안 압축하면 파일이 사라질 수 있으므로, 압축에서 빠진 파일은 건너뛰고 매니페스트에는 실제로 압축한 수를 적습니다.
- 처음 만든 실제 운영 확인은 리허설 뒤 임시 복사본이 남았는지 보는 질의에서 한 번 실패했습니다(앞의 확인 43개는 통과). 확인 스크립트가 매개변수 없이 `%`가 들어 있는 SQL을 `psycopg`에 넘겼기 때문이며(5단계에서 같은 증상을 이미 적었습니다), 제어면 코드의 결함이 아닙니다. 보조 함수가 매개변수가 없으면 아무것도 넘기지 않게 고쳤습니다. 그리고 실패한 실행의 결과 파일에 `all_passed: true`가 적혀 있었으므로, 이제 `completed`가 참일 때만 `all_passed`가 참입니다.
- 명령행 시험용 가짜 제어면이 `--keep-last` 같은 옵션을 무시했습니다. 진짜 조합 루트는 명령마다 설정을 새로 만들지만 가짜는 처음 설정을 계속 썼기 때문에 보존 시험과 임계값 시험이 실패했고, 가짜가 명령마다 설정을 받게 고쳤습니다.
- 실제 운영 확인을 명령행으로 확인하려면 백업 폴더를 바꿀 수 있어야 해서 전역 옵션 `--backup-dir`을 추가했습니다.
- 계획에 적었던 `--continue-after-failure`는 만들지 않고 `--max-failures N`으로 대신했습니다.

**이 단계에서 만들지 않은 것 (남은 일)**
- Docker(Linux) 회귀는 처음 시도에서 실패했습니다. 시험용 이미지가 없었고, 멈춰 있던 컨테이너 `agentic-smb-i5-db-1`이 없어진 네트워크를 가리키고 있었습니다. 컨테이너와 네트워크를 `docker compose down`(볼륨은 유지)으로 지우고, 사용자 승인 뒤 이미지를 새로 만들어 654개 통과를 확인했습니다. 4, 5, 6단계의 코드가 Linux에서 통과한 것은 이 실행이 처음입니다.
- 복원은 테넌트 하나씩입니다. 클러스터 전체를 잃었을 때 여러 테넌트를 되살리는 순서와 시간은 만들거나 재지 않았습니다. 복원은 같은 로컬 클러스터의 새 DB에만 했고, 다른 컴퓨터나 다른 PostgreSQL 버전으로 복원하는 것은 확인하지 못했습니다.
- 백업 폴더는 같은 컴퓨터의 디스크이고 암호화와 원격 복사가 없습니다. 일정 백업은 운영체제 스케줄러에 등록하지 않았습니다.
- 모니터링은 JSON과 Prometheus 텍스트를 내는 데까지입니다. 외부 모니터링 서비스에는 연결하지 않았고, Odoo 안의 대기 실행 나이와 월 실행 횟수는 감시하거나 내보내지 않습니다.
- 업그레이드는 우리 모듈의 `-u`뿐입니다. Odoo 주 버전 업그레이드는 만들지 않았습니다. 템플릿의 제자리 갱신은 실제 템플릿에 실행하지 않았고 복사본에서만 확인했습니다. 현재 `smb_os_tpl_*` 3개에는 5단계 표가 없으며, `upgrade-cell`을 템플릿 포함으로 실행하면 갱신됩니다.
- 실패한 갱신은 연락처 2건을 지우는 장치로 만들었습니다. 모듈 오류나 시간 초과 같은 실제 실패는 단위 시험의 가짜 실행기로만 확인했습니다.
- 보존 기간(7개, 14일, 삭제 후 30일)과 경보 임계값은 임시 기본값이고 정하는 것은 사용자입니다. 4.2절의 플랜별 한도도 여전히 미정입니다.
- 프로비저닝이 중단된 테넌트를 `failed`로 바꾸는 시간 초과 절차는 이 단계에서도 만들지 않았습니다. 모니터가 `provisioning_stuck`을 알릴 뿐입니다.

## 8. 위험 평가

| 위험 | 가능성 | 영향 | 대응 |
|---|---|---|---|
| 한 Odoo 프로세스에서 테넌트가 늘면 메모리가 부족합니다 | 중간 | 높음 | 0단계에서 6개 테넌트까지 측정했습니다(369MB, Windows 스레드 모드). 사용 중 증가와 Linux prefork의 프로세스별 중복은 측정하지 않았으므로 Linux에서 다시 측정한 뒤 셀당 테넌트 수 상한을 둡니다. |
| 237개 모듈 구성에서 기존 회귀가 실패합니다 | 발생함 (해소) | 중간 | 0단계에서 오류 2건(시험 정리 단계)을 확인했고, 1단계에서 정리 코드를 고쳤습니다. 플랜 3개의 복제본에서 시험 502개가 오류 0건으로 통과했습니다. |
| Windows에서 거절 응답을 기대하는 HTTP 시험이 연결 리셋으로 간헐적으로 실패합니다 | 발생함 | 낮음 | 원인은 Odoo가 본문을 읽기 전에 요청을 거절하는 동작과 Windows의 TCP 처리입니다. 시험 기반 클래스가 재시도 8회로 대응하며 재시도는 로그에 남습니다. Linux 동작은 확인하지 않았습니다. 서버에서 본문을 먼저 비우거나 클라이언트가 한 번에 보내는 방식은 구현하지 않았습니다. |
| 컴파일러 버전 변경으로 기존 게시 자산이 무효가 됩니다 | 발생하지 않음 (해소) | 중간 | 4단계에서 컴파일러 버전 이름을 바꾸지 않았습니다. 기존 4개 컴파일러의 정규화 정의와 해시가 변경 전 값과 같은 것을 시험과 실제 계산으로 확인했습니다. |
| 체크포인트 저장소가 테넌트 간 분리되지 않습니다 | 발생함 (해소) | 높음 | 0단계에서 분리가 없음을 확인했고(2절), 3단계에서 테넌트마다 PostgreSQL 로그인 역할과 스키마를 만들어 분리했습니다. 한 테넌트의 역할로 다른 테넌트의 스키마, 제어면 테이블, 공유 스키마를 읽거나 쓰려는 시도가 모두 권한 오류로 끝나는 것을 확인했습니다. PostgreSQL의 카탈로그는 모든 역할이 읽을 수 있으므로 다른 스키마의 이름 목록은 보일 수 있습니다(PostgreSQL의 기본 동작이며 이 저장소에서 확인하지는 않았습니다). 이름만 보이고 내용은 읽지 못합니다. |
| 복제 직후 첫 에셋 요청이 느려 첫 화면이 지연됩니다 | 높음 | 중간 | 템플릿에 에셋을 미리 만듭니다(1단계). 0단계 값은 에셋이 없을 때 20.5~87.9초, 있을 때 0.6~0.8초입니다. |
| 새 회사를 만들거나 삭제할 때 설치된 모듈의 기록이 영향을 줍니다 | 중간 | 중간 | 결제 공급자 사례를 시험으로 고정하고, 플랜별 모듈 조합에서 회사 생성과 삭제 시험을 실행합니다. |
| 모델 비용이 플랜 한도를 넘습니다 | 중간 | 중간 | 3단계에서 게이트웨이가 테넌트별 월 예산을 강제하고 호출마다 기록합니다. 호출 전에 최악의 비용을 예약하므로 동시에 호출해도 예산을 넘지 않는다는 것을 시험과 실제 확인으로 보였습니다. 텍스트가 아닌 입력(이미지, 파일, 음성)과 토큰이 아닌 호출 단위 요금이 붙는 도구는 비용을 바이트 수로 묶을 수 없어 게이트웨이가 거절합니다. 실제 공급자의 단가와 응답 형식은 5단계 전까지 확인하지 못했습니다. |
| Odoo 주 버전 업그레이드 비용이 큽니다 | 높음 | 높음 | 6단계의 업그레이드 파이프라인(`upgrade-cell`)은 우리 모듈의 `-u`만 다룹니다. 주 버전 업그레이드는 만들지 않았고 연 1회 비용을 고정 항목으로 둡니다. 파이프라인의 정지, 덤프, 비교, 복원 순서는 그대로 쓸 수 있을 것으로 보이나 주 버전에서는 확인하지 않았습니다. |
| 도구 팩을 업종마다 만드는 비용이 커서 일반화가 늦어집니다 | 낮아짐 | 중간 | 두 번째 팩(판매·정산)은 선언 파일 1개, 서버 처리 함수 5개(대상 확인 1, 읽기 2, 초안 1, 평가기 1), 제어면 카탈로그 한 줄, 플랜 목록 한 줄로 만들었고 작업기 코드는 더하지 않았습니다. 5단계에서 보내기 도구를 더할 때 필요했던 것은 선언 한 항목(`send_settlement_note`)과 서버 처리 함수 1개(`send_note`)이며, 승인·전송 경로와 전송 실행기(`pack_executor.py`)에는 팩 이름이 없어 바꾸지 않았습니다. 다만 이 비용은 공급자가 시험용 공급자와 같은 계약(멱등 키, 조회 경로)을 지원한다는 가정 위에서의 값입니다. 서버 처리 함수 쪽의 업종 지식은 팩마다 새로 써야 합니다. |
| 실제 외부 공급자가 멱등 키나 조회 경로를 지원하지 않습니다 | 미확인 | 높음 | 5단계의 전송 실행기는 응답이 끊기면 공급자에서 멱등 키로 먼저 조회하고, 못 찾을 때만 같은 요청을 다시 보냅니다. 조회 경로가 없는 공급자에서는 이 절차를 쓸 수 없고 다른 중복 방지 수단이 필요합니다. 실제 공급자를 연결하기 전에 계약을 확인하고, 지원하지 않으면 그 공급자에는 보내기 도구를 선언하지 않습니다. |
| 점주가 승인할 화면이 없어 효과가 `pending`에 쌓입니다 | 낮아짐 | 중간 | 5단계는 서버 경로만 만들었습니다. 이후 별도 계획([PLAN_owner-approval-screen.md](PLAN_owner-approval-screen.md))에서 승인, 거절, 철회, 위임 만들기 화면과 15분마다 도는 만료 작업을 만들고 브라우저로 확인했습니다. 남은 위험: 대기 요청을 알리는 알림이 없어 점주가 메뉴를 열어야 알 수 있습니다. 이미 있는 템플릿 DB와 테넌트 DB에는 `-u agentic_smb`(운영 절차서의 `upgrade-cell`)를 해야 화면과 예약 작업이 생깁니다. |
| live 설정이 DB마다 사람이 쓰는 값입니다 | 확실함 | 중간 | `agentic_smb.live_effects`가 `1`일 때만 효과 요청이 만들어지고 인가됩니다. 제어면이 이 값을 다루지 않으므로 플랜과 어긋난 상태를 감지하지 못합니다. 플랜별 배치와 함께 정해야 합니다. |
| SaaS 제공에 따른 라이선스와 상표 문제가 있습니다 | 미확인 | 높음 | 이 계획에서 다루지 않습니다. 출시 전에 법률 검토가 필요합니다. |
| 템플릿 복제본이 템플릿의 비밀값(`database.secret`, `database.uuid`)을 그대로 가집니다 | 발생함 (해소) | 높음 | 프로비저닝이 테넌트마다 새로 만들고, 실제 Odoo 시험과 전체 생애주기 확인이 템플릿과 다름을 검사합니다. 템플릿을 새로 만들 때마다 이 시험을 다시 실행합니다. |
| 프로비저닝 도중 프로세스가 중단되면 테넌트가 `provisioning`에 머뭅니다 | 낮음 | 중간 | 같은 요청 키로 다시 호출하면 현재 상태만 돌려줍니다. 중단된 테넌트를 `failed`로 바꾸는 시간 초과 절차는 3단계에서도, 6단계에서도 만들지 않았습니다(임대는 작업기의 소유권만 다룹니다). 6단계의 모니터가 `provisioning_stuck` 경고로 알리기만 합니다. 이제 프로비저닝이 런타임 저장소와 게이트웨이 계정도 만들기 때문에, 중단되면 그것들도 남을 수 있습니다. 같은 이름으로 다시 만들면 '이미 있음' 오류로 막히고, 다른 것을 지우지는 않습니다. |
| 게이트웨이가 호출을 거절하면 Odoo의 호출별 예산 기록이 그 호출을 '불명'으로 남깁니다 | 확인됨 | 중간 | 기존 `InferenceBudget`([i3_worker.py:103](../../dev/smb_os/i3_worker.py))은 모델 호출이 어떤 예외로든 끝나면 Odoo에 호출을 '불명'으로 알립니다. 게이트웨이가 예산 초과나 정지로 거절한 호출은 공급자에 가지 않았는데도 같은 취급을 받아, 그 실행은 불명 호출이 해소되기 전까지 새 모델 호출을 하지 못합니다. 해소하려면 Odoo에 '예약 취소' 동작이 필요한데, 3단계는 Odoo 모듈 코드를 바꾸지 않기로 했으므로 5단계 이후로 넘깁니다. |
| 작업이 임대 시간보다 오래 걸려 소유권을 잃습니다 | 낮음 | 중간 | 작업기가 임대 시간의 3분의 1마다 백그라운드에서 갱신합니다. 갱신이 계속 실패해 만료 시각이 지나면 소유권을 잃은 것으로 보고 멈춥니다. 한 번의 갱신 실패는 다음 주기에 다시 시도합니다. |
| 모델 호출 도중 작업기가 죽으면 그 실행을 이어서 끝낼 수 없습니다 | 확인됨 | 중간 | 서버가 정산되지 않은 호출이 있는 실행의 새 예약을 거절합니다(`model_usage_unresolved`). 이중 지출을 막는 의도된 동작이지만, 작업기가 죽은 실행은 `failed`로 끝나고 다시 시작해야 합니다. 예약을 취소하는 동작이 생기면 풀립니다(3단계의 같은 항목). 읽기가 끝난 뒤 예약 전에 죽은 경우는 체크포인트에서 이어집니다(실제 확인). |
| 모델 게이트웨이 프로세스 하나가 모든 테넌트의 공통 장애 지점입니다 | 확인됨 | 중간 | 3.3절의 결정대로 셀마다 따로 두는 것이 원칙이지만, 3단계에서는 프로세스 하나만 만들었고 이중화는 시험하지 않았습니다. 게이트웨이가 멈추면 작업기의 모델 호출이 실패하고(Odoo 쪽에는 불명 호출이 남음), 예약된 호출은 장부에 '보류'로 남아 예산을 차지합니다. |
| 삭제한 테넌트의 고객 자료가 백업에 남습니다 | 줄어듦 | 중간 | 6단계에서 보존 규칙과 `prune-backups`를 만들었습니다. 삭제된 테넌트의 백업은 삭제 30일 뒤에 파기하며(임시 값), 일정에 넣어 주기적으로 실행해야 효과가 있습니다. 일정은 운영체제 스케줄러에 등록하지 않았고, 사용자가 보존 값을 정하기 전에는 실제 고객 자료를 받지 않습니다. |
| 백업이 같은 컴퓨터의 디스크에만 있습니다 | 확실함 | 높음 | 덤프 폴더는 클러스터 밖으로 옮길 수 있는 형식이지만 원격 복사와 암호화는 만들지 않았습니다. 컴퓨터를 잃으면 백업도 잃습니다. 덤프에는 테넌트 자료가 모두 있으므로 폴더 접근 권한이 보호 수준입니다. |
| 4, 5, 6단계의 코드를 Linux에서 확인하지 못했습니다 | 해소 | 중간 | 6단계 끝에 Docker 시험 이미지를 새로 만들어 654개 통과를 확인했습니다(Docker 시험 이미지의 DB 구성). 플랜 3개 구성의 템플릿에서 Linux 회귀는 아직 실행하지 않았습니다. |

## 9. 롤백 전략

### 단계별 롤백

- **0단계**: 운영 코드 변경이 없으므로 측정 결과 파일만 폐기합니다.
- **1단계**: `saas/domain/plan.py` 등 신규 파일을 삭제하고 템플릿 DB를 삭제합니다. 기존 모듈은 바뀌지 않습니다.
- **2단계**: 제어면이 만든 테스트 테넌트와 DB를 삭제합니다. 운영 테넌트가 있다면 삭제 전에 백업을 확인합니다.
- **3단계**: 작업기 설정 파일에서 `assignment` 항목을 빼면 작업기가 이전의 로컬 단일 테넌트 동작(고정 주소, 공유 런타임 DB, 로컬 모델 키 파일)으로 돌아갑니다. 이 경로는 변경하지 않은 기존 독립 Python 검사 207개가 계속 확인합니다. 코드를 되돌리려면 `dev/smb_os`의 작업기 파일 8개(`monitor_worker`, `studio_worker`, `i3_worker`, `i4a_worker`, `i7_worker`, `replenishment_worker`, `portfolio_worker`, `inventory_graph_worker`)의 변경을 되돌리고 `tenant_runtime.py`를 지웁니다. 제어면에서는 `init-control`이 추가한 표 3개(`tenant_leases`, `gateway_accounts`, `model_calls`)와 런타임 DB의 테넌트별 스키마·역할을 지웁니다. 이미 프로비저닝한 테넌트에는 런타임 저장소와 게이트웨이 계정이 생기므로, 되돌리기 전에 정지·삭제 절차를 거치면 둘 다 함께 지워집니다.
- **4단계**: 컴파일러 4개가 레지스트리를 쓰게 한 변경은 컴파일 결과가 같으므로 코드만 되돌려도 기존 자산이 유효합니다. 새 파일(`tool_pack_contract.py`, `tool_packs/*.json`, `models/tool_pack.py`, `pack_*.py`, `controllers/pack_runtime.py`)을 지우고 `ir.access.csv`의 팩 행 9개를 빼면 팩 구조가 사라집니다. 팩 실행 모델(`smb.pack.run`, `smb.pack.call`, `smb.tool.draft`)의 표와 기록은 모듈을 갱신해도 남으므로, 되돌리기 전에 팩 실행이 없는지 확인합니다. 테넌트 DB의 `agentic_smb.tool_packs` 설정은 지우면 로컬 모드(제한 없음)가 되므로 되돌릴 때 함께 지웁니다. 제어면은 `saas/domain/tool_pack.py`, `application/plan_tool_packs.py`, `infrastructure/tool_pack_catalog_json.py`, `config/tool_packs.json`을 지우고 `plans.json`의 `tool_packs` 항목, `ProvisionTenant`·`ChangePlan`의 `set_tool_packs` 호출을 되돌립니다.
- **5단계**: `agentic_smb.live_effects` 설정을 지우거나 `0`으로 두면 새 효과 요청이 만들어지지 않고 인가가 거절되어 초안 모드만 남습니다. 이미 전송된 효과는 되돌리지 않고 조회 경로로 확인합니다. 코드를 되돌리려면 새 파일(`pack_effect_states.py`, `models/pack_effect.py`, `controllers/pack_effects.py`, `tests/test_pack_effects.py`, `dev/smb_os/pack_executor.py`, `mock_outbox.py`와 그 시험)을 지우고, `models/__init__.py`, `controllers/__init__.py`, `tests/__init__.py`의 import와 `ir.access.csv`의 효과 행 6개를 빼고, `tool_pack_contract.py`의 `external` 허용, `pack_runtime.py`의 `_finish` 끝부분, `pack_handlers.py`의 보내기 처리 함수, `sales.settlement.json`의 `send_settlement_note`(버전 2)를 되돌립니다. `control_delegation.py`의 `_usable_for`는 `control_goal.py`가 쓰므로 함께 되돌려야 합니다. `smb_pack_effect`와 `smb_pack_effect_receipt` 표와 기록은 모듈을 갱신해도 남으므로, 되돌리기 전에 `pending`이나 `approved`, `dispatched`, `unknown` 상태의 효과가 없는지 확인합니다.
- **6단계**: 업그레이드 롤아웃은 테넌트마다 갱신 전에 덤프를 만들고 실패하면 스스로 그 덤프로 되돌립니다(되돌린 테넌트는 정지 상태). 되돌림까지 실패하면 `restore --tenant T`로 되살립니다(운영 절차서 4.3절). 코드를 되돌리려면 새 파일(`saas/domain/{fingerprint,retention,monitoring,upgrade}.py`, `saas/application/{restore_backup,scheduled_backups,prune_backups,upgrade_cell,cell_health,usage_export}.py`, `saas/infrastructure/{pg_dump_backup,service_probe,postgres_errors}.py`)을 지우고 `domain/backup.py`, `domain/tenant.py`, `ports.py`, `dtos.py`, `errors.py`, `composition.py`, `cli.py`, `postgres_*.py`의 추가분을 되돌립니다. 제어면 DB에는 `restore_checks` 표와 `tenants.deleted_at` 열이 생기며, 지워도 다른 표에 영향이 없습니다. 만들어 둔 덤프 폴더(`.local/smb-os/backups/tenants/`)는 코드를 되돌려도 남으므로 지우기 전에 복원이 필요한 것이 없는지 확인합니다. Odoo 모듈 코드는 바꾸지 않았으므로 되돌릴 것이 없습니다.

## 10. 진행 현황

- 0단계: 100%
- 1단계: 100%
- 2단계: 100%
- 3단계: 100%
- 4단계: 100%
- 5단계: 100% (GREEN 항목 1개, 재고 보충 팩의 실제 모델 실행은 하지 않았고 5단계 절에 이유를 적었습니다)
- 6단계: 100%

전체: 100% (7단계 모두 완료. 성공 기준 8개 가운데 7개를 충족했고 1개는 일부만 충족했습니다. 남은 일은 각 단계 절의 '남은 일'에 있습니다.)

## 11. 메모와 배운 점

- 2026-11-08: 처음에는 이미 구현한 재고 보충 Agent를 제품에 붙이는 것으로 설계했다가, 제품이 Agent 제작 플랫폼이라는 정정을 받아 구조를 바꿨습니다. 재고 보충을 도구 팩 1번으로 낮췄습니다.
- 2026-11-08: 판매 모델은 사용자가 말한 적이 없습니다. 이 계획은 가격과 청구를 다루지 않으며, 플랜은 모듈과 한도의 묶음일 뿐입니다.
- 플랜 모듈 수는 2026-11-08에 Odoo 20.0 소스(커밋 `f6229ff5`)의 `__manifest__.py`를 읽어 계산한 값이고, 0단계에서 빈 DB에 실제로 설치해 확인했습니다(107, 184, 237).
- 0단계: 첫 회귀 실행에서 `agentic_smb` 시험이 0개로 집계되었습니다. Git Bash가 `--test-tags /agentic_smb`를 `C:/Program Files/Git/agentic_smb`로 바꿨기 때문이며, `MSYS_NO_PATHCONV=1`을 지정해 해결했습니다. 로그에 `Invalid tag`가 있는지 확인하는 검사를 회귀 절차에 넣는 것이 좋습니다.
- 0단계: 오류 2건의 원인은 시험 대상 동작이 아니라 시험 정리 코드와 새 모듈의 상호작용입니다. 이 사례는 플랜의 모듈 조합이 바뀌면 같은 코어도 다르게 동작할 수 있다는 점을 보여 줍니다.
- 0단계: 컴퓨터의 가용 메모리가 낮은 상태(0.1~0.8GB)에서 측정했습니다. 처음 만든 메모리 측정은 가용 RAM이 1.5GB 미만이면 멈추는 조건 때문에 테넌트를 하나도 불러오지 못했고, 전용 메모리 기록과 스왑 사용률 기준으로 바꿔 다시 실행했습니다.
- 0단계: 설계에 영향을 준 사실은 네 가지입니다. 체크포인트 저장소에 테넌트 경계가 없고, 운영 작업기 7개가 로컬 주소에 고정되어 있으며, 도구가 작업기 코드에 고정되어 있고, 템플릿에는 에셋을 미리 만들어야 합니다.
- 1단계: 플랜 계산 규칙을 단순화한 스크립트로 먼저 만들었더니 실제 설치 결과와 달랐습니다(`rpc` 모듈이 빠졌습니다). 빈 DB에서는 `base`도 새로 설치되는 모듈로 취급되어 `base`에만 의존하는 자동 설치 모듈이 포함됩니다. 규칙을 Odoo의 `button_install` 코드에 맞춘 뒤 실제 설치 결과와 모듈 이름 단위로 비교했고, 이 비교를 고정 파일(`saas/tests/fixtures/installed-*-kr.json`)과 통합 시험으로 남겼습니다.
- 1단계: 간헐적 실패는 증상(`ConnectionResetError`)만 보고 재시도를 넣지 않고, 먼저 서버를 직접 띄워 원인을 측정했습니다. 재시도는 원인이 Odoo 핵심과 Windows의 동작임을 확인한 뒤 시험 기반 클래스에만 넣었고, 재시도 횟수는 측정한 리셋 비율로 정했습니다(처음 2회는 Full에서 3번 연속 실패해 부족했습니다).
- 1단계: 단독 실행으로는 `test_monitor_concurrency`의 정리 오류를 재현하지 못했습니다. 그 클래스만 실행하면 `cannot call Registry.new during testing`이 먼저 발생하기 때문입니다. 수정은 0단계 전체 실행 기록과 Odoo 셸 확인으로 근거를 대체했고, 수정 뒤 복제본 3개의 전체 실행에서 해당 오류가 나오지 않았습니다.
- 1단계: 템플릿 관리자 암호는 기본값(`admin`)입니다. 에셋 생성을 위해 로그인하기 때문입니다. 2단계의 프로비저닝이 테넌트마다 새 암호를 설정하여 복제본에는 이 암호가 남지 않습니다(실제 Odoo로 확인). 템플릿 자체의 암호는 그대로이므로 템플릿 DB는 외부에 노출하지 않아야 합니다.
- 2단계: 시험을 먼저 쓴 덕분에 찾은 결함이 있습니다. 상태 전이 표만으로는 두 동작이 같은 상태로 가는 경우(`activate`, `resume`)를 구분하지 못했고, 모든 전이를 조합해 보는 시험이 그것을 잡았습니다. 실제 Odoo를 쓰는 시험은 단위 시험이 볼 수 없는 문제 네 가지를 찾았습니다(2단계 '결과' 참고).
- 2단계: 이 단계의 모든 확인은 Windows의 스레드 모드 Odoo에서 했습니다. 프로비저닝 한 번에 Odoo를 한 번 시작하므로 약 19초가 걸리며, 복제 자체는 이 중 일부입니다.
- 3단계: 시험이 없는 줄은 정적 검사가 마지막 방어선이었습니다. `i3_worker.py`의 import 누락은 기존 시험 207개와 새 시험이 모두 통과한 상태에서 `ruff`로만 발견되었습니다. 이후 단계의 최종 검증에도 정적 검사를 포함해야 합니다.
- 3단계: Windows의 연결 리셋은 Odoo만의 문제가 아니었습니다. 새로 만든 게이트웨이도 요청 본문을 읽기 전에 거절 응답을 보내자 같은 리셋을 일으켰고, 본문을 먼저 읽도록 고친 뒤 게이트웨이 시험이 통과했습니다. 새 HTTP 서버는 이 점을 처음부터 반영해야 합니다.
- 3단계: 거절 응답의 종류는 보장되지 않습니다. 같은 거절이 JSON-RPC 오류로 끝나기도 하고 연결 오류로 끝나기도 했으므로, 작업기는 두 경우를 모두 같은 거절로 처리해야 합니다.
- 3단계: 실제 두 테넌트 확인은 같은 조건으로 2회 실행했고 두 번 모두 확인 25개가 통과했습니다. 수치(거절 횟수, 정지 뒤 멈춘 시간)는 두 실행이 서로 다르므로 범위로 읽어야 합니다.
- 3단계: 저장된 결과 파일(`phase3/result-e2e-two-tenants.json`)의 `refusal_kinds_seen_by_a_client` 항목은 라벨 오류로 항목 하나만 남았습니다. 두 항목의 키가 같은 문자열이 되었기 때문입니다. 실제 거절 종류는 같은 파일의 `summary_a.refusals`, `summary_b.refusals`에 있습니다. 스크립트의 라벨은 고쳤지만 고친 뒤에는 이 확인을 다시 실행하지 않았고(문법 검사와 정적 검사만 했습니다), 결과 파일은 고치기 전 실행의 값 그대로입니다.
- 4단계: 컴파일러를 하나로 보았던 2절의 조사가 틀렸습니다. 코드를 읽어 보니 컴파일러는 네 개였고, 도메인마다 작업, 실행, 효과 모델이 따로 있었습니다. 그래서 '모든 팩이 같은 실행기를 쓴다'는 목표를 '읽기와 초안만 쓰는 팩의 공통 실행 계층을 새로 만든다'로 바꾸고, 재고 보충은 기존 실행 모델에 남겼습니다. 계획의 문장이 아니라 코드의 구조가 범위를 정했습니다.
- 4단계: 팩이 켜져 있는지는 프로세스가 아니라 DB마다 정해야 했습니다. 레지스트리는 Python 프로세스 전체에서 공유되지만 같은 프로세스가 팩 모듈이 설치된 DB와 아닌 DB를 함께 다루기 때문입니다. 설정이 없으면 제한 없는 로컬 모드로 둔 덕분에 기존 Odoo 시험 502개를 고치지 않고 통과시켰습니다.
- 4단계: 시험 대역이 실제 규칙보다 느슨하면 시험이 거짓 안심을 줍니다. 작업기 시험의 가짜 서버가 '정산되지 않은 호출이 있으면 새 예약을 거절한다'는 서버 규칙을 몰랐고, 실제 서버에 붙여 보기 전까지 '모델 호출 도중 죽어도 이어서 끝난다'는 잘못된 시험이 통과하고 있었습니다. 이후 가짜 서버는 서버가 지키는 규칙을 같이 지키게 하고, 실제 서버 확인에서 같은 시나리오를 다시 보는 것을 원칙으로 합니다.
- 4단계: 코드에 업종 이름이 없어야 한다는 성질도 시험으로 고정하는 편이 좋았습니다. 공통 작업기가 재고 보충 작업기를 import한 것은 기능 시험이 모두 통과한 상태에서 이 시험만 잡았습니다.
- 4단계: Git Bash에서 `rm -rf`가 포함된 복합 명령은 권한 거절되었습니다. 확인 스크립트가 남긴 임시 폴더 하나(`.local/smb-os/e2e4/` 아래)는 지우지 못했습니다. 로그 파일뿐인 작은 폴더입니다.
- 5단계: 위임과 승인은 서로 다른 것입니다. 위임은 미리 맡긴 범위(도구, 상대, 금액 한도, 기간)이고 승인은 효과 하나에 대한 확인입니다. 전송에는 둘이 모두 필요하며, 위임 판단은 승인할 때와 인가하는 순간 두 번 합니다. 이 판단을 `smb.delegation`의 함수 하나(`_usable_for`)로 모아 지출 흐름과 효과 요청이 같은 규칙을 쓰게 했습니다.
- 5단계: 보내기 도구는 컴파일된 흐름과 작업기의 도구 집합에서 빠져 있습니다. 모델이 프롬프트로 전송을 시도할 경로 자체가 없으므로, '모델이 승인을 건너뛰지 않는다'는 것을 모델의 행동이 아니라 구조로 보장합니다. 이 성질은 선언 시험과 작업기 시험으로 고정했습니다.
- 5단계: 동시성은 실제 트랜잭션 2개로만 확인할 수 있었습니다. 같은 스레드에서 순서만 바꾸는 시험은 행 잠금 순서(효과, 위임, 예산)가 틀려도 통과합니다. Odoo 시험 실행기가 `Registry._lock`을 쥐고 있어 스레드를 쓰는 시험은 그대로는 멈추므로, 이 제약을 시험 도구(`registry_lock_released`)에 모아 두었습니다.
- 5단계: 실패한 시험이 커밋된 데이터를 남기면 이후 시험과 실제 확인이 조용히 오염됩니다. 이번에 설정 3개와 행이 `smb_os_test`에 남았고, 한 번은 실제 확인의 결과 1개를 틀리게 했습니다. 정리 순서(설정 복원을 가장 나중에 실행)를 시험 도구에 고정했습니다. 동시성 시험이 실패한 뒤에는 `smb_os_test`에 남은 효과와 설정부터 확인합니다.
- 5단계: 시험용 공급자는 4단계의 교훈에 따라 실제 공급자가 지켜야 할 규칙을 같이 지키게 만들었습니다. 인증 키, 멱등 키, 전송 토큰이 없으면 거절하고, 같은 키에 본문이 달라지면 409를 돌려주며, 허용 목록 밖의 상대는 서명된 거절을 돌려줍니다. 실제 공급자가 이 규칙을 지키는지는 별개의 확인이 필요합니다.
- 5단계: 실제 모델 호출 1건의 비용은 146 micro-USD(입력 782, 출력 135 토큰)입니다. 4.2절의 월 모델 예산을 정할 때 한 번의 판매·정산 실행 단위로 참고할 수 있지만, 시나리오 1개의 값이므로 대표값으로 쓰면 안 됩니다.

- 6단계: 복원 시험은 시험 환경에서 시작했습니다. 이 컴퓨터에는 `pg_dump`와 `pg_restore`가 없었고, 다른 프로젝트 폴더에 있던 압축 파일에서 꺼내 쓰기로 해 내려받기 없이 해결했습니다. 도구가 없는 상태에서 백업 코드를 먼저 쓰면 복원이 되는지를 한 번도 확인하지 못한 채 백업이 쌓였을 것입니다.
- 6단계: 백업은 복원해 보기 전에는 백업이 아닙니다. 그래서 복원이 지문을 비교하고, 일정 백업은 새 덤프를 복원해 비교하는 선택지(`--verify`)를 두며, 결과를 `restore_checks`에 남겨 모니터가 읽습니다. 복원 시험이 최근에 통과했는지가 경보의 조건입니다.
- 6단계: 일하는 DB의 덤프와 지문은 같은 시점에서 만들어야 합니다. 변경 시험이 이 성질을 잡았고(`--snapshot`을 빼면 73행과 403행), 그 시험을 두지 않았다면 운영 중인 테넌트의 복원 시험이 가끔 실패하는 문제로 나타났을 것입니다.
- 6단계: 업그레이드는 '실패하면 되돌린다'가 아니라 '실패하면 덤프의 지문과 같아질 때까지 되돌린 것을 확인한다'로 만들었습니다. 되돌림의 성공을 복원 사용 사례의 비교가 확인하고, 실제 운영 확인이 같은 비교를 따로 다시 계산했습니다.
- 6단계: 실패 장치는 갱신을 실제로 실행한 뒤에 행을 지웠습니다. 실행기가 갱신 전에 오류를 내는 가짜는 '롤백이 실제 DB를 되돌리는가'를 확인하지 못하기 때문입니다.
- 6단계: 실제 운영 확인의 첫 실행은 확인 스크립트의 오류로 실패했고, 제어면 코드의 결함은 아니었습니다. 이 실행은 실패한 확인이 정리까지 마친다는 점(만든 DB와 폴더가 하나도 남지 않음)을 확인하는 계기가 되었습니다. 결과 파일에는 실행이 끝났는지(`completed`)를 같이 적습니다.
- 6단계: 시간 값은 이 컴퓨터 한 대에서 잰 것입니다. 테넌트는 `starter`이고 10MB 정도이며, 큰 DB나 `full` 플랜에서는 늘어납니다. 복구 목표 시간의 목표값은 사용자가 정할 사항입니다.

## 12. 미확인 항목

**0단계에서 확인한 항목**
- 실행기의 Odoo 인증 방식과 키 저장 위치: 역할별 Bearer 키를 작업기 설정 파일에서 읽습니다(2절).
- 체크포인트 저장소의 테넌트 분리 방식: 분리가 없습니다(2절).
- 모델 호출 비용의 집계: 호출마다 기록되고 한도는 목표 단위입니다. 테넌트 합계는 DB별 합산으로 얻습니다(2절).
- `agentic_smb`에서 재고 보충에 묶인 가정: Python, 뷰, 보안, 데이터 파일에서 0건입니다.
- 237개 모듈 구성의 Odoo 회귀: 실패 0건, 오류 2건이었고, 1단계에서 정리 코드를 고친 뒤 플랜 3개 모두 오류 0건입니다.
- 플랜별 모듈 수: 실제 설치로 107, 184, 237을 확인했습니다.

**1단계에서 확인한 항목**
- 플랜별 설치 모듈 집합: 계산 결과가 실제 설치 결과와 모듈 이름 단위로 같습니다(국가 미지정 105, 182, 235와 한국 회사 107, 184, 237).
- 에셋 미리 생성: 템플릿 복제본의 첫 에셋 요청이 0.53~0.61초입니다(0단계의 에셋 없는 복제본은 20.5~87.9초).
- 플랜 3개의 템플릿 복제본에서 `agentic_smb`, `agentic_smb_replenishment` 시험 502개가 실패 0건, 오류 0건입니다.
- HTTP 시험의 연결 리셋: 원인을 측정으로 확인했고(Odoo가 본문을 읽기 전에 요청을 거절하는 동작과 Windows의 TCP 처리), 시험 기반 클래스의 재시도로 대응했습니다.

**2단계에서 확인한 항목**
- 템플릿 복제본의 비밀값 공유: 복제하면 `database.secret`과 `database.uuid`가 같고, 프로비저닝 뒤에는 다릅니다.
- 서비스 계정의 최소 권한: 역할 그룹과 하위 그룹만 갖고 관리자 그룹이 없으며 비밀번호가 없습니다.
- 정지 방식: 비활성 서비스 계정의 API 키는 인증에 실패합니다.
- 플랜 상향의 모듈 집합: 시작 템플릿(Starter)에 Growth 앱 13개를 설치한 결과가 Growth 계산값 184개와 모듈 이름까지 같습니다(1단계의 빈 DB 설치와는 다른 경로).
- 플랜 하향: 모듈 77개가 설치된 채 메뉴만 숨겨지고, 연락처 수와 표식 행이 그대로입니다.
- 백업 복원: 스냅샷을 새 DB로 복제하면 같은 자료(연락처 수, 표식 행, 모듈 184개)가 나옵니다. 단, 같은 클러스터 안의 스냅샷입니다.

**3단계에서 확인한 항목**
- 임대: 같은 테넌트와 작업 이름은 한 보유자만 가지며, 정지된 테넌트의 작업기는 다음 소유 확인에서 스스로 멈춥니다(임대 6초일 때 정지 요청 뒤 5.4초와 7.2초).
- 한 Odoo 서버에서 서브도메인으로 DB를 고르는 방식: 각 키는 자기 테넌트만 열고 상대 테넌트는 열지 못합니다.
- 테넌트별 런타임 저장소: 다른 테넌트 스키마의 읽기, 쓰기, 객체 생성, 삭제와 제어면 테이블 읽기가 모두 권한 오류입니다.
- 모델 게이트웨이: 예산 초과 호출은 상류로 가지 않고, 한도를 넘지 않으며, 장부의 호출 수가 작업기와 상류 서버가 본 수와 같습니다. 공급자 키는 상류 요청에만 있고 테넌트 쪽 어디에도 없습니다.
- 서버 쪽 대응(거절하기 전에 본문을 비우는 방식)의 필요성에 대한 부분 답: 작업기는 거절된 요청의 일부가 연결 오류로 끝나는 것을 이미 처리하고 있어 실행에 지장이 없었습니다. 다만 Odoo 쪽 거절에 대응할지는 정하지 않았습니다.
- 작업기와 서비스 역할의 대응: 작업기 진입점 6개가 역할 5개 가운데 필요한 역할의 키만 요청하고, 요청하지 않은 역할의 키는 받지 못합니다(`SETTINGS_KEYS`와 `test_a_worker_gets_only_the_keys_of_the_roles_it_asked_for`).
- 매장에 배정되지 않은 서비스 계정: 인증과 `runtime/goals` 읽기 호출은 도달합니다(없는 goal은 `not_found`). 이 계정이 실제 효과 실행까지 수행하는지는 확인하지 않았습니다.

**4단계에서 확인한 항목**
- 레지스트리로 옮긴 뒤 기존 컴파일러 4개의 출력: 정규화 정의와 해시가 변경 전 값과 같습니다.
- 팩이 켜지는 조건: 필요한 모듈이 설치되어 있고 DB 설정에 팩이 있어야 켜집니다. 설정이 없으면 로컬 모드, 빈 목록이면 항상 켜진 팩만, 읽을 수 없는 값이면 새 작업이 `tool_pack_setting_invalid`로 막힙니다. Odoo 시험과 실제 테넌트 확인이 같은 결과를 보였습니다.
- 플랜과 팩의 모듈 대조: 세 플랜 모두 두 팩이 필요로 하는 모듈이 플랜의 모듈 집합에 있고, `purchase_stock`을 빼면 재고 보충 팩을 나열한 플랜은 오류가 됩니다. 제어면 카탈로그는 Odoo 선언과 시험으로 대조됩니다.
- 읽기와 초안만 쓰는 팩은 작업기 코드를 더하지 않아도 돕니다. 판매·정산 팩과 시험용 팩(`demo.notes`)이 그렇습니다. 공통 작업기와 `pack_tools.py`에는 업종 이름이 없다는 것을 시험이 고정합니다.
- 팩 실행의 효과: 실제 테넌트 DB에서 실행 2건 뒤 늘어난 표는 팩 표(`smb_pack_call`, `smb_tool_draft`)와 기록 표(`smb_control_event`, `smb_control_request`)뿐이었고, 주문·전표·재고 이동·결제·메시지 표는 그대로였습니다.
- 팩을 끈 뒤: 새 컴파일과 새 실행은 거절되고, 끝난 실행과 컴파일된 버전과 초안은 그대로 읽힙니다.

**5단계에서 확인한 항목**
- 승인 기록이 없으면 전송이 0건입니다. Odoo 시험과 실제 모델 확인이 같은 결과를 보였습니다.
- 위임 철회와 인가의 동시 실행: 실제 동시 트랜잭션 2개로 확인했습니다. 철회가 먼저면 전송이 거절되고, 전송 인가가 먼저면 이미 인가된 전송은 되돌리지 않습니다. 같은 승인으로 인가를 동시에 두 번 요청하면 새로 보내도 된다는 표시는 한 번만 켜지고, 예산이 한 건만 허용하는 경합에서는 한 건만 전송됩니다.
- 응답이 끊긴 전송: 공급자에서 멱등 키로 조회해 찾았고 새로 보내지 않았습니다. 못 찾을 때만 같은 요청을 다시 보내며 횟수는 3회로 제한됩니다.
- 보내기 도구는 Agent가 부를 수 없습니다(컴파일된 흐름과 작업기 도구에서 제외).
- 판매·정산 팩의 실제 모델 실행 1건이 trace, Odoo 문서, 승인 기록, 서명된 영수증, 공급자가 저장한 메시지와 일치했습니다. 시나리오 1개이며 합성 POS 자료입니다.

**남은 미확인 항목**
- 키 만료 뒤의 동작: 만료일이 지난 서비스 키로 작업기가 호출할 때의 응답과 작업기의 대응. 3단계에서 확인하지 못했습니다.
- 모델 게이트웨이를 거친 실제 공급자 호출과 단가표: 게이트웨이는 가짜 상류 서버로만 확인했습니다. 5단계의 실제 모델 확인은 로컬 키 파일로 직접 호출했고 게이트웨이를 거치지 않았습니다.
- Linux에서 게이트웨이와 작업기의 동작, 그리고 거절된 요청이 연결 리셋으로 끝나는지 여부(Docker 시험은 62개 모듈 구성에서만 통과를 확인했습니다. 플랜 3개 구성에서는 Docker 회귀를 실행하지 않았습니다.)
- 게이트웨이 프로세스를 둘 이상 두었을 때의 동작과 게이트웨이 중단 뒤 장부에 남은 보류 호출의 정리
- 게이트웨이가 거절한 호출을 Odoo가 '불명'으로 기록하는 문제의 해소(Odoo 모듈 변경이 필요합니다.)
- PostgreSQL 카탈로그에서 다른 테넌트 스키마 이름이 보이는지 여부(PostgreSQL의 기본 동작으로 알려져 있으나 이 저장소에서 확인하지 않았습니다.)
- Linux prefork에서 프로세스별 메모리 중복과 실제 사용 중 메모리 증가, 한 프로세스가 감당하는 테넌트 수
- 호스트 메모리에 여유가 있을 때의 에셋 생성 시간(이번 값은 20.5~87.9초로 호스트 상태에 따라 달랐습니다)
- `CREATE DATABASE ... TEMPLATE`가 130MB 데이터베이스에서 12~21초 걸리는 이유와 단축 방법(복제 방식 변경은 시험하지 않았습니다)
- `agentic_smb`가 런타임에서 재고를 가정하는지 여부(정적 검색 결과만 있습니다)
- 호스팅 비용과 복구 목표 시간
- SaaS 제공에 따른 LGPL-3 의무와 Odoo 상표 사용 범위
- 판매·정산 팩을 실제 모델로 여러 시나리오와 반복해서 실행한 결과(5단계에서 시나리오 1개, 모델 호출 1건만 확인했습니다. 합성 POS 4개 시나리오 전체와 모델 품질은 확인하지 못했습니다.)
- Odoo의 `sale`, `account`, `point_of_sale` 문서를 읽는 팩 도구와 그 권한
- 실제 외부 공급자가 멱등 키와 조회 경로를 지원하는지, 그리고 실제 공급자와의 전송 결과
- 금액이 있는 보내기 도구의 실제 환경 확인(판매·정산 팩의 보내기 도구는 금액 0이며, 금액 있는 경우는 처리 함수를 바꿔 끼운 시험으로만 확인했습니다.)
- 점주 승인 화면과 15분마다 도는 만료 작업은 만들었습니다(별도 계획 [PLAN_owner-approval-screen.md](PLAN_owner-approval-screen.md), 2026-11-09). 남은 것: 대기 요청 알림, 이미 있는 템플릿과 테넌트 DB로의 반영, 금액이 있는 요청의 브라우저 확인, 실제 점주의 사용 흐름 확인
- 플랜별 live 설정(`agentic_smb.live_effects`)과 그 설정을 제어면이 다루는 방법(4.2절의 '실행 모드'와 함께 사용자가 정합니다)
- 재고 보충 팩의 외부 효과: 자체 실행 방식이어서 승인·전송 계층을 쓰지 않으며, 5단계 코드로 실제 모델 재실행도 하지 않았습니다.
- 5단계 코드를 반영한 템플릿 DB와 새 테넌트(템플릿을 `-u agentic_smb`로 갱신해야 효과 표가 생깁니다), Docker(Linux)에서의 5단계 시험 (6단계 끝에 Docker에서 654개 통과를 확인했습니다. 템플릿 갱신은 아직 하지 않았습니다.)
- 작업기가 모델 호출 도중 죽은 실행을 이어서 끝내는 방법('예약 취소' 동작이 필요합니다)
- 4단계 이전에 만든 테넌트의 팩 목록 이전(같은 플랜으로 `change-plan`을 실행하면 기록됩니다. 자동 절차는 없습니다)
- 새로 빌드한 템플릿과 Docker(Linux)에서의 팩 시험(제자리에서 갱신한 템플릿의 Windows 전체 회귀만 확인했습니다. Docker 시험은 6단계 끝에 654개 통과를 확인했으며, 새로 빌드한 템플릿에서의 Linux 시험은 아직 하지 않았습니다.)
- 플랜별 팩 배치와 한도(4.2절, 사용자가 정합니다)

**6단계에서 확인한 항목**
- Linux(Docker)에서 `agentic_smb`, `agentic_smb_replenishment` 시험 654개가 실패 0건, 오류 0건입니다(4, 5, 6단계 코드 포함).
- 운영 중인 테넌트의 `pg_dump`: 일관된 시점의 덤프와 지문이 같은 시점에서 만들어지며, 복원은 매니페스트와 정확히 일치하고 Odoo가 복사본을 읽습니다.
- 변조된 덤프: 한 바이트만 달라도 DB를 만들기 전에 거절됩니다.
- 업그레이드의 격리와 되돌림: 한 테넌트의 갱신이 자료를 잃어도 그 테넌트만 덤프로 돌아가고 다른 테넌트는 갱신됩니다. 되돌린 테넌트는 갱신 전 덤프와 정확히 같습니다.
- 사용량 내보내기: 장부와 모든 열이 같고, 호출이 없는 테넌트도 포함됩니다.
- 경보: 게이트웨이 중단, 만료된 임대, 예산 임박과 소진, 사라진 DB가 각각 해당 코드로 나오고 종료 코드가 4입니다.
- 복구 훈련: DB가 사라진 테넌트를 가장 최근 덤프로 되살리는 데 33.1초가 걸렸습니다(작은 `starter` 테넌트).

**6단계에서 확인하지 못한 항목**
- 플랜 3개 템플릿 구성에서의 Linux 회귀. Docker 시험 이미지의 구성에서만 654개 통과를 확인했습니다.
- 다른 컴퓨터, 새 클러스터, 다른 PostgreSQL 버전으로의 복원. 클러스터 전체를 잃었을 때 여러 테넌트를 되살리는 시간.
- 덤프 도중 파일 저장소가 크게 바뀌는 경우(Odoo가 파일을 쓰는 동안)의 복원 결과. 지워지는 파일은 처리하지만, 새로 쓰이는 파일이 지문의 파일 수와 어긋나는지는 확인하지 못했습니다.
- `growth`와 `full` 플랜 테넌트, 큰 DB에서의 백업, 복원, 갱신 시간.
- 실제 외부 모니터링 서비스에서의 경보 수신. 운영체제 스케줄러에 등록한 일정 백업과 보존 실행.
