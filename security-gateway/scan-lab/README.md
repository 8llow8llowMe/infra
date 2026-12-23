# 멀티파트 격리 검사 실습

[Infra #115](https://github.com/8llow8llowMe/infra/issues/115)의 검사 자원과 실패 경계를 확인한다. 실습 컨테이너에는 브로커, DB, Vault 또는 MinIO 접속 정보가 없다. 로컬에서 만든 정상 PNG·MP4는 MIME, 크기, 영상 스트림 메타데이터, 전체 디코딩과 ClamAV 검사를 거친다. 800 MiB·1 GiB 파일은 스캐너 처리량을 측정하는 합성 바이트이며 미디어 허용 경로에 넣지 않는다.

## 실습 실행

현재 운영 요청과 배포 부하를 확인한 x86 호스트에서 한 번에 한 실습만 실행한다. 별도 이미지와 스크래치를 사용한다. 바인드 입력은 검증 단계에서 읽기 전용으로 마운트한다. CPU 1개, 메모리와 스왑 합계 3584 MiB, PID 96개, 임시 파일시스템 128 MiB로 제한한다. 스크래치에 만드는 입력의 합은 약 1.8 GiB다. 실습 시작 전에 Docker 빌드 공간과 이 입력의 공간을 별도로 확보한다.

```bash
stage=$(mktemp -d)
image="infra-multipart-scan-lab:115-$(date +%s)"
base=docker.io/clamav/clamav@sha256:46eb6eaa5c37f92e472b9347090a5bb09f6d2ed57a0fce36af0843ddea98eddd
mkdir -m 700 "$stage/fixtures"
docker build --build-arg "CLAMAV_IMAGE=$base" -t "$image" security-gateway/scan-lab
common=(--rm --pull never --network none --read-only --cap-drop ALL
  --security-opt no-new-privileges:true --pids-limit 96 --cpus 1
  --memory 3584m --memory-swap 3584m --user "$(id -u):$(id -g)"
  --tmpfs /tmp:rw,noexec,nosuid,nodev,size=128m,mode=1777)
docker run "${common[@]}" --mount "type=bind,source=$stage/fixtures,target=/fixtures" "$image" prepare
docker run "${common[@]}" --mount "type=bind,source=$stage/fixtures,target=/fixtures,readonly" "$image" verify
```

정상 MIME·디코딩·스캔 시험과 크기·MIME·메타데이터 불일치, 파일 한도, 검사 기한을 각각 확인한다. 무해한 파일 끝 표식을 별도 실습 정책으로 찾아 입력 끝의 처리 여부도 확인한다. 스캔 종료 코드와 스캔 파일 수, 검사기가 보고한 입력 읽기량을 함께 확인한다. 실습 표식과 실습 DB는 운영 정책에 사용하지 않는다. [ClamAV 검사 방식](https://docs.clamav.net/manual/Usage/Scanning.html) · [ffprobe 문서](https://ffmpeg.org/ffprobe.html)

실습 마지막의 cgroup 메모리 피크·CPU 시간·I/O와 자식 프로세스의 최대 RSS는 컨테이너 누계다. 파일시스템 캐시를 비우지 않으므로 I/O는 해당 실행의 물리 디스크 처리량으로 일반화할 수 없다. 종료 시 이 실습에서 만든 스크래치와 태그만 걷어낸다.

## 실측 결과 · 2026-12-23

x86 백엔드 호스트의 저부하 시간에 위 예산으로 ClamAV 1.5.5와 이미지에 포함된 DB 28210을 실측했다. DB는 2026-12-13 판으로 검사기가 갱신 경고를 냈다. 결과는 검사 엔진의 파일 처리 범위와 자원 실측에 사용한다. 서명 탐지율과 장기 실행에 대한 검증은 최신 DB와 배치 설정으로 별도 수행한다.

| 시험 | 검사기 읽기량 | 기본 검사 | 파일 끝 표식 검사 |
| --- | ---: | ---: | ---: |
| 800 MiB 합성 파일 | 838,860,800 B | 80.50초 | 43.89초, 표식 검출 및 보류 |
| 1 GiB 합성 파일 | 1,073,741,824 B | 99.19초 | 53.77초, 표식 검출 및 보류 |

- 정상 PNG·MP4는 실제 디코딩과 검사에 통과했다. 크기·MIME·해상도 불일치, 파일 한도 초과, 검사 프로세스 시간 초과는 보류됐다. 한도 초과 사례에서도 읽기량은 전체 바이트로 보고됐다. 읽기량과 함께 종료 코드·한도 경보를 검사해야 한다.
- 실행 전체의 cgroup 메모리 피크는 2.92 GiB, 자식 프로세스 최대 RSS는 1.14 GiB, CPU 시간은 303.79초였다. cgroup은 각 장치 계층에 읽기 1.78 GiB와 쓰기 0 B를 보고했다. 장치 계층의 수치를 더하지 않는다. 시험 전 파일 생성 쓰기량은 이 수치에서 제외된다.
- 검사 프로세스가 실행 중인 별도 시험 컨테이너를 강제 중단해 종료 코드 137과 통과 판정 미출력을 확인했다. 시험 전후 기존 컨테이너 16개의 실행 상태와 healthy 4개를 확인했다. 호스트 가용 메모리는 전후 9.05 GiB와 8.95 GiB였다. 앱 상태 전이와 Kafka 재처리는 배치 단계에 남아 있다.

## 개발 배치 기준

- 격리 Prefix에서 가져온 버전의 크기와 체크섬을 먼저 검증하고, 전용 디스크의 예약량 안에서만 스테이징한다. 개발 첫 배치는 동시 작업 1개로 시작한다. 메모리, 임시 디스크, 작업·검사 타임아웃을 각각 제한한다. 최대 영상 길이·화소·허용 코덱은 상품 계약과 합의한다. 바이트 수만으로 디코딩 비용을 추정하지 않는다.
- 서명이 최신이고 기대한 DB가 정상 로딩된 경우에만 파일을 검사한다. [검증된 ClamAV 서명 스냅샷](../scanner-signatures/README.md)을 만들어 검사 컨테이너에 읽기 전용으로 연결한다. DB 만료, 검사의 부분 처리·기한 초과·프로세스 중단에는 격리를 유지한다. 재시도하는 장애와 사용자가 고쳐야 할 형식 위반을 분리한다.
- Kafka 원본과 DLT는 기존 네이밍을 따라 `commerce-foundry.<env>.product.multipart-upload-scan-requested`와 그 `.dlt`로 제안한다. 그룹은 `commerce-foundry.<env>.product.multipart-scan-worker`로 환경을 구분한다. 이벤트 계약이 머지된 뒤 공식 토픽 목록을 기준으로 등록한다. 중복 키는 업로드 ID와 검사 정책 버전을 사용한다. [Commerce Foundry Kafka 운영 가이드](../../kafka/README.md#공유-kafka의-commerce-foundry-환경-분리)
- MinIO Worker 계정은 자기 환경의 격리 Prefix 읽기, 승인 Prefix 쓰기와 복사 결과 확인만 허용한다. 격리 삭제와 만료 조각 abort는 별도 정리 계정에서 담당한다. 승인 복사와 검증 후에만 앱이 `READY`로 기록한다. 브로커나 Worker 장애를 사용자 다운로드 허용으로 신호하지 않는다.
- 검사 시간, 검사 오류·타임아웃·한도 초과, DB 나이, 큐 대기 시간·lag·DLT, 스테이징 파일시스템 여유량과 작업 동시성을 기록한다. 파일명, 객체 키, 서명 URL, 사용자 ID는 지표 라벨에 넣지 않는다. 상시 배치 전 운영 부하와 비교하고, 문제가 발생하면 컨슈머를 중지해 격리를 보존한다.

## dev Kafka 검사 요청 준비

- 기준은 [상품 서비스 검사 요청 계약](https://github.com/8llow8llowMe/commerce-foundry/pull/1849)이다. 토픽과 DLT는 `commerce-foundry.dev.product.multipart-upload-scan-requested` 및 `.dlt`이며, 각각 파티션 3개, 복제 3개, 보존 7일이다. 그룹은 `commerce-foundry.dev.product.multipart-scan-worker`다.
- Commerce Foundry의 `sh docker/kafka/create-topics.sh dev` 출력에서 두 줄을 검토한 후 기존 [환경별 토픽 적용 스크립트](../../kafka/apply-commerce-foundry-topics.sh)에 전달한다. 기존 dev 계정의 접두사 ACL과 현재 브로커 health를 확인하고, 적용 후 세 파티션 각각의 ISR 3개와 보존 설정을 확인한다. 기존 접두사 ACL이 원본·DLT 토픽과 그룹을 포함하면 ACL 추가 없이 진행한다.
- 2026-12-23 공유 Kafka에 dev 토픽 두 개를 등록했다. 적용 전 토픽과 관련 ACL은 Kafka 관리 호스트의 `~/backups/infra-20261223/kafka-multipart-scan-112841/`에 보존했다. 적용 후 두 토픽의 모든 ISR과 브로커 3대의 health를 확인했다. 상품 서비스 dev 자격증명으로 TLS 접속해 두 토픽의 메타데이터와 빈 오프셋을 조회했고, 같은 접속의 토픽 목록에 prod 토픽이 표시되지 않았다. 상품 서비스의 검사 요청 발행은 꺼진 상태에서 점검했다.
- 활성화 전 별도 제한 Worker 계정, MinIO 사설 객체 읽기, 결과 저장과 커밋 순서, 재시도·DLT를 함께 검증한다. 문제가 생기면 발행 플래그를 끄고 Worker를 중지한다. 토픽, 오프셋, 격리 객체는 보존한다.

## 격리 Kafka 전달 시험

x86 개발 검증 호스트에서 자원 여유를 확인한 후, 위 실습과 같은 스캐너 이미지 및 [유효한 ClamAV 서명 스냅샷](../scanner-signatures/README.md)을 준비한다. Kafka 이미지와 스캐너 이미지를 로컬에 준비한 뒤 아래 명령을 실행한다.

```bash
docker pull apache/kafka:4.3.1
bash security-gateway/scan-lab/run-kafka-handoff.sh infra-scan-lab:local "$HOME/.local/share/multipart-scanner-db"
```

브로커는 호스트 포트를 게시하지 않고 자체 loopback만 사용한다. 상품 서비스와 같은 키·봉투 형식의 합성 메시지 세 건을 실제 Kafka에 넣고 순서대로 소비한다. 정상 PNG는 디코딩과 악성코드 검사 통과, 길이 불일치는 `size`, 세션에 속하지 않는 객체 키는 `invalid-event`가 정상 결과다. 파일은 실습 중 만든 로컬 격리 디렉터리에서 읽는다. 시험은 임시 브로커와 파일을 정리하며, 상시 Worker의 MinIO 접근, 오프셋·재시도·DLT 처리와 `READY` 전이는 후속 검증 범위다.

2026-12-23 x86 백엔드에서 송수신 키와 본문이 바이트 단위로 일치했고, 최신 서명 스냅샷으로 `clean`, `size`, `invalid-event`를 각각 확인했다. 시험 전후 기존 컨테이너 16개의 ID와 이름이 일치했다.

실제 MinIO 격리 객체를 읽고 검사하는 실행 절차는 [격리 업로드 단건 검사](../scan-worker/README.md)에 있다.
