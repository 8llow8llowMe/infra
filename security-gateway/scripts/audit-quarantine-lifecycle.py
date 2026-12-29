#!/usr/bin/env python3
"""Audit a local MinIO lifecycle export before staging quarantine retention."""

import argparse
import json
import sys
from pathlib import Path


MAX_EXPORT_BYTES = 256 * 1024
PROTECTED_PREFIXES = ("quarantine/", "approved/")
RULE_FIELDS = {"ID", "Status", "Filter", "Prefix"}
ABORT_ACTION = "AbortIncompleteMultipartUpload"
EXAMPLE = Path(__file__).resolve().parents[1] / "retention" / "quarantine-lifecycle.json.example"


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON member")
        result[key] = value
    return result


def read_export(path):
    with path.open("rb") as stream:
        payload = stream.read(MAX_EXPORT_BYTES + 1)
    if len(payload) > MAX_EXPORT_BYTES:
        raise ValueError("export exceeds size limit")
    config = json.loads(payload, object_pairs_hook=unique_object)
    if not isinstance(config, dict) or set(config) != {"Rules"} or not isinstance(config["Rules"], list):
        raise ValueError("expected a MinIO lifecycle configuration with a Rules array")
    return config["Rules"]


def rule_prefix(rule):
    """An empty result conservatively means the rule may match every key."""
    legacy = rule.get("Prefix")
    selector = rule.get("Filter", {})
    if not isinstance(selector, dict) or (selector and legacy is not None):
        return ""
    if not selector:
        return legacy if isinstance(legacy, str) else ""
    if set(selector) == {"Prefix"} and isinstance(selector["Prefix"], str):
        return selector["Prefix"]
    if set(selector) == {"And"} and isinstance(selector["And"], dict):
        prefix = selector["And"].get("Prefix")
        return prefix if isinstance(prefix, str) else ""
    return ""


def overlaps(prefix, protected):
    return prefix.startswith(protected) or protected.startswith(prefix)


def audit(rules, expected):
    planned = []
    findings = []
    for index, rule in enumerate(rules, start=1):
        if not isinstance(rule, dict) or rule.get("Status") not in ("Enabled", "Disabled"):
            findings.append(f"rule {index}: invalid or unknown status")
            continue
        if rule.get("ID") == expected["ID"]:
            planned.append(rule)
        if rule["Status"] == "Disabled":
            continue
        actions = rule.keys() - RULE_FIELDS
        if not actions:
            findings.append(f"rule {index}: active rule has no action")
            continue
        if actions == {ABORT_ACTION}:
            abort = rule[ABORT_ACTION]
            days = abort.get("DaysAfterInitiation") if isinstance(abort, dict) else None
            if type(days) is not int or days < 1 or set(abort) != {"DaysAfterInitiation"}:
                findings.append(f"rule {index}: invalid incomplete multipart abort action")
            continue
        prefix = rule_prefix(rule)
        affected = [part for part in PROTECTED_PREFIXES if overlaps(prefix, part)]
        if affected:
            findings.append(f"rule {index}: active object action can match {', '.join(affected)}")
    if planned:
        expected_json = json.dumps([expected], sort_keys=True, allow_nan=False)
        if json.dumps(planned, sort_keys=True, allow_nan=False) != expected_json:
            findings.append("candidate: expected one exact disabled quarantine rule")
    return ("disabled" if planned else "absent"), findings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path, help="JSON from mc ilm rule export without --json")
    args = parser.parse_args()
    try:
        rules = read_export(args.export)
        expected, = read_export(EXAMPLE)
        state, findings = audit(rules, expected)
    except (OSError, ValueError) as error:
        print(f"invalid input: {error}", file=sys.stderr)
        return 2
    for finding in findings:
        print(finding, file=sys.stderr)
    if findings:
        return 1
    print(f"candidate={state} no active object-rule overlap detected")
    return 0


if __name__ == "__main__":
    sys.exit(main())
