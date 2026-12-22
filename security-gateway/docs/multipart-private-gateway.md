# 개발 멀티파트 사설 게이트웨이

기존 MinIO HTTPS 주소에서 storage Nginx가 선별한 개발 조각 요청을 backend-1의 전용 OpenResty로 보낸다. OpenResty는 storage의 사설 송신지와 클라이언트 인증서를 확인하고, storage가 덮어쓴 `X-Real-IP`를 수신한다. 원래 송신지는 `$realip_remote_addr`로 확인하고 브라우저 주소로 CrowdSec 결정과 IP별 제한을 적용한다. 조각은 mTLS로 storage의 [MinIO 릴레이](../storage-relay/README.md)까지 전달한다. [Nginx의 Real IP 처리](https://nginx.org/en/docs/http/ngx_http_realip_module.html)

게이트웨이는 개발 격리 버킷의 UUID 경로에서 PUT과 승인된 Origin의 OPTIONS만 처리한다. 조각당 32 MiB와 IP당 동시 2개를 적용한다. CrowdSec 결정 조회가 실패하면 503을 반환한다. 바이너리 조각 본문의 검사는 업로드 후 Worker를 사용하며, 일반 제어 API는 기존 인증·인가 경로를 사용한다. MinIO에서 SigV4를 확인한다.

## 구성

- `.runtime/multipart-gateway/`를 0700으로 만들고 OpenResty 실행 UID·GID가 소유하도록 한다. 개인 키와 Bouncer 설정은 0600으로 관리한다.

  | 파일 | 값 |
  | --- | --- |
  | `server.crt`, `server.key`, `storage-ca.crt` | 사설 게이트웨이 인증서·키 및 앞단 storage 클라이언트 인증서의 발급 CA |
  | `bouncer.conf` | 기존 CrowdSec LAPI에 등록한 개발 게이트웨이용 Bouncer 설정 |
  | `multipart-policy.conf` | [정책 예시](../openresty/multipart-gateway-policy.conf.example)의 storage 송신지, 실제 서명 Host, 개발 격리 버킷, 승인 어드민 Origin |
  | `trusted-storage.conf` | 정책과 같은 주소로 `set_real_ip_from 192.0.2.12;` 형식의 단일 storage 사설 주소를 지정 |
  | `relay-upstream.conf`, `relay/` | [업스트림 예시](../openresty/multipart-relay-upstream.conf.example), 릴레이의 신뢰 CA와 게이트웨이 클라이언트 인증서·키 |

- 같은 런타임에 `compose.env`를 두고 `MULTIPART_GATEWAY_USER`는 `UID:GID`, `MULTIPART_GATEWAY_IPV4`는 backend-1의 사설 IPv4로 지정한다. `MULTIPART_GATEWAY_PORT`의 기본값은 18443이다. `MULTIPART_LAPI_NETWORK`는 LAPI 컨테이너와 공유하는 기존 Docker 네트워크 이름이다. 상시 배치 시 사설 리스너의 호스트 방화벽도 storage에서만 접근을 허용한다.
- `docker compose --env-file .runtime/multipart-gateway/compose.env -f docker-compose-multipart-gateway.yml config -q`를 수행한다. 이어 같은 Compose 옵션으로 `up -d --wait`를 실행한다. Compose 헬스는 OpenResty 설정을 검사한다. storage의 전용 인증서로 승인 Origin의 OPTIONS와 서명 조각 전송을 따로 확인한다.
- 공유 Nginx와 개발 Vault의 적용 순서는 [개발 연결과 복구 계획](multipart-rollout.md#기존-minio-주소로-개발-브라우저-연결)을 따른다. 실습 또는 활성화 전 게이트웨이는 해당 Compose 프로젝트의 `down`으로 중단한다.

## 격리 실측

storage의 임시 HTTPS 진입점 → backend-1의 개발 게이트웨이 → storage의 mTLS 릴레이 → 실제 개발 MinIO 경로에서 서명된 32 MiB 조각의 크기·ETag·SHA-256을 대조하고 세션을 중단했다. 승인 Origin의 사전 요청은 204와 ETag 노출을 확인했고, 다른 Origin은 403을 반환했다. 클라이언트 인증서 없음은 400, 허용되지 않은 실제 송신지는 403, 다른 Host는 421, 대상 경로 밖 요청은 404를 반환했다. 테스트 IP의 CrowdSec 차단은 403으로 확인하고 실습 결정을 회수했다.

실습 후 임시 리스너와 인증서를 제거했다. 실제 개발 브라우저, 상시 방화벽·사설 인증서, 공개 MinIO의 전용 분기와 Vault 발급 설정은 적용 순서에 따라 확인한다.
