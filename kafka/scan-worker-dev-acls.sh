#!/bin/sh
# The shared cluster's internal admin listener is used only for explicit grant/revoke.
set -eu

mode=${1:-plan}
case "$mode:$#" in
    plan:0|plan:1) ;;
    grant:2|revoke:2)
        broker=$2
        case "$broker" in
            kafka-1|kafka-2|kafka-3) ;;
            *) echo 'Select a shared Kafka broker container.' >&2; exit 2 ;;
        esac
        ;;
    *) echo 'Usage: scan-worker-dev-acls.sh plan | grant BROKER | revoke BROKER' >&2; exit 2 ;;
esac

principal=User:commerce-foundry-dev-multipart-scan-worker
bootstrap=kafka-internal-1:9092,kafka-internal-2:9092,kafka-internal-3:9092
product=commerce-foundry.dev.product
group=$product.multipart-scan-worker

manage() {
    resource=$1
    name=$2
    operation=$3
    if [ "$mode" = plan ]; then
        printf '%s %s %s %s Describe\n' "$principal" "$resource" "$name" "$operation"
        return
    fi

    case "$mode" in
        grant) set -- --add ;;
        revoke) set -- --remove --force ;;
    esac
    docker exec "$broker" /opt/kafka/bin/kafka-acls.sh --bootstrap-server "$bootstrap" \
        "$@" --allow-principal "$principal" --resource-pattern-type literal \
        "$resource" "$name" --operation "$operation" --operation Describe
}

manage --topic "$product.multipart-upload-scan-requested" Read
manage --topic "$product.multipart-upload-scan-result" Write
manage --topic "$product.multipart-upload-scan-requested.dlt" Write
manage --group "$group" Read
manage --transactional-id "$group.v1" Write
