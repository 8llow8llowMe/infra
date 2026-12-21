#!/bin/sh
set -eu

input_chain=PLAT_KAFKA_MGMT_IN
forward_chain=PLAT_KAFKA_MGMT_FWD

valid_private_ipv4() {
    printf '%s\n' "$1" | awk -F. '
        NR != 1 || NF != 4 { bad=1 }
        { for (i=1; i<=NF; i++)
            if ($i !~ /^(0|[1-9][0-9]?[0-9]?)$/ || $i+0 > 255) bad=1
          private=($1==10 || ($1==172 && $2>=16 && $2<=31) || ($1==192 && $2==168)) }
        END { exit (bad || !private) }
    '
}

valid_port() {
    printf '%s\n' "$1" | awk '
        NR != 1 || $0 !~ /^[1-9][0-9]?[0-9]?[0-9]?[0-9]?$/ || $0+0 > 65535 { bad=1 }
        END { exit (NR != 1 || bad) }
    '
}

require_settings() {
    valid_private_ipv4 "${KAFKA_SECURE_BIND_IP:-}" &&
        valid_private_ipv4 "${KAFKA_UI_TRUSTED_IPV4:-}" &&
        valid_private_ipv4 "${KAFKA_EXPORTER_TRUSTED_IPV4:-}" &&
        valid_port "${KAFKA_UI_PORT:-}" && valid_port "${KAFKA_EXPORTER_PORT:-}" &&
        [ "$KAFKA_UI_PORT" != "$KAFKA_EXPORTER_PORT" ] || {
            echo "Kafka management firewall requires private IPv4 addresses and two distinct ports" >&2
            exit 2
        }
}

iptables_cmd() {
    iptables -w 4 "$@"
}

docker_user_active() {
    iptables_cmd -C FORWARD -j DOCKER-USER >/dev/null 2>&1
}

rules() {
    printf '%s\n' '*filter' ":${input_chain} - [0:0]" ":${forward_chain} - [0:0]" \
        "-F $input_chain" "-F $forward_chain" "-A $input_chain -i lo -j RETURN"
    for match in "$KAFKA_UI_PORT:$KAFKA_UI_TRUSTED_IPV4" "$KAFKA_EXPORTER_PORT:$KAFKA_EXPORTER_TRUSTED_IPV4"; do
        port=${match%:*}
        source=${match#*:}
        input="-p tcp -d $KAFKA_SECURE_BIND_IP/32 --dport $port"
        forward="-p tcp -m conntrack --ctdir ORIGINAL --ctorigdst $KAFKA_SECURE_BIND_IP --ctorigdstport $port"
        printf '%s\n' \
            "-A $input_chain $input -s $source/32 -j RETURN" "-A $input_chain $input -j DROP" \
            "-A $forward_chain $forward -s $source/32 -j RETURN" "-A $forward_chain $forward -j DROP"
    done
    if ! iptables_cmd -C INPUT -j "$input_chain" 2>/dev/null; then
        printf '%s\n' "-I INPUT 1 -j $input_chain"
    fi
    if ! iptables_cmd -C DOCKER-USER -j "$forward_chain" 2>/dev/null; then
        printf '%s\n' "-I DOCKER-USER 1 -j $forward_chain"
    fi
    printf '%s\n' COMMIT
}

apply() {
    docker_user_active || return 1
    rules | iptables-restore -w 4 --noflush
}

check() {
    docker_user_active &&
        iptables_cmd -C INPUT -j "$input_chain" &&
        iptables_cmd -C DOCKER-USER -j "$forward_chain" &&
        iptables_cmd -C "$input_chain" -i lo -j RETURN || return 1
    for match in "$KAFKA_UI_PORT:$KAFKA_UI_TRUSTED_IPV4" "$KAFKA_EXPORTER_PORT:$KAFKA_EXPORTER_TRUSTED_IPV4"; do
        port=${match%:*}
        source=${match#*:}
        iptables_cmd -C "$input_chain" -p tcp -d "$KAFKA_SECURE_BIND_IP/32" --dport "$port" -s "$source/32" -j RETURN &&
            iptables_cmd -C "$input_chain" -p tcp -d "$KAFKA_SECURE_BIND_IP/32" --dport "$port" -j DROP &&
            iptables_cmd -C "$forward_chain" -p tcp -m conntrack --ctdir ORIGINAL \
                --ctorigdst "$KAFKA_SECURE_BIND_IP" --ctorigdstport "$port" -s "$source/32" -j RETURN &&
            iptables_cmd -C "$forward_chain" -p tcp -m conntrack --ctdir ORIGINAL \
                --ctorigdst "$KAFKA_SECURE_BIND_IP" --ctorigdstport "$port" -j DROP || return 1
    done
}

unhook() {
    while iptables_cmd -C "$1" -j "$2" 2>/dev/null; do
        iptables_cmd -D "$1" -j "$2"
    done
    if iptables_cmd -S "$2" >/dev/null 2>&1; then
        iptables_cmd -F "$2"
        iptables_cmd -X "$2"
    fi
}

case "${1:-watch}" in
    watch)
        require_settings
        while :; do
            apply || echo "Kafka management firewall is waiting for Docker iptables rules" >&2
            sleep 15
        done
        ;;
    apply) require_settings; apply ;;
    check) require_settings; check ;;
    remove)
        unhook INPUT "$input_chain"
        unhook DOCKER-USER "$forward_chain"
        ;;
    *) echo "Usage: kafka-management-firewall [watch|apply|check|remove]" >&2; exit 2 ;;
esac
