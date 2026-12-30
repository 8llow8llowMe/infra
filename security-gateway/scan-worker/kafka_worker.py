"""Consume development multipart scan jobs and commit their result with the input offset."""
import argparse
from contextlib import closing, suppress
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from time import sleep

from scan_job import HERE, Hold, MAX_RECORD, POLICY_VERSION, parse_record, private_dir, snapshot

REQUEST = "commerce-foundry.dev.product.multipart-upload-scan-requested"
RESULT = "commerce-foundry.dev.product.multipart-upload-scan-result"
DLT = f"{REQUEST}.dlt"
GROUP = "commerce-foundry.dev.product.multipart-scan-worker"
TRANSACTION = f"{GROUP}.v1"
MAX_ATTEMPTS = 3
SCAN_TIMEOUT_SECONDS = 550
SCAN_FLAGS = ("workspace", "mc-config", "signatures", "bucket", "network", "mc-image", "scanner-image")
REJECT_REASONS = {"size-mismatch", "mime-mismatch", "media-policy", "decode-failed", "detection", "limit"}
RETRY_REASONS = {
    "unsafe-directory", "unsafe-client-config", "unsafe-minio-endpoint", "read-deadline", "object-read-failed",
    "signature-unavailable", "scanner-runtime", "deadline", "incomplete", "signature-age", "scan-error",
    "scanner-response", "invalid-bucket-config", "worker-busy", "staging-space", "container-deadline", "worker-runtime",
}
SIGNATURE_FAILURES = {"signature-unavailable", "signature-age"}


def journal(path):
    db = sqlite3.connect(path)
    db.execute("PRAGMA synchronous = FULL")
    db.execute("""
        CREATE TABLE IF NOT EXISTS checkpoint (
            partition_id INTEGER PRIMARY KEY, input_offset INTEGER NOT NULL, fingerprint TEXT NOT NULL,
            attempts INTEGER NOT NULL, outcome TEXT
        )
    """)
    return db


def checkpoint(db, message, fingerprint):
    row = db.execute(
        "SELECT input_offset, fingerprint, attempts, outcome FROM checkpoint WHERE partition_id = ?",
        (message.partition(),),
    ).fetchone()
    if row is None or row[0] != message.offset():
        return 0, None
    if row[1].split(":", 1)[0] != str(POLICY_VERSION):
        return 0, None
    if row[1] != fingerprint:
        raise RuntimeError("checkpoint fingerprint changed")
    return row[2], json.loads(row[3]) if row[3] is not None else None


def save(db, message, fingerprint, attempts, outcome=None):
    with db:
        db.execute("""
            INSERT INTO checkpoint VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(partition_id) DO UPDATE SET input_offset=excluded.input_offset,
                fingerprint=excluded.fingerprint, attempts=excluded.attempts, outcome=excluded.outcome
        """, (message.partition(), message.offset(), fingerprint, attempts, json.dumps(outcome) if outcome else None))


def fit_record(message):
    key, value = message.key(), message.value()
    if not key or not value or len(key) + len(value) + 2 > MAX_RECORD or b"\n" in key or b"\n" in value:
        raise Hold("invalid-event", False)
    return key + b"\t" + value + b"\n"


def scan_command(args):
    cmd = [sys.executable, str(HERE / "scan_job.py")]
    for flag in SCAN_FLAGS:
        cmd.extend((f"--{flag}", getattr(args, flag.replace("-", "_"))))
    return cmd


def run_scan(cmd, wire):
    try:
        result = subprocess.run(
            cmd, input=wire, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=SCAN_TIMEOUT_SECONDS, check=False,
        )
        if result.returncode == 0:
            return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return {"decision": "RETRY", "reason": "worker-runtime"}


def evaluate(raw, source):
    if isinstance(raw, dict):
        reason = raw.get("reason")
        decision = raw.get("decision")
        if decision == "RETRY" and isinstance(reason, str) and reason in RETRY_REASONS:
            return {"decision": decision, "reason": reason}
        if (
            raw.get("sessionId") == source.session and raw.get("eventId") == source.event_id
            and raw.get("sourceVersionId") == source.source_version_id
            and (source.source_version_id is not None or "sourceVersionId" not in raw)
            and type(raw.get("policyVersion")) is int and raw["policyVersion"] == POLICY_VERSION
        ):
            if decision == "REJECT" and isinstance(reason, str) and reason in REJECT_REASONS:
                return {"decision": decision, "reason": reason}
            digest = raw.get("contentSha256")
            if (
                decision == "PASS" and reason == "clean" and isinstance(digest, str)
                and re.fullmatch(r"[0-9a-f]{64}", digest)
                and type(raw.get("bytes")) is int and raw["bytes"] == source.size and raw.get("contentType") == source.mime
            ):
                return {"decision": decision, "reason": reason, "contentSha256": digest,
                        "bytes": source.size, "contentType": source.mime}
    return {"decision": "RETRY", "reason": "scanner-response"}


