#!/bin/sh
set -eu
umask 077

. /usr/local/bin/sentinel-discovery.sh
: "${REDIS_ANNOUNCE_IP:?REDIS_ANNOUNCE_IP is required}"
: "${REDIS_MASTER_PASSWORD:?REDIS_MASTER_PASSWORD is required}"
if ! validate_redis_topology; then
  echo "[ERROR] Invalid Redis host topology or announce IP" >&2
  exit 1
fi

conf=/var/lib/redis-sentinel/sentinel.conf
if [ ! -s "$conf" ]; then
  if ! REDIS_SENTINEL_INITIAL_MASTER_IP=$(discover_redis_master); then
    REDIS_SENTINEL_INITIAL_MASTER_IP=$REDIS_SENTINEL_BOOTSTRAP_IP
  fi
  export REDIS_SENTINEL_INITIAL_MASTER_IP
  tmp=$(mktemp "$conf.XXXXXX")
  envsubst < /etc/redis/sentinel.conf > "$tmp"
  mv "$tmp" "$conf"
  echo "[INFO] Initialized Sentinel with master seed $REDIS_SENTINEL_INITIAL_MASTER_IP:6379"
fi

echo "[INFO] Starting Redis Sentinel with persisted state"
exec redis-sentinel "$conf"
