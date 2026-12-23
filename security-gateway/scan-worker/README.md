# 격리 업로드 단건 검사

`scan_job.py`는 상품 서비스의 [검사 요청 봉투](https://github.com/8llow8llowMe/commerce-foundry/pull/1849) 한 건을 받아 MinIO 격리 객체를 내려받고 검사 결과를 JSON으로 출력한다. Kafka 소비 루프, 오프셋 커밋, DLT 발행, 앱 상태 갱신은 각각 결과를 사용하는 단계에서 연동한다.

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

결과의 정책 버전은 현재 `1`이다. 이미지 형식은 JPEG·PNG·WebP, 영상은 MP4이며 앱과 같은 800 MiB·1 GiB 상한을 적용한다. 검사 단계는 단일 영상 스트림과 MP4의 오디오 스트림을 디코딩한다. 픽셀 상한은 4,000만, 입력 다운로드 기한은 150초, 검사 컨테이너 기한은 320초다. 다음 Kafka 연동은 세션과 정책 버전으로 결과를 중복 처리하고, 결과 또는 DLT를 확정한 뒤 오프셋을 커밋해야 한다. 앱은 검사한 바이트와 게시한 바이트가 일치함을 확인한 뒤 `READY`를 기록한다.

## 격리 시험 결과

2026-12-23 x86 백엔드에서 기존 스토리지와 같은 MinIO `RELEASE.2025-06-13T11-33-47Z`와 mc `RELEASE.2025-08-13T08-35-41Z`를 공식 태그의 소스로 빌드했다. 시험 전용 TLS, Docker 내부 네트워크, 새 버킷과 읽기 계정으로 검증했다. [MinIO 릴리스](https://github.com/minio/minio/releases/tag/RELEASE.2025-06-13T11-33-47Z) · [mc 릴리스](https://github.com/minio/mc/releases/tag/RELEASE.2025-08-13T08-35-41Z)

- 정상 PNG·MP4는 `PASS`였으며 결과의 SHA-256이 업로드한 원본과 일치했다.
- 세션과 다른 키, 크기 초과, MIME 불일치는 각각 `REJECT`였다. 서명 DB 부재, 객체 누락은 `RETRY`였다.
- 다른 접두사·버킷 읽기, 목록 조회, 쓰기, 삭제를 거부했다. 시험 전후 기존 컨테이너 16개의 ID와 이름이 일치했다.

## 개발 환경 적용 계획

공유 환경에 붙일 때 개발 환경 전용 MinIO 읽기 정책, Worker Kafka 계정·정확한 토픽과 그룹 ACL, Vault 공급 경로를 검토하고 순서대로 적용한다. 적용 전 대상 정책과 ACL을 기록한다. 중단 시 Worker를 멈추고 검사 이벤트 발행을 끈 뒤 전용 계정을 비활성화한다. 격리 객체, Kafka 토픽과 오프셋은 보존한다. 진행 상태는 [Infra #84](https://github.com/8llow8llowMe/infra/issues/84)에 기록한다.
