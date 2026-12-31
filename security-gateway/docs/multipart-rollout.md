# 멀티파트 개발 연결과 운영 활성화 절차

개발 버킷에서 파일 전송과 격리를 검증한 뒤 운영 활성화를 별도로 승인한다. [격리 실측](https://github.com/8llow8llowMe/infra/pull/109) · [앱과 Worker 계약](multipart-application-contract.md) · [운영 인그레스 전환](ingress-cutover-checklist.md)

## 2026-12-22 개발 준비 결과

- storage와 backend-1의 Infra 체크아웃에 #109를 동기화했다. backend-1의 실습용 배포 파일에 반영한 뒤 Compose 설정과 기존 lab HTTPS 헬스를 확인했다. storage의 Nginx 구문 검사도 통과했다.
- 개발 전용 비공개 격리 버킷과 계정을 준비하고 기존 dev Vault 경로에 서버용 연결 값을 등록했다. backend-1에서 TLS를 검증한 뒤 멀티파트 생성·조회·중단, 격리 접두어 밖 쓰기와 익명 목록 조회 거부를 확인했다. 검증에 쓴 임시 세션은 중단했다.
- 업로드용 게이트웨이 주소·CORS와 어드민 브라우저 구현을 연결한 뒤 발급을 켤 수 있다. 두 플래그는 현재 `false`다. [작업 기록 #110](https://github.com/8llow8llowMe/infra/issues/110)

## 개발 연결

1. 제품 DB에서 멀티파트 세션과 quota 테이블의 DDL을 대조하고 `product.multipart_upload_quota`의 기준 행 `id=1`을 확인한다. 개발 배포 프로파일은 전용 개발 Vault 경로의 DB를 사용해야 한다.
2. 이름이 환경을 드러내는 비공개 격리 버킷과 전용 앱 계정을 사용한다. 앱 계정은 해당 버킷의 `ListBucket`과 `ListBucketMultipartUploads`, `quarantine/*`의 `PutObject`, `GetObject`, `ListMultipartUploadParts`, `AbortMultipartUpload` 권한을 갖는다. `GetObject`는 서버 HEAD 검증에 사용한다. 다른 버킷과 다른 접두어의 쓰기, 익명 목록 조회는 거부한다. [S3 작업별 권한](https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-with-s3-policy-actions.html)
3. 기존 `kv/commerce-foundry/backend/dev/env`에 `MULTIPART_UPLOAD_ENDPOINT`, `MULTIPART_UPLOAD_REGION`, `MULTIPART_UPLOAD_BUCKET`, `MULTIPART_UPLOAD_ACCESS_KEY`, `MULTIPART_UPLOAD_SECRET_KEY`를 연결한다. 서버 직접 호출은 인증서가 검증되는 저장소 주소를 사용한다. Vault 업데이트는 KV v2의 CAS 병합으로 수행하고 수정 직전의 버전 번호와 변경한 키 이름을 기록한다. 실제 시크릿 값은 Vault에 둔다. [Vault KV v2](https://developer.hashicorp.com/vault/api-docs/secret/kv/kv-v2)
4. 개발용 업로드 호스트에서 HTTPS·SNI와 게이트웨이 경로를 먼저 검증한다. 기존 스토리지 호스트의 조회용 CORS와 실습용 루프백 리스너를 개발 브라우저의 업로드 엔드포인트로 사용하지 않는다. 승인된 어드민 Origin의 PUT·OPTIONS, `ETag` 노출, 최대 32 MiB, 실제 클라이언트 IP 차단과 서명 Host·경로·쿼리 보존을 확인한 뒤 `MULTIPART_UPLOAD_PRESIGN_ENDPOINT`를 넣는다.
5. dev `MULTIPART_UPLOAD_ENABLED`를 켜고 스토리지·DB와 기존 단일 PUT 동작을 확인한다. 브라우저는 제어 요청을 어드민 BFF에 보내고 조각 바이트를 서명 주소에 직접 전송한다. 브라우저 연동이 준비되면 `MULTIPART_UPLOAD_ISSUE_ENABLED`를 켠다. 같은 파일을 다시 선택해 조각 조회 결과의 크기·SHA-256을 맞춘 뒤 누락된 조각만 재전송한다.

통과 기준은 실제 어드민에서 권한이 있는 사용자가 800 MiB 이미지·1 GiB 영상을 각각 전송하고, 중단을 재현한 뒤 누락 조각만 재시도해 완료하는 것이다. 격리 객체의 익명 접근 차단, 다른 어드민 세션 접근 거부, 취소 후 예약량 반환과 기존 업로드 회귀까지 확인한다. 합성 바이트 실측과 정상 미디어 검증 결과를 구분한다. [브라우저 CORS](https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/CORS)

## 개발 업로드의 사설 TLS 경로

브라우저는 개발 업로드 주소의 인증서를 검증하고, backend-1 게이트웨이는 storage의 사설 TLS 인증서를 검증한다. 서명에 포함된 HTTP Host는 포트까지 보존하며 TLS SNI에는 사설 업스트림 인증서의 SAN 이름을 지정한다. `proxy_pass`는 고정 HTTPS 업스트림에 URI 없이 연결하고, `proxy_ssl_server_name on`, `proxy_ssl_verify on`, 읽기 전용 CA 번들을 사용한다. 기존 공개 MinIO 가상 호스트는 해당 가상 호스트와 다른 HTTP Host를 받으면 307을 반환했으므로 업로드 조각은 전용 사설 리스너에 연결한다. 서버 제어 API는 검증된 현재 스토리지 엔드포인트를 사용할 수 있다. [OpenResty의 Nginx 업스트림 TLS 지시어](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_ssl_name)

동일 호스트 실습은 MinIO Community의 기본 HTTPS 기능으로 테스트한다. 호스트 간 개발 연결은 [storage의 별도 mTLS 릴레이](../storage-relay/README.md)를 사용한다. 사설 주소에서 backend-1 클라이언트 인증서와 송신지만 허용하고, 상시 적용 전에 호스트 방화벽에서도 같은 연결 범위를 확인한다. 릴레이에서 전용 인증서로 TLS를 종료하고 같은 호스트 Docker 내부에서 MinIO의 기존 API에 연결한다.

- **인증서 갱신** 사설 인증서 발급 시 사설 DNS 이름을 SAN에 넣는다. 릴레이에는 체인과 전용 키를 두고 게이트웨이에는 신뢰 CA만 읽기 전용으로 전달한다. CA 교체 시 이전·새 CA를 함께 신뢰하도록 먼저 적용하고 인증서를 교체한 뒤, 검증과 관찰 기간을 거쳐 이전 CA를 제거한다. 만료 시각과 인증서 검증 실패를 감시한다.
- **전환 검사** 변경 전 릴레이·방화벽·인증서·게이트웨이 설정과 Vault 버전을 백업한다. 허용 네트워크에서 정상이면서 다른 접근 경로가 닫혀 있는지, 올바른 SNI와 승인된 Origin으로 32 MiB 조각 PUT 및 ETag를 받는지 확인한다. 게이트웨이는 TLS 검증 실패를 502로 반환하고 업스트림 타임아웃도 오류로 처리한다. 호스트 사이의 데이터 경로에 검증된 TLS를 요구한다.
- **중단과 복구** 새 서명 발급을 먼저 중지하고 이전 릴레이와 게이트웨이 설정으로 복구한다. 설정 검사 후 해당 컴포넌트만 다시 로드한다. 기존 인증서와 CA로 조각 연결, 기존 업로드 및 앱 헬스를 확인한다. 이미 시작한 세션은 서버에서 계속 조회·취소할 수 있도록 스토리지 계정과 데이터를 보존한다.

### 기존 MinIO 주소로 개발 브라우저 연결

1. 브라우저는 기존 `https://minio.8llow8llowme.com`을 사용한다. 기존 외부 TLS 인증서·DNS·포트포워딩을 재사용한다. storage Nginx의 기존 MinIO TLS 가상 호스트에서 개발 격리 버킷의 UUID 경로 중 `PUT`과 브라우저의 `OPTIONS`만 backend-1의 전용 HTTPS 리스너로 보낸다. 기존 공개 객체 조회·단일 PUT과 멀티파트 생성·목록·완료·취소는 현재 MinIO 경로를 사용한다. [라우팅 설정 예시](../storage-relay/README.md#기존-minio-주소-재사용)
2. [backend-1의 사설 리스너](multipart-private-gateway.md)는 storage의 사설 주소와 전용 클라이언트 인증서를 요구한다. storage가 덮어쓴 실제 클라이언트 IP 헤더를 신뢰하도록 구성하고, 조각의 Bouncer·CORS·요청 한도와 서명 Host·경로·쿼리 보존을 검증한다. 조각은 storage의 사설 mTLS 릴레이로 전달한다.
3. [사설 인증서·방화벽·systemd 배치](multipart-private-deployment.md)를 완료한 뒤 공유 Nginx 적용으로 넘어간다. Nginx 설정과 Vault 버전을 기록하고 변경 대상 파일을 백업한다. 기존 단일 PUT·조회 및 서버 제어 API를 먼저 확인한다. `nginx -t`를 통과한 뒤 reload하고 기존 HTTPS 헬스, 허용 Origin의 OPTIONS·ETag, 서명 조각 PUT을 확인한다. 이때 개발 Vault의 `MULTIPART_UPLOAD_PRESIGN_ENDPOINT`에 기존 MinIO 주소를 설정한다. 개발 제품 서비스와 어드민을 배포한 뒤 실제 개발 어드민에서 업로드·재개·취소를 검증한다.
4. 실패 시 새 서명 발급을 먼저 끈다. `.multipart-ingress/minio/vhost.conf`를 먼저 비활성화하고 `.multipart-ingress/maps/dispatch.conf`를 비활성화한 뒤 `nginx -t`를 거쳐 reload한다. 적용 중 원본 복구가 필요하면 Nginx 바인드 마운트 파일의 inode를 유지하면서 백업 내용을 덮어쓴다. 기존 HTTPS 헬스·단일 PUT·조회와 진행 중인 세션의 조회·취소를 재확인한다.

### 2026-12-22 공개 분기 적용 결과

- 기존 MinIO 도메인의 HTTPS 가상 호스트에 개발 격리 버킷의 UUID 경로 분기를 적용했다. `nginx -t` 후 공유 Nginx를 reload했다. 적용 전 설정은 storage의 `/var/backups/infra-112-public-20261222T084834/`에 보관했다.
- 공개 MinIO HTTPS 헬스는 200이었다. 개발 버킷의 기존 서명 단일 PUT·CORS·GET을 reload 전후 모두 확인했다. 새 조각 경로는 승인된 Origin의 OPTIONS 204·ETag, 비허용 Origin의 403, 서명된 32 MiB 조각의 원격 크기·ETag·SHA-256을 검증했다. 테스트 업로드와 객체는 정리했다.
- Vault 개발 백엔드 KV v10에서 `MULTIPART_UPLOAD_PRESIGN_ENDPOINT`만 기존 MinIO HTTPS 주소로 추가해 v11을 확인했다. 앱 발급 플래그와 어드민 검증 화면의 런타임 플래그는 꺼져 있다. 개발 컨테이너 설정을 반영한 뒤 실제 브라우저의 대용량 업로드와 재개를 검증한다.

## 개발 검사 결과 소비 활성화

[Commerce Foundry PR #1947](https://github.com/8llow8llowMe/commerce-foundry/pull/1947)의 승인 상태는 비공개 승인본을 검증한 뒤에만 기록된다. [dev 상품 서비스 자격증명 작업](https://github.com/8llow8llowMe/commerce-foundry/issues/1948)과 아래 권한 변경을 적용한 뒤 브라우저에서 이 경로를 검증한다.

2026-12-29 점검에서 공유 Kafka 브로커 세 대와 dev 상품 서비스는 정상 상태였다. 공유 dev Kafka 계정에 검사 요청·결과 토픽의 `Write` 권한이 있었으며 결과 토픽의 Worker 전용 `Write`도 확인했다. 누락된 dev 결과 DLT 한 개를 추가하고 파티션 3개, 복제 3, 보존 7일, 모든 ISR 동기화 및 기존 검사 토픽을 확인했다. Kafka 관리 호스트의 `~/backups/infra84-dev-result-dlt.QDcFGp/`에 적용 전후 상태를 보관했다. 검사 플래그는 권한 분리와 아래 검증 이후 활성화한다.

같은 날 dev 상품 컨테이너의 실제 DB 연결 대상과 main-server의 개발 DB를 대조한 뒤 PR #1947의 DDL을 적용했다. 검사 컬럼 6개가 NULL을 허용하는지, `scan_status` 제약과 quota 시작 행이 유효한지, PostgreSQL 헬스가 정상인지 확인했다. 적용 전후 테이블 스키마와 적용 SQL은 main-server의 `~/backups/infra84-dev-scan-ddl.JX27zj/`에 보관했다.

### 준비 및 순서

1. dev 검사 요청·결과 플래그를 끈 상태에서 Kafka의 정보, Vault KV 버전, dev DB의 스키마와 MinIO 앱 정책을 접근 제한된 백업 경로에 남긴다. dev 전용 DB인지 확인하고 [PR #1947의 DDL](https://github.com/8llow8llowMe/commerce-foundry/pull/1947)을 적용한다. 앱을 롤백해도 nullable 컬럼과 시험 데이터를 보존한다.
2. 관리 리스너에서 Commerce Foundry [dev 토픽 목록](../../kafka/README.md#공유-kafka의-commerce-foundry-환경-분리)을 대조해 요청·결과 토픽과 각각의 DLT를 확인한다. `sh kafka/scan-product-dev-acls.sh audit kafka-1`로 리터럴·접두사·와일드카드 ACL을 모두 확인한다. 허가되지 않은 주체의 접근 규칙이나 기존 앱 전용 계정을 발견하면 권한과 소유자를 확인한다.
3. 상품 서비스 전용 SCRAM-SHA-512 계정 `commerce-foundry-dev-product-service`를 Kafka 관리 리스너에서 준비한다. [기존 SCRAM 등록 방식](../../kafka/provision-commerce-foundry-access.sh)대로 권한이 0600인 파일 또는 표준 입력으로 비밀번호를 전달한다. `sh kafka/scan-product-dev-acls.sh grant kafka-1`으로 앱의 검사 결과 구독·DLT와 기존 주문 재고·탈퇴·마케팅 권한을 리터럴로 부여한다.
4. 기존 `kv/commerce-foundry/backend/dev/env`에 `PRODUCT_DEV_KAFKA_SASL_USERNAME`과 `PRODUCT_DEV_KAFKA_SASL_PASSWORD`를 같은 KV v2 CAS 변경으로 저장한다. dev 상품 서비스를 스캔 플래그가 꺼진 상태로 재배포하고 health, 기존 토픽 접근 및 컨슈머 그룹을 확인한다. 공용 dev 자격증명은 다른 서비스에서 계속 사용한다.
5. [상품 앱의 승인 경로 정책](../scan-worker/approved-product-policy.json.example)에 기존 **dev 격리 버킷 이름**을 넣는다. storage에서 기존 앱 MinIO 계정에 추가 정책으로 연결한다. 기존 격리 part·완료 권한을 보존하고 Worker의 읽기 전용 정책은 유지한다. 실제 앱 계정으로 미존재 승인 키의 HEAD가 404인지 확인하고, 조건부 COPY와 스트리밍 GET을 검증한다. Worker의 승인 위치 접근 거부, 두 위치의 익명 GET 403, 객체 버저닝·디스크 여유도 확인한다.
6. 전용 계정 확인 후 `sh kafka/scan-product-dev-acls.sh enforce kafka-1`로 공유 dev 계정의 해당 요청·결과 토픽과 DLT에 `Read`·`Write`를 거부한다. 같은 계정이 Worker·결과 소비 그룹에 들어가지 못하도록 두 그룹에만 `Read`를 거부한다. 다른 dev ACL과 prod는 그대로 둔다. 감사 명령을 재실행하고, 승인된 관리 환경에서 각 주체의 토픽·그룹 인가를 검증한다. 상품 서비스의 요청 발행과 결과 구독, Worker의 요청 구독과 결과 발행, 공유 dev 계정의 검사 접근 거부를 확인한다. 결과 소비를 먼저 켜고 기존 결과 레코드 처리와 오프셋을 확인한 뒤 발행을 켠다.
7. 실제 dev 어드민에서 정상 PNG·MP4의 업로드와 `scanStatus=READY`, 타인 세션 조회 거부, 승인본 익명 403을 확인한다. 허용하지 않는 파일, 중단·재개, 검사 결과 재전달, 800 MiB·1 GiB의 실측과 기존 단일 PUT 동작을 기록한다.

### 2026-12-29 dev 활성화와 대용량 재검증

Jenkins 상품 서비스 dev 빌드 #272에서 전용 Kafka 계정으로 배포한 뒤 공유 dev 계정의 검사 토픽·그룹 권한을 제한했다. Kafka 결과 소비와 요청 발행을 차례로 활성화했다. 소형 정상 PNG·MP4는 `READY`, 손상 PNG는 `REJECTED`였고 익명 격리·승인 객체 조회는 403이었다. [dev 전환 및 검증 기록](https://github.com/8llow8llowMe/infra/issues/84#issuecomment-8171336855)

대용량 재검증은 한 번에 파일 한 개로 진행했다. 브라우저 시험 전 dev 테스트 계정의 3 GiB quota 중 약 1.78 GiB를 기존 세션이 사용하고 있었다. 1 GiB는 dev 브라우저에서 전송하고 800 MiB는 같은 스캐너 이미지와 읽기 전용 서명 스냅숏을 사용하는 격리 컨테이너에서 확인했다.

- **1 GiB MP4.** 64×64, 1초 무음 영상에 free-space 박스로 전송 바이트를 맞췄다. 32개 조각 중 두 번째 조각을 중단한 뒤 첫 번째 조각을 다시 보내지 않고 재개했다. 브라우저 전송·조립은 280초, 조립 완료 후 `READY`까지는 246초였다. DB 승인 SHA-256은 합성 원본과 일치했고 격리·승인 경로 익명 조회는 403이었다. 검사 요청·결과 DLT는 0건, dev 상품은 재시작 0회 및 healthy였다. [미디어 컨테이너의 free-space 구조](https://developer.apple.com/documentation/quicktime-file-format/skip_atom)
- **800 MiB 정적 PNG.** 128×128 PNG의 보조 청크로 용량을 맞춘 합성 파일이 약 52초 뒤 `media-policy`로 거부됐다. 같은 픽셀의 소형 PNG는 `ffprobe`에서 128×128로 읽혔다. 800 MiB 파일은 프로브가 종료 코드 0을 반환했지만 크기가 0×0이었다. 800 MiB APNG 후보도 MIME 판정 단계에서 거부됐다. 같은 형식의 소형 대조군은 `image/apng`로 식별된다. 800 MiB 이미지의 승인 기준은 지원할 대표 이미지와 디코더 동작을 확인한 뒤 확정한다. [PNG 청크 명세](https://www.w3.org/TR/png-3/)

후속 후보 스캐너는 같은 800 MiB 정적 PNG 원본을 52.4초에 `clean`으로 판정했다. dev Worker에 #131의 이미지 `13d92f0`을 적용하고 Worker와 서명 갱신 타이머가 실행 중임을 확인했다. [dev 배포 기록](https://github.com/8llow8llowMe/infra/issues/84#issuecomment-8174347163)

### 동일 릴리스의 브라우저 재검증

1. dev 상품 컨테이너의 이름·헬스, Worker의 검사 이미지 태그, 업로드·발급·검사 요청·결과 소비 플래그를 확인한다. 사용자별 예약량과 환경 합계도 확인한다. 2026-12-29 dev DB 조회에서 시험 계정 예약량은 2,848 MiB, 한도는 3,072 MiB였다. 추가 800 MiB 요청은 세션 생성 단계에서 HTTP 409였다.
2. 재시험은 검증된 별도 시험 계정이나 한시적인 dev 한도로 진행한다. 한도를 바꿀 때에는 기존 Vault 키의 존재 여부와 KV 버전을 기록하고 `kv/commerce-foundry/backend/dev/env`에서 `MULTIPART_UPLOAD_OWNER_MAX_BYTES` 한 키만 CAS로 바꾼다. Jenkins 상품 서비스 `develop` 잡에서 기존에 검증한 SHA를 고정해 배포한다. 시험 성공 여부와 관계없이 키를 원래 상태로 복원하고 같은 SHA로 재배포한 뒤 컨테이너 한도와 헬스를 대조한다.
3. dev 어드민의 `/displays/multipart-lab`에서 838,860,800바이트의 정적 PNG를 새 세션으로 시작한다. 32 MiB 조각 25개와 완료 응답 `UPLOADED`, 같은 세션 조회의 `scanStatus=READY`를 기록한다. 승인 DB 해시와 원본 SHA-256을 맞추고 익명 접근과 같은 완료 요청의 재전송 결과를 확인한다. 검증 화면의 승인 상태는 세션 조회 응답으로 확인한다. 전시 미리보기 연결은 별도 기능이다. [상품 업로드 계약](https://github.com/8llow8llowMe/commerce-foundry/blob/develop/backend/docs/display-media-upload-guide.md)

2026-12-29 상품 서비스 커밋 `3b5119e34`와 Worker 이미지 `13d92f0`으로 재검증했다.

- dev 상품 Jenkins 빌드 #275에서 4 GiB 한도로 시험했다. 128×128 합성 PNG의 25개 조각이 성공했다. 세션 시작부터 `UPLOADED`까지 86.6초, 이후 `READY`까지 151.4초였다. dev DB의 승인 SHA-256은 원본과 일치했고, 격리 원본과 승인 사본 모두 익명 GET 403이었다.
- 별도 소형 합성 PNG는 조립·검사 후 `READY`였다. 브라우저에서 같은 완료 요청을 재전송한 응답은 200과 `READY`였고, 익명 원본·승인본 조회는 모두 403이었다.
- 시험 직후 Vault의 임시 키를 제거하고 동일 SHA를 Jenkins 빌드 #276으로 재배포했다. 실행 중인 dev 컨테이너의 한도가 3 GiB로 복귀했고 헬스 정상, 재시작 0회, 검사 요청·결과 플래그 활성 상태를 확인했다.
- 한도를 복원한 상태에서 dev 어드민의 기존 상품 이미지 발급은 201, 69바이트 PNG의 서명된 단일 PUT은 200이었다. 시험 이미지는 상품에 연결하지 않았다. 같은 시점에 dev 검사 요청·결과 DLT의 끝 오프셋 합과 Worker lag는 모두 0이었다.
- 격리된 루프백 Kafka 4.3.1에서 Worker 시험 5개를 통과했다. 검사 직후 오프셋 커밋을 중단하고 재시작해 저장된 결과를 이어서 처리했다. 재시도 도중 재시작, 잘못된 레코드의 DLT, 다음 입력 오프셋, 커밋된 결과의 중복 부재를 확인했다.

### 미완료 조각 회수

- storage에서 실행 중인 MinIO `RELEASE.2025-06-13T11-33-47Z`와 같은 이미지로 임시 인스턴스를 띄웠다. 일반 객체 만료 규칙은 등록·조회됐고, 버킷별 `AbortIncompleteMultipartUpload` 규칙은 400 `InvalidArgument`였다. 조각 SHA-256이 `ListParts`까지 유지됐고, 명시적 Abort 후 진행 중 업로드가 0건이었다. [MinIO S3 호환성](https://docs.min.io/aistor/developers/s3-api-compatibility/)
- storage의 실제 전역 설정은 미완료 업로드 만료 24시간, 정리 주기 6시간이었다. 격리 인스턴스에서만 5초·2초로 설정해 약 6초 뒤 미완료 업로드가 회수되는 것을 확인했다. [MinIO 전역 만료 설정](https://docs.min.io/aistor/reference/aistor-server/settings/core/)
- dev 어드민의 취소 경로에서 올려 둔 조각 1개가 사라지고 세션이 `CANCELED`로 전환돼 예약량 집계에서 제외되는 것을 확인했다. 앱의 30초 주기 정리는 열린 세션의 만료·취소를 다룬다. 이미 조립된 테스트 객체의 보존 종료 및 완료 세션 예약량 회수는 별도 정책이 필요하다.

### 완료된 격리 원본의 보존과 quota

- 스토리지와 동일한 Community `RELEASE.2025-06-13T11-33-47Z` 이미지의 임시 인스턴스에서 비버전 시험 객체에 틀린 ETag로 `DELETE If-Match`를 보냈다. 응답은 204였고 이후 HEAD는 404였다. 이 릴리스에 조건부 삭제를 맡기지 않는다. [S3의 조건부 삭제 계약](https://docs.aws.amazon.com/AmazonS3/latest/API/API_DeleteObject.html)
- 같은 릴리스에서 버킷 수명주기 규칙을 `quarantine/` 접두사와 전용 태그의 AND로 구성했다. 격리 내 대상 객체는 HEAD 404가 됐고, 태그 없는 격리 대기 객체와 같은 태그를 붙인 승인 경로 객체는 HEAD 200을 유지했다. 이 시험은 임시 컨테이너와 합성 객체만 사용했다. [S3 수명주기 필터](https://docs.aws.amazon.com/AmazonS3/latest/userguide/intro-lifecycle-filters.html)
- [Commerce Foundry #1960](https://github.com/8llow8llowMe/commerce-foundry/issues/1960)은 최종 판정 시각과 보존 기간을 확인하고, 격리 원본이 사라진 세션만 정산한다. `READY`의 승인본 바이트는 환경 한도에 계속 포함한다. 최종 판정 시각이 기록되지 않은 기존 세션은 정산 대상에서 제외한다.
- 2026-12-29 개발 DB에 nullable 검사 확정·회수 시각 컬럼 두 개와 후보 조회 인덱스를 미리 적용했다. 인덱스 유효, quota 행 1개, PostgreSQL 정상 상태를 확인했다. 기존 스키마와 적용 SQL은 개발 DB 호스트의 접근 제한 백업에 보관했다. 앱 코드와 정산 활성화는 별도 단계다.
- dev의 자동 만료를 구성하기 전 검증된 최종 상태에만 태그를 부여하는 작업과 최소 권한을 별도로 검증한다. 기존 규칙을 내보내 비교하고 승인 경로와 태그 없는 원본이 보존되는지 확인한다. 규칙 비활성화는 이후 만료를 중단하므로 적용 전에 보존 기간과 시험 범위를 확인한다.

#### dev 만료 규칙의 사전 감사

1. [조회 전용 정책 예시](../retention/audit-policy.json.example)의 리소스를 확인된 dev 격리 버킷 ARN 하나로 한정한다. `mc version info`로 버저닝이 설정된 적 없는 상태를 확인한다. 활성화 또는 일시 중지 이력이 있으면 삭제 표시와 실제 원본 버전을 구분할 수 있는 절차부터 준비한다.
2. 설정을 읽을 수 있는 계정과 접근 제한 경로에서 현재 구성을 내보낸다. `mc ilm rule export`의 기본 출력을 사용한다. 이 릴리스의 `mc`는 규칙이 없는 경우에도 내보내기에 실패할 수 있다. 스토리지의 `NoSuchLifecycleConfiguration`을 별도로 확인한 경우만 `{"Rules":[]}`로 기록한다. 인증·권한·연결 오류는 감사 실패로 처리한다. [MinIO 내보내기 명령](https://docs.min.io/aistor/reference/cli/mc-ilm-rule/mc-ilm-rule-export/)

   ```sh
   mc version info "$DEV_QUARANTINE_TARGET"
   mc ilm rule export "$DEV_QUARANTINE_TARGET" > "$LIFECYCLE_EXPORT"
   python3 security-gateway/scripts/audit-quarantine-lifecycle.py "$LIFECYCLE_EXPORT"
   ```

3. 감사는 `quarantine/` 또는 `approved/`와 겹치는 활성 객체 규칙, 동일 ID 중복·변경, 형식 오류를 감지한다. 종료 코드 0은 겹치는 활성 규칙이 없고 예시 규칙이 없거나 정확히 비활성이라는 뜻이다. 1은 정책 충돌 또는 개별 규칙 오류, 2는 파일 읽기·JSON·최상위 형식 문제다. 미완료 멀티파트 조각 회수만 하는 유효 규칙은 객체 만료 규칙과 구분한다. 감사 도구는 내보낸 파일만 읽는다.
4. [비활성 규칙 예시](../retention/quarantine-lifecycle.json.example)는 `quarantine/` 접두사와 `cf-retention=eligible-v1` 태그를 모두 요구한다. `Days=1`은 객체 수정 시각 기준이다. 태깅 이후의 대기 시간을 제공하지 않으므로 검사 확정 시각 기준의 보존 기간은 별도로 검증한다. 예시 전체를 기존 버킷에 덮어쓰면 다른 규칙이 유실될 수 있다. 활성화 전에는 동일 키 교체를 막는 원본 식별자 또는 배타적 쓰기 근거를 확인한다. 이 MinIO 릴리스의 버전 미지정 태그 요청은 최신 객체의 태그 전체를 교체한다. [MinIO 태그 처리 소스](https://github.com/minio/minio/blob/RELEASE.2025-06-13T11-33-47Z/cmd/erasure-object.go#L2073-L2136)

MinIO Community `RELEASE.2025-06-13T11-33-47Z`와 mc `RELEASE.2025-07-21T05-28-08Z`의 임시 인스턴스에서 정책의 두 읽기 작업과 규칙 변경 거부를 검증했다. 도구는 실제 내보내기 JSON의 비활성 예시를 통과시켰고 `approved/v1/`에 적용되는 활성 만료 규칙을 충돌로 감지했다.

#### 만료 삭제 알림과 원본 식별 검증

Linux에서 Python 3.10 이상, curl, boto3 `1.43.0`, 체크섬을 검증한 [MinIO Community 릴리스 실행 파일](https://github.com/minio/minio/releases/tag/RELEASE.2025-06-13T11-33-47Z)을 준비한다. 개발용 가상 환경에서 `python -m pip install 'boto3==1.43.0'`로 시험용 SDK를 설치한다.

```sh
python security-gateway/scripts/probe-lifecycle-delete-event.py "$MINIO_FIXTURE_BINARY"
```

스크립트는 loopback에서만 리슨하는 단일 디스크 MinIO와 인증된 웹훅 수신기를 띄운다. 합성 객체와 임시 자격증명으로 시험하며 프로세스, 객체, 규칙, 알림 큐는 종료 시 함께 정리한다.

- 만료 규칙이 활성일 때 HEAD 404는 큐 등록 직후에도 반환될 수 있다. 격리 시험에서는 대상의 `xl.meta`가 사라진 뒤 첫 웹훅을 받았다. 그때 `GetObjectTagging`은 `NoSuchKey`였고, 만료 규칙 제거 뒤에도 HEAD는 404였다. 태그 없는 격리 객체, 이전 객체를 덮어쓴 교체본, 태그가 있는 승인 경로 객체는 보존됐다. 단일 디스크의 객체 부재를 확인한 결과이며 실제 파일시스템 사용량이나 다중 노드의 삭제 동작은 측정 범위 밖이다. [MinIO HEAD 분기](https://github.com/minio/minio/blob/RELEASE.2025-06-13T11-33-47Z/cmd/object-handlers.go#L893-L901), [수명주기 작업자](https://github.com/minio/minio/blob/RELEASE.2025-06-13T11-33-47Z/cmd/data-scanner.go#L1265-L1306)
- 수동 삭제와 만료 모두 `s3:ObjectRemoved:Delete`를 보냈다. 수동 삭제 요청에 같은 User-Agent를 입력하면 만료의 `Internal: [ILM-Expiry]` 문자열과 일치한다. HTTP 요청의 `requestParameters`는 이번 시험에서 구분됐지만 원본 세대 식별자는 아니다. 비버전 객체 삭제 이벤트에는 버킷, 키, `sequencer`가 들어갔고 ETag, 크기, 버전 ID, 사용자 메타데이터는 없었다. `sequencer`는 이 릴리스에서 객체 수정 시각 또는 이벤트 시각을 기반으로 하므로 원본 소유권 증명으로 사용하지 않는다. [수동 삭제 이벤트](https://github.com/minio/minio/blob/RELEASE.2025-06-13T11-33-47Z/cmd/object-handlers.go#L2659-L2673), [이벤트 구성](https://github.com/minio/minio/blob/RELEASE.2025-06-13T11-33-47Z/cmd/event-notification.go#L165-L240)
- 디스크 큐를 설정한 시험에서 첫 만료 알림에 HTTP 503을 응답하자 같은 레코드가 재전송됐고 두 번째 요청은 204로 처리됐다. 정산은 중복에 대비해야 하며, 알림 누락 시에는 독립적으로 저장소와 대조할 방법이 필요하다. [웹훅 디스크 큐](https://github.com/minio/minio/blob/RELEASE.2025-06-13T11-33-47Z/internal/event/target/webhook.go#L145-L235), [알림 발송 큐](https://github.com/minio/minio/blob/RELEASE.2025-06-13T11-33-47Z/internal/event/targetlist.go#L262-L314)

공유 dev 정산을 켜기 전에 업로드 세션과 삭제 대상을 단일 세대로 묶는 근거, 키 교체 방지, 중복에도 한 번만 적용되는 정산, 알림 누락 시 별도 확인 경로를 마련한다. `GetObjectTagging`은 격리 시험에서 삭제 후 부재를 보조 확인했다. 규칙 유지 중 실제 삭제 전후의 판별과 최소 조회 권한을 별도로 검증한 뒤 운영 판단에 사용한다. [태그 조회 처리](https://github.com/minio/minio/blob/RELEASE.2025-06-13T11-33-47Z/cmd/object-handlers.go#L3058-L3105)

### 버전이 있는 격리 원본의 회수 확인

같은 MinIO Community 릴리스와 boto3 환경에서 아래 명령을 실행한다. 임시 MinIO는 루프백에 바인딩하며 합성 객체만 넣는다. 종료 시 임시 저장소를 정리한다.

```bash
python security-gateway/scripts/probe-lifecycle-delete-event.py "$MINIO_FIXTURE_BINARY" --versioned-proof
```

- 정확한 격리 키에 원본과 교체본, 미완료 멀티파트 두 건을 만든 후 삭제 표시를 추가했다. 최신 HEAD는 404였고 원본 버전의 태그 조회는 성공했다. ListObjectVersions와 ListMultipartUploads를 한 항목씩 페이지 조회하여 데이터 버전, 삭제 표시, 미완료 업로드를 각각 확인했다. [버전 목록 API](https://docs.aws.amazon.com/AmazonS3/latest/API/API_ListObjectVersions.html) · [미완료 멀티파트 목록 API](https://docs.aws.amazon.com/AmazonS3/latest/API/API_ListMultipartUploads.html)
- 원본 버전만 삭제하면 지정 버전의 GetObjectTagging은 404 NoSuchVersion을 반환한다. 교체본과 미완료 업로드는 계속 조회됐다. 교체본 삭제와 미완료 업로드 중단이 모두 끝난 후 정확한 키에는 삭제 표시만 남았고, 접두사를 공유하는 다른 키의 업로드는 보존됐다. [버전별 태그 조회 API](https://docs.aws.amazon.com/AmazonS3/latest/API/API_GetObjectTagging.html)
- 승인 키에도 삭제 표시를 추가했다. 최신 HEAD는 404였지만 승인본 버전은 목록에 남았다. READY는 저장된 승인 버전 한 개가 실제로 읽히고 원본 버전 메타데이터와 기존 승인 증거가 일치해야 한다. REJECTED는 승인 키의 데이터 버전과 미완료 업로드가 모두 없어야 한다.

공유 dev에서 버전별 정산을 활성화하기 전, 버킷의 버저닝 상태가 Enabled인지 확인하고 격리·승인 키의 전체 페이지를 확인할 최소 조회 권한을 검증한다. 조회 실패, 응답 불명확, 추가 데이터 버전 또는 미완료 업로드가 있으면 예약량을 유지한다. 조회 이후에도 다른 쓰기 주체가 같은 키에 업로드를 다시 시작할 수 있다. 정산 커밋 전까지 해당 키의 재생성을 막는 쓰기 경계를 함께 마련한다. 이 시험의 범위는 단일 임시 인스턴스의 API 응답과 합성 객체다. 실제 계정의 IAM, 버전별 lifecycle, 물리 디스크 회수량 및 DB 정산은 별도 검증이 필요하다.

#### 버전 지정 정산 계정의 조회 권한

기존 dev 앱과 v1 정산 계정은 현재 버저닝 미설정 버킷을 계속 사용한다. v2 정산 검증용으로는 다른 워크로드가 없는 버저닝 전용 버킷을 설계하고 [조회 정책 예시](../retention/versioned-retention-reader-policy.json.example)의 플레이스홀더를 그 버킷 이름으로 바꾼다. 이 정책은 v2 조회 전용 계정에만 연결한다. 기존 업로드·승인·검사 계정과 별개로 발급하고, 정책을 추가할 때 함께 연결된 다른 Allow 정책이나 버킷 정책으로 권한이 넓어지는지 확인한다.

| 조회 | 고정 MinIO에서 검증한 권한과 범위 |
| --- | --- |
| 버저닝 상태 | 전용 버킷의 `s3:GetBucketVersioning` |
| 원본과 승인본 버전 목록 | `s3:ListBucketVersions`와 `s3:prefix` 조건으로 `quarantine/*`, `approved/v1/*`만 조회 |
| 미완료 멀티파트 목록 | `s3:ListBucketMultipartUploads`는 전용 버킷 전체에 적용. 호출에는 정확한 경로를 prefix로 전달하며 응답은 정확한 키로 비교 |
| 지정 원본 태그와 승인본 | 이 릴리스에서 `s3:GetObjectTagging`으로 격리 경로의 지정 버전 태그를 읽고, `s3:GetObject`로 승인 경로의 최신 HEAD와 지정 버전 바이트를 읽음. 원본 바이트 읽기와 승인본 태그 조회는 거부 |

이 릴리스는 `s3:ListBucketMultipartUploads`에 `s3:prefix`를 붙이면 정책 등록을 거부한다. 요청의 prefix는 응답 필터다. 무접두어 요청은 같은 버킷의 다른 경로에 있는 미완료 업로드까지 반환하므로 여러 워크로드를 담은 버킷에 이 정책을 적용하지 않는다. 타 버킷의 목록, 버킷 전체 객체 목록, 쓰기·태그 변경·버전 삭제·미완료 업로드 중단·버저닝 및 lifecycle 변경은 거부를 확인했다. [고정 MinIO의 미완료 업로드 목록 처리](https://github.com/minio/minio/blob/RELEASE.2025-06-13T11-33-47Z/cmd/bucket-handlers.go#L244-L285)

AWS S3는 지정 버전 읽기와 태그 조회에 버전별 액션을 문서화한다. 위 정책은 고정 MinIO 릴리스에서 실측한 권한을 사용한다. 서버 교체나 버전 변경 시 같은 시험으로 동작을 확인한다. [AWS S3 버전 태그 권한](https://docs.aws.amazon.com/AmazonS3/latest/API/API_GetObjectTagging.html) · [AWS S3 버전 읽기 권한](https://docs.aws.amazon.com/AmazonS3/latest/API/API_GetObject.html)

체크섬 검증을 마친 [mc `RELEASE.2025-08-13T08-35-41Z`](https://github.com/minio/mc/releases/tag/RELEASE.2025-08-13T08-35-41Z) 실행 파일로 격리 시험에서 재현한다. 이 옵션은 루프백 MinIO에서 임시 IAM 계정을 만들고, 기존 버전별 회수 시험의 증거 조회를 해당 계정으로 수행한다. 승인된 실제 계정의 별도 검증과 쓰기 주체 간 동일 키 재생성 차단이 완료되면 dev 정산 연결을 진행한다.

```bash
python security-gateway/scripts/probe-lifecycle-delete-event.py "$MINIO_FIXTURE_BINARY" \
  --versioned-proof --reader-mc "$MINIO_FIXTURE_MC_BINARY"
```


#### 버전 지정 업로드의 쓰기 경계

[전용 격리 쓰기 정책 예시](../retention/versioned-quarantine-writer-policy.json.example)는 v2 전용 버킷의 `GetBucketVersioning`·`ListBucketMultipartUploads`와 `quarantine/*`의 객체 읽기, 멀티파트 생성·조각·완료, 조각 목록 조회와 중단을 허용한다. 상품 서비스가 서버 내부에서 사용하는 격리 업로드 역할로 한정한다. 신규 v2 예약은 버저닝이 `Enabled`일 때만 가능하고, 기존 업로드 복구와 중단은 정확한 키의 미완료 목록을 사용한다. 두 조회 권한은 전용 버킷 ARN에만 부여한다. [상품 발급 조건](https://github.com/8llow8llowMe/commerce-foundry/pull/2010) 승인 사본을 만드는 권한과 정산 조회 권한은 각각 해당 접두어와 역할에 맞게 검증한다. 공개 입구에는 승인된 `UploadPart` 서명 URL만 전달하고 생성·완료·중단은 상품 API를 거친다.

```bash
python security-gateway/scripts/probe-lifecycle-delete-event.py "$MINIO_FIXTURE_BINARY" \
  --versioned-proof --reader-mc "$MINIO_FIXTURE_MC_BINARY" --write-boundary
```

- 시험에서는 장기 자격증명 없이 서명 URL로 합성 조각을 올렸다. 같은 URL을 완료 직후와 원본 버전 삭제 후에 다시 요청하자 `404 NoSuchUpload`였고, 중단한 업로드도 같은 응답이었다. 버전 목록과 미완료 목록에서 재요청으로 생긴 데이터가 없음을 확인했다. [S3 UploadPart 응답](https://docs.aws.amazon.com/AmazonS3/latest/API/API_UploadPart.html)
- 격리 쓰기 계정은 조각 목록과 중단을 수행했고, 다른 버킷·승인 키에 멀티파트를 열거나 버전을 삭제하거나 버저닝을 변경할 수 없었다. 정산 조회 계정도 새 업로드 생성이 거부됐다.
- 같은 서버 쓰기 계정으로 원본이 사라진 키에 **새** 업로드를 만들면 `If-None-Match: *`가 있는 완료도 성공했고, 새 버전 ID가 생겼다. 조각 URL이 닫힌 이후에도 정산에는 별도의 서버 쓰기 통제가 필요하다. [S3 완료 사전 조건](https://docs.aws.amazon.com/AmazonS3/latest/API/API_CompleteMultipartUpload.html)

공유 dev 적용 전에 다음 경계를 확인한다.

1. 격리 키와 승인 키를 만들 수 있는 앱·자동화·관리자 계정을 대조한다. 상품 서비스의 전용 자격증명은 서버 안에서만 사용하고, 배치·운영 도구에 재사용하는 권한과 배포에 남아 있는 포괄적 쓰기 정책을 제거하거나 별도 제한한다. 이 MinIO 릴리스는 인증된 요청을 계정 IAM으로 판단한다. 익명 버킷 정책으로 인증된 쓰기 권한이 차단된다고 가정하지 않는다. [고정 MinIO의 요청 인가](https://github.com/minio/minio/blob/RELEASE.2025-06-13T11-33-47Z/cmd/auth-handler.go#L418-L512)
2. 서버는 새 세션에 미사용 키를 할당하고, 종료된 세션의 기존 키에서는 새 업로드 생성과 승인 복사를 허용하지 않는다. 생성·완료·승인 재시도에는 동일한 세션의 상태와 저장된 업로드 ID·버전만 사용한다. 현재 상품 서비스는 S3 업로드 생성 전에 세션 lease를 갱신하고 S3 호출 결과를 별도 트랜잭션에서 기록한다. lease 만료 시점에 생성 결과가 지연되거나 기록이 실패한 경우를 별도로 시험한다. 완료 응답이 불명확하거나 동일 키에 미완료 업로드가 남으면 목록으로 확인하고 정산을 보류한다.
3. 정산은 같은 키로 쓸 수 있는 작업이 끝난 뒤 조회하고 기록한다. 종료 판정과 정산 사이에 새 쓰기가 열리지 않도록 앱의 쓰기 진입점과 세션 전이를 함께 검증한다. 운영자 복구로 별도 쓰기가 필요하면 해당 세션 정산을 보류하고 정확한 키의 버전·미완료 업로드를 다시 확인한다.

#### v1·v2 계정과 버킷의 사전 점검

같은 MinIO에 기존 v1 버킷과 v2 전용 후보 버킷을 각각 준비한 뒤 로컬 SDK 프로필로 역할을 지정한다. 기존 v1 상품 계정, v2 업로드 계정, v2 정산 조회 계정은 각각 자신의 버킷 정책을 사용한다. 인증서 검증이 필요한 사설 CA는 `--ca-bundle`로 전달한다. 프로필의 자격증명과 버킷 응답의 객체·업로드 식별자는 출력하지 않는다.

```bash
python security-gateway/scripts/check-quarantine-read-access.py \
  --endpoint "$DEV_QUARANTINE_ENDPOINT" --region "$DEV_QUARANTINE_REGION" \
  --bucket "$DEV_V1_BUCKET" --profile "$DEV_V1_PRODUCT_PROFILE" \
  --versioned-bucket "$DEV_V2_BUCKET" --v2-writer-profile "$DEV_V2_WRITER_PROFILE" \
  --v2-reader-profile "$DEV_V2_READER_PROFILE"
```

- v1 계정으로 기존 버킷에 버저닝 상태가 없는지 확인한다. v2 업로드·정산 계정은 후보 버킷에서 `Enabled`와 미완료 업로드 목록 조회를 확인한다.
- 양쪽 계정에서 상대 버킷의 버저닝·미완료 업로드 목록 조회가 `403 AccessDenied`인지 확인한다. 버전 목록은 v2 정산 계정의 격리·승인 접두어에서만 조회하고, v2 업로드 계정의 버전 목록과 정산 계정의 무접두어 버전 목록은 거부돼야 한다.
- 명령의 모든 요청은 읽기 전용이다. 실제 쓰기·중단·승인 권한 검증은 합성 버킷에서 수행한다. 상품 서비스와 Worker의 연결 버킷 및 동일 키의 배타적 작성 권한은 전환 절차에서 따로 확인한다.
- 현재 상품 서비스의 `MULTIPART_UPLOAD_BUCKET`과 검사 Worker의 `SCAN_BUCKET`은 각각 한 버킷을 지정한다. 미완료 v1 세션이나 검사 요청이 남은 채 v2를 함께 처리하는 환경에서는 상품 서비스가 세션 모드로, Worker는 검증된 이벤트 스키마로 버킷과 계정을 지정한다. 이미 발급한 세션에는 같은 저장소를 사용하고, 저장소 매핑이 누락된 작업은 보류한다.
- 승인 사본의 조회·복사 권한과 공용 게이트웨이의 조각 PUT 경로는 별도로 확인한다. 개발 전용 버킷으로 v1·v2 세션, 서명 URL, 검사 및 승인 결과를 대조한 뒤 신규 발급과 자동 정산을 각 전환 절차에 맞춰 적용한다.

#### 공유 dev를 v2 전용으로 전환

개발 검증에서 v1 신규 업로드를 계속 받을 필요가 없으면 상품 서비스와 Worker가 같은 dev 전용 v2 버킷 하나를 사용한다. 기존 v1 버킷과 세션·검사 결과·승인본은 비공개로 보존한다. 장기 이중 라우팅은 v1과 v2 작업을 동시에 받아야 하는 환경에 적용한다. 기존 v1 버킷은 버저닝 미설정 상태로 보존하고 새 후보 버킷에만 버저닝을 켠다. [버전 관리 상태](https://docs.aws.amazon.com/AmazonS3/latest/userguide/Versioning.html)

1. **발급 중단과 기존 작업 확인**. 승인된 전환 시점에 dev `MULTIPART_UPLOAD_ISSUE_ENABLED`를 끈다. 이전에 발급한 URL의 유효 기간과 전송 중인 PUT를 확인하고, 기존 업로드의 완료·취소와 검사가 끝날 때까지 이전 설정을 유지한다. 다음 SQL은 dev DB를 읽기 전용으로 조회하며 식별자나 파일명을 출력하지 않는다.

   ```bash
   psql -X -v ON_ERROR_STOP=1 -f security-gateway/retention/audit-dev-v2-cutover.sql
   ```

   `database_has_pending_work`가 false이고 미완료 MPU, 검사 요청·결과 소비 지연, 미처리 DLT도 해소됐는지 따로 확인한다. 검사 요청과 처리 지문이 모두 없는 과거 행은 원본·예약량을 보존하고 기록한다. READY는 개발 검증에서 생성된 승인 사본까지 포함하므로 기존 참조가 필요한지 확인한다. 후보 버킷으로 변경하기 직전에 다시 실행한다.

2. **quota 확인**. dev 백엔드 Vault에서 `MULTIPART_UPLOAD_OWNER_MAX_BYTES=4294967296`으로 사용자당 한도를 4 GiB로 설정한다. 재배포 후 상품 서비스의 적용값을 확인한다. 기존 행은 계속 quota에 포함된다. 결과의 사용자·환경 집계치를 실제 서비스 한도와 대조한다. 같은 계정으로 800 MiB와 1 GiB를 연속 시험할 경우 환경과 그 계정에 각각 최소 1,912,602,624바이트의 여유가 필요하다. 한도가 부족하면 별도 승인된 dev 시험 계정을 사용하고, 과거 행·예약량 초기화는 별도 작업으로 다룬다.

3. **후보 버킷과 경로 준비**. 비공개 후보 버킷에서 `Enabled` 상태를 확인한 후 #143의 세 계정 권한 점검을 실행한다. 상품 서비스의 승인 사본 권한과 Worker의 지정 버전 읽기를 합성 객체로 대조한다. 신규 등록할 경로는 기존 업로드 주소의 후보 버킷 조각 PUT에 한정하며 원본의 Host·경로·쿼리와 CORS를 확인한다. 기존 v1 버킷이나 검증에 사용 중인 승인 사본은 보존한다. 상품 서비스에는 [격리 쓰기](../retention/versioned-quarantine-writer-policy.json.example)와 [승인 복사](../retention/versioned-approval-copy-policy.json.example) 권한을 합쳐 적용한다. Worker는 [지정 원본 버전 읽기](../retention/versioned-scan-worker-policy.json.example)만 허용한다.

4. **전환과 발급 재개**. 승인 전 dev Vault 버전 번호와 변경 키 이름, Worker 환경 파일, 게이트웨이의 기존 경로 설정을 기록하고 불러온 파일은 제한된 권한으로 백업한다. 발급이 중단된 상태에서 Vault의 dev 상품 설정과 Worker의 버킷·계정 설정을 함께 맞춘다. Worker 소비자 그룹과 오프셋은 유지한다. 게이트웨이 변경이 필요하면 구문 검증을 통과한 설정만 적용한다. v2로 생성·조각 PUT·완료·지정 버전 검사·승인 왕복을 검증한 뒤 dev 발급을 재개한다. 이 전환은 v2 자동 정산 활성화와 별도다.

5. **복구**. 먼저 dev 신규 발급을 다시 멈춘다. 전환 이후 이미 생성된 v2 세션을 완료하거나 승인된 방법으로 정리하는 동안 해당 버킷·계정·라우팅을 유지한다. 작업을 소진한 뒤 Vault의 이전 값과 기존 Worker 설정, 게이트웨이의 이전 경로를 함께 복원한다. DB 행, Kafka 오프셋, 양쪽 버킷과 객체는 보존한다.

공유 MinIO의 계정·정책과 dev Vault·Worker·인그레스 변경은 적용 계획과 영향 범위를 확인한 뒤 같은 작업 창에서 진행한다. 사전 점검과 후보 버킷 생성은 서비스의 실제 연결보다 먼저 진행할 수 있다.

##### 2026-12-31 공유 dev 적용 결과

- Vault 개발 백엔드 KV v22를 복구 기준으로 기록했다. v23과 상품 Jenkins #296에서 사용자 한도를 4 GiB로 적용하고 신규 발급을 잠시 멈췄다. 이전 조각 URL 유효기간인 10분을 기다린 뒤 DB의 진행 작업과 미완료 MPU가 비어 있고 Kafka 요청·결과 큐와 DLT에 처리할 레코드가 없음을 다시 확인했다.
- dev 전용 비공개 v2 버킷의 버저닝을 확인했다. 상품 계정에는 격리 쓰기·승인 복사 정책을, 검사 Worker에는 지정 버전 읽기 정책을 전용 버킷에만 연결했다. 합성 객체로 지정 버전 읽기와 승인 복사를 확인하고 사전 시험 객체만 정리했다.
- backend-1 사설 게이트웨이, storage 릴레이·공용 Nginx의 허용 조각 경로와 검사 Worker의 버킷을 전환했다. 허용 Origin의 OPTIONS는 204, 비허용 Origin은 403, MinIO 헬스는 200이었다. Vault v24와 상품 Jenkins #297에서 v2 신규 발급과 4 GiB 한도를 확인했다.
- 실제 dev 어드민 API에서 128×128 PNG의 세션 생성, 서명 조각 PUT, 조각 체크섬 확인, 완료와 검사 `READY`까지 통과했다. DB에서 원본·승인 사본의 버전 ID와 승인 SHA-256 일치를 확인했다. 격리 원본과 승인 사본의 익명 GET은 각각 403이었고 Kafka DLT 두 곳은 비어 있었다. 800 MiB·1 GiB 재시험은 충분한 quota가 있는 별도 개발 계정으로 진행한다. v2 자동 정산은 비활성이다.
- 같은 개발 계정으로 33 MiB v2 세션을 만들고 첫 32 MiB 조각을 보냈다. 두 번째 조각의 전송을 중단한 뒤 첫 조각만 남았음을 목록에서 확인하고, 두 번째 조각만 재발급·재전송했다. 조각별 크기와 SHA-256이 맞았고 시험 세션을 취소하니 DB 예약량이 원래 값으로 돌아왔다. 별도로 [루프백 전송 시험](../README.md#멀티파트-전송-검증)에서 800 MiB 및 1 GiB 조립과 버전 지정 조회를 검증했다.
- 호스트별 백업은 `/var/backups/infra-dev-multipart-v2-kv22/`에 있다. backend-1은 `gateway-policy.conf`, storage는 `relay-object.map`과 `dispatch.conf`, 검사 Worker 호스트는 `worker.env`를 보관한다. 위 복구 절차에 따라 발급 중단과 v2 작업 종료를 먼저 확인하고, 대상 파일을 백업 내용으로 덮어쓴 뒤 인그레스는 구문 검사 후 reload, Worker는 재시작한다. Vault v22에 기록된 버킷 및 발급 설정을 CAS로 복원할 때 개발 사용자 한도 4 GiB는 유지한다.

#### dev 상품 계정의 정산 읽기 권한 사전 점검

[Commerce Foundry #1982](https://github.com/8llow8llowMe/commerce-foundry/pull/1982)의 정산은 격리 원본 태그 조회가 명시적인 `404 NoSuchKey`를 반환해야 진행된다. [정산 읽기 정책 예시](../retention/product-quarantine-read-policy.json.example)는 dev 격리 버킷의 `s3:GetBucketVersioning`과 같은 버킷 `quarantine/*`의 `s3:GetObjectTagging`만 추가한다. 적용을 승인받은 경우 실제 버킷 ARN으로 바꾸고 기존 상품 앱 정책에 별도 정책으로 연결한다. 수명주기 감사 계정과 검사 Worker의 권한은 각 역할의 정책에서 관리한다. [S3 태그 조회 권한](https://docs.aws.amazon.com/AmazonS3/latest/API/API_GetObjectTagging.html)

1. 상품 서비스가 직접 호출하는 dev MinIO HTTPS 주소를 사용한다. 실제 상품 앱 자격증명은 Vault에서 안전한 로컬 프로필 또는 프로세스 환경의 `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`로 제공한다. 관리자 계정으로 실행하면 승인 경로의 태그 조회 차단을 확인할 수 없다. 명령행과 로그에는 자격증명을 남기지 않는다.
2. 개발 어드민에서 기존 업로드 경로로 올린 합성 파일이 `READY`가 되면, 격리 원본과 승인 사본이 함께 남은 세션의 `quarantine/<session-uuid>`를 준비한다. 도구는 태그 조회·버저닝 조회와 승인 사본의 HEAD만 수행한다. 승인 사본 HEAD에는 상품 계정의 기존 승인 경로 읽기 권한을 사용한다. 사설 CA가 필요하면 신뢰하는 CA 파일을 `--ca-bundle`로 지정한다. Python 3.10 이상과 앞 절에서 사용한 boto3 `1.43.0`으로 실행한다.

   ```sh
   python security-gateway/scripts/check-quarantine-read-access.py \
     --endpoint "$DEV_QUARANTINE_ENDPOINT" --bucket "$DEV_QUARANTINE_BUCKET" \
     --region "$DEV_QUARANTINE_REGION" --known-key "$DEV_QUARANTINE_FIXTURE_KEY" \
     --profile "$DEV_PRODUCT_S3_PROFILE"
   ```

3. 미버전 버킷 조회, 존재하는 격리 키의 태그 응답, 임의의 미존재 격리 키에 대한 `404 NoSuchKey`, 승인 사본 HEAD 성공과 해당 사본의 태그 조회 `403 AccessDenied`를 모두 확인해야 도구가 0으로 종료한다. 이 MinIO 릴리스에서는 목록 조회가 가능한 계정이 존재하지 않는 승인 키의 태그를 조회하면 `404 NoSuchKey`를 받을 수 있다. 승인 사본이 없으면 권한 판정을 보류한다. 태그 값과 키는 출력하지 않는다. 격리 키 조회는 빈 태그도 성공이다. 환경 자격증명 방식은 명령에서 `--profile`을 생략한다.
4. 상품 서비스는 세션 UUID를 원본 키로 생성하고 완료·서명 발급을 세션 상태로 제한한다. 공개 인그레스는 허용된 조각 PUT만 전달한다. 상품 앱의 S3 계정은 멀티파트를 위해 여전히 해당 접두사의 `s3:PutObject`를 갖는다. 이 읽기 점검은 세션 종료 후 내부 앱·자동화·관리자 계정이 동일 키에 새 객체를 쓸 수 없다는 증거를 제공하지 않는다. 활성화 전에 해당 버킷의 IAM·그룹·서비스 계정·버킷 정책과 기존 쓰기 도구를 대조하고, 태깅 시점부터 정산 확정까지 원본 키 재생성이 차단되는 방식을 검증한다. 권한을 대조할 때 상품 서비스의 업로드 완료·중단·승인 복사 경로를 함께 검증한다.

권한 시험과 쓰기 경계 검증이 모두 끝날 때까지 공유 dev의 정산 스위치를 꺼 둔다. 이미 연결한 읽기 정책을 되돌릴 때는 스위치를 먼저 끄고 추가한 별도 정책만 분리한다. 기존 MinIO 권한, 만료 규칙, 객체 및 정산 기록은 보존한다.

- 공유 dev의 실제 상품 계정에 `cf-dev-quarantine-retention-read-v1`을 별도 정책으로 연결하고 기존 정책을 보존했다. 적용 후 버저닝 조회는 미설정, 기존 격리 키의 태그 조회는 200, 미존재 격리 키는 `404 NoSuchKey`였다. 존재하는 승인 사본은 HEAD 200과 태그 조회 `403 AccessDenied`를 반환했다. 현재 상품 계정에 직접 연결된 기존 정책에는 격리 접두사의 조건 없는 `s3:PutObject` 허용이 있다. 적용 전후 활성 만료 규칙은 없었고 정산 스위치는 false였다. 권한을 원복하려면 관리용 MinIO 별칭에서 해당 dev 상품 계정의 이 읽기 정책만 분리한다.
- 같은 MinIO 릴리스의 격리 시험에서 `CompleteMultipartUpload`의 `If-None-Match: *`로 기존 객체를 덮어쓰려 하면 412를 반환했다. 그러나 원본이 사라진 후에는 별도로 만들어 둔 업로드의 완료가 같은 키에서 성공했다. 이 조건은 기존 객체의 교체 방지에 사용할 수 있고, 삭제 후 키 재사용 방지에는 쓰기 경계 또는 객체 세대 식별이 추가로 필요하다. [S3 멀티파트 완료 사전 조건](https://docs.aws.amazon.com/AmazonS3/latest/API/API_CompleteMultipartUpload.html)
- [버전 지정 검사 요청](../scan-worker/README.md#원본-버전을-지정하는-검사-요청)은 원본과 교체본의 키가 같아도 검사 대상을 하나의 MinIO 버전으로 제한한다. 발행을 켜기 전에 상품 서비스의 완료·Outbox·결과 소비·승인 복사에 같은 버전 근거를 연결한다. 자동 정산에는 해당 버전의 실제 부재를 입증하고 같은 키에 남은 다른 객체의 용량을 처리하는 절차가 추가로 필요하다.

### 복구

- 검사 요청 발행과 결과 소비를 끄고 dev 상품 서비스의 health를 확인한다. 요청이 계속 처리되거나 ACL 변경을 되돌려야 하면 dev Worker를 일시 중지한다.
- 공유 dev 계정의 기존 상태를 복원해야 하면 `sh kafka/scan-product-dev-acls.sh relax kafka-1`으로 이 변경의 리터럴 거부만 제거하고 ACL을 확인한다. 이전 공용 자격증명으로 복귀할 경우 두 전용 키를 함께 제거하고 dev 상품 서비스를 재배포한다. 다른 서비스의 Vault 값과 Kafka 권한은 보존한다. 검사를 다시 켜기 전에 ACL 완화 기간의 요청·결과와 소비 오프셋을 대조하고, 발행 주체를 검증한 레코드의 재처리 범위를 확정한다.
- 전용 계정을 쓰는 프로세스가 사라진 뒤에만 `sh kafka/scan-product-dev-acls.sh revoke kafka-1`을 사용한다. 앱 MinIO 계정에는 이번에 붙인 승인 정책만 분리할 수 있다. DDL·격리 원본·승인 사본·Kafka 오프셋은 보존한다.

## 운영 활성화 승인에 필요한 준비

2026-12-29 재확인에서 점검 대상 호스트의 prod 상품 컨테이너와 검사 Worker, 공유 Kafka의 prod 검사 요청·결과 토픽 및 DLT를 찾지 못했다. Vault의 prod 백엔드 환경과 prod 검사 Worker 경로의 메타데이터 조회는 각각 404였다. 운영 쓰기 작업에 앞서 환경별 연결, 계정, 버킷과 ACL을 독립적으로 준비하고 검증한다.

Commerce Foundry의 운영 `main`은 멀티파트 변경을 포함한 `develop`보다 2,416개 커밋 뒤에 있었다. 운영 첫 릴리스에는 다른 기능과 DDL도 포함되므로 릴리스 범위와 배포 모듈, DB 적용 순서, 초기 운영 자격증명과 복구 기준을 먼저 확정한다.

- **앱과 검사 Worker** 별도 배포 변경에서 opt-in과 중지 절차를 검토한다. 어드민 업로더, 검사 전체 바이트 및 자원 한도, 실패·재시도·DLQ, 격리 객체 접근 제어를 dev에서 검증한다. 게시와 미리보기는 검사 결과가 `READY`일 때 허용한다.
- **운영 데이터와 자격증명** 운영 DB·quota 기준 행, 운영 전용 비공개 격리 버킷, 앱과 Worker의 별도 계정, `prod` Vault 경로·배포 접근 정책을 검증한다. 전용 운영 업로드 주소·Origin·TLS 인증서 갱신 방법을 확정한다. 개발 버킷·계정·Vault 키는 운영과 분리한다.
- **공용 진입점과 우회 방지** 기존 공개 인그레스의 전환 계획에 별도 업로드 호스트를 포함한다. 스토리지 원본과 관리 콘솔은 사설 경로로 제한하고 공용 IPv4·IPv6·직접 Host/SNI 우회 경로를 확인한다. 제어 API에는 일반 WAF를 적용하고 바이너리 본문 예외는 서명된 조각 PUT의 전용 경로에만 적용한다.
- **관측과 중단 기준** TLS·CORS 실패, 비정상적인 403·429·5xx 증가, 조각 실패·재시도, 기존 단일 PUT 실패, DB·스토리지 용량, 검사 적체 및 OOM을 관측한다. 실제 성공 기준과 관측 시간은 dev 실측 및 운영 서비스 목표에 맞춰 승인 전에 기록한다.

## 승인 후 적용과 복구

1. 작업 시간·담당자·예상 중단, 변경할 도메인과 포트, 배포 리비전, Vault 버전, 원본 Nginx·DNS·방화벽·인증서와 스토리지 정책의 백업 위치를 확정한다. 공용 경로 또는 버킷 정책 변경은 이 자료로 별도 승인받는다.
2. 운영 플래그를 끈 상태에서 DB와 스토리지, Worker, 게이트웨이의 사설 업스트림을 준비한다. 지정 점검 경로에서 `nginx -t` 또는 `openresty -t`, TLS 체인, 허용·거부 Origin, ETag, 서명 PUT과 승인되지 않은 접근 거부를 확인한다.
3. 승인된 시험 운영자 또는 제한된 배포 범위에만 발급을 연다. 업로드·재개·완료·검사·조회와 기존 단일 PUT을 확인하고 관측 결과에 따라 범위를 넓힌다.
4. 중단 기준을 넘으면 `MULTIPART_UPLOAD_ISSUE_ENABLED=false`를 먼저 반영한다. 기존 세션 조회·완료·취소·정리를 지원할 수 있도록 기반 플래그와 자격증명을 유지한다. 라우팅 또는 TLS가 원인이면 승인된 이전 인그레스 설정으로 복구하고 정상 경로를 확인한다.
5. 전환을 철회할 때는 기존 세션을 완료하거나 명시적으로 취소할 경로를 남긴다. 브라우저의 서명 URL 만료와 미완료 조각 정리, 격리 데이터의 보존을 확인한 뒤에만 자격증명과 경로를 회수한다. 백업 복구 중에도 기존 객체와 검사 기록은 보존한다.
