# 운영 절차서: 백업, 복원, 업그레이드, 모니터링, 사용량 내보내기

이 문서는 SaaS Agent 플랫폼의 제어면(`saas/`)을 운영하는 사람이 따라 하는 절차입니다. 6단계에서 구현한 명령만 다룹니다. 명령은 모두 저장소 루트에서 `.venv-smb-agent`로 실행합니다. 실제 결과로 확인한 시간과 한계는 이 문서의 마지막 두 절에 있습니다.

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli [전역 옵션] <명령> [옵션]
```

전역 옵션은 `--control-database`(제어 DB, 기본 `smb_os_control`), `--runtime-database`, `--pg-port`, `--backup-dir`(덤프 백업 폴더)입니다. 이 문서의 예에서는 기본값을 쓰므로 생략합니다.

## 1. 종료 코드

모든 명령은 같은 종료 코드를 씁니다. 스케줄러는 0이 아닌 값을 경보로 처리하면 됩니다.

| 코드 | 뜻 |
|---|---|
| 0 | 끝났고 사람이 볼 것이 없습니다. |
| 1 | 데이터베이스나 Odoo 프로세스가 실패했습니다. |
| 2 | 규칙이 요청을 거절했습니다(없는 테넌트, 잘못된 값, 복원 결과가 백업과 다름). |
| 3 | 찾는 비밀값이 없습니다. |
| 4 | 명령은 끝났고 결과도 출력했지만, 사람이 봐야 할 것이 있습니다(실패한 백업, 되돌린 업그레이드, 심각한 경보). |

## 2. 준비물

- `pg_dump`와 `pg_restore`: `.local/smb-os/pg-client/`에 18.0 버전을 두었습니다(Git 제외 폴더). 이 폴더에 없으면 `PATH`에서 찾습니다. 서버는 PostgreSQL 18.4입니다.
- 백업 폴더: 기본은 `.local/smb-os/backups/tenants/`입니다. 다른 디스크를 쓰려면 모든 명령에 같은 `--backup-dir`을 줍니다. 명령마다 다른 폴더를 주면 기록은 있는데 파일이 없는 백업이 생깁니다.
- 복원은 항상 새 데이터베이스를 만듭니다. 이미 있는 데이터베이스에는 쓰지 않습니다.

## 3. 백업

백업에는 두 종류가 있습니다.

| 종류 | 명령 | 조건 | 쓰임 |
|---|---|---|---|
| `pg_dump` | `backup --tenant T --kind dump` | 운영 중인 테넌트에도 만들 수 있습니다. 접속을 끊지 않습니다. | 일정 백업, 업그레이드 전 백업, 재해 복구. 클러스터 밖으로 옮길 수 있습니다. |
| `cluster_snapshot` | `backup --tenant T` | 테넌트가 정지 상태여야 합니다. | 같은 PostgreSQL 클러스터 안의 복제본입니다. 클러스터가 없어지면 함께 없어집니다. |

`pg_dump` 백업은 `<백업 폴더>/<테넌트>/<시각>/` 폴더 하나이고, 안에 `database.dump`, `files.zip`(파일 저장소), `manifest.json`이 있습니다. 매니페스트에는 두 파일의 SHA-256, 도구 버전, 그리고 덤프와 같은 시점에서 계산한 자료 지문(표별 행 수, 선택한 표의 내용 체크섬, 설치된 모듈, 파일 수와 바이트)이 들어 있습니다. 매니페스트에는 비밀값이 없습니다. 서명은 없으므로 손상은 막지만, 폴더에 쓸 수 있는 사람의 조작은 막지 못합니다.

목록은 `backups --tenant T`로 봅니다(오래된 것부터).

### 일정 백업

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli scheduled-backups --interval-hours 24 --verify
```

