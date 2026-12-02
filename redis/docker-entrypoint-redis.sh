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

trap 'exit 0' TERM INT
echo "[INFO] Waiting for Redis Sentinel master agreement..."
until master_ip=$(discover_redis_master); do
  sleep 2
done

conf=/tmp/redis.conf
envsubst < /usr/local/etc/redis/redis.conf > "$conf"
if [ "$master_ip" != "$REDIS_ANNOUNCE_IP" ]; then
  printf '\nreplicaof %s 6379\nreplica-serve-stale-data no\n' "$master_ip" >> "$conf"
  echo "[INFO] Starting Redis as replica of $master_ip:6379"
else
  echo "[INFO] Starting Redis as the Sentinel-selected master"
fi
exec redis-server "$conf"
