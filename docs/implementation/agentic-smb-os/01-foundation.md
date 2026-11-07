# I0 고객·매장 권한과 로컬 기반 진단

작성일: 2026년 11월 6일  
코드: [agentic_smb addon](../../../custom_addons/agentic_smb/__manifest__.py)  
상태: 구현·로컬 기반 검증 완료. 제품 Agent·실제 모델·POS·운영 배포는 미검증입니다.

## 1. 이번에 구현한 사용자 경로

Odoo에 Agentic SMB OS 앱을 추가했습니다. 관리자는 매장을 만들고 접근할 사용자를 지정합니다. 사용자는 허용된 매장만 보고 기반 진단을 실행합니다. 결과 화면에서 진단 ID·시각·실행자·실제 매장 조회 단계와 결과를 확인하며 새로고침 후에도 같은 기록을 읽을 수 있습니다.

진단은 매장 접근과 회사 일치, 기록 저장 경로를 확인합니다. 모델이 업무를 판단한 실행이 아니며, 화면과 응답의 `model=not_run`, `trace_kind=foundation_diagnostic`으로 범위를 표시합니다. 이 기록을 제품 Agent trace 수신/검토나 I3 통과 근거로 사용하지 않습니다.

## 2. 구현 범위와 권한

| 대상 | 구현한 계약 |
|---|---|
| 고객 DB | 개발/시험 실행별 단일 dbfilter. 요청 body·query의 tenant/DB로 제품 경로를 바꾸지 않음 |
| `smb.store` | 서버 UUID·회사·매장명·시간대·배정 사용자·활성 여부·revision |
| 매장 사용자 | 배정된 회사/매장 읽기·진단. 다른 매장 직접 참조·검색·결과 조회 차단 |
| 매장 관리자 | 자신의 허용 매장 생성·편집·사용자 배정. 생성자도 배정에 포함 |
| 회사/매장 제한 | Odoo 20 `ir.access`의 그룹 권한과 전역 회사·membership 제한 사용 |
| 보호 값 | public_id·revision은 서버 생성, 회사 변경 금지. 매장은 삭제 대신 비활성화 |
| `smb.foundation.check` | 별도 진단 ID·매장·실행자·서버 request ID·시각·버전·결과·실행 사건·멱등 근거 |
| 불변성 | 직접 ORM/RPC create/write/unlink 차단. private 서비스가 서버에서 구성한 값만 저장 |
| 재요청 | actor+route 범위의 key hash, 같은 입력이면 같은 기록·다른 입력이면 충돌 |
| 현재 권한 | 멱등 캐시/과거 결과를 읽을 때도 회사·배정·현재 읽기 권한 재검사 |
| 동시성 | DB UNIQUE·savepoint·공식 ConcurrencyError 재시도, 임의 commit 없이 수렴 |

일반 사용자가 보내는 context나 readonly 화면 표시를 권한 근거로 사용하지 않습니다. private 메서드는 외부 RPC에서 호출하지 못하며, 사용자 입력으로 임의 모델·SQL·URL을 실행하지 않습니다. 비밀·DB명·환경변수·인증 헤더를 진단 payload에 넣지 않습니다.

재요청에서 검사하는 내용은 동일 매장·고정 진단 종류입니다. 첫 단계는 다른 쓰기 API가 없으므로 독립 진단 모델이 이 route의 멱등 기록을 함께 보존합니다. 앞으로 Operation·다른 쓰기 경로를 만들 때는 v0.2의 공통 request-key 계약을 구현하며, 이 모델을 범용 실행·멱등 엔진으로 확장하지 않습니다.

## 3. 첫 단계 API

| 경로 | 요청·결과 | 구현 경계 |
|---|---|---|
| `GET /smb/v1/stores` | `active=true/false`, `limit=1..100`, `cursor`; 허용 매장과 다음 cursor | 현재는 Odoo 사용자 세션. worker bearer는 미구현 |
| `POST /smb/v1/foundation_checks` | CSRF form의 store_ref와 Idempotency-Key; 신규 201·재요청 200·입력 충돌 409 | Odoo 기본 CSRF를 유지한 form encoding·동일 Origin 검사 |
| `GET /smb/v1/foundation_checks/{id}` | 저장한 결과·3개 실행 사건·버전·실제/미실행 경계 | 현재 회사/매장 ACL, 미존재/권한 밖은 같은 404 |

