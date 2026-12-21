# Kafka platform-events 운영 가이드

`platform-events`는 여러 프로젝트의 애플리케이션 이벤트를 받는 Kafka 클러스터의 운영 이름입니다. 프로젝트와 환경은 계정·토픽·그룹 이름에 나타냅니다. Kafka의 KRaft cluster ID는 기존 볼륨의 값을 유지합니다. 현재 브로커 세 개는 `ollama-01`에 있으며 사설 주소와 기존 포트 세 개를 앱에 광고합니다. 물리 호스트의 장애는 세 브로커에 함께 영향을 줍니다.

## 인증 파일과 배포 경로

| 경로 | 용도 |
| --- | --- |
| `~/kafka-secure/platform-events/broker-tls/` | 브로커에 읽기 전용으로 마운트하는 `broker.p12`, `broker-password`, `scram-jaas.conf` |
| `~/kafka-secure/platform-events/trust/ca.pem` | 앱 및 관리 도구가 검증에 사용하는 공개 CA 인증서 |
| `~/kafka-secure/platform-events/candidate/` | 운영 Compose와 별도로 검증할 `kafka.env`, 머지된 Compose, 전환 전 토픽·그룹 오프셋 참고 기록 |
| 기존 프로젝트의 Vault `kv/<project>/backend/<env>/env` | 해당 환경의 Kafka 주소, SCRAM 계정과 비밀번호, 신뢰 CA |

운영 계정의 디렉터리 권한은 `0700`, 후보 환경 파일과 브로커 인증 파일은 `0600`으로 관리합니다. 현재 브로커의 실행 UID/GID는 `1000:1000`입니다. CA 서명키와 프로비저닝 전 SCRAM 비밀번호 파일은 일반 앱과 브로커의 마운트 밖에 둡니다. CA 서명키의 보관·복구 책임자와 인증서 갱신 일정은 운영 기록에서 관리합니다.

후보 Compose의 파일 위치는 기존 배포 디렉터리와 다릅니다. `KAFKA_1_DATA_DIR`, `KAFKA_2_DATA_DIR`, `KAFKA_3_DATA_DIR`은 실행 중인 컨테이너에서 확인한 절대 경로를 사용합니다. 운영 설정에 로컬 변경이 있으면 후보와 나란히 보관하고 변경 내용을 전환 전에 검토합니다.

## 프로젝트 온보딩

| 사용처 | SCRAM 계정과 토픽·그룹 권한 |
| --- | --- |
| Commerce Foundry dev | `commerce-foundry-dev`에 `commerce-foundry.dev.` 접두사 ACL |
| Commerce Foundry prod | `commerce-foundry-prod`에 `commerce-foundry.prod.` 접두사 ACL |
| BossPickSeoul dev | 기존 `bosspick.analysis-events` 토픽과 `commercial-ranking` 그룹에 필요한 권한만 전용 계정에 부여 |
| 신규 서비스나 환경 | 프로젝트·환경별 계정과 토픽·그룹 이름을 배포 전에 확정. 새 환경은 기존 환경과 다른 토픽과 그룹을 사용 |

기존 클라이언트는 토픽과 그룹 ID를 보존해 커밋된 오프셋부터 이어서 소비합니다. 이름을 변경하는 작업은 기존 이벤트·오프셋의 이관과 검증을 함께 계획합니다. 특히 BossPickSeoul의 신규 prod 배포에는 dev에서 사용하는 토픽·그룹 기본값과 중복되지 않는 배포 설정이 필요합니다.

