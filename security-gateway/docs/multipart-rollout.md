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

## 운영 활성화 승인에 필요한 준비

- **앱과 검사 Worker** 운영 Compose의 두 멀티파트 플래그는 `false`로 고정돼 있다. 별도 배포 변경에서 opt-in과 중지 절차를 검토한다. 어드민 업로더, 검사 전체 바이트 및 자원 한도, 실패·재시도·DLQ, 격리 객체 접근 제어를 dev에서 검증한다. 게시와 미리보기는 검사 결과가 `READY`일 때 허용한다.
- **운영 데이터와 자격증명** 운영 DB·quota 기준 행, 운영 전용 비공개 격리 버킷, 앱과 Worker의 별도 계정, `prod` Vault 경로·배포 접근 정책을 검증한다. 전용 운영 업로드 주소·Origin·TLS 인증서 갱신 방법을 확정한다. 개발 버킷·계정·Vault 키는 운영과 분리한다.
- **공용 진입점과 우회 방지** 기존 공개 인그레스의 전환 계획에 별도 업로드 호스트를 포함한다. 스토리지 원본과 관리 콘솔은 사설 경로로 제한하고 공용 IPv4·IPv6·직접 Host/SNI 우회 경로를 확인한다. 제어 API에는 일반 WAF를 적용하고 바이너리 본문 예외는 서명된 조각 PUT의 전용 경로에만 적용한다.
- **관측과 중단 기준** TLS·CORS 실패, 비정상적인 403·429·5xx 증가, 조각 실패·재시도, 기존 단일 PUT 실패, DB·스토리지 용량, 검사 적체 및 OOM을 관측한다. 실제 성공 기준과 관측 시간은 dev 실측 및 운영 서비스 목표에 맞춰 승인 전에 기록한다.

## 승인 후 적용과 복구

1. 작업 시간·담당자·예상 중단, 변경할 도메인과 포트, 배포 리비전, Vault 버전, 원본 Nginx·DNS·방화벽·인증서와 스토리지 정책의 백업 위치를 확정한다. 공용 경로 또는 버킷 정책 변경은 이 자료로 별도 승인받는다.
2. 운영 플래그를 끈 상태에서 DB와 스토리지, Worker, 게이트웨이의 사설 업스트림을 준비한다. 지정 점검 경로에서 `nginx -t` 또는 `openresty -t`, TLS 체인, 허용·거부 Origin, ETag, 서명 PUT과 승인되지 않은 접근 거부를 확인한다.
3. 승인된 시험 운영자 또는 제한된 배포 범위에만 발급을 연다. 업로드·재개·완료·검사·조회와 기존 단일 PUT을 확인하고 관측 결과에 따라 범위를 넓힌다.
4. 중단 기준을 넘으면 `MULTIPART_UPLOAD_ISSUE_ENABLED=false`를 먼저 반영한다. 기존 세션 조회·완료·취소·정리를 지원할 수 있도록 기반 플래그와 자격증명을 유지한다. 라우팅 또는 TLS가 원인이면 승인된 이전 인그레스 설정으로 복구하고 정상 경로를 확인한다.
5. 전환을 철회할 때는 기존 세션을 완료하거나 명시적으로 취소할 경로를 남긴다. 브라우저의 서명 URL 만료와 미완료 조각 정리, 격리 데이터의 보존을 확인한 뒤에만 자격증명과 경로를 회수한다. 백업 복구 중에도 기존 객체와 검사 기록은 보존한다.