운영 중인 테넌트마다 가장 최근 덤프가 24시간보다 오래됐으면 새 덤프를 만듭니다. `--verify`를 주면 새 덤프를 임시 데이터베이스에 복원해 지문을 비교하고 지웁니다. 결과는 테넌트마다 한 항목(`backed_up`, `fresh`, `failed`)으로 출력하며, 하나라도 실패하거나 검증이 틀리면 종료 코드가 4입니다. `services-render`로 스케줄러 정의를 만들고 U15 승인 뒤 설치합니다. 공유 셀의 기본 백업 시각은 매일 03:00입니다.

## 4. 복원

복원은 아래 순서로 진행합니다. 한 단계라도 틀리면 만든 데이터베이스와 파일을 지우고 종료 코드 2로 끝나므로, 결과는 '검증된 데이터베이스가 생기거나 아무것도 남지 않거나' 둘 중 하나입니다.

1. 두 파일의 크기와 SHA-256을 매니페스트와 비교합니다.
2. 비어 있는 데이터베이스를 만들고 `pg_restore`를 실행합니다.
3. 파일 저장소를 풉니다.
4. 복원한 데이터베이스의 지문을 계산해 매니페스트의 지문과 정확히 비교합니다.
5. 결과(통과 또는 차이 목록)를 `restore_checks` 표에 기록합니다. 모니터링이 이 기록을 읽습니다.

### 4.1 복원이 되는지만 확인하기

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli restore --tenant T --as smb_os_bk_check1 --test
```

복원하고 비교한 뒤 복사본을 지웁니다. 새 이름은 `smb_os_bk_`로 시작해야 합니다.

### 4.2 복사본을 남겨 읽어 보기

`--test`를 빼면 복사본을 남깁니다. Odoo로 읽는 확인은 아래처럼 합니다. 지문 비교는 SQL 수준의 비교이므로, Odoo가 그 데이터베이스를 실제로 쓸 수 있는지는 이 확인으로 봅니다.

```bash
.venv-smb/Scripts/python.exe odoo-bin shell -c .local/smb-os/odoo.conf -d smb_os_bk_check1 --db-filter '^smb_os_bk_check1$' --no-http
```

셸에서 `env['res.partner'].search_count([])`, `env['ir.attachment']`의 `raw` 읽기, 설치된 모듈 수 등을 원본과 비교합니다. 확인을 마치면 복사본 데이터베이스와 `.local/smb-os/odoo-data/filestore/<복사본 이름>/`을 지웁니다.

### 4.3 데이터베이스가 사라진 테넌트를 되살리기

테넌트의 데이터베이스가 없을 때만 `--as` 없이 복원할 수 있고, 이때 테넌트 본래 이름으로 만듭니다.

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli monitor          # tenant_database_missing 경보를 확인
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli backups --tenant T
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli restore --tenant T   # 가장 최근 덤프. --location으로 다른 백업을 고릅니다.
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli monitor          # 경보가 사라졌는지 확인
```

복원은 덤프를 만든 시점의 상태로 돌아갑니다. 그 이후의 자료는 복원되지 않으므로, 복원 뒤 점주에게 마지막 백업 시각을 알립니다.

## 5. 업그레이드(모듈 갱신)

범위는 우리 모듈(`agentic_smb`, `agentic_smb_replenishment`)의 `-u`입니다. Odoo 주 버전 업그레이드는 이 절차에 포함하지 않습니다.

### 5.1 순서

코드를 배포하기 전에 `module-versions-check --base <기준 커밋> --head <배포 커밋>`으로 모듈 버전과 이전 파일을 확인합니다. 모델, 화면, 자료 파일, 접근 권한, 묶음 선언을 바꾸면 모듈 버전을 올립니다. 저장 항목을 지우거나 형식을 바꾸면 새 버전의 `migrations/` 폴더에 이전 스크립트를 둡니다. 이 명령에서 종료 코드 4가 나오면 출력의 위반 경로를 확인합니다.

