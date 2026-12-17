# Commerce Foundry 개발 백엔드 메트릭

```text
backend-server1의 앱 → 내부 Docker HTTP → OpenResty 릴레이
  → 사설망 HTTPS(mTLS) + Bearer → deploy의 OTLP 수집기
  → 모니터링 Docker 네트워크의 Prometheus → Grafana
```

앱의 헬스와 일반 API는 기존 경로를 사용합니다. 릴레이는 `commerce-foundry` Docker 네트워크의 4318에서 `POST /v1/metrics`만 전달하고 호스트 포트를 게시하지 않습니다. 앱에서 릴레이까지는 Docker 네트워크 내부 HTTP이므로 신뢰된 앱 컨테이너만 이 네트워크에 연결합니다. 호스트 간 구간은 릴레이가 수집기의 TLS 인증서 이름과 체인을 검사하고, 수집기가 릴레이의 클라이언트 인증서와 개발용 Bearer 토큰을 모두 검사합니다.

수집기는 승인된 9개 실행 모듈의 메트릭에 `dev` 라벨을 붙입니다. Prometheus exporter 9464는 모니터링 Docker 네트워크에만 둡니다. Grafana 대시보드는 `CommerceFoundry` 폴더에 프로비저닝됩니다.

## 호스트별 설정

| 호스트 | 배치 디렉터리 | 설정 및 파일 |
| --- | --- | --- |
| deploy | 기존 `~/infra/monitoring/commerce-metrics/` | `.env`에 `COMMERCE_OTLP_BIND`(수집기 사설 IPv4), `COLLECTOR_UID`, `COLLECTOR_GID`. `secrets/`에 개발용 `token`, 서버 `tls.crt`와 `tls.key`, 릴레이 클라이언트 CA `ca.crt`. |
| backend-server1 | 기존 `~/.local/share/commerce-metrics-relay-dev/`. 신규 설치는 저장소의 `monitoring/commerce-metrics/relay/`를 배치 | `.env`에 `COMMERCE_OTLP_UPSTREAM_IP`(수집기 사설 IPv4), `RELAY_UID`, `RELAY_GID`. `identity/`에 수집기 서버 CA `ca.crt`, 클라이언트 `relay.crt`와 `relay.key`. |

- 각 호스트의 `.env.example`을 복사해 채우고 비루트 배포 계정의 `id -u`, `id -g`를 사용합니다. 해당 계정이 자격증명 디렉터리(0700)와 키·토큰 파일(0600)을 소유해야 합니다. 백업에도 같은 접근 제한을 적용합니다.
- 서버 인증서는 `serverAuth` 용도와 `DNS:commerce-metrics.home.arpa` SAN을, 릴레이 인증서는 `clientAuth` 용도를 사용합니다. 릴레이는 컨테이너 내부에서만 이 이름을 수집기 사설 IP로 매핑합니다. 필요한 경우 각 leaf 인증서 파일에 중간 인증서 체인을 포함합니다. CA 개인키는 발급 환경에 보관합니다.
- 현재 구성에서 릴레이는 수집기의 사설 4318에 연결합니다. 수집기 포트를 바꾸면 릴레이 `proxy_pass`의 포트도 함께 맞추고 재검증합니다. 네트워크 이름은 기본값과 다를 때만 `MONITORING_DOCKER_NETWORK` 또는 `COMMERCE_DOCKER_NETWORK`로 지정합니다.
- 수집기 수신 포트는 승인된 개발 앱 호스트에서만 접근하도록 호스트 방화벽과 Docker 게시 포트 경로를 확인합니다. 공유기 포트포워딩이나 공개 Nginx에는 이 포트를 연결하지 않습니다.

## 적용과 확인

1. 기존 환경은 두 호스트에서 현재 Compose 프로젝트 이름, 실행 파일, bind mount 및 네트워크를 확인합니다. Compose 원본, 설정, 제한된 자격증명 디렉터리를 호스트별로 백업합니다. `host-override.yml`의 기존 UID/GID는 새 `.env`에 옮기고, 적용 명령은 저장소의 단일 Compose 파일을 사용합니다. 릴레이가 이미 가동 중이면 기존 작업 디렉터리와 프로젝트 이름을 재사용해 동일한 Docker 별칭을 가진 릴레이를 중복 실행하지 않습니다.
2. deploy의 수집기 디렉터리에서 확인 후 기동합니다.

   ```sh
   docker compose -p commerce-metrics-dev -f docker-compose-commerce-metrics.yml config -q
   docker compose -p commerce-metrics-dev -f docker-compose-commerce-metrics.yml run --rm --no-deps commerce-metrics-dev validate --config=/etc/otelcol/config.yml
   docker compose -p commerce-metrics-dev -f docker-compose-commerce-metrics.yml up -d --force-recreate
   ```

