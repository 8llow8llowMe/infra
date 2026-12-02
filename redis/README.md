# Redis 운영 가이드

Redis master 1 + replica 2 + Sentinel 3노드 구성입니다.

## 실제 배치 토폴로지

| 노드 | 서버 | Compose 파일 |
| --- | --- | --- |
| `redis-node1` + `redis-sentinel-node1` | main-server (192.168.0.11) | `docker-compose-redis-master.yml` |
| `redis-node2` + `redis-sentinel-node2` | backend-1 (192.168.0.13) | `docker-compose-redis-slave.yml` |
| `redis-node3` + `redis-sentinel-node3` | storage (192.168.0.12) | `docker-compose-redis-slave2.yml` |

- 모든 호스트의 `.env`에 자기 사설 IP인 `REDIS_ANNOUNCE_IP`와 동일한 `REDIS_MASTER_PASSWORD`가 필요합니다. Compose는 값이 비어 있으면 컨테이너를 생성하기 전에 오류를 반환합니다.
- 초기 Sentinel은 기존 두 Sentinel이 같은 마스터와 선출 상태 버전(`config-epoch`)을 보고하면 그 마스터를 감시합니다. 합의가 확인되지 않는 최초 구성에는 `.11`을 초기 감시 대상으로 사용합니다.
- Sentinel은 감시 대상, 선출 상태 버전, 발견한 피어를 `sentinel-state` 볼륨에 저장합니다. 컨테이너 재시작이나 재생성 시 해당 볼륨에서 이어서 실행합니다.
- Redis는 시작할 때 확인한 가장 최신 버전에 대해 Sentinel 두 대 이상이 같은 마스터를 보고할 때까지 기다립니다. 선택된 노드는 마스터로 시작하고 다른 노드는 해당 마스터의 읽기 전용 복제본으로 합류합니다.
- 호스트 주소가 바뀌면 세 호스트에 같은 `REDIS_SENTINEL_HOSTS`를 공백으로 구분한 IPv4 주소 세 개로 설정하고, 각 호스트의 `REDIS_ANNOUNCE_IP`와 필요한 경우 `REDIS_SENTINEL_BOOTSTRAP_IP`도 바꿉니다. 기존 Sentinel의 감시 설정과 알려진 피어 주소는 런타임에서 별도로 조정합니다.

## 실행

각 서버에서 배치에 해당하는 Compose 파일을 사용합니다. 기존 배포를 전환할 때는 두 Sentinel의 `get-master-addr-by-name`와 `ckquorum`을 확인하고, 최신 마스터의 복제 상태를 확인합니다. 복제본에서 한 호스트씩 적용하고 매번 클러스터가 정상인지 확인한 뒤 다음 호스트를 진행합니다. 마스터 컨테이너도 재생성해야 할 경우 마지막에 진행하며 그 과정에서 Sentinel이 다른 노드로 마스터를 전환할 수 있습니다.

```bash
cd redis
# 신규 호스트에서만 .env.example을 .env로 복사하고 값을 설정합니다.
compose_file=docker-compose-redis-master.yml  # 해당 호스트의 파일
docker compose -f "$compose_file" config -q
docker compose -f "$compose_file" up -d --no-build --force-recreate redis sentinel
```

기존 이미지(`redis-custom:8.0.5`)가 없으면 먼저 `docker compose -f "$compose_file" build`를 실행합니다. 기존 `./data`, Compose 프로젝트 이름, 호스트별 네트워크 설정을 보존합니다. storage에 호스트 로컬 Compose를 사용하는 경우 node3 이름과 외부 네트워크 설정을 유지한 채 레포의 `slave2.yml` 변경을 반영합니다.

전체 정전에서 복구할 때는 Sentinel 두 대 이상이 응답할 수 있도록 각 호스트의 Sentinel을 기동합니다. Redis가 `Waiting for Redis Sentinel master agreement`에서 대기하면 두 Sentinel의 마스터 주소와 `config-epoch`를 확인합니다. 전원이 복구된 과거 마스터의 로컬 데이터는 전체 재동기화 과정에서 현재 마스터 데이터로 교체될 수 있으므로, 첫 전환 전에 정지 상태의 `./data`를 백업합니다.

## 상태 확인

```bash
# 각 Redis에서 실행. 예시는 main-server.
docker exec redis-node1 sh -c 'REDISCLI_AUTH="$REDIS_MASTER_PASSWORD" redis-cli INFO replication'
docker exec redis-sentinel-node1 redis-cli -p 26379 SENTINEL get-master-addr-by-name master-redis
docker exec redis-sentinel-node1 redis-cli -p 26379 SENTINEL ckquorum master-redis
```

세 Sentinel의 마스터 주소가 같고, 쿼럼이 확보되며, 마스터가 두 복제본을 `online`으로 보고하는지 확인합니다. 복제본은 `master_link_status:up`과 `master_sync_in_progress:0`을 보고해야 합니다.

## 설정 변경과 복구

- 기존 Sentinel 볼륨에는 동작 중 Sentinel이 다시 쓴 설정이 저장됩니다. 인증이나 감시 정책을 변경할 때는 볼륨을 유지하고 Sentinel의 런타임 설정에 반영합니다. Redis 인증을 교체할 때는 각 호스트의 `.env`와 각 Sentinel의 `auth-pass`를 함께 갱신합니다.
- 적용 직후 문제가 있으면 해당 호스트의 Redis를 중지하고 다른 두 Sentinel의 합의와 현재 복제를 확인합니다. 이전 버전으로 되돌릴 경우 현재 마스터가 바뀌었는지 먼저 확인하고, 정적 설정으로 기동해야 한다면 되돌릴 Redis의 역할과 Sentinel 감시 대상에 현재 마스터를 반영한 뒤 실행합니다. 복구에 대비해 `./data`와 `sentinel-state`를 보존합니다.
- 2026-10-11에는 사라진 `.26`을 가리키던 주소를 수동으로 교정했습니다. 이력은 #23을 참고합니다.

## 비밀번호 관리 주의

- `.env`는 커밋하지 않습니다. 과거에 `.env`가 커밋된 이력이 있으므로 비밀번호를 교체합니다.
