# Commerce Foundry 백엔드 메트릭

```text
Commerce Foundry dev → HTTPS OTLP + Bearer → deploy 수집기
  → 같은 Docker 네트워크에서 Prometheus scrape → Grafana
```

앱의 헬스와 일반 API는 기존 경로를 사용합니다. 수집기는 9개 백엔드 실행 모듈의 메트릭을 받으며 개발용 토큰과 `dev` 라벨을 사용합니다. Prometheus exporter 포트 9464는 Docker 네트워크에만 둡니다. 대시보드는 `CommerceFoundry` 폴더에 프로비저닝됩니다.

## 배포 순서

1. deploy의 가용 메모리, Docker 네트워크, 수집용 사설 IP/포트 및 방화벽 범위를 먼저 확인합니다. 4318은 승인된 Commerce Foundry 개발 호스트만 접근하도록 제한합니다. 공유기·공개 Nginx에는 경로를 추가하지 않습니다.
2. 이 디렉터리를 배치해 `.env.example`의 키를 채웁니다. Vault에서 공급받은 개발용 토큰과 TLS 인증서·키를 `secrets/token`, `secrets/tls.crt`, `secrets/tls.key`에 마련합니다. 컨테이너 사용자만 읽을 수 있게 권한을 제한합니다. HTTP 클라이언트가 신뢰하는 CA와 수집기 주소가 일치해야 합니다.
3. Compose 설정을 검증하고 별도 프로젝트로 기동합니다.

   ```sh
   docker compose -p commerce-metrics-dev -f docker-compose-commerce-metrics.yml config -q
   docker compose -p commerce-metrics-dev -f docker-compose-commerce-metrics.yml up -d
   ```

4. 승인된 dev 앱 배포 환경에서 URL과 토큰을 주입하고 Gateway 한 개부터 보냅니다. 인증 없는 요청은 거부되고, 인증 요청은 TLS와 대상 서비스 이름 검증을 통과해야 합니다. 30초 전송 간격과 메모리 여유를 확인한 뒤 나머지 모듈을 확장합니다. [Commerce Foundry #1763](https://github.com/8llow8llowMe/commerce-foundry/issues/1763)
5. 기존 Prometheus 설정을 백업합니다. `prometheus.yml`의 새 job과 `commerce-metrics-dev.yml.example`로 기본 빈 대상 파일을 교체한 설정을 반영하고 `promtool check config` 이후 reload합니다. Grafana 대시보드 JSON을 기존 파일 프로비저닝에 배치합니다.
6. `up{job="commerce-foundry-metrics"}`가 1이고 `jvm_memory_used_bytes{job="commerce-foundry-metrics",deployment_environment_name="dev"}`가 승인한 앱을 반환하는지 확인합니다. 요청을 보내 HTTP 요청률·5xx·지연시간 패널을 확인합니다.

수집기 `up`은 exporter를 스크레이프할 수 있다는 의미입니다. 대시보드의 마지막 전송 경과 시간은 각 서비스 JVM 샘플의 송신 타임스탬프를 사용합니다. JVM 시계열은 마지막 데이터 수신 후 약 2분 동안 남을 수 있습니다. 대시보드의 서비스 목록이 사라지면 앱 송신과 스크레이프를 각각 확인합니다. 운영 환경 확장 시 별도 수집기, 자격증명, 환경 라벨을 준비합니다.

## 복구

앱의 `COMMERCE_METRICS_ENABLED`를 끄고 재배포합니다. 활성화한 타깃 파일과 Prometheus 설정을 백업본으로 되돌린 뒤 검사·reload하고, `docker compose -p commerce-metrics-dev -f docker-compose-commerce-metrics.yml stop`으로 수집기만 멈춥니다. 기존 Prometheus·Grafana·Loki 볼륨은 유지합니다.
