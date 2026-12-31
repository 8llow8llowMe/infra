#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
umask 077
compose=(docker compose -p infra-security-gateway-lab -f docker-compose-security-gateway.yml -f docker-compose-multipart-test.yml)
image=${1:-}
[[ "$image" =~ ^sha256:[a-f0-9]{64}$ ]] || { echo 'Supply the verified local image ID of the MinIO fixture.' >&2; exit 1; }
export GATEWAY_FIXTURE_MINIO_IMAGE="$image"
browser_origin=${GATEWAY_FIXTURE_BROWSER_ORIGIN:-https://admin.gateway.test}
if [[ ! "$browser_origin" =~ ^https://[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:[1-9][0-9]{0,4})?$ ]] ||
   { [[ "$browser_origin" =~ :([0-9]+)$ ]] && (( BASH_REMATCH[1] > 65535 )); }; then
  echo 'GATEWAY_FIXTURE_BROWSER_ORIGIN must be an HTTPS origin without a path.' >&2
  exit 1
fi
export GATEWAY_FIXTURE_BROWSER_ORIGIN="$browser_origin"
GATEWAY_FIXTURE_VERSIONED=${GATEWAY_FIXTURE_VERSIONED:-0}
case "$GATEWAY_FIXTURE_VERSIONED" in
  0|1) export GATEWAY_FIXTURE_VERSIONED ;;
  *) echo 'GATEWAY_FIXTURE_VERSIONED must be 0 or 1.' >&2; exit 1 ;;
esac
GATEWAY_FIXTURE_VOLUME="infra-security-gateway-lab-fixture-$(openssl rand -hex 8)"
export GATEWAY_FIXTURE_VOLUME
test -s .runtime/tls.crt
test -s .runtime/bouncer.conf
python3 -c 'import boto3'
if [[ $(awk '/^MemAvailable:/{print $2}' /proc/meminfo) -lt 1310720 ]]; then
  echo 'The running lab requires 1.25 GiB additional available memory for this test.' >&2
  exit 1
fi
if [[ -e .runtime/minio || -e .runtime/multipart-test-origin.conf ]] ||
   docker volume inspect "$GATEWAY_FIXTURE_VOLUME" >/dev/null 2>&1 ||
   [[ -n "$(docker ps -aq --filter label=com.docker.compose.project=infra-security-gateway-lab --filter label=com.docker.compose.service=fixture-minio)" ]]; then
  echo 'Existing fixture data found. Use the original workspace to inspect or stop it.' >&2
  exit 1
fi
cleanup() {
  local rc=$?
  if docker compose -p infra-security-gateway-lab -f docker-compose-security-gateway.yml \
      up -d --no-deps --wait --wait-timeout 60 gateway >/dev/null; then
    rm -f -- .runtime/multipart-test-origin.conf
  else
    rc=1
  fi
  "${compose[@]}" stop fixture-minio >/dev/null 2>&1 || true
  if (( rc == 0 )); then
    "${compose[@]}" rm -f fixture-minio >/dev/null || exit 1
    [[ $(docker volume inspect --format '{{index .Labels "com.docker.compose.project"}}/{{index .Labels "com.docker.compose.volume"}}' "$GATEWAY_FIXTURE_VOLUME") == infra-security-gateway-lab/fixture-data ]] || exit 1
    docker volume rm "$GATEWAY_FIXTURE_VOLUME" >/dev/null || exit 1
    rm -- .runtime/minio/user .runtime/minio/password .runtime/minio/volume \
      .runtime/minio/ca.crt .runtime/minio/tls/public.crt .runtime/minio/tls/private.key
    rmdir -- .runtime/minio/tls .runtime/minio
  fi
  return "$rc"
}
mkdir -m 700 .runtime/minio
mkdir -m 700 .runtime/minio/tls
printf 'fixture-%s' "$(openssl rand -hex 8)" > .runtime/minio/user
openssl rand -hex 32 | tr -d '\n' > .runtime/minio/password
printf '%s\n' "$GATEWAY_FIXTURE_VOLUME" > .runtime/minio/volume
printf '"%s" $http_origin;\n' "$browser_origin" > .runtime/multipart-test-origin.conf
# Keep the CA signing key and certificate request out of both containers.
(
  cert_work=$(mktemp -d)
  trap 'rm -f -- "$cert_work"/ca.key "$cert_work"/server.csr "$cert_work"/server.ext; rmdir -- "$cert_work"' EXIT
  openssl req -new -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -noenc -days 2 \
    -keyout "$cert_work/ca.key" -out .runtime/minio/ca.crt -subj '/CN=Gateway fixture CA' \
    -addext 'basicConstraints=critical,CA:TRUE,pathlen:0' -addext 'keyUsage=critical,keyCertSign,cRLSign'
  openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:P-256 -noenc \
    -keyout .runtime/minio/tls/private.key -out "$cert_work/server.csr" -subj '/CN=minio.fixture.test'
  cat > "$cert_work/server.ext" <<'EOF'
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature
extendedKeyUsage=serverAuth
subjectAltName=DNS:minio.fixture.test,IP:127.0.0.1
EOF
  openssl x509 -req -in "$cert_work/server.csr" -CA .runtime/minio/ca.crt \
    -CAkey "$cert_work/ca.key" -days 2 -extfile "$cert_work/server.ext" -out .runtime/minio/tls/public.crt
)
trap cleanup EXIT
"${compose[@]}" config -q
"${compose[@]}" up -d --no-deps fixture-minio
"${compose[@]}" up -d --no-deps --wait --wait-timeout 60 gateway
python3 scripts/verify-multipart.py
if "${compose[@]}" logs --no-color gateway 2>&1 | grep -Ei 'X-Amz-(Signature|Credential)|UploadId=' >/dev/null; then
  echo 'A signed query appeared in gateway logs.' >&2
  exit 1
fi
echo 'Gateway log checked for signed query parameters.'
