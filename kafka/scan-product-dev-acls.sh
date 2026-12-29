#!/bin/sh
# The application and the inspection worker use distinct identities on the shared broker.
set -eu

mode=${1:-plan}
case "$mode:$#" in
    plan:0|plan:1) ;;
    audit:2|grant:2|enforce:2|relax:2|revoke:2)
        broker=$2
        case "$broker" in
            kafka-1|kafka-2|kafka-3) ;;
            *) echo '공유 Kafka의 브로커 컨테이너를 지정하세요.' >&2; exit 2 ;;
        esac
        ;;
    *) echo 'Usage: scan-product-dev-acls.sh plan | {audit|grant|enforce|relax|revoke} BROKER' >&2; exit 2 ;;
esac

bootstrap=kafka-internal-1:9092,kafka-internal-2:9092,kafka-internal-3:9092
namespace=commerce-foundry.dev
product=$namespace.product
request=$product.multipart-upload-scan-requested
result=$product.multipart-upload-scan-result
worker_group=$product.multipart-scan-worker
application=User:commerce-foundry-dev-product-service
shared=User:commerce-foundry-dev

acls() {
    docker exec "$broker" /opt/kafka/bin/kafka-acls.sh --bootstrap-server "$bootstrap" "$@"
}

change() {
    case "$mode" in
        grant|enforce) acls --add --resource-pattern-type literal "$@" ;;
        relax|revoke) acls --remove --force --resource-pattern-type literal "$@" ;;
        plan) printf '%s\n' "$*" ;;
    esac
}

allow_topic() {
    topic=$1
    shift
    change --allow-principal "$application" --topic "$topic" --operation Describe "$@"
}

allow_product() {
    # Existing product-service stock release, withdrawal and restock messaging.
    for topic in "$namespace.order.order-expired" "$namespace.order.order-canceled" "$namespace.auth.member-withdrawn"; do
        allow_topic "$topic" --operation Read
        allow_topic "$topic.dlt" --operation Write
    done
    allow_topic "$product.marketing-trigger" --operation Write
    allow_topic "$product.marketing-trigger.dlt"
    allow_topic "$request" --operation Write
    allow_topic "$result" --operation Read
    allow_topic "$result.dlt" --operation Write
    for group in "$product.order-stock-release" "$product.member-withdrawn" "$result"; do
        change --allow-principal "$application" --group "$group" --operation Read --operation Describe
    done
}

isolate_scan() {
    for topic in "$request" "$request.dlt" "$result" "$result.dlt"; do
        change --deny-principal "$shared" --deny-host '*' --topic "$topic" --operation Read --operation Write
    done
    for group in "$worker_group" "$result"; do
        change --deny-principal "$shared" --deny-host '*' --group "$group" --operation Read
    done
}

case "$mode" in
    plan) allow_product; isolate_scan ;;
    grant|revoke) allow_product ;;
    enforce|relax) isolate_scan ;;
    audit)
        for topic in "$request" "$request.dlt" "$result" "$result.dlt"; do
            acls --list --resource-pattern-type match --topic "$topic"
        done
        for group in "$worker_group" "$result"; do
            acls --list --resource-pattern-type match --group "$group"
        done
        ;;
esac
