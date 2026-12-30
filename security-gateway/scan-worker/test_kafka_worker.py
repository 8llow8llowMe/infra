from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from kafka_worker import DLT, REQUEST, RESULT, checkpoint, classify, clients, evaluate, handle, journal, save
from scan_job import Hold, ScanRequest

FIXTURE = {"bootstrap.servers": "127.0.0.1:9092"}


def request(source_version_id=None):
    session = str(uuid4())
    event = str(uuid4())
    body = {
        "eventId": event, "eventType": "multipart-upload-scan-requested", "schemaVersion": 1,
        "producer": "product", "aggregateType": "multipart-upload", "aggregateId": session,
        "payload": {"sessionId": session, "objectKey": f"quarantine/{session}",
                    "expectedContentType": "image/png", "expectedBytes": 128},
    }
    if source_version_id is not None:
        body["schemaVersion"] = 2
        body["payload"]["sourceVersionId"] = source_version_id
    return ScanRequest(session, event, "image/png", 128, source_version_id), json.dumps(body).encode()


def scan_pass(source):
    result = {"policyVersion": 1, "sessionId": source.session, "eventId": source.event_id, "decision": "PASS",
              "reason": "clean", "contentSha256": "a" * 64, "bytes": source.size, "contentType": source.mime}
    if source.source_version_id is not None:
        result["sourceVersionId"] = source.source_version_id
    return result


class ResultContractTest(unittest.TestCase):
    def test_accepts_pass_only_for_matching_identity_size_type_and_digest(self):
        source, _ = request()
        accepted = scan_pass(source)
        self.assertEqual("PASS", evaluate(accepted, source)["decision"])
        for field, value in (("sessionId", str(uuid4())), ("eventId", str(uuid4())), ("bytes", 127),
                             ("contentType", "video/mp4"), ("contentSha256", "bad"), ("policyVersion", True)):
            with self.subTest(field=field):
                self.assertEqual("RETRY", evaluate({**accepted, field: value}, source)["decision"])

    def test_only_recognized_failure_reason_codes_are_forwarded(self):
        source, _ = request()
        result = evaluate({"decision": "RETRY", "reason": "fixture-raw-value"}, source)
        self.assertEqual({"decision": "RETRY", "reason": "scanner-response"}, result)

    def test_v2_pass_and_rejection_require_the_same_version(self):
        source, _ = request(str(uuid4()))
        for verdict in (scan_pass(source), {**scan_pass(source), "decision": "REJECT", "reason": "detection"}):
            with self.subTest(decision=verdict["decision"]):
                self.assertEqual(verdict["decision"], evaluate(verdict, source)["decision"])
                self.assertEqual("RETRY", evaluate({**verdict, "sourceVersionId": str(uuid4())}, source)["decision"])
                verdict.pop("sourceVersionId")
                self.assertEqual("RETRY", evaluate(verdict, source)["decision"])

    def test_valid_v2_result_and_dlt_carry_the_request_version(self):
        source, raw = request(str(uuid4()))
        message = SimpleNamespace(topic=lambda: REQUEST, key=lambda: source.session.encode(), value=lambda: raw,
                                  offset=lambda: 1, partition=lambda: 0)
        reject = {**scan_pass(source), "decision": "REJECT", "reason": "detection"}
        retry = {"decision": "RETRY", "reason": "object-read-failed"}
        for result, topic, expected_key, attempts in (
            (scan_pass(source), RESULT, source.session, 1),
            (reject, RESULT, source.session, 1),
            (retry, DLT, "0:1", 3),
        ):
            with self.subTest(decision=result["decision"]):
                with closing(journal(":memory:")) as db, patch("kafka_worker.publish") as publish:
                    handle(db, None, None, message, lambda _: result, pause=lambda _: None)
                _, _, _, destination, key, output = publish.call_args.args
                self.assertEqual((topic, expected_key), (destination, key))
                self.assertEqual((2, source.source_version_id, source.event_id, attempts),
                                 (output["schemaVersion"], output["sourceVersionId"], output["sourceEventId"], output["attempts"]))
                self.assertEqual(result["decision"], output["decision"])

    def test_checkpoint_rejects_changed_bytes_and_drops_old_policy_results(self):
        message = SimpleNamespace(partition=lambda: 1, offset=lambda: 3)
        with closing(journal(":memory:")) as db:
            result = {"decision": "PASS", "reason": "clean"}
            save(db, message, "1:fingerprint", 1, result)
            self.assertEqual((1, result), checkpoint(db, message, "1:fingerprint"))
            with self.assertRaisesRegex(RuntimeError, "fingerprint changed"):
                checkpoint(db, message, "1:changed")
            save(db, message, "0:fingerprint", 1, result)
            self.assertEqual((0, None), checkpoint(db, message, "1:fingerprint"))

    def test_signature_outage_defers_without_spending_an_attempt(self):
        source, raw = request()
        wire = source.session.encode() + b"\t" + raw + b"\n"
        message = SimpleNamespace(partition=lambda: 0, offset=lambda: 1)
        with closing(journal(":memory:")) as db:
            with self.assertRaises(Hold) as deferred:
                classify(db, message, wire, source, lambda _: {"decision": "RETRY", "reason": "signature-age"},
                         pause=lambda _: None)
            self.assertEqual("signature-age", deferred.exception.reason)
            self.assertEqual((0, None), db.execute("SELECT attempts, outcome FROM checkpoint").fetchone())
            attempts, result = classify(db, message, wire, source, lambda _: scan_pass(source), pause=lambda _: None)
            self.assertEqual((1, "PASS"), (attempts, result["decision"]))