3. backend-server1의 릴레이 디렉터리에서 확인 후 기동합니다. 아래 `project`는 신규 설치 이름이며, 기존 설치에서는 1단계에서 확인한 값을 사용합니다.

   ```sh
   project=commerce-metrics-relay-dev
   docker compose -p "$project" -f docker-compose-commerce-metrics-relay.yml config -q
   docker compose -p "$project" -f docker-compose-commerce-metrics-relay.yml run --rm --no-deps commerce-metrics-relay -t -c /etc/relay/nginx.conf
   docker compose -p "$project" -f docker-compose-commerce-metrics-relay.yml up -d --force-recreate
   ```

4. 승인된 개발 앱에 `COMMERCE_METRICS_URL=http://commerce-metrics-relay:4318/v1/metrics`, `COMMERCE_METRICS_ENABLED=true` 및 Vault에서 공급하는 `COMMERCE_METRICS_TOKEN`을 설정합니다. 신규 적용은 Gateway 한 개에서 실제 샘플을 확인한 뒤 확장합니다. [Commerce Foundry #1763](https://github.com/8llow8llowMe/commerce-foundry/issues/1763)
5. 수집기에 클라이언트 인증서 없이 연결하면 TLS 단계에서 거부됩니다. 릴레이에서 메트릭 POST에 토큰을 빼거나 잘못된 토큰을 보내면 401, 다른 경로는 404, 메트릭 경로의 GET은 405를 반환합니다. 정상 앱 송신과 수집기 스크레이프가 모두 회복되는지 확인합니다.
6. 신규 모니터링 설치는 기존 Prometheus 설정을 백업한 뒤 `prometheus.yml`의 메트릭 job과 `commerce-metrics-dev.yml.example`의 타깃을 배치하고 `promtool check config` 이후 reload합니다. 기존 설치는 `up{job="commerce-foundry-metrics"}`가 1이고 `jvm_memory_used_bytes{job="commerce-foundry-metrics",deployment_environment_name="dev"}`에 실제 앱이 나타나는지 확인합니다.

`up`은 exporter 스크레이프 상태를 뜻합니다. 대시보드의 마지막 전송 경과 시간은 서비스 JVM 샘플의 송신 시각을 사용합니다. 이전 JVM 시계열은 마지막 수신 후 약 2분간 남을 수 있으므로 복구 시 새 타임스탬프까지 확인합니다. 운영 환경 확장은 별도 수집기, 자격증명, 환경 라벨로 준비합니다.

## 인증서 교체

서버와 릴레이에서 leaf 인증서의 만료일을 각각 `openssl x509 -in <인증서 파일> -noout -enddate`로 점검합니다. 교체 전에 SAN·용도·체인과 키 소유권을 확인하고 이전 세트를 접근 제한된 위치에 보관합니다. 같은 CA의 인증서 갱신은 새 파일로 교체한 뒤 해당 컨테이너를 재생성하고 정상 전송과 미인증 요청 거부를 확인합니다. 배포 계정에서 비밀값을 화면이나 로그에 출력하지 않습니다.

CA를 교체할 때는 각 검증 측에 기존·신규 CA를 담은 PEM 번들을 먼저 배치하고 수집기와 릴레이를 재생성합니다. 다음으로 새 서버·클라이언트 인증서를 한쪽씩 교체해 확인합니다. 양쪽에서 새 인증서가 쓰이는 것을 확인한 뒤 기존 CA를 번들에서 제거하고 다시 검증합니다. 인증서를 교체하는 동안 짧은 스크레이프 공백이 생길 수 있습니다.

## 복구

기존 배포를 업데이트했다면 장애가 생긴 호스트에서 백업한 Compose 파일·설정·자격증명 세트를 복원하고, 기록해 둔 같은 프로젝트 이름과 파일 옵션으로 `docker compose … up -d --force-recreate`를 실행합니다. CA 교체 중이면 양쪽의 인증서와 신뢰 번들이 서로 일치하는 시점으로 복구합니다. Prometheus 타깃과 앱 JVM 메트릭의 새 샘플을 확인합니다.

신규 설치를 되돌릴 때는 앱의 `COMMERCE_METRICS_ENABLED`를 끄고 재배포한 뒤 릴레이와 수집기 프로젝트만 각각 `docker compose … stop`으로 멈춥니다. Prometheus 타깃을 추가했다면 백업으로 복원하고 설정 검사 후 reload합니다. 기존 Prometheus·Grafana·Loki 볼륨은 보존합니다.
