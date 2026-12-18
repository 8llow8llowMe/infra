#!/usr/bin/env sh
# monitoring 서버의 Loki와 Alloy를 시작합니다.
set -eu

cd "$(dirname "$0")"
umask 077

if [ ! -f ./.env ]; then
  cp ./.env.example ./.env
  echo ".env를 생성했습니다. Loki 설정을 확인한 뒤 다시 실행하세요."
  exit 1
fi

# 신규 설정 누락이나 가동 중인 Promtail이 있으면 Loki를 변경하기 전에 중단합니다.
sh ./alloy/install-alloy.sh docker --check

mkdir -p ./loki-data
# Loki는 컨테이너 내부에서 UID 10001로 실행됩니다.
if [ "$(id -u)" -eq 0 ]; then
  chown -R 10001:10001 ./loki-data
elif command -v sudo >/dev/null 2>&1; then
  sudo chown -R 10001:10001 ./loki-data
else
  echo "Loki 데이터 쓰기 권한이 없으면 sudo chown -R 10001:10001 loki-data를 실행하세요."
fi

docker compose --project-directory . --env-file .env \
  -f loki/docker-compose-loki.yml up -d loki
sh ./alloy/install-alloy.sh docker
echo "Loki와 Alloy를 시작했습니다. Loki에서 실제 Docker 로그 수신을 확인하세요."
