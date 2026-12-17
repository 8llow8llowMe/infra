#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
umask 077
project=infra-security-gateway-lab
compose=(docker compose --project-name "$project" --file docker-compose-security-gateway.yml)
host=${1:-}
ip=${2:-}
path=${3:-}

if [[ -n "$host$ip$path" ]]; then
  [[ $# == 3 && "$host" =~ ^[a-z0-9.-]+$ && "$host" == *.* && "$path" =~ ^/[a-zA-Z0-9/_-]*$ ]] ||
    { echo 'Usage: bash install-security-gateway.sh [hostname private_ipv4 public_read_only_path]' >&2; exit 1; }
  python3 -c 'import ipaddress,sys; assert ipaddress.IPv4Address(sys.argv[1]).is_private and not ipaddress.IPv4Address(sys.argv[1]).is_loopback' "$ip"
fi

if [[ -e .runtime || -e .env ]] ||
   [[ -n "$(docker ps -aq --filter "label=com.docker.compose.project=$project")" ]] ||
   [[ -n "$(docker volume ls -q --filter "label=com.docker.compose.project=$project")" ]]; then
  echo 'An existing lab or retained data was found. Use the original directory or resolve the conflict.' >&2
  exit 1
fi
available=$(awk '/^MemAvailable:/{print $2}' /proc/meminfo)
if [[ "$available" -lt 1572864 ]]; then
  echo 'At least 1.5 GiB available memory is required for this lab.' >&2
  exit 1
fi

mkdir -m 700 .runtime
printf 'GATEWAY_TEST_PORT=8443\nGATEWAY_UID=%s\nGATEWAY_GID=%s\n' "$(id -u)" "$(id -g)" > .env
: > .runtime/upstream.conf
san='DNS:gateway.test'
if [[ -n "$host" ]]; then
  san="$san,DNS:$host"
  cat > .runtime/upstream.conf <<CONF
server {
    listen 8443 ssl;
    server_name $host;
    if (\$host != $host) { return 421; }

    location = $path {
        limit_except GET { deny all; }
        if (\$is_args) { return 400; }
        access_by_lua_file /etc/nginx/gateway-access.lua;

        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-For \$remote_addr;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header Authorization "";
        proxy_set_header Cookie "";
        proxy_ssl_server_name on;
        proxy_ssl_name $host;
        proxy_ssl_verify on;
        proxy_ssl_verify_depth 3;
        proxy_ssl_trusted_certificate /etc/ssl/certs/ca-certificates.crt;
        proxy_connect_timeout 3s;
        proxy_read_timeout 8s;
        proxy_pass https://$ip;
    }

    location / { return 404; }
}
CONF
fi

openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 14 \
  -subj /CN=gateway.test -addext "subjectAltName=$san" \
  -addext 'extendedKeyUsage=serverAuth' \
  -keyout .runtime/tls.key -out .runtime/tls.crt 2>/dev/null
: > .runtime/bouncer.conf

cleanup() {
  local rc=$?
  if (( rc != 0 )); then
    "${compose[@]}" stop gateway crowdsec >/dev/null 2>&1 || true
    echo 'Lab stopped after an error. Inspect its Compose status in this directory.' >&2
  fi
}
trap cleanup EXIT
"${compose[@]}" config -q
"${compose[@]}" up -d --wait --wait-timeout 170 crowdsec
key=$("${compose[@]}" exec -T crowdsec cscli bouncers add gateway-lab -o raw </dev/null)
[[ "$key" =~ ^[A-Za-z0-9_+/-]{32,128}$ ]] || { echo 'Invalid bouncer key format' >&2; exit 1; }
template=$(< openresty/bouncer.conf.example)
printf '%s\n' "${template/__GENERATED_AT_INSTALL__/$key}" > .runtime/bouncer.conf
unset key
"${compose[@]}" run --rm --no-deps gateway -t -c /etc/nginx/gateway.conf
"${compose[@]}" up -d --wait --wait-timeout 70 gateway
bash scripts/verify-security.sh
