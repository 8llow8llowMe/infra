# 격리 업로드 단건 검사

`scan_job.py`는 상품 서비스의 [검사 요청 봉투](https://github.com/8llow8llowMe/commerce-foundry/pull/1849) 한 건을 받아 MinIO 격리 객체를 내려받고 검사 결과를 JSON으로 출력한다. `kafka_worker.py`는 개발 환경의 요청을 소비하고 검사 결과 또는 DLT를 입력 오프셋과 함께 커밋한다.

## 실행 환경과 권한

- Linux x86 Worker 전용 호스트에서 하나의 작업 디렉터리에 동시에 한 건을 처리한다. 파일은 실행 계정만 접근하는 디렉터리에 임시 저장한다. 예상 바이트에 512 MiB 여유를 더해 디스크를 확인하고, 예상 길이를 넘기는 스트림은 중단한다.
- `quarantine-read-policy.json.example`의 버킷 이름을 해당 개발 격리 버킷으로 대체한다. Worker 전용 계정에 버킷 위치 조회와 `quarantine/*` 읽기만 부여한다. 기존 앱 자격증명과는 다른 값을 사용한다. [MinIO Client](https://github.com/minio/mc)
- 실행 계정 소유의 전용 mc 설정 디렉터리를 권한 `0700`으로 준비한다. 권한 `0600`인 `config.json`에 `quarantine` alias와 HTTPS 주소, 전용 자격증명을 둔다. 사설 CA는 이 디렉터리의 `certs/CAs/`에 둔다. 자격증명은 운영 비밀 저장 경로에서 공급한다.
- mc와 검사 이미지는 로컬에 먼저 준비한다. mc 컨테이너에 설정을 읽기 전용으로 연결한다. 검사 컨테이너는 네트워크를 차단하고 스테이징 파일과 확인된 ClamAV 스냅샷을 읽기 전용으로 연결한다. 두 컨테이너의 로그 저장을 끄고, Worker 결과에는 파일 본문과 자격증명을 넣지 않는다.

## 단건 실행

아래 명령은 저장소 루트에서 실행한다. 이미지와 설정 경로는 검증 환경 값으로 전달한다. `SCAN_LAB_IMAGE`는 [기존 실습 Dockerfile](../scan-lab/Dockerfile)로 빌드한 이미지다.

```bash
docker build --build-arg "SCAN_LAB_IMAGE=$SCAN_LAB_IMAGE" -t multipart-scan-worker:local \
  security-gateway/scan-worker

python3 security-gateway/scan-worker/scan_job.py \
  --workspace "$SCAN_WORKSPACE" --mc-config "$SCAN_MC_CONFIG" \
  --signatures "$SCAN_SIGNATURES" --bucket "$SCAN_BUCKET" --network "$SCAN_NETWORK" \
  --mc-image "$SCAN_MC_IMAGE" --scanner-image multipart-scan-worker:local < request.txt
```

`request.txt`는 Kafka 키, 탭, JSON 봉투, 줄바꿈 한 줄이다. 버킷과 접속 경로는 실행 환경 설정에서 정한다. 메시지에서 사용하는 객체 키는 세션 UUID에 대응하는 `quarantine/<UUID>`로 고정한다. 유효한 서명 DB를 내려받기 전과 검사 직전에 확인한다. [서명 갱신 절차](../scanner-signatures/README.md)

## 결과 처리

| 결정 | 의미 |
| --- | --- |
| `PASS` | 실제 바이트 수, MIME, ClamAV, 영상·이미지 디코딩을 통과했다. 결과에 검사한 바이트의 SHA-256을 기록한다. |
| `REJECT` | 메시지 계약, 크기, MIME, 미디어 정책 또는 검사 결과가 일치하지 않았다. 파일을 격리에 유지한다. |
| `RETRY` | 서명 부재·만료, 저장소 읽기 장애, 자원·시간 제한 또는 판독 불완전으로 판정할 수 없다. 파일을 격리에 유지한다. |

결과의 정책 버전은 현재 `1`이다. 이미지 형식은 JPEG·PNG·WebP, 영상은 MP4이며 앱과 같은 800 MiB·1 GiB 상한을 적용한다. 검사 단계는 단일 영상 스트림과 MP4의 오디오 스트림을 디코딩한다. 픽셀 상한은 4,000만, 입력 다운로드 기한은 150초, 검사 컨테이너 기한은 320초다. 앱은 검사한 바이트와 게시한 바이트가 일치함을 확인한 뒤 `READY`를 기록한다.

원본 MIME 확인과 ClamAV 검사를 통과한 정적 PNG에서 `ffprobe`가 단일 영상 스트림의 크기를 0×0으로 반환하면 내장 PNG 디코더로 원본을 검증한다. 기존 4,000만 픽셀 상한과 128 MiB 디코딩 메모리 예산을 적용하며, PNG 청크 구조와 CRC를 확인하고 실제 픽셀을 디코딩한다. 애니메이션 PNG는 기존 형식 정책에 따라 거부한다. 별도 환경변수는 필요 없다.

### 원본 버전을 지정하는 검사 요청

- 기존 `schemaVersion: 1` 요청은 같은 키의 기존 객체 조회를 사용한다. v1에 `payload.sourceVersionId`가 포함되면 유효하지 않은 요청으로 분류한다.
- `schemaVersion: 2` 요청은 같은 봉투와 세션 키를 사용하며 `payload.sourceVersionId`에 저장소의 완료 응답으로 확인한 MinIO 버전 UUID를 포함한다. 버전이 빠지거나 문자열 `null`이면 요청을 거부한다. Worker는 `mc cat --version-id`로 지정된 버전만 읽는다. 조회 실패나 버전 권한 부족은 기존 재시도와 DLT로 이어지며 최신 객체를 다시 읽는 경로는 없다. 격리 시험의 MinIO 릴리스에서는 기존 Worker 정책의 `s3:GetObject`로 버전을 조회했다. 배치 전 실제 Worker 계정의 유효 권한을 확인한다. [고정 mc의 버전 조회](https://github.com/minio/mc/blob/RELEASE.2025-08-13T08-35-41Z/cmd/cat-main.go#L215-L263) · [MinIO 객체 조회 인가](https://github.com/minio/minio/blob/RELEASE.2025-06-13T11-33-47Z/cmd/object-handlers.go#L357-L371)
- 유효한 v2 요청의 결과와 DLT는 `schemaVersion: 2`와 최상위 `sourceVersionId`를 포함한다. Kafka Worker는 단건 작업의 PASS·REJECT를 발행하기 전에 세션, 요청 ID, 원본 버전과 검사 정책 버전이 일치하는지 확인한다. 해석할 수 없는 요청의 DLT에는 검증되지 않은 값을 복사하지 않는다. 미디어 정책을 바꾸지 않았으므로 `policyVersion`은 기존 값으로 유지한다.
- 실제 v2 발행은 상품 서비스가 업로드 완료에서 확인한 버전을 세션·Outbox에 기록하고, v2 결과 소비와 승인 복사에서 같은 버전을 검증한 뒤에 시작한다. 완료 응답을 잃었을 때 최신 객체의 길이와 MIME만으로 버전을 소급 확정하면 교체 객체를 원본으로 기록할 수 있다. 근거가 없는 레거시 세션에는 버전을 채우지 않는다. Worker 호환 범위와 버전 권한을 먼저 배치한 뒤 상품 쪽 소비·발행을 순차 적용한다. 이전 Worker로 복구할 때에는 v2 발행을 먼저 중지하고 이미 발행된 v2 요청의 처리 계획을 확인한다. 현재 공유 dev의 버저닝, Worker 배치, 자동 정산은 이 변경으로 전환하지 않는다.

## 격리 시험 결과

2026-12-23 x86 백엔드에서 기존 스토리지와 같은 MinIO `RELEASE.2025-06-13T11-33-47Z`와 mc `RELEASE.2025-08-13T08-35-41Z`를 공식 태그의 소스로 빌드했다. 시험 전용 TLS, Docker 내부 네트워크, 새 버킷과 읽기 계정으로 검증했다. [MinIO 릴리스](https://github.com/minio/minio/releases/tag/RELEASE.2025-06-13T11-33-47Z) · [mc 릴리스](https://github.com/minio/mc/releases/tag/RELEASE.2025-08-13T08-35-41Z)

- 정상 PNG·MP4는 `PASS`였으며 결과의 SHA-256이 업로드한 원본과 일치했다.
- 세션과 다른 키, 크기 초과, MIME 불일치는 각각 `REJECT`였다. 서명 DB 부재, 객체 누락은 `RETRY`였다.
- 다른 접두사·버킷 읽기, 목록 조회, 쓰기, 삭제를 거부했다. 시험 전후 기존 컨테이너 16개의 ID와 이름이 일치했다.

2026-12-29 x86 후보 이미지에서 838,860,800바이트의 128×128 합성 PNG를 스캔했다. 동일 합성 파일에 대한 이전 스캐너의 결과는 `media-policy`였고, 후보 이미지에서 읽기 전용 ClamAV 서명 스냅숏으로 원본 전체와 디코딩을 검사한 결과는 52.4초에 `clean`이었다. 브라우저에서 업로드해 `READY`까지 확인하는 시험은 [전환 문서](../docs/multipart-rollout.md)에 남겨뒀다.

## 개발 환경 적용 계획

서비스, 서명 갱신 타이머, dev 권한 적용 및 복구 순서는 [상시 배치 절차](deploy/README.md)에 있다.

### Kafka 토픽과 계정

| 역할 | 개발 리소스 | Worker 권한 |
| --- | --- | --- |
| 요청 | `commerce-foundry.dev.product.multipart-upload-scan-requested` | 토픽 Read·Describe |
| 결과 | `commerce-foundry.dev.product.multipart-upload-scan-result` | 토픽 Write·Describe |
| DLT | `commerce-foundry.dev.product.multipart-upload-scan-requested.dlt` | 토픽 Write·Describe |
| 소비 그룹 | `commerce-foundry.dev.product.multipart-scan-worker` | 그룹 Read·Describe |
| 트랜잭션 | `commerce-foundry.dev.product.multipart-scan-worker.v1` | TransactionalId Write·Describe |

위 ACL은 정확한 리터럴 리소스에 부여한다. Kafka 전용 계정과 기존 dev MinIO 읽기 계정을 Worker 전용 Vault 공급 경로로 연결한다. 도입 전 결과 토픽을 선언하고 브로커에 만들며, 결과를 읽는 클라이언트는 `read_committed`를 사용한다. [Apache Kafka ACL](https://kafka.apache.org/43/security/authorization-and-acls/) · [Confluent 트랜잭션 API](https://docs.confluent.io/platform/current/clients/confluent-kafka-python/html/index.html)

### 실행과 검증

Linux x86-64의 glibc 2.28 이상, CPython 3.12 가상 환경에 해시를 고정한 Kafka 클라이언트를 설치한다. Kafka 설정은 실행 계정만 읽는 JSON 파일로 공급한다. 허용하는 키는 `bootstrap.servers`, `sasl.username`, `sasl.password`, `ssl.ca.location`이다. 연결에는 SASL_SSL, SCRAM-SHA-512, CA 및 호스트 이름 검증을 사용한다.

```bash
python -m pip install --only-binary=:all: --require-hashes -r security-gateway/scan-worker/requirements-kafka.txt
python security-gateway/scan-worker/kafka_worker.py \
  --workspace "$SCAN_WORKSPACE" --kafka-config "$SCAN_KAFKA_CONFIG" \
  --mc-config "$SCAN_MC_CONFIG" --signatures "$SCAN_SIGNATURES" \
  --bucket "$SCAN_BUCKET" --network "$SCAN_NETWORK" \
  --mc-image "$SCAN_MC_IMAGE" --scanner-image multipart-scan-worker:local
```

Worker는 한 호스트에서 한 인스턴스로 시작하며, 재시작 시 같은 전용 작업 디렉터리와 Kafka 트랜잭션 ID를 사용한다. SQLite는 입력 파티션별 처리 중 오프셋, 시도 횟수, 검사 판정을 저장한다. 컨테이너 실행을 시작하기 전에 횟수를 저장하며, 검사 중 중단된 시도도 한 건으로 계산한다. 재시도 가능한 요청의 총 시도는 최대 세 번이며 2초·4초 대기 후 재시도한다. 결과 또는 DLT와 다음 입력 오프셋을 한 Kafka 트랜잭션으로 커밋하고, 커밋이 끝난 뒤 SQLite의 해당 입력 상태를 정리한다.

검사 통과·거부는 결과 토픽에 세션 UUID 키로 발행한다. 결과에는 `sourceEventId`, `sessionId`, `policyVersion`, 판정과 사유가 들어가며, 통과한 경우에만 파일 해시·길이·MIME을 추가한다. 같은 소스 이벤트가 별도 Kafka 오프셋으로 다시 들어오면 결과를 다시 만들 수 있으므로 앱은 세션 UUID와 정책 버전으로 중복을 처리한다. DLT는 잘못된 봉투 또는 시도 소진을 기록하며 원본 토픽·파티션·오프셋과 정해진 사유 코드로 운영자가 보존 기간 안에 재조회할 수 있다.

로컬 Linux에서는 `PYTHONPATH=security-gateway/scan-lab python3 -B -m unittest discover -s security-gateway/scan-worker -p 'test_*.py'`를 실행한다. Kafka 시험은 세 토픽을 만들 수 있는 폐기용 Kafka 4.3.1 브로커와 동일한 루프백 네임스페이스에서 `SCAN_WORKER_ISOLATED_KAFKA=1`로 실행한다. 이 시험은 결과를 전송한 뒤 트랜잭션을 중단하고, `read_committed` 결과와 입력 오프셋이 함께 복구되는지 검사한다. 검사 응답을 제어해 정상 판정, 재시작 후 재시도 소진, 잘못된 이벤트와 유효한 거부 판정을 검증한다.

2026-12-23 x86 격리 브로커에서 단위 시험 7건과 Kafka 통합 시험 1건이 통과했다. 전송 뒤 트랜잭션을 취소했을 때 결과와 오프셋이 커밋되지 않았으며, 재기동 뒤 SQLite에 저장한 판정으로 처리했다. 요청 4건이 결과 2건과 DLT 2건으로 확정됐고, 최종 입력 오프셋은 4였다. 시험 전후 기존 컨테이너 16개의 ID와 이름이 일치했다.

공유 dev 적용은 R3 단계다. 먼저 기존 정책·ACL을 백업하고, dev 결과 토픽과 Worker 전용 계정·ACL·Vault 경로를 준비한다. 발행 플래그를 끈 상태에서 전용 격리 파일로 긍정·부정 권한과 트랜잭션을 확인한다. 중단 시 Worker를 멈추고 검사 이벤트 발행을 끈 뒤 전용 계정을 비활성화한다. SQLite, 격리 객체, Kafka 토픽과 오프셋은 보존한다. 앱의 결과 소비와 `READY` 전이는 [Infra #84](https://github.com/8llow8llowMe/infra/issues/84)에 남아 있다.
