#!/usr/bin/env sh
# 이전 에이전트 설치 명령을 Alloy의 Docker 프로필로 연결합니다.
set -eu

cd "$(dirname "$0")"
exec sh ../alloy/install-alloy.sh docker "$@"