1. `monitor`를 실행해 심각한 경보가 없는지 확인합니다. 코드 교체 전에 배포할 커밋 범위로 계획을 만듭니다.

   ```bash
   .venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli upgrade-plan --from <현재 커밋> --to <배포 커밋> --out upgrade.json
   ```

   `blockers`를 해결한 뒤 계획을 다시 만듭니다. `suspend_first`가 표시된 고객은 현재 코드로 정지합니다. `website`가 설치된 DB에 화면을 추가하면 그 DB의 계획에 `base`가 표시됩니다. `restart`로 표시된 DB는 서비스 재시작만 필요합니다.

2. 새 코드를 배치한 뒤 복사본에서 리허설을 실행합니다. 계획과 DB의 현재 모듈 구성이 다르면 명령은 갱신 전에 멈춥니다.

   ```bash
   .venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli upgrade-cell --plan upgrade.json --rehearse
   ```

3. 리허설이 통과하면 `upgrade-cell --plan upgrade.json --max-failures 2`로 실제 갱신을 실행합니다. 전용 셀은 두 명령에 `--no-templates`를 붙입니다. 출력의 고객별 `outcome`을 확인하고, 먼저 정지한 고객은 각자의 갱신이 성공한 뒤 `resume`으로 재개합니다.

### 5.2 한 테넌트의 처리 순서

운영 중인 테넌트는 정지하고, `pg_dump` 백업을 만들고, 자료 지문을 계산하고, 모듈을 갱신하고, 지문을 다시 비교하고, 재개합니다. 비교는 데이터 표(`smb_%`, 연락처, 사용자, 회사, 판매·회계·재고·구매·POS 표)의 행이 줄었는지, 설치된 모듈이 빠졌는지만 봅니다. 뷰와 메뉴처럼 갱신이 바꾸는 표는 비교하지 않습니다. 정지 상태였던 테넌트는 갱신 뒤에도 정지 상태로 둡니다.

템플릿은 먼저 복사본에서 갱신해 보고, 통과하면 제자리에서 갱신합니다. 템플릿이 실패하면 테넌트는 하나도 바꾸지 않습니다.

### 5.3 결과별 조치

| `outcome` | 상태 | 운영자 조치 |
|---|---|---|
| `upgraded` | 갱신됨. 처음 상태(운영 또는 정지)로 돌아왔습니다. | 없음 |
| `rolled_back` | 갱신이 실패하거나 자료가 줄어서, 갱신 전 덤프에서 복원했습니다. 테넌트는 정지 상태입니다. | `differences`와 `detail`로 원인을 찾아 고친 뒤 `upgrade-cell --tenants T`를 다시 실행하고, 성공하면 `resume --tenant T`로 재개합니다. |
| `rollback_failed` | 갱신도 실패했고 복원도 실패했습니다. 정지 상태이고 데이터베이스가 없을 수 있습니다. | `backups --tenant T`로 갱신 전 덤프를 찾아 4.3절의 `restore`로 되살립니다. |
| `backup_failed` | 덤프를 만들지 못해 아무것도 바꾸지 않았고, 운영 중이던 테넌트는 다시 운영 상태입니다. | 덤프 실패 원인(디스크, `pg_dump` 경로)을 고치고 다시 실행합니다. |
| `upgraded_not_resumed` | 갱신은 됐으나 재개하지 못했습니다. | 원인을 보고 `resume --tenant T`를 실행합니다. |
| `failed` | 정지 또는 템플릿 갱신이 실패했습니다. 템플릿 실패이면 템플릿을 다시 만듭니다. | `detail`을 확인합니다. |
| `not_started` | 실패 한도에 닿아 이 테넌트는 시작하지 않았습니다. | 원인을 고친 뒤 `--tenants`로 남은 테넌트를 실행합니다. |
| `skipped` | 운영 중도 정지도 아닌 상태입니다(프로비저닝 중, 삭제됨 등). | 없음 |

