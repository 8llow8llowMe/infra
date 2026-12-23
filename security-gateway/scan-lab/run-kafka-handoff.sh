#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $# != 2 ]]; then
    printf 'usage: %s SCAN_LAB_IMAGE SIGNATURE_ROOT\n' "$0" >&2
    exit 2
fi

lab_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
image=$1
snapshot=$(python3 "$lab_dir/../scanner-signatures/snapshot.py" check "$2")
database=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["path"])' <<<"$snapshot")
docker image inspect "$image" apache/kafka:4.3.1 >/dev/null

scratch=$(mktemp -d)
broker=
cleanup() {
    if [[ -n $broker ]] && docker inspect "$broker" >/dev/null 2>&1; then
        docker rm -f "$broker" >/dev/null || printf 'cleanup failed for isolated broker %s\n' "$broker" >&2
    fi
    rm -rf -- "$scratch"
}
trap cleanup EXIT
mkdir "$scratch/fixtures"

scanner=(
    docker run --rm --pull never --network none --read-only --cap-drop ALL
    --security-opt no-new-privileges --cpus 1 --memory 3584m --memory-swap 3584m
    --pids-limit 96 --tmpfs /tmp:rw,noexec,nosuid,size=128m
    --user "$(id -u):$(id -g)" --entrypoint /usr/bin/python3
)
program=/opt/scan-lab/kafka_handoff.py
"${scanner[@]}" --mount "type=bind,src=$scratch/fixtures,dst=/fixtures" \
    "$image" -B "$program" fixture >"$scratch/input"

# The standalone broker and every CLI process are reachable only via the
# container's loopback. The topic name is the dev contract on this fresh broker.
broker=$(docker run -d --pull never --network none --hostname scan-kafka --add-host scan-kafka:127.0.0.1 \
    --cpus 1 --memory 768m \
    --memory-swap 768m --pids-limit 256 \
    -e KAFKA_HEAP_OPTS='-Xms128m -Xmx256m' \
    -e KAFKA_OPTS=-XX:ActiveProcessorCount=2 \
    -e KAFKA_NUM_NETWORK_THREADS=2 -e KAFKA_NUM_IO_THREADS=2 -e KAFKA_BACKGROUND_THREADS=2 \
    -e KAFKA_NODE_ID=1 -e KAFKA_PROCESS_ROLES=broker,controller \
    -e KAFKA_CONTROLLER_QUORUM_VOTERS=1@127.0.0.1:9093 \
    -e KAFKA_LISTENERS=PLAINTEXT://127.0.0.1:9092,CONTROLLER://127.0.0.1:9093 \
    -e KAFKA_ADVERTISED_LISTENERS=PLAINTEXT://127.0.0.1:9092 \
    -e KAFKA_LISTENER_SECURITY_PROTOCOL_MAP=CONTROLLER:PLAINTEXT,PLAINTEXT:PLAINTEXT \
    -e KAFKA_CONTROLLER_LISTENER_NAMES=CONTROLLER \
    -e KAFKA_OFFSETS_TOPIC_REPLICATION_FACTOR=1 -e KAFKA_GROUP_INITIAL_REBALANCE_DELAY_MS=0 \
    -e KAFKA_AUTO_CREATE_TOPICS_ENABLE=false apache/kafka:4.3.1)

bootstrap=127.0.0.1:9092
bin=/opt/kafka/bin
topic=commerce-foundry.dev.product.multipart-upload-scan-requested
ready=false
for ((attempt = 0; attempt < 4; attempt++)); do
    if [[ $(docker inspect --format '{{.State.Running}}' "$broker") != true ]]; then
        break
    fi
    if timeout 20 docker exec "$broker" "$bin/kafka-topics.sh" \
        --bootstrap-server "$bootstrap" --list >"$scratch/ready" 2>&1; then
        ready=true
        break
    fi
    sleep 1
done
if [[ $ready != true ]]; then
    printf 'isolated broker did not become ready\n' >&2
    if [[ -f $scratch/ready ]]; then tail -8 "$scratch/ready" >&2; fi
    docker logs --tail 15 "$broker" >&2
    exit 1
fi

timeout 30 docker exec "$broker" "$bin/kafka-topics.sh" --bootstrap-server "$bootstrap" \
    --create --topic "$topic" --partitions 1 --replication-factor 1 >/dev/null
timeout 30 docker exec -i "$broker" "$bin/kafka-console-producer.sh" \
    --bootstrap-server "$bootstrap" --topic "$topic" --reader-property parse.key=true <"$scratch/input"
timeout 35 docker exec "$broker" "$bin/kafka-console-consumer.sh" \
    --bootstrap-server "$bootstrap" --topic "$topic" --group commerce-foundry.dev.product.multipart-scan-worker \
    --from-beginning --max-messages 3 --timeout-ms 15000 --formatter-property print.key=true >"$scratch/received"
if ! cmp -s "$scratch/input" "$scratch/received"; then
    printf 'Kafka fixture transport differs: sent=%s lines, received=%s lines\n' \
        "$(wc -l <"$scratch/input")" "$(wc -l <"$scratch/received")" >&2
    exit 1
fi

"${scanner[@]}" -i --mount "type=bind,src=$scratch/fixtures,dst=/fixtures,readonly" \
    --mount "type=bind,src=$database,dst=/var/lib/clamav,readonly" \
    "$image" -B "$program" verify <"$scratch/received"
