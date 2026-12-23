#!/bin/sh
set -eu

if [ "$#" -ne 1 ] || [ "$1" != commerce-foundry-dev ]; then
    echo 'Usage: stop-containers.sh commerce-foundry-dev' >&2
    exit 2
fi

containers=$(docker ps -a --no-trunc --filter "label=io.commerce-foundry.multipart-scan.service=$1" --format '{{.ID}} {{.Names}}')
printf '%s\n' "$containers" | while read -r id name; do
    case "$name" in
        multipart-read-*|multipart-scan-*)
            if ! docker rm -f "$id" >/dev/null 2>&1 && docker inspect "$id" >/dev/null 2>&1; then
                printf 'cleanup failed for %s\n' "$name" >&2
                exit 1
            fi
            ;;
    esac
done
