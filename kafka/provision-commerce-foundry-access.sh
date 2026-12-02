#!/bin/sh
# 기존 Kafka 데이터 경로와 별개로, 보안 모드의 내부 관리자 리스너에 ACL을 등록한다.
set -eu

if [ "$#" -ne 3 ]; then
    echo "Usage: $0 BROKER_CONTAINER DEV_PASSWORD_FILE PROD_PASSWORD_FILE" >&2
    exit 2
fi

broker=$1
bootstrap=kafka-internal-1:9092,kafka-internal-2:9092,kafka-internal-3:9092
dev_password=$(cat "$2")
prod_password=$(cat "$3")
for password in "$dev_password" "$prod_password"; do
    if [ "${#password}" -ne 64 ] || ! printf '%s\n' "$password" | grep -Eq '^[0-9a-f]{64}$'; then
        echo "각 자격증명은 32바이트 난수를 소문자 16진수로 저장해야 합니다." >&2
        exit 2
    fi
done
if [ "$dev_password" = "$prod_password" ]; then
    echo "dev와 prod에는 서로 다른 비밀번호가 필요합니다." >&2
    exit 2
fi

# 자격증명을 프로세스 인자에 넣지 않는다. /dev/stdin에는 Kafka CLI의 properties 형식으로 전달한다.
provision() {
    environment=$1
    secret=$2
    principal=commerce-foundry-$environment
    prefix=commerce-foundry.$environment.

    if ! printf 'SCRAM-SHA-512=iterations=8192,password=%s\n' "$secret" |
        docker exec -i "$broker" /opt/kafka/bin/kafka-configs.sh --bootstrap-server "$bootstrap" \
            --alter --entity-type users --entity-name "$principal" --add-config-file /dev/stdin >/dev/null 2>&1; then
        echo "Kafka SCRAM 설정 실패 (환경: $environment)" >&2
        return 1
    fi

    docker exec "$broker" /opt/kafka/bin/kafka-acls.sh --bootstrap-server "$bootstrap" \
        --add --allow-principal "User:$principal" --resource-pattern-type prefixed \
        --topic "$prefix" --operation Read --operation Write --operation Describe

    docker exec "$broker" /opt/kafka/bin/kafka-acls.sh --bootstrap-server "$bootstrap" \
        --add --allow-principal "User:$principal" --resource-pattern-type prefixed \
        --group "$prefix" --operation Read --operation Describe
}

provision dev "$dev_password"
provision prod "$prod_password"
