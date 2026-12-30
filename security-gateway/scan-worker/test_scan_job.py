import json
import unittest
from uuid import uuid4

from scan_job import Hold, MEDIA_LIMITS, ScanRequest, parse_record


class ScanRequestTest(unittest.TestCase):
    def setUp(self):
        self.session = str(uuid4())
        self.event = {
            "eventId": str(uuid4()), "eventType": "multipart-upload-scan-requested", "schemaVersion": 1,
            "producer": "product", "aggregateType": "multipart-upload", "aggregateId": self.session,
            "payload": {
                "sessionId": self.session, "objectKey": f"quarantine/{self.session}",
                "expectedContentType": "image/png", "expectedBytes": MEDIA_LIMITS["image/png"],
            },
        }

    def record(self, key=None):
        return f"{self.session if key is None else key}\t{json.dumps(self.event)}\n".encode()

    def invalid(self, record):
        with self.assertRaises(Hold) as rejected:
            parse_record(record)
        self.assertEqual("invalid-event", rejected.exception.reason)
        self.assertFalse(rejected.exception.retryable)

    def test_accepts_exact_limit_and_matching_key(self):
        self.assertEqual(
            ScanRequest(self.session, self.event["eventId"], "image/png", MEDIA_LIMITS["image/png"]),
            parse_record(self.record()),
        )

    def test_rejects_wrong_kafka_key_and_other_session_object_key(self):
        self.invalid(self.record(key=str(uuid4())))
        self.event["payload"]["objectKey"] = f"quarantine/{uuid4()}"
        self.invalid(self.record())

    def test_rejects_invalid_size_type_and_upper_limit(self):
        for invalid_size in (True, 0, MEDIA_LIMITS["image/png"] + 1):
            with self.subTest(size=invalid_size):
                self.event["payload"]["expectedBytes"] = invalid_size
                self.invalid(self.record())

    def test_rejects_unsupported_version_and_truncated_record(self):
        self.invalid(self.record()[:-1])
        self.event["schemaVersion"] = 3
        self.invalid(self.record())

    def test_v2_identifies_an_explicit_minio_version(self):
        version_id = str(uuid4())
        self.event["schemaVersion"] = 2
        self.event["payload"]["sourceVersionId"] = version_id
        self.assertEqual(version_id, parse_record(self.record()).source_version_id)

    def test_no_version_fallback_for_v2_or_unexpected_version_on_v1(self):
        self.event["schemaVersion"] = 2
        self.invalid(self.record())
        for version_id in (None, True, "", "null", "--insecure", "DEADBEEF-FB95-4EE8-A3B5-9F200A8048D1"):
            with self.subTest(version_id=version_id):
                self.event["payload"]["sourceVersionId"] = version_id
                self.invalid(self.record())
        self.event["schemaVersion"] = 1
        self.event["payload"]["sourceVersionId"] = str(uuid4())
        self.invalid(self.record())
        self.event["sourceVersionId"] = self.event["payload"].pop("sourceVersionId")
        self.invalid(self.record())


if __name__ == "__main__":
    unittest.main()