def classify(db, message, wire, source, scan, pause):
    fingerprint = f"{POLICY_VERSION}:{sha256(wire).hexdigest()}"
    attempts, result = checkpoint(db, message, fingerprint)
    while result is None and attempts < MAX_ATTEMPTS:
        if attempts:
            pause(2 ** attempts)
        attempts += 1
        save(db, message, fingerprint, attempts)
        result = evaluate(scan(wire), source)
        if result["decision"] == "RETRY" and result["reason"] in SIGNATURE_FAILURES:
            save(db, message, fingerprint, attempts - 1)
            raise Hold(result["reason"], True)
        if result["decision"] == "RETRY" and attempts < MAX_ATTEMPTS:
            result = None
        else:
            save(db, message, fingerprint, attempts, result)
    return attempts, result or {"decision": "RETRY", "reason": "attempts-exhausted"}


def publish(producer, consumer, message, destination, key, output):
    from confluent_kafka import TopicPartition

    delivery = []
    producer.begin_transaction()
    try:
        producer.produce(destination, key=key, value=json.dumps(output, separators=(",", ":")).encode(),
                         on_delivery=lambda error, _: delivery.append(error))
        if producer.flush(12) or delivery != [None]:
            raise RuntimeError("result delivery failed")
        producer.send_offsets_to_transaction(
            [TopicPartition(REQUEST, message.partition(), message.offset() + 1)],
            consumer.consumer_group_metadata(), 12,
        )
        producer.commit_transaction(22)
    except BaseException:
        with suppress(Exception):
            producer.abort_transaction(10)
        raise


def handle(db, consumer, producer, message, scan, pause=sleep):
    if message.topic() != REQUEST or message.offset() < 0:
        raise RuntimeError("unexpected source partition")
    output = {"schemaVersion": 1, "policyVersion": POLICY_VERSION}
    dlt_key = f"{message.partition()}:{message.offset()}"
    try:
        wire = fit_record(message)
        source = parse_record(wire)
    except Hold:
        destination, key = DLT, dlt_key
        output.update(decision="REJECT", reason="invalid-event", attempts=0)
    else:
        attempts, result = classify(db, message, wire, source, scan, pause)
        destination, key = (DLT, dlt_key) if result["decision"] == "RETRY" else (RESULT, source.session)
        output.update(result, sourceEventId=source.event_id, sessionId=source.session, attempts=attempts)
        if source.source_version_id is not None:
            output.update(schemaVersion=2, sourceVersionId=source.source_version_id)
    if destination == DLT:
        output.update(sourceTopic=REQUEST, sourcePartition=message.partition(), sourceOffset=message.offset())
    publish(producer, consumer, message, destination, key, output)
    with db:
        db.execute("DELETE FROM checkpoint WHERE partition_id = ? AND input_offset = ?", (message.partition(), message.offset()))


def client_config(file):
    path = Path(file)
    if path.is_symlink() or not path.is_file() or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077:
        raise ValueError("use an owner-only Kafka settings file")
    config = json.loads(path.read_text(encoding="utf-8"))
    required = {"bootstrap.servers", "sasl.username", "sasl.password", "ssl.ca.location"}
    if not isinstance(config, dict) or set(config) != required or any(not isinstance(v, str) or not v for v in config.values()):
        raise ValueError("invalid Kafka settings")
    return {
        **config, "security.protocol": "SASL_SSL", "sasl.mechanism": "SCRAM-SHA-512",
        "enable.ssl.certificate.verification": True, "ssl.endpoint.identification.algorithm": "https",
    }


def clients(config):
    from confluent_kafka import Consumer, Producer

    producer = Producer({
        **config, "transactional.id": TRANSACTION, "transaction.timeout.ms": 60000, "allow.auto.create.topics": False,
    })
    consumer = Consumer({
        **config, "group.id": GROUP, "enable.auto.commit": False, "enable.auto.offset.store": False,
        "auto.offset.reset": "earliest", "isolation.level": "read_committed", "allow.auto.create.topics": False,
        "max.poll.interval.ms": 1800000,
    })
    return consumer, producer


def main():
    import fcntl

    parser = argparse.ArgumentParser(description=__doc__)
    for flag in (*SCAN_FLAGS, "kafka-config"):
        parser.add_argument(f"--{flag}", required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        workspace = private_dir(args.workspace)
        cmd = scan_command(args)
        with (workspace / "kafka-worker.lock").open("a", encoding="ascii") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            snapshot(args.signatures)
            with closing(journal(workspace / "kafka-worker.sqlite3")) as db:
                consumer, producer = clients(client_config(args.kafka_config))
                try:
                    producer.init_transactions(25)
                    consumer.subscribe([REQUEST])
                    while True:
                        message = consumer.poll(1)
                        if message is not None:
                            if message.error():
                                raise RuntimeError("consumer poll failed")
                            handle(db, consumer, producer, message, lambda wire: run_scan(cmd, wire))
                finally:
                    consumer.close()
    except KeyboardInterrupt:
        return 0
    except Hold as error:
        print(f"worker deferred: {error.reason}", file=sys.stderr)
        return 1
    except Exception as error:
        print(f"worker stopped: {type(error).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
