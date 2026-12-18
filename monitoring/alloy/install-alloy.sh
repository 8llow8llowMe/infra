#!/usr/bin/env sh
set -eu

cd "$(dirname "$0")"
umask 077

if [ "$(id -u)" -eq 0 ]; then
  echo "Alloy 상태 디렉터리를 소유할 비루트 배포 계정으로 실행하세요." >&2
  exit 1
fi

profile=${1:-docker}
check=${2:-}
case "$profile" in
  docker|files) ;;
  *) echo "사용법은 sh install-alloy.sh [docker|files] [--check]입니다." >&2; exit 2 ;;
esac
if [ "$#" -gt 2 ] || { [ -n "$check" ] && [ "$check" != "--check" ]; }; then
  echo "사용법은 sh install-alloy.sh [docker|files] [--check]입니다." >&2
  exit 2
fi

if [ ! -f ./.env ]; then
  cp ./.env.example ./.env
  echo "Alloy .env를 생성했습니다. README의 호스트별 설정을 채운 뒤 다시 실행하세요."
  exit 1
fi

promtail=$(docker ps --filter label=com.docker.compose.service=promtail --format '{{.Names}}')
images=$(docker ps --format '{{.Image}}')
if [ -n "$promtail" ] || printf '%s\n' "$images" | grep -Eq '(^|/)grafana/promtail([:@]|$)'; then
  echo "Promtail이 실행 중입니다. README의 읽기 위치 인계 절차를 진행하세요." >&2
  exit 1
fi

other=files
if [ "$profile" = files ]; then other=docker; fi
other_agent=$(docker ps --filter label=com.docker.compose.project=alloy-logs \
  --filter "label=com.docker.compose.service=alloy-$other" --format '{{.Names}}')
if [ -n "$other_agent" ]; then
  echo "다른 Alloy 프로필이 실행 중입니다. 호스트별 배치 프로필을 확인하세요." >&2
  exit 1
fi

compose() {
  docker compose -p alloy-logs -f docker-compose-alloy.yml --profile "$profile" "$@"
}
compose config -q
if [ "$check" = "--check" ]; then exit 0; fi

mkdir -p "./$profile-data"
if [ "$profile" = files ]; then mkdir -p ./promtail-snapshot; fi
service="alloy-$profile"
if ! compose run --rm --no-deps --entrypoint sh "$service" -c 'test -w /var/lib/alloy'; then
  echo "ALLOY_UID/GID와 $profile-data 디렉터리 쓰기 권한을 확인하세요." >&2
  exit 1
fi
compose run --rm --no-deps "$service" validate /etc/alloy/config.alloy
compose up -d "$service"
echo "Alloy $profile 프로필을 시작했습니다."