한 테넌트의 실패가 다른 테넌트의 데이터베이스를 바꾸지 않습니다. 같은 셀의 모든 테넌트가 같은 코드를 실행하므로, 되돌린 테넌트는 새 코드와 맞지 않는 상태로 정지해 있습니다. 그래서 자동으로 재개하지 않고 운영자에게 남깁니다.

## 6. 모니터링

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli monitor --gateway-url http://127.0.0.1:8090
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli monitor --gateway-url http://127.0.0.1:8090 --format prometheus
```

JSON 또는 Prometheus 텍스트로 셀 상태와 경보를 출력합니다. 심각한 경보가 하나라도 있으면 종료 코드가 4입니다. 외부 모니터링 서비스에는 연결하지 않았으므로, 스케줄러가 이 명령을 부르고 출력 파일을 수집기가 읽는 방식으로 연결해야 합니다.

임계값 옵션은 `--provisioning-minutes`(기본 30), `--lease-grace-seconds`(60), `--budget-warn-ratio`(0.8), `--backup-max-age-hours`(36), `--restore-check-max-age-days`(7)입니다. 이 값들은 임시 기본값이며 정하는 것은 제품 책임자입니다.

| 코드 | 심각도 | 의미 | 조치 |
|---|---|---|---|
| `tenant_failed` | 심각 | 프로비저닝이 실패했습니다. | `show --tenant T`로 실패 사유를 확인합니다. |
| `tenant_database_missing` | 심각 | 운영 또는 정지 상태인 테넌트의 데이터베이스가 없습니다. | 4.3절. |
| `gateway_unreachable` | 심각 | 지정한 게이트웨이 주소가 연결을 받지 않습니다. | 게이트웨이 프로세스를 확인하고 다시 시작합니다. |
| `model_budget_exhausted` | 심각 | 월 모델 예산을 다 썼습니다. 게이트웨이가 이후 호출을 거절합니다. | `set-model-budget`으로 예산을 바꾸거나 다음 달을 기다립니다. |
| `restore_check_failed` | 심각 | 마지막 복원 시험이 실패했습니다. | `restore --test`로 다시 시험하고 차이 목록을 확인합니다. |
| `worker_serving_suspended_tenant` | 심각 | 정지한 테넌트의 임대를 작업기가 계속 쥐고 있습니다. | 작업기 프로세스를 멈춥니다. |
| `provisioning_stuck` | 경고 | 프로비저닝이 임계 시간을 넘겨 끝나지 않았습니다. 프로세스가 중단됐을 수 있습니다. | `show --tenant T`로 상태를 확인합니다. 중단된 프로비저닝을 `failed`로 바꾸는 절차는 아직 없습니다. |
| `deletion_unfinished` | 경고 | 삭제를 시작했으나 끝나지 않았습니다. | 같은 `delete` 명령을 다시 실행합니다. |
| `worker_lease_expired` | 경고 | 작업기가 임대를 갱신하지 않고 유예 시간이 지났습니다(실행기 지연). | 작업기 프로세스를 확인합니다. |
| `model_budget_near_limit`, `model_calls_rejected` | 경고 | 예산의 80% 이상을 썼거나, 이번 달에 거절된 호출이 있습니다. | 예산 변경 여부를 점주와 정합니다. |
| `backup_missing`, `backup_stale`, `restore_check_stale` | 경고 | 덤프가 없거나 오래됐거나, 최근 복원 시험이 없습니다. | `scheduled-backups --verify`. |
| `no_worker` | 정보 | 이 테넌트의 임대를 쥔 작업기가 한 번도 없었습니다. | 필요하면 작업기를 시작합니다. |

Odoo 안의 대기 실행 나이는 테넌트 데이터베이스를 직접 읽어야 해서 아직 감시하지 않습니다.

## 7. 사용량 내보내기

기존 제어 DB에서 제작 사용량과 기능 요청 목록을 쓰려면 `init-control`을 한 번 실행합니다. 갱신된 고객 환경에서 `issue-build-token --tenant <고객>`을 실행하면 제작 서비스 계정의 키와 제작 토큰이 준비됩니다. 명령 출력에는 토큰 값이 표시되지 않습니다.

`model-usage`와 `export-usage`에서 제작 정산액, 보류액, 거절 수와 포함 한도 초과액을 확인합니다. 제작 호출의 안전 상한은 운영 호출의 한도와 따로 적용합니다. 운영 서비스 등록과 시작은 운영 담당자가 확인한 뒤 수행합니다.

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli export-usage --period 2026-11 --format csv
```

