#!/usr/bin/env bash
set -euo pipefail

role=${1:-}
action=${2:-}
case "$role" in
  gateway)
    service=multipart-gateway
    compose_file=docker-compose-multipart-gateway.yml
    port=18443
    ;;
  relay)
    service=relay
    compose_file=docker-compose-storage-relay.yml
    port=19443
    ;;
  *) echo 'Usage: run-private-multipart.sh gateway|relay validate|up|down|unprotect' >&2; exit 2 ;;
esac
case "$action" in
  validate|up|down|unprotect) ;;
  *) echo 'Expected validate, up, down or unprotect.' >&2; exit 2 ;;
esac

# systemd owns restarts so every start passes through the firewall check.
export MULTIPART_RESTART_POLICY=no
compose=(/usr/bin/docker compose --env-file compose.env -f "$compose_file")
if [[ "$action" == down ]]; then
  exec "${compose[@]}" down
fi

peer=${MULTIPART_TRUSTED_PEER:?set the other host private IPv4}
bind_ip=$("${compose[@]}" config --format json | /usr/bin/python3 -c '
import ipaddress
import json
import sys

service, port, peer_arg = sys.argv[1:]
config = json.load(sys.stdin)["services"][service]
ports = config.get("ports", [])
if len(ports) != 1:
    raise SystemExit("Expected one published port")
binding = ports[0]
if str(binding.get("published")) != port or binding.get("protocol", "tcp") != "tcp":
    raise SystemExit(f"Expected private TCP port {port}")
if config.get("restart") != "no":
    raise SystemExit("Expected systemd to own container restarts")

private_networks = [ipaddress.IPv4Network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
bind = ipaddress.IPv4Address(binding.get("host_ip", "0.0.0.0"))
peer = ipaddress.IPv4Address(peer_arg)
if bind == peer or any(not any(address in net for net in private_networks) for address in (bind, peer)):
    raise SystemExit("Expected distinct RFC1918 bind and peer IPv4 addresses")
print(bind)
' "$service" "$port" "$peer")

if [[ "$action" == validate ]]; then
  printf '%s publish: %s:%s, trusted peer: %s\n' "$role" "$bind_ip" "$port" "$peer"
  exit 0
fi

iptables=(/usr/sbin/iptables -w 5)
comment="infra-private-multipart-$role"
rule=(-p tcp '!' -s "$peer/32" -m conntrack --ctdir ORIGINAL --ctorigdst "$bind_ip/32"
      --ctorigdstport "$port" -m comment --comment "$comment" -j DROP)
if [[ "$action" == unprotect ]]; then
  if [[ -n "$("${compose[@]}" ps --status running -q)" ]]; then
    echo 'Stop the Compose project before removing its firewall rule.' >&2
    exit 1
  fi
  "${iptables[@]}" -D DOCKER-USER "${rule[@]}"
  exit 0
fi

if ! "${iptables[@]}" -C DOCKER-USER "${rule[@]}" 2>/dev/null; then
  "${iptables[@]}" -I DOCKER-USER 1 "${rule[@]}"
fi
top_rule=$("${iptables[@]}" -S DOCKER-USER 1)
if [[ "$top_rule" != *"--comment $comment "* && "$top_rule" != *"--comment \"$comment\" "* ]]; then
  echo "Expected $comment at the head of DOCKER-USER. Check rule order before restarting." >&2
  exit 1
fi
exec "${compose[@]}" up --no-color --exit-code-from "$service"
