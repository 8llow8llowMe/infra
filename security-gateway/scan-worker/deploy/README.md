# Commerce Foundry 개발 검사 Worker 배치

개발 Worker는 x86 백엔드에서 단일 systemd 서비스로 실행한다. 현재 Worker 후보 호스트는 CPython 3.12, systemd 255, Docker 29이며 가용 메모리 약 9.7 GiB와 디스크 약 773 GiB를 확인했다. 공유 Kafka의 브로커 3대는 healthy였다. 기존 MinIO HTTPS 헬스는 200이고 개발 상품 서비스의 검사 발행은 꺼져 있었다.

## 배치 구조

- `infra-dev-multipart-scan.service`는 Worker와 SQLite 체크포인트를 관리한다. 다운로드·검사 컨테이너에는 서비스 라벨을 붙인다. 중단 시 라벨과 작업 컨테이너 이름이 함께 맞는 컨테이너를 정리한다.
- `infra-dev-multipart-signatures.timer`는 매일 0·6·12·18시에 서명 갱신을 예약하고 최대 10분을 분산한다. Worker는 시작 시 서명 스냅샷을 확인한다. 검사 중 서명 DB가 유효하지 않으면 오프셋을 보존하고 해당 시도 횟수를 복원한 뒤 일시 중단한다.
- Worker의 호스트 계정은 `infra-dev-multipart-scan`이다. systemd가 Docker 그룹을 보조 그룹으로 부여하며 이 권한은 호스트 관리자에 준한다. 서비스 코드·가상환경·unit은 관리자만 변경할 수 있게 유지한다. 다운로드·검사 컨테이너에는 Docker 소켓을 연결하지 않는다.

## 적용 순서

공유 Kafka·MinIO·Vault와 서비스 계정을 다루므로 Infra 오케스트레이션의 R3 승인을 받은 뒤 적용한다.

1. x86 호스트에서 기존 unit·설정 유무와 여유 공간을 확인한다. Kafka에서 기존 토픽·ACL과 Worker SCRAM 계정 유무를, MinIO에서 기존 버킷 정책과 전용 계정 유무를, Vault에서 대상 항목 버전을 각각 접근 제한된 백업 경로에 기록한다. 기존 계정이나 권한이 발견되면 해당 변경의 소유자를 확인한다.
2. Kafka 관리 호스트에서 아래 선언으로 dev 결과 토픽을 등록한다. Worker 전용 SCRAM-SHA-512 계정은 `commerce-foundry-dev-multipart-scan-worker`로 생성하고, 새 계정의 ACL에는 스크립트의 리터럴 리소스만 적용한다. 생성용 비밀번호는 파일 또는 표준 입력으로 전달한다. [기존 Kafka SCRAM 적용 방식](../../../kafka/provision-commerce-foundry-access.sh)

```bash
sh kafka/scan-worker-dev-acls.sh plan
sh kafka/apply-commerce-foundry-topics.sh kafka-1 dev security-gateway/scan-worker/deploy/topics.dev.txt
sh kafka/scan-worker-dev-acls.sh grant kafka-1
```

