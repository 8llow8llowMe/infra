# Grafana Alloy 로그 수집

Alloy가 Docker 로그 또는 Nginx·Fail2Ban 파일을 읽어 기존 Loki에 전송합니다. Loki 주소와 `host`, `project`, `job`, `service`, `env` 등의 라벨은 기존 Promtail 배포를 기준으로 입력합니다. Promtail과 동시에 운영 Loki로 보내면 중복 전송이 생길 수 있습니다.

## 배치

| 호스트 | 프로필 | 로그 입력 |
| --- | --- | --- |
| deploy | `docker` | 중앙 모니터링 호스트의 Docker 로그. Loki와 같은 Docker 네트워크를 사용합니다. |
| backend-1, backend-server, main-server, ollama-01 | `docker` | 해당 호스트의 Docker 로그. 기존 사설 Loki push 주소를 사용합니다. |
| storage | `files` | Nginx access JSON과 Fail2Ban 로그. Docker 소켓 마운트가 없습니다. |

Alloy UI와 메트릭은 컨테이너의 루프백에서만 리슨합니다. 서비스는 호스트 포트를 게시하지 않습니다. Docker 프로필은 호스트 Docker API 접근 권한이 필요합니다. 소켓을 읽기 전용으로 마운트해도 Docker API 권한이 제한되지는 않으므로 신뢰된 호스트에서만 사용합니다. 파일 프로필은 기존 로그 디렉터리에 읽기 권한이 필요합니다.

## 사전 준비

1. `monitoring/alloy`에서 `.env.example`을 `.env`로 복사합니다. 기존 컨테이너의 호스트·프로젝트 라벨과 Loki push 주소를 옮깁니다. deploy의 입력은 `MONITORING_PROMTAIL_*`, 나머지는 `monitoring/promtail/.env.agent`의 값을 기준으로 확인합니다. deploy의 `ALLOY_NETWORK_MODE`는 Loki가 연결된 기존 Docker 네트워크 이름입니다. Loki push는 기존 사설망 경로를 사용합니다.
2. 현재 라벨을 Loki에서 조회해 예상 스트림과 최근 로그 시간을 기록합니다. 활성 Promtail 컨테이너 이름과 Compose 파일, 환경 설정, 마운트, 읽기 위치 파일을 확인합니다. 작업 중에는 대상 호스트에서 컨테이너 재배포와 로그 로테이션을 피합니다.
3. 상태 디렉터리를 소유할 비루트 계정의 `id -u`와 `id -g`를 `ALLOY_UID`와 `ALLOY_GID`로 설정합니다. Docker 프로필은 `stat -c '%g' /var/run/docker.sock` 결과를 `DOCKER_SOCKET_GID`로 설정합니다. 파일 프로필의 계정에 Nginx·Fail2Ban 로그 읽기 권한이 있는지도 확인합니다.
4. 해당 프로필의 이미지를 내려받고 Compose와 Alloy 설정을 검증합니다. 여유 메모리와 기존 Promtail 사용량을 확인하고 `ALLOY_MEM_LIMIT`과 `ALLOY_GOMEMLIMIT`을 설정합니다. `GOMEMLIMIT`은 Go 런타임의 소프트 한도입니다. Docker 메모리 제한이 적용되지 않는 호스트에서는 사용량을 직접 관찰합니다.

```sh
install -d -m 0700 ./docker-data  # files 프로필은 ./files-data와 ./promtail-snapshot을 준비
docker compose -p alloy-logs -f docker-compose-alloy.yml --profile docker config -q
docker compose -p alloy-logs -f docker-compose-alloy.yml --profile docker pull
docker compose -p alloy-logs -f docker-compose-alloy.yml --profile docker run --rm --no-deps alloy-docker \
  validate /etc/alloy/config.alloy
```

storage에서는 `docker`를 `files`로, `alloy-docker`를 `alloy-files`로 바꿉니다. 운영 경로가 기본값과 다르면 실제 마운트를 확인해 `NGINX_LOG_DIR`, `FAIL2BAN_LOG_DIR`로 입력합니다. 각 호스트는 프로필 하나만 실행합니다.

새 설치는 환경 파일을 준비한 뒤 `sh install-alloy.sh docker` 또는 `sh install-alloy.sh files`로 시작합니다. 중앙 모니터링 호스트는 `monitoring/install-monitoring-logs.sh`를 사용합니다. 이전 `promtail/install-promtail.sh` 명령도 Alloy Docker 프로필을 호출합니다. 실행 중인 Promtail이 있으면 설치가 중단되며 아래 전환 절차를 사용합니다.