POST는 I0 전용 진단 API입니다. `application/x-www-form-urlencoded`의 `store_ref`, `csrf_token`만 받으며 JSON body로 CSRF를 우회하지 않습니다. 본격적인 제품 worker/API 인증은 다음 단계의 별도 계약입니다. 현재 세션 API를 worker 인증 검증 완료로 소개하지 않습니다.

응답은 `Cache-Control: no-store`와 서버 생성 `X-Request-ID`를 사용합니다. 클라이언트가 상태·실행자·tenant·DB를 전달하면 거절합니다. 로그·원문·모델 state·다운로드 비밀 URL을 반환하지 않습니다.

## 4. 로컬 실행 환경

| 항목 | 실제 사용한 환경 |
|---|---|
| Odoo | 이 저장소 Community 20.0 소스 `f6229ff5157fc3d417d3b326e1abe0dea1bf93a1` 위 additive addon |
| 구현 브랜치 | `codex/smb-os-foundation-20261106` |
| addon 버전 | `20.0.1.0.0` |
| Python | 전용 `.venv-smb`, Python 3.12.10·저장소 requirements의 Windows 조건 |
| PostgreSQL | 18.4 portable binary, 전용 `.local/smb-os/pgdata`, `127.0.0.1:54329` |
| DB | 개발 `smb_os_dev`, 시험 `smb_os_test`. 기존 다른 프로젝트의 60607은 유지 |
| 웹 | loopback `http://127.0.0.1:8069`, 시험 8071 |
| 자료 | 신규 합성 매장·시험 사용자. 실제 고객/POS/결제 자료 없음 |
| 관측 | Odoo 진단 기록·허용 로컬 로그. 외부 exporter·유료 모델 호출 없음 |

개발 환경은 [실행 helper](../../../dev/smb_os/Start-Local.ps1)와 [DB 경계 검사](../../../dev/smb_os/prepare_databases.py)로 다시 준비할 수 있습니다. PG binary는 기존 설치본의 실행 파일만 재사용했습니다. 다른 프로젝트의 data directory·DB·서비스 설정을 변경하지 않았습니다.

```powershell
# 저장소 위치에서 실행합니다. 최초 준비에는 PostgreSQL 16 이상 bin 경로를 지정합니다.
.\dev\smb_os\Start-Local.ps1 -Mode prepare -PgBin '<PostgreSQL bin 경로>'
.\dev\smb_os\Start-Local.ps1 -Mode test -HttpPort 8071
.\dev\smb_os\Start-Local.ps1 -Mode serve -HttpPort 8069
```

serve를 직접 실행한 터미널에서 Ctrl+C로 웹 서버를 종료할 수 있습니다. PG는 전용 cluster로 남습니다. `settings.json`의 전용 data directory를 확인한 후 저장된 PG bin의 `pg_ctl -D <그 경로> -m fast stop`으로 그 cluster만 종료합니다. 파일·DB를 삭제하는 과정은 없습니다.

현재 로컬 개발 화면의 초기 계정은 `admin` / `admin`입니다. Agentic SMB OS 앱에서 우리 매장과 기반 진단 기록을 확인할 수 있습니다. 이 계정은 새로 만든 합성 개발 DB의 기본 계정이며 기존 프로젝트 계정과 다릅니다.

venv·DB·설정·로그·세션·기본 계정은 `.local/`·`.venv-smb/` 아래 로컬 개발용입니다. 기존 dotfile 제외 규칙으로 Git 대상에서 빠집니다. loopback trust 인증과 초기 admin 계정을 외부/운영 배포 구성으로 사용하지 않습니다. 운영 배포·비밀 관리·실제 고객 분리는 I6/I7의 인수 대상입니다.

## 5. 확인한 문제와 수정