3. 기존 dev 버킷에 별도 Worker MinIO 계정과 읽기 정책을 연결한다. Kafka와 MinIO 자격증명은 `kv/commerce-foundry/backend/dev/multipart-scan-worker`에 넣고 해당 항목에 한정된 접근으로 런타임 파일을 공급한다. 애플리케이션의 기존 dev 환경 항목, 배포 계정과 기존 버킷 정책을 배치 전후에 비교한다.
4. `/opt/infra-dev-multipart-scan/infra`에 검증된 커밋의 `security-gateway/`를 설치하고 같은 경로의 `venv`에 해시로 고정한 [Kafka 의존성](../requirements-kafka.txt)을 설치한다. 아래 빌드로 공식 mc 소스를 해시로 확인해 클라이언트 이미지를 준비한다. [MinIO Client 릴리스](https://github.com/minio/mc/releases/tag/RELEASE.2025-08-13T08-35-41Z)

```bash
docker build -f security-gateway/scan-worker/deploy/Dockerfile.mc \
  -t infra-multipart-scan-mc:20250813 security-gateway/scan-worker/deploy
```

5. 실행 계정과 Docker 네트워크를 준비하고 `worker.env.example`을 `/etc/infra-dev-multipart-scan/worker.env`로 설치한다. 빌드한 mc·검사 이미지의 검증된 참조 값을 넣는다. Kafka JSON과 MinIO 설정 디렉터리는 Worker 소유로 전달하며, 부모 런타임 디렉터리는 0700, 자격증명이 있는 JSON은 0600으로 설정한다. MinIO 설정 아래에 `share/`와 `certs/CAs/`를 Worker 소유의 0700으로 만든 뒤 설정 디렉터리를 읽기 전용으로 연결한다. 기존 MinIO HTTPS 엔드포인트를 사용한다.
6. 세 unit을 `/etc/systemd/system/`에 설치하고 `systemd-analyze verify`와 타이머 일정을 확인한다. 먼저 `infra-dev-multipart-signatures.service`를 실행해 서명 스냅샷을 확인한다. 이어 타이머와 Worker를 활성화한다. 상품 서비스의 검사 요청 발행은 꺼 둔 상태에서 합성 dev 객체로 통과·거부, DLT, 재시작 후 오프셋과 SQLite 복구를 검증한다. 기존 브로커와 상품 서비스의 health를 확인한다.

### 호스트에 ensurepip가 없을 때

관리자 소유의 배치 디렉터리에서 pip 없는 venv를 만들고, CPython 3.12 컨테이너를 한 번 실행해 고정된 wheel을 venv에 설치한다. 컨테이너의 마운트 범위는 의존성 파일과 대상 site-packages로 제한한다.

```bash
release=/opt/infra-dev-multipart-scan
python3 -m venv --without-pip "$release/venv"
site=$("$release/venv/bin/python" -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
requirements="$release/infra/security-gateway/scan-worker/requirements-kafka.txt"
docker run --rm --cpus 1 --memory 384m --pids-limit 80 \
  --mount "type=bind,src=$site,dst=/wheelhouse" \
  --mount "type=bind,src=$requirements,dst=/requirements.txt,readonly" \
  python:3.12-slim python -m pip install --only-binary=:all: --require-hashes \
    --no-cache-dir --target /wheelhouse -r /requirements.txt
"$release/venv/bin/python" -c 'import confluent_kafka; print(confluent_kafka.__version__)'
```

서명 스냅샷은 Docker 소켓에 접근하는 systemd 서비스 계정으로 확인한다. 별도로 검사할 때는 다음처럼 unit의 보조 그룹을 함께 지정한다.

```bash
sudo systemd-run --quiet --wait --collect \
  -p User=infra-dev-multipart-scan -p Group=infra-dev-multipart-scan -p SupplementaryGroups=docker \
  /usr/bin/python3 -B /opt/infra-dev-multipart-scan/infra/security-gateway/scanner-signatures/snapshot.py \
  check /var/lib/infra-dev-multipart-signatures
```

## 격리 검증 결과

- x86 호스트에서 임시 경로로 옮긴 unit의 `systemd-analyze verify`와 `systemd-analyze calendar`를 통과했다.
- 해시 고정 mc 이미지를 빌드하고 실행했다. Worker 소유 라벨과 작업 이름이 모두 일치하는 컨테이너만 정리되는 것을 확인했다.
- Kafka 4.3.1 격리 브로커의 StandardAuthorizer에서 Worker 리터럴 리소스 5개에 ACL을 부여·회수하고 별도 계정의 ACL이 유지되는 것을 확인했다.
- 요청 처리·서명 장애 이월 단위 시험 8건과 Kafka 트랜잭션 통합 시험 1건이 통과했다. 시험 종료 후 기존 컨테이너 16개의 ID와 이름이 일치했다.

## 공유 dev 적용 기록

2026-12-23에 `c94c277`을 x86 백엔드에 적용했다. 기존 공유 브로커 3대에 dev 결과 토픽 1개를 추가하고, Worker 전용 Kafka 및 MinIO 계정과 dev Vault 항목을 준비했다. 결과 토픽은 파티션 3개, 복제 3개, 보존 7일이며 전체 ISR을 확인했다. Worker 서비스와 서명 갱신 타이머는 활성화했고, 개발 상품 서비스의 검사 발행은 `false`로 확인했다.

- ClamAV 서명 스냅샷 daily 28220을 읽기 전용으로 검증했다.
- 합성 PNG 1건이 MinIO에서 검사기로 전달돼 원본과 SHA-256이 일치했고, Kafka 결과는 `PASS`였다. 요청 파티션의 커밋된 다음 오프셋이 1, lag는 0이었다. Worker 재시작 후 `read_committed` 기준 결과 1건과 DLT 0건을 확인했고 합성 객체를 정리했다.
- Worker MinIO 계정은 버킷 목록·다른 버킷 조회·쓰기·삭제에서 접근이 거부됐다. 기존 Kafka 브로커 3대와 개발 상품 서비스는 정상 상태를 확인했다.
- 복구 기록은 Kafka 호스트의 `~/backups/infra84-dev-c94c277/kafka/`, MinIO 호스트의 `~/backups/infra84-dev-c94c277/minio/`, Worker 호스트의 `/var/backups/infra84-dev-c94c277/`에 보관했다.

## 중단과 복구

1. 상품 서비스의 검사 요청 발행이 꺼져 있는지 확인한 뒤 Worker와 갱신 타이머를 중지한다.

```bash
sudo systemctl disable --now infra-dev-multipart-scan.service infra-dev-multipart-signatures.timer
sudo systemctl stop infra-dev-multipart-signatures.service
```

2. 신규 권한을 철회할 때는 백업과 대조한 뒤 `sh kafka/scan-worker-dev-acls.sh revoke kafka-1`로 선언된 Worker ACL을 제거한다. 새 SCRAM 자격증명과 읽기 전용 MinIO 계정을 비활성화하고 Worker 전용 Vault 세션을 철회한다. 기존 애플리케이션의 계정은 각 백업과 비교한다.
3. 격리 객체와 토픽, Kafka 오프셋, Worker SQLite를 보존한다. 이전 배포로 복구할 때는 기록한 버전의 코드·런타임 파일과 unit을 복원한 후 서명 상태를 다시 확인한다. `READY` 전이와 브라우저 검증은 [Infra #84](https://github.com/8llow8llowMe/infra/issues/84)에서 이어간다.
