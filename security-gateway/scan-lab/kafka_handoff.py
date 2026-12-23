"""Exercise a scan request from an isolated Kafka broker with a generated PNG."""
import argparse
import copy
import json
from datetime import datetime, timezone
from pathlib import Path
import sys
from uuid import UUID, uuid4

from probe import command, media, scan

FIXTURES = Path("/fixtures")
EVENT_TYPE = "multipart-upload-scan-requested"
MAX_RECORD_BYTES = 16 * 1024
EXPECTED = ("clean", "size", "invalid-event")


def make_fixture():
    session = str(uuid4())
    key = f"quarantine/{session}"
    path = FIXTURES / key
    path.parent.mkdir()
    generated = command(
        ["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "color=c=navy:s=96x64:r=1",
         "-frames:v", "1", "-threads", "1", "-c:v", "png", "-f", "image2", str(path)], 20
    )
    if generated.returncode:
        raise RuntimeError("PNG fixture generation failed")

    valid = {
        "eventId": str(uuid4()), "eventType": EVENT_TYPE, "schemaVersion": 1,
        "occurredAt": datetime.now(timezone.utc).isoformat(),
        "producer": "product", "aggregateType": "multipart-upload", "aggregateId": session,
        "payload": {
            "sessionId": session, "objectKey": key,
            "expectedContentType": "image/png", "expectedBytes": path.stat().st_size,
        },
    }
    wrong_size = copy.deepcopy(valid)
    wrong_size["eventId"] = str(uuid4())
    wrong_size["payload"]["expectedBytes"] += 1
    wrong_key = copy.deepcopy(valid)
    wrong_key["eventId"] = str(uuid4())
    wrong_key["payload"]["objectKey"] = f"quarantine/{uuid4()}"
    for event in (valid, wrong_size, wrong_key):
        print(f"{session}\t{json.dumps(event, separators=(',', ':'))}")


def request(line):
    key, body = line.split(b"\t", 1)
    event = json.loads(body)
    payload = event["payload"]
    session = str(UUID(payload["sessionId"]))
    UUID(event["eventId"])
    if (
        event["eventType"] != EVENT_TYPE
        or type(event["schemaVersion"]) is not int or event["schemaVersion"] != 1
        or event["producer"] != "product" or event["aggregateType"] != "multipart-upload"
        or key != session.encode("ascii") or event["aggregateId"] != session
        or payload["sessionId"] != session or payload["objectKey"] != f"quarantine/{session}"
        or payload["expectedContentType"] != "image/png"
        or type(payload["expectedBytes"]) is not int or not 0 < payload["expectedBytes"] <= 800 * 1024 * 1024
    ):
        raise ValueError("fixture contract")
    return payload


def check_case(line):
    try:
        payload = request(line)
    except (ValueError, KeyError, TypeError, AttributeError):
        return "invalid-event"

    path = FIXTURES / payload["objectKey"]
    result = media(path, payload["expectedBytes"], payload["expectedContentType"], (96, 64))
    if result != "decoded":
        return result
    verdict = scan(path)
    if verdict["signature_age_warning"]:
        return "signature-age"
    return verdict["reason"]


def verify():
    for expected in EXPECTED:
        line = sys.stdin.buffer.readline(MAX_RECORD_BYTES + 1)
        if not line.endswith(b"\n") or len(line) > MAX_RECORD_BYTES:
            raise RuntimeError("missing, truncated, or oversized Kafka record")
        observed = check_case(line)
        print(f"expected={expected} observed={observed}", flush=True)
        if observed != expected:
            raise RuntimeError("Kafka handoff result differs from fixture expectation")
    if sys.stdin.buffer.read(1):
        raise RuntimeError("unexpected extra Kafka record")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("fixture", "verify"))
    if parser.parse_args().mode == "fixture":
        make_fixture()
    else:
        verify()
