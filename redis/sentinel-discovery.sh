# Shared by the Redis and Sentinel entrypoints. This deployment uses fixed IPv4 hosts.
REDIS_SENTINEL_HOSTS="${REDIS_SENTINEL_HOSTS:-192.168.0.11 192.168.0.12 192.168.0.13}"
REDIS_SENTINEL_BOOTSTRAP_IP="${REDIS_SENTINEL_BOOTSTRAP_IP:-192.168.0.11}"

validate_redis_topology() {
  printf '%s\n' "$REDIS_SENTINEL_HOSTS" | awk \
    -v local_ip="$REDIS_ANNOUNCE_IP" -v bootstrap_ip="$REDIS_SENTINEL_BOOTSTRAP_IP" '
    function valid_ipv4(ip, octets, i) {
      if (split(ip, octets, "[.]") != 4) return 0
      for (i = 1; i <= 4; i++)
        if (octets[i] !~ /^(0|[1-9][0-9]*)$/ || octets[i] > 255) return 0
      return 1
    }
    NF != 3 { exit 1 }
    {
      for (i = 1; i <= NF; i++) {
        if (!valid_ipv4($i) || seen[$i]++) exit 1
      }
      if (!seen[local_ip] || !seen[bootstrap_ip]) exit 1
    }'
}

discover_redis_master() {
  for sentinel_host in $REDIS_SENTINEL_HOSTS; do
    response=$(timeout 2 redis-cli -h "$sentinel_host" -p 26379 --raw \
      SENTINEL MASTER master-redis 2>/dev/null) || continue

    printf '%s\n' "$response" | awk -v hosts="$REDIS_SENTINEL_HOSTS" '
      NR % 2 == 1 {key = $0; next}
      { fields[key] = $0 }
      END {
        n = split(hosts, members, " ")
        for (i = 1; i <= n; i++) if (fields["ip"] == members[i]) eligible = 1
        flags = "," fields["flags"] ","
        if (eligible && fields["port"] == "6379" &&
            fields["config-epoch"] ~ /^[0-9]+$/ && flags ~ /,master,/) {
          print fields["ip"], fields["config-epoch"], (flags ~ /,failover_in_progress,/)
        }
      }'
  done | awk '
    {
      epoch = $2 + 0
      if (NR == 1 || epoch > latest) latest = epoch
      if ($3) failing_over[epoch] = 1
      votes[epoch, $1]++
      candidates[$1] = 1
    }
    END {
      if (!failing_over[latest])
        for (candidate in candidates)
          if (votes[latest, candidate] >= 2) {print candidate; exit 0}
      exit 1
    }'
}