class Interrupted(RuntimeError):
    pass


class StopBeforeOffsets:
    def consumer_group_metadata(self):
        raise Interrupted


@contextmanager
def worker():
    consumer, producer = clients(FIXTURE)
    try:
        producer.init_transactions(25)
        consumer.subscribe([REQUEST])
        yield consumer, producer
    finally:
        consumer.close()


def receive(consumer, seconds=20):
    deadline = monotonic() + seconds
    while (left := deadline - monotonic()) > 0:
        message = consumer.poll(min(left, 1))
        if message is not None:
            if message.error():
                raise RuntimeError(str(message.error()))
            return message
    return None


@unittest.skipUnless(os.environ.get("SCAN_WORKER_ISOLATED_KAFKA") == "1", "requires disposable loopback Kafka")
class KafkaTransactionTest(unittest.TestCase):
    def outputs(self, topic, count):
        from confluent_kafka import Consumer, OFFSET_BEGINNING, TopicPartition

        reader = Consumer({**FIXTURE, "group.id": "isolated-scan-assertions", "isolation.level": "read_committed",
                           "enable.auto.commit": False, "enable.auto.offset.store": False})
        try:
            reader.assign([TopicPartition(topic, 0, OFFSET_BEGINNING)])
            messages = []
            for _ in range(count):
                message = receive(reader)
                self.assertIsNotNone(message)
                messages.append((message.key(), json.loads(message.value())))
            self.assertIsNone(receive(reader, 2))
            return messages
        finally:
            reader.close()

    def test_result_dlt_retry_state_and_offset_are_recoverable(self):
        from confluent_kafka import OFFSET_INVALID, Producer, TopicPartition
        from confluent_kafka.admin import AdminClient, NewTopic

        admin = AdminClient(FIXTURE)
        for future in admin.create_topics([NewTopic(t, 1, 1) for t in (REQUEST, RESULT, DLT)]).values():
            future.result(20)
        passed, pass_body = request(str(uuid4()))
        retried, retry_body = request()
        rejected, reject_body = request()
        producer = Producer(FIXTURE)
        producer.produce(REQUEST, key=passed.session, value=pass_body)
        producer.produce(REQUEST, key=retried.session, value=retry_body)
        producer.produce(REQUEST, key="invalid", value=b'{"fixture":"raw-body-must-not-reach-dlt"}')
        producer.produce(REQUEST, key=rejected.session, value=reject_body)
        self.assertEqual(0, producer.flush(15))
        origin = TopicPartition(REQUEST, 0)

        with TemporaryDirectory() as directory:
            path = Path(directory) / "checkpoint.sqlite3"
            with worker() as (consumer, tx), closing(journal(path)) as db:
                first = receive(consumer)
                self.assertEqual(0, first.offset())
                with self.assertRaises(Interrupted):
                    handle(db, StopBeforeOffsets(), tx, first, lambda _: scan_pass(passed))
                self.assertEqual(OFFSET_INVALID, consumer.committed([origin], 10)[0].offset)
            self.assertEqual([], self.outputs(RESULT, 0))

            with worker() as (consumer, tx), closing(journal(path)) as db:
                first = receive(consumer)
                self.assertEqual(0, first.offset())
                handle(db, consumer, tx, first, lambda _: self.fail("terminal scan should be restored"))
                self.assertEqual(1, consumer.committed([origin], 10)[0].offset)

                attempts = iter(({"decision": "RETRY", "reason": "object-read-failed"},))

                def restart_during_retry(_):
                    retry = next(attempts, None)
                    if retry is None:
                        raise Interrupted
                    return retry

                second = receive(consumer)
                self.assertEqual(1, second.offset())
                with self.assertRaises(Interrupted):
                    handle(db, consumer, tx, second, restart_during_retry, pause=lambda _: None)
                self.assertEqual(1, consumer.committed([origin], 10)[0].offset)

            with worker() as (consumer, tx), closing(journal(path)) as db:
                second = receive(consumer)
                self.assertEqual(1, second.offset())
                handle(db, consumer, tx, second, lambda _: {"decision": "RETRY", "reason": "object-read-failed"},
                       pause=lambda _: None)
                self.assertEqual(2, consumer.committed([origin], 10)[0].offset)
                third = receive(consumer)
                self.assertEqual(2, third.offset())
                handle(db, consumer, tx, third, lambda _: self.fail("invalid events must not start the scanner"))
                self.assertEqual(3, consumer.committed([origin], 10)[0].offset)
                fourth = receive(consumer)
                self.assertEqual(3, fourth.offset())
                handle(db, consumer, tx, fourth, lambda _: {
                    "policyVersion": 1, "sessionId": rejected.session, "eventId": rejected.event_id,
                    "decision": "REJECT", "reason": "mime-mismatch",
                })
                self.assertEqual(4, consumer.committed([origin], 10)[0].offset)
                self.assertEqual(0, db.execute("SELECT count(*) FROM checkpoint").fetchone()[0])

        (result_key, result), (rejected_key, denied) = self.outputs(RESULT, 2)
        self.assertEqual(passed.session.encode(), result_key)
        self.assertEqual("PASS", result["decision"])
        self.assertEqual(passed.event_id, result["sourceEventId"])
        self.assertEqual((2, passed.source_version_id), (result["schemaVersion"], result["sourceVersionId"]))
        self.assertEqual(rejected.session.encode(), rejected_key)
        self.assertEqual(("REJECT", "mime-mismatch"), (denied["decision"], denied["reason"]))
        self.assertNotIn("contentSha256", denied)
        retry, invalid = [output for _, output in self.outputs(DLT, 2)]
        self.assertEqual(("RETRY", 3, 1), (retry["decision"], retry["attempts"], retry["sourceOffset"]))
        self.assertEqual(("invalid-event", 0, 2), (invalid["reason"], invalid["attempts"], invalid["sourceOffset"]))
        self.assertNotIn("raw-body-must-not-reach-dlt", json.dumps(invalid))


if __name__ == "__main__":
    unittest.main()
