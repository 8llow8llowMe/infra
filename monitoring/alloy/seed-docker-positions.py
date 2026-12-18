#!/usr/bin/env python3
"""Seed Alloy's Docker cursor file from a stopped Promtail 3.2 positions snapshot."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess

import yaml


# Keep in sync with the discovery.relabel "cursor_labels" block in docker.alloy.
DOCKER_LABELS = (
    "com.docker.compose.project",
    "com.docker.compose.service",
    "observability.project",
    "observability.group",
    "observability.service",
    "observability.env",
    "observability.application",
    "observability.deployment",
)
CURSOR = re.compile(r"cursor-[a-f0-9]{64}\Z")


def docker_targets():
    ids = subprocess.check_output(["docker", "ps", "-q", "--no-trunc"], text=True).split()
    if not ids:
        return []

    target_format = '{"id":{{json .ID}},"name":{{json .Name}},"labels":{{json .Config.Labels}}}'
    targets = subprocess.check_output(
        ["docker", "inspect", "--format", target_format, *ids],
        text=True,
        encoding="utf-8",
    )
    result = []
    for line in targets.splitlines():
        target = json.loads(line)
        metadata = target["labels"] or {}
        labels = {
            "__meta_docker_container_id": target["id"],
            "__meta_docker_container_name": target["name"],
        }
        for key in DOCKER_LABELS:
            if metadata.get(key):
                labels["__meta_docker_container_label_" + key.replace(".", "_")] = metadata[key]
        result.append(labels)
    return result


def seed(snapshot, state):
    positions = yaml.safe_load(snapshot.read_text(encoding="utf-8"))["positions"]
    if not isinstance(positions, dict) or not positions:
        raise ValueError("expected a non-empty Promtail positions map")
    cursors = {}
    for key, value in positions.items():
        if isinstance(key, str) and CURSOR.fullmatch(key):
            value = str(value)
            if not re.fullmatch(r"[0-9]+", value):
                raise ValueError("non-numeric Docker cursor in Promtail snapshot")
            cursors[key] = value
    if not cursors:
        raise ValueError("no Docker cursors found in Promtail snapshot")

    entries = []
    for labels in docker_targets():
        key = "cursor-" + labels["__meta_docker_container_id"]
        if key not in cursors:
            continue
        # Alloy v1.23 uses the sorted model.LabelSet string as part of its key.
        fields = [f"{label}={json.dumps(value, ensure_ascii=False)}" for label, value in sorted(labels.items())]
        label_set = "{" + ", ".join(fields) + "}"
        entries.append(f"  ? path: {key}\n    labels: {json.dumps(label_set, ensure_ascii=False)}\n  : {json.dumps(cursors[key])}\n")
    if not entries:
        raise ValueError("no saved Promtail cursors match running Docker containers")

    output = state / "loki.source.docker.containers" / "positions.yml"
    output.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.write("positions:\n")
        file.writelines(entries)
    print(f"Seeded {len(entries)} Docker cursors. Containers without a saved cursor start at retained history.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="positions.yaml saved after Promtail stopped")
    parser.add_argument("state", type=Path, help="new Alloy docker-data directory")
    args = parser.parse_args()
    try:
        seed(args.snapshot, args.state)
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Could not import Docker positions: {exc}\n")


if __name__ == "__main__":
    main()