월별로 테넌트마다 호출 수, 정산 금액, 보류 금액, 거절 수, 월 한도(micro USD)를 모델 호출 원장에서 읽어 냅니다. 호출이 없는 테넌트와 삭제된 테넌트도 포함합니다. `--period`를 생략하면 이번 달이고, 잘못된 형식이면 종료 코드 2입니다. 월 실행 횟수처럼 테넌트 데이터베이스 안에 있는 사용량은 내보내지 않습니다.

## 8. 보존과 파기

```bash
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli prune-backups --dry-run
.venv-smb-agent/Scripts/python.exe -m saas.infrastructure.cli prune-backups
```

기본 정책은 종류별로 최근 7개 또는 14일 이내의 백업을 지우지 않는 것입니다(`--keep-last`, `--keep-days`로 바꿉니다). 가장 최근 백업과, 정지 중인 테넌트의 정지 이후 백업은 어떤 경우에도 지우지 않습니다. 삭제된 테넌트의 백업은 삭제 30일 뒤에 모두 파기합니다(`--deleted-days`). 이 값들은 임시 기본값이며 정하는 것은 제품 책임자입니다. 파일을 먼저 지우고 기록을 나중에 지우므로, 중간에 실패하면 다음 실행이 같은 항목을 다시 시도합니다. 하나라도 지우지 못하면 종료 코드가 4입니다. 항상 `--dry-run`으로 목록을 먼저 확인합니다.

## 9. 측정한 시간

`phase6/e2e_operations.py`를 실제 PostgreSQL 18.4, 실제 `pg_dump`와 `pg_restore` 18.0, 실제 Odoo 서버 프로세스로 한 번 실행한 값입니다(기록: `phase6/result-e2e-operations.json`). 테넌트는 `starter` 플랜(설치 모듈 107개, 표 715개, 파일 저장소 약 150개와 10.9MB, 연락처 몇 건)입니다. 이 컴퓨터 한 대, 같은 로컬 클러스터에서 잰 값이므로 다른 환경의 약속 시간이 아닙니다. 복구 목표 시간은 제품 책임자가 정하는 값이며, 아직 정하지 않았습니다.

| 작업 | 측정값 | 포함한 것 |
|---|---|---|
| 운영 중인 테넌트의 `pg_dump` 백업 | 3.7초 | 덤프와 파일 저장소 압축, 매니페스트 작성. 결과 폴더 10.0MB. |
| 복원과 지문 비교 | 14.5초 | 새 DB 생성, `pg_restore`, 파일 풀기, 정확한 비교. |
| 복원한 DB를 Odoo로 읽기 | 4.0초 | Odoo 셸 시작, 연락처 수, 저장된 파일의 바이트, 모듈 수 읽기. |
| 일정 백업(테넌트 2개, 검증 포함) | 39.0초 | 덤프 2개와 임시 DB 복원·비교 2회. |
| 업그레이드 리허설 | 171.4초 | 템플릿 복사본 3개(모듈 107, 184, 237개)와 테넌트 복사본 3개. 테넌트 복사본 하나는 30.6~34.8초. |
| 테넌트 3개 롤아웃(1개 되돌림) | 94.9초 | 갱신에 성공한 테넌트는 정지부터 재개까지 26.2초와 27.3초. 되돌린 테넌트는 41.4초. |
| 데이터베이스 소실에서 읽을 수 있는 테넌트까지 | 33.1초 | DB를 지운 시점부터 경보 확인 2회, `restore` 명령(프로세스 시작 포함 28.0초), Odoo 읽기까지. 소실 직전에 새 덤프를 만들어 두었으므로 덤프 시점 이후의 자료 손실은 없습니다. |

