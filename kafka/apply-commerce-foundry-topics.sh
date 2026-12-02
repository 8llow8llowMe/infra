#!/bin/sh
# Commerce Foundry create-topics.sh dev|prod 출력으로 누락된 토픽을 생성한다.
set -eu

if [ "$#" -ne 3 ]; then
    echo "Usage: $0 BROKER_CONTAINER dev|prod TOPICS_MANIFEST" >&2
    exit 2
fi

broker=$1
environment=$2
manifest=$3
bootstrap=kafka-internal-1:9092,kafka-internal-2:9092,kafka-internal-3:9092
case "$environment" in
    dev) partitions=3 ;;
    prod) partitions=6 ;;
    *) echo "dev 또는 prod를 선택하세요." >&2; exit 2 ;;
esac

# 전체 목록의 이름과 설정을 먼저 검증한 뒤 브로커에 쓰기 시작한다.
if ! entries=$(awk -v prefix="commerce-foundry.$environment." -v partitions="$partitions" '
    NF == 0 || $1 ~ /^#/ { next }
    {
        suffix = substr($1, length(prefix) + 1)
        if (NF != 4 || index($1, prefix) != 1 || suffix !~ /^[a-z0-9]+[.][a-z0-9]+(-[a-z0-9]+)+([.]dlt)?$/ ||
            $2 != partitions || $3 != 3 || $4 !~ /^[1-9][0-9]*$/ || seen[$1]++) exit 1
        print $1, $4
    }
' "$manifest"); then
    echo "토픽 목록이 선택한 환경 또는 파티션·복제 규칙과 맞지 않습니다." >&2
    exit 2
fi
if [ -z "$entries" ]; then
    echo "토픽 목록이 비어 있습니다." >&2
    exit 2
fi

printf '%s\n' "$entries" | while read -r topic retention; do
    docker exec "$broker" /opt/kafka/bin/kafka-topics.sh --bootstrap-server "$bootstrap" \
        --create --if-not-exists --topic "$topic" --partitions "$partitions" --replication-factor 3 \
        --config "retention.ms=$retention"
done