파일 프로필은 `<project>_<site>[_dev]_access.json.log`에서 라벨을 읽습니다. `site`는 `api`, `web`, `admin`, `storefront`입니다. 일치하는 파일은 `_dev`가 있으면 `dev`, 없으면 `prod`로 분류합니다. 그 외 파일은 이름으로 환경을 추정하지 않습니다.

## 첫 전환과 읽기 위치 인계

호스트 한 대씩 교체합니다. 첫 적용은 개발 로그를 수집하는 호스트에서 검증한 후 순차 확장합니다. 전환 시점에 Loki 연결과 백업을 먼저 확인합니다. 아래 예시는 활성 컨테이너 이름이 `promtail`인 배포입니다. 실제 이름이 다르면 바꿉니다.

```sh
umask 077
backup=$(mktemp -d "$HOME/alloy-migration.XXXXXX")
# 기존 Promtail Compose 및 환경 파일은 확인한 원본 경로에서 $backup에 보관합니다.
docker stop --time 30 promtail
docker cp promtail:/tmp/positions.yaml "$backup/positions.yaml"
chmod 0600 "$backup/positions.yaml"
```

Docker 프로필은 호스트에 Python 3과 PyYAML(예: `python3-yaml`)이 필요합니다. 새 상태 디렉터리에 Promtail의 컨테이너별 시간 커서를 넣습니다.

```sh
python3 seed-docker-positions.py "$backup/positions.yaml" ./docker-data
docker compose -p alloy-logs -f docker-compose-alloy.yml --profile docker up -d alloy-docker
```

저장된 커서가 없는 새 컨테이너는 Docker에 남은 로그부터 읽습니다. 이전 파일의 시간은 초 단위여서 경계에 같은 초의 로그가 다시 전송될 수 있습니다. 커서는 Alloy v1.23.0의 Docker 위치 파일 형식에 맞췄습니다. Alloy 버전을 바꾸거나 `docker.alloy`의 커서용 라벨을 수정하면 인계 테스트를 다시 실행합니다. 스크립트는 이미 존재하는 Alloy 위치 파일을 덮지 않습니다.

파일 프로필은 기존 컨테이너 내 파일 경로를 그대로 사용해야 합니다. Alloy의 `legacy_positions_file`이 각 소스의 새 상태가 없을 때 한 번 복사합니다.

```sh
install -d -m 0700 ./promtail-snapshot
install -m 0600 "$backup/positions.yaml" ./promtail-snapshot/positions.yaml
docker compose -p alloy-logs -f docker-compose-alloy.yml --profile files up -d alloy-files
```

## 검증과 복구

- `docker compose ... ps`, `docker compose ... logs --tail 50 <서비스>`와 `docker stats --no-stream`으로 Alloy 컨테이너의 재시작·전송 오류와 메모리 사용량을 확인합니다. Loki에서 전환 시각 이후의 로그가 같은 기존 라벨로 조회돼야 합니다.
- Docker는 `{host="<호스트>", container="<컨테이너>"}`와 기존 `service`·`env` 쿼리를 확인합니다. nginx는 `{job="nginx", host="<호스트>"}`의 라벨과 JSON을, Fail2Ban은 `{job="fail2ban", host="<호스트>"}`의 `jail`·`action`을 확인합니다. Fail2Ban 검증은 정상 트래픽을 관찰하고 실제 차단을 유발하지 않습니다.
- 커서 인계 오류, 새 로그 미수신, 재시작 반복, 메모리 압박을 발견하면 다음 호스트로 넘어가지 않습니다. 해당 Alloy 서비스만 `docker compose -p alloy-logs -f docker-compose-alloy.yml --profile <프로필> stop <서비스>`로 중단하고 `docker start promtail`로 기존 수집을 복구합니다. 기존 Promtail 파일과 위치 디렉터리를 보존하므로 Promtail은 자신의 마지막 위치에서 이어 읽습니다. Alloy가 이미 전송한 구간은 복구 시 다시 읽을 수 있습니다.
- 전환이 끝난 호스트에서 기존 Promtail 설치 스크립트로 수집기를 다시 띄우면 동일 로그를 두 번 전송합니다. deploy의 Loki만 관리하려면 `monitoring/`에서 `docker compose --project-directory . --env-file .env -f loki/docker-compose-loki.yml up -d loki`를 사용합니다.
- 일상 재시작은 기존 Alloy 데이터 디렉터리를 재사용합니다. 롤백 후 다시 인계할 때는 이전 Alloy 데이터 디렉터리를 별도 이름으로 보관하고 새 상태 디렉터리를 사용합니다. Loki 데이터 볼륨과 정상 경로의 Promtail 위치를 보존합니다.

[Grafana Alloy 전환 가이드](https://grafana.com/docs/alloy/latest/set-up/migrate/from-promtail/) · [파일 위치 인계 문서](https://grafana.com/docs/alloy/latest/reference/components/loki/loki.source.file/)
