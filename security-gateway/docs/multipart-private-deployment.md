# 멀티파트 사설 경로 상시 배치

storage의 릴레이는 backend-1만 접근할 수 있는 사설 TCP 19443에 게시한다. backend-1의 게이트웨이는 storage만 접근할 수 있는 사설 TCP 18443에 게시한다. 양방향 연결의 mTLS와 정확한 송신지 검사를 적용한다. 아래 절차는 두 개의 사설 서비스만 다룬다. 기존 MinIO 가상 호스트와 개발 Vault 서명 주소의 연결은 [개발 연결과 복구 계획](multipart-rollout.md#기존-minio-주소로-개발-브라우저-연결)에 따른다.

## 인증서와 승인

- 두 구간에 별도의 사설 CA를 사용한다. storage 진입점과 게이트웨이 구간에서는 사설 게이트웨이 DNS 이름을 SAN에 넣고 storage 전용 클라이언트 인증서를 발급한다. 게이트웨이와 릴레이 구간에서는 릴레이 사설 DNS 이름을 SAN에 넣고 게이트웨이 전용 클라이언트 인증서를 발급한다.
- 단말 인증서는 TLS 역할에 맞춰 `serverAuth` 또는 `clientAuth`를 지정한다. 발급이 끝나면 CA 인증서와 해당 호스트의 단말 키만 전달한다. 임시 CA 서명 키는 서비스 호스트로 복제하지 않는다. 단말 키와 전용 Bouncer 자격증명은 0600, 런타임 디렉터리는 0700으로 관리한다.
- 갱신은 만료 30일 전 시작한다. 기존 CA와 새 CA를 먼저 함께 신뢰하도록 반영하고, 양 끝의 새 단말 인증서를 배치하여 정상 연결을 확인한다. 관찰 후 이전 CA를 신뢰 목록에서 제거한다.

## systemd 구성

1. [게이트웨이](multipart-private-gateway.md)와 [릴레이](../storage-relay/README.md)의 Compose 및 런타임 파일을 각각 `/etc/infra-private-multipart/gateway/`, `/etc/infra-private-multipart/relay/`에 준비한다. Compose 변수는 각 디렉터리의 `compose.env`에 놓고, 별도 `service.env`에는 `MULTIPART_TRUSTED_PEER`로 반대편의 사설 IPv4 한 개만 지정한다. 배포 디렉터리와 실행 스크립트는 관리자만 변경할 수 있게 관리한다.
2. 관리자는 기존 방화벽 상태를 접근 제한된 경로에 백업한다. [실행 스크립트](../scripts/run-private-multipart.sh)를 `/usr/local/sbin/run-private-multipart`에, [systemd 템플릿](../systemd/infra-private-multipart@.service)을 `/etc/systemd/system/`에 설치한다. 해당 배포 디렉터리에서 `service.env`를 환경변수로 내보낸 뒤 `run-private-multipart relay validate` 또는 `run-private-multipart gateway validate`로 바인딩을 검사한다.
3. 릴레이가 준비되면 storage에서 `systemctl enable --now infra-private-multipart@relay.service`, backend-1에서 `systemctl enable --now infra-private-multipart@gateway.service`를 실행한다. 각 서비스는 지정한 사설 IPv4와 포트를 확인하고 Docker의 `DOCKER-USER` 첫 줄에 상대 호스트를 제외한 송신지를 DROP하는 규칙을 설치한 뒤 Compose를 시작한다. 규칙에는 DNAT 이전 목적지 주소·TCP 포트와 원방향만 포함한다. 컨테이너 자체 자동 재시작을 끄고 systemd가 매번 이 순서를 다시 확인한다. [Docker의 DNAT 이후 필터링](https://docs.docker.com/engine/network/firewall-iptables/#match-the-original-ip-and-ports-for-requests)
4. 두 서비스를 시작하거나 방화벽을 reload한 뒤 규칙의 순서와 서비스 상태를 확인한다. 허용된 호스트에서 mTLS와 조각 전송을 확인하고, 별도 내부 호스트에서 두 포트의 접속이 차단되는지 확인한다.

## 복구

전용 systemd 인스턴스를 `systemctl disable --now`로 중단한다. Compose가 종료된 뒤에도 해당 포트의 방화벽 규칙은 남는다. 경로를 철회할 때만 배포 디렉터리에서 `service.env`를 내보내고 `run-private-multipart gateway unprotect` 또는 `run-private-multipart relay unprotect`로 해당 규칙을 제거한다. 설정 이전 상태를 비교할 때 방화벽 백업을 참고한다. 기존 방화벽 전체를 덮어쓰는 절차는 사용하지 않는다.

## 개발 사설 배치 기록

2026-12-22에 storage의 `infra-private-multipart@relay.service`와 backend-1의 `infra-private-multipart@gateway.service`를 활성화했다. 배포 전 방화벽 상태는 각 호스트의 `/var/backups/infra-112-private-20261222T083212/iptables.v4`에 저장했다. 단말 인증서는 90일, 두 구간별 CA는 120일 유효 기간으로 발급했다.

공개 MinIO Host를 사용하는 임시 사설 진입점에서 실제 개발 MinIO까지 서명된 32 MiB 조각을 전송하고 크기·ETag·SHA-256을 확인한 뒤 세션을 중단했다. 개발 어드민 Origin의 사전 요청은 204와 ETag를 반환했고 비허용 Origin은 403이었다. 별도 내부 서버에서 두 사설 포트에 연결이 차단됐다. 전용 systemd 서비스만 각각 재시작해 두 컨테이너가 healthy로 복구되고 방화벽 규칙이 한 개씩 유지되는 것도 확인했다.