갱신 중 테넌트는 정지 상태이므로 점주가 쓰지 못하는 시간이 있습니다. 위 값으로는 작은 테넌트 하나에 약 26초입니다. 롤아웃에서 정지 시간은 테넌트마다 따로 생기고, 한 번에 한 테넌트만 정지합니다.

## 10. 알려진 한계

- 복원은 테넌트 하나씩 합니다. PostgreSQL 클러스터 전체가 사라졌을 때 여러 테넌트를 순서대로 되살리는 절차는 만들지 않았고, 그 시간도 재지 않았습니다.
- 복원 시험은 같은 로컬 클러스터의 새 데이터베이스에만 했습니다. 다른 컴퓨터나 새 클러스터, 다른 PostgreSQL 버전으로 복원하는 것은 확인하지 못했습니다. 복원은 클러스터의 기본 로케일로 DB를 만듭니다.
- 덤프는 일관된 한 시점의 DB입니다. 파일 저장소는 그 직후에 압축하므로 같은 시점이 아닙니다. 운영 중에 Odoo가 지운 첨부 파일은 압축에서 빠지고, 매니페스트의 파일 수는 실제로 압축한 파일 수입니다.
- 백업 폴더는 같은 컴퓨터의 디스크이고, 암호화와 원격 복사는 없습니다. 덤프에는 테넌트의 자료가 모두 들어 있으므로 폴더의 접근 권한이 곧 자료의 보호 수준입니다.
- 일정 백업을 시작하려면 `services-render`로 정의를 만든 뒤 U15 승인과 설치가 필요합니다. 설치 전에는 테넌트를 만들고 36시간이 지나면 `backup_missing` 경보가, 마지막 덤프가 36시간보다 오래되면 `backup_stale` 경보가 나옵니다.
- 모니터링은 명령이 JSON과 Prometheus 텍스트를 내는 데까지입니다. 외부 모니터링 서비스에는 연결하지 않았습니다. Odoo 안의 대기 실행 나이와 월 실행 횟수는 감시하거나 내보내지 않습니다.
- 업그레이드는 우리 모듈의 `-u`만 다룹니다. Odoo 주 버전 업그레이드는 포함하지 않으며 위험 평가의 고정 비용 항목입니다. 롤아웃에서 템플릿을 제자리에서 갱신하는 단계는 실제 템플릿에 실행하지 않았고, 템플릿의 복사본에서만 확인했습니다. 지금의 `smb_os_tpl_*` 3개에는 5단계의 표(`smb_pack_effect`, `smb_pack_effect_receipt`)가 없습니다.
- 갱신 실패를 만드는 실험은 갱신 직후에 연락처 2건을 지우는 장치로 했습니다. 갱신이 실제로 일으키는 다른 종류의 실패(모듈 오류, 시간 초과)는 단위 시험의 가짜 실행기로만 확인했습니다.
- 되돌린 테넌트는 자동으로 재개하지 않습니다. 같은 셀의 다른 테넌트는 새 코드로 동작하므로, 원인을 고친 뒤 운영자가 다시 갱신하고 재개해야 합니다.
- 보존 기간(7개, 14일, 삭제 후 30일)과 경보 임계값은 임시 기본값입니다. 정하는 것은 제품 책임자입니다.
- `website`가 설치된 DB(Growth, Full 구성)에서 우리 모듈만 `-u`로 갱신하면, 그 모듈이 새 화면을 추가한 경우에 실패합니다. `website`가 `ir.ui.view`에 추가한 필수 열 `visibility` 때문이며, 2026-11-10에 Growth 템플릿의 복사본에서 확인했습니다. 이 경우에는 `upgrade-cell --module base`(전체 모듈 갱신)를 사용합니다. 같은 날 이 방법으로 템플릿 4개(Starter, Growth, Full, 최소 템플릿)를 복사본에서 먼저 갱신한 뒤 제자리에서 갱신했고, 982초가 걸렸습니다. 테넌트를 이 방법으로 갱신하는 시간은 재지 않았습니다.
- 패키지 명세로 만든 고객 환경의 생성, 변경, 실패 시 조치는 [패키지 구성 모델과 고객 환경 생성](../b2b-custom-package/01-package-model.md)의 7절에 있습니다. `upgrade-cell`은 요금제 템플릿과 함께 최소 템플릿 `smb_os_tpl_core`도 갱신합니다.
- 제공 workflow의 납품 순서, 예약 실행 서비스(`dev/smb_os/schedule_service.py`)의 실행 방법, 예약이 실행되지 않을 때의 확인 항목은 [제공 workflow의 게시, 설치, 예약 실행](../b2b-custom-package/02-delivered-workflow.md)의 7절에 있습니다. 화면이나 테이블을 변경한 뒤에는 템플릿 DB를 `upgrade-cell --module base`로 갱신해야 새 고객 환경에 반영됩니다. 2026-11-10에 템플릿 4개를 이 방법으로 2회 더 갱신했고, 각각 944초와 1,227초가 걸렸습니다.
- 고객 환경을 납품하는 순서와 인수 점검 명령(`acceptance`)의 판정, 점검 항목별 조치는 [납품 절차서](../b2b-custom-package/delivery-runbook.md)에 있습니다. 기존 제어 DB는 인수 점검을 사용하기 전에 `init-control`을 1회 실행해야 합니다.
- 공급자 인증 정보를 넣는 암호화 비밀 저장소(환경 변수 `SMB_OS_SECRET_KEY_FILE`, 명령 `secret-key-new`, `secrets-encrypt`, `secrets-rekey`)와 POS 연결 등록(`connector-register`), 첫 수집, 당일 주기 수집의 절차는 [납품 절차서](../b2b-custom-package/delivery-runbook.md)의 4.1~4.4절에 있습니다. 키 교체 절차는 같은 문서 4.1절의 '키 교체'에 있습니다. 키 파일을 잃으면 저장된 인증 정보를 읽을 수 없으므로 비밀 폴더와 다른 매체에 따로 백업해야 합니다. 템플릿 DB 4개를 `upgrade-cell --module base`로 1회 더 갱신했고 773초가 걸렸습니다(2026-11-10). 구현 결과는 [Connector 공통 규격, 반영 정책, 운영자 연결 등록, 주기 수집](../b2b-custom-package/04-connector-framework.md)에 있습니다.
- 셀(2026-11-11, 5단계): 명령은 옵션 `--cell`로 지정한 셀의 고객만 조회하고 변경하며, 생략하면 공유 셀입니다. `upgrade-cell`, `scheduled-backups`, `prune-backups`, `monitor`, `export-usage`, `list`는 셀마다 따로 실행합니다. 전용 셀의 `upgrade-cell`은 `--no-templates`가 필요하고, 고객 패키지의 전용 모듈을 요청한 모듈과 함께 갱신합니다. 전용 모듈이 `res.partner`나 `res.users`에 저장 필드를 추가하는 개정은 고객을 먼저 정지한 뒤 업그레이드합니다. 셀 기능을 추가하기 전에 만든 제어 DB는 `init-control`을 1회 실행해야 합니다. 절차는 [납품 절차서](../b2b-custom-package/delivery-runbook.md)의 3.1절, 구현 결과는 [커스터마이징 규칙과 전용 셀](../b2b-custom-package/05-customization.md)에 있습니다.