| 문제 | 최초 확인 근거 | 수정·재확인 |
|---|---|---|
| 신규 매장 form 저장 차단 | 실제 브라우저에서 빈 readonly public_id가 required로 판정되어 save 요청이 나가지 않음 | view의 해당 필드만 required=0. 서버 UUID·금지 필드 검사는 유지. 화면에서 실제 생성·Form 회귀 추가 |
| 동시 멱등 재시도 예외 | 수동 psycopg SerializationFailure는 pgcode=None, Odoo error lookup에서 KeyError | 공식 ConcurrencyError 사용. 겹친 실제 DB transaction의 stale snapshot·UNIQUE·재시도 수렴 회귀 |
| 재시험이 0건인데 성공 종료 | 설치된 addon에 -i만 재사용한 실행에서 0 tests·exit0 | -i/-u와 실행별 고유 로그, 전체/모듈 테스트 수>0·실패/오류0·정상 종료 게이트 |
| 동시성 시험의 thread 정체 | Odoo post-install runner가 보유한 registry lock에서 thread의 Environment 생성 대기 | 실제 cursor 2개를 같은 thread에서 겹쳐 DB 경합을 재현. 제품 행동 실패와 시험 구성 오류를 구분 |

## 6. 검증 결과와 증거

최종 Odoo 시험은 **30건·실패 0·오류 0**입니다. HTTP 8건·모델/권한/Form 21건·실제 DB 경합 1건을 수행했습니다. 통계의 addon 36은 fixture 등 framework 통계이므로 30건에 더하지 않습니다. 별도로 시험 결과 판정기의 7가지 상황을 한 단위 시험에서 확인했고, 제한된 Ruff E/F 검사도 통과했습니다. 전체 저장소 lint나 전체 Odoo 회귀 통과를 뜻하지 않습니다.

최종 시험 결과·코드 hash·실행 버전은 [검증 기록](verification.json)을 따릅니다. 시험 수행 전 단순한 계획이나 테스트 종료 코드만으로 완료를 표시하지 않습니다. 최신 시험 로그는 `.local/smb-os/test-20261106T114143983Z-43676-2c47d341.log`입니다. 해당 실행에서 실제 ConcurrencyError 재시도와 하나의 기록으로 수렴한 결과를 확인했습니다.

브라우저에서는 신규 매장 저장→기반 진단 버튼→결과→페이지 재접속→같은 check ID의 별도 GET을 확인했습니다. 독립 DB 연결로 같은 ID·request ID·결과·3개 사건도 조회했습니다. 실제 진단 참조는 `2ab66d2f-74d8-4bca-823a-56df6aea7f46`입니다. 다른 시험 DB를 지정한 로그인도 현재 dev 서버에서 거절되는 것을 확인했습니다. 화면 폭은 1440×900과 390×844에서 결과 표시·페이지 가로 넘침 여부를 확인했고 브라우저 console error는 0건이었습니다. 모든 기기·확대율·접근성을 검증한 결과는 아닙니다.

구체적인 로컬 기록은 `.local/smb-os/`의 실행별 test log/summary, server.log, browser screenshot/snapshot, 환경 검증과 독립 DB 조회입니다. 전달 가능한 검증 요약은 `verification.json`에 보존하고, 비밀·세션 원문은 복사하지 않습니다.

현재 Windows의 Odoo core filestore GC에서 파일 이동/삭제 권한 경고를 관찰했습니다. 기반 DB/HTTP 기능과 별개이며 첨부파일 보존·삭제와 운영 파일 수명 검증은 남아 있습니다. 임의의 코어 수정이나 파일 강제 삭제로 숨기지 않았습니다. 선택 의존성 markdown2 미설치 경고도 이번 범위에 사용하지 않아 그대로 남겼습니다.

## 7. 남은 범위

운영 Goal/배치·위임·Operation·lease·외부 효과, 실제 모델·SDK 실행과 trace 수신/내용 검토, POS·네이버, 지식·빌더·자연어 제작·Factory/출시·운영 경보는 아직 구현·인수하지 않았습니다. 기존 코어 소스와 이전 v0.1/v0.2 ZIP은 유지했습니다. 저장소 commit·push·외부 배포는 수행하지 않았습니다.
