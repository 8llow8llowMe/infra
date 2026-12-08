#!/usr/bin/env python3
"""Check an existing Kafka cluster against a candidate Compose configuration."""
import argparse
import json
from pathlib import Path
import subprocess
import sys


DATA_TARGET = "/var/lib/kafka/data"
BROKERS = ("kafka-1", "kafka-2", "kafka-3")


class PreflightError(Exception):
    pass


def docker_json(args, description):
    try:
        result = subprocess.run(
            ["docker", *args], capture_output=True, check=True, timeout=30,
        )
        return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        # Compose and inspect can include cleartext environment values.
        raise PreflightError(f"{description} failed; check Docker and the input files") from error


def bind_source(mounts, keys, broker, origin):
    target, kind, source = keys
    data_mounts = [mount for mount in mounts if mount.get(target) == DATA_TARGET]
    if len(data_mounts) != 1 or data_mounts[0].get(kind) != "bind":
        raise PreflightError(f"{broker}: {origin} must have one data bind at {DATA_TARGET}")
    mount = data_mounts[0]
    if origin == "candidate":
        if mount.get("read_only") or (mount.get("bind") or {}).get("create_host_path") is not False:
            raise PreflightError(f"{broker}: candidate data bind must be writable and disable automatic directory creation")
    elif mount.get("RW") is not True:
        raise PreflightError(f"{broker}: existing data bind must be writable")
    path = Path(mount.get(source) or "")
    if not path.is_absolute():
        raise PreflightError(f"{broker}: {origin} data bind source must be absolute")
    try:
        return path.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise PreflightError(f"{broker}: {origin} data bind source is unavailable") from error


def verify_metadata(source, broker, cluster_id, node_id):
    try:
        with (source / "meta.properties").open(encoding="utf-8") as metadata:
            kv = (line.strip().partition("=") for line in metadata)
            properties = {key.strip(): value.strip() for key, sep, value in kv if sep}
    except (OSError, UnicodeError) as error:
        raise PreflightError(f"{broker}: cannot read the existing meta.properties") from error
    if properties.get("cluster.id") != cluster_id or properties.get("node.id") != node_id:
        raise PreflightError(f"{broker}: candidate cluster ID or node ID differs from existing data")


def preserves_log_layout(environment, node_id):
    return (str(environment.get("KAFKA_NODE_ID", "")) == node_id
            and environment.get("KAFKA_LOG_DIRS") == DATA_TARGET
            and environment.get("KAFKA_METADATA_LOG_DIR", DATA_TARGET) == DATA_TARGET)


def verify(candidate, containers, project):
    if candidate.get("name") != project:
        raise PreflightError("Candidate Compose project does not match the selected project")
    active = {container["Name"].lstrip("/"): container for container in containers}
    sources = set()
    cluster_ids = set()
    for node, broker in enumerate(BROKERS, 1):
        service = candidate["services"].get(broker) or {}
        if service.get("container_name") != broker:
            raise PreflightError(f"{broker}: candidate Compose service or container name differs")
        container = active.get(broker) or {}
        labels = container.get("Config", {}).get("Labels") or {}
        if (labels.get("com.docker.compose.project") != project
                or labels.get("com.docker.compose.service") != broker):
            raise PreflightError(f"{broker}: running container belongs to a different Compose project or service")
        state = container["State"]
        if not state.get("Running") or (state.get("Health") or {}).get("Status") != "healthy":
            raise PreflightError(f"{broker}: existing broker must be running and healthy")

        current = bind_source(container["Mounts"], ("Destination", "Type", "Source"), broker, "existing")
        proposed = bind_source(service.get("volumes", []), ("target", "type", "source"), broker, "candidate")
        if proposed != current or current in sources:
            raise PreflightError(f"{broker}: candidate must keep the existing distinct data directory")
        sources.add(current)

        environment = service.get("environment") or {}
        cluster_id = environment.get("CLUSTER_ID")
        node_id = str(node)
        running = dict(value.split("=", 1) for value in container["Config"]["Env"] if "=" in value)
        if not preserves_log_layout(running, node_id):
            raise PreflightError(f"{broker}: running broker node ID or log directory differs from the expected layout")
        if not cluster_id or not preserves_log_layout(environment, node_id):
            raise PreflightError(f"{broker}: candidate must preserve cluster ID, node ID, and log directory")
        cluster_ids.add(cluster_id)
        verify_metadata(current, broker, cluster_id, node_id)
    if len(cluster_ids) != 1:
        raise PreflightError("All brokers must belong to the same Kafka cluster")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-name", required=True, help="existing Docker Compose project name")
    parser.add_argument("--env-file", required=True, type=Path, help="candidate env file")
    parser.add_argument("--compose-file", type=Path, default=Path(__file__).with_name("docker-compose-kafka.yml"))
    args = parser.parse_args()
    try:
        candidate = docker_json(
            ["compose", "--project-name", args.project_name,
             "--env-file", str(args.env_file), "--file", str(args.compose_file),
             "config", "--format", "json"],
            "Candidate Compose rendering",
        )
        containers = docker_json(
            ["inspect", "--type", "container", *BROKERS], "Existing broker inspection",
        )
        verify(candidate, containers, args.project_name)
    except PreflightError as error:
        print(f"Kafka preflight failed: {error}", file=sys.stderr)
        return 1
    except (KeyError, TypeError, AttributeError, ValueError):
        print("Kafka preflight failed: unexpected Docker response shape", file=sys.stderr)
        return 1
    print("Kafka preflight passed: existing Compose project, three data binds, and broker metadata match")
    return 0


if __name__ == "__main__":
    sys.exit(main())
