#!/usr/bin/env python3
"""Verify the TLS material and listener boundaries of a Kafka Compose candidate."""
import argparse
import ipaddress
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit


BROKERS = ("kafka-1", "kafka-2", "kafka-3")
MANAGERS = {*BROKERS, "kafka-ui", "kafka-exporter"}
SECURITY_DIR = "/etc/kafka/secrets"
PRIVATE_IPV4 = tuple(ipaddress.ip_network(value) for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"))
PROTOCOLS = {
    "PLAINTEXT": "PLAINTEXT",
    "CONTROLLER": "PLAINTEXT",
    "SASL_SSL": "SASL_SSL",
}
BROKER_TLS = {
    "KAFKA_AUTHORIZER_CLASS_NAME": "org.apache.kafka.metadata.authorizer.StandardAuthorizer",
    "KAFKA_ALLOW_EVERYONE_IF_NO_ACL_FOUND": "false",
    "KAFKA_SUPER_USERS": "User:ANONYMOUS",
    "KAFKA_SASL_ENABLED_MECHANISMS": "SCRAM-SHA-512",
    "KAFKA_SSL_KEYSTORE_TYPE": "PKCS12",
    "KAFKA_SSL_KEYSTORE_FILENAME": "broker.p12",
    "KAFKA_SSL_KEYSTORE_CREDENTIALS": "broker-password",
    "KAFKA_SSL_KEY_CREDENTIALS": "broker-password",
    "KAFKA_INTER_BROKER_LISTENER_NAME": "PLAINTEXT",
    "KAFKA_CONTROLLER_LISTENER_NAMES": "CONTROLLER",
    "KAFKA_OPTS": f"-Djava.security.auth.login.config={SECURITY_DIR}/scram-jaas.conf",
}


class PreflightError(Exception):
    pass


def run(command, description, *, data=None):
    try:
        return subprocess.run(command, input=data, capture_output=True, check=True, timeout=25).stdout
    except (OSError, subprocess.SubprocessError) as error:
        # The files and rendered Compose model can contain private material.
        raise PreflightError(f"{description} failed") from error


def endpoints(value):
    listeners = {}
    for item in value.split(","):
        name, address = item.split("://", 1)
        endpoint = urlsplit("//" + address)
        if name in listeners or not endpoint.port or endpoint.username or endpoint.password or endpoint.path or endpoint.query or endpoint.fragment:
            raise ValueError("unexpected listener")
        listeners[name] = (endpoint.hostname, endpoint.port)
    return listeners


def verify_compose(candidate):
    private = candidate["networks"]["kafka-private"]
    if (private.get("driver") != "bridge" or private.get("external") or not private.get("internal")
            or private.get("driver_opts", {}).get("com.docker.network.bridge.gateway_mode_ipv4") != "isolated"):
        raise PreflightError("Kafka management network must be internal and isolated")

    services = candidate["services"]
    members = {name for name, service in services.items() if "kafka-private" in (service.get("networks") or {})}
    if members != MANAGERS:
        raise PreflightError("Unexpected Kafka management network membership")

    security_dirs, hosts, published = set(), set(), set()
    for broker in BROKERS:
        service = services[broker]
        environment = service["environment"]
        protocols = environment["KAFKA_LISTENER_SECURITY_PROTOCOL_MAP"].split(",")
        if len(protocols) != len(PROTOCOLS) or dict(pair.split(":", 1) for pair in protocols) != PROTOCOLS:
            raise PreflightError(f"{broker}: listener security protocol map differs")
        if any(environment.get(key) != value for key, value in BROKER_TLS.items()):
            raise PreflightError(f"{broker}: candidate TLS, SCRAM or ACL settings differ")

        ports = service.get("ports", [])
        if len(ports) != 1:
            raise PreflightError(f"{broker}: publish only the TLS broker port")
        port = ports[0]
        host_ip = ipaddress.ip_address(port.get("host_ip", "0.0.0.0"))
        if not any(host_ip in network for network in PRIVATE_IPV4) or port.get("protocol", "tcp") != "tcp":
            raise PreflightError(f"{broker}: require an explicit private IPv4 port binding")
        external_port = int(port["published"])
        management = service["networks"]["kafka-private"]
        admin_ip = management["ipv4_address"]
        admin_name = f"kafka-internal-{broker.rsplit('-', 1)[-1]}"
        listener = endpoints(environment["KAFKA_LISTENERS"])
        advertised = endpoints(environment["KAFKA_ADVERTISED_LISTENERS"])
        if (listener != {"PLAINTEXT": (admin_ip, 9092), "CONTROLLER": (admin_ip, 9093), "SASL_SSL": (None, 19092)}
                or int(port["target"]) != 19092 or set(advertised) != {"PLAINTEXT", "SASL_SSL"}
                or advertised["SASL_SSL"][1] != external_port or not advertised["SASL_SSL"][0]
                or advertised["PLAINTEXT"] != (admin_name, 9092) or admin_name not in management.get("aliases", [])
                or external_port in published):
            raise PreflightError(f"{broker}: management binding or published TLS listener differs")
        published.add(external_port)
        hosts.add(advertised["SASL_SSL"][0])

        mounts = [mount for mount in service.get("volumes", []) if mount.get("target") == SECURITY_DIR]
        if (len(mounts) != 1 or mounts[0].get("type") != "bind" or mounts[0].get("read_only") is not True
                or (mounts[0].get("bind") or {}).get("create_host_path") is not False):
            raise PreflightError(f"{broker}: require an existing read-only security bind")
        source = Path(mounts[0]["source"])
        if not source.is_absolute():
            raise PreflightError(f"{broker}: security bind source must be absolute")
        security_dirs.add(source.resolve(strict=True))
    if len(security_dirs) != 1 or len(hosts) != 1:
        raise PreflightError("Three brokers must use the same security directory and advertised hostname")
    return next(iter(security_dirs)), next(iter(hosts))


def check_broker_permission(path, *, directory=False):
    info = path.lstat()
    expected_type = stat.S_ISDIR if directory else stat.S_ISREG
    owner, group = (0o100, 0o010) if directory else (0o400, 0o040)
    if info.st_uid == 1000:
        permitted = info.st_mode & owner
    elif info.st_gid == 1000:
        permitted = info.st_mode & group
    else:
        permitted = False
    if not expected_type(info.st_mode) or not permitted or info.st_mode & 0o027:
        raise PreflightError(f"{path.name}: require restricted access for broker UID/GID 1000")


def verify_tls(directory, hostname, ca_file, valid_days):
    check_broker_permission(directory, directory=True)
    for name in ("broker.p12", "broker-password", "scram-jaas.conf"):
        check_broker_permission(directory / name)
    expected_jaas = Path(__file__).with_name("scram-jaas.conf").read_bytes()
    if (directory / "scram-jaas.conf").read_bytes().split() != expected_jaas.split():
        raise PreflightError("Mounted JAAS configuration must match the repository SCRAM configuration")

    source = ["openssl", "pkcs12", "-in", str(directory / "broker.p12"), "-passin", f"file:{directory / 'broker-password'}"]
    leaf = run([*source, "-clcerts", "-nokeys"], "PKCS12 leaf certificate extraction")
    chain = run([*source, "-cacerts", "-nokeys"], "PKCS12 certificate chain extraction")
    cert_pub = run(["openssl", "x509", "-pubkey", "-noout"], "Certificate public key verification", data=leaf)
    private_key = run([*source, "-nocerts", "-noenc"], "PKCS12 private key verification")
    key_pub = run(["openssl", "pkey", "-pubout"], "PKCS12 public key verification", data=private_key)
    if cert_pub != key_pub:
        raise PreflightError("PKCS12 server certificate does not match its private key")

    san = run(["openssl", "x509", "-noout", "-ext", "subjectAltName"], "Certificate SAN verification", data=leaf)
    names = [part.strip().casefold() for line in san.decode().splitlines()[1:] for part in line.split(",")]
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        verify_option, expected_san = "-verify_hostname", f"dns:{hostname}".casefold()
    else:
        verify_option, expected_san = "-verify_ip", f"ip address:{address}".casefold()
    if expected_san not in names:
        raise PreflightError("PKCS12 certificate SAN does not include the advertised Kafka host")

    with tempfile.TemporaryDirectory(prefix="kafka-cert-check-") as temp:
        leaf_path = Path(temp) / "leaf.pem"
        leaf_path.write_bytes(leaf)
        command = ["openssl", "verify", "-no-CApath", "-no-CAstore",
                   "-purpose", "sslserver", "-CAfile", str(ca_file), verify_option, hostname]
        if b"-----BEGIN CERTIFICATE-----" in chain:
            chain_path = Path(temp) / "chain.pem"
            chain_path.write_bytes(chain)
            command.extend(["-untrusted", str(chain_path)])
        run([*command, str(leaf_path)], "TLS trust verification")
        expires_after = str(int(time.time()) + valid_days * 86400)
        run([*command, "-attime", expires_after, str(leaf_path)], "TLS validity window verification")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-name", required=True)
    parser.add_argument("--env-file", required=True, type=Path)
    parser.add_argument("--compose-file", type=Path, default=Path(__file__).with_name("docker-compose-kafka.yml"))
    parser.add_argument("--trusted-ca", required=True, type=Path)
    parser.add_argument("--min-valid-days", type=int, default=7)
    args = parser.parse_args()
    if args.min_valid_days < 1:
        parser.error("--min-valid-days must be at least 1")
    try:
        model = run(["docker", "compose", "--project-name", args.project_name, "--env-file", str(args.env_file),
                     "--file", str(args.compose_file), "config", "--format", "json"], "Candidate Compose rendering")
        directory, hostname = verify_compose(json.loads(model))
        verify_tls(directory, hostname, args.trusted_ca.resolve(strict=True), args.min_valid_days)
    except PreflightError as error:
        print(f"Kafka security preflight failed: {error}", file=sys.stderr)
        return 1
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, AttributeError):
        print("Kafka security preflight failed: candidate model or TLS input is unavailable", file=sys.stderr)
        return 1
    print("Kafka security preflight passed: candidate listener boundaries, TLS files, SAN and certificate chain")
    return 0


if __name__ == "__main__":
    sys.exit(main())
