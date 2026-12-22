# 멀티파트 업로드용 스토리지 릴레이

storage의 독립 Compose 프로젝트가 backend-1의 OpenResty에서만 요청을 받는다. 릴레이에서 mTLS와 송신지 사설 IP를 확인한다. 브라우저가 서명받은 HTTP Host·포트·경로·쿼리를 유지해 같은 Docker 네트워크의 MinIO API로 전달한다. 호스트 간 TLS의 SNI는 릴레이 인증서의 이름을 사용한다. CORS 및 Bouncer는 OpenResty에서 처리한다. [Nginx mTLS](https://nginx.org/en/docs/http/ngx_http_ssl_module.html#ssl_verify_client)

릴레이는 개발 격리 버킷의 UUID 객체에 대한 UploadPart PUT만 전달한다. 최대 조각은 32 MiB이며 4개까지 동시 연결을 허용한다. 서버의 생성·완료·취소 요청은 기존 제어 엔드포인트를 사용한다. MinIO가 SigV4를 검증한다. 릴레이 로그에는 상태 코드와 처리 시간만 기록한다.

## 구성

1. storage의 사설 IPv4와 빈 포트, MinIO Docker 네트워크 이름을 확인한다. `.env.example`을 `.env`로 복사해 치환한다. 예시 주소는 문서용이다. 상시 적용 시 호스트 방화벽에서 릴레이 포트의 송신지를 backend-1로 제한하고 IPv6 및 직접 접근도 검증한다. Docker의 게시 포트 정책은 실행 중인 방화벽 방식에 맞춰 적용한다. [Docker 방화벽](https://docs.docker.com/engine/network/packet-filtering-firewalls/)
2. `.runtime/`을 0700 권한으로 만들고 `RELAY_USER`와 동일한 UID·GID가 소유하도록 한다. 아래 설정 파일을 배치한다. `server.key`는 0600으로 관리한다. CA의 서명 키는 발급 시스템에 둔다.

   | 파일 | 내용 |
   | --- | --- |
   | `server.crt`, `server.key` | 릴레이 전용 인증서 체인과 키. SAN에 사설 TLS 이름을 넣는다. |
   | `gateway-ca.crt` | backend-1의 릴레이 전용 클라이언트 인증서를 발급하는 CA |
   | `allow.conf` | 예시 `allow 192.0.2.13;`. backend-1 송신지의 단일 주소를 지정한다. |
   | `host.map` | 예시 `upload.dev.example.test 1;`. 외부 서명 Host의 포트가 기본 443과 다르면 함께 적는다. |
   | `object.map` | 예시 `"~^/dev-quarantine/quarantine/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$" 1;`. 개발 버킷 이름만 치환한다. |

3. `docker compose -f docker-compose-storage-relay.yml config -q`로 확인한 뒤 같은 명령의 `up -d --wait`로 릴레이를 실행한다. `docker compose -f docker-compose-storage-relay.yml exec -T relay nginx -t -q`와 실제 서명 PUT을 모두 확인한다.
4. 게이트웨이의 조각 PUT 위치에 [업스트림 예시](../openresty/multipart-relay-upstream.conf.example)를 적용한다. 기존 `proxy_pass`, TLS 및 중복 프록시 지시어는 예시에 맞춰 교체한다. 브라우저 측 신뢰 인증서와 릴레이의 사설 CA는 각 경계에서 검증한다. 게이트웨이 런타임에 릴레이의 CA·클라이언트 인증서·개인 키를 읽기 전용으로 마운트한다. 동일한 브라우저 업로드 Origin에 대해 OPTIONS와 ETag를 확인한 뒤 개발 Vault에 서명 주소를 반영한다.

## 기존 MinIO 주소 재사용

게이트웨이의 전용 리스너를 먼저 준비하고 storage에서 인증서와 조각 경로를 검증한다. 기존 Nginx 디렉터리 바인드를 사용해 storage에서 `nginx/conf.d/.multipart-ingress/`를 0700으로 만들고 CA 번들·클라이언트 인증서·0600 개인 키를 배치한다. 디렉터리는 Git에서 제외하며 자동 include는 상위 `conf.d/*.conf`에 적용된다.

[`multipart-dispatch.conf.example`](ingress/multipart-dispatch.conf.example)의 예시 버킷을 개발 격리 버킷으로 바꿔 같은 디렉터리에 `dispatch.conf`로 배치한다. [`multipart-vhost.conf.example`](ingress/multipart-vhost.conf.example)의 사설 주소·SNI를 바꿔 `vhost.conf`로 배치한다. `nginx.conf`의 `http` 범위에서 `include /etc/nginx/conf.d/.multipart-ingress/dispatch.conf;`를 추가하고, 기존 MinIO API HTTPS 가상 호스트에서 `include /etc/nginx/conf.d/.multipart-ingress/vhost.conf;`를 추가한다. 변경 파일을 먼저 백업하고 `nginx -t` 통과 후 reload한다.

`PUT`과 `OPTIONS`는 전용 개발 버킷의 격리 UUID 경로에서만 게이트웨이로 간다. 같은 경로의 생성·조립 `POST`, 조각 목록 `GET`, 취소 `DELETE`와 기존 미디어 버킷의 `PUT`·조회·사전 요청은 기존 Nginx 위치에서 처리한다. 조각 URL은 기존 MinIO 도메인으로 서명한다. storage Nginx는 Named Location으로 넘겨 메서드·HTTP Host·경로·쿼리를 보존하고, 별도 TLS 이름으로 backend-1을 인증한다. [Nginx 프록시 지시어](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_pass)

storage의 운영 Nginx와 동일한 이미지로 루프백 시험을 수행했다. 개발 격리 경로의 32 MiB PUT과 OPTIONS만 mTLS 게이트웨이로 전달됐고, 32 MiB보다 1바이트 큰 요청은 413이었다. UUID가 아닌 경로, 기존 미디어 PUT·OPTIONS·조회와 격리 경로의 GET·HEAD·POST·DELETE는 기존 경로로 전달됐다. 원래 Host의 포트와 인코딩된 쿼리가 유지됐고, 위조된 전달 IP는 실제 클라이언트 IP로 덮어썼다. 운영 Nginx의 설정 검사와 기존 공개 MinIO HTTPS 헬스도 통과했다.

## 확인과 복구

`verify-upload-part.py https://gateway.test:18444 /path/to/lab-ca.crt`는 기본적으로 로컬의 실습 게이트웨이를 사용한다. 다른 호스트나 포트의 임시 리스너를 검증하려면 `--connect-ip`와 `--connect-port`를 사용한다. 두 옵션은 TCP 연결 대상만 바꾸고 서명 Host와 TLS SNI에는 요청 URL을 사용한다. Python 3.11 이상, Boto3와 curl이 필요하다. 개발 Vault의 `MULTIPART_UPLOAD_ENDPOINT`, `MULTIPART_UPLOAD_BUCKET`, `MULTIPART_UPLOAD_REGION`, `MULTIPART_UPLOAD_ACCESS_KEY`, `MULTIPART_UPLOAD_SECRET_KEY`를 JSON으로 표준 입력에 전달한다. 32 MiB 한 조각의 크기·ETag·SHA-256을 대조한 뒤 임시 세션을 중단한다. 자격증명과 서명 URL은 로그에 남기지 않는다.

2026-12-22에 backend-1의 독립 루프백 OpenResty에서 storage의 실습 mTLS 릴레이를 거쳐 실제 개발 MinIO까지 위 시험을 통과했다. 인증서 없는 요청은 400, 원래 포트를 생략한 Host는 421, 격리 경로 밖 요청은 404를 반환했다. 서명된 32 MiB 조각의 크기·ETag·SHA-256이 일치했고 확인 뒤 세션을 중단했다. 실습 릴레이·리스너와 임시 인증서는 철거했다.

상시 반영 전에 기존 파일과 인증서 버전, 영향 도메인, 방화벽과 복구 순서를 기록한다. 검증 중에는 독립 프로젝트의 `docker compose -f docker-compose-storage-relay.yml down`으로 중단한다. 이미 발급을 시작한 경우 새 발급을 먼저 중지하고 [개발 연결 및 복구 절차](../docs/multipart-rollout.md)에 따라 연결을 복원한다.
