# Agentic SMB OS Linux Docker 검사

이 환경은 기존 Windows 개발 DB와 분리한 일회성 Odoo 모듈 검사 환경입니다. Docker의 제품 worker·운영 배포를 인수한 구성이 아닙니다. 실제 모델 시험은 기존 Windows Odoo·SDK 환경에서 수행합니다.

저장소 루트에서 다음을 실행합니다.

```powershell
./dev/smb_os/Test-Docker.ps1
```

`-Modules`에는 `custom_addons`에 있는 `agentic_smb` 제품 모듈 이름을 쉼표로 이어서 지정합니다. `agentic_smb`가 반드시 포함되어야 하며, 같은 이름을 여러 번 쓸 수 없습니다. 예를 들어 POS 판매와 코어를 함께 확인할 수 있습니다.

```powershell
./dev/smb_os/Test-Docker.ps1 -Modules 'agentic_smb,agentic_smb_pos_sales'
```

GitHub Actions의 `odoo-docker` 작업은 다음 명령으로 제품 모듈 세 개를 검사합니다. 실행 결과의 JSON은 Actions에 보관합니다.

```bash
docker compose -f dev/smb_os/docker/compose.yaml build test
docker compose -f dev/smb_os/docker/compose.yaml run --rm --env 'SMB_TEST_MODULES=agentic_smb,agentic_smb_replenishment,agentic_smb_pos_sales' test
```

스크립트는 고정한 Python 이미지와 소스의 Odoo 의존성으로 이미지를 만들고, 별도 PostgreSQL에서 실제 모듈 검사를 실행합니다. 종료 코드 0만으로 성공시키지 않으며 검사 수·실패·오류·검사 전후 source fingerprint를 확인합니다. 새 검사 로그와 JSON은 `.local/smb-os/i5/docker-output/`에 남깁니다. I5 화면에는 해당 JSON을 등록합니다.

구성은 [compose.yaml](compose.yaml), 이미지는 [Dockerfile](Dockerfile), 실제 검사와 판정은 [run_tests.py](run_tests.py)입니다. build context는 [Dockerfile.dockerignore](Dockerfile.dockerignore)로 의존성 파일만 포함합니다. 런타임은 비관리자 사용자와 읽기 전용 코드·파일시스템, 별도 내부 네트워크·DB/data volume을 사용합니다. 호스트 포트·Docker socket·API 키·기존 `.local` DB/비밀 폴더를 연결하지 않습니다. 쓰기 가능한 호스트 경로는 이번 검사의 출력 폴더입니다.

프로젝트 이름은 `agentic-smb-i5`입니다. 기존 다른 프로젝트 컨테이너를 멈추거나 변경하지 않습니다. 검사 컨테이너는 종료 후 삭제되고 이번 프로젝트의 DB와 volume은 남습니다.

```powershell
docker compose -f dev/smb_os/docker/compose.yaml ps
docker compose -f dev/smb_os/docker/compose.yaml stop db
```

마지막 명령은 이 검사용 DB만 멈추고 데이터를 보존합니다. 다음 검사는 DB를 다시 시작합니다. 기존 Windows `smb_os_dev`, `smb_os_test`, runtime DB와 API 키는 이 환경에 복사하지 않습니다.

베이스 이미지 digest와 실제 설치 의존성·로그는 [I5 검증 기록](../../../docs/implementation/agentic-smb-os/verification-i5.json)에 기록합니다. Odoo 원본 requirements의 일부 전이 의존성은 고정되지 않았으므로 완전한 재빌드 동일성을 보장하지 않습니다. 이번에 실행한 이미지의 ID·설치 목록과 실제 검사 결과를 구분해 사용합니다.