프로젝트별 Jenkins 잡이 읽는 실제 Vault 경로와 배포 대상을 확인합니다. prod 활성화 전에는 dev 잡에서 prod 자격증명을 읽을 수 없는지 AppRole 정책과 Jenkins credential 범위를 확인합니다. 환경변수의 의미는 [Kafka 적용 가이드](./README.md#적용과-검증)에 있습니다. 기존 Vault 경로는 `kv patch`로 갱신합니다. 신규 환경은 전체 설정과 정책을 검증한 뒤 배포용 경로를 생성합니다. 운영 잡이 읽는 활성 경로에는 승인된 전환 시점에 설정을 반영합니다.

## 후보 확인

`ollama-01`의 Infra 체크아웃에서 실행합니다.

```sh
cd ~/infra/kafka
CANDIDATE="$HOME/kafka-secure/platform-events"
PROJECT_NAME=$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.project" }}' kafka-1)
python3 ./verify-existing-cluster.py --project-name "$PROJECT_NAME" \
  --env-file "$CANDIDATE/candidate/kafka.env" \
  --compose-file "$CANDIDATE/candidate/docker-compose-kafka.yml" &&
python3 ./verify-security-candidate.py --project-name "$PROJECT_NAME" \
  --env-file "$CANDIDATE/candidate/kafka.env" \
  --compose-file "$CANDIDATE/candidate/docker-compose-kafka.yml" \
  --trusted-ca "$CANDIDATE/trust/ca.pem"
```

전환 직전에 별도 보관한 후보 Compose를 승인된 Infra 버전과 대조하고 두 점검을 다시 실행합니다. 이어서 아래 항목을 확인한 뒤 유지보수 시간을 확정합니다.

- 실제 클라이언트 호스트의 사설 Kafka 경로, 브로커 광고 주소, 인증을 지원하는 배포 이미지 및 배포 담당자를 확인합니다.
- 필요 토픽과 DLT를 사전에 목록화하고, 레거시 클라이언트의 토픽과 그룹에 적용할 정확한 ACL을 확인합니다. 기존 토픽·그룹·오프셋 정보는 보호된 경로에 참고 자료로 저장합니다.
- 운영 Vault 경로의 기존 버전을 기록하고, 일관된 브로커 데이터 백업과 복원 절차를 확인합니다. 실행 중 수집한 메타데이터는 전환 전후 비교에 사용합니다.
- 사설 관리망에서 UI와 exporter에 필요한 접근 범위를 확인합니다. 호스트에 게시한 UI·exporter 포트는 승인된 관리·모니터링 호스트로 제한합니다. 익명 관리 권한이 있는 PLAINTEXT 리스너와 컨트롤러는 앱과 외부 네트워크에서 연결이 차단되는지 확인합니다.
- 기존 PLAINTEXT 리스너를 사용하는 앱은 전환 중 연결이 끊깁니다. 영향을 받는 배포를 조율하고, 복구 시에도 외부 앱 리스너는 인증 구성을 사용합니다.

적용 뒤에는 실제 앱 호스트에서 발행·소비, 반대 환경 및 미인증 접근 거부, 토픽 리더와 ISR, 기존 그룹 소비 지연, UI·exporter 동작을 확인합니다. 하나라도 실패하면 관련 앱 재개를 보류하고 [복구 절차](./README.md#적용과-검증)를 따릅니다.

## 관리 포트 접근 제한

Kafka UI와 exporter 호스트 포트는 `KAFKA_SECURE_BIND_IP`의 사설 IPv4에 게시합니다. `.env`의 `KAFKA_UI_TRUSTED_IPV4`에는 UI를 중계하는 storage Nginx의 출발지, `KAFKA_EXPORTER_TRUSTED_IPV4`에는 exporter를 수집하는 deploy Prometheus의 출발지를 지정합니다. 설정 예시는 [.env.example](./.env.example)에 있습니다.

별도 Compose의 guard는 호스트 네트워크와 `NET_ADMIN`으로 Kafka 관리 포트 전용 IPv4 규칙을 관리합니다. 호스트 직접 접속은 `INPUT`, Docker 포트 게시를 통한 접속은 `DOCKER-USER`에서 확인합니다. Docker DNAT의 원래 목적지 주소와 포트를 사용해 해당 UI·exporter 연결만 제한합니다. 승인된 접속은 뒤이어 기존 호스트 방화벽 정책을 거칩니다. Docker의 iptables 백엔드와 `FORWARD → DOCKER-USER` 경로가 필요합니다.

관리 포트 운영 변경은 승인 후 작업합니다. 기존 방화벽과 Compose 설정을 백업하고, 기존 제한이 동작하는 동안 새 guard를 먼저 기동합니다. 설정 경로는 `~/infra/kafka`입니다.

```sh
docker compose --env-file .env -f docker-compose-kafka-management-firewall.yml up -d --build --wait guard
docker compose --env-file .env -f docker-compose-kafka-management-firewall.yml exec -T guard kafka-management-firewall check
docker compose -p kafka --env-file .env -f docker-compose-kafka.yml up -d --no-deps --no-build --pull never kafka-ui kafka-exporter
```

storage에서 UI, deploy에서 `/metrics`와 `kafka_brokers`, 앱 호스트에서 관리 포트 접속 차단을 확인합니다. 브로커 health·기존 SASL_SSL 연결과 공유 Kafka 컨슈머 그룹을 비교합니다. 그 뒤에 이전 호스트 전용 guard를 중지하고 기존에 소유한 규칙을 정리합니다. 기존 제한이 없는 신규 호스트에서는 새 guard가 정상 동작한 뒤 관리 포트를 게시합니다.

복구할 때는 기존 접근 제한과 이전 UI·exporter 설정을 먼저 복원·검증합니다. 신규 guard의 전용 규칙은 아래 명령으로 제거합니다. guard만 중지하면 방화벽 규칙은 커널에 남습니다. Kafka 데이터와 브로커에는 관리 포트만 복구하는 동안 변경을 적용하지 않습니다.

```sh
docker compose --env-file .env -f docker-compose-kafka-management-firewall.yml stop guard
docker compose --env-file .env -f docker-compose-kafka-management-firewall.yml run --rm --no-deps guard remove
```

## 전용 서버 추가 시

1. 앱 컨테이너에서 조회할 수 있는 사설 DNS에 브로커별로 안정적인 이름을 할당합니다. 예시로 `broker-1.platform-events.kafka.<internal-zone>`부터 `broker-3.platform-events.kafka.<internal-zone>`까지 사용합니다.
2. 각 노드에 광고 이름이 SAN에 포함된 별도 키와 인증서를 발급합니다. 같은 신뢰 CA를 유지하면 프로젝트별 Vault의 CA를 바꾸지 않고 노드 인증서를 갱신할 수 있습니다. 브로커별 DNS, 인증서, Compose 보안 마운트를 검증하도록 설치와 후보 점검을 함께 확장합니다.
3. 컨테이너 내부 관리망에만 있던 익명 리스너·컨트롤러 통신을 여러 호스트에서 쓸 수 있는 사설 방화벽과 인증·암호화된 연결로 전환합니다. 볼륨과 KRaft 노드·쿼럼 변경을 별도 계획으로 검증하고, 복제와 ISR이 안정된 뒤 기존 배치를 옮깁니다.
