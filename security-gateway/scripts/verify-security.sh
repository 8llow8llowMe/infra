#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
compose=(docker compose --project-name infra-security-gateway-lab --file docker-compose-security-gateway.yml)
port=$(sed -n 's/^GATEWAY_TEST_PORT=//p' .env)
url=https://gateway.test:$port
args=(--silent --show-error --max-time 8 --cacert .runtime/tls.crt --resolve "gateway.test:$port:127.0.0.1")

status() {
  curl "${args[@]}" -o /dev/null -w '%{http_code}' "$@"
}

[[ "$(status "$url/healthz")" == 204 ]]
[[ "$(status "$url/fixture")" == 200 ]]
[[ "$(status -H 'Host: unknown.test' "$url/fixture")" == 421 ]]
[[ "$(status -X POST -H 'Content-Type: application/json' -d '{"fixture":true}' "$url/fixture")" == 200 ]]
[[ "$(status -X PUT -d 'fixture' "$url/fixture")" == 403 ]]
"${compose[@]}" exec -T crowdsec cscli appsec-configs list
"${compose[@]}" exec -T crowdsec cscli collections list
"${compose[@]}" exec -T crowdsec cscli metrics show appsec

peer=$(curl "${args[@]}" --fail "$url/fixture")
python3 -c 'import ipaddress,sys; ipaddress.ip_address(sys.argv[1])' "$peer"
# The private-source default policies can be observed without sending attack payloads.
# Write a short-lived manual decision only to this isolated CrowdSec database.
decision=0
clean_decision() {
  if (( decision )); then
    "${compose[@]}" exec -T crowdsec cscli decisions delete --ip "$peer" >/dev/null 2>&1 || true
  fi
}
trap clean_decision EXIT
"${compose[@]}" exec -T crowdsec cscli decisions add --ip "$peer" --duration 2m --reason gateway-lab-check >/dev/null
decision=1
sleep 2
[[ "$(status "$url/fixture")" == 403 ]]
"${compose[@]}" exec -T crowdsec cscli decisions delete --ip "$peer" >/dev/null
decision=0
sleep 2
[[ "$(status "$url/fixture")" == 200 ]]
printf '%s\n' 'TLS, routing, application checks and temporary bouncer decision verified.'
